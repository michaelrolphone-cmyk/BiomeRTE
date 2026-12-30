import {test} from 'node:test';
import assert from 'node:assert/strict';
import {retainedIdleMaterialKey,retainedRoomDependencyKey} from '../web/physical_recovery.js';
const s={roomRevision:'r',physicalEpoch:'e',actionId:'',outfit:'a',outfitPatternVersion:'p',_wardrobeCheckpoint:{sha256:'wardrobe',physicalEpoch:'e',frameClock:20},quiltSurface:{seq:100,revision:'r',physicalEpoch:'e'},textiles:{epoch:1,seq:50,holds:{}},_materialCheckpoint:{digest:'both-1'}};
const next={...s,quiltSurface:{...s.quiltSurface,seq:101},_materialCheckpoint:{digest:'both-2'}};
test('only proven independent room island changes leave admitted body identity unchanged',()=>{
 const proof={quiltIndependent:true,workshopIndependent:true};
 assert.notEqual(retainedIdleMaterialKey(s),retainedIdleMaterialKey(next));
 assert.equal(retainedIdleMaterialKey(s,proof),retainedIdleMaterialKey(next,proof));
 assert.notEqual(retainedIdleMaterialKey(s,{...proof,quiltIndependent:false}),retainedIdleMaterialKey(next,{...proof,quiltIndependent:false}));
 assert.notEqual(retainedIdleMaterialKey(s,proof),retainedIdleMaterialKey(s,{...proof,quiltIndependent:false}));
 assert.equal(retainedIdleMaterialKey(s,{...proof,workshopIndependent:false}),retainedIdleMaterialKey(next,{...proof,workshopIndependent:false}));
 assert.notEqual(retainedIdleMaterialKey(s,{...proof,workshopIndependent:false}),retainedIdleMaterialKey({...s,textiles:{...s.textiles,seq:51}},{...proof,workshopIndependent:false}));
 assert.notEqual(retainedIdleMaterialKey(s,proof),retainedIdleMaterialKey({...s,x:2},proof));
 assert.equal(retainedIdleMaterialKey({...s,quiltSurface:{...s.quiltSurface,grip:{hand:'l'}}},proof),null);
});
test('unknown dependency geometry keeps the entire material owner',()=>{
 assert.deepEqual(retainedRoomDependencyKey(s,{quiltIndependent:true}),retainedRoomDependencyKey(s));
 assert.notEqual(retainedIdleMaterialKey(s,{quiltIndependent:true}),retainedIdleMaterialKey(next,{quiltIndependent:true}));
});
