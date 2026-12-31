import test from 'node:test';
import assert from 'node:assert/strict';
import {createDecipheriv} from 'node:crypto';
import {binding, block, fixture, hash, root, scope, service} from './checkpoint-archive-fixture.mjs';

const changes = f => f.sql.prepare('SELECT total_changes() AS n').get().n;
const count = (f, table) => f.sql.prepare('SELECT count(*) AS n FROM checkpoint_archive_'+table).get().n;
const chunks = (rows, n) => Array.from({length: Math.ceil(rows.length/n)}, (_, i) => rows.slice(n*i,n*(i+1)));
const ns = service+'/'+scope;
const bucket = digest => parseInt(digest.slice(0,2),16) >>> 2;

function open(data) {
  const encrypted = Buffer.from(data,'base64');
  const decipher = createDecipheriv('aes-256-gcm',Buffer.alloc(32,7),encrypted.subarray(0,12));
  decipher.setAuthTag(encrypted.subarray(-16));
  return Buffer.concat([decipher.update(encrypted.subarray(12,-16)),decipher.final()]);
}

async function readAll(f, head, expected) {
  const restored = await f.ok('root',head);
  const packet = open(restored.root);
  assert.equal(hash(packet),head.digest);
  assert.deepEqual(JSON.parse(packet).descriptors,expected.map(({digest,bytes})=>({digest,bytes})));
  for (const group of chunks(expected,128)) {
    const response = await f.ok('blocks',head,{digests:group.map(row=>row.digest)});
    assert.equal(response.blocks.length,group.length);
    for (const [index,item] of response.blocks.entries()) {
      const raw = open(item.data);
      assert.equal(raw.length,group[index].bytes);
      assert.equal(hash(raw),group[index].digest);
      assert.equal(item.digest,group[index].digest);
    }
  }
}

test('4598-block heads reuse pages on replay, unchanged roots and sparse changes while restoring exact bytes',async t=>{
  const f=await fixture(t);
  // Digest fanout and 230 physical packs match the deployed shape. Short
  // plaintexts isolate membership costs from ciphertext transfer throughput.
  const source=Array.from({length:4598},(_,i)=>block('native shard '+i+' '+'.'.repeat(i%274)));
  let items=source.slice();
  let current=root(0,items);
  for (const group of chunks(items,20)) await f.ok('put',current.checkpoint,{blocks:group});
  const packs=count(f,'packs');
  assert.equal(packs,230);
  const first=changes(f);
  await f.ok('seal',current.checkpoint,current.seal);
  const coldRows=changes(f)-first;
  await f.commit(current.checkpoint);
  assert.equal(count(f,'root_pages'),64);
  assert.equal(count(f,'refs'),0);
  assert.equal(count(f,'pages'),64);
  const duplicate=changes(f), objects=f.bucket.objects.size;
  await f.ok('seal',current.checkpoint,{...current.seal,blocks:current.seal.blocks.slice().reverse()});
  assert.equal(changes(f)-duplicate,0);
  assert.equal(f.bucket.objects.size,objects);
  // A foreign block may share a physical pack and a digest-prefix bucket.
  // Only exact member digests may be restored.
  const kept=items[0];
  let foreign;
  for(let i=0;!foreign;i++){
    const candidate=block('unlisted '+i);
    if(bucket(candidate.digest)===bucket(hash('delta 2')))foreign=candidate;
  }
  const cold = current;
  const writes=[];
  for(let seq=1;seq<=8;seq++){
    const previous=current;
    let changed=null;
    if(seq%2===0){
      changed=block('delta '+seq);
      items=items.slice();
      items[seq]=changed;
    }
    current=root(seq,items);
    if(changed)await f.ok('put',current.checkpoint,{blocks:seq===2?[changed,foreign]:[changed]});
    const initial=changes(f);
    await f.ok('seal',current.checkpoint,current.seal);
    const logicalRows=changes(f)-initial;
    writes.push({sequence:seq,changed_blocks:Number(!!changed),logical_sqlite_rows:logicalRows});
    // total_changes() includes trigger writes but excludes separate B-tree index entries.
    assert.ok(logicalRows< (changed?440:160),JSON.stringify(writes));
    await f.commit(current.checkpoint,previous.checkpoint);
  }
  const packFor = digest => f.sql.prepare('SELECT pack FROM checkpoint_archive_blocks WHERE ns=? AND digest=?').get(ns,digest).pack;
  assert.equal(packFor(foreign.digest),packFor(hash('delta 2')));
  assert.equal(bucket(foreign.digest),bucket(hash('delta 2')));
  assert.equal(count(f,'roots'),9);
  assert.equal(count(f,'root_pages'),9*64);
  assert.ok(count(f,'pages')<=72);
  await f.denied('blocks',current.checkpoint,{digests:[kept.digest,foreign.digest]});
  await f.denied('blocks',current.checkpoint,{digests:[source[2].digest]});
  await f.denied('root',cold.checkpoint);
  const staged=count(f,'roots'), priorObjects=f.bucket.objects.size;
  const wrong=[...current.seal.blocks];
  wrong[3]={...wrong[3],bytes:wrong[3].bytes+1};
  await f.denied('seal',current.checkpoint,{...current.seal,blocks:wrong});
  assert.equal(count(f,'roots'),staged);
  assert.equal(f.bucket.objects.size,priorObjects);
  f.sql.exec('UPDATE checkpoint_archive_packs SET created=0; UPDATE checkpoint_archive_roots SET created=0');
  let collected;
  do {collected=await f.ok('collect',current.checkpoint)}while(collected.more);
  assert.equal(count(f,'roots'),2);
  assert.equal(count(f,'root_pages'),128);
  assert.ok(count(f,'pages')<=66);
  const dangling=f.sql.prepare('SELECT count(*) n FROM checkpoint_archive_page_packs x LEFT JOIN checkpoint_archive_packs p '
      +'ON p.key=x.pack WHERE p.key IS NULL OR p.retiring<>0').get().n;
  assert.equal(dangling,0);
  for(const {pack} of f.sql.prepare('SELECT DISTINCT pack FROM checkpoint_archive_page_packs').all()){
    assert.ok(await f.bucket.head(pack),pack);
  }
  await readAll(f,current.checkpoint,items);
  t.diagnostic(JSON.stringify({source_blocks:items.length,original_packs:packs,cold_seal_rows:coldRows,
    duplicate_seal_rows:0,writes,restored_blocks:items.length}));
});

