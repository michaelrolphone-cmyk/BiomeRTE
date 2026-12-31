// The witness selects the recoverable head. R2 holds encrypted bytes only.
// Unique pack keys make collection and concurrent re-uploads independent.
import {gatewayErrorKind} from './diagnostics.mjs';
import {authorizedBlocks, collectUnusedPages, establishMembership, membershipPages, membershipSchema, previousSeal, reserveSeal} from './checkpoint-membership.mjs';
const batchBytes=1024*1024, blockBytes=256*1024, graceSeconds=3600;
// Transitional root-only headroom while authenticated paged seals are added.
const sealRootBytes=16*batchBytes;
const schemas=new WeakMap();
const validDigest=value=>typeof value==='string'&&/^[0-9a-f]{64}$/.test(value);
const validId=value=>typeof value==='string'&&/^[A-Za-z0-9_.:-]{1,128}$/.test(value);
const fail=(status,message)=>{throw Object.assign(new Error(message),{status})};
const respond=(value,status=200)=>Response.json(value,{status,headers:{'cache-control':'no-store'}});
const fields=['service_id','manifest_revision','worker_id','worker_incarnation','boot_epoch','grant_token'];
const operations=new Set(['missing','put','seal','seal-delta','seal-page','seal-paged','root','root-info','root-page','blocks','collect']);

async function prepare(db){
 let promise=schemas.get(db);
 if(!promise){
  const statements=[
   'CREATE TABLE IF NOT EXISTS checkpoint_archive_packs (key TEXT PRIMARY KEY, ns TEXT NOT NULL, created INTEGER NOT NULL, retiring INTEGER NOT NULL DEFAULT 0)',
   'CREATE INDEX IF NOT EXISTS checkpoint_archive_gc ON checkpoint_archive_packs(ns,retiring,created)',
   'CREATE TABLE IF NOT EXISTS checkpoint_archive_blocks (ns TEXT NOT NULL,digest TEXT NOT NULL,bytes INTEGER NOT NULL,pack TEXT NOT NULL,PRIMARY KEY(ns,digest))',
   'CREATE INDEX IF NOT EXISTS checkpoint_archive_blocks_pack ON checkpoint_archive_blocks(pack)',
   'CREATE TABLE IF NOT EXISTS checkpoint_archive_roots (ns TEXT NOT NULL,seq INTEGER NOT NULL,digest TEXT NOT NULL,pack TEXT NOT NULL,created INTEGER NOT NULL,PRIMARY KEY(ns,seq,digest))',
   'CREATE INDEX IF NOT EXISTS checkpoint_archive_root_pack ON checkpoint_archive_roots(pack)',
   'CREATE TABLE IF NOT EXISTS checkpoint_archive_refs (ns TEXT NOT NULL,seq INTEGER NOT NULL,root TEXT NOT NULL,digest TEXT NOT NULL,PRIMARY KEY(ns,seq,root,digest))',
   'CREATE INDEX IF NOT EXISTS checkpoint_archive_ref_lookup ON checkpoint_archive_refs(ns,digest)',
   `CREATE TRIGGER IF NOT EXISTS checkpoint_archive_remove_refs AFTER DELETE ON checkpoint_archive_roots
    BEGIN DELETE FROM checkpoint_archive_refs WHERE ns=OLD.ns AND seq=OLD.seq AND root=OLD.digest; END`,
   ...membershipSchema
  ];
  promise=db.batch(statements.map(query=>db.prepare(query)));schemas.set(db,promise);
 }
 try{await promise}catch(error){schemas.delete(db);throw error}
}

async function principal(req,env){
 if(req.method!=='POST')fail(405,'POST required');
 if(new URL(req.url).protocol!=='https:'||req.headers.has('Origin'))fail(403,'Private HTTPS required');
 const token=/^Bearer ([a-f0-9]{64})$/.exec(req.headers.get('Authorization')??'')?.[1];
 if(!token)fail(401,'Coordinator authentication required');
 if(!env.STREAM_ROUTER_SECRET)fail(503,'Archive authentication unavailable');
 const utf8=new TextEncoder();
 const key=await crypto.subtle.importKey('raw',utf8.encode(env.STREAM_ROUTER_SECRET),{name:'HMAC',hash:'SHA-256'},false,['verify']);
 const raw=Uint8Array.from(token.match(/../g),byte=>parseInt(byte,16));
 if(!await crypto.subtle.verify('HMAC',key,raw,utf8.encode('biomerte/service-coordinator/v1')))fail(401,'Coordinator authentication required');
}

