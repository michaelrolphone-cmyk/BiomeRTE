package org.biomerte.room.studyaudio;
import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.media.*;
import android.media.projection.*;
import android.net.*;
import android.os.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
public final class PlaybackService extends Service {
 private volatile boolean running;
 private volatile LocalServerSocket server;
 private volatile LocalSocket client;
 private volatile AudioRecord record;
 private MediaProjection projection;
 @Override public IBinder onBind(Intent ignored){return null;}
 @Override public int onStartCommand(Intent in,int flags,int id){
   if(running || in==null) return START_NOT_STICKY;
   final String pkg=in.getStringExtra(ConsentActivity.PKG), key=in.getStringExtra(ConsentActivity.TOKEN), name=in.getStringExtra(ConsentActivity.SOCKET);
   final int uid=in.getIntExtra(ConsentActivity.UID,-1);
   Intent permission=in.getParcelableExtra("projection");
   try {
    if(uid<0 || getPackageManager().getApplicationInfo(pkg,0).uid!=uid || key==null || name==null || permission==null)throw new SecurityException();
    String channel="study-speech";
    NotificationManager nm=getSystemService(NotificationManager.class);
    nm.createNotificationChannel(new NotificationChannel(channel,"Study playback capture",NotificationManager.IMPORTANCE_LOW));
    Notification n=new Notification.Builder(this,channel).setSmallIcon(android.R.drawable.ic_lock_silent_mode)
     .setContentTitle("Study playback access").setContentText("Selected app media only; no microphone").setOngoing(true).build();
    startForeground(1,n,ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
    projection=getSystemService(MediaProjectionManager.class).getMediaProjection(Activity.RESULT_OK,permission);
    if(projection==null)throw new SecurityException();
    projection.registerCallback(new MediaProjection.Callback(){@Override public void onStop(){shutdown();stopSelf();}},new Handler(Looper.getMainLooper()));
    running=true;
    new Thread(()->serve(name,key,uid),"study-audio").start();
   } catch(Exception e){shutdown();stopSelf();}
   return START_NOT_STICKY;
 }
 private void serve(String name,String key,int uid){
  try{
   server=new LocalServerSocket(name);
   while(running){
    try(LocalSocket c=server.accept()){
     client=c;c.setSoTimeout(4000);
     InputStream in=c.getInputStream();byte[] supplied=new byte[64];new DataInputStream(in).readFully(supplied);
     if(!MessageDigest.isEqual(supplied,key.getBytes(StandardCharsets.US_ASCII)))continue;
     stream(c,uid);
    }catch(IOException|RuntimeException e){if(!running)break;}
    finally{client=null;}
   }
  }catch(IOException e){shutdown();stopSelf();}
 }
 private void stream(LocalSocket c,int uid) throws IOException {
  final int rate=48000;
  AudioPlaybackCaptureConfiguration config=new AudioPlaybackCaptureConfiguration.Builder(projection)
    .addMatchingUid(uid).addMatchingUsage(AudioAttributes.USAGE_MEDIA).build();
  AudioFormat format=new AudioFormat.Builder().setSampleRate(rate).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
    .setChannelMask(AudioFormat.CHANNEL_IN_MONO).build();
  int min=AudioRecord.getMinBufferSize(rate,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT);
  if(min<=0)throw new IOException("unsupported format");
  AudioRecord a=new AudioRecord.Builder().setAudioPlaybackCaptureConfig(config).setAudioFormat(format).setBufferSizeInBytes(min*2).build();
  record=a;
  try{
   a.startRecording();
   if(a.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING)throw new IOException("unavailable");
   DataOutputStream out=new DataOutputStream(c.getOutputStream());
   out.writeInt(0x52534131);out.writeInt(uid);out.writeInt(rate);out.writeInt(1);out.writeLong(SystemClock.elapsedRealtimeNanos());out.flush();
   short[] s=new short[2048];byte[] b=new byte[s.length*2];
   while(running){
    int count=a.read(s,0,s.length,AudioRecord.READ_BLOCKING);if(count<=0)throw new IOException("capture unavailable");
    AudioTimestamp t=new AudioTimestamp();int result=a.getTimestamp(t,AudioTimestamp.TIMEBASE_MONOTONIC);
    out.writeInt(count);out.writeLong(result==AudioRecord.SUCCESS?t.framePosition:-1);out.writeLong(result==AudioRecord.SUCCESS?t.nanoTime:-1);
    for(int i=0;i<count;i++){b[2*i]=(byte)s[i];b[2*i+1]=(byte)(s[i]>>8);}
    out.write(b,0,count*2);out.flush();
   }
  }finally{try{a.stop();}catch(RuntimeException ignored){}a.release();record=null;}
 }
 private synchronized void shutdown(){
  running=false;
  try{if(client!=null)client.close();}catch(IOException ignored){}
  try{if(server!=null)server.close();}catch(IOException ignored){}
  if(record!=null)try{record.stop();}catch(RuntimeException ignored){}
  MediaProjection p=projection;projection=null;if(p!=null)p.stop();
 }
 @Override public void onDestroy(){shutdown();super.onDestroy();}
}
