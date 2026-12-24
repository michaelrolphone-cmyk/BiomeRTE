import java.util.*;
public class RoomTouchTest {
  static class Fake implements RoomTouch.Sink {
    long clock=1000;
    final List<Integer> actions=new ArrayList<>();
    final List<String> samples=new ArrayList<>();
    final List<Long> times=new ArrayList<>();
    public long now(){return clock;}
    public void send(int action,long down,long when,List<RoomTouch.Point> points){
      actions.add(action);times.add(when-down);
      StringBuilder b=new StringBuilder();
      for(RoomTouch.Point p:points)b.append(p.id).append(":").append(p.x).append(",").append(p.y).append(";");
      samples.add(b.toString());
    }
  }
  public static void main(String[] args)throws Exception{
    Fake f=new Fake();RoomTouch.Gesture g=new RoomTouch.Gesture(f);
    g.event("down",101,100,200,5,.5f);
    f.clock+=50;g.event("move",101,130,220,55,.5f);
    f.clock+=10;g.event("down",201,800,700,65,.6f);
    f.clock+=140;g.event("move",201,500,600,205,.6f);
    f.clock+=1100;g.event("up",101,150,250,1305,0);
    f.clock+=1700;g.event("up",201,510,620,3005,0);
    if(!f.actions.equals(Arrays.asList(0,2,261,2,6,1)))throw new AssertionError(f.actions);
    if(!f.times.equals(Arrays.asList(0L,50L,60L,200L,1300L,3000L)))throw new AssertionError(f.times);
    if(!f.samples.get(3).equals("0:130.0,220.0;1:500.0,600.0;"))throw new AssertionError(f.samples);
    g.event("down",999,1,2,4000,.5f);g.cancel();
    if(f.actions.get(f.actions.size()-1)!=3||!g.points.isEmpty())throw new AssertionError();
    System.out.println("native pointer mapping, path, duration and cancel passed");
  }
}