async function body(req,op,compressed){
 // Only checkpoint root seals increase. Other operations retain their existing limit;
 // sparse seals retain the three-MiB envelope allowance and independent pack checks.
 const limit=op==='seal-delta'?sealRootBytes+3*batchBytes:op==='seal'?sealRootBytes:4*batchBytes;
 let stream=req.body;
 if(!stream)fail(400,'JSON body required');
 if(compressed){
  if(req.headers.get('Content-Type')!=='application/gzip'||typeof DecompressionStream==='undefined')fail(415,'Gzip body required');
  let received=0;
  stream=stream.pipeThrough(new TransformStream({transform(chunk,controller){
   received+=chunk.byteLength;
   if(received>limit)fail(413,'Archive request too large');
   controller.enqueue(chunk);
  }})).pipeThrough(new DecompressionStream('gzip'));
 }
 const reader=stream.getReader();
 let count=0,text='';
 const decoder=new TextDecoder('utf-8',{fatal:true});
 try{
  while(true){
   const {done,value}=await reader.read();if(done)break;
   count+=value.length;
   if(count>limit){await reader.cancel();fail(413,'Archive request too large')}
   text+=decoder.decode(value,{stream:true});
  }
  const value=JSON.parse(text+decoder.decode());
  if(count>sealRootBytes&&op==='seal-delta'){
   const rootEnvelope={...value,delta:[]};
   if(new TextEncoder().encode(JSON.stringify(rootEnvelope)).byteLength>sealRootBytes)
    fail(413,'Archive root request too large');
  }
  return value;
 }catch(error){if(error.status)throw error;fail(400,'Invalid JSON')}
}

function envelope(value){
 const {binding,scope_digest:scope,checkpoint:ref}=value??{};
 if(!validDigest(scope)||!validId(ref?.service_id)||ref.service_id!==binding?.service_id||
    !Number.isSafeInteger(ref.sequence)||ref.sequence<0||!validDigest(ref.digest)||
    !binding||Object.keys(binding).length!==fields.length||
    !fields.every(field=>typeof binding[field]==='string'&&binding[field].length>0&&binding[field].length<=512))
  fail(400,'Current binding and exact checkpoint reference required');
 return {binding,scope,ref,ns:ref.service_id+'/'+scope};
}

async function validate(req,env,binding){
 const origin=new URL(env.SERVICE_AUTHORITY_ORIGIN);
 if(origin.protocol!=='https:'||origin.username||origin.password||origin.pathname!=='/'||origin.search||origin.hash)
  fail(503,'Archive placement unavailable');
 const response=await fetch(origin.origin+'/api/service-coordinator/validate-preparation',{
  method:'POST',headers:{Authorization:req.headers.get('Authorization'),'content-type':'application/json'},
  body:JSON.stringify(binding),signal:AbortSignal.timeout(3000),redirect:'manual'});
 if(!response.ok)fail(503,'Archive placement unavailable');
 const result=await response.json();
 if(result.valid!==true||result.boot_epoch!==binding.boot_epoch||!(result.lease_ttl_s>0))fail(409,'Stale archive binding');
}