test('legacy membership stays restorable and immutable across a compact seal and collection',async t=>{
  const f=await fixture(t), old=block('legacy private'), common=block('shared member'), other=block('compact');
  const first=root(0,[old,common]);
  await f.ok('put',first.checkpoint,{blocks:[old,common]});
  // Reconstruct the exact previous release's persisted R2 root and D1 rows.
  const pack=ns+'/pre-page-root';
  await f.bucket.put(pack,JSON.stringify({root:first.seal.root}));
  f.sql.prepare('INSERT INTO checkpoint_archive_packs(key,ns,created) VALUES(?,?,0)').run(pack,ns);
  f.sql.prepare('INSERT INTO checkpoint_archive_roots(ns,seq,digest,pack,created) VALUES(?,?,?,?,0)')
    .run(ns,0,first.checkpoint.digest,pack);
  for(const member of [old,common]) f.sql.prepare('INSERT INTO checkpoint_archive_refs VALUES(?,?,?,?)')
    .run(ns,0,first.checkpoint.digest,member.digest);
  await f.commit(first.checkpoint);
  const writes=changes(f), originalObjects=f.bucket.objects.size;
  await f.ok('seal',first.checkpoint,{...first.seal,blocks:first.seal.blocks.slice().reverse()});
  await f.denied('seal',first.checkpoint,{...first.seal,blocks:root(0,[common]).seal.blocks});
  assert.equal(changes(f),writes);
  assert.equal(f.bucket.objects.size,originalObjects);
  assert.equal(count(f,'compact_roots'),0);
  await readAll(f,first.checkpoint,[old,common]);
  const next=root(1,[common,other]);
  await f.ok('put',next.checkpoint,{blocks:[other]});
  await f.ok('seal',next.checkpoint,next.seal);
  await f.commit(next.checkpoint,first.checkpoint);
  await f.ok('collect',next.checkpoint);
  assert.equal(count(f,'refs'),2);
  await f.denied('blocks',next.checkpoint,{digests:[old.digest]});
  await readAll(f,next.checkpoint,[common,other]);
  const last=root(2,[other]);
  await f.ok('seal',last.checkpoint,last.seal);
  await f.commit(last.checkpoint,next.checkpoint);
  f.sql.exec('UPDATE checkpoint_archive_packs SET created=0;UPDATE checkpoint_archive_roots SET created=0');
  await f.ok('collect',last.checkpoint);
  assert.equal(count(f,'refs'),0);
  assert.equal(await f.bucket.head(pack),null);
  await readAll(f,last.checkpoint,[other]);
});

