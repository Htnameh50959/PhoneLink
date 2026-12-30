package com.notifybridge;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;
import android.widget.Toast;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

/**
 * The computer's sound on this phone: GET /sound on its transfer server (same Wi-Fi, or Wi-Fi
 * Direct) gives 16-bit stereo samples as they play there. What arrives late is skipped, so the
 * sound never falls behind. The computer ends the stream when its headphones come or go; asking
 * again gets the new ones.
 */
public final class SoundService extends Service {

    private static final String ACTION_STOP = "com.notifybridge.SOUND_STOP";
    private static final String CHANNEL = "pc_sound", TAG = "PhoneLinkSound";
    private static final int NOTE_ID = 7503;

    private static volatile SoundService instance;
    private static volatile String state = "";

    static boolean running() { return instance != null; }

    /** What it's doing, for the Media page. */
    static String state() { return state; }

    /** Only while the app is on screen: Android doesn't let it start otherwise. */
    static void start(Context c) {
        c.startForegroundService(new Intent(c, SoundService.class));
    }

    static void stop(Context c) {
        c.stopService(new Intent(c, SoundService.class));
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean stopped;
    private volatile Socket socket;
    private volatile float loudness = 1f;
    private volatile AudioTrack track;
    private AudioFocusRequest focus;
    private WifiManager.WifiLock wifi;
    private PowerManager.WakeLock awake;

    /** Headphones pulled out: don't go on through the phone's own speaker. */
    private final BroadcastReceiver unplugged = new BroadcastReceiver() {
        @Override public void onReceive(Context c, Intent i) { stopSelf(); }
    };

    @Override
    public IBinder onBind(Intent intent) { return null; }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        state = "Connecting…";
        Notification n = notification(state);
        if (Build.VERSION.SDK_INT >= 29) startForeground(NOTE_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        else startForeground(NOTE_ID, n);
        if (instance != null) return START_NOT_STICKY;
        instance = this;
        registerReceiver(unplugged, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
        if (!takeFocus()) {
            fail("Another app is using the sound, such as a call");
            return START_NOT_STICKY;
        }
        PowerManager pm = getSystemService(PowerManager.class);
        awake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "PhoneLink:sound");
        awake.acquire(12 * 3600_000L);
        WifiManager wm = getApplicationContext().getSystemService(WifiManager.class);
        if (wm != null) {
            wifi = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "PhoneLink:sound");
            wifi.acquire();
        }
        new Thread(this::run, "pc-sound").start();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        stopped = true;
        if (instance == this) {
            instance = null;
            state = "";
            unregisterReceiver(unplugged);
        }
        close(socket);
        if (focus != null) getSystemService(AudioManager.class).abandonAudioFocusRequest(focus);
        if (wifi != null && wifi.isHeld()) wifi.release();
        if (awake != null && awake.isHeld()) awake.release();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    private static final AudioAttributes MEDIA = new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build();

    private boolean takeFocus() {
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN).setAudioAttributes(MEDIA)
                .setOnAudioFocusChangeListener(change -> {
                    if (change == AudioManager.AUDIOFOCUS_LOSS) stopSelf();     // another player took over
                    else loud(change == AudioManager.AUDIOFOCUS_GAIN ? 1f
                            : change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK ? 0.25f : 0f);
                }, main).build();
        return getSystemService(AudioManager.class).requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
    }

    private void loud(float v) {
        loudness = v;
        AudioTrack t = track;
        if (t == null) return;
        try {
            t.setVolume(v);
        } catch (IllegalStateException ignored) {   // just released
        }
    }

    // ----------------------------------------------------------- the stream --

    private void run() {
        String pc = Prefs.deviceName(this);
        long since = SystemClock.elapsedRealtime();     // without sound
        int refused = 0, cutShort = 0;
        String why = null;
        while (!stopped) {
            if (SystemClock.elapsedRealtime() - since > 40_000) {
                fail(why != null ? why : "Couldn't reach " + pc);
                return;
            }
            try {
                RemoteControl rc = RemoteControl.get(this);
                if (RemoteLink.get(this).overInternet()) {
                    fail("The computer's sound needs the same Wi-Fi. It doesn't go over the internet");
                    return;
                }
                String token = rc.connected() ? rc.allowScreen() : null;
                if (token == null) {
                    say("Connecting to " + pc + "…");
                    RemoteLink.get(this).want();
                    BluetoothSender.get(this).connectNow();
                    pause(1500);
                    continue;
                }
                FileTransfer.Peer peer = FastLink.get(this).reachComputer("screen", () -> !stopped);
                if (stopped) return;
                if (peer == null) {
                    String error = FastLink.get(this).reachError();
                    why = error != null ? error : "Couldn't reach " + pc + " over Wi-Fi";
                    say(why + ". Trying again…");
                    pause(3000);
                    continue;
                }
                long began = SystemClock.elapsedRealtime();
                String no = listen(peer, token, pc);
                if (stopped) return;
                if (no != null) {
                    why = no;
                    say(no);
                    if (++refused >= 3) {
                        fail(no);
                        return;
                    }
                    pause(1500);
                    continue;
                }
                refused = 0;
                since = SystemClock.elapsedRealtime();
                // Ended at once again and again: another phone is listening and we'd take turns.
                cutShort = since - began < 5000 ? cutShort + 1 : 0;
                if (cutShort >= 5) {
                    fail("The sound keeps stopping. Is another phone listening?");
                    return;
                }
            } catch (IOException e) {
                Log.i(TAG, "sound: " + e);
                if (stopped) return;
                why = "Lost " + pc + " on Wi-Fi";
                if (playedAt > since) since = playedAt;
            } catch (RuntimeException e) {
                Log.e(TAG, "sound failed", e);
                fail("The sound can't be played: " + e.getMessage());
                return;
            }
            say("Connecting again…");
            pause(400);
        }
    }

