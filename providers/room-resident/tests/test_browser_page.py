"""Run a cold login and the same bare import used by the private Portrait kit."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

from browser_page import owner_page


class BundledLogin(unittest.TestCase):
    def test_huggingface_repo_prefilled_and_editable(self):
        from html.parser import HTMLParser
        class Inputs(HTMLParser):
            def __init__(self):
                super().__init__();self.attrs=None
            def handle_starttag(self,tag,attrs):
                values=dict(attrs)
                if tag=='input' and values.get('id')=='training-hf-url':self.attrs=values
        parser=Inputs();parser.feed((Path(__file__).resolve().parents[1]/'web/index.html').read_text())
        self.assertEqual(parser.attrs['value'],'https://huggingface.co/Alex995647/loras-z-image-turbo/tree/main')
        self.assertNotIn('disabled',parser.attrs);self.assertNotIn('readonly',parser.attrs)

    def test_login_and_dynamic_rig_without_any_other_files(self):
        chrome = (os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome')
                  or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        if not Path(chrome).is_file():
            self.skipTest('Chrome is unavailable')
        # Exercise the public interface and a fresh module, without a private
        # release, owner credentials, an emulator, or access to the real Room.
        probe = b"""<script type="module">
          const kit = URL.createObjectURL(new Blob([
            'import {Matrix4} from "three"; export const joint = new Matrix4();'
          ], {type:'text/javascript'}));
          const {joint} = await import(kit);
          const {Matrix4} = await import('three');
          if (joint instanceof Matrix4 && document.querySelector('#login').offsetHeight
              && document.querySelector('#load-error').hidden)
            document.body.dataset.ready='rig-and-login';
        </script>"""
        page = owner_page().replace(b'</body>', probe+b'</body>')
        missing = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path != '/':
                    if self.path != '/favicon.ico':
                        missing.append(self.path)
                    return self.send_error(404)
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(page)))
                self.end_headers()
                self.wfile.write(page)

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as httpd, tempfile.TemporaryDirectory() as profile:
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                result = subprocess.run([chrome, '--headless=new', '--disable-extensions',
                    '--no-first-run', '--disable-sync', '--user-data-dir='+profile,
                    '--virtual-time-budget=5000', '--dump-dom',
                    f'http://127.0.0.1:{httpd.server_port}/'], capture_output=True, timeout=40, check=True)
                self.assertEqual(missing, [])
                self.assertTrue(b'data-ready="rig-and-login"' in result.stdout,
                                'Bundled login or dynamic Portrait import failed')
            finally:
                httpd.shutdown()
