import test from 'node:test';import assert from 'node:assert/strict';
import {heldSleepingPresentation,pendingPhysicalWork} from '../web/physical_recovery.js';
const s={sleep:{asleep:true},roomRevision:'current',silk:true,quiltSurface:{settled:true},_wardrobeCheckpoint:{frameClock:10},
 rendererWork:{working:true,phase:'publishing',stage:'Accepted sleeping scene retained; no active physical input'},
 physicalWork:{pending:false,lastAccepted:{bodyClock:10}}};
const source={id:'exact',roomRevision:'current',clock:10},receipt={bodyClock:10,materialPending:true};
test('immutable historical recovered flag does not imply current material work when source exactly held',()=>{
 assert.equal(heldSleepingPresentation(s,receipt,source),true);assert.equal(pendingPhysicalWork(s),false);
 assert.equal(receipt.materialPending,true);
 for(const delta of [{sleep:{asleep:false}},{moving:true},{actionId:'new'},{physicalWork:{pending:true,lastAccepted:{bodyClock:10}}},{quiltSurface:{settled:false}}])assert.equal(heldSleepingPresentation({...s,...delta},receipt,source),false);
 assert.equal(heldSleepingPresentation(s,receipt,{...source,roomRevision:'old'}),false);
 assert.equal(heldSleepingPresentation(s,{...receipt,bodyClock:9},source),false);
 assert.equal(pendingPhysicalWork({...s,physicalWork:{pending:true}}),true);
});
