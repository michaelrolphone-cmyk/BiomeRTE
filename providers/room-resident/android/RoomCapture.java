import java.io.*;
import java.lang.reflect.*;
import java.util.*;
import java.util.regex.Pattern;

/** Play emulator only. One UIAutomator session, no network listener or files of frames. */
public final class RoomCapture {
    static final Map<String,Method> methods=new HashMap<>();
    static Object call(Object instance,String name,Object... args) throws Exception {
        Class<?> cls=instance instanceof Class ? (Class<?>)instance : instance.getClass();
        String key=cls.getName()+"#"+name+args.length;
        Method m=methods.get(key);
        if(m==null) {
            for(Method candidate:cls.getMethods()){
                if(candidate.getName().equals(name)&&candidate.getParameterCount()==args.length){
                    m=candidate;break;
                }
            }
            if(m==null)throw new NoSuchMethodException(key);
            m.setAccessible(true);
            methods.put(key,m);
        }
        return m.invoke(instance,args);
    }
    static String value(Object n,String method) throws Exception {
        Object o=call(n,method);
        return o==null?"":o.toString();
    }
    static void attr(StringBuilder b,String name,String value) {
        if(value.isEmpty())return;
        b.append(' ').append(name).append("=\"").append(value.replace("&","&amp;").replace("<","&lt;")
                .replace(">","&gt;").replace("\"","&quot;")
                .replace("\t","&#9;").replace("\n","&#10;").replace("\r","&#13;")).append('"');
    }
    static final String[] KEYS={"package","class","text","resource-id","content-desc","hint","password",
        "editable","focused","clickable","selected","checkable","checked","enabled","visible-to-user"};
    static final String[] GETTERS={"getPackageName","getClassName","getText","getViewIdResourceName",
        "getContentDescription","getHintText","isPassword","isEditable","isFocused","isClickable",
        "isSelected","isCheckable","isChecked","isEnabled","isVisibleToUser"};
    static int count;
    static boolean password;
    static void walk(Object n,StringBuilder b,int depth,Object rect) throws Exception {
        if(depth>80||++count>1600||b.length()>1800000)throw new IOException("large tree");
        if(Boolean.TRUE.equals(call(n,"isPassword"))){password=true;return;}
        b.append("<node");
        for(int i=0;i<KEYS.length;i++)attr(b,KEYS[i],value(n,GETTERS[i]));
        // Accessibility text may contain the displayed hint rather than a
        // stored value. The native bit distinguishes identical visual labels.
        if(Boolean.TRUE.equals(call(n,"isEditable"))) {
            try { attr(b,"showing-hint",value(n,"isShowingHintText")); }
            catch(NoSuchMethodException unavailable) { /* unknown on older APIs */ }
        }
        call(n,"getBoundsInScreen",rect);
        attr(b,"bounds",value(rect,"toShortString"));
        b.append("/>");
        int size=(Integer)call(n,"getChildCount");
        for(int i=0;i<size&&!password;i++){
            Object child=call(n,"getChild",i);
            if(child!=null)walk(child,b,depth+1,rect);
        }
    }
    // TaskInfo reports the resolved class, but WindowManager can identify
    // the very same activity by its manifest alias. Use only the alias
    // attached to this top activity, never another activity in the task.
    static String windowName(Object task,Object cn) throws Exception {
        String resolved=value(cn,"flattenToShortString");
        try {
            Object info=task.getClass().getField("topActivityInfo").get(task);
            if(info==null)return resolved;
            Class<?> type=info.getClass();
            String pkg=(String)type.getField("packageName").get(info);
            String alias=(String)type.getField("name").get(info);
            String target=(String)type.getField("targetActivity").get(info);
            if(target!=null && alias!=null && pkg!=null && pkg.equals(value(cn,"getPackageName"))
                    && target.equals(value(cn,"getClassName"))
                    && !target.matches("(?i).*(ChooseAccount|AccountPicker|AddAccount|SignInActivity|CredentialManager|ConfirmDeviceCredential|GrantCredentials).*")){
                return pkg+"/"+(alias.startsWith(pkg+".")?alias.substring(pkg.length()):alias);
            }
        } catch(NoSuchFieldException unavailable) { /* retain the exact resolved identity */ }
        return resolved;
    }
    static String foreground(Object atm) throws Exception {
        List<?> tasks=(List<?>)call(atm,"getTasks",1,false,false,0);
        if(tasks.isEmpty())return "";
        Object task=tasks.get(0);
        Object cn=task.getClass().getField("topActivity").get(task);
        return cn==null?"":windowName(task,cn);
    }