function digests(list){
 if(!Array.isArray(list)||list.length>256||!list.every(validDigest)||new Set(list).size!==list.length)
  fail(400,'Invalid archive digest batch');
 return list;
}
function blockSize(row){
 if(!row||!validDigest(row.digest)||!Number.isInteger(row.bytes)||row.bytes<=0||row.bytes>blockBytes)
  fail(400,'Invalid block descriptor');
}
function encrypted(data,expected){
 if(typeof data!=='string'||!data.length||data.length%4!==0||/[^A-Za-z0-9+/=]/.test(data))
  fail(400,'Invalid encrypted payload');
 let size;try{size=atob(data).length}catch{fail(400,'Invalid encrypted payload')}
 if(size<28||(expected!==undefined&&size!==expected+28))fail(400,'Invalid encrypted payload length');
}
const packKey=ns=>'controller-checkpoint/v1/'+ns+'/'+crypto.randomUUID();
const writePack=(env,key,pack)=>env.JOURNAL_ARCHIVE.put(key,JSON.stringify(pack),
 {httpMetadata:{contentType:'application/json'}});
const statement=(db,sql,...args)=>db.prepare(sql).bind(...args);
const lookup=(db,ns,list)=>statement(db,'SELECT digest,bytes,pack FROM checkpoint_archive_blocks WHERE ns=? AND digest IN (SELECT value FROM json_each(?))',ns,JSON.stringify(list)).all();
const registerBlocks=(db,ns,key,blocks)=>statement(db,`INSERT OR IGNORE INTO checkpoint_archive_blocks(ns,digest,bytes,pack)
 SELECT ?,j.value->>'$.digest',j.value->>'$.bytes',p.key FROM json_each(?) j JOIN checkpoint_archive_packs p ON p.key=? AND p.retiring=0`,
 ns,JSON.stringify(blocks.map(({digest,bytes})=>({digest,bytes}))),key);
async function rowsFrom(env,key){
 const object=await env.JOURNAL_ARCHIVE.get(key);
 if(!object)fail(503,'Archived bytes unavailable');
 return JSON.parse(await object.text());
}

function validateBlockBatch(blocks){
 if(!Array.isArray(blocks)||!blocks.length||blocks.length>256)fail(400,'Invalid archive block batch');
 let size=0;
 for(const row of blocks){blockSize(row);size+=row.bytes;encrypted(row.data,row.bytes)}
 if(size>batchBytes)fail(413,'Archive block batch too large');
 return digests(blocks.map(row=>row.digest));
}
async function storeBlocks(env,ns,blocks,wanted=validateBlockBatch(blocks)){
 const known=await lookup(env.DB,ns,wanted);
 const sizes=new Map(known.results.map(row=>[row.digest,row.bytes]));
 if(blocks.some(row=>sizes.has(row.digest)&&sizes.get(row.digest)!==row.bytes))fail(409,'Block size conflict');
 const fresh=blocks.filter(row=>!sizes.has(row.digest));
 if(fresh.length){
  const key=packKey(ns);
  await statement(env.DB,'INSERT INTO checkpoint_archive_packs(key,ns,created) VALUES(?,?,unixepoch())',key,ns).run();
  await writePack(env,key,fresh.map(({bytes,digest,data})=>({bytes,digest,data})));
  await registerBlocks(env.DB,ns,key,fresh).run();
 }
 const found=await lookup(env.DB,ns,wanted),byId=new Map(found.results.map(row=>[row.digest,row.bytes]));
 if(!blocks.every(row=>byId.get(row.digest)===row.bytes))fail(409,'Incomplete archive block receipt');
 return {durable:true,digests:wanted};
}

