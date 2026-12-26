"""Focused system windows must be honest and privacy-screened even when a task remains resumed."""
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import handset
from live_capture import packet
import io

HERE=Path(__file__).resolve().parent

HARNESS=r"""
import java.util.*;
import java.io.*;
public class FocusFixture {
    public static class Component {
        final String name; Component(String s){name=s;}
        public String flattenToShortString(){return name;}
    }
    public static class Task {
        public Component topActivity; public Object topActivityInfo=null;
        Task(String s){topActivity=new Component(s);}
    }
    public static class ATM {
        String component="org.example.launcher/.Main";
        public List<Task> getTasks(int n,boolean a,boolean b,int d){return Arrays.asList(new Task(component));}
    }
    public static class Node {
        final int id; final String pkg; String text="ordinary control"; boolean password=false,editable=false,visible=true; List<Node> children=new ArrayList<>();
        Node(int i,String p){id=i;pkg=p;}
        public int getWindowId(){return id;}
        public String getPackageName(){return pkg;}
        public String getClassName(){return "android.widget.TextView";}
        public String getViewIdResourceName(){return "control";}
        public String getContentDescription(){return "";}
        public String getHintText(){return "";}
        public String getText(){return text;}
        public boolean isPassword(){return password;}
        public boolean isVisibleToUser(){return visible;}
        public boolean isEditable(){return editable;}
        public int getChildCount(){return children.size();}
        public Node getChild(int i){return children.get(i);}
    }
    public static class Window {
        final int id,type,display,layer; Node root; boolean focused,active;
        Window(int i,int t,int d,int l,Node n,boolean f,boolean a){id=i;type=t;display=d;layer=l;root=n;focused=f;active=a;}
        public int getId(){return id;}
        public int getType(){return type;}
        public int getDisplayId(){return display;}
        public int getLayer(){return layer;}
        public Node getRoot(){return root;}
        public boolean isFocused(){return focused;}
        public boolean isActive(){return active;}
    }
    public static class UI {
        Node activeRoot; List<Window> windows=new ArrayList<>();
        public Node getRootInActiveWindow(){return activeRoot;}
        public List<Window> getWindows(){return windows;}
    }
    static void need(boolean result,String msg){if(!result)throw new AssertionError(msg);}
    static void rejects(UI ui,ATM atm) throws Exception {
        try { RoomCapture.focusedWindow(ui,atm);throw new AssertionError("unverified window admitted"); }
        catch(IOException expected){}
    }
    public static void main(String[] args) throws Exception {
        ATM atm=new ATM(); UI ui=new UI();
        Node app=new Node(1,"org.example.launcher");
        Window task=new Window(1,1,0,0,app,true,true);ui.activeRoot=app;ui.windows.add(task);
        Map<String,Object> normal=RoomCapture.focusedWindow(ui,atm);
        need("org.example.launcher/.Main".equals(normal.get("component")),"ordinary exact activity");
        need(!Boolean.TRUE.equals(normal.get("overlay")),"ordinary not overlay");
        need("".equals(RoomCapture.focusedProtection(normal)),"ordinary privacy behavior retained");
        Node shade=new Node(22,"com.android.systemui");shade.text="Wi-Fi";
        Window overlay=new Window(22,3,0,7,shade,true,true);
        task.active=false;task.focused=false;ui.windows.add(overlay);
        // Accessibility active root may lag focus; actual window root is authoritative.
        Map<String,Object> first=RoomCapture.focusedWindow(ui,atm);
        need("com.android.systemui/@window-22".equals(first.get("component")),"system focus identity");
        need("org.example.launcher/.Main".equals(first.get("resumed")),"resumed task remains separate");
        need(first.get("root")==shade,"exact focused root");
        need("".equals(RoomCapture.focusedProtection(first)),"non-sensitive overlay allowed");
        need(RoomCapture.sameFocusedWindow(first,RoomCapture.focusedWindow(ui,atm)),"stable focus");
        ui.activeRoot=shade;
        Window otherDisplay=new Window(31,3,1,8,null,true,true);ui.windows.add(otherDisplay);
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"secondary display excluded");
        ui.windows.remove(otherDisplay);

        // An unrelated background root cannot veto the verified focused display.
        app.password=true;
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"unrelated background password does not classify focus");
        app.password=false;app.text="Verification code";
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"background label does not classify focus");
        app.text="ordinary control";
        shade.text="Pin notification";
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"ordinary pin control stays public");
        shade.text="Password manager";
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"ordinary app label stays public");
        shade.text="PIN";shade.editable=true;
        need("credential-field".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"actual focused credential field protected");
        shade.editable=false;shade.text="Your verification code is 123456";
        need("credential-content".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"real focused credential content protected");
        shade.text="Wi-Fi";shade.password=true;
        need("credential-field".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"native password field protected");
        shade.password=false;
        task.root=null;
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"unrelated inaccessible background no veto");
        task.root=app;atm.component="com.google.android.gms/.SignInActivity";
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"resumed background activity not classified as focus");
        atm.component="org.example.launcher/.Main";

        Node dialog=new Node(23,"android");Window permission=new Window(23,3,0,9,dialog,true,true);
        overlay.focused=false;overlay.active=false;ui.windows.add(permission);
        Map<String,Object> next=RoomCapture.focusedWindow(ui,atm);
        need("android/@window-23".equals(next.get("component")),"non-activity system dialog");
        need(!RoomCapture.sameFocusedWindow(first,next),"focus transition rejects old pair");
        overlay.focused=true;rejects(ui,atm);overlay.focused=false;ui.windows.remove(permission);
        overlay.focused=true;overlay.active=true;overlay.root=new Node(24,"com.android.systemui");rejects(ui,atm);
        overlay.root=shade;ui.windows.remove(overlay);task.active=false;
        rejects(ui,atm);
        ui.activeRoot=app;ui.windows.clear();
        Node login=new Node(42,"com.google.android.gms");ui.activeRoot=login;atm.component="com.google.android.gms/.LoginActivity";
        need("authentication".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"actual login activity protected");
        atm.component="com.google.android.gms/.SettingsActivity";
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"ordinary same-package activity public");
        ui.activeRoot=app;atm.component="org.example.launcher/.Main";
        need("org.example.launcher/.Main".equals(RoomCapture.focusedWindow(ui,atm).get("component")),"legacy ordinary matched fallback");
        ui.activeRoot=shade;rejects(ui,atm);
        System.out.println("focused-window fixture passed");
    }
}
"""

