import ast
import re
from pathlib import Path
import unittest
ROOT=Path(__file__).resolve().parents[1]
class CaptureStaticAssets(unittest.TestCase):
    def test_every_owner_route_serves_capture_module_dependencies(self):
        expected={'/film.js','/view_capture.js','/tool_contact.js','/college_inventory.js','/room_fabric.js','/room_fabric_rest.json'}
        for filename in ('server.py','lan.py','mac-away-support/lan.py'):
            tree=ast.parse((ROOT/filename).read_text())
            lists=[{n.value for n in ast.walk(node) if isinstance(n,ast.Constant) and isinstance(n.value,str)}
                   for node in ast.walk(tree) if isinstance(node,(ast.Set,ast.Tuple))]
            actual=next(s for s in lists if '/app.js' in s and '/gallery.js' in s)
            self.assertTrue(expected<=actual,(filename,expected-actual))

    def test_owner_reachable_modules_including_private_receiver(self):
        visited=set()
        def visit(name):
            if name in visited:return
            visited.add(name)
            if name.endswith('.js'):
                code=(ROOT/'web'/name).read_text()
                for child in re.findall(r'''(?:from\s*|import\s*\()['"]\./([^'"]+)''',code):
                    visit(child)
        visit('app.js')
        for filename in ('server.py','lan.py','mac-away-support/lan.py'):
            tree=ast.parse((ROOT/filename).read_text())
            assets={n.value for node in ast.walk(tree) if isinstance(node,(ast.Tuple,ast.Set))
                    for n in ast.walk(node) if isinstance(n,ast.Constant) and isinstance(n.value,str)}
            self.assertEqual({'/'+name for name in visited}-assets,set(),filename)