test('a collector wins a staged seal race without issuing a false durable receipt',async t=>{
  const f=await fixture(t), live=block('current'), staged=block('old staging');
  const first=root(0,[live]);
  await f.ok('put',first.checkpoint,{blocks:[live]});
  await f.ok('put',first.checkpoint,{blocks:[staged]});
  await f.ok('seal',first.checkpoint,first.seal);
  await f.commit(first.checkpoint);
  f.sql.exec('UPDATE checkpoint_archive_packs SET created=0; UPDATE checkpoint_archive_roots SET created=0');
  const next=root(1,[live,staged]);
  let started, resume;
  const atRoot=new Promise(r=>{started=r}),release=new Promise(r=>{resume=r});
  const put=f.bucket.put.bind(f.bucket);
  const pause=t.mock.method(f.bucket,'put',async(...args)=>{
    if(JSON.parse(args[1]).root){started();await release}
    return put(...args);
  });
  const pending=f.send('seal',next.checkpoint,next.seal);
  await atRoot;
  try{await f.ok('collect',first.checkpoint)}finally{resume()}
  const lost=await pending;
  assert.equal(lost.status,409);
  assert.notEqual(lost.body.durable,true);
  pause.mock.restore();
  assert.equal(count(f,'roots'),1);
  await readAll(f,first.checkpoint,[live]);
  await f.ok('put',next.checkpoint,{blocks:[staged]});
  await f.ok('seal',next.checkpoint,next.seal);
  // The legacy collector may see no rows in checkpoint_archive_refs for this
  // pack. A persistent SQLite trigger must still protect its physical custody.
  const oldCollector=f.sql.prepare('UPDATE checkpoint_archive_packs SET retiring=1 WHERE key IN '
    +'(SELECT pack FROM checkpoint_archive_blocks WHERE digest=? AND ns=?)').run(staged.digest,ns);
  assert.equal(oldCollector.changes,0);
  await f.commit(next.checkpoint,first.checkpoint);
  await readAll(f,next.checkpoint,[live,staged]);
});

test('competing seals increment page ownership once and preserve the winning exact membership', async t => {
  const f = await fixture(t);
  const first = block('first member');
  const second = block('other member');
  const content = root(0, [first]);
  await f.ok('put', content.checkpoint, {blocks:[first, second]});
  // Pause both staging writes before either request can index the root. Release
  // the matching signer first, then its conflicting competitor.
  const queued = [];
  const put = f.bucket.put.bind(f.bucket);
  const firstStaged = Promise.withResolvers();
  const bothStaged = Promise.withResolvers();
  const intercept = t.mock.method(f.bucket, 'put', async (key, value, options) => {
    if (JSON.parse(value).root) {
      const parked = Promise.withResolvers();
      queued.push(parked);
      if (queued.length === 1) firstStaged.resolve();
      if (queued.length === 2) bothStaged.resolve();
      await parked.promise;
    }
    return put(key, value, options);
  });
  const good = f.send('seal', content.checkpoint, content.seal);
  await firstStaged.promise;
  const bad = f.send('seal', content.checkpoint, {...content.seal, blocks:[{digest:second.digest, bytes:second.bytes}]});
  await bothStaged.promise;
  queued[0].resolve();
  const goodReply = await good;
  queued[1].resolve();
  const badReply = await bad;
  assert.equal(goodReply.status,200);
  assert.equal(badReply.status,409);
  assert.equal(count(f,'compact_roots'),1);
  assert.equal(count(f,'root_pages'),1);
  assert.equal(f.sql.prepare('SELECT SUM(uses) AS n FROM checkpoint_archive_pages').get().n,1);
  await f.commit(content.checkpoint);
  await readAll(f,content.checkpoint,[first]);
  await f.denied('blocks',content.checkpoint,{digests:[second.digest]});
  intercept.mock.restore();
  const next = root(1,[first,second]);
  const twins = await Promise.all([f.send('seal',next.checkpoint,next.seal), f.send('seal',next.checkpoint,next.seal)]);
  assert.deepEqual(twins.map(reply=>reply.status),[200,200]);
  assert.equal(count(f,'compact_roots'),2);
  assert.equal(f.sql.prepare('SELECT SUM(uses) AS n FROM checkpoint_archive_pages').get().n,count(f,'root_pages'));
  await f.commit(next.checkpoint,content.checkpoint);
  await readAll(f,next.checkpoint,[first,second]);
});

