// Dependency-free UI logic tests. These exercise controls and image conversion;
// they do not claim a browser-rendered or physical-device test.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const header = fs.readFileSync(path.join(__dirname, '../include/web_ui.h'), 'utf8');
const html = header.split('R"html(')[1].split(')html";')[0];
const script = html.split('<script>')[1].split('</script>')[0]
  .replace('updateButtons(); pollLoop();', 'updateButtons();');
const elements = new Map();
let fetchCalls = [];
const pixels = [0, 50, 200, 255];

function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: '', textContent: '', className: '', disabled: false,
    checked: false, hidden: false, files: [], options: [],
    previousElementSibling: {textContent: id},
    addEventListener() {},
    replaceChildren() { this.options = []; },
    append(child) { this.options.push(child); },
    getContext() {
      return {
        fillRect() {}, drawImage() {}, putImageData() {},
        getImageData() {
          return {data: new Uint8ClampedArray(pixels.flatMap(p => [p,p,p,255]))};
        }
      };
    }
  });
  return elements.get(id);
}
for (const match of html.matchAll(/id="([^"]+)"/g)) element(match[1]);
const sandbox = {
  document: {getElementById:element, createElement:() => element('option-' + Math.random())},
  console, Date, Uint8Array, Uint8ClampedArray, Float32Array, URLSearchParams,
  Headers, AbortController, Blob, FormData,
  setTimeout:() => 1, clearTimeout() {},
  fetch:async (url,options) => {
    fetchCalls.push({url,options});
    return {ok:true, status:200, text:async () => '{}'};
  }
};
vm.createContext(sandbox);
vm.runInContext(script,sandbox);
const run = js => vm.runInContext(js,sandbox);
const idle = {
  connected:true, legacy_supported:true, experimental:false,
  model:'LP1 Pro', firmware:'273', peer:'AA:BB:CC:DD:EE:FF',
  mode:6, work_state:0, status_age_ms:50, operation:'idle',
  progress:0, operation_progress:0, error:0, events:[], wifi:{},
  job:{valid:false,uploaded:false}, hardware_verified:false
};
function state(overrides={}) {
  run('paintState(' + JSON.stringify({...idle,...overrides}) + ')');
}
function disabled(id,expected) {
  assert.equal(element(id).disabled,expected,id + ' disabled state');
}

(async () => {
  state(); disabled('start',true); disabled('stop',false);
  state({connected:false}); disabled('start',true); disabled('stop',true);
  state({connected:false,operation:'disconnected'}); disabled('scan',false);
  state({job:{valid:true,uploaded:true}});
  disabled('start',true); disabled('transfer',true); // Experimental gate.
  state({experimental:true,job:{valid:true,uploaded:true}});
  disabled('start',false); disabled('transfer',false);
  for (const operation of ['connected','image saved on ESP32','idle (device status)',
    'stopped (device status)','transfer acknowledged; ready for explicit Start']) {
    state({experimental:true,operation,job:{valid:true,uploaded:true}});
    disabled('start',false);
  }
  for (const operation of ['start sent; awaiting device status',
    'preview sent; awaiting device status','stop sent; awaiting device status']) {
    state({experimental:true,operation,job:{valid:true,uploaded:true}});
    disabled('start',true); disabled('stop',false);
  }
  state({experimental:true,busy:true,operation:'unfamiliar display text',job:{valid:true,uploaded:true}});
  disabled('start',true);
  state({experimental:true,busy:false,action_pending:true,job:{valid:true,uploaded:true}});
  disabled('start',true);
  state({experimental:true,busy:false,operation:'unfamiliar display text',job:{valid:true,uploaded:true}});
  disabled('start',false); // Machine flags override presentation text.
  for (const status_age_ms of [-1,null,5001]) {
    state({experimental:true,status_age_ms,job:{valid:true,uploaded:true}});
    disabled('start',true); disabled('transfer',true); disabled('query',false);
  }
  state({status_age_ms:-1,mode:-1});
  assert.equal(element('statusAge').textContent,'No status received');
  assert.equal(element('machineState').textContent,'Awaiting status');
  disabled('disconnect',false); // Unknown status must not trap the diagnostic session.
  state({legacy_supported:false,mode:1}); disabled('disconnect',false);
  state({legacy_supported:true,mode:1}); disabled('disconnect',true);
  state({legacy_supported:true,mode:1,status_age_ms:5001}); disabled('disconnect',false);
  state({experimental:true,legacy_supported:false,job:{valid:true,uploaded:true}});
  disabled('start',true); disabled('transfer',true); disabled('experimental',true);
  disabled('query',false); disabled('stop',false);
  state({experimental:true,mode:1,job:{valid:true,uploaded:true}});
  disabled('start',true); disabled('stop',false);
  state({experimental:true,operation:'transferring',job:{valid:true,uploaded:true}});
  disabled('start',true); disabled('stop',false);
  state({experimental:true,job:{valid:true,uploaded:true}});
  run('commandPending=true; updateButtons();');
  disabled('start',true); disabled('stop',false); // Stop is independent of pending requests.
  run('commandPending=false; raster={width:2,height:2}; rasterRevision=2; stagedRevision=1; updateButtons();');
  disabled('start',true); disabled('transfer',true); // Cannot burn an older saved image after an edit.
  run('stagedRevision=2; updateButtons();'); disabled('start',false);
  run('renderPending=true; updateButtons();'); disabled('start',true); disabled('stage',true);
  run('renderPending=false;');

  element('width').value='0.2'; element('threshold').value='128';
  element('method').value='threshold';
  run("sourceImage={naturalWidth:2,naturalHeight:2}; sourceName='fixture'; renderRaster(true);");
  assert.deepEqual(Array.from(run('raster.bytes')),[0,0,255,255]);
  assert.equal(element('x').value,'49.9'); assert.equal(element('y').value,'49.9');
  element('invert').checked=true; run('renderRaster();');
  assert.deepEqual(Array.from(run('raster.bytes')),[255,255,0,0]);
  element('x').value='100'; assert.throws(() => run('geometry()'),/must fit/);
  element('x').value='49.9'; element('power').value='0';
  assert.throws(() => run("number('power',1,100,true)"),/must be/);

  await run("post('/api/start',{power:10,depth:10,passes:1})");
  assert.equal(fetchCalls.at(-1).options.headers.get('X-LP-Request'),'1');
  assert.equal(fetchCalls.at(-1).options.method,'POST');
  assert.equal(fetchCalls.at(-1).options.headers.get('Content-Type'),null);
  await run("api('/api/update',{method:'POST',body:new FormData()})");
  assert.equal(fetchCalls.at(-1).options.headers.get('X-LP-Request'),'1');
  assert.equal(fetchCalls.at(-1).options.headers.get('Content-Type'),null); // Browser supplies multipart boundary.
  await run("api('/api/status')");
  assert.equal(fetchCalls.at(-1).options.headers.get('X-LP-Request'),null);
  console.log('PASS: UI command gates, unsaved changes, stop availability, raster pixels, bounds, and request headers');
})().catch(e => { console.error(e); process.exitCode=1; });
