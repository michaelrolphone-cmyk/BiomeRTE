import test from 'node:test';
import assert from 'node:assert/strict';
import {createCipheriv, createHash, createHmac, randomBytes} from 'node:crypto';
import {DatabaseSync} from 'node:sqlite';
import {sqliteD1} from './sqlite-d1.mjs';
import {durableWitness} from '../lib/durable-witness.mjs';
import {checkpointArchive} from '../lib/checkpoint-archive.mjs';

const origin = 'https://coordinator.test';
const archiveURL = 'https://gateway.test/internal/controller-checkpoint/v1/';
const secret = 'archive-coordinator-fixture-key-'.repeat(2);
const token = createHmac('sha256', secret).update('biomerte/service-coordinator/v1').digest('hex');
const service = 'site-controller';
const hash = value => createHash('sha256').update(value).digest('hex');
const binding = {
  service_id: service, manifest_revision: hash('manifest'), worker_id: 'mac',
  worker_incarnation: 'mac-incarnation', boot_epoch: 'fixture-coordinator-0001-1', grant_token: 'fixture-grant'
};
const scope = hash('controller scope');
const blockSize = 256 * 1024;

function encrypted(raw) {
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', Buffer.alloc(32, 7), iv);
  return Buffer.concat([iv, cipher.update(raw), cipher.final(), cipher.getAuthTag()]).toString('base64');
}

function block(value) {
  const raw = Buffer.from(value);
  return {digest: hash(raw), bytes: raw.length, data: encrypted(raw)};
}

function root(sequence, blocks) {
  const descriptors = blocks.map(({digest, bytes}) => ({digest, bytes}));
  const packet = Buffer.from(JSON.stringify({sequence, descriptors}));
  return {checkpoint: {service_id: service, sequence, digest: hash(packet)},
    seal: {root: encrypted(packet), blocks: descriptors}};
}

class MemoryBucket {
  objects = new Map();

  async put(key, value, options = {}) {
    const exists = this.objects.has(key);
    const condition = options.onlyIf;
    if (exists && (condition?.etagDoesNotMatch === '*' || condition?.get?.('If-None-Match') === '*')) {
      return null;
    }
    const data = Buffer.from(await new Response(value).arrayBuffer());
    const metadata = {key, size: data.length, etag: hash(data), uploaded: new Date(),
      httpMetadata: options.httpMetadata, customMetadata: options.customMetadata};
    this.objects.set(key, {data, metadata});
    return {...metadata};
  }

  async head(key) {
    return this.objects.get(key)?.metadata ?? null;
  }

  async get(key) {
    const object = this.objects.get(key);
    if (!object) return null;
    return {...object.metadata, body: new Response(object.data).body,
      arrayBuffer: () => new Response(object.data).arrayBuffer(),
      text: async () => object.data.toString('utf8'),
      json: async () => JSON.parse(object.data.toString('utf8'))};
  }

  async list({prefix = '', limit = 1000, cursor = ''} = {}) {
    const keys = [...this.objects.keys()].sort().filter(k => k.startsWith(prefix) && k > cursor);
    const page = keys.slice(0, limit);
    return {objects: page.map(k => this.objects.get(k).metadata),
      truncated: page.length < keys.length, cursor: page[page.length - 1]};
  }

  async delete(keys) {
    for (const key of Array.isArray(keys) ? keys : [keys]) this.objects.delete(key);
  }
}

