package com.notifybridge;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.graphics.Point;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Display;
import android.view.Surface;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;

/**
 * The phone's screen on the computer: Android's screen capture (MediaProjection)
 * into the hardware H.264 encoder, streamed to the computer's transfer server
 * (POST /mirror, same Wi-Fi or Wi-Fi Direct when there isn't one), where
 * desktop/phone_screen.py shows it in a window.
 *
 * After the HTTP request and the computer's "200", the body is packets of
 * [4-byte length][1-byte kind][payload]:
 *   kind 0  JSON {"w","h","control"}: picture size (again after a rotation)
 *   kind 1  H.264 parameter sets (Annex B)
 *   kind 2  one H.264 frame (Annex B)
 *   kind 3  keep-alive, no payload
 * Clicks and keys from the computer come back over Bluetooth to
 * {@link PhoneControlService}. Closing the window on the computer ends it.
 */
public final class MirrorService extends Service {

    static final String EXTRA_CODE = "code", EXTRA_DATA = "data";
    private static final String ACTION_STOP = "com.notifybridge.MIRROR_STOP";
    private static final String CHANNEL = "mirror", ASK_CHANNEL = "mirror_ask";
    private static final int NOTE_ID = 7301, ASK_ID = 7302;
    private static final String TAG = "PhoneLinkMirror";
    private static final int MAX_LONG_SIDE = 2400;  // full resolution if the encoder can (most stop at 1920)
    private static final int BITRATE = 16_000_000;

    private static volatile MirrorService instance;

    static boolean running() { return instance != null; }

    private final Handler main = new Handler(Looper.getMainLooper());
    private MediaProjection projection;
    private VirtualDisplay display;
    private volatile boolean stopped;
    private volatile Socket socket;
    private Thread worker;