    // TaskManager identifies the resumed application, not every focused
    // Android window (system dialogs, notification shade, IME, etc).
    // Keep the window/root identity authoritative for the composed screenshot.
    static void enableWindowEvidence(Object ui) {
        try {
            Object info=call(ui,"getServiceInfo");
            Field flags=info.getClass().getField("flags");
            int retrieve=info.getClass().getField("FLAG_RETRIEVE_INTERACTIVE_WINDOWS").getInt(null);
            flags.setInt(info,flags.getInt(info)|retrieve);
            call(ui,"setServiceInfo",info);
        } catch(Exception unavailable) {
            // The ordinary task/root match remains valid. A mismatching
            // overlay without actual window evidence will not be published.
        }
    }

    static boolean primaryDisplay(Object w) throws Exception {
        try { return ((Number)call(w,"getDisplayId")).intValue()==0; }
        catch(NoSuchMethodException unavailable) { return true; } // API 33+ default list
    }

    static int windowId(Object node) throws Exception {
        return ((Number)call(node,"getWindowId")).intValue();
    }

    static Map<String,Object> focusedWindow(Object ui,Object atm) throws Exception {
        String resumed=foreground(atm);
        if(resumed.isEmpty())throw new IOException("resumed activity unavailable");
        Object activeRoot=call(ui,"getRootInActiveWindow");
        List<?> reported;
        try { reported=(List<?>)call(ui,"getWindows"); }
        catch(NoSuchMethodException unavailable) { reported=Collections.emptyList(); }
        if(reported==null)reported=Collections.emptyList();
        List<Object> windows=new ArrayList<>(), focused=new ArrayList<>();
        List<String> signature=new ArrayList<>();
        Object active=null;
        int activeId=activeRoot==null?-1:windowId(activeRoot);
        for(Object w:reported){
            if(!primaryDisplay(w))continue;
            windows.add(w);
            int id=((Number)call(w,"getId")).intValue();
            boolean hasFocus=Boolean.TRUE.equals(call(w,"isFocused"));
            boolean isActive=Boolean.TRUE.equals(call(w,"isActive"));
            signature.add(id+":"+value(w,"getType")+":"+value(w,"getLayer")+":"+hasFocus+":"+isActive);
            if(hasFocus)focused.add(w);
            if(id==activeId&&isActive)active=w;
        }
        if(focused.size()>1)throw new IOException("ambiguous focused accessibility windows");
        Object selected=focused.size()==1?focused.get(0):active;
        Object root=selected==null?activeRoot:call(selected,"getRoot");
        if(root==null)throw new IOException("focused accessibility root unavailable");
        int id=windowId(root);
        String pkg=value(root,"getPackageName");
        if(!"android".equals(pkg)&&!pkg.matches("[A-Za-z_][A-Za-z0-9_]*(?:\\.[A-Za-z_][A-Za-z0-9_]*)+"))
            throw new IOException("focused package unavailable");
        boolean overlay=!resumed.startsWith(pkg+"/");
        if(selected!=null&&id!=((Number)call(selected,"getId")).intValue())
            throw new IOException("focused window/root changed");
        if(overlay&&(selected==null||id<0))
            throw new IOException("focused overlay has no matching accessibility window");
        // This is a native accessibility window identifier, not a fabricated
        // Activity. Legacy consumers split only at / to read the true package.
        String component=overlay?pkg+"/@window-"+id:resumed;
        Collections.sort(signature);
        Map<String,Object> result=new HashMap<>();
        result.put("resumed",resumed);result.put("package",pkg);result.put("component",component);
        result.put("id",id);result.put("type",selected==null?"unknown":value(selected,"getType"));
        result.put("overlay",overlay);result.put("root",root);result.put("windows",windows);
        result.put("signature",String.join(",",signature));
        return result;
    }

