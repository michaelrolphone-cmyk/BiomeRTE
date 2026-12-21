package org.biomerte.room;

import android.app.Activity;
import android.content.*;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.os.*;
import android.util.LruCache;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import org.json.*;

/** Private Room conversation. Network I/O never runs on the UI thread. */
public final class MainActivity extends Activity {
    private static final int PAPER = 0xfff9f7f2, INK = 0xff243631, PINE = 0xff285c4d,
            FAINT = 0xff687971, SAND = 0xffeedbca, MINT = 0xffd7eee6, WHITE = 0xffffffff;
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private volatile int epoch;
    private volatile boolean active;
    private String visibleMessages;
    private RoomTransport link;
    private String source;
    private ScrollView feed;
    private LinearLayout bubbles;
    private EditText composer;
    private TextView status, send;
    private ImageView viewfinder, attachment;
    private final LruCache<String, Bitmap> photos = new LruCache<>(8);
    private String submitted;

    private void clearAction() {
        if (composer.length() != 0) composer.setText("");
        viewfinder.setVisibility(View.GONE);
        viewfinder.setImageDrawable(null);
        attachment.setVisibility(View.GONE);
        attachment.setImageDrawable(null);
    }

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        configure(getIntent());
        draw();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        configure(intent);
        if (active) start();
    }

    private void configure(Intent intent) {
        SharedPreferences prefs = getSharedPreferences("pair", MODE_PRIVATE);
        String token = intent.getStringExtra("token");
        String mode = intent.getStringExtra("camera");
        intent.removeExtra("token");
        if (token != null && !token.isEmpty()) {
            prefs.edit().putString("token", token).putString("camera", mode).apply();
        }
        token = prefs.getString("token", "");
        mode = prefs.getString("camera", "");
        source = "camera2".equals(mode) ? "camera2" : "room".equals(mode) ? "renderer" : null;
        link = (token.isEmpty() || source == null) ? null : new RoomTransport(8765, token);
    }

    @Override protected void onResume() {
        super.onResume();
        active = true;
        start();
    }
    @Override protected void onPause() {
        active = false;
        epoch++;
        super.onPause();
    }
    @Override protected void onDestroy() {
        io.shutdownNow();
        super.onDestroy();
    }

    private void start() {
        int generation = ++epoch;
        if (link == null) { status.setText("Waiting for pairing"); return; }
        status.setText("Connecting…");
        clearAction();
        final RoomTransport transport = link;
        final String chosen = source;
        io.execute(() -> poll(generation, transport, chosen));
    }

    private boolean current(int generation) { return active && epoch == generation; }

    private void poll(int gen, RoomTransport transport, String chosen) {
        int retry = 500;
        while (current(gen)) {
            try {
                JSONObject data = new JSONObject(transport.poll());
                JSONArray messages = data.getJSONArray("messages");
                String signature = messages.toString();
                JSONObject command = data.optJSONObject("command");
                onscreen(gen, () -> {
                    if (command == null) clearAction();
                    status.setText("Owner · Routine Coach · You");
                    if (signature.equals(visibleMessages)) return false;
                    render(messages);
                    visibleMessages = signature;
                    return true;
                });
                if (command != null) {
                    String id = RoomTransport.id(command.getString("id"));
                    Receipt receipt = Receipt.load(getFilesDir(), id);
                    if (receipt == null) {
                        receipt = perform(gen, transport, chosen, id, command);
                        receipt.persist(getFilesDir());
                    }
                    if (!current(gen)) return;
                    receipt.deliver(transport);
                    onscreen(gen, () -> {
                        clearAction();
                        return null;
                    });
                } else {
                    // Load only recent thumbnails. Do not delay a new command for old media.
                    for (int i = messages.length() - 1, count = 0; i >= 0 && count < 8; i--) {
                        JSONObject m = messages.getJSONObject(i);
                        if (!m.optBoolean("photo")) continue;
                        String key = m.getString("id");
                        count++;
                        if (photos.get(key) == null) {
                            try {
                                Bitmap image = Lens.decode(transport.image(key));
                                Bitmap thumb = Bitmap.createScaledBitmap(image, 264,
                                        Math.max(1, Math.min(640, 264 * image.getHeight() / image.getWidth())), true);
                                photos.put(key, thumb);
                                onscreen(gen, () -> {
                                    ImageView v = bubbles.findViewWithTag(key);
                                    if (v != null) { v.setImageBitmap(thumb); v.setVisibility(View.VISIBLE); }
                                    return null;
                                });
                            } catch (IOException ignored) { continue; }
                            break;
                        }
                    }
                }
                retry = 500;
                Thread.sleep(command == null ? 650 : 100);
            } catch (InterruptedException | CancellationException e) {
                return;
            } catch (Exception e) {
                String label = e instanceof RoomTransport.Status ? e.getMessage() : "Reconnecting…";
                ui.post(() -> { if (current(gen)) status.setText(label); });
                try { Thread.sleep(retry); } catch (InterruptedException interrupted) { return; }
                retry = Math.min(5000, retry * 2);
            }
        }
    }

    private Receipt perform(int gen, RoomTransport transport, String chosen, String id,
                            JSONObject command) throws Exception {
        JSONObject ack = new JSONObject().put("id", id);
        try {
            String action = command.getString("action");
            switch (action) {
                case "read":
                    onscreen(gen, () -> {
                        status.setText("Reading");
                        feed.fullScroll(View.FOCUS_DOWN);
                        return null;
                    });
                    Thread.sleep(460);
                    onscreen(gen, () -> {
                        feed.scrollTo(0, bubbles.getHeight());
                        if (feed.canScrollVertically(1)) throw new IOException("Thread not visible");
                        return null;
                    });
                    break;
                case "text":
                    String text = command.getString("text");
                    if (command.optBoolean("attach")) {
                        Receipt photo = Receipt.loadPhoto(getFilesDir(), command.optString("photoId"));
                        if (photo != null) {
                            Bitmap image = Lens.decode(photo.payload);
                            onscreen(gen, () -> {
                                attachment.setImageBitmap(image);
                                attachment.setVisibility(View.VISIBLE);
                                return null;
                            });
                        }
                    }
                    if (text.isEmpty()) throw new IOException("Empty message");
                    int total = text.codePointCount(0, text.length());
                    int step = Math.max(1, (total + 39) / 40);
                    for (int i = 0; i < total; i += step) {
                        String line = text.substring(0, text.offsetByCodePoints(0, Math.min(total, i + step)));
                        onscreen(gen, () -> {
                            status.setText("Composing");
                            composer.setText(line);
                            composer.setSelection(line.length());
                            return null;
                        });
                        Thread.sleep(48);
                    }
                    String echoed = onscreen(gen, () -> {
                        submitted = null;
                        send.performClick();
                        return submitted;
                    });
                    if (!text.equals(echoed)) throw new IOException("Composer changed");
                    ack.put("text", echoed);
                    break;
                case "photo":
                    onscreen(gen, () -> {
                        status.setText("camera2".equals(chosen) ? "Android camera" : "Room camera");
                        viewfinder.setImageDrawable(null);
                        viewfinder.setVisibility(View.VISIBLE);
                        return null;
                    });
                    byte[] jpeg = new Lens().take(this, transport, chosen, b -> ui.post(() -> {
                        if (current(gen)) viewfinder.setImageBitmap(b);
                    }));
                    if (!current(gen)) throw new CancellationException();
                    return new Receipt(id, chosen, jpeg);
                default: throw new IOException("Unsupported action");
            }
            ack.put("ok", true);
        } catch (InterruptedException | CancellationException e) {
            throw e;
        } catch (Exception e) {
            String reason = e instanceof IOException ? e.getMessage() : e.getClass().getSimpleName();
            ack.put("ok", false).put("error", reason);
        }
        if (!current(gen)) throw new CancellationException();
        return new Receipt(id, "", ack.toString().getBytes(StandardCharsets.UTF_8));
    }

    private <T> T onscreen(int gen, Callable<T> update) throws Exception {
        FutureTask<T> action = new FutureTask<>(() -> {
            if (!current(gen)) throw new CancellationException();
            return update.call();
        });
        ui.post(action);
        try { return action.get(4, TimeUnit.SECONDS); }
        catch (TimeoutException e) { action.cancel(false); throw e; }
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private GradientDrawable shape(int color, int radius) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(dp(radius));
        return g;
    }
    private TextView label(String text, int size, int color) {
        TextView t = new TextView(this);
        t.setTextSize(size);
        t.setTextColor(color);
        t.setText(text);
        return t;
    }

    private void draw() {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        getWindow().setStatusBarColor(PAPER);
        LinearLayout page = new LinearLayout(this);
        page.setBackgroundColor(PAPER);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        LinearLayout title = new LinearLayout(this);
        title.setGravity(Gravity.CENTER_VERTICAL);
        title.setPadding(dp(18), dp(13), dp(18), dp(13));
        TextView initial = label("R", 22, INK);
        initial.setTypeface(Typeface.SERIF);
        initial.setGravity(Gravity.CENTER);
        initial.setBackground(shape(SAND, 24));
        title.addView(initial, dp(46), dp(46));
        LinearLayout names = new LinearLayout(this);
        names.setOrientation(LinearLayout.VERTICAL);
        names.setPadding(dp(13), 0, 0, 0);
        TextView name = label("The Room", 19, INK);
        name.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        names.addView(name);
        status = label("Connecting…", 13, FAINT);
        names.addView(status);
        title.addView(names, new LinearLayout.LayoutParams(0, -2, 1));
        ImageView icon = new ImageView(this);
        icon.setImageResource(getApplicationInfo().icon);
        title.addView(icon, dp(27), dp(27));
        page.addView(title, -1, -2);
        View line = new View(this);
        line.setBackgroundColor(0xffdfded7);
        page.addView(line, -1, 1);
        FrameLayout layers = new FrameLayout(this);
        feed = new ScrollView(this);
        feed.setFillViewport(true);
        bubbles = new LinearLayout(this);
        bubbles.setOrientation(LinearLayout.VERTICAL);
        bubbles.setGravity(Gravity.BOTTOM);
        bubbles.setPadding(dp(14), dp(10), dp(14), dp(12));
        feed.addView(bubbles, -1, -2);
        layers.addView(feed, -1, -1);
        viewfinder = new ImageView(this);
        viewfinder.setScaleType(ImageView.ScaleType.FIT_CENTER);
        viewfinder.setBackgroundColor(INK);
        viewfinder.setContentDescription("Phone camera");
        viewfinder.setVisibility(View.GONE);
        layers.addView(viewfinder, -1, -1);
        page.addView(layers, new LinearLayout.LayoutParams(-1, 0, 1));
        LinearLayout bottom = new LinearLayout(this);
        bottom.setGravity(Gravity.CENTER_VERTICAL);
        bottom.setPadding(dp(14), dp(8), dp(14), dp(14));
        attachment = new ImageView(this);
        attachment.setContentDescription("Attached photo");
        attachment.setScaleType(ImageView.ScaleType.CENTER_CROP);
        attachment.setVisibility(View.GONE);
        bottom.addView(attachment, dp(44), dp(58));
        composer = new EditText(this);
        composer.setTextSize(16);
        composer.setTextColor(INK);
        composer.setHint("Message the room");
        composer.setHintTextColor(FAINT);
        composer.setMaxLines(4);
        composer.setMinHeight(dp(48));
        composer.setPadding(dp(16), dp(9), dp(12), dp(9));
        composer.setBackground(shape(WHITE, 22));
        composer.setShowSoftInputOnFocus(false);
        composer.setFocusable(false);
        composer.setLongClickable(false);
        bottom.addView(composer, new LinearLayout.LayoutParams(0, -2, 1));
        send = label("↑", 23, WHITE);
        send.setContentDescription("Send to the room");
        send.setBackground(shape(PINE, 24));
        send.setGravity(Gravity.CENTER);
        send.setOnClickListener(v -> submitted = composer.getText().toString());
        LinearLayout.LayoutParams button = new LinearLayout.LayoutParams(dp(46), dp(46));
        button.leftMargin = dp(8);
        bottom.addView(send, button);
        page.addView(bottom, -1, -2);
        setContentView(page);
    }

    private void render(JSONArray messages) throws JSONException {
        bubbles.removeAllViews();
        if (messages.length() == 0) {
            TextView blank = label("No messages yet", 15, FAINT);
            blank.setGravity(Gravity.CENTER);
            bubbles.addView(blank, -1, dp(80));
        }
        for (int i = 0; i < messages.length(); i++) {
            JSONObject m = messages.getJSONObject(i);
            String sender = m.optString("from", "");
            boolean mine = "resident".equals(sender);
            boolean coach = "coach".equals(sender);
            LinearLayout group = new LinearLayout(this);
            group.setOrientation(LinearLayout.VERTICAL);
            group.setBackground(shape(mine ? PINE : coach ? MINT : WHITE, 18));
            group.setPadding(dp(14), dp(10), dp(14), dp(10));
            String author = mine ? "You" : coach ? "Routine Coach" :
                    "owner".equals(sender) ? "Owner" : "Unknown sender";
            TextView byline = label(author, 13, mine ? WHITE : PINE);
            byline.setTypeface(Typeface.DEFAULT_BOLD);
            byline.setPadding(0, 0, 0, dp(4));
            group.addView(byline, -2, -2);
            boolean photo = m.optBoolean("photo");
            if (photo) {
                String key = m.getString("id");
                ImageView image = new ImageView(this);
                image.setTag(key);
                image.setContentDescription("Photo");
                Bitmap thumb = photos.get(key);
                image.setImageBitmap(thumb);
                if (thumb == null) image.setVisibility(View.GONE);
                image.setScaleType(ImageView.ScaleType.CENTER_CROP);
                image.setBackground(shape(FAINT, 8));
                group.addView(image, dp(150), dp(193));
                group.addView(label("Photo", 12, mine ? WHITE : FAINT), -2, -2);
            }
            String text = m.optString("text", "");
            if (!text.isEmpty()) {
                TextView message = label(text, 16, mine ? WHITE : INK);
                message.setMaxWidth((int) (getResources().getDisplayMetrics().widthPixels * .69));
                if (photo) message.setPadding(0, dp(8), 0, 0);
                group.addView(message, -2, -2);
            }
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
            lp.gravity = mine ? Gravity.END : Gravity.START;
            lp.topMargin = dp(7);
            bubbles.addView(group, lp);
        }
        feed.post(() -> feed.fullScroll(View.FOCUS_DOWN));
    }
}