if (process.env.ARCHIVE_BASELINE_MODULE) {
  // Set to the absolute path of the deployed previous checkout's original
  // checkpoint-archive.mjs to compare the same API and SQL without copying it.
  const {checkpointArchive: legacy} = await import(process.env.ARCHIVE_BASELINE_MODULE);
  test('previous release write counts and rollback compatibility on the same physical store', async t => {
    const f = await fixture(t,legacy);
    const source = Array.from({length:4598},(_,i)=>block('native shard '+i+' '+'.'.repeat(i%274)));
    let items = source.slice();
    let current = root(0,items);
    for (const group of chunks(items,20)) await f.ok('put',current.checkpoint,{blocks:group});
    const before = changes(f);
    await f.ok('seal',current.checkpoint,current.seal);
    const coldRows = changes(f)-before;
    await f.commit(current.checkpoint);
    const replay = changes(f);
    await f.ok('seal',current.checkpoint,current.seal);
    const replayRows = changes(f)-replay;
    const writes = [];
    for(let sequence=1;sequence<=8;sequence++) {
      const previous = current;
      let changed;
      if(sequence%2===0) {
        changed = block('delta '+sequence);
        items = items.slice();
        items[sequence] = changed;
      }
      current = root(sequence,items);
      if(changed) await f.ok('put',current.checkpoint,{blocks:[changed]});
      const start = changes(f);
      await f.ok('seal',current.checkpoint,current.seal);
      writes.push(changes(f)-start);
      await f.commit(current.checkpoint,previous.checkpoint);
    }
    assert.ok(writes.every(n=>n>=4598));
    t.diagnostic(JSON.stringify({source_blocks:items.length,legacy_cold_rows:coldRows,legacy_replay_rows:replayRows,legacy_seal_rows:writes}));
    const {checkpointArchive: compact} = await import('../lib/checkpoint-archive.mjs');
    const modern = async (op,head,fields={}) => {
      const response = await f.send(op,head,fields,undefined,compact);
      assert.equal(response.status,200,JSON.stringify(response.body));
      return response.body;
    };
    const legacyRead = await modern('blocks',current.checkpoint,{digests:[items[0].digest]});
    assert.equal(hash(open(legacyRead.blocks[0].data)),items[0].digest);
    const next = root(9,items);
    await modern('seal',next.checkpoint,next.seal);
    await f.commit(next.checkpoint,current.checkpoint);
    const oldRead = await f.send('blocks', next.checkpoint,{digests:[items[0].digest]});
    assert.equal(oldRead.status,404);
    f.sql.exec('UPDATE checkpoint_archive_packs SET created=0; UPDATE checkpoint_archive_roots SET created=0');
    let sweep;
    do { sweep = await f.ok('collect',next.checkpoint); } while(sweep.more);
    assert.equal(count(f,'roots'),2);
    const forward = await modern('blocks',next.checkpoint,{digests:[items[0].digest,items[4597].digest]});
    assert.deepEqual(forward.blocks.map(row=>hash(open(row.data))),[items[0].digest,items[4597].digest]);
  });
}