    static boolean sameFocusedWindow(Map<String,Object> a,Map<String,Object> b) {
        for(String key:Arrays.asList("resumed","package","component","id","type","overlay","signature"))
            if(!Objects.equals(a.get(key),b.get(key)))return false;
        return true;
    }

    // The live Python bridge already protects active-tree password,
    // authentication and secret fields. For composed overlay images a
    // second window can remain visible under the focus; screen-wide privacy
    // must be checked without returning its actionable nodes.
    static final Pattern SECRET=Pattern.compile("\\bpassword\\b|\\bpasscode\\b|one.time.(?:code|pin|password)|(?:verification|security|authenticator).?code|\\b(?:pin|otp|cvv|cvc|2fa)\\b|credit.card|card.number|recovery.phrase",Pattern.CASE_INSENSITIVE);
    static final Pattern AUTH=Pattern.compile("accounts\\.google\\.com|email or phone|choose an account|sign in (?:to|with) google|verify (?:it.s|that it.s) you",Pattern.CASE_INSENSITIVE);
    static final Pattern AUTH_ACTIVITY=Pattern.compile("ChooseAccount|AccountPicker|AddAccount|SignInActivity|CredentialManager|ConfirmDeviceCredential|GrantCredentials",Pattern.CASE_INSENSITIVE);
    static final Pattern STATUS=Pattern.compile("clock|status_bar|battery|mobile_signal|wifi_signal|system_icons|statusIcons|network_speed|notification_icon|signal_cluster",Pattern.CASE_INSENSITIVE);

    static boolean authenticationWindow(String component) {
        int slash=component.indexOf('/');
        String pkg=slash<0?component:component.substring(0,slash);
        String activity=slash<0?"":component.substring(slash+1);
        return Arrays.asList("com.google.android.gsf.login","com.google.android.setupwizard",
            "com.google.android.gms","com.android.managedprovisioning").contains(pkg)
            ||AUTH_ACTIVITY.matcher(activity).find();
    }

    static boolean privateNode(Object node,int depth) throws Exception {
        if(depth>80||++count>1600)throw new IOException("overlay privacy tree unavailable");
        if(Boolean.TRUE.equals(call(node,"isPassword")))return true;
        String pkg=value(node,"getPackageName");
        if(pkg.isEmpty())return true;
        String id=value(node,"getViewIdResourceName");
        int slash=id.lastIndexOf('/');
        if(slash>=0)id=id.substring(slash+1);
        // Same status-decoration exception as the established bridge; do
        // not suppress password state or application authentication identity.
        if(authenticationWindow(pkg+"/"+value(node,"getClassName")))return true;
        if(!("com.android.systemui".equals(pkg)&&STATUS.matcher(id).find())){
            String detail=id.replace('_',' ')+" "+value(node,"getContentDescription")+" "+value(node,"getHintText")+" "+value(node,"getText");
            if(SECRET.matcher(detail).find()||AUTH.matcher(detail).find())return true;
        }
        int size=((Number)call(node,"getChildCount")).intValue();
        for(int i=0;i<size;i++){
            Object child=call(node,"getChild",i);
            if(child!=null&&privateNode(child,depth+1))return true;
        }
        return false;
    }

