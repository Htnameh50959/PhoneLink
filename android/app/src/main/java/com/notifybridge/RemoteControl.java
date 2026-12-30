package com.notifybridge;

import android.content.Context;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Controlling the computer from the phone (desktop/remote.py on the other end).
 *
 * Everything goes over the Bluetooth link as it happens ("input" for pointer
 * and keys, "remote" for media, volume, power and the rest), on one sending
 * thread so the order holds. Only the screen picture uses Wi-Fi. Pointer moves and scrolling are merged while the
 * previous one is still going out, so a slow link never builds a backlog.
 */
final class RemoteControl {

    private static RemoteControl instance;

    static synchronized RemoteControl get(Context c) {
        if (instance == null) instance = new RemoteControl(c.getApplicationContext());
        return instance;
    }

    private final Context ctx;
    private final ExecutorService out = Executors.newSingleThreadExecutor();
    private final Object pending = new Object();
    /** At most one movement per this long: faster, and they pile up in the phone's Bluetooth. */
    private static final long PACE_MS = 14;
    private long movedAt;       // only on the sending thread
    private float moveX, moveY, scrollX, scrollY, windowX, windowY;
    private boolean moveQueued, scrollQueued, absQueued, windowQueued;
    private float absX, absY;
    /** Ctrl / Alt / Shift / Super held for the next key, from the key row. */
    final Set<String> sticky = new LinkedHashSet<>();

    private volatile JSONObject status;
    private volatile long statusAt;
    private volatile long lastFailAt;
    private volatile int statusVersion;

    private RemoteControl(Context ctx) {
        this.ctx = ctx;
    }

    // ------------------------------------------------------------- state --

    boolean connected() {
        return BluetoothSender.get(ctx).state() == BluetoothSender.State.CONNECTED;
    }

    /** Something didn't go out in the last few seconds (not connected). */
    boolean recentlyFailed() {
        return SystemClock.elapsedRealtime() - lastFailAt < 4000;
    }

    JSONObject status() { return status; }
    long statusAge() { return status == null ? Long.MAX_VALUE : SystemClock.elapsedRealtime() - statusAt; }
    int statusVersion() { return statusVersion; }

    void onStatus(JSONObject s) {
        status = s;
        statusAt = SystemClock.elapsedRealtime();
        statusVersion++;
    }

    List<String> commands() {
        List<String> list = new ArrayList<>();
        JSONObject s = status;
        JSONArray a = s == null ? null : s.optJSONArray("commands");
        if (a != null) for (int i = 0; i < a.length(); i++) list.add(a.optString(i));
        return list;
    }

    /** The touchpad gestures the computer has an action for; empty without Laptop Gestures there. */
    Set<String> gestures() {
        Set<String> ids = new HashSet<>();
        JSONObject s = status;
        JSONArray a = s == null ? null : s.optJSONArray("gestures");
        if (a != null) for (int i = 0; i < a.length(); i++) ids.add(a.optString(i));
        return ids;
    }

    /** Wait for the next movement's turn; what comes meanwhile is added to it. */
    private void pace() {
        long wait = movedAt + PACE_MS - SystemClock.uptimeMillis();
        if (wait > 0) SystemClock.sleep(wait);
        movedAt = SystemClock.uptimeMillis();
    }

    // ----------------------------------------------------------- gestures --

    /** A touchpad gesture (TouchGestures); the computer's settings say what it does. */
    void gesture(String id, String detail) {
        J j = input("gesture").put2("id", id);
        if (detail != null) j.put2("detail", detail);
        out.execute(() -> live(j));
    }

    /** Ctrl + wheel on the computer: positive zooms in. */
    void zoom(int steps) {
        out.execute(() -> live(input("zoom").put2("steps", Integer.valueOf(steps))));
    }

    /** Take hold of the window in front ("begin"), or let go ("end"). */
    void window(String phase) {
        out.execute(() -> live(input("window").put2("a", phase)));
    }

    void moveWindow(float dx, float dy) {
        synchronized (pending) {
            windowX += dx;
            windowY += dy;
            if (windowQueued) return;
            windowQueued = true;
        }
        out.execute(() -> {
            pace();
            float x, y;
            synchronized (pending) {
                x = windowX;
                y = windowY;
                windowX = windowY = 0;
                windowQueued = false;
            }
            if (x != 0 || y != 0) live(input("window").put2("a", "move").put2("dx", round(x)).put2("dy", round(y)));
        });
    }

    // ------------------------------------------------------------ pointer --

    void move(float dx, float dy) {
        synchronized (pending) {
            moveX += dx;
            moveY += dy;
            if (moveQueued) return;
            moveQueued = true;
        }
        out.execute(() -> {
            pace();
            float x, y;
            synchronized (pending) {
                x = moveX;
                y = moveY;
                moveX = moveY = 0;
                moveQueued = false;
            }
            if (x != 0 || y != 0) live(input("move").put2("dx", round(x)).put2("dy", round(y)));
        });
    }

    /** Point at a spot on the screen: x and y from 0 to 1. */
    void moveTo(float x, float y) {
        synchronized (pending) {
            absX = x;
            absY = y;
            if (absQueued) return;
            absQueued = true;
        }
        out.execute(() -> {
            pace();
            float ax, ay;
            synchronized (pending) {
                ax = absX;
                ay = absY;
                absQueued = false;
            }
            live(input("abs").put2("x", ax).put2("y", ay));
        });
    }

