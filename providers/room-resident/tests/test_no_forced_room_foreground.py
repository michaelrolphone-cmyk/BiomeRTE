
import ast, unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
files={path:(ROOT/path).read_text() for path in ('android/physical.py','android/play_avd.py','android/bridge.py','world.py')}
from types import SimpleNamespace
def extract(path, name):
    return next(node for node in ast.walk(ast.parse(files[path])) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name)
def load_method(path, name, scope):
    exec(compile(ast.Module(body=[extract(path,name)],type_ignores=[]),path,'exec'),scope)
    return scope[name]
class Foreground(unittest.TestCase):
    def test_startup_functions_cannot_launch_room(self):
        for path,name in [('android/physical.py','run'),('android/play_avd.py','serve'),('android/bridge.py','provision')]:
            src=ast.parse(files[path])
            node=src if path.endswith('physical.py') else extract(path,name)
            self.assertFalse(any(isinstance(x,ast.Attribute) and x.attr in {'activate','open_room'} for x in ast.walk(node)),path)
    def test_stale_return_does_not_launch(self):
        dst=load_method('android/bridge.py','dispatch',{})
        p=SimpleNamespace(open_room=lambda: self.fail('unexpected Room launch'))
        self.assertIsNone(dst(p,{'action':'return'},{'package':'other'},None))
    def test_explicit_open_does_and_other_input_is_normal(self):
        log=[]
        app='org.biomerte.room'
        dst=load_method('android/bridge.py','perform_input',dict(APP=app,handset=SimpleNamespace(perform=lambda *x:log.append('other'))))
        p=SimpleNamespace(open_room=lambda:log.append('explicit'),adb=None)
        self.assertEqual(app,dst(p,{'target':'open','input':{'package':app}},{'apps':[app]}))
        dst(p,{'target':'open','input':{'package':'other'}},{'apps':[app,'other']})
        dst(p,{'target':'tap','input':{'package':app}},{'apps':[app]})
        self.assertEqual(log,['explicit','other','other'])
    def test_capture_receipt_is_for_exact_shutter(self):
        events=[]
        dst=load_method('world.py','complete_renderer_capture',dict(roll=SimpleNamespace(CAPTURES={'photo','video'})))
        p=SimpleNamespace(frame_action='frame2', frame_jpeg=b'jpeg', ack=lambda *a,**kw:events.append((a,kw)))
        self.assertFalse(dst(p,dict(action='photo',id='frame1',recipe={'exact':True}),2))
        self.assertFalse(dst(p,dict(action='photo',id='frame2'),2))
        self.assertTrue(dst(p,dict(action='photo',id='frame2',recipe={'exact':True}),2))
        self.assertEqual(events,[(({'id':'frame2','ok':True},2,b'jpeg','renderer'),{'_already_ticked':True})])
    def test_world_never_emits_legacy_foreground_return(self):
        node=extract('world.py','android_poll') if any(isinstance(n,ast.FunctionDef) and n.name=='android_poll' for n in ast.walk(ast.parse(files['world.py']))) else ast.parse(files['world.py'])
        for expr in (n for n in ast.walk(node) if isinstance(n,ast.keyword) and n.arg=='action'):
            self.assertFalse(isinstance(expr.value,ast.Constant) and expr.value.value=='return')
if __name__=='__main__': unittest.main()
