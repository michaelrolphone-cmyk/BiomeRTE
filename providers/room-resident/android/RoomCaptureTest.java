/** Run with javac --release 11 RoomCapture*.java && java RoomCaptureTest. */
public final class RoomCaptureTest {
    public static final class Activity {
        public String packageName="example.app",name="example.app.Start",targetActivity="example.app.Main";
        public String getPackageName(){return "example.app";}
        public String getClassName(){return "example.app.Main";}
        public String flattenToShortString(){return "example.app/.Main";}
    }
    public Activity topActivityInfo=new Activity();
    void check(String expected)throws Exception {
        String actual=RoomCapture.windowName(this,new Activity());
        if(!expected.equals(actual))throw new AssertionError(actual);
    }
    public static void main(String[] args)throws Exception {
        RoomCaptureTest task=new RoomCaptureTest();
        task.check("example.app/.Start");
        task.topActivityInfo.packageName="other.app";
        task.check("example.app/.Main");
        task.topActivityInfo.packageName="example.app";
        task.topActivityInfo.targetActivity="example.app.Other";
        task.check("example.app/.Main");
        task.topActivityInfo=null;
        task.check("example.app/.Main");
    }
}