async function seal(env,ns,ref,scope,record,root,blocks,delta,packLimit,paged=false){
 encrypted(root);
 if(!Array.isArray(blocks)||!paged&&blocks.length>24000)fail(400,'Invalid archive root');
 const unique=new Map();
 for(const row of blocks){
  blockSize(row);
  if(unique.has(row.digest)&&unique.get(row.digest)!==row.bytes)fail(400,'Conflicting archive block sizes');
  unique.set(row.digest,row.bytes);
 }
 const deltaPacks=[];
 if(delta!==undefined){
  if(!Array.isArray(delta)||!delta.length||delta.length>256)fail(400,'Invalid archive delta');
  digests(delta.map(row=>row?.digest));
  let pack=[],size=0;
  for(const row of delta){
   blockSize(row);
   if(unique.get(row.digest)!==row.bytes)fail(400,'Delta outside checkpoint membership');
   if(size+row.bytes>batchBytes){deltaPacks.push(pack);pack=[];size=0}
   pack.push(row);size+=row.bytes;
  }
  deltaPacks.push(pack);
  if(deltaPacks.length>packLimit)fail(413,'Archive delta exceeds negotiated pack count');
  for(const rows of deltaPacks)validateBlockBatch(rows);
 }
 const db=env.DB,membership=await membershipPages(unique);
 record('membership');
 const keys=Array.from({length:1+deltaPacks.length},()=>packKey(ns));
 let {matches,existing}=await reserveSeal(db,ns,ref,unique,membership,keys,env.DURABLE_WITNESS_ID??'biomerte-services',scope);
 record('reserve');
 if(matches===null){
  // Keep the legacy R2 layouts. A sparse seal can register the uploaded
  // blocks in the same transaction that validates their sizes and pins them.
  const packs=deltaPacks.map(rows=>rows.map(({bytes,digest,data})=>({bytes,digest,data})));
  await Promise.all([{root},...packs].map((pack,i)=>writePack(env,keys[i],pack)));
  record('r2');
  const [key,...deltaKeys]=keys;
  const writes=deltaPacks.map((rows,index)=>registerBlocks(db,ns,deltaKeys[index],rows));
  if(!await establishMembership(db,ns,ref,key,membership,existing,writes)){
   matches=await previousSeal(db,ns,ref,unique,membership);
   if(matches===null)fail(409,'Checkpoint blocks are missing');
  }
  record('commit');
 }
 if(matches===false)fail(409,'Conflicting archive seal');
 return {durable:true,checkpoint:ref,sparse_seal:true,two_pack_seal:true,gzip_three_pack:typeof DecompressionStream!=='undefined',paged_seal:true,legacy_seal_bytes:sealRootBytes};
}



const pageMembers=512, rootPageBytes=512*1024;
const hashJSON=async value=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify(value)))),x=>x.toString(16).padStart(2,'0')).join('');
function stageEnvelope(value,binding,ns,ref){
 const s=value.stage;
 if(!s||Object.keys(s).length!==9||!validDigest(s.members_hash)||!validDigest(s.root_hash)||
  !Number.isSafeInteger(s.members_count)||s.members_count<0||
  !Number.isSafeInteger(s.root_bytes)||s.root_bytes<28||s.root_bytes%4!==0||
  s.members_pages!==Math.ceil(s.members_count/pageMembers)||s.root_pages!==Math.ceil(s.root_bytes/rootPageBytes)||
  !Array.isArray(s.members_hashes)||s.members_hashes.length!==s.members_pages||!s.members_hashes.every(validDigest)||
  !Array.isArray(s.root_hashes)||s.root_hashes.length!==s.root_pages||!s.root_hashes.every(validDigest)||
  !Array.isArray(s.pack_hashes)||!s.pack_hashes.length||!s.pack_hashes.every(validDigest))
  fail(400,'Exact paged seal manifest required');
 return hashJSON([ns,ref.sequence,ref.digest,fields.map(k=>binding[k]),s.members_count,s.members_hash,s.members_pages,s.root_bytes,s.root_hash,s.root_pages,s.members_hashes,s.root_hashes,s.pack_hashes]);
}
function pagedPart(stage,kind,index,data){
 const members=kind==='members';
 if(!members&&kind!=='root')fail(400,'Invalid archive page kind');
 const count=members?stage.members_pages:stage.root_pages;
 const total=members?stage.members_count:stage.root_bytes, width=members?pageMembers:rootPageBytes;
 if(!Number.isSafeInteger(index)||index<0||index>=count)fail(400,'Invalid archive page index');
 const expected=Math.min(width,total-index*width);
 if(members){
  if(!Array.isArray(data)||data.length!==expected)fail(400,'Invalid membership page length');
  let previous='';
  for(const row of data){
   if(!Array.isArray(row)||row.length!==2)fail(400,'Invalid membership page row');
   blockSize({digest:row[0],bytes:row[1]});
   if(row[0]<=previous)fail(400,'Unordered or duplicate membership page');
   previous=row[0];
  }
 }else if(typeof data!=='string'||data.length!==expected||/[^A-Za-z0-9+/=]/.test(data)||index+1<count&&data.includes('='))
  fail(400,'Invalid encrypted root page');
}