async function fixture(t) {
  const sql = new DatabaseSync(':memory:');
  t.after(() => sql.close());
  const bucket = new MemoryBucket();
  // D1 compiles each statement when its turn in a batch is reached. A
  // CREATE INDEX may refer to a table created earlier in that same batch.
  const db = sqliteD1({exec: query => sql.exec(query), prepare: query => ({
    run: (...args) => {
      const result = sql.prepare(query).run(...args);
      return {...result, meta: {changes: result.changes}};
    },
    get: (...args) => sql.prepare(query).get(...args),
    all: (...args) => sql.prepare(query).all(...args)
  })});
  const env = {DB: db, JOURNAL_ARCHIVE: bucket, SERVICE_AUTHORITY_ORIGIN: origin,
    STREAM_ROUTER_SECRET: secret, DURABLE_WITNESS_ID: 'services', DURABLE_WITNESS_SECRET: 'test-witness-'.repeat(4),
    CONTROLLER_RUNTIME: JSON.stringify({service_id: service, authority: hash('authority'),
      operator_actor: hash('operator'), controller_aliases: [hash('mac')]})};
  const validations = [];
  t.mock.method(globalThis, 'fetch', async (input, options) => {
    const request = new Request(input, options);
    assert.equal(request.url, origin + '/api/service-coordinator/validate-preparation');
    assert.equal(request.method, 'POST');
    assert.equal(request.headers.get('Authorization'), 'Bearer ' + token);
    const received = await request.json();
    validations.push(received);
    const valid = Object.entries(binding).every(([key, value]) => received[key] === value);
    return Response.json({valid, boot_epoch: binding.boot_epoch, lease_ttl_s: valid ? 30 : 0, grant_generation: 1});
  });

  async function witness(fields) {
    const request = new Request('https://gateway.test/internal/service-witness/v1', {
      method: 'POST', headers: {'Authorization': 'Bearer ' + env.DURABLE_WITNESS_SECRET},
      body: JSON.stringify({protocol: 'biomerte-durable-witness/1', witness: env.DURABLE_WITNESS_ID, ...fields})});
    const response = await durableWitness(request, env);
    const value = await response.json();
    assert.equal(response.status, 200, JSON.stringify(value));
    return value;
  }
  const boot = 'fixture-coordinator-0001';
  const {lease} = await witness({operation: 'acquire', boot_id: boot, lease_s: 120, max_grant_s: 30});
  sql.prepare('UPDATE service_witness_leases SET ready_at=0 WHERE witness=?').run(env.DURABLE_WITNESS_ID);
  async function commit(next, previous) {
    const compact = ({sequence, digest}) => ({sequence, digest});
    await witness({operation: 'commit', owner: {boot_id: boot, epoch: lease.epoch}, service_id: service,
      scope_digest: scope, checkpoint: compact(next), expected: previous ? compact(previous) : null,
      previous_digest: previous?.digest ?? ''});
  }
  async function send(action, checkpoint, fields = {}, auth = token) {
    const req = new Request(archiveURL + action, {
      method: 'POST', headers: {'Authorization': 'Bearer ' + auth, 'Content-Type': 'application/json'},
      body: JSON.stringify({binding, scope_digest: scope, checkpoint, ...fields})});
    const response = await checkpointArchive(req, env);
    const body = await response.json();
    return {status: response.status, body};
  }
  async function ok(action, checkpoint, fields) {
    const reply = await send(action, checkpoint, fields);
    assert.equal(reply.status, 200, action + ' ' + JSON.stringify(reply.body));
    return reply.body;
  }
  async function denied(action, checkpoint, fields, auth) {
    const reply = await send(action, checkpoint, fields, auth);
    assert.ok(reply.status >= 400, action + ' unexpectedly accepted');
    assert.equal(reply.body.root, undefined);
    assert.equal(reply.body.blocks, undefined);
  }
  return {sql, bucket, validations, send, ok, denied, commit};
}

