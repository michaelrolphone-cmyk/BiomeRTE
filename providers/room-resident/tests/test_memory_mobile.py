"""Exercise the bundled mobile editor against an isolated, real Room notebook."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from browser_page import owner_page
import server


PROBE = r"""<!doctype html><meta charset="utf-8">
<body data-result="starting">
<script>
sessionStorage.setItem('owner', __TEST_OWNER__);
const frame = document.createElement('iframe');
frame.style.cssText = 'width:360px;height:550px;border:0;display:block';
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const check = (ok, reason) => { if (!ok) throw Error(reason); };
async function until(test, reason) {
  for (let i=0; i<120; i++) { if (test()) return; await delay(25); }
  throw Error(reason);
}
frame.onload = async () => {
  try {
    const d = frame.contentDocument, w = frame.contentWindow;
    const find = s => d.querySelector(s);
    await until(() => !find('#home').hidden, 'login');
    find('[data-tab="info"]').click();
    find('#open-log').click();
    await until(()=>find('#log-content').textContent.includes('Example input'),'log input');
    find('#log-out').click();
    await until(()=>find('#log-content').textContent.includes('Example output'),'log output');
    find('#log-raw').click();
    await until(()=>find('#log-content').textContent==='{"reply":"Example output"}','exact raw');
    check(find('#llm-log').scrollWidth<=find('#llm-log').clientWidth,'log overflow');
    find('#log-close').click();
    find('[data-tab="memory"]').click();
    await until(() => find('#notes .note-edit'), 'load-notes');
    find('#personality-edit').click();
    await until(()=>find('#personality-dialog').open,'open-personality');
    const custom=find('#personality-text');
    check(custom.value==='','initial custom instructions');
    const customText='Be curious and friendly.\nTry your own ideas.';
    custom.value=customText;
    frame.style.height='280px';
    await until(()=>w.innerHeight===280,'personality keyboard viewport');
    const customSave=find('#personality-save'), customRect=customSave.getBoundingClientRect();
    check(customRect.top>=0&&customRect.bottom<=w.innerHeight,'personality save clipped');
    customSave.click();
    await until(()=>!find('#personality-dialog').open,'personality saved');
    find('#personality-edit').click();
    await until(()=>find('#personality-dialog').open,'reopen-personality');
    check(custom.value===customText,'personality exact readback');
    find('#personality-cancel').click();
    frame.style.height='550px';
    await until(()=>w.innerHeight===550,'restore height after personality edit');
    find('#note-tiktok').click();
    await until(()=>find('#app-instructions-dialog').open,'app instructions open');
    const appField=find('#app-instructions-text'),appText='Prefer landscape tutorials.\nA second line.';
    appField.value=appText;
    frame.style.height='280px';await until(()=>w.innerHeight===280,'app instruction keyboard viewport');
    const ar=find('#app-instructions-save').getBoundingClientRect();
    check(ar.top>=0&&ar.bottom<=w.innerHeight,'app instructions save clipped');
    find('#app-instructions-save').click();await until(()=>!find('#app-instructions-dialog').open,'app instructions saved');
    find('#note-tiktok').click();await until(()=>find('#app-instructions-dialog').open,'app instructions reopen');
    check(appField.value===appText,'owner app instructions exact readback');
    find('#app-instructions-cancel').click();
    frame.style.height='550px';await until(()=>w.innerHeight===550,'restore height after app edit');
    find('#system-prompt-edit').click();
    await until(()=>find('#system-prompt-dialog').open,'system prompt opens');
    const systemField=find('#system-prompt-text'), layer=find('#system-prompt-layer');
    const selectLayer=value=>{layer.value=value;layer.dispatchEvent(new w.Event('change',{bubbles:true}));};
    check(layer.value==='quick'&&systemField.value.includes('What are my goals and intentions?'),'quick layer opens');
    selectLayer('full');const originalTemplate=systemField.value;
    check(originalTemplate.includes('Room messages reach'),'complete default visible');
    selectLayer('quick');const originalQuick=systemField.value;
    const quickEdit='\nMy quick layer.\n';
    systemField.value=quickEdit;
    selectLayer('critical');const originalCritical=systemField.value;
    const criticalEdit='\nMy critical layer.\n';
    systemField.value=criticalEdit;
    selectLayer('reflect');check(systemField.value.includes('Reflective thought:'),'reflect untouched');
    selectLayer('deep');check(systemField.value.includes('Deep thought:'),'deep untouched');
    selectLayer('full');
    const expected=originalTemplate.replace('{{#quick}}'+originalQuick+'{{/quick}}','{{#quick}}'+quickEdit+'{{/quick}}').replace('{{#critical}}'+originalCritical+'{{/critical}}','{{#critical}}'+criticalEdit+'{{/critical}}');
    check(systemField.value===expected,'only selected layer bodies changed');
    find('#system-prompt-save').click();
    await until(()=>!find('#system-prompt-dialog').open,'layer prompts saved');
    find('#system-prompt-edit').click();await until(()=>find('#system-prompt-dialog').open,'layer editor reopens');
    check(systemField.value===quickEdit,'quick layer persisted');selectLayer('critical');check(systemField.value===criticalEdit,'critical layer persisted');
    selectLayer('full');check(systemField.value===expected,'exact full template readback');
    systemField.value='My precise system prompt.\n';
    frame.style.height='280px';
    await until(()=>w.innerHeight===280,'system prompt keyboard viewport');
    const sysRect=find('#system-prompt-save').getBoundingClientRect();
    check(sysRect.top>=0&&sysRect.bottom<=w.innerHeight,'system prompt save clipped');
    find('#system-prompt-save').click();
    await until(()=>!find('#system-prompt-dialog').open,'system prompt saved');
    find('#system-prompt-edit').click();
    await until(()=>find('#system-prompt-dialog').open,'system prompt reopens');
    check(layer.value==='quick'&&systemField.value==='','missing layer starts blank');
    selectLayer('full');check(systemField.value==='My precise system prompt.\n','system prompt exact readback');
    selectLayer('deep');systemField.value='My new deep prompt';selectLayer('full');
    check(systemField.value==='My precise system prompt.\n\n{{#deep}}My new deep prompt{{/deep}}','missing layer appended losslessly');
    systemField.value='{{#quick}}A{{/quick}}{{#quick}}B{{/quick}}';
    selectLayer('quick');
    check(layer.value==='full'&&systemField.value==='{{#quick}}A{{/quick}}{{#quick}}B{{/quick}}','ambiguous sections preserve raw template');
    find('#system-prompt-cancel').click();
    frame.style.height='550px';
    await until(()=>w.innerHeight===550,'restore after system editor');
    const mode=name=>find('#room-layout [data-layout='+name+']').click();
    const world=find('#world'), tools=find('#workspace > aside'), area=find('#workspace');
    for(const width of [360,1280,320]){
      frame.style.width=width+'px';
      await until(()=>w.innerWidth===width,'resize layout');
      mode('tools');
      check(!world.offsetWidth && tools.offsetHeight===area.offsetHeight && tools.offsetWidth===area.offsetWidth,'tools size '+width);
      check(find('#room-layout').scrollWidth<=find('#room-layout').clientWidth,'switch overflow');
      mode('scene');
      check(!tools.offsetWidth && world.offsetHeight===area.offsetHeight && world.offsetWidth===area.offsetWidth,'scene size '+width);
      mode('split');
      check(world.offsetHeight && tools.offsetHeight && !find('#memory').hidden,'split restore');
    }
    frame.style.width='360px';
    await until(()=>w.innerWidth===360,'restore width');
    find('#notes .note-edit').click();
    const dialog = find('#note-dialog'), fields = find('.note-fields');
    const body = find('#note-body'), save = find('#note-save');
    check(dialog?.open && body.value === 'Practice weekly', 'open-editor');
    function hitSave() {
      const r = save.getBoundingClientRect();
      check(r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= w.innerHeight &&
            r.left >= 0 && r.right <= w.innerWidth, 'save-clipped '+[r.top,r.bottom,r.left,r.right,w.innerWidth,w.innerHeight].join(','));
      const hit = d.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      check(hit && save.contains(hit), 'save-covered');
      return save;
    }
    function write(value) {
      body.focus();
      body.value = value;
      body.dispatchEvent(new w.Event('input', {bubbles:true}));
    }
    hitSave();
    body.focus();
    frame.style.height = '280px'; // viewport remaining above a mobile keyboard
    await until(() => w.innerHeight === 280, 'resize');
    await delay(100);
    check(['auto','scroll'].includes(w.getComputedStyle(fields).overflowY), 'scroll-disabled');
    fields.scrollTop = 0;
    const top = body.getBoundingClientRect().top;
    hitSave();
    fields.scrollTop = fields.scrollHeight;
    check(fields.scrollTop > 0 && body.getBoundingClientRect().top < top, 'scroll-stuck');
    write('PIN 1234');
    hitSave().click();
    await until(() => !save.disabled && find('#note-edit-status').textContent.trim(), 'validation');
    check(dialog.open && body.value === 'PIN 1234', 'lost-draft');
    const revised = 'in 2026 reach 1000 followers';
    write(revised);
    hitSave().click();
    await until(() => !dialog.open && find('#notes article p')?.textContent === revised, 'save-readback');
    find('#notes .note-edit').click();
    const del=find('#note-delete'),rect=del.getBoundingClientRect();
    check(rect.right<=w.innerWidth && rect.width>0,'delete clipped');
    w.confirm=()=>false;
    del.click();
    check(dialog.open,'delete cancel');
    w.confirm=()=>true;
    del.click();
    await until(()=>!dialog.open&&!find('#notes .note-edit'),'delete readback');
    const reset = find('#reset-resident');
    reset.scrollIntoView({block:'center'});
    const box = reset.getBoundingClientRect();
    check(d.elementFromPoint(box.x+box.width/2,box.y+box.height/2)===reset, 'reset-covered');
    let asked=0;
    w.confirm=()=>{asked++;return false};
    reset.click();
    check(find('#reset-dialog').open && find('#reset-confirm').disabled,'reset selection starts empty');
    check(find('#reset-dialog').querySelectorAll('input[type=checkbox]').length===5,'five reset categories');
    const resetRect=find('#reset-confirm').getBoundingClientRect();
    check(resetRect.bottom<=w.innerHeight&&resetRect.top>=0,'reset button clipped');
    find('#reset-cancel').click();
    check(!find('#reset-dialog').open&&!asked&&!reset.disabled,'reset-cancel');
    reset.click();
    find('#reset-dialog input[value=logs]').click();
    check(!find('#reset-confirm').disabled,'enable selected reset');
    find('#reset-confirm').click();
    check(asked===1&&find('#reset-dialog').open&&!reset.disabled,'reset confirm canceled');
    w.confirm=()=>true;
    find('#reset-confirm').click();
    await until(()=>w.sessionStorage.getItem('room-reset-ticket'), 'reset-request');
    await until(()=>find('#reset-progress').textContent.includes('Resetting'), 'reset-progress');
    document.body.dataset.result = 'mobile-memory-passed';
  } catch (e) { document.body.dataset.result = String(e.message).slice(0,100); }
};
frame.src = '/test-view';
document.body.append(frame);
</script>"""


class MobileMemory(unittest.TestCase):
    def test_scroll_validate_save_and_read_back(self):
        chrome = (os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome')
                  or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        if not Path(chrome).is_file():
            self.skipTest('Chrome is unavailable')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            resident = server.Resident(root/'test-data')
            world = resident.world
            self.addCleanup(world.db.close)
            with world.lock, world.db:
                world.vault.owner_edit(dict(op='save', title='Dance plan',
                                            body='Practice weekly', kind='goal'), time.time())
            import model_log
            with world.db:
                model_log.init(world.db)
                world.db.execute('INSERT INTO model_calls(started,kind,model,request,response,elapsed,status) VALUES(?,?,?,?,?,?,?)',
                    (1,'decision','fixture',b'{"prompt":"Example input"}',b'{"reply":"Example output"}',12,200))
            app = owner_page()
            probe = PROBE.replace('__TEST_OWNER__', json.dumps(resident.keys['owner'])).encode()

            class ProbeHandler(server.Handler):
                def route(self):
                    if self.command == 'GET' and self.path in ('/test', '/test-view'):
                        # Only this loopback test fixture permits embedding the bundle.
                        # All notebook requests use the actual authenticated handler.
                        page = probe if self.path == '/test' else app
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(page)))
                        self.end_headers()
                        return self.wfile.write(page)
                    if self.path == '/api/observer':
                        return self.reply(200, {'waiting': True})
                    return super().route()

            with server.Server(resident, 0) as httpd:
                httpd.RequestHandlerClass = ProbeHandler
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                try:
                    result = subprocess.run([
                        chrome, '--headless=new', '--disable-extensions', '--no-first-run',
                        '--disable-sync', '--user-data-dir='+str(root/'chrome'),
                        '--user-agent=Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36',
                        '--window-size=460,700', '--virtual-time-budget=15000', '--dump-dom',
                        f'http://127.0.0.1:{httpd.server_port}/test'
                    ], capture_output=True, timeout=60, check=True)
                finally:
                    httpd.shutdown()
            marker = result.stdout.partition(b'data-result="')[2].partition(b'"')[0]
            self.assertEqual(marker, b'mobile-memory-passed')
            self.assertTrue(resident.stop.is_set())
            self.assertEqual(json.loads((resident.data/'reset.json').read_text())['status'], 'pending')
            self.assertEqual(json.loads((resident.data/'reset.json').read_text())['selected'], ['logs'])
            with world.lock:
                self.assertEqual([n['note'] for n in world.vault.search()],
                                 [])


if __name__ == '__main__':
    unittest.main()
