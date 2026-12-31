import test from 'node:test';
import assert from 'node:assert/strict';
import {gzipSync} from 'node:zlib';
import {checkpointArchive} from '../lib/checkpoint-archive.mjs';
import {binding, block, blockSize, fixture, hash, root, scope, secret, service} from './checkpoint-archive-fixture.mjs';

test('two bounded sparse packs share one exact seal and restore through the existing object reader', async t => {
  const f=await fixture(t);
  const rows=Array.from({length:9},(_,i)=>block(Buffer.alloc(blockSize,i)));
  const next=root(0,rows.slice(0,6)), ref=next.checkpoint;
  const overflow=root(0,rows);
  assert.equal((await f.send('seal-delta',overflow.checkpoint,{...overflow.seal,delta:rows})).status,413);
  // Production roots include the encrypted controller manifest as well as
  // the membership list. Their old combined request ceiling truncated a pair.
  next.seal.root=block(Buffer.alloc(2*1024*1024)).data;
  const oversizedRoot=block(Buffer.alloc(12*1024*1024+32)).data;
  assert.equal((await f.send('seal-delta',ref,{...next.seal,root:oversizedRoot,delta:[rows[0]]})).status,413);
  const before=f.validations.length;
  const ack=await f.ok('seal-delta',ref,{...next.seal,delta:rows.slice(0,6)});
  assert.equal(ack.two_pack_seal,true);
  assert.equal(f.validations.length,before+1);
  assert.equal(f.sql.prepare('SELECT count(DISTINCT pack) n FROM checkpoint_archive_blocks').get().n,2);
  await f.commit(ref);
  for(const row of rows.slice(0,6)){
    assert.deepEqual((await f.ok('blocks',ref,{digests:[row.digest]})).blocks,[row]);
  }
});

test('one authenticated sparse seal persists both delta and exact root with recoverable original pack format', async t => {
  const f = await fixture(t), shared=block('previous'), updated=block('changed'), unrelated=block('other');
  const initial=root(0,[shared]);
  await f.ok('put',initial.checkpoint,{blocks:[shared]});
  assert.equal((await f.ok('seal',initial.checkpoint,initial.seal)).sparse_seal,true);
  await f.commit(initial.checkpoint);
  const next=root(1,[shared,updated]),ref=next.checkpoint;
  const before=f.validations.length;
  const ack=await f.ok('seal-delta',ref,{...next.seal,delta:[updated]});
  assert.equal(ack.durable,true);
  assert.equal(f.validations.length,before+1);
  const objects=f.bucket.objects.size;
  await f.ok('seal-delta',ref,{...next.seal,delta:[updated]});
  assert.equal(f.bucket.objects.size,objects);
  await f.denied('seal-delta',ref,{...next.seal,delta:[unrelated]});
  await f.denied('seal-delta',ref,{...next.seal,delta:[updated,updated]});
  await f.denied('seal-delta',ref,{...next.seal,delta:[{...updated,data:'abcd'}]});
  await f.denied('seal-delta',ref,{...next.seal,blocks:[{digest:updated.digest,bytes:updated.bytes}],delta:[updated]});
  await f.denied('root',ref);
  await f.commit(ref,initial.checkpoint);
  assert.deepEqual((await f.ok('blocks',ref,{digests:[updated.digest,shared.digest]})).blocks,[updated,shared]);
  assert.equal((await f.ok('root',ref)).root,next.seal.root);
  const absent=block('never stored'),incomplete=root(2,[updated,unrelated,absent]);
  await f.denied('seal-delta',incomplete.checkpoint,{...incomplete.seal,delta:[unrelated]});
  assert.equal(f.sql.prepare('SELECT count(*) n FROM checkpoint_archive_roots WHERE seq=2').get().n,0);
});

test('sparse seal rolls back delta registration with a failed root transaction', async t => {
  const f=await fixture(t), item=block('sparse-atomic-delta'), head=root(0,[item]);
  const fields={...head.seal,delta:[item]};
  await f.ok('missing',head.checkpoint,{digests:[item.digest]});
  // Fail the D1 transaction after R2 durably accepted both objects.
  f.sql.exec(`CREATE TRIGGER fail_archive_root BEFORE INSERT ON checkpoint_archive_roots
    BEGIN SELECT RAISE(ABORT,'fixture'); END;`);
  const failed=await f.send('seal-delta',head.checkpoint,fields);
  assert.equal(failed.status,503);
  assert.equal(f.sql.prepare('SELECT count(*) AS n FROM checkpoint_archive_blocks').get().n,0);
  assert.equal(f.sql.prepare('SELECT count(*) AS n FROM checkpoint_archive_roots').get().n,0);
  f.sql.exec('DROP TRIGGER fail_archive_root');
  await f.ok('seal-delta',head.checkpoint,fields);
  await f.commit(head.checkpoint);
  assert.deepEqual((await f.ok('blocks',head.checkpoint,{digests:[item.digest]})).blocks,[item]);
});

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


test('negotiated gzip seal carries three packs and restores byte-identical legacy objects',async t=>{
  let encoded;
  const f=await fixture(t,async(req,env)=>{
    if(!new URL(req.url).pathname.includes('/gzip-'))return checkpointArchive(req,env);
    const headers=new Headers(req.headers);
    headers.set('content-type','application/gzip');
    return checkpointArchive(new Request(req.url,{method:'POST',headers,
      body:encoded??gzipSync(Buffer.from(await req.arrayBuffer()))}),env);
  });
  const items=Array.from({length:13},(_,i)=>block(Buffer.alloc(blockSize,i)));
  const head=root(0,items.slice(0,9)), ref=head.checkpoint, payload={...head.seal,delta:items.slice(0,9)};
  assert.equal((await f.send('seal-delta',ref,payload)).status,413);
  const four=root(1,items);
  assert.equal((await f.send('gzip-seal-delta',four.checkpoint,{...four.seal,delta:items})).status,413);
  assert.equal((await f.send('gzip-seal-delta',ref,{...payload,binding:{...binding,grant_token:'expired'}})).status,409);
  encoded=Buffer.from('invalid gzip');
  assert.equal((await f.send('gzip-seal-delta',ref,payload)).status,400);
  encoded=gzipSync(Buffer.alloc(19*1024*1024+1,32));
  assert.equal((await f.send('gzip-seal-delta',ref,payload)).status,413);
  assert.equal(f.bucket.objects.size,0);
  encoded=undefined;
  assert.equal((await f.ok('gzip-seal-delta',ref,payload)).gzip_three_pack,true);
  assert.equal(f.bucket.objects.size,4);
  const writes=f.sql.prepare('SELECT total_changes() n').get().n;
  await f.ok('seal',ref,head.seal);
  assert.equal(f.sql.prepare('SELECT total_changes() n').get().n,writes);
  await f.commit(ref);
  assert.equal((await f.ok('root',ref)).root,head.seal.root);
  for(const row of items.slice(0,9))assert.deepEqual((await f.ok('blocks',ref,{digests:[row.digest]})).blocks,[row]);
  assert.equal((await f.send('gzip-root',ref,{})).status,404);
});
