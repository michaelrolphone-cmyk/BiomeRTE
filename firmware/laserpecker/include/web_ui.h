#pragma once

// Embedded UI: no CDN, external fonts, analytics, or server-side image processing.
static const char WEB_UI[] PROGMEM = R"html(<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#15262c">
<title>LaserPecker Controller</title>
<style>
:root{color-scheme:light;--ink:#15262c;--muted:#596a70;--line:#d9e2e4;--paper:#fff;--bg:#eef3f3;--accent:#12665d;--light:#e8f4ef;--red:#ad2a2d;--amber:#81551a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header{background:var(--ink);color:#fff;padding:22px max(20px,env(safe-area-inset-left));border-bottom:4px solid #56b5a2}
.wrap{max-width:1000px;margin:auto}header .wrap{display:flex;gap:18px;justify-content:space-between;align-items:center}
h1{font-size:clamp(21px,4vw,28px);line-height:1.15;margin:0 0 4px;letter-spacing:-.5px}header p{margin:0;color:#bcd0d3;font-size:14px}
.badge{display:inline-flex;gap:8px;align-items:center;border:1px solid #547177;border-radius:99px;padding:7px 12px;font-size:13px;white-space:nowrap}
.dot{width:8px;height:8px;border-radius:50%;background:#abbabc}.badge.online .dot{background:#67d5aa}
main{padding:20px 18px 125px}h2{margin:0 0 14px;font-size:19px;letter-spacing:-.2px}h3{font-size:15px;margin:18px 0 9px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px;align-items:start}.wide{grid-column:1/-1}
.card{padding:20px;background:var(--paper);border:1px solid var(--line);border-radius:14px;box-shadow:0 3px 9px #17303a05}
.step{font-size:12px;letter-spacing:1px;color:var(--accent);text-transform:uppercase;font-weight:750;margin-bottom:6px}
.note{font-size:13px;color:var(--muted);margin:9px 0 0}.notice{padding:12px 15px;border-radius:10px;margin-bottom:18px;font-size:14px;background:#fff4de;color:#6a4818;border:1px solid #ead7b2}
#message{position:sticky;top:8px;z-index:5;box-shadow:0 3px 15px #10252c1a}#message:empty{display:none}#message.good{background:#e8f4ef;border-color:#a8cebb;color:#245445}#message.bad{background:#fff0ed;border-color:#e2b8b3;color:#8b2729}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.row>*{flex:1}.row>.compact{flex:0 0 auto}
label{display:block;font-size:13px;font-weight:650;margin:12px 0 5px}input,select,button{font:inherit}input,select{min-width:0;width:100%;padding:10px 11px;border:1px solid #b8c9cd;border-radius:8px;background:white;color:var(--ink)}
input[type=file]{padding:9px;font-size:14px}input[type=range]{padding:6px 0;accent-color:var(--accent)}input[type=checkbox]{width:18px;height:18px;margin:0;accent-color:var(--accent)}
.check{display:flex;align-items:center;gap:8px;margin-top:15px;font-size:14px;font-weight:400}
button{cursor:pointer;border-radius:8px;border:1px solid #b8c9cd;background:white;color:var(--ink);padding:11px 14px;font-size:14px;font-weight:650;min-height:44px;touch-action:manipulation}
button:hover{background:#f2f7f6}button.primary{background:var(--accent);border-color:var(--accent);color:white}button.primary:hover{background:#0c5149}button:disabled{cursor:default;opacity:.42}button.stop{background:var(--red);border-color:var(--red);color:white;min-width:135px}
button:focus-visible,input:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #63a7d4;outline-offset:3px}
.actions{margin-top:16px}.stats{display:grid;grid-template-columns:1fr 1fr;gap:13px;margin:16px 0 8px}.stat span{display:block;font-size:12px;color:var(--muted)}.stat strong{font-size:15px;overflow-wrap:anywhere;font-weight:650}
progress{width:100%;height:11px;accent-color:var(--accent);margin-top:10px}.preview{margin-top:16px;background:#f4f6f6;border:1px solid var(--line);border-radius:10px;min-height:160px;display:grid;place-items:center;padding:12px;overflow:hidden}
canvas{display:block;max-width:100%;max-height:300px;object-fit:contain;background:white;image-rendering:pixelated}.preview .empty{font-size:14px;color:var(--muted);text-align:center;padding:18px}
.jobline{background:var(--light);border-radius:8px;padding:11px 12px;margin-top:14px;font-size:13px;overflow-wrap:anywhere}
details.card{margin-top:18px}summary{font-weight:650;cursor:pointer}details p{font-size:14px;color:var(--muted)}.details-grid{display:grid;grid-template-columns:1fr 1fr;gap:24px;padding-top:8px}
pre{font:11px/1.5 ui-monospace,SFMono-Regular,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;max-height:220px;overflow:auto;background:#13282d;color:#cce4dd;padding:12px;border-radius:8px}
.bar{position:fixed;bottom:0;left:0;right:0;background:#ffffffed;backdrop-filter:blur(12px);border-top:1px solid var(--line);padding:12px 18px max(12px,env(safe-area-inset-bottom));z-index:6}.bar .wrap{display:flex;gap:12px;align-items:center}.bar-copy{flex:1;min-width:0}.bar-copy strong{font-size:14px;display:block}.bar-copy span{font-size:12px;color:var(--muted);display:block}.bar button{min-height:48px}
.sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}[hidden]{display:none!important}
@media(max-width:700px){.grid,.details-grid{grid-template-columns:1fr}.card{padding:17px}main{padding:15px 12px 130px}header{padding:18px 16px}header .wrap{align-items:flex-start;gap:10px}.badge{padding:6px 9px;font-size:12px}.bar-copy span{max-width:160px}.bar button{padding:10px 13px;min-width:95px}.bar-copy strong{font-size:13px}}
@media(prefers-reduced-motion:no-preference){button{transition:background .15s}}
</style>
</head>
<body>
<header><div class="wrap"><div><h1>LaserPecker Controller</h1><p>LP1 / LP1 Pro · ESP32 Bluetooth bridge</p></div><div id="connectionBadge" class="badge"><i class="dot"></i><span id="connectionText">Connecting to ESP32…</span></div></div></header>
<main class="wrap">
<div id="message" class="notice" role="status" aria-live="polite"></div>
<div id="qualification" class="notice">LP1 Pro support is awaiting verification on your machine. The connection panel shows the model and firmware reported by the engraver.</div>
<div class="grid">
<section class="card">
<div class="step">1 · Connect</div><h2>Your engraver</h2>
<div class="row"><button id="scan" class="primary">Find engravers</button><button id="disconnect">Disconnect</button></div>
<label for="device">Nearby Bluetooth devices</label><select id="device"><option value="">Run a scan to find your LaserPecker</option></select>
<button id="connect" class="actions">Connect selected device</button>
<p class="note">Close the LaserPecker phone app if it is already connected to the engraver.</p>
<div class="stats"><div class="stat"><span>Model</span><strong id="model">—</strong></div><div class="stat"><span>Firmware</span><strong id="firmware">—</strong></div><div class="stat"><span>Machine state</span><strong id="machineState">Not connected</strong></div><div class="stat"><span>Last status</span><strong id="statusAge">—</strong></div></div>
<div class="row"><button id="query">Read status</button><span id="peer" class="note">No device selected</span></div>
<progress id="progress" max="100" value="0" aria-label="Operation progress"></progress><p id="progressText" class="note">Ready when you are.</p>
<p id="deviceError" class="notice" hidden></p>
</section>
<section class="card">
<div class="step">2 · Prepare</div><h2>Choose an image</h2>
<label for="imageFile">PNG or JPEG image</label><input id="imageFile" type="file" accept="image/png,image/jpeg">
<div class="row"><div><label for="width">Width (mm)</label><input id="width" type="number" value="20" min="0.1" max="100" step="0.1" inputmode="decimal"></div><div><label for="height">Height (mm)</label><input id="height" type="text" value="—" readonly></div></div>
<div class="row"><div><label for="method">Image treatment</label><select id="method"><option value="dither">Dither · photographs</option><option value="threshold">Threshold · text and logos</option></select></div><div><label for="threshold">Threshold <span id="thresholdValue">128</span></label><input id="threshold" type="range" min="1" max="254" value="128"></div></div>
<label class="check"><input id="invert" type="checkbox">Invert black and white</label>
<div class="preview"><span id="emptyPreview" class="empty">Your engraving preview appears here.<br>Black pixels are engraved.</span><canvas id="canvas" hidden aria-label="Prepared engraving image"></canvas></div>
<p id="imageInfo" class="note">Images are processed in your browser.</p>
</section>
<section class="card">
<div class="step">3 · Position</div><h2>Place it on the work area</h2>
<p class="note">Coordinates start at the upper-left of the 100 × 100 mm work area.</p>
<div class="row"><div><label for="x">Left edge (mm)</label><input id="x" type="number" min="0" max="100" step="0.1" value="40" inputmode="decimal"></div><div><label for="y">Top edge (mm)</label><input id="y" type="number" min="0" max="100" step="0.1" value="40" inputmode="decimal"></div></div>
<div class="row actions"><button id="center">Center image</button><div><label for="previewPower">Preview power (%)</label><input id="previewPower" type="number" min="1" max="5" value="1" step="1"></div></div>
<button id="preview" class="actions">Preview outline</button>
<p class="note">Preview uses the laser. Stop ends the preview.</p>
<div id="geometry" class="jobline">Choose an image to set its size and position.</div>
</section>
<section class="card">
<div class="step">4 · Send and engrave</div><h2>Job settings</h2>
<div class="row"><div><label for="power">Power (%)</label><input id="power" type="number" min="1" max="100" value="10" step="1"></div><div><label for="depth">Depth (experimental)</label><input id="depth" type="number" min="1" max="100" value="10" step="1"></div><div><label for="passes">Passes</label><input id="passes" type="number" min="1" max="255" value="1" step="1"></div></div>
<p class="note">Depth accepts 1–100. Its calibration on your LP1 Pro is pending; verify settings on a small sample.</p>
<label class="check"><input id="experimental" type="checkbox">Enable experimental job commands</label>
<p class="note">LP1 protocol implementation; physical verification on your LP1 Pro is pending. This setting resets when you disconnect or restart the ESP32.</p>
<div class="row actions"><button id="stage">Save image to controller</button><button id="transfer" class="primary">Transfer to engraver</button></div>
<div id="jobInfo" class="jobline">No image saved on the controller.</div>
<p class="note">Transferring an image does not start engraving. Use Engrave when the workpiece is ready.</p>
</section>
</div>
<details class="card"><summary>Network and firmware</summary><div class="details-grid">
<section><h3>Join your Wi-Fi</h3><p id="networkInfo">Reading connection…</p><label for="ssid">Network name</label><input id="ssid" type="text" maxlength="32" autocomplete="off"><label for="wifiPassword">Wi-Fi password</label><input id="wifiPassword" type="password" maxlength="64" autocomplete="new-password"><button id="saveWifi" class="actions">Save Wi-Fi settings</button></section>
<section><h3>Update this ESP32</h3><p>Disconnect the engraver before installing an ESP32 firmware image.</p><label for="firmwareFile">ESP32 firmware (.bin)</label><input id="firmwareFile" type="file" accept=".bin"><button id="update" class="actions">Install firmware</button><p id="build" class="note"></p></section>
</div></details>
<details class="card"><summary>Connection diagnostics</summary><p id="profile">Bluetooth profile: —</p><p id="linkStats"></p><p id="diagnosticError"></p><pre id="events">No traffic recorded.</pre><p class="note">Traffic is shown in hexadecimal for troubleshooting.</p><button id="readGatt">Read Bluetooth services</button><pre id="gattData" hidden></pre></details>
</main>
<footer class="bar"><div class="wrap"><div class="bar-copy"><strong id="barState">Connect your engraver</strong><span id="barDetail">Nothing starts automatically.</span></div><button id="start" class="primary">Engrave</button><button id="stop" class="stop">Stop</button></div></footer>
<script>
'use strict';
const $ = id => document.getElementById(id);
let state = null, sourceImage = null, raster = null, sourceName = '', rasterRevision = 0;
let stagedRevision = -1, devices = [], polling = false, commandPending = false, stopPending = false;
let latchUntil = 0, renderTimer = 0, lastMessageTimer = 0, scanActive = false, renderPending = false;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const number = (id, min, max, integer=false) => {
  const v = Number($(id).value);
  if (!Number.isFinite(v) || v < min || v > max || (integer && !Number.isInteger(v)))
    throw new Error($(id).previousElementSibling.textContent + ' must be ' + min + '–' + max + '.');
  return v;
};
function message(text, bad=false) {
  clearTimeout(lastMessageTimer);
  $('message').textContent = text;
  $('message').className = 'notice ' + (bad ? 'bad' : 'good');
  if (!bad) lastMessageTimer = setTimeout(() => { $('message').textContent = ''; }, 10000);
}
async function api(path, options={}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.method === 'POST' ? 120000 : 8000);
  const headers = new Headers(options.headers || {});
  if (options.method === 'POST') headers.set('X-LP-Request','1');
  try {
    const response = await fetch(path, {cache:'no-store', credentials:'same-origin', ...options, headers, signal:controller.signal});
    const raw = await response.text();
    let body;
    try { body = raw ? JSON.parse(raw) : {}; } catch (_) { body = {message:raw.slice(0,180)}; }
    if (!response.ok) throw new Error(body.error || body.message || ('Request failed: HTTP ' + response.status));
    return body;
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('The controller did not respond. Read its status before repeating the action.');
    throw e;
  } finally { clearTimeout(timer); }
}
async function post(path, fields={}) {
  return api(path, {method:'POST', body:new URLSearchParams(fields)});
}
function deviceBusy() {
  if (!state) return false;
  if (typeof state.busy === 'boolean') return state.busy || !!state.action_pending;
  const op = String(state.operation || '').toLowerCase();
  return op === 'connecting' || /^(start|preview|stop) (queued|sent);/.test(op) ||
    op.startsWith('transferring') || op === 'uploading firmware';
}
function busy() { return commandPending || Date.now() < latchUntil || scanActive || deviceBusy(); }
function machineBusy() { return !!(state && [1,2].includes(Number(state.mode))); }
function freshStatus(s) { return !!s && s.status_age_ms != null && Number(s.status_age_ms) >= 0 && Number(s.status_age_ms) <= 5000; }
function idleReady() { return freshStatus(state) && Number(state.mode) === 6 && Number(state.error) === 0; }
function updateButtons() {
  const connected = !!(state && state.connected), occupied = busy(), running = machineBusy();
  const unsaved = !!raster && stagedRevision !== rasterRevision;
  const experimental = !!(state && state.experimental);
  const supported = !!(state && state.legacy_supported);
  const idle = connected && idleReady();
  const canPreview = idle || (connected && freshStatus(state) && Number(state.mode) === 2 && Number(state.error) === 0);
  $('scan').disabled = connected || occupied;
  $('connect').disabled = connected || occupied || !$('device').value;
  $('disconnect').disabled = !connected || occupied || (supported && freshStatus(state) && Number(state.mode) !== 6);
  $('query').disabled = !connected || occupied;
  $('center').disabled = !raster || commandPending;
  $('stage').disabled = !raster || renderPending || occupied || (connected && !idle);
  $('transfer').disabled = !idle || !supported || occupied || unsaved || renderPending || !experimental || !(state.job && state.job.valid);
  $('preview').disabled = !canPreview || !supported || occupied || !raster || renderPending;
  $('start').disabled = !idle || !supported || occupied || unsaved || renderPending || !experimental || !(state.job && state.job.valid && state.job.uploaded);
  $('experimental').disabled = !connected || !supported || occupied || running;
  $('stop').disabled = !connected || stopPending;
  $('saveWifi').disabled = occupied || (connected && !idle);
  $('update').disabled = connected || occupied || !$('firmwareFile').files.length;
}
async function action(fn, success, latch=false) {
  if (commandPending) return;
  commandPending = true; updateButtons();
  try {
    await fn();
    if (latch) latchUntil = Date.now() + 2000;
    if (success) message(success);
    await refresh();
  } catch (e) { message(e.message || 'Could not complete the action.', true); }
  finally { commandPending = false; updateButtons(); }
}
function stateName(s) {
  if (!s.connected) return 'Not connected';
  if (s.status_age_ms == null || Number(s.status_age_ms) < 0) return 'Awaiting status';
  const names = {1:'Engraving',2:'Previewing',5:'Device error',6:'Idle',7:'Asleep'};
  if (Number(s.work_state) === 4) return 'Paused / held';
  return names[s.mode] || ('State ' + s.mode);
}
function paintState(s) {
  state = s;
  const connected = !!s.connected, name = stateName(s);
  $('connectionText').textContent = connected ? 'Bluetooth connected' : 'Bluetooth offline';
  $('connectionBadge').className = 'badge' + (connected ? ' online' : '');
  $('model').textContent = s.model || '—';
  const version = String(s.firmware || '');
  $('firmware').textContent = /^\d{3}$/.test(version) ? version.split('').join('.') + ' (' + version + ')' : version || '—';
  $('machineState').textContent = name;
  $('statusAge').textContent = s.status_age_ms == null || Number(s.status_age_ms) < 0 ? 'No status received' : (Number(s.status_age_ms)/1000).toFixed(1) + ' s ago';
  $('peer').textContent = s.peer || 'No connected device';
  $('qualification').hidden = s.hardware_verified === true;
  $('experimental').checked = !!s.experimental;
  const op = String(s.operation || '');
  const transferring = op.toLowerCase().startsWith('transferring');
  const pct = Number(transferring ? s.operation_progress : s.progress) || 0;
  $('progress').value = Math.max(0,Math.min(100,pct));
  $('progressText').textContent = (op || name) + ((transferring || Number(s.mode) === 1) ? ' · ' + Math.round(pct) + '%' : '');
  $('barState').textContent = connected ? name : 'Connect your engraver';
  $('barDetail').textContent = s.job && s.job.uploaded ? 'Image transferred · ready for Engrave' : 'Save and transfer an image to begin.';
  if (raster && stagedRevision !== rasterRevision) $('barDetail').textContent = 'Save the image and its current position first.';
  else if (s.job && s.job.uploaded && !s.experimental) $('barDetail').textContent = 'Enable experimental commands to engrave.';
  if (machineBusy() || deviceBusy()) $('barDetail').textContent = op || 'Stop is available below.';
  else if (connected && !freshStatus(s)) $('barDetail').textContent = 'Waiting for a fresh device status.';
  const j = s.job;
  if (j && j.valid) {
    $('jobInfo').textContent = (j.uploaded ? 'Transferred to engraver' : 'Saved on controller') +
      ': ' + (j.width_px/10).toFixed(1) + ' × ' + (j.height_px/10).toFixed(1) + ' mm at ' +
      (j.x_tenths/10).toFixed(1) + ', ' + (j.y_tenths/10).toFixed(1) + ' mm.' +
      (raster && stagedRevision !== rasterRevision ? ' Browser image has unsaved changes.' : '');
  } else $('jobInfo').textContent = 'No image saved on the controller.';
  const w = s.wifi || {};
  $('networkInfo').textContent = (w.ssid ? 'Wi-Fi: ' + w.ssid + '. ' : 'Setup access point. ') +
    (w.ip ? 'Address: http://' + w.ip + '/. ' : '') + (w.ap ? 'Access point: ' + w.ap : '');
  $('build').textContent = 'Build: ' + (s.build || 'unknown');
  $('profile').textContent = 'Bluetooth profile: ' + (s.profile || 'not selected');
  if (connected && !s.legacy_supported) $('profile').textContent += ' · command compatibility is not established for this device.';
  $('diagnosticError').textContent = s.last_error || (Number(s.error) ? 'Device error code: ' + s.error : 'No reported error.');
  $('deviceError').textContent = s.last_error || (Number(s.error) ? 'Device error code: ' + s.error : '');
  $('deviceError').hidden = !$('deviceError').textContent;
  $('linkStats').textContent = 'MTU: ' + (s.mtu || '—') + ' bytes · invalid frames: ' + (s.bad_frames || 0) +
    (s.free_heap != null ? ' · free memory: ' + (Number(s.free_heap)/1024).toFixed(1) + ' KiB' : '');
  $('events').textContent = (s.events || []).slice(-20).map(e => (Number(e.ms)/1000).toFixed(3) + ' s  ' + e.direction + '  ' + e.hex).join('\n') || 'No traffic recorded.';
  updateButtons();
}
async function refresh() {
  if (polling) return;
  polling = true;
  try { paintState(await api('/api/status')); }
  catch (e) {
    $('connectionText').textContent = 'ESP32 unavailable';
    $('connectionBadge').className = 'badge';
    $('statusAge').textContent = 'Connection lost';
    if (state) state.connected = false;
    updateButtons();
  } finally { polling = false; }
}
async function refreshDevices() {
  const result = await api('/api/devices');
  devices = result.devices || []; scanActive = !!result.scanning;
  const selected = $('device').value; $('device').replaceChildren();
  const hint = document.createElement('option'); hint.value = '';
  hint.textContent = scanActive ? 'Scanning…' : devices.length ? 'Select your LaserPecker' : 'No devices found';
  $('device').append(hint);
  devices.forEach(d => {
    const option = document.createElement('option'); option.value = JSON.stringify([d.address,d.address_type]);
    option.textContent = (d.name || 'Unnamed device') + ' · ' + d.address + ' · ' + d.rssi + ' dBm';
    $('device').append(option);
  });
  if ([...$('device').options].some(o => o.value === selected)) $('device').value = selected;
  if (!selected && devices.length === 1) $('device').value = JSON.stringify([devices[0].address,devices[0].address_type]);
  $('scan').textContent = scanActive ? 'Scanning…' : 'Find engravers';
  updateButtons();
}
function geometry() {
  if (!raster) throw new Error('Choose an image first.');
  const x = Math.round(number('x',0,100)*10), y = Math.round(number('y',0,100)*10);
  if (x + raster.width > 1000 || y + raster.height > 1000) throw new Error('The image must fit inside the 100 × 100 mm work area.');
  return {x,y,width:raster.width,height:raster.height};
}
function showGeometry() {
  if (!raster) return;
  try {
    const g = geometry();
    $('geometry').textContent = (g.width/10).toFixed(1) + ' × ' + (g.height/10).toFixed(1) +
      ' mm · left ' + (g.x/10).toFixed(1) + ' · top ' + (g.y/10).toFixed(1) + ' mm';
  } catch (e) { $('geometry').textContent = e.message; }
}
function centerImage() {
  if (!raster) return;
  $('x').value = (Math.floor((1000-raster.width)/2)/10).toFixed(1);
  $('y').value = (Math.floor((1000-raster.height)/2)/10).toFixed(1);
  rasterRevision++; showGeometry(); if (state) paintState(state);
}
// Only this function defines the raster encoding sent to the firmware.
// 254 DPI = 10 pixels/mm. Each byte is 0 (burn) or 255 (skip).
function renderRaster(recenter=false) {
  if (!sourceImage) return;
  const width = Math.round(number('width',0.1,100)*10);
  const height = Math.max(1,Math.round(width*sourceImage.naturalHeight/sourceImage.naturalWidth));
  if (height > 1000) throw new Error('Reduce the width so the image is no more than 100 mm tall.');
  const canvas = $('canvas'); canvas.width = width; canvas.height = height;
  const ctx = canvas.getContext('2d',{willReadFrequently:true});
  ctx.fillStyle = '#fff'; ctx.fillRect(0,0,width,height); ctx.drawImage(sourceImage,0,0,width,height);
  const pixels = ctx.getImageData(0,0,width,height), values = new Float32Array(width*height);
  for (let i=0; i<values.length; i++) values[i]=.2126*pixels.data[i*4]+.7152*pixels.data[i*4+1]+.0722*pixels.data[i*4+2];
  const bytes = new Uint8Array(values.length), cutoff = number('threshold',1,254,true);
  const dither = $('method').value === 'dither', invert = $('invert').checked;
  for (let y=0; y<height; y++) for (let x=0; x<width; x++) {
    const i=y*width+x, value=values[i], quantized=value<cutoff?0:255;
    bytes[i]=invert?255-quantized:quantized;
    if (dither) {
      const error=value-quantized;
      if (x+1<width) values[i+1]+=error*7/16;
      if (y+1<height) {
        if (x>0) values[i+width-1]+=error*3/16;
        values[i+width]+=error*5/16;
        if (x+1<width) values[i+width+1]+=error/16;
      }
    }
    pixels.data[i*4]=pixels.data[i*4+1]=pixels.data[i*4+2]=bytes[i]; pixels.data[i*4+3]=255;
  }
  ctx.putImageData(pixels,0,0); canvas.hidden=false; $('emptyPreview').hidden=true;
  raster={width,height,bytes}; rasterRevision++;
  renderPending=false;
  $('height').value=(height/10).toFixed(1); $('thresholdValue').textContent=String(cutoff);
  $('imageInfo').textContent=sourceName + ' · ' + width + ' × ' + height + ' pixels · ' + (bytes.length/1024).toFixed(1) + ' KiB';
  if (recenter) centerImage(); else showGeometry();
  if (state) paintState(state); else updateButtons();
}
function scheduleRender() {
  clearTimeout(renderTimer);
  if (!sourceImage) { $('thresholdValue').textContent=$('threshold').value; return; }
  renderPending=true; updateButtons();
  renderTimer=setTimeout(() => { try { renderRaster(); } catch(e) { raster=null; renderPending=false; updateButtons(); message(e.message,true); } },120);
}
$('imageFile').addEventListener('change',async () => {
  const file=$('imageFile').files[0]; if (!file) return;
  const url=URL.createObjectURL(file), image=new Image();
  try {
    image.src=url; await image.decode(); sourceImage=image; sourceName=file.name;
    const maximum=Math.min(100,100*image.naturalWidth/image.naturalHeight);
    $('width').value=Math.max(.1,Math.min(Number($('width').value)||20,Math.floor(maximum*10)/10)).toFixed(1);
    renderRaster(true);
  } catch(e) { raster=null; updateButtons(); message('Could not prepare this image: '+e.message,true); }
  finally { URL.revokeObjectURL(url); }
});
['width','threshold','method','invert'].forEach(id => $(id).addEventListener('input',scheduleRender));
['x','y'].forEach(id => $(id).addEventListener('input',() => {rasterRevision++;showGeometry();if(state)paintState(state);}));
$('center').onclick=centerImage;
$('device').onchange=updateButtons;
$('firmwareFile').onchange=updateButtons;
$('scan').onclick=() => action(async () => {
  await post('/api/scan'); scanActive=true; updateButtons();
  for (let i=0;i<20;i++) {await refreshDevices(); if(!scanActive)break; await sleep(700);}
},'Bluetooth scan completed.');
$('connect').onclick=() => action(async () => {
  const device=devices.find(d => JSON.stringify([d.address,d.address_type]) === $('device').value);
  if(!device)throw new Error('Select a device first.');
  await post('/api/connect',{address:device.address,address_type:device.address_type});
},'Connection requested. Waiting for device status.',true);
$('disconnect').onclick=() => action(() => post('/api/disconnect'),'Bluetooth session disconnected. Disconnecting does not stop the engraver.');
$('query').onclick=() => action(() => post('/api/query'),'Status query sent.');
$('preview').onclick=() => action(() => {
  const g=geometry(); return post('/api/preview',{width_tenths:g.width,height_tenths:g.height,x_tenths:g.x,y_tenths:g.y,power:number('previewPower',1,5,true)});
},'Preview requested. Use Stop to end it.',true);
$('stage').onclick=() => action(async () => {
  const g=geometry(), revision=rasterRevision, body=new FormData();
  body.append('file',new Blob([raster.bytes],{type:'application/octet-stream'}),'image.raw');
  await api('/api/job?'+new URLSearchParams(g),{method:'POST',body}); stagedRevision=revision;
},'Image saved on the controller. Transfer it to the engraver next.');
$('experimental').onchange=() => action(() => post('/api/experimental',{enabled:$('experimental').checked?'1':'0'}),'Experimental command setting updated.');
$('transfer').onclick=() => action(() => post('/api/transfer'),'Image transfer requested.',true);
$('start').onclick=() => action(() => post('/api/start',{power:number('power',1,100,true),depth:number('depth',1,100,true),passes:number('passes',1,255,true)}),'Engraving requested. Check the reported machine state.',true);
$('stop').onclick=async () => {
  if(stopPending)return; stopPending=true; updateButtons();
  try {await post('/api/stop'); latchUntil=Date.now()+1000; message('Stop requested. Waiting for the engraver to confirm its state.'); await refresh();}
  catch(e){message(e.message,true);} finally{stopPending=false;updateButtons();}
};
$('saveWifi').onclick=() => action(async () => {
  if(!$('ssid').value.trim())throw new Error('Enter a Wi-Fi network name.');
  await post('/api/wifi',{ssid:$('ssid').value,password:$('wifiPassword').value}); $('wifiPassword').value='';
},'Wi-Fi settings saved. The controller may change its network address.');
$('update').onclick=() => action(async () => {
  const file=$('firmwareFile').files[0]; if(!file)throw new Error('Select an ESP32 firmware image.');
  const body=new FormData();body.append('firmware',file);await api('/api/update',{method:'POST',body});
},'Firmware accepted. The ESP32 is restarting; reconnect shortly.');
$('readGatt').onclick=async () => {
  $('readGatt').disabled=true;
  try {const services=await api('/api/gatt');$('gattData').textContent=JSON.stringify(services,null,2);$('gattData').hidden=false;}
  catch(e){message(e.message,true);}finally{$('readGatt').disabled=false;}
};
async function pollLoop(){await refresh();if(scanActive&&!commandPending){try{await refreshDevices();}catch(_){}}setTimeout(pollLoop,1000);}
updateButtons(); pollLoop();
</script>
</body></html>)html";
