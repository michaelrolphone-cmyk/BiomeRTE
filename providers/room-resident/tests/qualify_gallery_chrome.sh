#!/usr/bin/env bash
# Neutral actual DOM qualification; no account, site, resident or GPU operation.
set -euo pipefail
cd "$(dirname "$0")/.."
fixture=$(mktemp -d "${TMPDIR:-/tmp}/room-gallery-browser.XXXXXX")
cp web/gallery.js web/training.js web/room.css "$fixture/"
cp tests/gallery-browser-fixture.mjs "$fixture/test.mjs"
python3 - "$fixture" <<'PY'
from pathlib import Path
import re,sys
p=Path(sys.argv[1]);s=Path('web/index.html').read_text()
s=re.sub(r'<script[^>]*>.*?</script>','',s,flags=re.S)
(p/'index.html').write_text(s.replace('</body>','<pre id="test-result">RUNNING</pre><script type="module" src="./test.mjs"></script></body>'))
PY
(
 cd "$fixture"
 python3 -u - <<'PY'
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
s=ThreadingHTTPServer(("127.0.0.1",0),SimpleHTTPRequestHandler);Path("port").write_text(str(s.server_port))
s.serve_forever()
PY
) > "$fixture/http.log" 2>&1 &
srv=$!
trap 'kill "$srv" 2>/dev/null || true' EXIT
for i in 1 2 3 4 5 6 7 8 9 10; do test -f "$fixture/port" && break;sleep .1;done
port=$(cat "$fixture/port")
chrome=${CHROME_BIN:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
"$chrome" --headless=new --disable-gpu --disable-extensions --disable-background-networking --no-first-run --no-proxy-server --host-resolver-rules="MAP room-fixture.test 127.0.0.1" --user-data-dir="$fixture/chrome" --window-size=390,800 --virtual-time-budget=5000 --dump-dom "http://room-fixture.test:$port/" > "$fixture/result.html" 2> "$fixture/chrome.log"
grep -o '<pre id="test-result">[^<]*' "$fixture/result.html" | tail -1
grep -q '<pre id="test-result">PASS ' "$fixture/result.html"
