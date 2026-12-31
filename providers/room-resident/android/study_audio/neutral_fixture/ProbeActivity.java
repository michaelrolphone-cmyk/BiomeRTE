package org.biomerte.room.studyaudio;
import android.app.Activity;
import android.os.Bundle;
import android.media.AudioAttributes;
import android.media.MediaPlayer;
public final class ProbeActivity extends Activity {
 private MediaPlayer player;
 @Override public void onCreate(Bundle b) {
  super.onCreate(b);
  int sample=getResources().getIdentifier("neutral","raw",getPackageName());
  player=MediaPlayer.create(this,sample,new AudioAttributes.Builder()
      .setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
      .setAllowedCapturePolicy(AudioAttributes.ALLOW_CAPTURE_BY_ALL).build(),0);
  if(player==null){finish();return;}
  player.setOnCompletionListener(p->finish());
  player.start();
 }
 @Override protected void onDestroy(){if(player!=null){player.release();player=null;}super.onDestroy();}
}