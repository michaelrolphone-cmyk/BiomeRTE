import java.io.*;
import java.lang.reflect.*;
import java.util.*;

/** Dedicated input process: no UI hierarchy, screen capture, or gesture translation. */
public final class RoomTouch {
    static final int DOWN=0,UP=1,MOVE=2,CANCEL=3,POINTER_DOWN=5,POINTER_UP=6;
    static final class Point {
        int id; float x,y,p;
        Point(int id,float x,float y,float p){this.id=id;this.x=x;this.y=y;this.p=p;}
    }
    interface Sink { long now() throws Exception; void send(int action,long down,long when,List<Point> points) throws Exception; }
    static final class Gesture {
        final Sink sink;
        final LinkedHashMap<Long,Point> points=new LinkedHashMap<>();
        double startBrowser;
        long down,last;
        Gesture(Sink sink){this.sink=sink;}
        int nextId(){
            for(int id=0;id<32;id++){
                boolean used=false;for(Point p:points.values())if(p.id==id)used=true;
                if(!used)return id;
            }
            throw new IllegalStateException("Android pointer capacity");
        }
        void event(String phase,long key,float x,float y,double timestamp,float pressure) throws Exception {
            if(phase.equals("cancel")){cancel();return;}
            if(phase.equals("down")){
                if(points.containsKey(key))throw new IllegalArgumentException("duplicate down");
                if(points.isEmpty()){down=sink.now();last=down;startBrowser=timestamp;}
                points.put(key,new Point(nextId(),x,y,pressure));
                emit(points.size()==1?DOWN:POINTER_DOWN|((points.size()-1)<<8),timestamp);
            } else {
                Point p=points.get(key);
                if(p==null)throw new IllegalArgumentException("pointer not down");
                p.x=x;p.y=y;p.p=pressure;
                if(phase.equals("move"))emit(MOVE,timestamp);
                else if(phase.equals("up")){
                    int index=new ArrayList<>(points.keySet()).indexOf(key);
                    emit(points.size()==1?UP:POINTER_UP|(index<<8),timestamp);
                    points.remove(key);
                } else throw new IllegalArgumentException("invalid pointer phase");
            }
        }
        void emit(int action,double timestamp)throws Exception{
            long event=Math.max(last,down+Math.max(0,Math.round(timestamp-startBrowser)));
            // If network batching arrives early, preserve the original inter-event
            // timing. If it arrives late, preserve the timestamp without replay.
            long delay=event-sink.now();
            if(delay>0)Thread.sleep(delay);
            sink.send(action,down,event,new ArrayList<>(points.values()));last=event;
        }
        void cancel()throws Exception{
            if(!points.isEmpty()){
                try{sink.send(CANCEL,down,Math.max(last,sink.now()),new ArrayList<>(points.values()));}
                finally{points.clear();}
            }
        }
    }
    static final class Native implements Sink {
        final Class<?> pp,pc,motion,managerClass,clockClass;
        final Object manager,displayManager;
        final Method obtain,inject,uptime,getDisplayInfo,recycle;
        Native() throws Exception {
            pp=Class.forName("android.view.MotionEvent$PointerProperties");
            pc=Class.forName("android.view.MotionEvent$PointerCoords");
            motion=Class.forName("android.view.MotionEvent");
            managerClass=Class.forName("android.hardware.input.InputManagerGlobal");
            manager=managerClass.getMethod("getInstance").invoke(null);
            inject=managerClass.getMethod("injectInputEvent",Class.forName("android.view.InputEvent"),int.class);
            obtain=motion.getMethod("obtain",long.class,long.class,int.class,int.class,
                Array.newInstance(pp,0).getClass(),Array.newInstance(pc,0).getClass(),
                int.class,int.class,float.class,float.class,int.class,int.class,int.class,int.class);
            recycle=motion.getMethod("recycle");
            clockClass=Class.forName("android.os.SystemClock");
            uptime=clockClass.getMethod("uptimeMillis");
            Class<?> dm=Class.forName("android.hardware.display.DisplayManagerGlobal");
            displayManager=dm.getMethod("getInstance").invoke(null);
            getDisplayInfo=dm.getMethod("getDisplayInfo",int.class);
        }
        public long now()throws Exception{return ((Long)uptime.invoke(null));}
        int[] initial, expected;
        int[] dimensions()throws Exception{
            Object d=getDisplayInfo.invoke(displayManager,0);
            return new int[]{d.getClass().getField("logicalWidth").getInt(d),d.getClass().getField("logicalHeight").getInt(d),
                d.getClass().getField("rotation").getInt(d)};
        }
        public void send(int action,long down,long when,List<Point> points)throws Exception{
            int[] size=dimensions();
            if(action==DOWN){
                if(expected!=null && (size[0]!=expected[0] || size[1]!=expected[1] ||
                     (expected[2]>=0 && size[2]!=expected[2])))throw new IOException("display resized before press");
                initial=size;
            }else if(action!=CANCEL && !Arrays.equals(initial,size)){
                throw new IOException("display changed mid-gesture");
            }
            Object props=Array.newInstance(pp,points.size()),coords=Array.newInstance(pc,points.size());
            for(int i=0;i<points.size();i++){
                Point p=points.get(i);Object a=pp.getConstructor().newInstance(),b=pc.getConstructor().newInstance();
                pp.getField("id").setInt(a,p.id);pp.getField("toolType").setInt(a,1);
                pc.getField("x").setFloat(b,p.x*(size[0]-1)/1000f);pc.getField("y").setFloat(b,p.y*(size[1]-1)/1000f);
                pc.getField("pressure").setFloat(b,p.p);pc.getField("size").setFloat(b,1f);
                Array.set(props,i,a);Array.set(coords,i,b);
            }
            Object event=obtain.invoke(null,down,when,action,points.size(),props,coords,0,0,1f,1f,0,0,4098,0);
            try{
                if(!Boolean.TRUE.equals(inject.invoke(manager,event,0)))throw new IOException("native injection rejected");
            }finally{recycle.invoke(event);}
        }
    }
    public static void main(String[] args)throws Exception{
        Native sink=new Native();
        if(args.length==1&&args[0].equals("--probe")){
            int[] d=sink.dimensions();System.out.println("ready "+d[0]+" "+d[1]);return;
        }
        Gesture gesture=new Gesture(sink);
        BufferedReader in=new BufferedReader(new InputStreamReader(System.in,"UTF-8"));
        PrintWriter out=new PrintWriter(System.out,true);
        out.println("ready");
        try{
            String line;
            while((line=in.readLine())!=null){
                try{
                    String[] v=line.split(" ");
                    if(v.length!=6 && (v.length!=9 || !v[0].equals("down")))throw new IllegalArgumentException();
                    sink.expected=v.length==9?new int[]{Integer.parseInt(v[6]),Integer.parseInt(v[7]),Integer.parseInt(v[8])}:null;
                    gesture.event(v[0],Long.parseLong(v[1]),Float.parseFloat(v[2]),Float.parseFloat(v[3]),Double.parseDouble(v[4]),Float.parseFloat(v[5]));
                    out.println("ok");
                }catch(Exception e){
                    try{gesture.cancel();}catch(Exception ignored){}
                    out.println("error "+e.getClass().getSimpleName());
                }
            }
        }finally{gesture.cancel();}
    }
}
