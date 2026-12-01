package com.notifybridge;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.RectF;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.DisplayMetrics;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * The phone as a second monitor (Screen Extension). The computer creates a
 * virtual monitor the size of this screen (GNOME's ScreenCast RecordVirtual),
 * so windows can be dragged onto it; this activity shows that monitor and turns
 * touches into pointer input on it:
 *   tap → click, drag → press-move-release, two fingers → scroll,
 *   long press → right click.
 * Closing the activity (Back) ends the extension and GNOME removes the monitor.
 */
public final class ExtensionActivity extends Activity {

    static final String EXTRA_W = "w", EXTRA_H = "h", EXTRA_FPS = "fps", EXTRA_PORTRAIT = "portrait";
    private static final String ASK_CHANNEL = "extension_ask";
    private static final int ASK_ID = 7601;

    private static volatile ExtensionActivity current;

    /** The computer ended the extension. */
    static void close() {
        ExtensionActivity a = current;
        if (a != null) a.runOnUiThread(a::finish);
    }

    private ScreenStream stream;
    private MonitorView view;
    private TextView state;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON | WindowManager.LayoutParams.FLAG_FULLSCREEN);
        boolean portrait = getIntent().getBooleanExtra(EXTRA_PORTRAIT, false);
        setRequestedOrientation(portrait ? ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
                : ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        view = new MonitorView(this);
        root.addView(view);
        state = new TextView(this);
        state.setTextColor(Color.WHITE);
        state.setPadding(40, 40, 40, 40);
        root.addView(state);
        setContentView(root);
        root.setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(ASK_ID);

        DisplayMetrics m = new DisplayMetrics();
        getWindowManager().getDefaultDisplay().getRealMetrics(m);
        int longSide = Math.max(m.widthPixels, m.heightPixels), shortSide = Math.min(m.widthPixels, m.heightPixels);
        int w = getIntent().getIntExtra(EXTRA_W, 0), h = getIntent().getIntExtra(EXTRA_H, 0);
        if (w <= 0 || h <= 0) {
            // A comfortable desktop size with the phone's shape: long side 1920 at most.
            float scale = Math.min(1f, 1920f / longSide);
            w = Math.round((portrait ? shortSide : longSide) * scale) & ~1;
            h = Math.round((portrait ? longSide : shortSide) * scale) & ~1;
        }
        int fps = getIntent().getIntExtra(EXTRA_FPS, 30);
        stream = new ScreenStream(this, new ScreenStream.Listener() {
            @Override public boolean ready() { return view.ready(); }
            @Override public void onFrame(Bitmap b) { view.show(b); }
            @Override public void onState(String text) {
                runOnUiThread(() -> {
                    state.setText(text == null ? "" : text);
                    state.setVisibility(text == null ? View.GONE : View.VISIBLE);
                });
            }
        });
        stream.setExtraQuery("&virtual=1&vw=" + w + "&vh=" + h + "&vfps=" + fps);
        state.setText("Asking " + Prefs.deviceName(this) + " for a " + w + "×" + h + " monitor…");
    }

    @Override
    protected void onResume() {
        super.onResume();
        current = this;
    }

    @Override
    protected void onDestroy() {
        if (current == this) current = null;
        super.onDestroy();
    }

    @Override
    protected void onStart() {
        super.onStart();
        stream.start(ScreenStream.Quality.VERY_HIGH);
    }

    @Override
    protected void onStop() {
        stream.stop();
        super.onStop();
        if (!isChangingConfigurations()) finish();
    }

    private void send(JSONObject j) {
        try {
            j.put("type", "input").put("target", "extension");
        } catch (JSONException ignored) {
        }
        BluetoothSender.get(this).sendLive(j);
    }

    /** Draws the newest picture (aspect-fit) and turns touches into pointer input. */
    private final class MonitorView extends View {
        private volatile Bitmap shown;
        private volatile boolean drawn = true;
        private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
        private final RectF dst = new RectF();
        private float downX, downY, lastScrollY, lastScrollX;
        private long downAt;
        private boolean dragging, scrolling, pressed;

        MonitorView(Context c) {
            super(c);
        }

        boolean ready() { return drawn; }

        void show(Bitmap b) {
            drawn = false;
            shown = b;
            postInvalidate();
        }

        @Override
        protected void onDraw(Canvas canvas) {
            Bitmap b = shown;
            if (b != null) {
                float scale = Math.min(getWidth() / (float) b.getWidth(), getHeight() / (float) b.getHeight());
                float dw = b.getWidth() * scale, dh = b.getHeight() * scale;
                dst.set((getWidth() - dw) / 2, (getHeight() - dh) / 2, (getWidth() + dw) / 2, (getHeight() + dh) / 2);
                canvas.drawBitmap(b, new Rect(0, 0, b.getWidth(), b.getHeight()), dst, paint);
            }
            drawn = true;
        }

        private JSONObject abs(float x, float y) {
            JSONObject j = new JSONObject();
            try {
                float nx = dst.width() > 0 ? (x - dst.left) / dst.width() : 0.5f;
                float ny = dst.height() > 0 ? (y - dst.top) / dst.height() : 0.5f;
                j.put("e", "abs").put("x", Math.max(0, Math.min(1, nx))).put("y", Math.max(0, Math.min(1, ny)));
            } catch (JSONException ignored) {
            }
            return j;
        }

        private void button(String action, String b) {
            JSONObject j = new JSONObject();
            try {
                j.put("e", "button").put("b", b).put("a", action);
            } catch (JSONException ignored) {
            }
            send(j);
        }

        @Override
        public boolean onTouchEvent(MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downX = e.getX();
                    downY = e.getY();
                    downAt = SystemClock.uptimeMillis();
                    dragging = scrolling = pressed = false;
                    send(abs(downX, downY));
                    return true;
                case MotionEvent.ACTION_POINTER_DOWN:
                    if (e.getPointerCount() == 2) {
                        scrolling = true;
                        lastScrollY = (e.getY(0) + e.getY(1)) / 2;
                        lastScrollX = (e.getX(0) + e.getX(1)) / 2;
                        if (pressed) button("up", "left");
                        pressed = false;
                    }
                    return true;
                case MotionEvent.ACTION_MOVE:
                    if (scrolling && e.getPointerCount() >= 2) {
                        float y = (e.getY(0) + e.getY(1)) / 2, x = (e.getX(0) + e.getX(1)) / 2;
                        float dy = (lastScrollY - y) / 40f, dx = (lastScrollX - x) / 40f;
                        if (Math.abs(dy) >= 0.5f || Math.abs(dx) >= 0.5f) {
                            JSONObject j = new JSONObject();
                            try {
                                j.put("e", "scroll").put("dx", dx).put("dy", dy);
                            } catch (JSONException ignored) {
                            }
                            send(j);
                            lastScrollY = y;
                            lastScrollX = x;
                        }
                        return true;
                    }
                    if (!dragging && Math.hypot(e.getX() - downX, e.getY() - downY) > 24) {
                        dragging = true;
                        if (!scrolling) {
                            button("down", "left");
                            pressed = true;
                        }
                    }
                    if (dragging && !scrolling) send(abs(e.getX(), e.getY()));
                    return true;
                case MotionEvent.ACTION_UP:
                    if (scrolling) {
                        scrolling = false;
                    } else if (pressed) {
                        send(abs(e.getX(), e.getY()));
                        button("up", "left");
                    } else if (!dragging) {
                        boolean longPress = SystemClock.uptimeMillis() - downAt > 550;
                        button("click", longPress ? "right" : "left");
                    }
                    pressed = dragging = false;
                    return true;
                default:
                    return true;
            }
        }
    }

    // ------------------------------------------------------------ starting --

    /** The computer asked for Screen Extension. */
    static void ask(Context c, JSONObject m) {
        Intent open = new Intent(c, ExtensionActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(EXTRA_W, m.optInt("width", 0)).putExtra(EXTRA_H, m.optInt("height", 0))
                .putExtra(EXTRA_FPS, m.optInt("fps", 30)).putExtra(EXTRA_PORTRAIT, m.optBoolean("portrait"));
        if (PhoneControlService.enabled() && Prefs.controlWanted(c)) {
            try {
                c.startActivity(open);
                return;
            } catch (RuntimeException ignored) {
            }
        }
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(ASK_CHANNEL) == null) {
            nm.createNotificationChannel(new NotificationChannel(ASK_CHANNEL, "Computer asks for a second screen",
                    NotificationManager.IMPORTANCE_HIGH));
        }
        nm.notify(ASK_ID, new Notification.Builder(c, ASK_CHANNEL)
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle("Use this phone as a second screen for " + Prefs.deviceName(c) + "?")
                .setContentText("Tap to extend the desktop onto this phone")
                .setContentIntent(PendingIntent.getActivity(c, 4, open,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
                .setAutoCancel(true)
                .setTimeoutAfter(60_000)
                .build());
    }
}