const stageKey=(ns,id,index,digest)=>'controller-checkpoint/v1/'+ns+'/stage/'+id+'/'+index+'/'+digest;
function validatedPack(stage,index,parts,hash){
 if(!Number.isSafeInteger(index)||index<0||index>=stage.pack_hashes.length||hash!==stage.pack_hashes[index]||
  !Array.isArray(parts)||!parts.length)fail(400,'Invalid archive page pack');
 const local=new Set();
 for(const row of parts){
  if(!Array.isArray(row)||row.length!==4)fail(400,'Invalid archive pack entry');
  const [kind,i,data,digest]=row;
  pagedPart(stage,kind,i,data);
  if(digest!==(kind==='members'?stage.members_hashes:stage.root_hashes)[i]||local.has(kind+'/'+i))
   fail(400,'Conflicting archive page index');
  local.add(kind+'/'+i);
 }
}
async function stagePage(env,ns,id,value){
 const {stage,index,parts,hash}=value;
 validatedPack(stage,index,parts,hash);
 if(await hashJSON(parts)!==hash)fail(400,'Archive page pack digest mismatch');
 for(const [, ,data,digest] of parts)if(await hashJSON(data)!==digest)fail(400,'Archive page digest mismatch');
 const key=stageKey(ns,id,index,hash);
 // Content-addressed packs are immutable. The normal archive collector
 // reclaims abandoned staging after grace; an exact retry renews custody.
 await statement(env.DB,`INSERT INTO checkpoint_archive_packs(key,ns,created) VALUES(?,?,unixepoch())
  ON CONFLICT(key) DO UPDATE SET created=unixepoch() WHERE retiring=0`,key,ns).run();
 const admitted=await statement(env.DB,'SELECT 1 AS ok FROM checkpoint_archive_packs WHERE key=? AND ns=? AND retiring=0',key,ns).first();
 if(!admitted)fail(409,'Archive page is retiring; restage');
 await writePack(env,key,{parts});
 return {staged:true,index,hash};
}
async function readPaged(env,ns,id,value){
 const {stage}=value;
 const memberPages=new Map(),rootPages=new Map();
 for(let i=0;i<stage.pack_hashes.length;i+=4){
  const group=await Promise.all(stage.pack_hashes.slice(i,i+4).map(async(hash,j)=>{
   const index=i+j,key=stageKey(ns,id,index,hash);
   const pack=await env.JOURNAL_ARCHIVE.get(key);
   if(!pack)fail(409,'Archive page missing; restage');
   const {parts}=JSON.parse(await pack.text());
   validatedPack(stage,index,parts,hash);
   if(await hashJSON(parts)!==hash)fail(409,'Archive pack digest mismatch');
   return parts;
  }));
  for(const parts of group)for(const [kind,index,data,digest] of parts){
   const pages=kind==='members'?memberPages:rootPages;
   if(pages.has(index)||await hashJSON(data)!==digest)fail(409,'Conflicting or corrupt archive page');
   pages.set(index,data);
  }
 }
 if(memberPages.size!==stage.members_pages||rootPages.size!==stage.root_pages)fail(409,'Incomplete archive page manifest');
 const members=Array.from({length:stage.members_pages},(_,i)=>memberPages.get(i)).flat();
 if(members.length!==stage.members_count||members.some((row,i)=>i&&row[0]<=members[i-1][0])||
  await hashJSON(members)!==stage.members_hash)fail(409,'Archive membership digest mismatch');
 const root=Array.from({length:stage.root_pages},(_,i)=>rootPages.get(i)).join('');
 if(root.length!==stage.root_bytes||await hashJSON(root)!==stage.root_hash)fail(409,'Encrypted root digest mismatch');
 return {root,blocks:members.map(([digest,bytes])=>({digest,bytes}))};
}

