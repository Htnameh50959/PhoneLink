package com.notifybridge;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.SystemClock;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayDeque;

/**
 * Watching the computer's screen: GET /screen on its transfer server (same
 * Wi-Fi, or Wi-Fi Direct when there isn't one), reading frames of
 * [4-byte length][8-byte send time][JPEG] until stopped. Reconnects by itself.
 *
 * Only the newest picture matters: if the last one hasn't been drawn yet, the
 * next is read but not decoded, so the view never falls behind.
 */
final class ScreenStream {

    /** How the picture is sent. */
    enum Quality {
        /** The computer's full resolution (width 0 = native), JPEG 92, full colour (4:4:4): sharp text. */
        VERY_HIGH(0, 92, 30, true, "HD"),
        /** Smaller frames for a busy or distant Wi-Fi: smoother, a little softer. */
        FAST(1280, 72, 30, false, "Fast");

        final int width, jpeg, fps;
        final boolean fullColour;
        final String label;

        Quality(int width, int jpeg, int fps, boolean fullColour, String label) {
            this.width = width;
            this.jpeg = jpeg;
            this.fps = fps;
            this.fullColour = fullColour;
            this.label = label;
        }

        static Quality named(String name) {
            for (Quality q : values()) if (q.name().equals(name)) return q;
            return VERY_HIGH;
        }
    }

    interface Listener {
        /** A new picture (on the stream thread). Return false if the last one hasn't been drawn. */
        boolean ready();

        void onFrame(Bitmap b);

        void onState(String text);
    }

    private final Context ctx;
    private final Listener listener;
    private volatile boolean running;
    private volatile int generation; // each start gets its own thread; an old one notices and ends
    private volatile Quality quality = Quality.VERY_HIGH;
    private volatile String extraQuery = "";   // e.g. a virtual monitor for Screen Extension

    /** Extra request parameters (already URL-encoded), sent with the next connection. */
    void setExtraQuery(String q) { extraQuery = q == null ? "" : q; }
    private volatile HttpURLConnection conn;
    private Thread thread;

    // stats for the overlay
    private final ArrayDeque<long[]> window = new ArrayDeque<>(); // [arrivedAt, bytes]
    private volatile int fps;
    private volatile double mbit;
    private volatile long lagMs = -1;
    private long bestOffset = Long.MAX_VALUE, bestOffsetAt;

    ScreenStream(Context ctx, Listener listener) {
        this.ctx = ctx.getApplicationContext();
        this.listener = listener;
    }

    synchronized void start(Quality q) {
        quality = q;
        if (running) return;
        running = true;
        int gen = ++generation;
        thread = new Thread(() -> loop(gen), "screen-stream");
        thread.start();
    }

    private boolean live(int gen) {
        return running && gen == generation;
    }

    synchronized void stop() {
        running = false;
        dropConnection();
    }


    boolean running() { return running; }

    String stats() {
        if (fps == 0 && lagMs < 0) return null;
        String s = fps + " fps · " + String.format(java.util.Locale.US, "%.1f", mbit) + " Mbit/s";
        if (lagMs >= 0) s += " · lag " + (lagMs < 40 ? "low" : "+" + lagMs + " ms");
        return s;
    }

    private void dropConnection() {
        HttpURLConnection c = conn;
        if (c != null) new Thread(c::disconnect).start();
    }

    private void loop(int gen) {
        String pc = Prefs.deviceName(ctx);
        while (live(gen)) {
            RemoteControl rc = RemoteControl.get(ctx);
            if (!rc.connected()) {
                listener.onState("Connecting to " + pc + "…");
                RemoteLink.get(ctx).want();
                BluetoothSender.get(ctx).connectNow();
                pause(gen, 2000);
                continue;
            }
            String token = rc.allowScreen();
            if (token == null) {
                pause(gen, 1500);
                continue;
            }
            boolean away = RemoteLink.get(ctx).overInternet();
            listener.onState(away ? "Reaching " + pc + " over the internet…" : "Finding " + pc + " on Wi-Fi…");
            FileTransfer.Peer peer = FastLink.get(ctx).reachComputer(() -> live(gen));
            if (!live(gen)) break;
            if (peer == null) {
                String why = FastLink.get(ctx).reachError();
                listener.onState((why != null ? why : "Couldn't reach " + pc + " over Wi-Fi") + ". Trying again…");
                pause(gen, 4000);
                continue;
            }
            listener.onState("Starting the picture…");
            watch(gen, peer, token, quality, away);
            fps = 0;
            lagMs = -1;
            if (live(gen)) pause(gen, 800);
        }
        if (gen == generation) listener.onState(null);
    }

