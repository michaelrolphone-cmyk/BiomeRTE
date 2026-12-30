import {test} from 'node:test';
import assert from 'node:assert/strict';
import {admittedWardrobeParent,retainedIdleMaterialKey,dormantBodyKey,passiveBodyProposal,acceptedPassiveInterval} from '../web/physical_recovery.js';
const q={sha256:'actual',physicalEpoch:'old',frameClock:637573.1441106818,frameElapsed:null};
const current={roomRevision:'r',physicalEpoch:'new',actionId:'',outfit:'actual',outfitPatternVersion:'pattern',wardrobeFitScales:{},clock:q.frameClock+57,_wardrobeCheckpoint:q,
 _wardrobeRecovery:{mode:'restored-interactive-wardrobe',revision:'r',physicalEpoch:'new',actionId:'',checkpointDigest:'actual',frameClock:q.frameClock,frameElapsed:null,patternVersion:'pattern',reconstructionIntervalS:0,advancesResidentTime:false,bodyError:{maxJointErrorDegrees:0,pelvisErrorM:0}}};
test('server acknowledged exact cold restoration admits a new 1/30 physical proposal, not wall time',()=>{
 assert.equal(admittedWardrobeParent(current),q);const p=passiveBodyProposal(current);
 assert.equal(p.clock,q.frameClock+1/30);assert.equal(acceptedPassiveInterval(p,p.clock),p.clock-q.frameClock);
 assert(retainedIdleMaterialKey(current));assert.equal(dormantBodyKey({...current,sleep:{asleep:true}}),null);
});
test('no cross-epoch use without exact authoritative physical identity',()=>{
 for(const patch of [{checkpointDigest:'other'},{physicalEpoch:'other'},{revision:'other'},{frameClock:q.frameClock+1},{frameElapsed:0},{actionId:'other'},{patternVersion:'other'},{advancesResidentTime:true},{reconstructionIntervalS:1},{mode:'reconstructed-no-wardrobe-checkpoint'},{bodyError:{maxJointErrorDegrees:1,pelvisErrorM:0}}]){
  const s={...current,_wardrobeRecovery:{...current._wardrobeRecovery,...patch}};
  assert.equal(admittedWardrobeParent(s),null);assert.equal(passiveBodyProposal(s),s);assert.equal(retainedIdleMaterialKey(s),null);
 }
 assert.equal(admittedWardrobeParent({...current,_wardrobeRecovery:null}),null);
 assert.equal(admittedWardrobeParent({...current,roomRevision:'other'}),null);
 assert.equal(admittedWardrobeParent({...current,actionId:'newAction'}),null);
 const changed={...current,fitMotion:true};assert.equal(passiveBodyProposal(changed),changed);assert.equal(retainedIdleMaterialKey(changed),null);
});
test('same-epoch existing accepted parent retains its original ordinary path',()=>{
 const s={...current,_wardrobeRecovery:null,_wardrobeCheckpoint:{...q,physicalEpoch:'new'}};
 assert.equal(admittedWardrobeParent(s),s._wardrobeCheckpoint);assert.equal(passiveBodyProposal(s).clock,q.frameClock+1/30);
});
