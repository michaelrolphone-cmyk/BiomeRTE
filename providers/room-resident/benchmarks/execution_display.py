"""Measure a real browser's pixel canvas separately from wire delivery."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from benchmarks.execution_replay import enrolled, physical_seed, stage
from execution_authority import ExecutionAuthority
from execution_director import Director
from execution_gateway import ViewGateway
import execution_host as host
import execution_placement as placement
import server
import vast_compute


def display(url,seconds,timeout):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as driver:
        chrome = os.environ.get('CHROME') or (str(server.CHROME) if server.CHROME.exists() else None)
        with driver.chromium.launch(executable_path=chrome,headless=True) as browser:
            page = browser.new_page(viewport=dict(width=1280,height=720))
            page.set_default_timeout(timeout*1000)
            page.goto(url)
            page.wait_for_function('window.__roomViewMetrics?.presentedFrames>0')
            initial = page.evaluate('__roomViewMetrics')
            page.locator('#in').click()
            page.wait_for_timeout(seconds*1000)
            last = page.evaluate('__roomViewMetrics')
            if last['epoch']!=initial['epoch']:
                raise RuntimeError('Epoch changed during display measurement')
            elapsed = (last['nowMs']-initial['nowMs'])/1000
            fields = ('presentedFrames','distinctFrames','physicalFrames','acceptedFrames','droppedFrames','wireBytes')
            counts = {k:last[k]-initial[k] for k in fields}
            return dict(epoch=last['epoch'],first_canvas_ms=initial['firstPresentedMs'],
                        input_to_visible_ms=last['inputToVisibleMs'],wall_s=elapsed,counts=counts,
                        distinct_displayed_fps=counts['distinctFrames']/elapsed,
                        accepted_displayed_fps=counts['acceptedFrames']/elapsed,
                        stream_mbps=8*counts['wireBytes']/elapsed/1e6)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data',type=Path,default=server.DEFAULT)
    parser.add_argument('--seconds',type=float,default=20)
    parser.add_argument('--arm',choices=('local','batch','remote'),default='local')
    parser.add_argument('--isolated-software',action='store_true')
    parser.add_argument('--timeout',type=int,default=600)
    opts = parser.parse_args()
    browser = candidate = settings = None
    if opts.isolated_software:
        if opts.arm!='local' or sys.platform!='linux':
            parser.error('Preview requires a disposable local Linux environment')
        view,model = {},None
    else:
        view,model = enrolled(opts.data)
        settings = vast_compute.Settings(opts.data)
        if opts.arm=='remote':
            errors = []
            hosts = placement.available(settings,memory_bytes=4<<30,cpu=2,
                  primary_reserve_gpu_bytes=2<<30,gpu_bytes=2<<30,errors=errors)
            if not hosts:
                raise RuntimeError('No existing eligible hardware. '+str(errors))
            candidate = hosts[0]
    with stage() as (root,files,source), tempfile.TemporaryDirectory() as tmp, \
            ExecutionAuthority(Path(tmp)/'mac.db') as a:
        if opts.isolated_software:
            browser = [os.environ['CHROME'],'--headless','--no-sandbox','--disable-dev-shm-usage',
                       '--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader',
                       '--user-data-dir='+tmp+'/browser']
        origin = physical_seed(view,source,Path(tmp))
        a.seed(origin,clock=host.unpack(origin)['state']['clock'])
        move = Director(a,source,model=model,settings=settings,files=files,root=root)
        owner = ViewGateway(a)
        with owner.listen() as url, move.run(candidate,browser_command=browser,
                   batch=opts.arm=='batch',timeout=opts.timeout) as ch:
            owner.bind(ch)
            metrics = display(url,opts.seconds,opts.timeout)
            status = ch.call('status')
            print(json.dumps(dict(enrolled=bool(view),source_sha256=source,requested=opts.arm,
                  actual_batch_calls=status['batch'].get('remote',0),device=status['device'],
                  display=metrics),indent=2),flush=True)
            ch.drain(opts.timeout)


if __name__=='__main__':
    main()