test('sealed ciphertext restores only from the exact witnessed head and original block receipt', async t => {
  const f = await fixture(t);
  const one = block('the old block'), shared = block('shared between roots'), newer = block('the new block');
  const first = root(0, [one, shared]);
  const next = root(1, [shared, newer]);
  const ref = first.checkpoint, digests = [one.digest, shared.digest];
  assert.deepEqual((await f.ok('missing', ref, {digests})).missing, digests);
  await f.denied('seal', ref, first.seal);
  const ack = await f.ok('put', ref, {blocks: [one, shared]});
  assert.equal(ack.durable, true);
  assert.deepEqual(ack.digests, digests);
  // Retrying an upload after a timeout creates a new AES nonce for the same plaintext.
  const retry = block('the old block');
  assert.notEqual(retry.data, one.data);
  await f.ok('put', ref, {blocks: [retry]});
  assert.deepEqual((await f.ok('missing', ref, {digests})).missing, []);
  const orphan = block('upload interrupted before the root was sealed');
  await f.ok('put', ref, {blocks: [orphan]});
  const sealed = await f.ok('seal', ref, first.seal);
  assert.equal(sealed.durable, true);
  assert.deepEqual(sealed.checkpoint, ref);
  const sameRoot = root(0, [one, shared]);
  assert.deepEqual(sameRoot.checkpoint, ref);
  await f.ok('seal', ref, sameRoot.seal);
  await f.denied('seal', ref, {...first.seal, blocks: first.seal.blocks.slice(1)});
  await f.denied('root', ref);
  await f.commit(ref);
  assert.equal((await f.ok('root', ref)).root, first.seal.root);
  assert.deepEqual((await f.ok('blocks', ref, {digests})).blocks, [one, shared]);
  assert.deepEqual((await f.ok('missing', next.checkpoint, {digests: [shared.digest, newer.digest]})).missing, [newer.digest]);
  await f.ok('put', next.checkpoint, {blocks: [newer]});
  await f.ok('seal', next.checkpoint, next.seal);
  await f.denied('root', next.checkpoint);
  await f.denied('blocks', ref, {digests: [newer.digest]});
  await f.commit(next.checkpoint, ref);
  await f.denied('root', ref);
  await f.denied('blocks', ref, {digests});
  await f.denied('root', next.checkpoint, {scope_digest: hash('wrong scope')});
  await f.denied('collect', ref);
  const future = Date.now() + 24 * 60 * 60 * 1000;
  const later = t.mock.method(Date, 'now', () => future);
  const cleanup = await f.ok('collect', next.checkpoint);
  later.mock.restore();
  assert.ok(cleanup.collected > 0);
  assert.deepEqual((await f.ok('missing', next.checkpoint, {digests: [orphan.digest]})).missing, [orphan.digest]);
  assert.equal((await f.ok('root', next.checkpoint)).root, next.seal.root);
  assert.deepEqual((await f.ok('blocks', next.checkpoint, {digests: [newer.digest, shared.digest]})).blocks, [newer, shared]);
});

test('private archive rejects wrong credentials, stale grants, service mismatches and malformed transfers', async t => {
  const f = await fixture(t), item = block('datum'), first = root(0, [item]), ref = first.checkpoint;
  await f.denied('put', ref, {blocks: [item]}, secret);
  assert.equal(f.validations.length, 0);
  await f.denied('put', ref, {binding: {...binding, grant_token: 'expired'}, blocks: [item]});
  assert.equal(f.validations.at(-1)?.grant_token, 'expired');
  await f.denied('put', {...ref, service_id: 'another-service'}, {blocks: [item]});
  await f.denied('put', ref, {scope_digest: '../wrong', blocks: [item]});
  for (const invalid of [
    {...item, data: '%not-base64%'}, {...item, bytes: item.bytes + 1}, {...item, digest: '../invalid'},
    {...item, bytes: blockSize + 1, data: Buffer.alloc(blockSize + 29).toString('base64')}
  ]) await f.denied('put', ref, {blocks: [invalid]});
  const oversized = Array.from({length: 5}, (_, i) => block(Buffer.alloc(blockSize, i)));
  await f.denied('put', ref, {blocks: oversized});
  await f.denied('put', ref, {blocks: [item, item]});
  await f.denied('missing', ref, {digests: Array.from({length: 257}, (_, i) => hash(String(i)))});
  assert.deepEqual((await f.ok('missing', ref, {digests: [item.digest]})).missing, [item.digest]);
  assert.equal(f.bucket.objects.size, 0);
});


test('a failed R2 write returns no durable receipt and the original upload remains retryable', async t => {
  const f = await fixture(t), item = block('retryable'), first = root(0, [item]), ref = first.checkpoint;
  const unavailable = t.mock.method(f.bucket, 'put', async () => { throw Error('temporary outage'); });
  const failed = await f.send('put', ref, {blocks: [item]});
  assert.equal(failed.status, 503);
  assert.notEqual(failed.body.durable, true);
  unavailable.mock.restore();
  assert.deepEqual((await f.ok('missing', ref, {digests: [item.digest]})).missing, [item.digest]);
  await f.ok('put', ref, {blocks: [item]});
  await f.ok('seal', ref, first.seal);
  await f.commit(ref);
  assert.deepEqual((await f.ok('blocks', ref, {digests: [item.digest]})).blocks, [item]);
});