    static String overlayProtection(Map<String,Object> focus) {
        if(!Boolean.TRUE.equals(focus.get("overlay")))return "";
        if(authenticationWindow((String)focus.get("resumed"))||authenticationWindow((String)focus.get("component")))
            return "authentication";
        try {
            int checked=0;
            for(Object w:(List<?>)focus.get("windows")){
                Object root=call(w,"getRoot");
                if(root==null)return "unverified-visible-window";
                count=0;
                if(privateNode(root,0))return "private-visible-window";
                checked++;
            }
            return checked>0?"":"unverified-visible-window";
        } catch(Exception unavailable) {
            return "unverified-visible-window";
        }
    }

    static String decoded(String text) throws Exception {
        return new String(Base64.getDecoder().decode(text),"UTF-8");
    }
    static void editors(Object n,List<Object> found,int depth) throws Exception {
        if(depth>80||++count>1600)throw new IOException("large tree");
        if(Boolean.TRUE.equals(call(n,"isPassword")))password=true;
        if(Boolean.TRUE.equals(call(n,"isEditable"))&&Boolean.TRUE.equals(call(n,"isFocused"))
                &&Boolean.TRUE.equals(call(n,"isVisibleToUser"))&&Boolean.TRUE.equals(call(n,"isEnabled")))found.add(n);
        int size=(Integer)call(n,"getChildCount");
        for(int i=0;i<size&&!password;i++){
            Object child=call(n,"getChild",i);
            if(child!=null)editors(child,found,depth+1);
        }
    }
    // This private stdio operation is not an input-method or accessibility
    // service installation. It reuses the existing enrolled Play capture
    // session and writes only one freshly verified focused editor.
    static boolean setText(String[] cmd,Object ui,Object atm,Object wm,Object rect) throws Exception {
        if(cmd.length!=8||!cmd[0].equals("edit"))return false;
        String component=decoded(cmd[3]),before=decoded(cmd[6]),after=decoded(cmd[7]);
        if(after.isEmpty()||!component.equals(foreground(atm))
                ||Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))return false;
        Object root=call(ui,"getRootInActiveWindow");
        if(root==null||!component.startsWith(value(root,"getPackageName")+"/"))return false;
        List<Object> found=new ArrayList<>();count=0;password=false;
        editors(root,found,0);
        if(password||found.size()!=1)return false;
        Object field=found.get(0);
        if(!component.startsWith(value(field,"getPackageName")+"/"))return false;
        call(field,"getBoundsInScreen",rect);
        int x=Integer.parseInt(cmd[4]),y=Integer.parseInt(cmd[5]);
        if(!Boolean.TRUE.equals(call(rect,"contains",x,y)))return false;
        String current=Boolean.TRUE.equals(call(field,"isShowingHintText"))?"":value(field,"getText");
        if(!current.equals(before)||!component.equals(foreground(atm))
                ||Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))return false;
        Object bundle=Class.forName("android.os.Bundle").getConstructor().newInstance();
        call(bundle,"putCharSequence","ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE",after);
        return Boolean.TRUE.equals(call(field,"performAction",2097152,bundle));
    }
    static void editReceipt(DataOutputStream out,String id,boolean ok) throws IOException {
        byte[] receipt=("@edit "+id+" "+(ok?"ok":"rejected")).getBytes("UTF-8");
        out.writeInt(receipt.length);out.writeInt(0);out.write(receipt);out.flush();
    }

    public static void main(String[] args) throws Exception {
        DataOutputStream out=new DataOutputStream(new BufferedOutputStream(new FileOutputStream(FileDescriptor.out)));
        System.setOut(System.err);
        Object wrapper=Class.forName("com.android.uiautomator.core.UiAutomationShellWrapper").getConstructor().newInstance();
        call(wrapper,"connect");
        try{
            Object ui=call(wrapper,"getUiAutomation");
            enableWindowEvidence(ui);
            Object atm=call(Class.forName("android.app.ActivityTaskManager"),"getService");
            Object wm=call(Class.forName("android.view.WindowManagerGlobal"),"getWindowManagerService");
            Object rect=Class.forName("android.graphics.Rect").getConstructor().newInstance();
            Object jpeg=Class.forName("android.graphics.Bitmap$CompressFormat").getField("JPEG").get(null);
            ByteArrayOutputStream bytes=new ByteArrayOutputStream(200000);
            BufferedReader input=new BufferedReader(new InputStreamReader(System.in,"UTF-8"));
            int failures=0;
            String lastEmpty="";
            for(;;){
                long start=System.nanoTime();
                if(input.ready()){
                    String line=input.readLine();
                    if(line==null)break;
                    String[] cmd=line.split(" ",-1);
                    if(cmd.length>=2&&cmd[1].matches("[a-f0-9]{32}")){
                        boolean ok=false;
                        try{ok=setText(cmd,ui,atm,wm,rect);}catch(Exception ignored){}
                        editReceipt(out,cmd[1],ok);
                    }
                }
                Object bitmap=null;
                byte[] meta=new byte[0];
                bytes.reset();
                try {
                    if(Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))throw new IOException("device locked");
                    Map<String,Object> before=focusedWindow(ui,atm);
                    String beforeProtection=overlayProtection(before);
                    bitmap=call(ui,"takeScreenshot");
                    if(bitmap==null)throw new IOException("screenshot unavailable"); // OS secure-layer rules remain authoritative
                    Map<String,Object> focus=focusedWindow(ui,atm);
                    if(!sameFocusedWindow(before,focus))throw new IOException("focused window changed during capture");
                    String component=(String)focus.get("component");
                    int width=(Integer)call(bitmap,"getWidth"), height=(Integer)call(bitmap,"getHeight");
                    StringBuilder xml=new StringBuilder().append(component).append('\n').append(width)
                        .append(' ').append(height).append("\n<hierarchy");
                    attr(xml,"resumed-component",(String)focus.get("resumed"));
                    attr(xml,"focused-package",(String)focus.get("package"));
                    attr(xml,"focused-window",String.valueOf(focus.get("id")));
                    attr(xml,"window-type",(String)focus.get("type"));
                    attr(xml,"focus-kind",Boolean.TRUE.equals(focus.get("overlay"))?"accessibility-window":"resumed-activity");
                    String protectedReason=beforeProtection.isEmpty()?overlayProtection(focus):beforeProtection;
                    if(!protectedReason.isEmpty())attr(xml,"protected",protectedReason);
                    xml.append('>');
                    count=0;password=false;
                    int prefix=xml.length();
                    if(protectedReason.isEmpty())walk(focus.get("root"),xml,0,rect);
                    if(password||!protectedReason.isEmpty()){
                        xml.setLength(prefix);
                        // Existing bridge interprets this redacted sentinel
                        // as a private screen, never forwards its image/tree.
                        xml.append("<node password=\"true\"/>");
                    }
                    if(Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))throw new IOException("device locked during capture");
                    if(!sameFocusedWindow(focus,focusedWindow(ui,atm)))throw new IOException("focused window changed before publication");
                    if(!Boolean.TRUE.equals(call(bitmap,"compress",jpeg,72,bytes)))throw new IOException("screenshot compression failed");
                    meta=xml.append("</hierarchy>").toString().getBytes("UTF-8");
                    failures=0;
                    if(!lastEmpty.isEmpty()){System.err.println("Room capture recovered");lastEmpty="";}
                } catch(IOException e){
                    bytes.reset();
                    String why=Objects.toString(e.getMessage(),"native I/O failure");
                    if(!why.equals(lastEmpty)){System.err.println("Room capture empty: "+why);lastEmpty=why;}
                }
                catch(Exception e){
                    bytes.reset();
                    if(failures++==0)e.printStackTrace(System.err);
                    if(failures>10)throw e;
                } finally{if(bitmap!=null)call(bitmap,"recycle");}
                out.writeInt(meta.length);
                out.writeInt(bytes.size());
                out.write(meta);
                bytes.writeTo(out);
                out.flush();
                long ms=(System.nanoTime()-start)/1000000;
                Thread.sleep(Math.max(1,(meta.length==0?200:50)-ms));
            }
        } finally { call(wrapper,"disconnect"); }
    }
}
