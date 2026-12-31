import java.lang.reflect.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** Read installed application labels through Android's localized PackageManager.
 * No accessibility automation, foreground changes, application launches or network.
 */
public final class RoomAppIdentity {
    public static void main(String[] args) throws Exception {
        Class<?> thread=Class.forName("android.app.ActivityThread");
        Class<?> context=Class.forName("android.content.Context");
        Class<?> pmType=Class.forName("android.content.pm.PackageManager");
        Class<?> infoType=Class.forName("android.content.pm.ApplicationInfo");
        Class<?> userHandle=Class.forName("android.os.UserHandle");
        Class.forName("android.os.Looper").getMethod("prepareMainLooper").invoke(null);
        Constructor<?> constructor=thread.getDeclaredConstructor();
        constructor.setAccessible(true);
        Object activity=constructor.newInstance();
        Object ctx=thread.getMethod("getSystemContext").invoke(activity);
        int user=(Integer)Class.forName("android.app.ActivityManager").getMethod("getCurrentUser").invoke(null);
        Object handle=userHandle.getMethod("of",int.class).invoke(null,user);
        ctx=context.getMethod("createContextAsUser",userHandle,int.class).invoke(ctx,handle,0);
        Object pm=context.getMethod("getPackageManager").invoke(ctx);
        Method getInfo=pmType.getMethod("getApplicationInfo",String.class,int.class);
        Method label=pmType.getMethod("getApplicationLabel",infoType);
        Field packageName=infoType.getField("packageName");
        for(String requested:args){
            if(!requested.matches("[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+"))continue;
            try{
                Object app=getInfo.invoke(pm,requested,0);
                String pkg=(String)packageName.get(app);
                if(!requested.equals(pkg))continue;
                CharSequence value=(CharSequence)label.invoke(pm,app);
                if(value==null)continue;
                String name=value.toString().trim();
                if(name.isEmpty()||name.equals(pkg))continue;
                String encoded=Base64.getEncoder().encodeToString(name.getBytes(StandardCharsets.UTF_8));
                System.out.println(pkg+"\t"+encoded);
            } catch(ReflectiveOperationException|RuntimeException unavailable) { /* unknown label */ }
        }
        System.out.flush();
        System.exit(0);
    }
}