test('cold page pins use the namespace and exact digest for each block lookup', async t => {
  const {establishMembership, membershipPages} = await import('../lib/checkpoint-membership.mjs');
  const f = await fixture(t);
  const item = block('check pin plan');
  const head = root(0,[item]);
  await f.ok('put', head.checkpoint, {blocks:[item]});
  const membership = await membershipPages(new Map([[item.digest,item.bytes]]));
  let packPlan;
  const planner = {
    prepare(sql) {
      return {bind(...params) {
        if (sql.includes('INSERT OR IGNORE INTO checkpoint_archive_page_packs')) {
          packPlan = f.sql.prepare('EXPLAIN QUERY PLAN '+sql).all(...params).map(row=>row.detail);
        }
        return {all: async () => ({results:[]})};
      }};
    },
    async batch(commands) { return commands.map(() => ({meta:{changes:1}})); }
  };
  await establishMembership(planner,ns,head.checkpoint,'plan-only pack',membership,new Set());
  assert.ok(packPlan?.some(detail=>/SEARCH b USING .*\(ns=\? AND digest=\?\)/.test(detail)),JSON.stringify(packPlan));
});

test('idle collection checks the retiring pack index without scanning live block IDs', async t => {
  const f = await fixture(t);
  const item = block('only live archive data');
  const head = root(0,[item]);
  await f.ok('put',head.checkpoint,{blocks:[item]});
  await f.ok('seal',head.checkpoint,head.seal);
  await f.commit(head.checkpoint);
  const prepare = f.sql.prepare.bind(f.sql);
  let cleanup;
  t.mock.method(f.sql,'prepare',sql=>{
    if (sql.startsWith('DELETE FROM checkpoint_archive_blocks ')) cleanup=sql;
    return prepare(sql);
  });
  const result = await f.ok('collect',head.checkpoint);
  assert.equal(result.collected,0);
  assert.ok(cleanup);
  const plan = prepare('EXPLAIN QUERY PLAN '+cleanup).all(ns,ns).map(row=>row.detail);
  assert.ok(plan.some(detail=>detail.includes('checkpoint_archive_blocks_pack (pack=?)')),JSON.stringify(plan));
  await readAll(f,head.checkpoint,[item]);
});

test('one D1 preflight reserves both packs before R2 and one publication commits the exact root', async t => {
  const f=await fixture(t), first=block('prior member'), base=root(0,[first]);
  await f.ok('put',base.checkpoint,{blocks:[first]});
  await f.ok('seal',base.checkpoint,base.seal);
  await f.commit(base.checkpoint);
  const delta=Array.from({length:6},(_,i)=>block(Buffer.alloc(230000,i+1)));
  const items=[first,...delta], next=root(1,items);
  const calls=[], prepare=f.db.prepare.bind(f.db), batch=f.db.batch.bind(f.db), put=f.bucket.put.bind(f.bucket);
  t.mock.method(f.db,'prepare',sql=>{
    const stmt=prepare(sql);
    for(const method of ['first','all','run']){
      const original=stmt[method].bind(stmt);
      stmt[method]=(...args)=>{calls.push(method);return original(...args)};
    }
    return stmt;
  });
  t.mock.method(f.db,'batch',statements=>{calls.push('batch');return batch(statements)});
  t.mock.method(f.bucket,'put',(key,data,options)=>{
    assert.equal(f.sql.prepare('SELECT retiring FROM checkpoint_archive_packs WHERE key=?').get(key)?.retiring,0);
    assert.equal(count(f,'roots'),1);
    calls.push('R2');
    return put(key,data,options);
  });
  const seal=()=>f.send('seal-delta',next.checkpoint,{...next.seal,delta});
  function stages(reply){
    assert.equal(reply.status,200);
    return reply.headers.get('Server-Timing').split(', ').map(metric=>{
      const match=/^([a-z0-9]+);dur=([0-9]+\.[0-9])$/.exec(metric);
      assert.ok(match,metric);
      return match[1];
    });
  }
  assert.deepEqual(stages(await seal()),['placement','prepare','membership','reserve','r2','commit']);
  assert.deepEqual(calls,['batch','R2','R2','R2','batch']);
  const writes=changes(f), objects=f.bucket.objects.size;
  calls.length=0;
  assert.deepEqual(stages(await seal()),['placement','prepare','membership','reserve']);
  assert.deepEqual(calls,['batch']);
  assert.equal(changes(f),writes);
  assert.equal(f.bucket.objects.size,objects);
  await f.commit(next.checkpoint,base.checkpoint);
  assert.equal((await f.ok('root',next.checkpoint)).root,next.seal.root);
  for(const rows of chunks(items,3)){
    const got=await f.ok('blocks',next.checkpoint,{digests:rows.map(r=>r.digest)});
    assert.deepEqual(got.blocks.map(row=>hash(open(row.data))),rows.map(row=>row.digest));
  }
});

