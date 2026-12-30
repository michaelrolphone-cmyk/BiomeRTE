import java.io.*;
import java.lang.reflect.*;
import java.util.*;
import java.util.regex.Pattern;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

/** Play emulator only. One UIAutomator session, no network listener or files of frames. */
public final class RoomCapture {
    static final Map<String,Method> methods=new ConcurrentHashMap<>();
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
        b.append(' ').append(name).append("=\"");
        // Escape in one pass. A stray control character in a notification
        // must not make the whole screen undecodable.
        for(int i=0;i<value.length();){
            int cp=value.codePointAt(i);
            i+=Character.charCount(cp);
            switch(cp){
                case '&': b.append("&amp;");break;
                case '<': b.append("&lt;");break;
                case '>': b.append("&gt;");break;
                case '"': b.append("&quot;");break;
                case '\t': b.append("&#9;");break;
                case '\n': b.append("&#10;");break;
                case '\r': b.append("&#13;");break;
                default:
                    if(cp<32||(cp>=0xd800&&cp<=0xdfff)||cp==0xfffe||cp==0xffff)cp=0xfffd;
                    b.appendCodePoint(cp);
            }
        }
        b.append('"');
    }
    static final String[] KEYS={"package","class","text","resource-id","content-desc","hint","password",
        "editable","focused","clickable","selected","checkable","checked","enabled","visible-to-user"};
    static final String[] GETTERS={"getPackageName","getClassName","getText","getViewIdResourceName",
        "getContentDescription","getHintText","isPassword","isEditable","isFocused","isClickable",
        "isSelected","isCheckable","isChecked","isEnabled","isVisibleToUser"};
    // Read platform action identities, not hardcoded numerical guesses. Older
    // API levels may lack directional actions; isScrollable remains evidence.
    static final Map<Integer,String> scrollActions=new LinkedHashMap<>();
    static boolean scrollActionsReady=false;
    static String scrollActions(Object node) throws Exception {
        if(!scrollActionsReady){
            Class<?> action=Class.forName("android.view.accessibility.AccessibilityNodeInfo$AccessibilityAction");
            for(String direction:new String[]{"UP","DOWN","LEFT","RIGHT","FORWARD","BACKWARD"}){
                try {
                    Object field=action.getField("ACTION_SCROLL_"+direction).get(null);
                    scrollActions.put(((Number)call(field,"getId")).intValue(),direction.toLowerCase(Locale.ROOT));
                } catch(NoSuchFieldException unavailable) { /* Older API */ }
            }
            scrollActionsReady=true;
        }
        List<String> found=new ArrayList<>();
        for(Object action:(List<?>)call(node,"getActionList")){
            String direction=scrollActions.get(((Number)call(action,"getId")).intValue());
            if(direction!=null&&!found.contains(direction))found.add(direction);
        }
        return String.join(",",found);
    }
    // AccessibilityNodeInfo.equals identifies a node by its native window and
    // source, including virtual descendants. No label, screen point, public
    // resource name or app-specific heuristic can substitute for that identity.
    // The capture loop and edit commands run on the same thread. A change of
    // focus, private frame or worker restart invalidates the whole epoch.
    static Object editorNode;
    static List<String> editorTraits;
    static String editorToken;
    static boolean editorSeen;
    static final Set<String> editOperations=new HashSet<>();
    static void clearEditor(){
        editorNode=null;editorTraits=null;editorToken=null;editOperations.clear();
    }
    static List<String> traits(Object field) throws Exception {
        return Arrays.asList(value(field,"getWindowId"),value(field,"getPackageName"),
                value(field,"getClassName"),value(field,"getViewIdResourceName"),
                value(field,"getInputType"),value(field,"isMultiLine"),value(field,"getMaxTextLength"));
    }
    static boolean sameEditor(Object field,List<String> attributes) {
        return field.equals(editorNode)&&attributes.equals(editorTraits);
    }
    static void describeEditor(Object n,StringBuilder b) throws Exception {
        List<String> attributes=traits(n);
        if(!sameEditor(n,attributes)){
            clearEditor();
            editorToken=UUID.randomUUID().toString().replace("-","");
            editorTraits=attributes;
        }
        editorNode=n;
        editorSeen=true;
        attr(b,"editor-id",editorToken);
        attr(b,"input-type",attributes.get(4));
        attr(b,"multiline",attributes.get(5));
        attr(b,"max-text-length",attributes.get(6));
    }
    static void appendNode(Object n,StringBuilder b,Object rect) throws Exception {
        if(b.length()>1800000)throw new IOException("large tree");
        b.append("<node");
        for(int i=0;i<KEYS.length;i++)attr(b,KEYS[i],value(n,GETTERS[i]));
        try { attr(b,"scrollable",value(n,"isScrollable")); }
        catch(NoSuchMethodException unavailable) { /* optional native evidence */ }
        if(Boolean.TRUE.equals(call(n,"isVisibleToUser"))&&Boolean.TRUE.equals(call(n,"isEnabled"))
                &&!Boolean.TRUE.equals(call(n,"isPassword"))) {
            try { String actions=scrollActions(n);if(!actions.isEmpty())attr(b,"scroll-actions",actions); }
            catch(Exception unavailable) { /* no invented direction metadata */ }
        }
        // Accessibility text may contain the displayed hint rather than a
        // stored value. The native bit distinguishes identical visual labels.
        if(Boolean.TRUE.equals(call(n,"isEditable"))) {
            try { attr(b,"showing-hint",value(n,"isShowingHintText")); }
            catch(NoSuchMethodException unavailable) { /* unknown on older APIs */ }
            if(Boolean.TRUE.equals(call(n,"isFocused"))&&Boolean.TRUE.equals(call(n,"isVisibleToUser"))
                    &&Boolean.TRUE.equals(call(n,"isEnabled"))&&!Boolean.TRUE.equals(call(n,"isPassword"))){
                try { describeEditor(n,b); }
                catch(Exception unavailable) { clearEditor(); } // keep legacy capture usable
            }
        }
        call(n,"getBoundsInScreen",rect);
        attr(b,"bounds",value(rect,"toShortString"));
        b.append("/>");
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

    // Android's AccessibilityInteractionClient waits up to 5000ms for an
    // interaction result (AOSP API 34/35 TIMEOUT_INTERACTION_MILLIS). A
    // short polling interval is for publishing truthful unpaired status,
    // not for discarding and reissuing a still-pending native query.
    static final ExecutorService roots=Executors.newFixedThreadPool(3,r->{
        Thread t=new Thread(r,"RoomWindowRead");t.setDaemon(true);return t;
    });
    static final Map<Future<?>,Integer> pending=new HashMap<>();
    static final int ACCESS_POLL_MS=160, ANDROID_INTERACTION_MS=5000;
    static DataOutputStream stageOutput;
    static <T> T readWindow(int id,AtomicInteger visited,Callable<T> operation) throws Exception {
        pending.keySet().removeIf(Future::isDone);
        // A genuinely unresponsive Binder call can ignore interrupts. One
        // unresolved native query for that same window is enough; leave
        // capacity for a newer observed window without duplicating work.
        if(pending.size()>=3||pending.containsValue(id))
            throw new IOException("focused accessibility read pending");
        Future<T> request=roots.submit(operation);
        long began=System.nanoTime(),progress=began;
        int last=0;
        for(;;){
            try {
                T result=request.get(ACCESS_POLL_MS,TimeUnit.MILLISECONDS);
                long elapsed=TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-began);
                if(elapsed>ACCESS_POLL_MS)
                    System.err.println("Room accessibility "+(visited==null?"root":"tree")+" completed "+elapsed+"ms");
                return result;
            } catch(TimeoutException slow) {
                long now=System.nanoTime();
                // Every progressing child read earns the actual platform
                // interaction window. No stale root or partial privacy
                // tree can be published, even when it is expensive.
                int current=visited==null?0:visited.get();
                if(current>last){last=current;progress=now;}
                if(TimeUnit.NANOSECONDS.toMillis(now-progress)>=ANDROID_INTERACTION_MS){
                    if(visited!=null)visited.set(-1);
                    pending.put(request,id);
                    System.err.println("Room accessibility "+(visited==null?"root":"tree")+" native wait expired");
                    throw new IOException("focused accessibility native wait expired");
                }
                // The independent display can remain current while no
                // validated native target exists. This is status, not
                // a fake screenshot or a completed input marker.
                if(stageOutput!=null)notice(stageOutput,"@work accessibility");
            }
        }
    }
    static Object readRoot(Object owner,boolean active) throws Exception {
        int id=active?-1:((Number)call(owner,"getId")).intValue();
        return readWindow(id,null,()->call(owner,active?"getRootInActiveWindow":"getRoot"));
    }

    static Map<String,Object> focusedWindow(Object ui,Object atm) throws Exception {
        // During a task hand-off ActivityTaskManager can have no top task.
        // A measured, focused accessibility window is independently usable.
        String resumed;
        try { resumed=foreground(atm); }
        catch(InvocationTargetException unavailable) { resumed=""; }
        List<?> reported;
        try { reported=(List<?>)call(ui,"getWindows"); }
        catch(NoSuchMethodException unavailable) { reported=Collections.emptyList(); }
        if(reported==null)reported=Collections.emptyList();
        List<Object> focused=new ArrayList<>(),active=new ArrayList<>();
        for(Object w:reported){
            if(!primaryDisplay(w))continue;
            if(Boolean.TRUE.equals(call(w,"isFocused")))focused.add(w);
            if(Boolean.TRUE.equals(call(w,"isActive")))active.add(w);
        }
        if(focused.size()>1)throw new IOException("ambiguous focused accessibility windows");
        // Querying the active root first can block on an unresponsive app
        // behind the focused system window. Only use it as a checked fallback.
        Object selected=focused.isEmpty()?null:focused.get(0);
        Object root=selected==null?null:readRoot(selected,false);
        if(root==null) {
            root=readRoot(ui,true);
            if(root!=null&&selected==null){
                int activeId=windowId(root);
                for(Object w:active)
                    if(((Number)call(w,"getId")).intValue()==activeId)selected=w;
            }
        }
        if(root==null)throw new IOException("focused accessibility root unavailable");
        int id=windowId(root);
        String pkg=value(root,"getPackageName");
        if(!"android".equals(pkg)&&!pkg.matches("[A-Za-z_][A-Za-z0-9_]*(?:\\.[A-Za-z_][A-Za-z0-9_]*)+"))
            throw new IOException("focused package unavailable");
        String type=selected==null?"unknown":value(selected,"getType");
        boolean overlay=!resumed.startsWith(pkg+"/")||"3".equals(type)||"2".equals(type);
        if(selected!=null&&id!=((Number)call(selected,"getId")).intValue())
            throw new IOException("focused window/root changed");
        if(overlay&&(selected==null||id<0))
            throw new IOException("focused overlay has no matching accessibility window");
        // This is a native accessibility window identifier, not a fabricated
        // Activity. Legacy consumers split only at / to read the true package.
        String component=overlay?pkg+"/@window-"+id:resumed;
        Map<String,Object> result=new HashMap<>();
        result.put("resumed",resumed);result.put("package",pkg);result.put("component",component);
        result.put("id",id);result.put("type",type);
        result.put("overlay",overlay);result.put("root",root);
        return result;
    }

    static boolean sameFocusedWindow(Map<String,Object> a,Map<String,Object> b) {
        // System bars, toasts, the IME and the task underneath a dialog
        // can change independently. Only the observed input surface matters.
        for(String key:Arrays.asList("package","component","id","type","overlay"))
            if(!Objects.equals(a.get(key),b.get(key)))return false;
        return true;
    }

    static int[] display(Object manager) throws Exception {
        Object info=call(manager,"getDisplayInfo",0);
        if(info==null)throw new IOException("display unavailable");
        Class<?> c=info.getClass();
        return new int[]{c.getField("logicalWidth").getInt(info),c.getField("logicalHeight").getInt(info),
                         c.getField("rotation").getInt(info)};
    }
    static void checkDisplay(int[] before,int[] after,int width,int height) throws IOException {
        if(!Arrays.equals(before,after)||width!=after[0]||height!=after[1]||after[2]<0||after[2]>3)
            throw new IOException("display changed during capture");
    }

    // Protect evidence from the actual focused window, not a package
    // reputation and not unrelated roots behind that window. UIAutomation
    // screenshot retains Android's native secure-layer redaction.
    static final Pattern SECRET_FIELD=Pattern.compile("\\bpassword\\b|\\bpasscode\\b|one.time.(?:code|pin|password)|(?:verification|security|authenticator).?code|\\b(?:pin|otp|cvv|cvc|2fa)\\b|credit.card|card.number|recovery.phrase",Pattern.CASE_INSENSITIVE);
    static final Pattern AUTH_PROMPT=Pattern.compile("email or phone|choose an account|verify (?:it.s|that it.s) you|verify your identity|enter (?:your |the )?(?:password|passcode|verification code|security code|one.time code|pin|otp)",Pattern.CASE_INSENSITIVE);
    static final Pattern AUTH_ACTIVITY=Pattern.compile("ChooseAccount|AccountPicker|AddAccount|SignInActivity|CredentialManager|ConfirmDeviceCredential|GrantCredentials|(?:^|[.$/])Login(?:Activity)?(?:$|[.$/])",Pattern.CASE_INSENSITIVE);
    static final Pattern SECRET_VALUE=Pattern.compile("\\b(?:verification|security|authentication|authenticator|login|sign.in|one.time|recovery)\\s+(?:code|pin|password|phrase)\\s*(?:is|:|=)\\s*\\S{4,}|\\b(?:your\\s+)?(?:otp|pin|passcode|password)\\s*(?:is|:|=)\\s*\\S{4,}|\\b\\d{4,12}\\s+(?:is\\s+)?(?:your|the)\\s+[^\\n]{0,30}(?:verification|security|authentication|login|sign.in|one.time)\\s+code\\b",Pattern.CASE_INSENSITIVE);
    static final Pattern STATUS=Pattern.compile("clock|status_bar|battery|mobile_signal|wifi_signal|system_icons|statusIcons|network_speed|notification_icon|signal_cluster",Pattern.CASE_INSENSITIVE);

    static boolean authenticationWindow(String component) {
        int slash=component.indexOf('/');
        String activity=slash<0?"":component.substring(slash+1);
        return AUTH_ACTIVITY.matcher(activity).find();
    }

    static final Pattern ACCOUNT_IDENTITY=Pattern.compile("[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}");
    static boolean credentialInputType(int mode) {
        int cls=mode&15, variation=mode&240;
        return (cls==1&&(variation==128||variation==144||variation==224))||(cls==2&&variation==16);
    }
    static Boolean showingHint(Object node) throws Exception {
        try { return Boolean.TRUE.equals(call(node,"isShowingHintText")); }
        catch(NoSuchMethodException unavailable) { return null; }
    }
    static boolean credentialLabel(String label) {
        return SECRET_FIELD.matcher(label.trim()).matches()||AUTH_PROMPT.matcher(label.trim()).matches();
    }
    static boolean credentialField(Object node,String id,String description,String hint,String raw) throws Exception {
        try { if(credentialInputType(((Number)call(node,"getInputType")).intValue()))return true; }
        catch(NoSuchMethodException unavailable) { /* metadata absent */ }
        Boolean shown=showingHint(node);
        if(credentialLabel(id.replace('_',' '))||credentialLabel(hint)
                ||(!description.equals(raw)||Boolean.TRUE.equals(shown))&&credentialLabel(description))return true;
        if(Boolean.TRUE.equals(shown))return credentialLabel(raw);
        return shown==null&&credentialLabel(raw);
    }
    // A timed-out read can complete after a later screenshot. Keep all of
    // its mutable data local. It cannot update editor identity or append XML.
    static String privateNode(Object node,int depth,List<Object> nodes,Set<String> flags,AtomicInteger visited) throws Exception {
        if(depth>80||nodes.size()>=1600||visited.getAndIncrement()<0)
            throw new IOException("focused privacy tree unavailable");
        nodes.add(node);
        if(Boolean.TRUE.equals(call(node,"isPassword")))return "credential-field";
        String pkg=value(node,"getPackageName");
        String id=value(node,"getViewIdResourceName");
        int slash=id.lastIndexOf('/');
        if(slash>=0)id=id.substring(slash+1);
        boolean visible=Boolean.TRUE.equals(call(node,"isVisibleToUser"));
        boolean editable=Boolean.TRUE.equals(call(node,"isEditable"))||value(node,"getClassName").endsWith("EditText");
        if(visible&&!("com.android.systemui".equals(pkg)&&STATUS.matcher(id).find())){
            String description=value(node,"getContentDescription"),hint=value(node,"getHintText"),raw=value(node,"getText");
            String detail=id.replace('_',' ')+" "+description+" "+hint+" "+raw;
            if(authenticationWindow(pkg+"/"+value(node,"getClassName")))return "authentication";
            String prompt=!hint.isEmpty()?hint:!description.isEmpty()?description:raw;
            if(AUTH_PROMPT.matcher(prompt.trim()).matches()&&(!editable||!Boolean.FALSE.equals(showingHint(node))))flags.add("prompt");
            if(editable)flags.add("editable");
            if(detail.toLowerCase(Locale.ROOT).contains("choose an account"))flags.add("choice");
            if(ACCOUNT_IDENTITY.matcher(detail).find())flags.add("account");
            if(editable&&credentialField(node,id,description,hint,raw))return "credential-field";
            if(SECRET_VALUE.matcher(detail).find())return "credential-content";
        }
        int size=((Number)call(node,"getChildCount")).intValue();
        for(int i=0;i<size;i++){
            if(visited.get()<0)throw new IOException("focused privacy tree interrupted");
            Object child=call(node,"getChild",i);
            if(child!=null){String result=privateNode(child,depth+1,nodes,flags,visited);if(!result.isEmpty())return result;}
        }
        return "";
    }

    static String focusedProtection(Map<String,Object> focus) {
        return focusedProtection(focus,null,null);
    }

    static String focusedProtection(Map<String,Object> focus,StringBuilder xml,Object rect) {
        if(authenticationWindow((String)focus.get("component")))return "authentication";
        try {
            Object root=focus.get("root");
            if(root==null)return "unverified-focused-window";
            List<Object> nodes=new ArrayList<>();
            Set<String> flags=new HashSet<>();
            AtomicInteger visited=new AtomicInteger();
            String reason=readWindow((Integer)focus.get("id"),visited,()->privateNode(root,0,nodes,flags,visited));
            if(!reason.isEmpty())return reason;
            if((flags.contains("prompt")&&flags.contains("editable"))||
                    (flags.contains("choice")&&flags.contains("account")))return "authentication";
            if(xml!=null)for(Object node:nodes)appendNode(node,xml,rect);
            focus.put("checkedNodes",nodes);
            return "";
        } catch(Exception unavailable) {
            return "unverified-focused-window";
        }
    }

    static String decoded(String text) throws Exception {
        return new String(Base64.getDecoder().decode(text),"UTF-8");
    }
    static Object editor(Map<String,Object> focus) throws Exception {
        Object field=null;
        for(Object n:(List<?>)focus.get("checkedNodes")){
            if(Boolean.TRUE.equals(call(n,"isEditable"))&&Boolean.TRUE.equals(call(n,"isFocused"))
                    &&Boolean.TRUE.equals(call(n,"isVisibleToUser"))&&Boolean.TRUE.equals(call(n,"isEnabled"))){
                if(field!=null)return null;
                field=n;
            }
        }
        return field;
    }
    // This private stdio operation is not an input-method or accessibility
    // service installation. It reuses the existing enrolled Play capture
    // session and writes only one freshly verified focused editor.
    static boolean setText(String[] cmd,Object ui,Object atm,Object wm,Object rect) throws Exception {
        boolean bound=cmd.length==10;
        if((!bound&&cmd.length!=8)||!cmd[0].equals("edit"))return false;
        String component=decoded(cmd[3]),before=decoded(cmd[6]),after=decoded(cmd[7]);
        if(after.isEmpty()||Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))return false;
        Map<String,Object> focus=focusedWindow(ui,atm);
        if(!component.equals(focus.get("component"))||authenticationWindow(component)||!focusedProtection(focus).isEmpty())return false;
        Object root=focus.get("root");
        if(root==null||!component.startsWith(value(root,"getPackageName")+"/"))return false;
        Object field=editor(focus);
        if(field==null)return false;
        if(!component.startsWith(value(field,"getPackageName")+"/"))return false;
        call(field,"getBoundsInScreen",rect);
        int x=Integer.parseInt(cmd[4]),y=Integer.parseInt(cmd[5]);
        if(!Boolean.TRUE.equals(call(rect,"contains",x,y)))return false;
        String current=Boolean.TRUE.equals(call(field,"isShowingHintText"))?"":value(field,"getText");
        Map<String,Object> checked=focusedWindow(ui,atm);
        if(!current.equals(before)||!sameFocusedWindow(focus,checked)||!focusedProtection(checked).isEmpty()
                ||Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))return false;
        if(bound){
            // Close the last focus race at ACTION_SET_TEXT, including two
            // indistinguishable editors at the same location in one window.
            field=editor(checked);
            if(field==null||!cmd[8].equals(editorToken)||!cmd[9].matches("[0-9a-f]{64}"))return false;
            if(!sameEditor(field,traits(field))||windowId(field)!=(Integer)checked.get("id"))return false;
            String draft=Boolean.TRUE.equals(call(field,"isShowingHintText"))?"":value(field,"getText");
            int limit=((Number)call(field,"getMaxTextLength")).intValue();
            if(!draft.equals(before)||draft.equals(after)||(limit>=0&&after.length()>limit)
                    ||(!Boolean.TRUE.equals(call(field,"isMultiLine"))&&(after.indexOf('\n')>=0||after.indexOf('\r')>=0))
                    ||!editOperations.add(cmd[9]))return false;
        }
        Object bundle=Class.forName("android.os.Bundle").getConstructor().newInstance();
        call(bundle,"putCharSequence","ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE",after);
        return Boolean.TRUE.equals(call(field,"performAction",2097152,bundle));
    }
    static void notice(DataOutputStream out,String message) throws IOException {
        byte[] receipt=message.getBytes("UTF-8");
        out.writeInt(receipt.length);out.writeInt(0);out.write(receipt);out.flush();
    }

    public static void main(String[] args) throws Exception {
        DataOutputStream out=new DataOutputStream(new BufferedOutputStream(new FileOutputStream(FileDescriptor.out)));
        stageOutput=out;
        System.setOut(System.err);
        Object wrapper=Class.forName("com.android.uiautomator.core.UiAutomationShellWrapper").getConstructor().newInstance();
        call(wrapper,"connect");
        try{
            Object ui=call(wrapper,"getUiAutomation");
            enableWindowEvidence(ui);
            Object atm=call(Class.forName("android.app.ActivityTaskManager"),"getService");
            Object wm=call(Class.forName("android.view.WindowManagerGlobal"),"getWindowManagerService");
            Object dm=call(Class.forName("android.hardware.display.DisplayManagerGlobal"),"getInstance");
            Object rect=Class.forName("android.graphics.Rect").getConstructor().newInstance();
            Object jpeg=Class.forName("android.graphics.Bitmap$CompressFormat").getField("JPEG").get(null);
            ByteArrayOutputStream bytes=new ByteArrayOutputStream(200000);
            BufferedReader input=new BufferedReader(new InputStreamReader(System.in,"UTF-8"));
            int failures=0;
            long sequence=0;
            String lastEmpty="",lastProtection="";
            for(;;){
                long start=System.nanoTime();
                if(input.ready()){
                    String line=input.readLine();
                    if(line==null)break;
                    String[] cmd=line.split(" ",-1);
                    if(cmd.length>=2&&cmd[1].matches("[a-f0-9]{32}")){
                        if(cmd.length==2&&cmd[0].equals("sync")){
                            // Everything before this marker may predate the
                            // input. No pixel from that backlog proves effect.
                            notice(out,"@sync "+cmd[1]);
                        } else {
                            boolean ok=false;
                            try{ok=setText(cmd,ui,atm,wm,rect);}catch(Exception ignored){}
                            notice(out,"@edit "+cmd[1]+" "+(ok?"ok":"rejected"));
                        }
                    }
                }
                editorSeen=false;
                Object bitmap=null;
                byte[] meta=new byte[0];
                String state="unavailable worker";
                bytes.reset();
                try {
                    if(Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))throw new IOException("device locked");
                    Map<String,Object> before=focusedWindow(ui,atm);
                    String beforeProtection=focusedProtection(before);
                    if(beforeProtection.equals("unverified-focused-window"))throw new IOException("focused tree unavailable");
                    int[] geometry=display(dm);
                    long guest=System.currentTimeMillis(),shot=System.nanoTime();
                    bitmap=call(ui,"takeScreenshot");
                    long captured=System.nanoTime();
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
                    attr(xml,"rotation",Integer.toString(geometry[2]));
                    // Walk the post-screenshot tree only once. Discard all
                    // tentative controls if any node fails the privacy check.
                    StringBuilder nodes=new StringBuilder();
                    String protectedReason=beforeProtection.isEmpty()?focusedProtection(focus,nodes,rect):beforeProtection;
                    if(protectedReason.equals("unverified-focused-window"))throw new IOException("focused tree unavailable");
                    if(!protectedReason.isEmpty()){clearEditor();attr(xml,"protected",protectedReason);}
                    xml.append('>');
                    if(protectedReason.isEmpty())xml.append(nodes);
                    else {
                        // Existing bridge interprets this redacted sentinel
                        // as a private screen, never forwards its image/tree.
                        xml.append("<node password=\"true\"/>");
                    }
                    if(Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))throw new IOException("device locked during capture");
                    if(!sameFocusedWindow(focus,focusedWindow(ui,atm)))throw new IOException("focused window changed before publication");
                    checkDisplay(geometry,display(dm),width,height);
                    if(!Boolean.TRUE.equals(call(bitmap,"compress",jpeg,72,bytes)))throw new IOException("screenshot compression failed");
                    xml.insert(xml.indexOf("<hierarchy")+10," capture-seq=\""+(++sequence)+"\" guest-ms=\""+guest+
                        "\" shot-ns=\""+shot+"\" captured-ns=\""+captured+"\" ready-ns=\""+System.nanoTime()+"\"");
                    meta=xml.append("</hierarchy>").toString().getBytes("UTF-8");
                    String protection=protectedReason;
                    if(!protection.equals(lastProtection)){
                        System.err.println(protection.isEmpty()?"Room capture public":"Room capture protected: "+protection);
                        lastProtection=protection;
                    }
                    failures=0;
                    if(!lastEmpty.isEmpty()){System.err.println("Room capture recovered");lastEmpty="";}
                } catch(IOException e){
                    bytes.reset();
                    String why=Objects.toString(e.getMessage(),"native I/O failure");
                    if(why.startsWith("device locked"))state="locked keyguard";
                    else if(why.startsWith("display"))state="transition display";
                    else if(why.startsWith("screenshot"))state="unavailable screenshot";
                    else state="transition focus";
                    if(!why.equals(lastEmpty)){System.err.println("Room capture empty: "+why);lastEmpty=why;}
                }
                catch(Exception e){
                    bytes.reset();
                    if(failures++==0)e.printStackTrace(System.err);
                    if(failures>10)throw e;
                } finally{if(bitmap!=null)call(bitmap,"recycle");}
                if(!editorSeen||meta.length==0)clearEditor();
                if(meta.length==0)notice(out,"@state "+state);
                else {
                    out.writeInt(meta.length);
                    out.writeInt(bytes.size());
                    out.write(meta);
                    bytes.writeTo(out);
                    out.flush();
                }
                long ms=(System.nanoTime()-start)/1000000;
                // Leave scheduling time to the app, even when capture
                // itself exceeds the frame period. Recheck transitions fast.
                long period=state.startsWith("locked")?500:meta.length==0?32:50;
                Thread.sleep(Math.max(2,period-ms));
            }
        } finally { call(wrapper,"disconnect"); }
    }
}
