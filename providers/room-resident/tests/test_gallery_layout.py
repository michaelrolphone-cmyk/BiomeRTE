"""Exercise the actual media dialog CSS at narrow and desktop widths."""
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

WEB = Path(__file__).resolve().parents[1] / "web"


class GalleryLayoutTest(unittest.TestCase):
    def test_media_details_fit_viewport(self):
        chrome = os.environ.get("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome")
        if not chrome:
            mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
            chrome = str(mac) if mac.exists() else None
        if not chrome:
            self.skipTest("Chromium is not installed")
        dialog = re.search(r'<dialog id="media-dialog".*?</dialog>', (WEB / "index.html").read_text(), re.S).group()
        dialog = dialog.replace('<dialog ', '<dialog open ', 1)
        for control in ("media-save", "media-controls", "media-lora-label", "media-prompt-panel", "media-transform", "media-checkpoint-now", "media-checkpoint-test", "media-transform-result", "media-retry", "media-delete"):
            dialog = re.sub(r'(id="' + control + r'") hidden', r'\1', dialog)
        fixture = '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>' + (WEB / "room.css").read_text() + '</style>' + dialog + """<script>
document.getElementById('media-title').textContent='Raw shutter preview';
document.getElementById('media-quality').textContent='High quality photo';
document.getElementById('media-transform-status').textContent='Test only: fixed model, seed and strength. Original photos stay unchanged. Waiting for the current model job.';
document.getElementById('media-meta').textContent='Rear camera · 2160 × 3840 · Saved on phone';
document.getElementById('media-transform').textContent='Photorealistic transform of rendered photo';
document.getElementById('media-lora').add(new Option('Long completed LoRA training adapter name that must fit the phone','adapter'));
</script>"""
        source=(WEB / "gallery.js").read_text()
        start=source.index('// "Created with"')
        end=source.index('export function mountGallery',start)
        renderer=source[start:end].replace("export function renderInferenceProvenance", "function renderInferenceProvenance")
        stage={"label":"Image inference","model":"Z-Image Turbo", "baseRevision":"e"*40,
               "configuredSteps":9, "actualSteps":5, "adapters":[
                   {"kind":"trained","order":1,"name":"Long model name "*9,"trainingModelVersion":2,"checkpointStep":108,"weight":0.5,"sha256":"f"*64},
                   {"kind":"imported","order":2,"name":"Long imported LoRA "*6,"adapterId":"c"*32,"repository":"model/repository","revision":"e"*40,"weight":0,"sha256":"a"*64}],
               "prompt":"Long original prompt "+"x"*150}
        proof=dict(schema=1,resultId="a"*32,sourceCaptureId="b"*32,sourceVariant="raw",status="recovered",stages=[stage])
        fixture=fixture.replace("</script>", "\n"+renderer+"\nconst provenance=document.createElement('section');provenance.className='inference-provenance';provenance.id='media-inference-provenance';document.getElementById('media-meta').after(provenance);renderInferenceProvenance(provenance,"+json.dumps(proof)+");\n</script>")
        widths = [320, 390, 430, 1024]
        frames = "".join('<iframe style="width:%dpx;height:740px;border:0" srcdoc="%s"></iframe>' % (w, html.escape(fixture, quote=True)) for w in widths)
        page = '<!doctype html>' + frames + """<pre id="results">pending</pre><script>
window.addEventListener('load', () => {
const result = Array.from(document.querySelectorAll('iframe')).map(f => {
const d=f.contentDocument, caption=d.getElementById('media-caption'), bottom=d.getElementById('media-bottom'), panel=d.getElementById('media-dialog'), details=caption.firstElementChild;
const rect=caption.getBoundingClientRect(), detail=details.getBoundingClientRect(), provenance=d.getElementById("media-inference-provenance");
return {width:f.clientWidth, provenanceOverflow:provenance.scrollWidth-provenance.clientWidth, captionOverflow:caption.scrollWidth-caption.clientWidth, footerOverflow:bottom.scrollWidth-bottom.clientWidth, dialogOverflow:panel.scrollWidth-panel.clientWidth, textWidth:detail.width, available:rect.width, transformWidth:d.getElementById('media-transform').getBoundingClientRect().width};
});
document.getElementById('results').textContent=JSON.stringify(result);
});
</script>"""
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test.html"
            file.write_text(page)
            proc = subprocess.run([chrome, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--user-data-dir=" + str(Path(tmp) / "profile"), "--dump-dom", "--virtual-time-budget=3000", file.as_uri()], capture_output=True, text=True, timeout=45, check=True)
        results = json.loads(re.search(r'<pre id="results">(.*?)</pre>', proc.stdout, re.S).group(1))
        self.assertEqual(len(results), len(widths))
        for result in results:
            with self.subTest(width=result["width"]):
                self.assertLessEqual(result["provenanceOverflow"], 1)
                self.assertLessEqual(result["captionOverflow"], 1)
                self.assertLessEqual(result["footerOverflow"], 1)
                self.assertLessEqual(result["dialogOverflow"], 1)
                self.assertGreaterEqual(result["textWidth"], result["available"] - 2)
                if result["width"] <= 780:
                    self.assertGreaterEqual(result["transformWidth"], result["available"] - 2)
        print(results)


if __name__ == "__main__":
    unittest.main()
