"""Actual mobile owner controls backed by a disposable Room server, no brain."""
import asyncio,json,os,shutil,subprocess,tempfile,threading,time,unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from browser_page import owner_page
from server import Resident,Handler
PROBE=b"""<script>
(async()=>{
const $=selector=>document.querySelector(selector),wait=ms=>new Promise(r=>setTimeout(r,ms));
const until=async(f)=>{for(let i=0;i<100;i++){if(f())return;await wait(100)}throw Error('Timed out waiting for owner UI')};
try{
 await until(()=>$('#tx-add')?.onclick&&$('#style-toggle')?.onclick);
 $('#style-toggle').click();$('#workshop').open=true;
 $('#tx-kind').value='panel';$('#tx-kind').dispatchEvent(new Event('change'));
 $('#tx-count').value='2';$('#tx-mat').value='denim';$('#tx-pattern').value='check';
 $('#tx-width').value='42';$('#tx-length').value='32';$('#tx-add').click();
 await until(()=>$('#tx-status').textContent.includes('Supplies added'));
 await until(()=>$('#tx-inspect').options.length>=2);
 $('#tx-inspect').selectedIndex=0;$('#tx-inspect').dispatchEvent(new Event('change'));
 const selected=$('#tx-inspect').value;
 $('#tx-fit-width').value='1.25';$('#tx-fit-length').value='1.1';$('#tx-anchor').checked=false;
 $('#tx-fit').click();await until(()=>$('#tx-status').textContent.includes('Piece settings saved'));
 $('#tx-replacement').value='jersey';$('#tx-change').click();
 await until(()=>$('#tx-status').textContent.includes('Changed '+selected));
 await until(()=>$('#tx-detail').textContent.includes('jersey'));
 const panel=$('#workshop'),bounds=panel.getBoundingClientRect();
 const result={ok:true,selected,items:$('#tx-inspect').options.length,viewport:innerWidth,panelWidth:bounds.width,bodyWidth:document.documentElement.scrollWidth,visible:bounds.width>0&&!$('#style-panel').hidden};
 if(!result.visible||result.viewport!==390||result.bodyWidth>391)throw Error(JSON.stringify(result));
 await fetch('/fixture-result',{method:'POST',body:JSON.stringify(result)});
}catch(e){await fetch('/fixture-result',{method:'POST',body:JSON.stringify({error:String(e)})});}
})();
</script>"""

class TextileOwnerBrowser(unittest.TestCase):
    def test_mobile_owner_supplies_and_fits_two_panels(self):
        try:import aiohttp
        except ImportError:self.skipTest('aiohttp unavailable for isolated Chrome DevTools')
        chrome=os.getenv('CHROME') or shutil.which('chromium') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        if not Path(chrome).is_file():self.skipTest('Chrome unavailable')
        result={};done=threading.Event();page=owner_page().replace(b'</body>',PROBE+b'</body>')
        self.assertIn(PROBE,page)
        class FixtureHandler(Handler):
            def do_GET(self):
                if self.path=='/':
                    self.send_response(200);self.send_header('Content-Type','text/html');self.send_header('Content-Length',str(len(page)));self.end_headers();self.wfile.write(page);return
                super().do_GET()
            def do_POST(self):
                if self.path=='/fixture-result':
                    result.update(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.send_response(204);self.end_headers();done.set();return
                super().do_POST()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);resident=Resident(root/'data');resident.world.s['silk']=True
            with ThreadingHTTPServer(('127.0.0.1',0),FixtureHandler) as server:
                server.resident=resident
                threading.Thread(target=server.serve_forever,daemon=True).start()
                profile=root/'browser';profile.mkdir()
                proc=subprocess.Popen([chrome,'--headless=new','--remote-debugging-port=0','--no-first-run','--disable-background-timer-throttling','--disable-renderer-backgrounding','--user-data-dir='+str(profile),'about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                async def browser():
                    for _ in range(100):
                        portfile=profile/'DevToolsActivePort'
                        if portfile.is_file():break
                        await asyncio.sleep(.1)
                    port=portfile.read_text().splitlines()[0]
                    async with aiohttp.ClientSession() as session:
                        async with session.get('http://127.0.0.1:'+port+'/json') as response:tabs=await response.json()
                        tab=next(x for x in tabs if x['type']=='page')
                        async with session.ws_connect(tab['webSocketDebuggerUrl']) as ws:
                            async def command(i,method,params):
                                await ws.send_json(dict(id=i,method=method,params=params))
                                while True:
                                    data=await ws.receive_json()
                                    if data.get('id')==i:
                                        assert 'error' not in data,data
                                        return
                            await command(1,'Emulation.setDeviceMetricsOverride',dict(width=390,height=844,deviceScaleFactor=1,mobile=True))
                            await command(2,'Page.navigate',dict(url=f'http://127.0.0.1:{server.server_port}/#owner={resident.keys["owner"]}'))
                            await asyncio.to_thread(done.wait,25)
                try:
                    asyncio.run(browser())
                    self.assertTrue(result.get('ok'),result)
                    stock=resident.world.s['textiles'];self.assertEqual(len(stock['pieces']),2)
                    selected=next(x for x in stock['pieces'] if x['id']==result['selected'])
                    self.assertEqual(selected['fit']['width'],1.25);self.assertEqual(selected['fit']['length'],1.1)
                    self.assertFalse(selected['fit']['anchoring']);self.assertEqual(selected['material']['name'],'jersey')
                    self.assertEqual(selected['material']['pattern'],'check')
                    sibling=next(x for x in stock['pieces'] if x['id']!=selected['id'])
                    self.assertEqual(sibling['material']['name'],'denim')
                    print('mobile actual owner controls',result)
                finally:
                    proc.terminate()
                    try:proc.wait(10)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()
                    resident.stop.set();server.shutdown();resident.world.db.close()
