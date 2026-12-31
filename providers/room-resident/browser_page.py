"""Build the public Room interface once, before accepting requests."""
from functools import lru_cache
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
BUNDLER = ROOT/'node_modules/.bin/esbuild'


@lru_cache(maxsize=1)
def owner_page():
    # No secondary script, import-map or stylesheet requests on the phone.
    # The private Portrait and all user data still require authentication.
    web = ROOT/'web'
    page = (web/'index.html').read_bytes()
    css = (web/'room.css').read_bytes()
    # Portrait's authenticated rig module imports "three" at runtime. Re-export
    # the same Three.js instance the app uses, including its named exports.
    js = subprocess.run([str(BUNDLER), '--bundle', '--format=esm',
                         '--target=es2020', '--minify', '--charset=utf8',
                         '--legal-comments=inline'], cwd=ROOT, check=True,
                        input=b'export * from "three"; import "./web/app.js";',
                        stdout=subprocess.PIPE, timeout=30).stdout
    if (not js or b'</script' in js.lower() or b'</style' in css.lower()
            or page.count(b'<!-- ROOM_STYLE -->') != 1
            or page.count(b'<!-- ROOM_APP -->') != 1):
        raise ValueError('Invalid Room browser bundle')
    page = page.replace(b'<!-- ROOM_STYLE -->', b'<style>'+css+b'</style>')
    return page.replace(b'<!-- ROOM_APP -->', js)