    private void watch(int gen, FileTransfer.Peer peer, String token, Quality q, boolean away) {
        HttpURLConnection c = null;
        try {
            // Over the internet this is only the start: the computer raises or lowers the quality
            // as the connection allows (desktop/screen_quality.py). 960 means Fast, a lower limit.
            String size = away ? (q == Quality.FAST ? "&w=960&q=45&fps=8" : "&w=1280&q=55&fps=8")
                    : "&w=" + q.width + "&q=" + q.jpeg + "&fps=" + q.fps + (q.fullColour ? "&chroma=444" : "");
            c = (HttpURLConnection) new URL(peer.base() + "/screen?token=" + token + size
                    + extraQuery).openConnection();
            c.setConnectTimeout(4000);
            c.setReadTimeout(away ? 20_000 : 8000);
            c.setUseCaches(false);
            conn = c;
            if (!live(gen)) return;
            int code = c.getResponseCode();
            if (code != 200) {
                // The computer says why (privacy mode, screen viewing off…): show that.
                String why = errorMessage(c);
                listener.onState(why != null ? why
                        : code == 403 ? "The computer didn't accept the request. Retrying…"
                        : "The computer can't share its screen (" + code + ")");
                pause(gen, why != null ? 5000 : 3000);
                return;
            }
            listener.onState(null);
            bestOffset = Long.MAX_VALUE;
            synchronized (window) {
                window.clear();
            }
            DataInputStream in = new DataInputStream(new BufferedInputStream(c.getInputStream(), 256 * 1024));
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inPreferredConfig = Bitmap.Config.ARGB_8888; // full colour: no banding
            while (live(gen) && q == quality) {
                int len = in.readInt();
                long sentAt = in.readLong();
                long now = System.currentTimeMillis();
                track(now, sentAt, len);
                if (len <= 0) continue;
                if (len > 16 << 20) throw new IOException("bad frame");
                byte[] jpeg = new byte[len];
                in.readFully(jpeg);
                if (!listener.ready()) continue; // still drawing the last one: skip this
                Bitmap b = BitmapFactory.decodeByteArray(jpeg, 0, len, opts);
                if (b != null) listener.onFrame(b);
            }
        } catch (IOException e) {
            if (live(gen)) listener.onState("Connection dropped. Reconnecting…");
        } finally {
            if (c != null) c.disconnect();
            conn = null;
        }
    }

    /**
     * Frames per second, bandwidth, and lag: how much later than usual this
     * frame arrived. The phone's and computer's clocks differ, so the quickest
     * arrival in the last 20 s counts as "no lag".
     */
    private void track(long now, long sentAt, int len) {
        long offset = now - sentAt;
        long t = SystemClock.elapsedRealtime();
        if (offset < bestOffset || t - bestOffsetAt > 20_000) {
            bestOffset = offset;
            bestOffsetAt = t;
        }
        lagMs = Math.max(0, offset - bestOffset);
        synchronized (window) {
            if (len > 0) window.addLast(new long[]{t, len});
            while (!window.isEmpty() && t - window.peekFirst()[0] > 1000) window.pollFirst();
            long bytes = 0;
            for (long[] w : window) bytes += w[1];
            fps = window.size();
            mbit = bytes * 8 / 1e6;
        }
    }

    /** The "message" of the computer's JSON error reply, or null. */
    private static String errorMessage(HttpURLConnection c) {
        try (java.io.InputStream err = c.getErrorStream()) {
            if (err == null) return null;
            byte[] buf = new byte[4096];
            int n, total = 0;
            while (total < buf.length && (n = err.read(buf, total, buf.length - total)) > 0) total += n;
            String m = new org.json.JSONObject(new String(buf, 0, total, java.nio.charset.StandardCharsets.UTF_8))
                    .optString("message", "");
            return m.isEmpty() ? null : m;
        } catch (IOException | org.json.JSONException e) {
            return null;
        }
    }

    private void pause(int gen, long ms) {
        long end = SystemClock.elapsedRealtime() + ms;
        while (live(gen) && SystemClock.elapsedRealtime() < end) SystemClock.sleep(100);
    }
}
