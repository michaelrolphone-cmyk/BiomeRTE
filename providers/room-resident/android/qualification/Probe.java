package org.biomerte.probe;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Disposable test activity. No network, storage, camera use or background work. */
public final class Probe extends Activity {
    private int taps;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(32, 96, 32, 32);
        TextView count = new TextView(this);
        count.setText("Ready");
        root.addView(count);
        Button tap = new Button(this);
        tap.setText("Count");
        tap.setOnClickListener(v -> count.setText("Counted " + (++taps)));
        root.addView(tap);
        Button permission = new Button(this);
        permission.setText("Permission");
        permission.setOnClickListener(v -> requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1));
        root.addView(permission);
        Button stall = new Button(this);
        stall.setText("Stall");
        // Let Android finish the initiating input before withholding responses.
        stall.setOnClickListener(v -> v.postDelayed(() -> {
            android.util.Log.i("RoomProbe", "Test stall entered");
            android.os.SystemClock.sleep(30000);
        }, 350));
        root.addView(stall);
        EditText field = new EditText(this);
        field.setHint("Entry");
        root.addView(field);
        setContentView(root);
    }
}