    @Override
    public IBinder onBind(Intent intent) { return null; }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!Prefs.screenSharing(this)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (instance != null || intent == null) return START_NOT_STICKY;
        // Android 14+: the foreground service must be up before the projection is taken
        Notification n = notification("Starting…");
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTE_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
        } else {
            startForeground(NOTE_ID, n);
        }
        MediaProjectionManager mpm = getSystemService(MediaProjectionManager.class);
        Intent data = Build.VERSION.SDK_INT >= 33
                ? intent.getParcelableExtra(EXTRA_DATA, Intent.class) : intent.getParcelableExtra(EXTRA_DATA);
        try {
            projection = mpm.getMediaProjection(intent.getIntExtra(EXTRA_CODE, 0), data);
        } catch (RuntimeException e) {
            projection = null;
        }
        if (projection == null) {
            stopSelf();
            return START_NOT_STICKY;
        }
        projection.registerCallback(new MediaProjection.Callback() {
            @Override public void onStop() { main.post(MirrorService.this::stopSelf); }

        }, main);
        instance = this;
        NotificationManager nm0 = getSystemService(NotificationManager.class);
        if (nm0 != null) nm0.cancel(ASK_ID);
        worker = new Thread(this::run, "mirror");
        worker.start();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        stopped = true;
        instance = null;
        closeSocket();
        if (worker != null) worker.interrupt();
        if (display != null) display.release();
        if (projection != null) projection.stop();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    // ------------------------------------------------------------ stream --

    private void run() {
        String pc = Prefs.deviceName(this);
        try {
            RemoteControl rc = RemoteControl.get(this);
            String token = null;
            for (int i = 0; i < 10 && token == null && !stopped; i++) {
                if (!rc.connected()) BluetoothSender.get(this).connectNow();
                token = rc.allowScreen();
                if (token == null) SystemClock.sleep(1000);
            }
            if (token == null) {
                fail("Couldn't reach " + pc + " over Bluetooth");
                return;
            }
            update("Finding " + pc + "…");
            FileTransfer.Peer peer = FastLink.get(this).reachComputer("mirror", () -> !stopped);
            if (stopped) return;
            if (peer == null) {
                String why = FastLink.get(this).reachError();
                fail(why != null ? why : "Couldn't reach " + pc + " over Wi-Fi or Wi-Fi Direct");
                return;
            }
            stream(peer, token);
        } catch (IOException e) {
            if (!stopped) Log.i(TAG, "stream ended: " + e);
        } catch (RuntimeException e) {
            Log.e(TAG, "mirror failed", e);
            if (!stopped) fail("Screen sharing stopped: " + e.getMessage());
            return;
        }
        main.post(this::stopSelf);
    }

    private void stream(FileTransfer.Peer peer, String token) throws IOException {
        Socket s = new Socket();
        socket = s;
        s.connect(new InetSocketAddress(peer.ip, peer.port), 5000);
        s.setTcpNoDelay(true);
        s.setSendBufferSize(256 * 1024);
        OutputStream raw = s.getOutputStream();
        String req = "POST " + FileTransfer.API + "/mirror?token=" + token + " HTTP/1.1\r\n"
                + "Host: " + peer.ip + ":" + peer.port + "\r\n"
                + "Content-Type: application/x-notifybridge-h264\r\n"
                + "Connection: close\r\n\r\n";
        raw.write(req.getBytes(StandardCharsets.US_ASCII));
        raw.flush();
        s.setSoTimeout(10_000);
        String status = readHead(s.getInputStream());
        if (!status.contains(" 200")) {
            fail(status.contains(" 403") ? "The computer didn't accept the request"
                    : "The computer can't show the phone screen (" + status.trim() + ")");
            return;
        }
        s.setSoTimeout(0);
        // the computer closes the connection when its window is closed: notice that
        Thread watch = new Thread(() -> {
            try {
                InputStream in = s.getInputStream();
                while (in.read() >= 0) { /* nothing is sent this way */ }
            } catch (IOException ignored) {
            }
            if (!stopped) main.post(this::stopSelf);
        }, "mirror-watch");
        watch.start();
        update("Showing this screen on " + Prefs.deviceName(this));
        DataOutputStream out = new DataOutputStream(new BufferedOutputStream(raw, 256 * 1024));
        while (!stopped) encode(out);
    }

    /** One encoder for the current screen size; returns when the size changes (or on stop). */
    private void encode(DataOutputStream out) throws IOException {
        MediaCodec codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        MediaCodecInfo.VideoCapabilities caps = codec.getCodecInfo()
                .getCapabilitiesForType(MediaFormat.MIMETYPE_VIDEO_AVC).getVideoCapabilities();
        Point size = pictureSize(caps);
        int w = size.x, h = size.y;
        Log.i(TAG, "encoding " + w + "x" + h + " with " + codec.getName());
        MediaFormat f = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, w, h);
        f.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        f.setInteger(MediaFormat.KEY_BIT_RATE, caps.getBitrateRange().clamp(BITRATE));
        f.setInteger(MediaFormat.KEY_FRAME_RATE, 60);
        f.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
        f.setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 100_000); // a still screen keeps updating
        if (Build.VERSION.SDK_INT >= 29) f.setInteger(MediaFormat.KEY_PREPEND_HEADER_TO_SYNC_FRAMES, 1);
        f.setInteger(MediaFormat.KEY_PRIORITY, 0);                       // real time
        if (Build.VERSION.SDK_INT >= 29) f.setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0);
        if (Build.VERSION.SDK_INT >= 30) f.setInteger(MediaFormat.KEY_LOW_LATENCY, 1);
        Surface input = null;
        try {
            codec.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            input = codec.createInputSurface();
            codec.start();
            int dpi = getResources().getDisplayMetrics().densityDpi;
            if (display == null) {
                display = projection.createVirtualDisplay("PhoneLink", w, h, dpi,
                        DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, input, null, null);
            } else {
                display.resize(w, h, dpi);
                display.setSurface(input);
            }
            JSONObject info = new JSONObject();
            try {
                info.put("w", w).put("h", h).put("control",
                        PhoneControlService.enabled() && Prefs.controlWanted(this));
            } catch (JSONException ignored) {
            }
            packet(out, 0, info.toString().getBytes(StandardCharsets.UTF_8), 0, -1);
            MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
            long lastSent = SystemClock.elapsedRealtime(), sizeCheck = lastSent;
            byte[] buf = new byte[256 * 1024];
            while (!stopped) {
                long now = SystemClock.elapsedRealtime();
                if (now - sizeCheck > 300) {   // turned sideways: start again at the new size
                    sizeCheck = now;
                    if (!pictureSize(caps).equals(size)) break;
                }
                int i = codec.dequeueOutputBuffer(bi, 100_000);
                if (i < 0) {
                    if (SystemClock.elapsedRealtime() - lastSent > 1000) {
                        packet(out, 3, buf, 0, 0);
                        lastSent = SystemClock.elapsedRealtime();
                    }
                    continue;
                }
                ByteBuffer bb = codec.getOutputBuffer(i);
                if (bb != null && bi.size > 0) {
                    if (buf.length < bi.size) buf = new byte[bi.size + 64 * 1024];
                    bb.position(bi.offset);
                    bb.get(buf, 0, bi.size);
                    int kind = (bi.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0 ? 1 : 2;
                    packet(out, kind, buf, 0, bi.size);
                    lastSent = SystemClock.elapsedRealtime();
                }
                codec.releaseOutputBuffer(i, false);
            }
        } finally {
            if (display != null) display.setSurface(null); // a new encoder's surface comes next
            try {
                codec.stop();
            } catch (IllegalStateException ignored) {
            }
            codec.release();
            if (input != null) input.release();
        }
    }

    private static void packet(DataOutputStream out, int kind, byte[] b, int off, int len) throws IOException {
        if (len < 0) len = b.length;
        out.writeInt(len);
        out.writeByte(kind);
        if (len > 0) out.write(b, off, len);
        out.flush();
    }

    /**
     * The screen as it is now (turned or not), as large as the encoder takes:
     * full size if it can, else scaled down (this phone's stops at 1920 on the long side).
     */
    private Point pictureSize(MediaCodecInfo.VideoCapabilities caps) {
        Display d = getSystemService(DisplayManager.class).getDisplay(Display.DEFAULT_DISPLAY);
        DisplayMetrics m = new DisplayMetrics();
        d.getRealMetrics(m);
        int w = m.widthPixels, h = m.heightPixels;
        float scale = Math.min(1f, MAX_LONG_SIDE / (float) Math.max(w, h));
        for (int i = 0; i < 40; i++, scale *= 0.95f) {
            int sw = align(w * scale), sh = align(h * scale);
            if (caps.isSizeSupported(sw, sh) && caps.areSizeAndRateSupported(sw, sh, 60)) return new Point(sw, sh);
        }
        return new Point(align(w * 0.5f), align(h * 0.5f));
    }

    private static int align(float v) {
        return Math.max(16, Math.round(v / 16f) * 16);
    }

    /** The HTTP status line; the rest of the reply head is read and dropped. */
    private static String readHead(InputStream in) throws IOException {
        StringBuilder all = new StringBuilder();
        int c;
        while ((c = in.read()) >= 0) {
            all.append((char) c);
            if (all.length() >= 4 && all.substring(all.length() - 4).equals("\r\n\r\n")) break;
            if (all.length() > 8192) break;
        }
        int nl = all.indexOf("\r\n");
        return nl > 0 ? all.substring(0, nl) : all.toString();
    }

    private void closeSocket() {
        Socket s = socket;
        if (s != null) {
            try {
                s.close();
            } catch (IOException ignored) {
            }
        }
    }

    // ------------------------------------------------------ notification --

    private void update(String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null && !stopped) nm.notify(NOTE_ID, notification(text));
    }

    private void fail(String why) {
        Log.i(TAG, why);
        main.post(() -> {
            android.widget.Toast.makeText(this, why, android.widget.Toast.LENGTH_LONG).show();
            stopSelf();
        });
    }

    private Notification notification(String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null && nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Phone screen on computer",
                    NotificationManager.IMPORTANCE_LOW));
        }
        PendingIntent stop = PendingIntent.getService(this, 0,
                new Intent(this, MirrorService.class).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle("Phone screen on computer")
                .setContentText(text)
                .setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "Stop", stop).build())
                .build();
    }

    /** Ask Android for permission to share the screen, then start (from a screen the user is on). */
    static void start(Context c) {
        if (!Prefs.screenSharing(c)) return;
        if (running()) return;
        c.startActivity(new Intent(c, MirrorActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }

    static void disable(Context c) {
        c.stopService(new Intent(c, MirrorService.class));
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(ASK_ID);
    }

    /**
     * The computer asked for the phone screen. With control turned on (an Accessibility
     * service may open screens from the background) Android's question shows right away;
     * otherwise a notification asks, and tapping it shows the question.
     */
    static void ask(Context c) {
        if (!Prefs.screenSharing(c)) return;
        if (running()) return;
        if (PhoneControlService.enabled() && Prefs.controlWanted(c)) {
            try {
                start(c);
                return;
            } catch (RuntimeException ignored) {
                // not allowed from the background after all: ask with a notification
            }
        }
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(ASK_CHANNEL) == null) {
            nm.createNotificationChannel(new NotificationChannel(ASK_CHANNEL, "Computer asks for the phone screen",
                    NotificationManager.IMPORTANCE_HIGH));
        }
        PendingIntent open = PendingIntent.getActivity(c, 1,
                new Intent(c, MirrorActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        nm.notify(ASK_ID, new Notification.Builder(c, ASK_CHANNEL)
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle("Show this screen on " + Prefs.deviceName(c) + "?")
                .setContentText("Tap to start sharing the phone screen")
                .setContentIntent(open)
                .setAutoCancel(true)
                .setTimeoutAfter(60_000)
                .build());
    }
}
