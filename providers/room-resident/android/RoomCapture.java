import java.io.*;
import java.lang.reflect.*;
import java.util.*;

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
                    String component=foreground(atm);
                    if(component.isEmpty())throw new IOException("foreground unavailable");
                    if(Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))throw new IOException("device locked");
                    bitmap=call(ui,"takeScreenshot");
                    Object root=call(ui,"getRootInActiveWindow");
                    if(root==null)throw new IOException("accessibility root unavailable");
                    if(bitmap==null)throw new IOException("screenshot unavailable");
                    if(!component.startsWith(value(root,"getPackageName")+"/"))throw new IOException("accessibility root differs from foreground");
                    if(!component.equals(foreground(atm)))throw new IOException("foreground changed during capture");
                    int width=(Integer)call(bitmap,"getWidth"), height=(Integer)call(bitmap,"getHeight");
                    StringBuilder xml=new StringBuilder().append(component).append('\n').append(width)
                        .append(' ').append(height).append("\n<hierarchy>");
                    count=0;
                    password=false;
                    int prefix=xml.length();
                    walk(root,xml,0,rect);
                    if(password){
                        xml.setLength(prefix);
                        xml.append("<node password=\"true\"/>");
                    }
                    if(Boolean.TRUE.equals(call(wm,"isKeyguardLocked")))throw new IOException("device locked during capture");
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
