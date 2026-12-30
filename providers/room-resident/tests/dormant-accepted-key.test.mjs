import test from 'node:test';
import assert from 'node:assert/strict';
import {dormantAcceptedKey,dormantBodyKey,passiveBodyProposal,PASSIVE_BODY_INTERVAL} from '../web/physical_recovery.js';
const base={sleep:{asleep:true},moving:false,actionId:'',outfitPatternVersion:'pattern',physicalEpoch:'epoch',roomRevision:'rev',
  outfit:'example',wardrobeFitScales:{top:1},_wardrobeCheckpoint:{physicalEpoch:'epoch',sha256:'actual',frameClock:5},
  silk:true,quiltSurface:{settled:true,seq:8},_materialCheckpoint:{digest:'quilt'},clock:5,x:0,posture:'standing'};
test('retained material key ignores presentation clock and independent demand, but wake and every physical change releases',()=>{
 const k=dormantAcceptedKey(base);assert.ok(k);
 for(const change of [{clock:500,observer:{id:'view'}},{handset:{view:'app'},brain:{status:'thinking'}},{viewCapture:{id:'capture'}},{paused:true}])assert.equal(dormantAcceptedKey({...base,...change}),k);
 for(const change of [{sleep:{asleep:false}},{moving:true},{actionId:'new'},{grip:{}},{fabricOperation:{}},{textileOperation:{}},{fitDelta:{}},{directArticulation:{}},{directExpression:{}},{toolContact:{}},{recording:{}},{shutter:true},{quiltSurface:{settled:false,seq:8}},{textiles:{holds:{a:true},settled:true}}])assert.equal(dormantAcceptedKey({...base,...change}),null);
 for(const change of [{x:1},{posture:'lying'},{wardrobeFitScales:{top:.8}},{objects:{moved:true}},{quiltSurface:{settled:true,seq:9}},{_wardrobeCheckpoint:{...base._wardrobeCheckpoint,sha256:'new'}},{expression:'smile'}])assert.notEqual(dormantAcceptedKey({...base,...change}),k);
});

test('independent unsettled quilt advances without changing accepted sleeping body identity',()=>{
 const current={...base,quiltSurface:{settled:false,seq:9},_materialCheckpoint:{digest:'new'}};
 assert.equal(dormantBodyKey(current),dormantBodyKey(base));
 assert.equal(dormantAcceptedKey(current),null);
 assert.notEqual(dormantAcceptedKey({...current,quiltSurface:{settled:true,seq:9}}),dormantAcceptedKey(base));
 assert.equal(dormantBodyKey({...current,quiltSurface:{...current.quiltSurface,grip:{held:true}}}),null);
});

test('awake idle proposal integrates one actual interval; rejected parent and historic wall delays do not move target',()=>{
 const awake={...base,sleep:{asleep:false},clock:5000};
 assert.equal(passiveBodyProposal(awake).clock,5+PASSIVE_BODY_INTERVAL);
 assert.equal(passiveBodyProposal({...awake,clock:9000}).clock,5+PASSIVE_BODY_INTERVAL);
 const advanced={...awake,_wardrobeCheckpoint:{...base._wardrobeCheckpoint,frameClock:5+PASSIVE_BODY_INTERVAL,sha256:'accepted-next'}};
 assert.ok(Math.abs(passiveBodyProposal(advanced).clock-(5+2*PASSIVE_BODY_INTERVAL))<1e-12);
 for(const change of [{actionId:'real'},{paused:true},{sleep:{asleep:true}},{fitMotion:{}},{toolContact:{}},{physicalEpoch:'different'}]){
   const s={...awake,...change};assert.equal(passiveBodyProposal(s),s);
 }
});
