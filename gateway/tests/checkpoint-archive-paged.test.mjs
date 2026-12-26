import assert from 'node:assert/strict';
import test from 'node:test';
import {fixture,block,hash,service,binding,scope} from './checkpoint-archive-fixture.mjs';

const chunks=(rows,n)=>Array.from({length:Math.ceil(rows.length/n)},(_,i)=>rows.slice(i*n,(i+1)*n));
const digest=value=>hash(JSON.stringify(value));
function plan(rows,root){
 const members=rows.map(({digest,bytes})=>[digest,bytes]).sort(([a],[b])=>a<b?-1:a>b?1:0);
 const membership=chunks(members,512),ciphertext=chunks(root,512*1024);
 const stage={members_count:members.length,members_pages:membership.length,members_hash:digest(members),
  root_bytes:root.length,root_pages:ciphertext.length,root_hash:digest(root),
  members_hashes:membership.map(digest),root_hashes:ciphertext.map(digest)};
 const pages=[...membership.map((data,index)=>['members',index,data,digest(data)]),
  ...ciphertext.map((data,index)=>['root',index,data,digest(data)])];
 const groups=[];let current=[],size=0;
 for(const page of pages){const n=Buffer.byteLength(JSON.stringify(page))+2;if(current.length&&size+n>3*1024*1024){groups.push(current);current=[];size=0;}current.push(page);size+=n;}
 if(current.length)groups.push(current);
 stage.pack_hashes=groups.map(digest);
 const packs=groups.map((parts,index)=>({stage,index,parts,hash:digest(parts)}));
 return {stage,pages,packs};
}

test('paged authenticated seal bounds actual-scale and larger root transports and restores exact legacy bytes',async t=>{
 const f=await fixture(t);
 let previous=null;
 for(const [sequence,count,size] of [[0,13016,2320000],[1,26000,4100000]]){
  const rows=Array.from({length:count},(_,i)=>block('neutral shard '+i));
  const raw=Buffer.alloc(size,42+sequence),ref={service_id:service,sequence,digest:hash(raw)};
  const root=block(raw).data, {stage,pages,packs}=plan(rows,root);
  const legacy={binding,scope_digest:scope,checkpoint:ref,root,blocks:rows.map(({digest,bytes})=>({digest,bytes}))};
  assert.ok(Buffer.byteLength(JSON.stringify(legacy))>4246158);
  for(const group of chunks(rows,256))await f.ok('put',ref,{blocks:group});
  assert.equal((await f.send('seal-paged',ref,{stage})).status,409);
  const first=packs[0],last=packs.at(-1);
  assert.equal((await f.send('seal-page',ref,first,'bad')).status,401);
  assert.equal((await f.send('seal-page',ref,{...first,binding:{...binding,grant_token:'stale'}})).status,409);
  assert.equal((await f.send('seal-page',ref,{...first,parts:[...first.parts].reverse()})).status,400);
  assert.equal((await f.send('seal-page',ref,{...first,hash:'0'.repeat(64)})).status,400);
  assert.equal((await f.send('seal-page',ref,{...first,index:1})).status,400);
  assert.equal((await f.send('seal-page',ref,{...last,index:stage.pack_hashes.length})).status,400);
  for(const pack of packs.slice(0,-1).reverse()){
   assert.ok(Buffer.byteLength(JSON.stringify(pack))<4*1024*1024);
   assert.deepEqual(await f.ok('seal-page',ref,pack),{staged:true,index:pack.index,hash:pack.hash});
  }
  await f.ok('seal-page',ref,first);
  assert.equal((await f.send('seal-paged',ref,{stage})).status,409);
  await f.ok('seal-page',ref,last);
  const incorrect={...stage,members_hash:'0'.repeat(64)};
  assert.equal((await f.send('seal-paged',ref,{stage:incorrect})).status,409);
  assert.equal((await f.send('seal-paged',ref,{stage,scope_digest:'0'.repeat(64)})).status,409);
  assert.equal((await f.send('seal-paged',{...ref,digest:'0'.repeat(64)},{stage})).status,409);
  assert.equal((await f.send('seal-paged',ref,{stage:{...stage,pack_hashes:[...stage.pack_hashes].reverse()}})).status,409);
  assert.ok((await f.ok('seal-paged',ref,{stage})).paged_seal);
  // Exact replay does not rewrite the committed archive.
  assert.equal((await f.ok('seal-paged',ref,{stage})).durable,true);
  assert.equal((await f.send('root',ref,{})).status,409);
  await f.commit(ref,previous);
  assert.equal((await f.ok('root',ref)).root,root);
  const info=await f.ok('root-info',ref);
  assert.deepEqual(info,{root_bytes:root.length,root_hash:digest(root),root_pages:stage.root_pages});
  const restored=[];
  for(let index=0;index<info.root_pages;index++){
   const page=await f.ok('root-page',ref,{index});
   assert.equal(page.index,index);assert.equal(digest(page.data),page.hash);
   restored.push(page.data);
  }
  assert.equal(restored.join(''),root);
  assert.equal((await f.send('root-page',ref,{index:info.root_pages})).status,400);
  assert.deepEqual((await f.ok('blocks',ref,{digests:[rows[0].digest,rows.at(-1).digest]})).blocks.map(x=>x.digest),[rows[0].digest,rows.at(-1).digest]);
  if(previous)assert.equal((await f.send('root-info',previous,{})).status,409);
  previous=ref;
  t.diagnostic(JSON.stringify({count,root_bytes:root.length,legacy_bytes:Buffer.byteLength(JSON.stringify(legacy)),transport_pages:pages.length,packs:packs.length,max_pack_bytes:Math.max(...packs.map(x=>Buffer.byteLength(JSON.stringify(x)))),max_page_bytes:Math.max(...pages.map(x=>Buffer.byteLength(JSON.stringify(x))))}));
 }
});

test('paged staging rejects duplicate membership across packs and does not publish partial roots',async t=>{
 const f=await fixture(t);
 const row=block('neutral duplicate'),raw=Buffer.alloc(600000,11),ref={service_id:service,sequence:0,digest:hash(raw)};
 const {stage,pages}=plan([row],block(raw).data);
 await f.ok('put',ref,{blocks:[row]});
 const groups=[[pages[0]],[pages[0],...pages.slice(1)]];
 stage.pack_hashes=groups.map(digest);
 for(let index=0;index<groups.length;index++){
  const parts=groups[index];
  await f.ok('seal-page',ref,{stage,index,parts,hash:digest(parts)});
 }
 assert.equal((await f.send('seal-paged',ref,{stage})).status,409);
 assert.equal(f.sql.prepare('SELECT count(*) n FROM checkpoint_archive_roots').get().n,0);
 assert.equal(f.sql.prepare('SELECT count(*) n FROM checkpoint_archive_root_pages').get().n,0);
 const duplicate=[pages[0],pages[0]];
 const bad={...stage,pack_hashes:[digest(duplicate)]};
 assert.equal((await f.send('seal-page',ref,{stage:bad,index:0,parts:duplicate,hash:digest(duplicate)})).status,400);
});