async function collect(env,ns,ref,scope){
 const db=env.DB,cutoff=Math.floor(Date.now()/1000)-graceSeconds,witness=env.DURABLE_WITNESS_ID??'biomerte-services';
 // Recheck the D1 head inside the mutation. Preserve all new staging plus the
 // latest archived predecessor in case the current head exists only on a peer.
 const rootLimit=4;
 const [retired,unusedPages]=await db.batch([
  statement(db,`DELETE FROM checkpoint_archive_roots WHERE rowid IN (
   SELECT rowid FROM checkpoint_archive_roots WHERE ns=? AND created<? AND (seq,digest)<>(?,?) AND
   (seq,digest) NOT IN (SELECT seq,digest FROM checkpoint_archive_roots WHERE ns=? AND seq<? ORDER BY seq DESC,digest LIMIT 1)
   AND EXISTS (SELECT 1 FROM service_witness_heads WHERE witness=? AND service_id=? AND scope_digest=? AND sequence=? AND digest=?)
   ORDER BY seq,digest LIMIT ?)`,
   ns,cutoff,ref.sequence,ref.digest,ns,ref.sequence,witness,ref.service_id,scope,ref.sequence,ref.digest,rootLimit),
  collectUnusedPages(db,ns),
  statement(db,`UPDATE checkpoint_archive_packs SET retiring=1 WHERE key IN
   (SELECT p.key FROM checkpoint_archive_packs p WHERE p.ns=? AND p.created<? AND p.retiring=0 AND
    NOT EXISTS (SELECT 1 FROM checkpoint_archive_roots r WHERE r.pack=p.key) AND
    NOT EXISTS (SELECT 1 FROM checkpoint_archive_page_packs x WHERE x.pack=p.key) AND NOT EXISTS
    (SELECT 1 FROM checkpoint_archive_blocks b JOIN checkpoint_archive_refs r ON r.ns=b.ns AND r.digest=b.digest WHERE b.pack=p.key)
    LIMIT 100)`,ns,cutoff),
  // The retiring set is small and usually empty. Walk its pack index so an
  // idle collection never scans every live block in the namespace.
  statement(db,`DELETE FROM checkpoint_archive_blocks INDEXED BY checkpoint_archive_blocks_pack
    WHERE ns=? AND pack IN (SELECT key FROM checkpoint_archive_packs WHERE ns=? AND retiring=1)`,ns,ns)
 ]);
 const pages=await statement(db,'SELECT key FROM checkpoint_archive_packs WHERE ns=? AND retiring=1 LIMIT 100',ns).all();
 const keys=pages.results.map(row=>row.key);
 if(keys.length){
  await env.JOURNAL_ARCHIVE.delete(keys);
  await statement(db,'DELETE FROM checkpoint_archive_packs WHERE retiring=1 AND key IN (SELECT value FROM json_each(?))',JSON.stringify(keys)).run();
 }
 return {collected:keys.length,more:retired.meta?.changes>=rootLimit||unusedPages.meta?.changes===256||keys.length===100};
}