class FocusedWindows(unittest.TestCase):
    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK unavailable')
    def test_native_focus_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);h=root/'FocusFixture.java';h.write_text(HARNESS)
            subprocess.run(['javac','--release','11','-d',str(root),str(HERE/'RoomCapture.java'),str(h)],check=True,timeout=30)
            result=subprocess.run(['java','-cp',str(root),'FocusFixture'],check=True,capture_output=True,text=True,timeout=15)
            self.assertIn('focused-window fixture passed',result.stdout)
            self.assertTrue((root/'RoomCapture.class').is_file())
            self.assertFalse(list(root.glob('RoomCapture$*.class')), 'existing hot D8 builder compiles one class')
    def test_legacy_bridge_decodes_actual_package_and_private_sentinel(self):
        jpeg=b'\xff\xd8test\xff\xd9'
        def cap(xml):
            meta=b'com.android.systemui/@window-22\n720 1280\n'+xml
            return packet(io.BytesIO(struct.pack('>II',len(meta),len(jpeg))+meta+jpeg))
        tree=b'<hierarchy resumed-component="org.example.launcher/.Main" focused-package="com.android.systemui" focused-window="22" window-type="3" focus-kind="accessibility-window"><node package="com.android.systemui" text="Wi-Fi" clickable="true" bounds="[0,0][120,120]"/></hierarchy>'
        # The actually installed consumer ignores extra XML attributes safely.
        frame=cap(tree);state=handset.observation(lambda *args:b'',frame[0],None,capture=frame)
        self.assertEqual(state['package'],'com.android.systemui')
        self.assertFalse(state['sensitive'])
        self.assertEqual([r['label'] for r in state['nodes']],['Wi-Fi'])
        frame=cap(b'<hierarchy resumed-component="org.example.launcher/.Main" focused-package="com.android.systemui" focused-window="22" window-type="3" focus-kind="accessibility-window" protected="credential-field"><node password="true"/></hierarchy>')
        state=handset.observation(lambda *args:b'',frame[0],None,capture=frame)
        self.assertTrue(state['sensitive']);self.assertEqual(state['blocked'],'private')
        self.assertEqual(state['nodes'],[])
        self.assertFalse(state['canReplace'])
        self.assertEqual(state['focusWindow']['protection'],'credential-field')

    def test_ordinary_focused_labels_and_same_package_are_public(self):
        from unittest.mock import Mock
        xml=b'<hierarchy><node package="com.google.android.gms" text="Password manager" clickable="true" bounds="[0,0][100,100]"/><node package="com.android.systemui" text="Pin notification" clickable="true" bounds="[0,120][100,220]"/></hierarchy>'
        rows,private=handset.hierarchy(xml,720,1280)
        self.assertFalse(private);self.assertEqual(len(rows),2)
        self.assertFalse(handset.authentication('com.google.android.gms/.SettingsActivity'))
        for marker in (b'<node editable="true" hint="PIN"/>',b'<node text="Your verification code is 123456"/>',b'<node password="true"/>'):
            self.assertEqual(handset.hierarchy(xml.replace(b'</hierarchy>',marker+b'</hierarchy>'),720,1280),([],True))
        actual=Mock(return_value=b'mCurrentFocus=Window{x u0 NotificationShade}\n mFocusedApp=ActivityRecord{x u0 org.example.launcher/.Main}')
        self.assertEqual(handset.focus(actual),'')
    def test_fresh_actual_window_is_required_before_input(self):
        from unittest.mock import Mock
        import phone_control
        class Phone:
            mode='play';physical=False
            capture_stream=Mock()
            def adb(self,*args,**kwargs):return b'35'
        phone=Phone();component='com.android.systemui/@window-22'
        xml=b'<hierarchy resumed-component="org.example.launcher/.Main" focused-package="com.android.systemui" focused-window="22" window-type="3" focus-kind="accessibility-window"><node text="Wi-Fi" clickable="true" bounds="[0,0][200,200]"/></hierarchy>'
        capture=(component,720,1280,xml,b'\xff\xd8fixture\xff\xd9')
        state=handset.observation(phone.adb,component,None,capture=capture)
        self.assertEqual(state['focusWindow']['resumedPackage'],'org.example.launcher')
        phone.capture_stream.take.return_value=capture
        self.assertEqual(handset.verify_window(phone.adb,state,component),component)
        public=phone_control.observation(dict(state,device='play',apps=[],catalog=[]))
        self.assertEqual(public['focusWindow']['package'],'com.android.systemui')
        self.assertEqual(public['focusWindow']['windowId'],22)
        self.assertNotIn('nativeComponent',public)
        changed=(component,720,1280,xml.replace(b'Wi-Fi',b'Bluetooth'),capture[4])
        phone.capture_stream.take.return_value=changed
        with self.assertRaises(handset.Declined):handset.verify_window(phone.adb,state,component)
        bad=dict(state,focusWindow=dict(state['focusWindow'],package='org.example.launcher'),device='play',apps=[],catalog=[])
        with self.assertRaises(ValueError):phone_control.observation(bad)
        protected=xml.replace(b'focus-kind="accessibility-window"',b'focus-kind="accessibility-window" protected="unverified-focused-window"')
        held=handset.observation(phone.adb,component,None,capture=(component,720,1280,protected,capture[4]))
        self.assertEqual(held['blocked'],'unavailable');self.assertTrue(held['sensitive']);self.assertEqual(held['nodes'],[])
    def test_ordinary_settings_navigation_is_not_package_blocked(self):
        import phone_control as pc
        def ui(pkg,label):
            return dict(package=pkg,physical=False,sensitive=False,nodes=[dict(label=label,x=500,y=500,clickable=True)])
        tap=dict(x=500,y=500)
        for pkg,label in [('com.android.settings','Permissions'),('com.android.settings','Display'),
                          ('com.google.android.permissioncontroller','Deny'),('com.android.packageinstaller','Install')]:
            self.assertTrue(pc.resident_effect_safe(ui(pkg,label),'tap',tap),label)
        for pkg,label in [('com.android.settings','Factory reset'),('com.android.settings','Install unknown apps'),
                          ('com.google.android.permissioncontroller','Allow'),('org.example.shop','Buy $3')]:
            self.assertFalse(pc.resident_effect_safe(ui(pkg,label),'tap',tap),label)
    def test_native_capture_protections_and_exact_window_provenance(self):
        src=(HERE/'RoomCapture.java').read_text()
        self.assertIn('isKeyguardLocked',src)
        self.assertIn('bitmap=call(ui,"takeScreenshot")',src)
        self.assertIn('sameFocusedWindow(before,focus)',src)
        self.assertIn('sameFocusedWindow(focus,focusedWindow(ui,atm))',src)
        self.assertNotIn('"screencap"',src)
if __name__=='__main__':unittest.main()
