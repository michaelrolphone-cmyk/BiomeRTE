package org.biomerte.probe;

import android.app.Activity;
import android.os.Bundle;
import android.text.Editable;
import android.text.InputFilter;
import android.text.TextWatcher;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Disposable test activity. No network, storage, camera use or background work. */
public final class Probe extends Activity implements TextWatcher {
    private int taps;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(32, 96, 32, 32);
        if (getIntent().getBooleanExtra("fields", false)) {
            counter = new TextView(this);
            counter.setText("Edits 0");
            root.addView(counter);
            field(root, "Search", "", false, 48);
            field(root, "Comment", "", true, 120);
            field(root, "Reply", "", true, 120);
            field(root, "Note", "Draft", true, 80);
            field(root, "Initials", "", false, 3);
            setContentView(root);
            return;
        }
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

    private TextView counter;
    private int edits;
    private void field(LinearLayout root, String name, String initial, boolean multiline, int limit) {
        EditText editor = new EditText(this);
        editor.setId(View.generateViewId());
        editor.setHint(name);
        editor.setSingleLine(!multiline);
        editor.setShowSoftInputOnFocus(false);
        editor.setFilters(new InputFilter[]{new InputFilter.LengthFilter(limit)});
        editor.setText(initial);
        editor.addTextChangedListener(this);
        root.addView(editor);
    }
    @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
    @Override public void onTextChanged(CharSequence s, int start, int before, int count) {}
    @Override public void afterTextChanged(Editable text) {
        counter.setText("Edits " + (++edits));
    }
}
