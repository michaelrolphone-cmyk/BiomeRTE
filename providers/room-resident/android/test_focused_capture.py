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
        final int id; final String pkg; String text="ordinary control",hint=""; int inputType=1; boolean password=false,editable=false,visible=true,showingHint=false; List<Node> children=new ArrayList<>();
        Node(int i,String p){id=i;pkg=p;}
        public int getWindowId(){return id;}
        public String getPackageName(){return pkg;}
        public String getClassName(){return "android.widget.TextView";}
        public String getViewIdResourceName(){return "control";}
        public String getContentDescription(){return "";}
        public String getHintText(){return hint;}
        public int getInputType(){return inputType;}
        public boolean isShowingHintText(){return showingHint;}
        public String getText(){return text;}
        public boolean isPassword(){return password;}
        public boolean isFocused(){return false;}
        public boolean isClickable(){return true;}
        public boolean isSelected(){return false;}
        public boolean isChecked(){return false;}
        public boolean isCheckable(){return false;}
        public boolean isEnabled(){return true;}
        public void getBoundsInScreen(FakeRect r){}
        public boolean isVisibleToUser(){return visible;}
        public boolean isEditable(){return editable;}
        public int getChildCount(){return children.size();}
        public Node getChild(int i){return children.get(i);}
    }
    public static class FakeRect {public String toShortString(){return "[20,40][160,100]";}}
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
        Node activeRoot; List<Window> windows=new ArrayList<>(); int activeReads=0;
        public Node getRootInActiveWindow(){activeReads++;return activeRoot;}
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
        need(ui.activeReads==0,"must not wait for the app behind the focused dialog");
        Window toast=new Window(42,3,0,12,null,false,false);
        ui.windows.add(toast);
        atm.component="";
        Map<String,Object> handoff=RoomCapture.focusedWindow(ui,atm);
        need(RoomCapture.sameFocusedWindow(first,handoff),"unrelated layer and missing resumed app do not disturb focus");
        need("".equals(handoff.get("resumed")),"no invented resumed package");
        atm.component="com.android.systemui/.Shade";
        need(RoomCapture.sameFocusedWindow(first,RoomCapture.focusedWindow(ui,atm)),"same-package system focus stays distinct");
        ui.windows.remove(toast);
        atm.component="org.example.launcher/.Main";
        overlay.root=null;
        rejects(ui,atm); // Stale active root from another window.
        ui.activeRoot=shade;
        need(RoomCapture.sameFocusedWindow(first,RoomCapture.focusedWindow(ui,atm)),"current active root can supply exact window");
        overlay.root=shade;
        RoomCapture.checkDisplay(new int[]{1280,720,1},new int[]{1280,720,1},1280,720);
        try {RoomCapture.checkDisplay(new int[]{1280,720,1},new int[]{1280,720,3},1280,720);
             throw new AssertionError("half-turn was not detected");}catch(IOException expected){}
        try {RoomCapture.checkDisplay(new int[]{1280,720,1},new int[]{1280,720,1},720,1280);
             throw new AssertionError("resized JPEG was not detected");}catch(IOException expected){}
        StringBuilder safe=new StringBuilder();RoomCapture.attr(safe,"text","A\u0001B🙂");
        need(safe.toString().contains("A\uFFFDB🙂"),"bad XML character cannot invalidate a whole frame");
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
        shade.text="I put a pin in my hair.";shade.editable=true;
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"ordinary draft word stays observable");
        shade.text="pin";
        need("".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"actual typed pin not a credential field");
        shade.inputType=18;
        need("credential-field".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"actual number password type protected");
        shade.inputType=1;shade.hint="PIN";shade.showingHint=true;shade.text="PIN";
        need("credential-field".equals(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm))),"actual focused credential field protected");
        shade.editable=false;shade.hint="";shade.showingHint=false;shade.text="Your verification code is 123456";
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
        Node wait=new Node(23,"android"),close=new Node(23,"android");
        wait.text="Wait";close.text="Close app";dialog.children.add(wait);dialog.children.add(close);
        StringBuilder options=new StringBuilder();
        need(RoomCapture.focusedProtection(next,options,new FakeRect()).isEmpty(),"dialog is observable");
        need(options.indexOf("Wait")>=0&&options.indexOf("Close app")>=0
             &&options.indexOf("[20,40][160,100]")>=0,"screen-local controls serialized");
        close.password=true;
        need("credential-field".equals(RoomCapture.focusedProtection(next,new StringBuilder(),new FakeRect())),"late private child invalidates tree");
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
        java.util.concurrent.CountDownLatch gate=new java.util.concurrent.CountDownLatch(1);
        Window stuck=new Window(91,1,0,1,app,true,true){
            public Node getRoot(){
                try{gate.await(5,java.util.concurrent.TimeUnit.SECONDS);}catch(InterruptedException e){}
                return app;
            }
        };
        ui.windows.add(stuck);
        long started=System.nanoTime();
        try {
            rejects(ui,atm);
            rejects(ui,atm);
            ui.windows.clear();
            ui.windows.add(new Window(92,3,0,7,new Node(92,"android"),true,true));
            need(RoomCapture.focusedWindow(ui,atm).get("package").equals("android"),"new focus independent of hung RPC");
            need(System.nanoTime()-started<3000000000L,"new focus waited on abandoned root");
        } finally {gate.countDown();}
        // During a launch the outgoing root may respond but its child RPC
        // can still stall. A new window must not wait for that old child.
        java.util.concurrent.CountDownLatch blockedChild=new java.util.concurrent.CountDownLatch(1);
        Node outgoing=new Node(93,"org.example.launcher"){
            public Node getChild(int i){
                try{blockedChild.await(5,java.util.concurrent.TimeUnit.SECONDS);}catch(InterruptedException e){}
                return children.get(i);
            }
        };
        outgoing.children.add(new Node(93,"org.example.launcher"));
        ui.windows.clear();ui.windows.add(new Window(93,1,0,1,outgoing,true,true));
        Map<String,Object> leaving=RoomCapture.focusedWindow(ui,atm);
        StringBuilder incomplete=new StringBuilder();
        started=System.nanoTime();
        try {
            need("unverified-focused-window".equals(RoomCapture.focusedProtection(leaving,incomplete,new FakeRect())),
                 "incomplete tree leaked as public");
            need(incomplete.length()==0,"partial controls escaped the blocked window");
            ui.windows.get(0).root=new Node(93,"org.example.launcher");
            need(RoomCapture.focusedProtection(RoomCapture.focusedWindow(ui,atm)).isEmpty(),
                 "stale child blocked a new tree at the same window ID");
            ui.windows.clear();ui.windows.add(new Window(94,3,0,7,new Node(94,"android"),true,true));
            Map<String,Object> arrived=RoomCapture.focusedWindow(ui,atm);
            need("android".equals(arrived.get("package"))&&RoomCapture.focusedProtection(arrived).isEmpty(),
                 "new window lost after child RPC stalled");
            need(System.nanoTime()-started<1000000000L,"new focus waited for an abandoned child RPC");
        } finally {blockedChild.countDown();}
        System.out.println("focused-window fixture passed");
    }
}
"""

def compiler():
    if shutil.which('javac'):return ['javac','--release','11']
    modules=subprocess.run(['java','--list-modules'],capture_output=True,text=True,timeout=10)
    if 'jdk.compiler@' not in modules.stdout:raise unittest.SkipTest('Java compiler unavailable')
    return ['java','-m','jdk.compiler/com.sun.tools.javac.Main','-source','11','-target','11']


def replay(source):
    """Replay identical accessibility API responses against either Java source.

    From android, use python3 test_focused_capture.py --replay /path/to/RoomCapture.java.
    Counts native identity comparisons, not screenshots or wall-clock emulator performance.
    """
    harness=HARNESS.partition('    public static void main(')[0]+r'''
    public static void main(String[] args) throws Exception {
        int usable=0,stale=0,activeReads=0;
        for(int n=0;n<20;n++) for(int scenario=0;scenario<6;scenario++){
            ATM atm=new ATM();UI ui=new UI();
            Node root=new Node(17,"com.android.systemui");
            Window w=new Window(17,3,0,5,root,true,true);
            ui.activeRoot=root;ui.windows.add(w);
            Map<String,Object> before=RoomCapture.focusedWindow(ui,atm);
            switch(scenario){
                case 0: break; // stable control
                case 1: ui.windows.add(new Window(100+n,3,0,8,null,false,false));break;
                case 2: atm.component="";break;
                case 3: atm.component="com.android.systemui/.Shade";break;
                case 4: w.root=null;break; // active root still has matching native window ID
                case 5: ui.windows.clear();ui.windows.add(new Window(19,3,0,5,new Node(19,"android"),true,true));break;
            }
            try{
                Map<String,Object> after=RoomCapture.focusedWindow(ui,atm);
                if(RoomCapture.sameFocusedWindow(before,after)&&RoomCapture.focusedProtection(after).isEmpty()){
                    if(scenario==5)stale++;else usable++;
                }
            }catch(IOException changed){}
            activeReads+=ui.activeReads;
        }
        System.out.println(usable+" "+stale+" "+activeReads);
    }
}'''
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory)
        fixture=root/'FocusFixture.java'
        fixture.write_text(harness)
        subprocess.run([*compiler(),'-d',str(root),str(source),str(fixture)],check=True,timeout=30)
        run=subprocess.run(['java','-cp',str(root),'FocusFixture'],check=True,capture_output=True,text=True,timeout=15)
        accepted,stale,reads=map(int,run.stdout.split())
        return dict(unchanged=100,accepted=accepted,changed=20,staleAccepted=stale,activeRootCalls=reads)


class FocusedWindows(unittest.TestCase):
    @unittest.skipUnless(shutil.which('java'), 'Java unavailable')
    def test_native_transition_replay(self):
        self.assertEqual(replay(HERE/'RoomCapture.java'),
                         dict(unchanged=100,accepted=100,changed=20,staleAccepted=0,activeRootCalls=20))

    @unittest.skipUnless(shutil.which('java'), 'Java unavailable')
    def test_native_focus_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);h=root/'FocusFixture.java';h.write_text(HARNESS)
            subprocess.run([*compiler(),'-d',str(root),str(HERE/'RoomCapture.java'),str(h)],check=True,timeout=30)
            result=subprocess.run(['java','-cp',str(root),'FocusFixture'],check=True,capture_output=True,text=True,timeout=15)
            self.assertIn('focused-window fixture passed',result.stdout)
            self.assertTrue((root/'RoomCapture.class').is_file())
            self.assertFalse(list(root.glob('RoomCapture$*.class')), 'existing hot D8 builder compiles one class')

    def test_transition_dialog_keyboard_rotation_and_measured_dispatch(self):
        import phone_control
        from unittest.mock import Mock
        def observe(pkg='android',resumed='',typ=3,rotation=0,width=720,height=1280):
            component=pkg+'/@window-17'
            xml=(f'<hierarchy resumed-component="{resumed}" focused-package="{pkg}" focused-window="17" '
                 f'window-type="{typ}" rotation="{rotation}" focus-kind="accessibility-window">'
                 '<node text="Example is not responding" bounds="[20,10][500,75]"/>'
                 '<node text="Wait" clickable="true" bounds="[300,300][420,420]"/>'
                 '<node text="Close app" clickable="true" bounds="[300,200][420,300]"/></hierarchy>').encode()
            return handset.observation(Mock(),component,None,capture=(component,width,height,xml,b'jpeg'))
        state=observe()
        self.assertEqual(state['focusWindow']['resumedPackage'],'')
        self.assertEqual([n['label'] for n in state['nodes']],['Close app','Wait','Example is not responding'])
        self.assertFalse(state['sensitive'])
        self.assertTrue(observe(rotation=4)['sensitive'])
        self.assertTrue(observe(resumed='bad value')['sensitive'])
        self.assertTrue(observe('org.sample','org.sample/.Main',typ=1)['sensitive'])
        for variant in [state,observe('org.sample','org.sample/.Main'),observe('org.ime','org.sample/.Editor',typ=2)]:
            self.assertFalse(variant['blocked'])
            public=phone_control.observation(dict(variant,device='play',apps=[],catalog=[]))
            self.assertEqual(public['focusWindow'],variant['focusWindow'])
        rotated=observe(rotation=1,width=1280,height=720)
        self.assertNotEqual(state['surface'],rotated['surface'])
        self.assertNotEqual(rotated['surface'],observe(rotation=3,width=1280,height=720)['surface'])
        hit=rotated['nodes'][1]
        self.assertEqual(handset.position(hit,'',rotated),['359','360'])
        for y,expected in [(495,b'input tap 613 633\n'),(772,b'input tap 613 987\n')]:
            adb=Mock(return_value=b'')
            handset.perform(adb,dict(action='phone',target='tap',view=state['view'],input=dict(x=852,y=y)),state)
            adb.assert_called_once_with('shell','sh',stdin=expected,timeout=16)

    def test_live_qualification_refuses_resident_or_account_data(self):
        from unittest.mock import Mock,patch
        from qualification import run as probe
        import play_avd
        a=Mock(console_port=5584)
        phone=Mock(serial='emulator-5584')
        a.name='RoomProbe0123456789abcdef'
        with patch.object(probe,'play_avd',play_avd,create=True),patch.object(probe,'handset',handset,create=True):
            for identity,accounts,packages in [
                (a.name,b'Accounts: 0\n',b'package:android\n'),
                ('BiomeRoomPlay35',b'Accounts: 0\n',b'package:android\n'),
                (a.name,b'Accounts: 1\n',b'package:android\n'),
                (a.name,b'Accounts: 0\n Accounts: 1\n',b'package:android\n'),
                (a.name,b'unknown account format\n',b'package:android\n'),
                (a.name,b'Accounts: 0\n',b'package:org.biomerte.room\n')]:
                phone.adb.side_effect=[identity.encode()+b'\nOK\n',accounts,packages]
                if identity==a.name and accounts==b'Accounts: 0\n' and packages==b'package:android\n':
                    probe.check_empty(a,phone)
                else:
                    with self.assertRaises(RuntimeError):probe.check_empty(a,phone)
            a.console_port=5582
            phone.adb.reset_mock()
            with self.assertRaises(RuntimeError):probe.check_empty(a,phone)
            phone.adb.assert_not_called()
            phone.serial="emulator-5582"
            phone.adb.side_effect=[a.name.encode()+b'\nOK\n',b'Accounts: 0\n',b'package:android\n']
            probe.check_empty(a,phone)
            a.name='BiomeRoomPlay35'
            phone.adb.reset_mock()
            with self.assertRaises(RuntimeError):probe.check_empty(a,phone)
            phone.adb.assert_not_called()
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
        phone.capture_stream.verify_frame.return_value=capture
        self.assertEqual(handset.verify_window(phone.adb,state,component),component)
        public=phone_control.observation(dict(state,device='play',apps=[],catalog=[]))
        self.assertEqual(public['focusWindow']['package'],'com.android.systemui')
        self.assertEqual(public['focusWindow']['windowId'],22)
        self.assertNotIn('nativeComponent',public)
        changed=(component,720,1280,xml.replace(b'Wi-Fi',b'Bluetooth'),capture[4])
        phone.capture_stream.verify_frame.return_value=changed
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
if __name__=='__main__':
    import sys
    if len(sys.argv)==3 and sys.argv[1]=='--replay':
        print(json.dumps(replay(sys.argv[2])))
    else:unittest.main()
