import {test} from 'node:test';
import assert from 'node:assert/strict';
import {canRestoreWardrobe,retainedIdleMaterialKey,terminalPhysicalRejection} from '../web/physical_recovery.js';
import {interactiveNativeAlternative} from '../web/ivory-cloud.js';
const state={paused:true,actionId:'',physicalEpoch:'e',roomRevision:'r',clock:12,outfit:'a',wardrobeFitScales:{top:1},outfitPatternVersion:'pattern',portraitDigest:'native',_wardrobeCheckpoint:{physicalEpoch:'e',frameClock:12,sha256:'actual-accepted'},_materialCheckpoint:{digest:'room-accepted'},quiltSurface:{seq:2},textiles:{seq:3,epoch:'shop'},physicalLOD:{mode:'interactive'},physicsDevice:{mode:'automatic'},phoneHeld:false};
test('paused cold renderer resumes actual accepted material',()=>{
 assert.equal(canRestoreWardrobe(state,null),true);
 assert.equal(canRestoreWardrobe(state,{}),false);
 assert.equal(canRestoreWardrobe({...state,actionId:'moving',physicalElapsed:1},null),false);
 assert.equal(canRestoreWardrobe({...state,actionId:'moving',physicalElapsed:1,physicalRecoveryReconstructed:true},null),true);
});
test('only equivalent paused accepted material holds; view/capture/cognition independent',()=>{
 const key=retainedIdleMaterialKey(state);assert.ok(key);
 assert.equal(retainedIdleMaterialKey({...state,observer:{id:'new camera'},viewCapture:{id:'owner image'},handset:{view:'changed'},brain:{current:'new thought'}}),key);
 for(const s of [{...state,paused:false},{...state,actionId:'walk'},{...state,clock:13},{...state,physicalEpoch:'next'},
 {...state,fabric:[{type:'drag'}]},{...state,fitMotion:{}},{...state,directArticulation:true},{...state,toolContact:{}},{...state,shutter:{}},{...state,recording:{}}])assert.equal(retainedIdleMaterialKey(s),null);
 for(const s of [{...state,roomRevision:'next'},{...state,_wardrobeCheckpoint:{...state._wardrobeCheckpoint,sha256:'different-owner'}},{...state,quiltSurface:{seq:3}},{...state,phoneHeld:true},{...state,wardrobeFitScales:{top:2}},{...state,physicalLOD:{mode:'full'}}])assert.notEqual(retainedIdleMaterialKey(s),key);
});
test('native numerical rejection is explicit and exact alternative only interactive',async()=>{
 const err=Object.assign(new RangeError('actual numerical rejection'),{physicalNumericalRejected:true,detail:{unresolvedJ:.03}}),report={};
 const reject=()=>Promise.reject(err);
 assert.equal(await interactiveNativeAlternative(reject,report,true)(),null);
 assert.equal(report.nativeRejectedFallback.reason,err.message);
 assert.deepEqual(report.nativeRejectedFallback.detail,err.detail);
 await assert.rejects(interactiveNativeAlternative(reject,{},false)(),e=>e===err);
 const budget=Object.assign(new DOMException('effort exhausted','AbortError'),{convergenceExhausted:true});
 await assert.rejects(interactiveNativeAlternative(()=>Promise.reject(budget),{},true)(),e=>e===budget);
 assert.equal(await interactiveNativeAlternative(async()=>({checked:true}),{},true)().then(x=>x.checked),true);
 assert.equal(terminalPhysicalRejection(err),true);assert.equal(terminalPhysicalRejection(budget),true);
 assert.equal(terminalPhysicalRejection(Object.assign(new RangeError('other'),{detail:{unresolvedJ:.01}})),true);
 assert.equal(terminalPhysicalRejection(new Error('unrelated error')),false);
});
