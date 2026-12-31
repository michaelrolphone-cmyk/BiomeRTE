import {test} from 'node:test';
import assert from 'node:assert/strict';
import {AdaptiveTextilePlacement} from '../web/textile_remote_client.js';
test('cost-amortized idle-heavy-idle chooses local, warm and remote, then local',()=>{
 const p=new AdaptiveTextilePlacement();p.profile('same topology',1/45);
 p.localSample(8,10);assert.equal(p.prepare,false);assert.equal(p.useRemote,false);
 p.warmed({ready:false,warmMs:400,ownerLoad:.8});
 p.localSample(200,230);assert.equal(p.prepare,false);
 p.localSample(250,280);assert.equal(p.prepare,true);assert.equal(p.useRemote,false);
 p.warmed({ready:true,warmMs:18000,ownerLoad:.8});assert.equal(p.useRemote,true);
 p.remoteSample({computeMs:120,wallMs:240,ownerCpuMs:8,handoffMs:85,bytesIn:2000,bytesOut:80},5,325);
 assert.equal(p.useRemote,true);assert.ok(p.benefit>0);
 p.remoteSample({computeMs:2,wallMs:120,ownerCpuMs:8},5,120);
 assert.equal(p.useRemote,false);assert.equal(p.prepare,false);
 p.localSample(7,9);assert.equal(p.useRemote,false);
});
test('unknown cost, invalidation and measured slower remote are not permanent lockout',()=>{
 const p=new AdaptiveTextilePlacement();p.profile('a',.02);p.localSample(100,100);p.warmed({ready:true,warmMs:30});
 assert.equal(p.useRemote,true);
 p.remoteSample({computeMs:90,wallMs:900,ownerCpuMs:20,handoffMs:30},10,930);
 assert.equal(p.useRemote,false);p.localSample(100,100);assert.equal(p.prepare,false);
 p.localSample(2000,2000);assert.equal(p.prepare,true);
 p.failed();assert.equal(p.useRemote,false);
 p.profile('new topology',.02);assert.equal(p.prepare,false);
});

test('multi-frame path compares delivered seconds, including transport, at high owner load',()=>{
 const p=new AdaptiveTextilePlacement();
 p.profile('two folded panels',1/45);
 p.localSample(75,80);
 p.warmed({ready:true,warmMs:4,ownerLoad:20});
 p.remoteSample({kind:'batch',computeMs:12,wallMs:700,ownerCpuMs:1,ownerLoad:20},1,700,6);
 assert.ok(p.benefit<0);assert.equal(p.useRemote,false);
 p.profile('different active set',1/45);
 p.localSample(75,80);
 p.warmed({ready:true,warmMs:4,ownerLoad:20});
 p.remoteSample({kind:'batch',computeMs:180,wallMs:240,ownerCpuMs:1},1,250,6);
 assert.ok(p.benefit>0);assert.equal(p.useRemote,true);
});

test('interactive demand prefers measured wall-speed rather than slower CPU offload',()=>{
 const p=new AdaptiveTextilePlacement();p.profile('a',.02);p.localSample(200,250);p.warmed({ready:true,warmMs:30,ownerLoad:2});
 p.remoteSample({computeMs:150,wallMs:350,ownerCpuMs:10,handoffMs:10},5,360);
 assert.equal(p.useRemote,true);p.interactive=true;assert.equal(p.useRemote,false);
});
