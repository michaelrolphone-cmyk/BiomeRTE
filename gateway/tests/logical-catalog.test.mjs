import test from 'node:test';
import assert from 'node:assert/strict';
import {projectLogicalOffers} from '../lib/logical-catalog.mjs';

const owner={authority:'a'.repeat(64)};
const old={id:'offer',provider:'board',resource:'six',contract:'stream',state:'offline'};
const native={id:'other',provider:'terminal',resource:'host',contract:'bash',state:'ready'};
const live={...old,state:'ready',usage:{calls:[{operation:'cap.acquire'}]}};
const implementation={offer:'offer',provider:'board',resource:'six',state:'ready',admitted:true};
const scope=p=>p==='board'?owner:null;
const catalog={offers:[live],contracts:[{id:'stream',implementations:[implementation]}]};

test('offer and contract pages refer to their issuing authority',async()=>{
 const page={section:'offers',items:[old,native],next_cursor:'next'};
 const merged=await projectLogicalOffers(page,scope,async()=>catalog);
 assert.equal(merged.next_cursor,'next');
 assert.equal(merged.items[0].state,'ready');
 assert.equal(merged.items[0].usage.calls[0].controller,owner.authority);
 assert.deepEqual(merged.items[1],native);
 const result=await projectLogicalOffers({contracts:[{id:'stream',implementations:[
  {...implementation,state:'offline',admitted:false}]}],offers:[old]},scope,async()=>catalog);
 assert.deepEqual(result.contracts[0].implementations,[{...implementation,controller:owner.authority}]);
});

test('unavailable owner and mismatched identities fail closed',async()=>{
 const missing=await projectLogicalOffers({section:'offers',items:[live]},scope,async()=>{throw Error()});
 assert.equal(missing.items[0].state,'offline');
 assert.equal(missing.items[0].availability_reason,'logical_authority_unavailable');
 const different={...live,resource:'second-board'};
 const absent=await projectLogicalOffers({section:'offers',items:[old]},scope,async()=>({contracts:[],offers:[different]}));
 assert.equal(absent.items[0].availability_reason,'offer_absent_at_logical_authority');
});