test('aged collection retains the current head and its predecessor and removes unreferenced block packs', async t => {
  const f = await fixture(t);
  const shared = block('live in every root');
  const blocks = [block('oldest only'), block('predecessor only'), block('latest only')];
  const roots = blocks.map((item, index) => root(index, [item, shared]));
  const orphan = block('abandoned initial upload');
  await f.ok('put', roots[0].checkpoint, {blocks: [orphan]});
  for (const [index, entry] of roots.entries()) {
    await f.ok('put', entry.checkpoint, {blocks: index === 0 ? [blocks[index], shared] : [blocks[index]]});
    await f.ok('seal', entry.checkpoint, entry.seal);
    await f.commit(entry.checkpoint, roots[index - 1]?.checkpoint);
  }
  f.sql.exec('UPDATE checkpoint_archive_packs SET created=0; UPDATE checkpoint_archive_roots SET created=0');
  const latest = roots[2].checkpoint;
  await f.denied('collect', roots[0].checkpoint);
  const cleanup = await f.ok('collect', latest);
  assert.ok(cleanup.collected > 0);
  const retained = f.sql.prepare('SELECT seq,pack FROM checkpoint_archive_roots ORDER BY seq').all();
  assert.deepEqual(retained.map(row => row.seq), [1, 2]);
  for (const row of retained) {
    const stored = await f.bucket.get(row.pack);
    assert.ok(stored);
    assert.equal((await stored.json()).root, roots[row.seq].seal.root);
  }
  const refs = f.sql.prepare('SELECT DISTINCT seq FROM checkpoint_archive_root_pages ORDER BY seq').all();
  assert.deepEqual(refs.map(row => row.seq), [1, 2]);
  assert.deepEqual((await f.ok('missing', latest, {digests: [shared.digest, blocks[1].digest, blocks[2].digest,
    orphan.digest]})).missing, [orphan.digest]);
  // A pack may physically co-locate older bytes with a block still needed
  // by the live head. No retired checkpoint membership authorizes a restore.
  await f.denied('blocks', latest, {digests: [blocks[0].digest]});
  await f.denied('blocks', latest, {digests: [blocks[1].digest]});
  await f.denied('root', roots[1].checkpoint);
  assert.equal((await f.ok('root', latest)).root, roots[2].seal.root);
  assert.deepEqual((await f.ok('blocks', latest, {digests: [blocks[2].digest, shared.digest]})).blocks,
    [blocks[2], shared]);
  const next = root(3, [orphan]);
  await f.denied('seal', next.checkpoint, next.seal);
});

test('a collector bounds old root deletion and only removes their indexed memberships',async t=>{
 const f=await fixture(t),shared=block('retained across all roots');
 let latest;
 for(let i=0;i<11;i++){
  const item=root(i,[shared]);
  if(!i)await f.ok('put',item.checkpoint,{blocks:[shared]});
  await f.ok('seal',item.checkpoint,item.seal);
  await f.commit(item.checkpoint,latest);
  latest=item.checkpoint;
 }
 f.sql.exec('UPDATE checkpoint_archive_roots SET created=0');
 const count=table=>f.sql.prepare('SELECT count(*) n FROM '+table).get().n;
 for(const [remaining,more] of [[7,true],[3,true],[2,false]]){
  const pass=await f.ok('collect',latest);
  assert.equal(pass.more,more);
  assert.equal(count('checkpoint_archive_roots'),remaining);
  assert.equal(count('checkpoint_archive_root_pages'),remaining);
  assert.equal(count('checkpoint_archive_pages'),1);
 }
 assert.deepEqual((await f.ok('blocks',latest,{digests:[shared.digest]})).blocks,[shared]);
});