    void scroll(float dx, float dy) {
        synchronized (pending) {
            scrollX += dx;
            scrollY += dy;
            if (scrollQueued) return;
            scrollQueued = true;
        }
        out.execute(() -> {
            pace();
            float x, y;
            synchronized (pending) {
                x = scrollX;
                y = scrollY;
                scrollX = scrollY = 0;
                scrollQueued = false;
            }
            if (x != 0 || y != 0) live(input("scroll").put2("dx", round(x)).put2("dy", round(y)));
        });
    }

    void scrollEnd() {
        out.execute(() -> live(input("scroll").put2("dx", 0).put2("dy", 0).put2("end", true)));
    }

    /** button: left, right or middle; action: click, double, down or up. */
    void button(String button, String action) {
        out.execute(() -> live(input("button").put2("b", button).put2("a", action)));
    }

    // ----------------------------------------------------------- keyboard --

    /** A named key (Return, Tab, Left, F5…) or one character, with any held modifiers. */
    void key(String name, String... mods) {
        JSONArray m = new JSONArray();
        for (String s : mods) m.put(s);
        synchronized (sticky) {
            for (String s : sticky) m.put(s);
            sticky.clear();
        }
        out.execute(() -> live(input("key").put2("key", name).put2("mods", m)));
    }

    /** Typed text. With Ctrl/Alt held from the key row, a single letter becomes a shortcut. */
    void text(String text) {
        if (text == null || text.isEmpty()) return;
        boolean shortcut;
        synchronized (sticky) {
            shortcut = !sticky.isEmpty() && text.length() == 1;
        }
        if (shortcut) {
            key(text.toLowerCase(java.util.Locale.ROOT));
            return;
        }
        out.execute(() -> live(input("text").put2("text", text)));
    }

    void toggleSticky(String mod) {
        synchronized (sticky) {
            if (!sticky.remove(mod)) sticky.add(mod);
        }
    }

    void clearSticky() {
        synchronized (sticky) {
            sticky.clear();
        }
    }

    boolean isSticky(String mod) {
        synchronized (sticky) {
            return sticky.contains(mod);
        }
    }

    // ----------------------------------------------------------- commands --

    void command(String cmd, String action) {
        command(cmd, action, null, null);
    }

    void command(String cmd, String action, String key, Object value) {
        J j = new J().put2("type", "remote").put2("cmd", cmd);
        if (action != null) j.put2("action", action);
        if (key != null) j.put2(key, value);
        out.execute(() -> live(j));
    }

    void runCommand(int index, String name) {
        J j = new J().put2("type", "remote").put2("cmd", "run").put2("index", Integer.valueOf(index)).put2("name", name);
        out.execute(() -> live(j));
    }

    void requestStatus() {
        out.execute(() -> live(new J().put2("type", "remote").put2("cmd", "status")));
    }

    /** Remote PC was closed: the computer ends the session now instead of minutes later. */
    void leave() {
        // After anything still on its way. Not live(): nothing to reconnect for.
        out.execute(() -> BluetoothSender.get(ctx).sendLive(new J().put2("type", "remote").put2("cmd", "leave")));
    }

    /** A fresh one-time token for watching the screen, sent over the control link; null if not connected. */
    String allowScreen() {
        String token = FileTransfer.randomHex(32);
        J j = new J().put2("type", "remote").put2("cmd", "screen").put2("token", token);
        return BluetoothSender.get(ctx).sendLive(j) ? token : null;
    }

    // --------------------------------------------------------- keep awake --

    private static final long AWAKE_EVERY_MS = 400;
    private final android.os.Handler awake = new android.os.Handler(android.os.Looper.getMainLooper());
    private final Runnable awakeTick = new Runnable() {
        @Override public void run() {
            RemoteLink.get(ctx).want();
            if (BluetoothSender.get(ctx).state() == BluetoothSender.State.CONNECTED) {
                out.execute(() -> BluetoothSender.get(ctx).sendKeepAwake());
            }
            awake.postDelayed(this, AWAKE_EVERY_MS);
        }
    };

    /** Remote PC is on screen: keep the Bluetooth link awake so clicks and keys go at once. */
    void keepAwake(boolean on) {
        awake.removeCallbacks(awakeTick);
        if (on) awake.post(awakeTick);
    }

    // ------------------------------------------------------------ helpers --

    private void live(JSONObject j) {
        if (!BluetoothSender.get(ctx).sendLive(j)) {
            lastFailAt = SystemClock.elapsedRealtime();
            BluetoothSender.get(ctx).connectNow();
        }
    }

    private static J input(String e) {
        return new J().put2("type", "input").put2("e", e);
    }

    private static double round(float v) {
        return Math.round(v * 100) / 100.0;
    }

    /** JSONObject with a put that doesn't throw (the keys are ours, never null). */
    private static final class J extends JSONObject {
        J put2(String k, Object v) {
            try {
                put(k, v);
            } catch (JSONException ignored) {
            }
            return this;
        }

        J put2(String k, double v) {
            try {
                put(k, v);
            } catch (JSONException ignored) {
            }
            return this;
        }
    }
}
