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

async function fixture(t, handler = checkpointArchive) {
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
  async function send(action, checkpoint, fields = {}, auth = token, route = handler) {
    const req = new Request(archiveURL + action, {
      method: 'POST', headers: {'Authorization': 'Bearer ' + auth, 'Content-Type': 'application/json'},
      body: JSON.stringify({binding, scope_digest: scope, checkpoint, ...fields})});
    const response = await route(req, env);
    const body = await response.json();
    return {status: response.status, body, headers: response.headers};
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
  return {sql, db, bucket, validations, send, ok, denied, commit};
}

export {binding, block, blockSize, encrypted, fixture, hash, root, scope, secret, service};
