package com.notifybridge;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The shell on the computer, for the Terminal tab of Remote PC (desktop/terminal.py).
 *
 * Bluetooth only, like the rest of remote control. We send whole lines (and
 * Ctrl-C as character 3); the computer sends plain text back, with "\r" meaning
 * "back to the start of the line" (progress bars) and "\b" one character back.
 * The text lives here, so it survives leaving the tab; when the computer
 * replays its recent output (after a reconnect) that replaces ours.
 */
final class Terminal {

    interface Listener {
        void onTerminal();
    }

    private static final int MAX_TEXT = 60_000;
    private static Terminal instance;

    static synchronized Terminal get(Context c) {
        if (instance == null) instance = new Terminal(c.getApplicationContext());
        return instance;
    }

    private final Context ctx;
    private final ExecutorService out = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final StringBuilder text = new StringBuilder();
    private volatile boolean open;
    private volatile String closedReason;
    private volatile Listener listener;

    private Terminal(Context ctx) {
        this.ctx = ctx;
    }

    void setListener(Listener l) { listener = l; }
    boolean isOpen() { return open; }
    String closedReason() { return closedReason; }

    synchronized String text() { return text.toString(); }

    /** The last line on screen (to spot a password prompt). */
    synchronized String lastLine() {
        int nl = text.lastIndexOf("\n");
        return text.substring(nl + 1);
    }

    synchronized void clear() {
        text.setLength(0);
        changed();
    }

    // ------------------------------------------------------------ sending --

    void open(int cols, int rows) {
        open = true;
        closedReason = null;
        send(new String[]{"action", "open"}, cols, rows);
    }

    void resize(int cols, int rows) {
        if (open) send(new String[]{"action", "resize"}, cols, rows);
    }

    void input(String data) {
        send(new String[]{"action", "input", "data", data}, 0, 0);
    }

    void close() {
        open = false;
        send(new String[]{"action", "close"}, 0, 0);
    }

    private void send(String[] pairs, int cols, int rows) {
        JSONObject j = new JSONObject();
        try {
            j.put("type", "terminal");
            for (int i = 0; i + 1 < pairs.length; i += 2) j.put(pairs[i], pairs[i + 1]);
            if (cols > 0) {
                j.put("cols", cols);
                j.put("rows", rows);
            }
        } catch (JSONException e) {
            return;
        }
        out.execute(() -> {
            if (!BluetoothSender.get(ctx).sendLive(j)) {
                BluetoothSender.get(ctx).connectNow();
                main.post(() -> {
                    synchronized (this) {
                        append("\n[Not connected to " + Prefs.deviceName(ctx) + "]\n");
                    }
                    changed();
                });
            }
        });
    }

    // ---------------------------------------------------------- receiving --

    void onMessage(JSONObject msg) {
        synchronized (this) {
            if ("terminal_closed".equals(msg.optString("type"))) {
                open = false;
                closedReason = msg.optString("reason", "Closed");
                append("\n[" + closedReason + "]\n");
            } else {
                if (msg.optBoolean("replay")) text.setLength(0);
                open = true;
                append(msg.optString("data"));
            }
        }
        changed();
    }

    /** Add output, acting on \r (back to the line start) and \b (one back). */
    private void append(String s) {
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\r') {
                int nl = text.lastIndexOf("\n");
                text.setLength(nl + 1);
            } else if (c == '\b') {
                int n = text.length();
                if (n > 0 && text.charAt(n - 1) != '\n') text.setLength(n - 1);
            } else {
                text.append(c);
            }
        }
        if (text.length() > MAX_TEXT) {
            int cut = text.indexOf("\n", text.length() - MAX_TEXT);
            text.delete(0, cut < 0 ? text.length() - MAX_TEXT : cut + 1);
        }
    }

    private void changed() {
        Listener l = listener;
        if (l != null) main.post(l::onTerminal);
    }
}