test('stale, conflicting and cross-scope seals reserve no packs or encrypted objects', async t => {
  const f=await fixture(t), first=block('first head'), next=block('next head');
  const prior=root(1,[first]), live=root(2,[first,next]);
  await f.ok('seal-delta',prior.checkpoint,{...prior.seal,delta:[first]});
  await f.commit(prior.checkpoint);
  await f.ok('seal-delta',live.checkpoint,{...live.seal,delta:[next]});
  await f.commit(live.checkpoint,prior.checkpoint);
  const before=changes(f), objects=f.bucket.objects.size;
  for(const [checkpoint,extra] of [
    [prior.checkpoint, {}],
    [{...live.checkpoint,digest:'1'.repeat(64)}, {}],
    [live.checkpoint, {scope_digest:'2'.repeat(64)}]
  ]){
    const reply=await f.send('seal-delta',checkpoint,{...live.seal,delta:[next],...extra});
    assert.equal(reply.status,409);
    assert.equal(reply.headers.has('Server-Timing'),false);
  }
  assert.equal(changes(f),before);
  assert.equal(f.bucket.objects.size,objects);
  await readAll(f,live.checkpoint,[first,next]);
});

test('collection during R2 may evict a cached page while its exact blocks still permit a seal', async t => {
  const f=await fixture(t), live=block('live head'), base=root(0,[live]), offered=block('still staged');
  await f.ok('put',base.checkpoint,{blocks:[live,offered]});
  await f.ok('seal',base.checkpoint,base.seal);
  await f.commit(base.checkpoint);
  let missing=block('absent');
  while(bucket(offered.digest)===bucket(missing.digest))missing=block(missing.digest);
  const incomplete=root(1,[offered,missing]);
  const denied=await f.send('seal',incomplete.checkpoint,incomplete.seal);
  assert.equal(denied.status,409);
  assert.equal(f.sql.prepare('SELECT count(*) n FROM checkpoint_archive_pages WHERE uses=0').get().n,1);
  const next=root(2,[offered]);
  const put=f.bucket.put.bind(f.bucket);
  t.mock.method(f.bucket,'put',async(...args)=>{
    await f.ok('collect',base.checkpoint);
    assert.equal(f.sql.prepare('SELECT count(*) n FROM checkpoint_archive_pages WHERE uses=0').get().n,0);
    return put(...args);
  });
  await f.ok('seal',next.checkpoint,next.seal);
  await f.commit(next.checkpoint,base.checkpoint);
  await readAll(f,next.checkpoint,[offered]);
});

// Real incident shape: 13,016 referenced blocks and a 4.246 MB root envelope.
test('large legacy seal restores exact witnessed root without changing other operation bounds',async t=>{
  const f=await fixture(t);
  const rows=Array.from({length:13016},(_,i)=>block('neutral shard '+i));
  const descriptors=rows.map(({digest,bytes})=>({digest,bytes}));
  // Neutral bytes match the observed wire scale, never copy live state.
  let raw=Buffer.alloc(2280000,42), head={service_id:service,sequence:0,digest:hash(raw)};
  let seal={root:block(raw).data,blocks:descriptors};
  const size=()=>Buffer.byteLength(JSON.stringify({binding,scope_digest:scope,checkpoint:head,...seal}));
  if(size()<4246158){raw=Buffer.alloc(raw.length+Math.ceil((4246158-size())*3/4)+3,42);head={...head,digest:hash(raw)};seal={...seal,root:block(raw).data};}
  assert.ok(size()>=4246158&&size()<16*1024*1024);
  for(const group of chunks(rows,256))await f.ok('put',head,{blocks:group});
  await f.ok('seal',head,seal);
  await f.commit(head);
  assert.equal((await f.ok('root',head)).root,seal.root);
  assert.deepEqual((await f.ok('blocks',head,{digests:[rows[0].digest,rows.at(-1).digest]})).blocks,[rows[0],rows.at(-1)]);
  const oversize=await f.send('put',head,{blocks:[],padding:'x'.repeat(4*1024*1024)});assert.equal(oversize.status,413);
});