export async function checkpointArchive(req,env){
 try{
  await principal(req,env);
  const route=new URL(req.url).pathname.slice('/internal/controller-checkpoint/v1/'.length);
  const compressed=route.startsWith('gzip-'),op=compressed?route.slice(5):route;
  if(!operations.has(op)||(compressed&&!['put','seal','seal-delta'].includes(op)))fail(404,'Unknown archive operation');
  const value=await body(req,op,compressed),{binding,scope,ref,ns}=envelope(value);
  const started=performance.now();
  await validate(req,env,binding);
  const validated=performance.now();
  if(!env.DB||!env.JOURNAL_ARCHIVE)fail(503,'Checkpoint archive unavailable');
  const db=env.DB;
  await prepare(db);
  if(op==='seal'||op==='seal-delta'||op==='seal-paged'){
   if(op==='seal-delta'&&!Array.isArray(value.delta))fail(400,'Archive delta required');
   // Expose only fixed stage names and elapsed milliseconds on authenticated success.
   const timings=[];
   let previous=started;
   function record(stage,now=performance.now()){
    timings.push(stage+';dur='+Math.max(0,now-previous).toFixed(1));
    previous=now;
   }
   record('placement',validated);
   record('prepare');
   const delta=op==='seal-delta'?value.delta:undefined;
   const paged=op==='seal-paged';
   const content=paged?await readPaged(env,ns,await stageEnvelope(value,binding,ns,ref),value):value;
   // Pages may be read over multiple backend operations. Revalidate the exact
   // live grant before committing any new root or membership pins.
   if(paged)await validate(req,env,binding);
   const reply=respond(await seal(env,ns,ref,scope,record,content.root,content.blocks,delta,compressed?3:2,paged));
   reply.headers.set('Server-Timing',timings.join(', '));
   return reply;
  }
  const head=await statement(db,'SELECT scope_digest,sequence,digest FROM service_witness_heads WHERE witness=? AND service_id=?',
   env.DURABLE_WITNESS_ID??'biomerte-services',ref.service_id).first();
  if(head&&head.scope_digest!==scope)fail(409,'Checkpoint scope changed');
  const exact=head&&head.sequence===ref.sequence&&head.digest===ref.digest;
  if(['blocks','root','root-info','root-page','collect'].includes(op)&&!exact)fail(409,'Current witnessed checkpoint required');
  if(!exact&&head&&ref.sequence<=head.sequence)fail(409,'Checkpoint is stale');
  if(op==='seal-page')return respond(await stagePage(env,ns,await stageEnvelope(value,binding,ns,ref),value));
  if(op==='missing'){
   const wanted=digests(value.digests),known=await lookup(db,ns,wanted),present=new Set(known.results.map(row=>row.digest));
   return respond({missing:wanted.filter(digest=>!present.has(digest))});
  }
  if(op==='put')return respond(await storeBlocks(env,ns,value.blocks));
  if(op==='collect')return respond(await collect(env,ns,ref,scope));
  const sealed=await statement(db,`SELECT r.pack,m.membership FROM checkpoint_archive_roots r LEFT JOIN checkpoint_archive_compact_roots m
   ON m.ns=r.ns AND m.seq=r.seq AND m.digest=r.digest WHERE r.ns=? AND r.seq=? AND r.digest=?`,ns,ref.sequence,ref.digest).first();
  if(!sealed)fail(404,'Witnessed checkpoint has no archive');
  if(op==='root')return respond(await rowsFrom(env,sealed.pack));
  if(op==='root-info'||op==='root-page'){
   const {root}=await rowsFrom(env,sealed.pack), count=Math.ceil(root.length/rootPageBytes);
   if(op==='root-info')return respond({root_bytes:root.length,root_hash:await hashJSON(root),root_pages:count});
   if(!Number.isSafeInteger(value.index)||value.index<0||value.index>=count)fail(400,'Invalid root page index');
   const data=root.slice(value.index*rootPageBytes,(value.index+1)*rootPageBytes);
   return respond({index:value.index,data,hash:await hashJSON(data)});
  }
  const wanted=digests(value.digests);
  const result=await authorizedBlocks(db,ns,ref,wanted,sealed.membership!=null);
  if(result.results.length!==wanted.length)fail(404,'Digest outside witnessed checkpoint');
  if(result.results.reduce((sum,row)=>sum+row.bytes,0)>batchBytes)fail(413,'Archive read batch too large');
  const wantedSet=new Set(wanted),rows=new Map();
  // At most four 1 MiB packs are decoded concurrently.
  const packs=[...new Set(result.results.map(row=>row.pack))];
  for(let i=0;i<packs.length;i+=4){
   const group=await Promise.all(packs.slice(i,i+4).map(key=>rowsFrom(env,key)));
   for(const pack of group)for(const row of pack)if(wantedSet.has(row.digest))rows.set(row.digest,row);
  }
  if(rows.size!==wanted.length)fail(503,'Archived bytes incomplete');
  return respond({blocks:wanted.map(digest=>rows.get(digest))});
 }catch(error){
  if(!error.status)console.error('checkpoint_archive_failure',{error_kind:gatewayErrorKind(error)});
  return respond({error:error.status?error.message:'Checkpoint archive unavailable'},error.status??503);
 }
}