    private volatile long playedAt;

    /** Plays until the computer ends it. Returns why not, when the computer refuses. */
    private String listen(FileTransfer.Peer peer, String token, String pc) throws IOException {
        Socket s = new Socket();
        socket = s;
        AudioTrack t = null;
        try {
            if (stopped) return null;
            s.connect(new InetSocketAddress(peer.ip, peer.port), 5000);
            s.setTcpNoDelay(true);
            s.setSoTimeout(6000);
            s.getOutputStream().write(("GET " + FileTransfer.API + "/sound?token=" + token + " HTTP/1.1\r\n"
                    + "Host: " + peer.ip + ":" + peer.port + "\r\nConnection: close\r\n\r\n")
                    .getBytes(StandardCharsets.US_ASCII));
            InputStream in = s.getInputStream();
            String head = head(in);
            if (!head.contains(" 200")) return refusal(head, in);
            int rate = rate(head), second = rate * 4;
            int least = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT);
            t = new AudioTrack.Builder().setAudioAttributes(MEDIA)
                    .setAudioFormat(new AudioFormat.Builder().setSampleRate(rate)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .setBufferSizeInBytes(Math.max(least, second / 8 / 4 * 4)).build();
            t.setVolume(loudness);
            track = t;
            t.play();
            say("Playing " + pc + "'s sound");
            byte[] buf = new byte[second / 50 / 4 * 4];
            while (!stopped) {
                int late = in.available();
                if (late > second / 4) skip(in, (late - second / 12) / 4 * 4, buf);
                for (int n = 0; n < buf.length; ) {
                    int got = in.read(buf, n, buf.length - n);
                    if (got < 0) return null;
                    n += got;
                }
                int wrote = t.write(buf, 0, buf.length);
                if (wrote < 0) throw new IOException("AudioTrack " + wrote);    // the phone's output changed: start over
                playedAt = SystemClock.elapsedRealtime();
            }
            return null;
        } finally {
            track = null;
            if (t != null) t.release();
            close(s);
            socket = null;
        }
    }

    private static void skip(InputStream in, int bytes, byte[] buf) throws IOException {
        while (bytes > 0) {
            int n = in.read(buf, 0, Math.min(bytes, buf.length));
            if (n < 0) return;
            bytes -= n;
        }
    }

    private static String head(InputStream in) throws IOException {
        StringBuilder b = new StringBuilder();
        while (b.length() < 8192) {
            int c = in.read();
            if (c < 0) throw new IOException("closed");
            b.append((char) c);
            if (c == '\n' && b.toString().endsWith("\r\n\r\n")) return b.toString();
        }
        throw new IOException("bad answer");
    }

    private static int rate(String head) throws IOException {
        for (String line : head.split("\r\n")) {
            if (!line.toLowerCase(java.util.Locale.ROOT).startsWith("x-sound-rate:")) continue;
            try {
                int rate = Integer.parseInt(line.substring(13).trim());
                if (rate >= 8000 && rate <= 192_000) return rate;
            } catch (NumberFormatException ignored) {
            }
        }
        throw new IOException("bad rate");
    }

    private static String refusal(String head, InputStream in) throws IOException {
        if (head.contains(" 404")) return "Update PhoneLink on the computer to hear its sound";
        byte[] buf = new byte[2048];
        int n = 0, got;
        while (n < buf.length && (got = in.read(buf, n, buf.length - n)) > 0) {
            n += got;
            try {
                String m = new JSONObject(new String(buf, 0, n, StandardCharsets.UTF_8)).optString("message");
                if (!m.isEmpty()) return m;
            } catch (JSONException notWhole) {
            }
        }
        return "The computer can't share its sound";
    }

    // ------------------------------------------------------------- helpers --

    private void pause(long ms) {
        long end = SystemClock.elapsedRealtime() + ms;
        while (!stopped && SystemClock.elapsedRealtime() < end) SystemClock.sleep(100);
    }

    private static void close(Socket s) {
        if (s == null) return;
        new Thread(() -> {      // may be called on the main thread
            try {
                s.close();
            } catch (IOException ignored) {
            }
        }).start();
    }

    private void say(String text) {
        main.post(() -> {
            if (stopped || text.equals(state)) return;
            state = text;
            getSystemService(NotificationManager.class).notify(NOTE_ID, notification(text));
        });
    }

    private void fail(String text) {
        main.post(() -> {
            if (stopped) return;
            Toast.makeText(getApplicationContext(), text, Toast.LENGTH_LONG).show();
            stopSelf();
        });
    }

    private Notification notification(String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Computer sound", NotificationManager.IMPORTANCE_LOW));
        PendingIntent stop = PendingIntent.getService(this, 0,
                new Intent(this, SoundService.class).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent open = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_volume)
                .setContentTitle("Computer sound").setContentText(text).setContentIntent(open).setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "Stop", stop).build()).build();
    }
}
