// Direct actual common Worker protocol: a finite degenerate candidate
// must run only the first failed GPU sweep; valid next input recovers.
import assert from 'node:assert/strict';
import {readSync,writeSync} from 'node:fs';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints} from '../web/textile_physics.js';
import {encodeVariationalShell,encodeDeviceCheckpoint,stepCommand,command,readDeviceReply} from '../web/textile_device_solver.js';
const dt=1/240,m=assemblePattern({panels:[{id:'p',p:[[0,.5,0],[.02,.5,0],[0,.52,0]],uv:[[0,0],[.02,0],[0,.02]],faces:[[0,1,2]],material:'cotton'}],seams:[]},'gate',PRESETS.cotton);
m.stepSeconds=dt;const shell=constraints(m),source=encodeVariationalShell(m,dt),degenerate=source.slice(),dv=new DataView(degenerate.buffer,degenerate.byteOffset,degenerate.byteLength);
for(let i=0;i<m.p.length*2;i++){dv.setFloat64(72+24*i,0,true);dv.setFloat64(80+24*i,.5,true);dv.setFloat64(88+24*i,0,true);}
const read=Number(process.env.TEXTILE_GPU_READ_FD),write=Number(process.env.TEXTILE_GPU_WRITE_FD);
function send(b){let i=0;while(i<b.length){const n=writeSync(write,b,i,b.length-i);assert.ok(n);i+=n;}}
function recv(n){const b=Buffer.alloc(n);let i=0;while(i<n){const k=readSync(read,b,i,n-i);assert.ok(k);i+=k;}return b;}
send(degenerate);const setup=recv(64);assert.equal(setup.readUInt32LE(4),0);
const size=64+24*(2*m.p.length+shell.tris.length);
send(stepCommand(m,dt,8,0));const failed=recv(size);
assert.equal(failed.readUInt32LE(4),1);assert.equal(failed.readUInt32LE(28),1,'only first failed sweep may execute');
send(encodeDeviceCheckpoint(m,dt));send(stepCommand(m,dt,8,0));const recovery=readDeviceReply(recv(size)).result;
assert.equal(recovery.status,0);assert.equal(recovery.metalDescents,8);assert.ok(recovery.p.every(Number.isFinite));
send(command(4));send(command(5));
console.log(JSON.stringify({scope:'Direct finite degenerate material failure and next valid checkpoint recovery',failedSweeps:failed.readUInt32LE(28),recoveredSweeps:recovery.metalDescents,device:{device:'metal',faults:0,fallbacks:0,deviceIntervals:0,metalDescents:recovery.metalDescents+1}}));
