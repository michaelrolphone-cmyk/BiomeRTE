package org.biomerte.room.studyaudio;
import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.media.projection.MediaProjectionManager;
import android.os.Bundle;
public final class ConsentActivity extends Activity {
    static final String PKG="package", TOKEN="token", SOCKET="socket", UID="uid";
    private String pkg, token, socket; private int uid;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        pkg=getIntent().getStringExtra(PKG); token=getIntent().getStringExtra(TOKEN); socket=getIntent().getStringExtra(SOCKET);
        if (pkg==null || !(pkg.equals("com.zhiliaoapp.musically") || pkg.equals("com.ss.android.ugc.trill")) ||
            token==null || !token.matches("[0-9a-f]{64}") || socket==null || !socket.matches("roomstudy_[0-9a-f]{32}")) {finish();return;}
        try {uid=getPackageManager().getApplicationInfo(pkg,0).uid;} catch(PackageManager.NameNotFoundException e){finish();return;}
        if(checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO},1);
        else ask();
    }
    private void ask(){ new AlertDialog.Builder(this).setTitle("Allow study playback speech?")
      .setMessage("Only media playback from the selected TikTok app is eligible. The microphone is not used. The phone remains muted. Android may prevent playback capture.")
      .setNegativeButton("Cancel",(d,w)->finish()).setPositiveButton("Continue",(d,w)->{
       MediaProjectionManager m=getSystemService(MediaProjectionManager.class);
       startActivityForResult(m.createScreenCaptureIntent(),2);
      }).setOnCancelListener(d->finish()).show();}
    @Override public void onRequestPermissionsResult(int r,String[] p,int[] g){super.onRequestPermissionsResult(r,p,g);if(r==1 && g.length==1 && g[0]==PackageManager.PERMISSION_GRANTED)ask();else finish();}
    @Override public void onActivityResult(int r,int c,Intent data){
        super.onActivityResult(r,c,data);
        if(r==2 && c==RESULT_OK && data!=null)startForegroundService(new Intent(this,PlaybackService.class)
          .putExtra(PKG,pkg).putExtra(UID,uid).putExtra(TOKEN,token).putExtra(SOCKET,socket).putExtra("projection",data));
        finish();
    }
}
