package com.notifybridge;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.net.wifi.p2p.WifiP2pConfig;
import android.net.wifi.p2p.WifiP2pManager;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.MediaStore;
import android.telephony.TelephonyManager;
import android.webkit.MimeTypeMap;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BooleanSupplier;

/**
 * Getting files between the phone and the computer.
 *
 * The data itself goes over {@link FileTransfer} (our own protocol: prepare,
 * then one upload per file, several at once). This class finds a way to reach
 * the computer and keeps the transfer list the progress screen shows:
 *   1. same Wi-Fi: the computer's addresses come over Bluetooth, or it answers
 *      a multicast announcement
 *   2. otherwise Wi-Fi Direct, the way ShareMe does it: we ask over Bluetooth
 *      ("p2p_request"); the computer asks us to host ("p2p_host_request"), we
 *      start a private group and send its name and password ("p2p_hosted"),
 *      the computer joins and says where it is ("p2p_joined"). Older desktop
 *      versions host the group themselves and invite us ("p2p_offer").
 * Bluetooth also carries the clipboard both ways.
 */
final class FastLink {

    private static final String CHANNEL = "transfers";
    private static final String REQUESTS = "requests";
    private static final int CONTINUE_ID = 7501;
    private static final String RECEIVED = "received";
    private static final String CONNECTION_CHANNEL = "connection";
    private static final int REQUEST_ID = 3999;
    static final int CONNECTION_ID = 4300;
    private static final int BATTERY_ID = 4310;
    static final String ACTION_ACCEPT = "com.notifybridge.ACCEPT";
    static final String ACTION_DECLINE = "com.notifybridge.DECLINE";
    static final String ACTION_KEEP_CONNECTION = "com.notifybridge.KEEP_CONNECTION";
    static final String ACTION_SEND_FILE = "com.notifybridge.SEND_FILE";
    static final String ACTION_DISCONNECT = "com.notifybridge.DISCONNECT";
    static final String ACTION_CANCEL_TRANSFERS = "com.notifybridge.CANCEL_TRANSFERS";
    static final String ACTION_PAUSE_TRANSFERS = "com.notifybridge.PAUSE_TRANSFERS";
    private static final long ANSWER_WAIT_S = 60;
    private static final int PROGRESS_ID = 4000;
    // The computer may try two bands, each a scan plus a join.
    private static final long JOIN_WAIT_MS = 110_000;

    /** A file to send: its name, size and an open descriptor (kept open so the share grant can't expire). */
    static final class OutFile {
        final String name, mime;
        final long size;
        final ParcelFileDescriptor pfd;
        Transfer transfer;
        volatile String sha256; // filled in before sending; null = not checked

        OutFile(String name, String mime, long size, ParcelFileDescriptor pfd) {
            this.name = name;
            this.mime = mime;
            this.size = size;
            this.pfd = pfd;
        }
    }

    /** One file on the transfer screen. */
    static final class Transfer {
        enum State { WAITING, ACTIVE, DONE, FAILED, CANCELED }

        private static final AtomicInteger ids = new AtomicInteger();
        final int id = ids.incrementAndGet();
        /** Changes when a received file is renamed. */
        volatile String name;
        final String mime;
        final long size;
        final boolean outgoing;
        volatile long done;
        volatile long startedAt, endedAt;
        /** Last time bytes moved (or the file was being checked/saved), for the stall watchdog. */
        volatile long movedAt;
        /** Started by the computer from its file browser (it downloads or uploads): no notifications. */
        volatile boolean byComputer;
        volatile State state = State.WAITING;
        volatile String error;
        volatile Uri savedAs;
        volatile HttpURLConnection connection;

        Transfer(String name, String mime, long size, boolean outgoing) {
            this.name = name;
            this.mime = mime;
            this.size = size;
            this.outgoing = outgoing;
        }

        boolean finished() {
            return state == State.DONE || state == State.FAILED || state == State.CANCELED;
        }

        /** Started, then the link dropped: waiting to pick up where it stopped. */
        boolean reconnecting() {
            return state == State.WAITING && startedAt > 0;
        }
    }

    /** The whole batch at a glance, for the home card, banners and the transfer screen. */
    static final class Summary {
        int batch, files, queued, active, reconnecting, done, failed, cancelled;
        long bytes, moved;
        boolean outgoing, running, asking;
        boolean byComputer; // every file was asked for by the computer's file browser
        boolean settling;   // finished a moment ago; the next file of a queue may still come
        boolean paused;     // held by Pause (here or on the computer)
        String current;   // a file moving now (or the last one that did)
        String phase;     // connecting step, before bytes move

        int percent() {
            return bytes > 0 ? (int) (moved * 100 / bytes) : 0;
        }

        /** "5 selected · 2 transferring · 3 done · 1 failed" */
        String counts() {
            StringBuilder b = new StringBuilder();
            b.append(files).append(outgoing && !byComputer ? " selected" : (files == 1 ? " file" : " files"));
            if (active > 0) b.append(" · ").append(active).append(" transferring");
            if (reconnecting > 0) b.append(" · ").append(reconnecting).append(" reconnecting");
            if (queued > 0) b.append(" · ").append(queued).append(" waiting");
            b.append(" · ").append(done).append(" done");
            if (failed > 0) b.append(" · ").append(failed).append(" failed");
            if (cancelled > 0) b.append(" · ").append(cancelled).append(" cancelled");
            return b.toString();
        }
    }

    /** Files someone wants to send us, waiting for Accept / Decline. */
    static final class Request {
        final String from;
        final List<Transfer> files;
        final boolean downloadRequest;
        final CountDownLatch answered = new CountDownLatch(1);
        volatile boolean accepted;

        Request(String from, List<Transfer> files) {
            this(from, files, false);
        }

        Request(String from, List<Transfer> files, boolean downloadRequest) {
            this.from = from;
            this.files = files;
            this.downloadRequest = downloadRequest;
        }

        long bytes() {
            long b = 0;
            for (Transfer t : files) b += t.size;
            return b;
        }
    }

    private volatile Request request;
    private volatile int batch;
    /** Wall-clock id of the current batch, for the saved history. */
    private volatile long batchWall = System.currentTimeMillis();

    private static FastLink instance;

    static synchronized FastLink get(Context c) {
        if (instance == null) instance = new FastLink(c.getApplicationContext());
        return instance;
    }

    private final Context ctx;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final List<Transfer> list = new CopyOnWriteArrayList<>();
    private volatile String phase;

    private WifiP2pManager p2p;
    private WifiP2pManager.Channel channel;
    private volatile boolean joining;
    private volatile long joinStartedAt;
    private final Object joinedLock = new Object();
    private volatile FileTransfer.Peer joinedPc;
    private volatile String joinError;
    /** No shared network and no Wi-Fi Direct: the phone's hotspot is the way to connect. */
    private static final String OFF_NETWORK = "Not on the same Wi-Fi as the computer. "
            + "Turn on your hotspot, connect the computer to it, then try again.";
    private Ringtone ringing;
    private volatile Runnable stopRing;
    private static final int RING_MS = 20_000;     // ringing.py RING_S
    private volatile boolean statusReporterRunning;

    private volatile long batchStartedAt, lastUi;
    private volatile String lastFromComputer = "";
    private volatile long lastFromComputerAt;
    private volatile String lastConnectedName = "";
    private volatile boolean connectedNotificationShown;
    /** What the connection notice says now, so waiting for the computer doesn't post it again and again. */
    private volatile boolean noticeSaysConnected;
    private volatile String noticeName = "";
    private volatile String refusal = "Declined";
    private int notifId = 4100;

    private volatile android.app.Activity resumed;

    private FastLink(Context ctx) {
        this.ctx = ctx;
        if (ctx instanceof android.app.Application) {
            // Which of our screens is in front, so an incoming request can open in the app.
            ((android.app.Application) ctx).registerActivityLifecycleCallbacks(
                    new android.app.Application.ActivityLifecycleCallbacks() {
                        @Override public void onActivityResumed(android.app.Activity a) { resumed = a; }
                        @Override public void onActivityPaused(android.app.Activity a) { if (resumed == a) resumed = null; }
                        @Override public void onActivityCreated(android.app.Activity a, android.os.Bundle b) { }
                        @Override public void onActivityStarted(android.app.Activity a) { }
                        @Override public void onActivityStopped(android.app.Activity a) { }
                        @Override public void onActivitySaveInstanceState(android.app.Activity a, android.os.Bundle b) { }
                        @Override public void onActivityDestroyed(android.app.Activity a) { }
                    });
        }
    }

    /** Open the Accept / Decline screen: in PhoneLink if it is open, over other apps if allowed; else the notification. */
    private void showInApp() {
        main.post(() -> {
            android.app.Activity a = resumed;
            if (a instanceof TransferActivity) return;
            try {
                if (a != null) {
                    a.startActivity(new Intent(a, TransferActivity.class));
                } else if (PhoneControlService.canOpenScreens(ctx)) {
                    // In another app: pop the Accept / Decline screen up over it
                    // (allowed with "Display over other apps").
                    ctx.startActivity(new Intent(ctx, TransferActivity.class)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                }
            } catch (RuntimeException ignored) {
            }
        });
    }

    static boolean hasPermission(Context c) {
        if (Build.VERSION.SDK_INT >= 33) {
            return c.checkSelfPermission(Manifest.permission.NEARBY_WIFI_DEVICES) == PackageManager.PERMISSION_GRANTED;
        }
        return c.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    // ------------------------------------------------------ transfer list --

    List<Transfer> transfers() { return new ArrayList<>(list); }
    String phase() { return phase; }
    /** Changes whenever a new batch replaces the list. */
    int batch() { return batch; }

    Summary summary() {
        Summary s = new Summary();
        s.batch = batch;
        s.phase = phase;
        s.asking = request != null;
        int out = 0;
        long latest = -1;
        for (Transfer t : list) {
            s.files++;
            s.bytes += t.size;
            s.moved += t.state == Transfer.State.DONE ? t.size : t.done;
            if (t.outgoing) out++;
            switch (t.state) {
                case ACTIVE: s.active++; break;
                case DONE: s.done++; break;
                case FAILED: s.failed++; break;
                case CANCELED: s.cancelled++; break;
                default:
                    if (t.reconnecting()) s.reconnecting++;
                    else s.queued++;
            }
            boolean moving = t.state == Transfer.State.ACTIVE;
            long rank = (moving ? 1L << 62 : 0) + t.movedAt;   // moving files first, then the latest
            if ((moving || t.startedAt > 0) && rank > latest) {
                latest = rank;
                s.current = t.name;
            }
        }
        s.outgoing = s.files > 0 && out * 2 >= s.files;
        boolean all = s.files > 0;
        for (Transfer t : list) all &= t.byComputer;
        s.byComputer = all;
        long sinceFinish = SystemClock.elapsedRealtime() - lastFinishedAt;
        boolean moving = s.active + s.queued + s.reconnecting > 0;
        // Files the computer has queued but not started yet. Only while its queue is
        // clearly still going, so a cancelled queue can't leave us "running" forever.
        if (all && (moving || sinceFinish < SETTLE_MS)) {
            if (compFiles > s.files) {
                s.queued += compFiles - s.files;
                s.files = compFiles;
            }
            if (compBytes > s.bytes) s.bytes = compBytes;
        }
        s.running = s.phase != null || s.asking || moving;
        s.paused = paused && s.running;
        // just finished, and a queued next file may follow: keep cards steady
        s.settling = !s.running && s.files > 0 && lastFinishedAt > 0 && sinceFinish < SETTLE_MS;
        return s;
    }

    private volatile long lastFinishedAt;

    // ---------------------------------------------------------- pause --

    private volatile boolean paused;

    boolean paused() { return paused; }

    /**
     * Pause or resume the files moving between phone and computer. Each side
     * holds what it is sending; the other side is told over Bluetooth, so pausing
     * on either screen pauses both directions. Partial files stay, and Resume
     * continues from where each file stopped.
     */
    void setPaused(boolean pause, boolean tellComputer) {
        paused = pause;
        if (tellComputer) {
            try {
                BluetoothSender.get(ctx).sendNow(new JSONObject().put("type", "transfer_pause").put("paused", pause));
            } catch (JSONException ignored) {
            }
        }
        for (Transfer t : list) if (!t.finished()) t.movedAt = SystemClock.elapsedRealtime();
        notifyLive();
    }

    // What the computer's queue said about the whole batch (files and bytes), so
    // our count and percentage cover all of it, not just the files started so far.
    private volatile String compBatch;
    private volatile int compFiles;
    private volatile long compBytes;

    void computerBatch(String key, int files, long bytes) {
        if (key == null || files <= 0) return;
        if (!key.equals(compBatch)) {
            compBatch = key;
            compFiles = 0;
            compBytes = 0;
        }
        compFiles = Math.max(compFiles, files);
        compBytes = Math.max(compBytes, bytes);
    }

    /** The computer's file browser is downloading (outgoing) or uploading a file: show it like any transfer. */
    Transfer trackForComputer(String name, String mime, long size, long offset, boolean outgoing) {
        Transfer t = track(name, mime, size, outgoing);
        t.byComputer = true;
        t.done = offset;
        t.startedAt = SystemClock.elapsedRealtime();
        t.state = Transfer.State.ACTIVE;
        return t;
    }

    Transfer track(String name, String mime, long size, boolean outgoing) {
        boolean allDone = true;
        for (Transfer t : list) allDone &= t.finished();
        // A queue sends one file after another: a short gap between them is the same batch.
        if (allDone && SystemClock.elapsedRealtime() - lastFinishedAt > SETTLE_MS) {
            list.clear();
            paused = false;
            batchWall = System.currentTimeMillis();
            compBatch = null;
            compFiles = 0;
            compBytes = 0;
            batch++;
            batchStartedAt = SystemClock.elapsedRealtime();
        }
        Transfer t = new Transfer(name, mime, size, outgoing);
        t.movedAt = SystemClock.elapsedRealtime();
        list.add(t);
        keepAwake(true);
        watch();
        return t;
    }

    // ------------------------------------------- awake while files move --

    private android.os.PowerManager.WakeLock wakeLock;
    private android.net.wifi.WifiManager.WifiLock wifiLock, lowLatencyLock;

    /**
     * With the screen off the CPU sleeps and Wi-Fi drops into power save, and a
     * transfer that was running stalls. Hold both while anything is unfinished.
     */
    private synchronized void keepAwake(boolean on) {
        try {
            if (on) {
                if (wakeLock == null) {
                    android.os.PowerManager pm = ctx.getSystemService(android.os.PowerManager.class);
                    if (pm != null) {
                        wakeLock = pm.newWakeLock(android.os.PowerManager.PARTIAL_WAKE_LOCK, "PhoneLink:transfer");
                        wakeLock.setReferenceCounted(false);
                    }
                }
                android.net.wifi.WifiManager wm = ctx.getSystemService(android.net.wifi.WifiManager.class);
                if (wifiLock == null && wm != null) {
                    wifiLock = wm.createWifiLock(android.net.wifi.WifiManager.WIFI_MODE_FULL_HIGH_PERF, "PhoneLink:transfer");
                    wifiLock.setReferenceCounted(false);
                }
                if (lowLatencyLock == null && wm != null && Build.VERSION.SDK_INT >= 29) {
                    lowLatencyLock = wm.createWifiLock(android.net.wifi.WifiManager.WIFI_MODE_FULL_LOW_LATENCY,
                            "PhoneLink:transfer-ll");
                    lowLatencyLock.setReferenceCounted(false);
                }
                if (wakeLock != null) wakeLock.acquire(60 * 60_000L); // safety cap: an hour
                if (wifiLock != null && !wifiLock.isHeld()) wifiLock.acquire();
                if (lowLatencyLock != null && !lowLatencyLock.isHeld()) lowLatencyLock.acquire();
            } else {
                if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
                if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
                if (lowLatencyLock != null && lowLatencyLock.isHeld()) lowLatencyLock.release();
            }
        } catch (RuntimeException ignored) {
            // a lock is a nicety: never let it break a transfer
        }
    }

    // ----------------------------------------------------- stall watchdog --

    /** No bytes from the computer for this long: the link is gone, stop showing "transferring". */
    private static final long STALL_MS = 90_000;
    private volatile long incomingAcceptedAt;
    private boolean watching;

    private synchronized void watch() {
        if (watching) return;
        watching = true;
        Thread w = new Thread(this::watchLoop, "transfer-watchdog");
        w.setDaemon(true);
        w.start();
    }

    private void watchLoop() {
        while (true) {
            SystemClock.sleep(1000);
            notifyLive();
            long now = SystemClock.elapsedRealtime();
            long lastIn = incomingAcceptedAt;
            boolean unfinishedIn = false;
            for (Transfer t : list) {
                if (t.outgoing || t.finished()) continue;
                unfinishedIn = true;
                lastIn = Math.max(lastIn, t.movedAt);
            }
            if (paused) lastIn = now;  // held on purpose, not stalled
            if (unfinishedIn && request == null && lastIn > 0 && now - lastIn > STALL_MS) {
                String why = "Connection lost · send again from " + Prefs.deviceName(ctx)
                        + " to continue where it stopped";
                FileTransfer.get(ctx).dropIncomingKeepParts();
                for (Transfer t : list) {
                    if (!t.outgoing && !t.finished()) finished(t, false, why);
                }
            }
            synchronized (this) {
                boolean any = request != null || phase != null;
                for (Transfer t : list) any |= !t.finished();
                if (!any) {
                    watching = false;
                    keepAwake(false);
                    return;
                }
            }
        }
    }

    void incomingStarted() {
        incomingAcceptedAt = SystemClock.elapsedRealtime();
        phase = null;
        notifyLive();
    }

    void moved(int n) {
        long now = SystemClock.elapsedRealtime();
        if (now - lastUi < 1000) return;
        lastUi = now;
        notifyLive();
    }

    // ------------------------------------------------- live notification --

    private long speedBytes = -1, speedAt;
    private double speedBps;

    /** Bytes per second over the last samples (0 until something moves). */
    double speed() {
        return speedBps;
    }

    /**
     * The one transfer notification, kept in step with the app: what's moving,
     * how many are selected / transferring / done, the current file and the speed.
     */
    synchronized void notifyLive() {
        Summary s = summary();
        if (!s.running || s.asking) return;
        long now = SystemClock.elapsedRealtime();
        if (speedBytes >= 0 && now - speedAt >= 700 && s.moved >= speedBytes) {
            double inst = (s.moved - speedBytes) * 1000.0 / (now - speedAt);
            speedBps = speedBps == 0 ? inst : speedBps * 0.6 + inst * 0.4;
        }
        if (speedBytes < 0 || now - speedAt >= 700) {
            speedBytes = s.moved;
            speedAt = now;
        }
        String pc = Prefs.deviceName(ctx);
        String title = (s.byComputer
                ? pc + (s.outgoing ? " is downloading from this phone" : " is uploading to this phone")
                : (s.outgoing ? "Sending to " : "Receiving from ") + pc) + " · " + s.percent() + "%";
        if (s.paused) title = "Paused · " + title;
        StringBuilder more = new StringBuilder(s.counts());
        more.append("\n").append(size(s.moved)).append(" of ").append(size(s.bytes));
        if (s.phase != null) {
            more.append(" · ").append(s.phase);
        } else if (speedBps > 1) {
            more.append(" · ").append(String.format(Locale.US, speedBps >= 10 * 1048576 ? "%.0f MB/s" : "%.1f MB/s",
                    speedBps / 1048576.0));
            long left = (long) ((s.bytes - s.moved) / speedBps);
            more.append(left < 1 ? " · almost done" : " · " + (left < 60 ? left + " s" : (left / 60) + " min") + " left");
        }
        if (s.current != null && s.phase == null) {
            more.append("\n").append(s.reconnecting > 0 && s.active == 0 ? "Reconnecting · " : "Now: ").append(s.current);
        }
        Notification.Builder b = builder(s.outgoing ? android.R.drawable.stat_sys_upload : android.R.drawable.stat_sys_download,
                title, s.counts())
                .setStyle(new Notification.BigTextStyle().bigText(more.toString()))
                .setOngoing(true)
                .setProgress(100, s.percent(), s.phase != null && s.moved == 0)
                .addAction(new Notification.Action.Builder(null, s.paused ? "Resume" : "Pause",
                        PendingIntent.getBroadcast(ctx, 78, new Intent(ctx, AnswerReceiver.class)
                                .setAction(ACTION_PAUSE_TRANSFERS), PendingIntent.FLAG_IMMUTABLE)).build())
                .addAction(new Notification.Action.Builder(null, "Cancel",
                        PendingIntent.getBroadcast(ctx, 77, new Intent(ctx, AnswerReceiver.class)
                                .setAction(ACTION_CANCEL_TRANSFERS), PendingIntent.FLAG_IMMUTABLE)).build());
        post(PROGRESS_ID, b);
    }

    void finished(Transfer t, boolean ok, String error) {
        t.connection = null;
        t.endedAt = SystemClock.elapsedRealtime();
        if (t.state != Transfer.State.CANCELED) {
            t.state = ok ? Transfer.State.DONE : Transfer.State.FAILED;
            if (!ok) t.error = error != null ? error : "transfer failed";
        }
        lastFinishedAt = SystemClock.elapsedRealtime();
        if (!"Continued in a new attempt".equals(t.error)) {
            final long id = batchWall;
            new Thread(() -> TransferHistory.add(ctx, t, id), "history").start();
        }
        for (Transfer x : list) if (!x.finished()) return;
        phase = null;
        // A queue (the computer's downloads) starts the next file a moment later:
        // wait before calling the batch done, so the notification doesn't flip
        // between "Done" and progress.
        final int b = batch;
        final int n = list.size();
        final Transfer last = t;
        main.postDelayed(() -> {
            if (batch != b || list.size() != n) return;
            for (Transfer x : list) if (!x.finished()) return;
            batchOver(last);
        }, SETTLE_MS);
    }

    /** How long a finished batch waits for a follow-up file before it's "done". */
    static final long SETTLE_MS = 4500;

    private void batchOver(Transfer t) {
        speedBytes = -1;
        speedBps = 0;
        boolean byComputer = true;
        for (Transfer x : list) byComputer &= x.byComputer;
        int failed = 0, cancelled = 0;
        long bytes = 0;
        for (Transfer x : list) {
            if (x.state == Transfer.State.FAILED) failed++;
            if (x.state == Transfer.State.CANCELED) cancelled++;
            if (x.state == Transfer.State.DONE) bytes += x.size;
        }
        if (cancelled == list.size()) {
            cancelNotification();
        } else if (failed > 0) {
            done(failed + " of " + list.size() + " file" + (list.size() == 1 ? "" : "s") + " failed",
                    (list.size() - failed - cancelled) + " done · " + (t.error != null ? t.error : ""), false);
        } else {
            String files = list.size() + " file" + (list.size() == 1 ? "" : "s") + " · " + size(bytes);
            done(byComputer ? Prefs.deviceName(ctx) + " finished · " + files : "Done · " + Prefs.deviceName(ctx),
                    byComputer ? (list.get(0).outgoing ? "Downloaded from this phone" : "Uploaded to this phone")
                            : files, true);
        }
    }

    /** Stop everything that hasn't finished. */
    void cancelAll() {
        paused = false;
        for (Transfer t : list) {
            if (t.finished()) continue;
            t.state = Transfer.State.CANCELED;
            t.endedAt = SystemClock.elapsedRealtime();
            HttpURLConnection c = t.connection;
            if (c != null) new Thread(c::disconnect).start();
        }
        FileTransfer.get(ctx).cancelIncomingLocally();
        phase = null;
        synchronized (joinedLock) {
            joinedLock.notifyAll();
        }
        cancelNotification();
        answer(false);
    }

    void cancelOutgoing() {
        cancelTransfers(true);
    }

    void cancelIncoming() {
        answer(false);
        cancelTransfers(false);
        FileTransfer.get(ctx).cancelIncomingLocally();
    }

    private void cancelTransfers(boolean outgoing) {
        for (Transfer t : list) {
            if (t.finished() || t.outgoing != outgoing) continue;
            t.state = Transfer.State.CANCELED;
            t.endedAt = SystemClock.elapsedRealtime();
            HttpURLConnection c = t.connection;
            if (c != null) new Thread(c::disconnect).start();
        }
        boolean active = false;
        for (Transfer t : list) active |= !t.finished();
        if (!active) {
            phase = null;
            cancelNotification();
        }
    }

    // ------------------------------------------------------- accept first --

    Request pendingRequest() { return request; }

    /**
     * Someone wants to send us files: ask (heads-up notification with Accept /
     * Decline, and the transfer screen) and wait for the answer. Nothing is
     * transferred until it's accepted; no answer in a minute means no.
     */
    // Files asked for from the Computer files screen: name → how many, until pullsUntil.
    private final java.util.Map<String, Integer> pulls = new java.util.HashMap<>();
    private long pullsUntil;

    /** The computer will send these because we asked: take them without the Accept prompt. */
    void expectFromPc(java.util.Collection<String> names) {
        synchronized (pulls) {
            long now = SystemClock.elapsedRealtime();
            if (now > pullsUntil) pulls.clear();
            for (String n : names) pulls.merge(FileTransfer.safeName(n), 1, Integer::sum);
            pullsUntil = now + 5 * 60_000;  // room for Wi-Fi Direct to come up
        }
    }

    /** True (and used up) when every offered file is one we asked for. */
    private boolean takePulls(List<Transfer> files) {
        synchronized (pulls) {
            if (SystemClock.elapsedRealtime() > pullsUntil) {
                pulls.clear();
                return false;
            }
            java.util.Map<String, Integer> left = new java.util.HashMap<>(pulls);
            for (Transfer t : files) {
                Integer n = left.get(t.name);
                if (n == null || n <= 0) return false;
                left.put(t.name, n - 1);
            }
            pulls.clear();
            for (java.util.Map.Entry<String, Integer> e : left.entrySet()) {
                if (e.getValue() > 0) pulls.put(e.getKey(), e.getValue());
            }
            return true;
        }
    }

    boolean askToReceive(String from, List<Transfer> files) {
        if (takePulls(files)) return true;
        refusal = "Declined";
        if (!canAsk()) {
            refusal = "PhoneLink can't ask on the phone: allow its notifications there, or open the app";
            for (Transfer t : files) {
                t.state = Transfer.State.CANCELED;
                t.error = "Notifications are off for PhoneLink";
                t.endedAt = SystemClock.elapsedRealtime();
            }
            return false;
        }
        Request r = new Request(from, files);
        boolean ok = awaitAnswer(r, ANSWER_WAIT_S);
        if (!ok && r.answered.getCount() > 0) refusal = "Nobody accepted on the phone in time";
        return ok;
    }

    /** Why askToReceive said no, for the computer to show. */
    String refusal() { return refusal; }

    /** Can the Accept question be seen at all? */
    private boolean canAsk() {
        if (resumed != null || PhoneControlService.canOpenScreens(ctx)) return true;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null || !nm.areNotificationsEnabled()) return false;
        NotificationChannel ch = nm.getNotificationChannel(REQUESTS);
        return ch == null || ch.getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    /** Ask the phone owner before the computer downloads a file from the phone. */
    synchronized boolean askToDownload(String name, String mime, long size) {
        Transfer file = new Transfer(name, mime, size, true);
        Request r = new Request(Prefs.deviceName(ctx), java.util.Collections.singletonList(file), true);
        return awaitAnswer(r, ANSWER_WAIT_S - 10);
    }

    private boolean awaitAnswer(Request r, long waitSeconds) {
        request = r;
        phase = null;
        postRequest(r);
        showInApp();
        boolean answered;
        try {
            answered = r.answered.await(waitSeconds, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            answered = false;
        }
        if (request == r) request = null;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(REQUEST_ID);
        boolean ok = answered && r.accepted;
        if (!ok) {
            for (Transfer t : r.files) {
                t.state = Transfer.State.CANCELED;
                t.error = answered ? "Declined" : "Not accepted in time";
                t.endedAt = SystemClock.elapsedRealtime();
            }
        }
        return ok;
    }

    void answer(boolean accept) {
        Request r = request;
        if (r == null) return;
        r.accepted = accept;
        r.answered.countDown();
    }

    private void postRequest(Request r) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(REQUESTS) == null) {
            NotificationChannel ch = new NotificationChannel(REQUESTS, "Incoming files", NotificationManager.IMPORTANCE_HIGH);
            ch.setDescription("Asks before the computer sends you files");
            nm.createNotificationChannel(ch);
        }
        String what = r.files.size() == 1 ? r.files.get(0).name : r.files.size() + " files";
        Intent screen = new Intent(ctx, TransferActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        Notification.Builder b = new Notification.Builder(ctx, REQUESTS)
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle(r.downloadRequest ? r.from + " wants to download " + what
                        : r.from + " wants to send you " + what)
                .setContentText(r.downloadRequest ? size(r.bytes()) + " · tap Accept to send"
                        : size(r.bytes()) + " · tap Accept to start")
                .setCategory(Notification.CATEGORY_CALL)
                .setOngoing(true)
                .setTimeoutAfter(ANSWER_WAIT_S * 1000)
                .setContentIntent(PendingIntent.getActivity(ctx, 2, screen,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
                .addAction(new Notification.Action.Builder(null, "Decline", answerIntent(ACTION_DECLINE)).build())
                .addAction(new Notification.Action.Builder(null, "Accept", answerIntent(ACTION_ACCEPT)).build());
        try {
            nm.notify(REQUEST_ID, b.build());
        } catch (SecurityException ignored) {
        }
    }

    private PendingIntent answerIntent(String action) {
        Intent i = new Intent(ctx, AnswerReceiver.class).setAction(action);
        return PendingIntent.getBroadcast(ctx, action.hashCode(), i, PendingIntent.FLAG_IMMUTABLE);
    }

    // ------------------------------------------------------------ sending --

    void sendFiles(List<OutFile> files) { sendFiles(files, false); }

    /** {@code open}: the computer may open it when it arrives, if that is turned on there. One file only. */
    void sendFiles(List<OutFile> files, boolean open) {
        if (!Prefs.sendFiles(ctx)) {
            for (OutFile file : files) closeQuietly(file.pfd);
            return;
        }
        for (OutFile f : files) f.transfer = track(f.name, f.mime, f.size, true);
        phase = "Looking for " + Prefs.deviceName(ctx) + "…";
        notifyLive();
        FileTransfer ft = FileTransfer.get(ctx);
        ft.start();
        new Thread(() -> {
            // Hash the files (for the computer's checksum check) while we look for it.
            Thread hashing = new Thread(() -> {
                for (OutFile f : files) f.sha256 = FileTransfer.sha256(f);
            }, "hash-files");
            hashing.start();
            FileTransfer.Peer pc = RemoteLink.get(ctx).peer(false);
            if (pc == null) pc = ft.findPc(1500);
            if (pc == null && !allCancelled(files)) pc = viaWifiDirect("files", () -> phase != null);
            if (pc != null && hashing.isAlive()) {
                phase = "Checking files…";
                try {
                    hashing.join();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
            if (allCancelled(files)) {
                for (OutFile f : files) closeQuietly(f.pfd);
                return;
            }
            if (pc == null) {
                String why = joinError != null ? joinError : "Couldn't reach " + Prefs.deviceName(ctx);
                for (OutFile f : files) {
                    closeQuietly(f.pfd);
                    finished(f.transfer, false, why);
                }
                return;
            }
            phase = "Waiting for " + Prefs.deviceName(ctx) + " to accept…";
            ft.send(pc, files, open && files.size() == 1);
            phase = null;
        }, "send-files").start();
    }

    private boolean allCancelled(List<OutFile> files) {
        for (OutFile f : files) if (f.transfer.state != Transfer.State.CANCELED) return false;
        return true;
    }

    /**
     * The computer's transfer server for something other than files (watching
     * its screen): same Wi-Fi if possible, else Wi-Fi Direct. Null if it can't
     * be reached; {@link #reachError()} says why.
     */
    FileTransfer.Peer reachComputer(BooleanSupplier wanted) {
        return reachComputer("screen", wanted);
    }

    /** Same, saying what it's for ("screen", "mirror") in the Wi-Fi Direct request. */
    FileTransfer.Peer reachComputer(String reason, BooleanSupplier wanted) {
        FileTransfer ft = FileTransfer.get(ctx);
        ft.start();
        joinError = null;
        FileTransfer.Peer away = RemoteLink.get(ctx).peer(true);
        if (away != null) return away;
        FileTransfer.Peer pc = ft.findPc(1500);
        if (pc != null || !wanted.getAsBoolean()) return pc;
        return viaWifiDirect(reason, wanted);
    }

    String reachError() { return joinError; }

    /** No shared network: ask the computer for Wi-Fi Direct and wait until we've joined it. */
    private FileTransfer.Peer viaWifiDirect(String reason, BooleanSupplier wanted) {
        boolean forFiles = "files".equals(reason);
        if (RemoteLink.get(ctx).active()) {      // Wi-Fi Direct is arranged over Bluetooth
            joinError = "Lost " + Prefs.deviceName(ctx) + " on this Wi-Fi";
            return null;
        }
        if (!hasPermission(ctx)) {
            joinError = "Allow Nearby devices in PhoneLink";
            return null;
        }
        joinError = null;
        FileTransfer.Peer existing = joinedPc;
        if (existing != null && FileTransfer.get(ctx).probe(existing, Prefs.pcFingerprint(ctx))) return existing;
        joinedPc = null;
        if (forFiles) phase = "Asking " + Prefs.deviceName(ctx) + " to start Wi-Fi Direct…";
        JSONObject req = new JSONObject();
        try {
            req.put("type", "p2p_request");
            req.put("reason", reason);
        } catch (JSONException ignored) {
        }
        BluetoothSender.get(ctx).sendNow(req);
        long deadline = SystemClock.elapsedRealtime() + JOIN_WAIT_MS;
        synchronized (joinedLock) {
            while (joinedPc == null && joinError == null && wanted.getAsBoolean()
                    && SystemClock.elapsedRealtime() < deadline) {
                try {
                    joinedLock.wait(Math.max(1, Math.min(500, deadline - SystemClock.elapsedRealtime())));
                } catch (InterruptedException e) {
                    return null;
                }
            }
        }
        if (joinedPc == null && joinError == null && wanted.getAsBoolean()) {
            joinError = OFF_NETWORK;
        }
        return joinedPc;
    }

    // ------------------------------------------------------ from Bluetooth --

    /** A message from the computer over Bluetooth. */
    void onControl(JSONObject msg) {
        switch (msg.optString("type")) {
            case "pc_hello":
                rememberComputer(msg);
                startStatusReporter();
                if (Prefs.hasLockOnDisconnectSetting(ctx)) syncLockOnDisconnect();
                notifyConnected();
                BluetoothSender.get(ctx).greeted();
                break;
            case "auth_challenge":
                BluetoothSender.get(ctx).answerChallenge(msg);
                break;
            case "auth_ok":
                BluetoothSender.get(ctx).acceptSession(msg);
                break;
            case "auth_failed":
                BluetoothSender.get(ctx).refused(
                        msg.optString("reason", "The computer rejected the session key"));
                break;
            case "session_reconnect":
                main.post(() -> BluetoothSender.get(ctx).reconnectNow());
                break;
            case "remote_access":   // how to reach the computer over the internet later
                RemoteLink.get(ctx).onInvitation(msg);
                break;
            case "p2p_offer":
                main.post(() -> join(msg));
                break;
            case "p2p_host_request":
                main.post(() -> host(msg));
                break;
            case "p2p_joined":
                new Thread(() -> joinedBy(msg), "p2p-joined").start();
                break;
            case "terminal_output":
            case "terminal_closed":
                Terminal.get(ctx).onMessage(msg);
                break;
            case "phone_api_call":
                PhoneApiTunnel.handle(ctx, msg);
                break;
            case "pc_files_reply":
                PcFilesActivity.onReply(msg);
                break;
            case "p2p_close":
                joinedPc = null;
                leaveGroup();
                break;
            case "p2p_unavailable":
                // The computer can't start Wi-Fi Direct: stop waiting and say what to do.
                synchronized (joinedLock) {
                    joinError = msg.optString("reason", OFF_NETWORK);
                    joinedLock.notifyAll();
                }
                break;
            case "clipboard":
                setClipboard(msg.optString("text"));
                break;
            case "clipboard_image":
                setClipboardImage(msg.optString("mime"), msg.optString("data"));
                break;
            case "call_action":
                CallRelay.act(ctx, msg.optString("key"), msg.optString("action"), msg.optString("text"));
                break;
            case "call_log_request":
                if (Prefs.calls(ctx)) CallRelay.sendLog(ctx, msg.optInt("limit", 50));
                break;
            case "call_dial":
                if (Prefs.calls(ctx)) CallRelay.dial(ctx, msg.optString("number"));
                break;
            case "notification_action":
                NotificationForwarder.handleRemoteAction(ctx, msg);
                break;
            case "phone_media":
                if (Prefs.phoneMedia(ctx)) NotificationForwarder.handleMediaAction(ctx, msg.optString("action"));
                break;
            case "open_url":
                if (Prefs.phoneLinks(ctx)) openUrl(msg.optString("url"));
                else NotificationForwarder.reportAction(ctx, "link", "open_url", false,
                        "Opening links is turned off on the phone");
                break;
            case "open_url_result":  // "Continue on computer"
                if (!msg.optBoolean("ok")) {
                    toast(Rules.oneLine(msg.optString("error"), "The computer couldn't open the link", 200));
                }
                break;
            case "clip_history_reply":
                ClipHistory.onReply(ctx, msg);
                break;
            case "transfer_cancel":
                cancelAll();
                break;
            case "transfer_pause":
                setPaused(msg.optBoolean("paused"), false);
                break;
            case "remote_status":
                RemoteControl.get(ctx).onStatus(msg);
                break;
            case "pc_battery":
                batteryNotice(msg.optString("event"), msg.optInt("percent"));
                break;
            case "mirror_request":   // "Phone screen" on the computer
                MirrorService.configure(msg.optJSONObject("quality"));
                main.post(() -> MirrorService.ask(ctx));
                break;
            case "mirror_config":    // new quality while sharing
                MirrorService.configure(msg);
                break;
            case "mirror_keyframe":
                MirrorService.requestSyncFrame();
                break;
            case "hotspot":
                main.post(() -> Hotspot.set(ctx, msg.optBoolean("on")));
                break;
            case "rotate":
                main.post(this::rotate);
                break;
            case "api_key_request": // the computer's File EasyShare / Gallery / Calendar
                replyApiKey();
                break;
            case "request_permission":
                main.post(() -> AccessActivity.ask(ctx, msg.optString("name")));
                break;
            case "camera_start":
                main.post(() -> CameraService.ask(ctx, msg));
                break;
            case "camera_config":
                CameraService.configure(msg);
                break;
            case "camera_stop":
                main.post(() -> CameraService.stop(ctx));
                break;
            case "extension_start":
                main.post(() -> ExtensionActivity.ask(ctx, msg));
                break;
            case "extension_stop":
                ExtensionActivity.close();
                break;
            case "collab_start":
                PhoneControlService.setCollab(ctx, true);
                break;
            case "collab_stop":
                PhoneControlService.setCollab(ctx, false);
                break;
            case "mirror_stop":
                main.post(() -> ctx.stopService(new android.content.Intent(ctx, MirrorService.class)));
                break;
            case "phone_input":
                PhoneControlService.handle(msg);
                break;
            case "ping":             // link-quality probe: answer at once, never queue
                try {
                    JSONObject pong = new JSONObject();
                    pong.put("type", "pong");
                    pong.put("seq", msg.optLong("seq"));
                    BluetoothSender.get(ctx).sendLive(pong);
                } catch (JSONException ignored) {
                }
                break;
            case "ring":
                if (Prefs.phoneRing(ctx)) main.post(this::ringPhone);
                else ringState(false, "“Ring phone remotely” is turned off on the phone");
                break;
            case "ring_stop":
                main.post(this::stopRinging);
                break;
        }
    }

    /** Hand the computer the key for the phone's own data (only over this authenticated link). */
    private void replyApiKey() {
        try {
            FileTransfer ft = FileTransfer.get(ctx);
            ft.start();
            JSONObject j = new JSONObject();
            j.put("type", "api_key");
            j.put("key", PhoneApi.key());
            j.put("port", ft.port());
            j.put("ips", new JSONArray(FileTransfer.localIps()));
            BluetoothSender.get(ctx).sendNow(j);
        } catch (JSONException ignored) {
        }
    }

    /** Turn the screen a quarter (the mirror window's Rotate); needs "Modify system settings". */
    private void rotate() {
        if (android.os.Build.VERSION.SDK_INT >= 23 && !android.provider.Settings.System.canWrite(ctx)) {
            AccessActivity.ask(ctx, "rotate");
            return;
        }
        android.view.Display d = ctx.getSystemService(android.hardware.display.DisplayManager.class)
                .getDisplay(android.view.Display.DEFAULT_DISPLAY);
        int next = (d.getRotation() + 1) % 4;
        try {
            android.provider.Settings.System.putInt(ctx.getContentResolver(),
                    android.provider.Settings.System.ACCELEROMETER_ROTATION, 0);
            android.provider.Settings.System.putInt(ctx.getContentResolver(),
                    android.provider.Settings.System.USER_ROTATION, next);
        } catch (SecurityException e) {
            AccessActivity.ask(ctx, "rotate");
        }
    }

    // ------------------------------------------- continue on another device --

    /** Opens a checked web link ({@link Rules#link}) in the browser. */
    static Intent viewLink(String url) {
        return new Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
    }

    private void openUrl(String value) {
        String url = Rules.link(value);
        if (url == null) {
            NotificationForwarder.reportAction(ctx, "link", "open_url", false, "Only http and https links can be opened");
            return;
        }
        show(viewLink(url), "Link from " + Prefs.deviceName(ctx), url, "No app can open this link");
    }

    /**
     * Something the computer continued here. Android lets an app open a screen only
     * while it is in front or may display over others; otherwise it silently does
     * nothing, so then a notification offers it.
     */
    private void show(Intent view, String title, String text, String noApp) {
        main.post(() -> {
            android.app.Activity a = resumed;
            if (a != null || Build.VERSION.SDK_INT < 29 || PhoneControlService.canOpenScreens(ctx)) {
                try {
                    if (a != null) a.startActivity(view); else ctx.startActivity(view);
                } catch (android.content.ActivityNotFoundException e) {
                    NotificationForwarder.reportAction(ctx, "link", "open_url", false, noApp);
                } catch (RuntimeException e) {
                    offer(view, title, text);
                }
                return;
            }
            offer(view, title, text);
        });
    }

    private void offer(Intent view, String title, String text) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;
        nm.createNotificationChannel(new NotificationChannel("continue", "Continue from the computer",
                NotificationManager.IMPORTANCE_HIGH));
        try {
            nm.notify(CONTINUE_ID, new Notification.Builder(ctx, "continue")
                    .setSmallIcon(android.R.drawable.ic_menu_view).setContentTitle(title)
                    .setContentText("Tap to open " + text).setAutoCancel(true)
                    .setContentIntent(PendingIntent.getActivity(ctx, CONTINUE_ID, view,
                            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
                    .build());
        } catch (SecurityException ignored) {
        }
    }

    /**
     * Open a link in the computer's browser. Now or not at all: a page that opens
     * minutes later is only in the way. Says what is wrong, or null; the computer's
     * own "no" arrives as open_url_result. Not on the main thread.
     */
    String openOnComputer(String value) {
        String url = Rules.link(value);
        if (url == null) return "Only http and https links can be opened";
        if (Prefs.deviceAddress(ctx) == null) return "Choose your computer in PhoneLink first";
        if (!Prefs.remoteURL(ctx)) return "“Open links on computer” is turned off in PhoneLink";
        JSONObject j = new JSONObject();
        try {
            if (Prefs.pcCan(ctx, "open_url")) j.put("type", "open_url").put("url", url);
            else j.put("type", "remote").put("cmd", "power").put("action", "open-url").put("value", url);
        } catch (JSONException e) {
            return "Couldn't send the link";
        }
        RemoteLink.get(ctx).want();
        return BluetoothSender.get(ctx).sendLive(j) ? null : "Not connected to " + Prefs.deviceName(ctx);
    }

    /** A single file the computer asked to open here: only if that was chosen, and only a picture or a PDF. */
    void openArrived(Transfer t) {
        if (t.savedAs == null || !Prefs.openArrivals(ctx)) return;
        String name = null;
        byte[] head = new byte[16];
        try (android.database.Cursor c = ctx.getContentResolver().query(t.savedAs,
                new String[]{MediaStore.MediaColumns.DISPLAY_NAME}, null, null, null);
             java.io.InputStream in = ctx.getContentResolver().openInputStream(t.savedAs)) {
            if (c != null && c.moveToFirst()) name = c.getString(0);
            int got = 0;
            for (int n; in != null && got < head.length && (n = in.read(head, got, head.length - got)) > 0; ) got += n;
        } catch (IOException | RuntimeException e) {
            return;
        }
        if (name == null || !Rules.mayOpen(name, head)) return;
        show(new Intent(Intent.ACTION_VIEW).setDataAndType(t.savedAs, Rules.openAs(name))
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_GRANT_READ_URI_PERMISSION),
                "File from " + Prefs.deviceName(ctx), name, "No app can open this file");
    }

    private void toast(String s) {
        main.post(() -> android.widget.Toast.makeText(ctx, s, android.widget.Toast.LENGTH_LONG).show());
    }

    void syncLockOnDisconnect() {
        JSONObject message = new JSONObject();
        try {
            message.put("type", "feature_setting");
            message.put("name", "lock_on_disconnect");
            message.put("enabled", Prefs.lockOnDisconnect(ctx));
        } catch (JSONException e) {
            android.util.Log.e("PhoneLink", "Couldn't create lock-on-disconnect setting message", e);
            return;
        }
        BluetoothSender.get(ctx).sendNow(message);
    }

    private void rememberComputer(JSONObject msg) {
        List<String> ips = new ArrayList<>();
        JSONArray a = msg.optJSONArray("ips");
        if (a != null) for (int i = 0; i < a.length(); i++) ips.add(a.optString(i));
        Prefs.setComputer(ctx, msg.optString("fingerprint"), msg.optInt("port", FileTransfer.PORT), ips);
        List<String> can = new ArrayList<>();
        JSONArray names = msg.optJSONArray("capabilities");
        for (int i = 0; names != null && i < names.length() && i < 100; i++) {
            if (names.optString(i).matches("[a-z0-9_]{1,40}")) can.add(names.optString(i));
        }
        Prefs.setPcCapabilities(ctx, can);   // none on computers before 1.3
        JSONArray cards = msg.optJSONArray("wake");     // not said before 1.6, or not known yet
        if (cards != null) {
            List<String> macs = new ArrayList<>();
            for (int i = 0; i < cards.length() && i < 8; i++) {
                if (WakePacket.of(cards.optString(i)) != null) macs.add(cards.optString(i));
            }
            Prefs.setWakeCards(ctx, macs);
        }
        ComputerSystem system = ComputerSystem.of(msg.optString("os"));   // not said before 1.3.1
        if (system != null) Prefs.setSystem(ctx, system);
        FileTransfer.get(ctx).start();
    }

    // -------------------------------------------------------- Wi-Fi Direct --

    @android.annotation.TargetApi(29)
    private void join(JSONObject offer) {
        if (Build.VERSION.SDK_INT < 29) {
            joinFailed("Fast transfers need Android 10 or newer");
            return;
        }
        if (!hasPermission(ctx)) {
            joinFailed("Allow Nearby devices in PhoneLink");
            return;
        }
        FileTransfer.get(ctx).start();
        if (joining && SystemClock.elapsedRealtime() - joinStartedAt < 30_000) return;
        joining = true;
        joinStartedAt = SystemClock.elapsedRealtime();
        if (phase != null) phase = "Joining " + Prefs.deviceName(ctx) + "'s Wi-Fi Direct…";
        if (p2p == null) p2p = ctx.getSystemService(WifiP2pManager.class);
        if (p2p == null) {
            joinFailed("This phone has no Wi-Fi Direct");
            return;
        }
        if (channel == null) channel = p2p.initialize(ctx, Looper.getMainLooper(), () -> channel = null);

        WifiP2pConfig.Builder b = new WifiP2pConfig.Builder()
                .setNetworkName(offer.optString("ssid"))
                .setPassphrase(offer.optString("passphrase"))
                .enablePersistentMode(false);
        int freq = offer.optInt("freq", 0);
        if (freq > 0) b.setGroupOperatingFrequency(freq); // skip scanning every channel
        WifiP2pConfig config;
        try {
            config = b.build();
        } catch (IllegalArgumentException e) {
            joinFailed("Bad invitation: " + e.getMessage());
            return;
        }
        try {
            p2p.removeGroup(channel, new WifiP2pManager.ActionListener() {
                @Override public void onSuccess() { connect(config, offer); }
                @Override public void onFailure(int reason) { connect(config, offer); }
            });
        } catch (SecurityException e) {
            joinFailed("Allow Nearby devices in PhoneLink");
        }
    }

    @android.annotation.TargetApi(29)
    @SuppressWarnings("MissingPermission")
    private void connect(WifiP2pConfig config, JSONObject offer) {
        try {
            p2p.connect(channel, config, new WifiP2pManager.ActionListener() {
                @Override public void onSuccess() { waitForGroup(offer, 0); }
                @Override public void onFailure(int reason) { joinFailed("Wi-Fi Direct refused (" + reason + ")"); }
            });
        } catch (SecurityException e) {
            joinFailed("Allow Nearby devices in PhoneLink");
        }
    }

    private void waitForGroup(JSONObject offer, int tries) {
        if (tries > 50) {
            joinFailed("Couldn't join " + Prefs.deviceName(ctx) + "'s Wi-Fi Direct");
            return;
        }
        p2p.requestConnectionInfo(channel, info -> {
            if (info != null && info.groupFormed && !info.isGroupOwner) {
                if (phase != null) phase = "Connecting…";
                new Thread(() -> registerWith(offer), "p2p-register").start();
            } else {
                main.postDelayed(() -> waitForGroup(offer, tries + 1), 500);
            }
        });
    }

    /** Joined: tell the computer where we are (it may be waiting to send us files). */
    private void registerWith(JSONObject offer) {
        FileTransfer.Peer pc = new FileTransfer.Peer(offer.optString("ip", "192.168.49.1"),
                offer.optInt("port", FileTransfer.PORT));
        // Our address comes from the computer's DHCP a moment after joining.
        for (int i = 0; i < 30; i++) {
            if (FileTransfer.get(ctx).register(pc)) {
                joining = false;
                synchronized (joinedLock) {
                    joinedPc = pc;
                    joinedLock.notifyAll();
                }
                return;
            }
            SystemClock.sleep(500);
        }
        joinFailed("Joined Wi-Fi Direct but couldn't reach " + Prefs.deviceName(ctx));
    }

    // ------------------------------------------ hosting (ShareMe-style) --

    /** The computer can't host Wi-Fi Direct: we start a private group and it joins us. */
    @android.annotation.TargetApi(29)
    private void host(JSONObject request) {
        if (Build.VERSION.SDK_INT < 29) {
            hostFailed("Wi-Fi Direct without a shared network needs Android 10 or newer");
            return;
        }
        if (!hasPermission(ctx)) {
            hostFailed("Allow Nearby devices for PhoneLink on the phone");
            return;
        }
        FileTransfer.get(ctx).start();
        if (p2p == null) p2p = ctx.getSystemService(WifiP2pManager.class);
        if (p2p == null) {
            hostFailed("This phone has no Wi-Fi Direct");
            return;
        }
        if (channel == null) channel = p2p.initialize(ctx, Looper.getMainLooper(), () -> channel = null);
        if (phase != null) phase = "Starting Wi-Fi Direct for " + Prefs.deviceName(ctx) + "…";
        String alnum = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
        java.security.SecureRandom random = new java.security.SecureRandom();
        String name = "DIRECT-" + alnum.charAt(random.nextInt(alnum.length()))
                + alnum.charAt(random.nextInt(alnum.length())) + "-PhoneLink";
        boolean slow = "2g".equals(request.optString("band"));
        String passphrase = FileTransfer.randomHex(8);
        WifiP2pConfig config, spare;
        try {
            // 5 GHz is several times faster. Where this phone can't start one now, Android picks the band.
            config = groupConfig(name, passphrase,
                    slow ? WifiP2pConfig.GROUP_OWNER_BAND_2GHZ : WifiP2pConfig.GROUP_OWNER_BAND_5GHZ);
            spare = slow ? null : groupConfig(name, passphrase, WifiP2pConfig.GROUP_OWNER_BAND_AUTO);
        } catch (IllegalArgumentException e) {
            hostFailed("Couldn't set up Wi-Fi Direct: " + e.getMessage());
            return;
        }
        joinedPc = null;
        try {
            // Leave any old group first: a phone runs one at a time.
            p2p.removeGroup(channel, new WifiP2pManager.ActionListener() {
                // The old group takes a moment to go; asking at once often gets BUSY.
                @Override public void onSuccess() { main.postDelayed(() -> createGroup(config, spare, 0), 500); }
                @Override public void onFailure(int reason) { createGroup(config, spare, 0); }
            });
        } catch (SecurityException e) {
            hostFailed("Allow Nearby devices for PhoneLink on the phone");
        }
    }

    @android.annotation.TargetApi(29)
    private static WifiP2pConfig groupConfig(String name, String passphrase, int band) {
        return new WifiP2pConfig.Builder().setNetworkName(name).setPassphrase(passphrase)
                .setGroupOperatingBand(band).enablePersistentMode(false).build();
    }

    /** @param spare what to start instead when {@code config} isn't possible here, or null */
    @android.annotation.TargetApi(29)
    @SuppressWarnings("MissingPermission")
    private void createGroup(WifiP2pConfig config, WifiP2pConfig spare, int attempt) {
        try {
            p2p.createGroup(channel, config, new WifiP2pManager.ActionListener() {
                @Override public void onSuccess() { main.postDelayed(() -> reportGroup(0), 300); }
                @Override public void onFailure(int reason) {
                    android.util.Log.w("PhoneLink", "Wi-Fi Direct group failed, reason " + reason
                            + " (try " + (attempt + 1) + ")");
                    if (reason == WifiP2pManager.P2P_UNSUPPORTED) {
                        hostFailed("This phone has no Wi-Fi Direct");
                        return;
                    }
                    android.net.wifi.WifiManager wifi = ctx.getSystemService(android.net.wifi.WifiManager.class);
                    if (wifi != null && !wifi.isWifiEnabled()) {
                        hostFailed("Turn on the phone's Wi-Fi (it doesn't need to join a network) and try again");
                        return;
                    }
                    if (spare != null && (reason == WifiP2pManager.ERROR || attempt >= 1)) {
                        main.postDelayed(() -> createGroup(spare, null, 0), 600);
                        return;
                    }
                    // BUSY / ERROR: a scan, an old group or the hotspot still holds Wi-Fi Direct. Retry.
                    if (attempt < 4) {
                        if (attempt == 1) {
                            try {
                                p2p.stopPeerDiscovery(channel, null);
                                p2p.cancelConnect(channel, null);
                                p2p.removeGroup(channel, null);
                            } catch (SecurityException ignored) {
                            }
                        }
                        main.postDelayed(() -> createGroup(config, spare, attempt + 1), 1200L * (attempt + 1));
                        return;
                    }
                    hostFailed(reason == WifiP2pManager.BUSY
                            ? "Wi-Fi Direct is busy on the phone. Turn off the hotspot and other "
                                    + "Wi-Fi Direct / Nearby Share use, then try again"
                            : "Wi-Fi Direct failed on the phone. Turn Wi-Fi off and on, "
                                    + "make sure the hotspot is off, then try again");
                }
            });
        } catch (SecurityException e) {
            hostFailed("Allow Nearby devices for PhoneLink on the phone");
        }
    }

    @SuppressWarnings("MissingPermission")
    private void reportGroup(int tries) {
        try {
            p2p.requestGroupInfo(channel, group -> {
                if (group == null || !group.isGroupOwner() || group.getPassphrase() == null) {
                    if (tries < 20) {
                        main.postDelayed(() -> reportGroup(tries + 1), 300);
                    } else {
                        hostFailed("Wi-Fi Direct didn't start on the phone");
                    }
                    return;
                }
                new Thread(() -> sendHosted(group), "p2p-hosted").start();
            });
        } catch (SecurityException e) {
            hostFailed("Allow Nearby devices for PhoneLink on the phone");
        }
    }

    private void sendHosted(android.net.wifi.p2p.WifiP2pGroup group) {
        FileTransfer ft = FileTransfer.get(ctx);
        JSONObject j = new JSONObject();
        try {
            j.put("type", "p2p_hosted");
            j.put("ssid", group.getNetworkName());
            j.put("passphrase", group.getPassphrase());
            if (Build.VERSION.SDK_INT >= 29) j.put("freq", group.getFrequency());
            j.put("ip", groupAddress(group.getInterface()));
            j.put("port", ft.port());
            j.put("fingerprint", ft.fingerprint());
        } catch (JSONException e) {
            return;
        }
        if (phase != null) phase = "Waiting for " + Prefs.deviceName(ctx) + " to join…";
        BluetoothSender.get(ctx).sendNow(j);
    }

    /** Our address on the group (Android's group owner is normally 192.168.49.1). */
    private static String groupAddress(String iface) {
        try {
            java.net.NetworkInterface ni = iface == null ? null : java.net.NetworkInterface.getByName(iface);
            if (ni != null) {
                for (java.net.InetAddress a : java.util.Collections.list(ni.getInetAddresses())) {
                    if (a instanceof java.net.Inet4Address) return a.getHostAddress();
                }
            }
        } catch (java.net.SocketException ignored) {
        }
        return "192.168.49.1";
    }

    private void hostFailed(String why) {
        JSONObject j = new JSONObject();
        try {
            j.put("type", "p2p_host_failed");
            j.put("error", why);
        } catch (JSONException ignored) {
        }
        BluetoothSender.get(ctx).sendNow(j);
    }

    /** The computer joined our group: reach it there. */
    private void joinedBy(JSONObject msg) {
        FileTransfer.Peer pc = new FileTransfer.Peer(msg.optString("ip"), msg.optInt("port", FileTransfer.PORT));
        FileTransfer ft = FileTransfer.get(ctx);
        for (int i = 0; i < 20; i++) {
            if (ft.probe(pc, Prefs.pcFingerprint(ctx))) {
                joining = false;
                synchronized (joinedLock) {
                    joinedPc = pc;
                    joinedLock.notifyAll();
                }
                return;
            }
            SystemClock.sleep(500);
        }
        synchronized (joinedLock) {
            joinError = "The computer joined Wi-Fi Direct but PhoneLink couldn't reach it";
            joinedLock.notifyAll();
        }
    }

    private void joinFailed(String why) {
        joining = false;
        JSONObject j = new JSONObject();
        try {
            j.put("type", "p2p_failed");
            j.put("error", why);
        } catch (JSONException ignored) {
        }
        BluetoothSender.get(ctx).sendNow(j);
        synchronized (joinedLock) {
            joinError = why;
            joinedLock.notifyAll();
        }
        leaveGroup();
    }

    private void leaveGroup() {
        main.post(() -> {
            if (p2p != null && channel != null) {
                try {
                    p2p.removeGroup(channel, null);
                } catch (SecurityException ignored) {
                }
            }
        });
    }

    // ------------------------------------------------------------ clipboard --

    /** Copied on the phone: put it on the computer's clipboard (over Bluetooth). */
    void sendClipboard(String text) { sendClipboard(text, false); }

    /** {@code sensitive}: the app it was copied in marked it so; the computer forgets it after some minutes. */
    void sendClipboard(String text, boolean sensitive) {
        if (!Prefs.sendText(ctx)) return;
        if (text == null || text.trim().isEmpty()) return;
        if (text.equals(lastFromComputer) && SystemClock.elapsedRealtime() - lastFromComputerAt < 15_000) {
            return; // it just came from the computer: don't send it back
        }
        JSONObject j = new JSONObject();
        try {
            j.put("type", "clipboard");
            j.put("text", text.length() > 100_000 ? text.substring(0, 100_000) : text);
            if (sensitive) j.put("sensitive", true);
        } catch (JSONException e) {
            return;
        }
        BluetoothSender.get(ctx).sendNow(j);
    }

    void sendClipboardImage(String mime, String encoded) {
        if (!Prefs.sendPictures(ctx) || encoded == null
                || encoded.length() > 1_333_344) return;
        if (!isImageMime(mime)) return;
        try {
            byte[] data = android.util.Base64.decode(encoded, android.util.Base64.DEFAULT);
            if (data.length == 0 || data.length > 1_000_000 || !validImage(data, mime)) return;
            JSONObject message = new JSONObject();
            message.put("type", "clipboard_image");
            message.put("mime", mime);
            message.put("data", android.util.Base64.encodeToString(data, android.util.Base64.NO_WRAP));
            BluetoothSender.get(ctx).sendNow(message);
        } catch (IllegalArgumentException | JSONException e) {
            android.util.Log.w("PhoneLink", "Ignoring malformed clipboard image", e);
        }
    }

    private void setClipboardImage(String mime, String encoded) {
        if (!Prefs.receivePictures(ctx) || encoded.length() > 1_333_344 || !isImageMime(mime)) return;
        if (Build.VERSION.SDK_INT < 29) {
            android.util.Log.w("PhoneLink", "Image clipboard requires Android 10 or newer");
            return;
        }
        Uri uri = null;
        boolean published = false;
        try {
            byte[] data = android.util.Base64.decode(encoded, android.util.Base64.DEFAULT);
            if (data.length == 0 || data.length > 1_000_000 || !validImage(data, mime)) {
                throw new IllegalArgumentException("Invalid clipboard image");
            }
            String extension = "image/png".equals(mime) ? "png" : "image/jpeg".equals(mime) ? "jpg" : "webp";
            ContentValues values = new ContentValues();
            values.put(MediaStore.MediaColumns.DISPLAY_NAME, "PhoneLink clipboard." + extension);
            values.put(MediaStore.MediaColumns.MIME_TYPE, mime);
            values.put(MediaStore.MediaColumns.RELATIVE_PATH, "Pictures/PhoneLink");
            values.put(MediaStore.MediaColumns.IS_PENDING, 1);
            ContentResolver resolver = ctx.getContentResolver();
            uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values);
            if (uri == null) throw new IOException("Couldn't save clipboard image");
            try (java.io.OutputStream output = resolver.openOutputStream(uri)) {
                if (output == null) throw new IOException("Couldn't write clipboard image");
                output.write(data);
            }
            ContentValues ready = new ContentValues();
            ready.put(MediaStore.MediaColumns.IS_PENDING, 0);
            if (resolver.update(uri, ready, null, null) <= 0) {
                throw new IOException("Couldn't publish clipboard image");
            }
            published = true;
            Uri clipUri = uri;
            ClipboardWatcher.get(ctx).setByUs();
            main.post(() -> {
                ClipboardManager manager = ctx.getSystemService(ClipboardManager.class);
                if (manager != null) {
                    manager.setPrimaryClip(ClipData.newUri(resolver, "From computer", clipUri));
                }
            });
        } catch (IllegalArgumentException | IOException e) {
            android.util.Log.w("PhoneLink", "Couldn't set clipboard image", e);
        } finally {
            if (!published && uri != null) {
                ctx.getContentResolver().delete(uri, null, null);
            }
        }
    }

    /** Keep it out of Android's clipboard preview. */
    static void markSensitive(ClipData clip) {
        android.os.PersistableBundle extras = new android.os.PersistableBundle();
        extras.putBoolean("android.content.extra.IS_SENSITIVE", true);
        clip.getDescription().setExtras(extras);
    }

    static boolean isImageMime(String mime) {
        return "image/png".equals(mime) || "image/jpeg".equals(mime) || "image/webp".equals(mime);
    }

    static boolean validImage(byte[] data, String mime) {
        if ("image/png".equals(mime)) {
            return data.length >= 8 && data[0] == (byte) 0x89 && data[1] == 'P'
                    && data[2] == 'N' && data[3] == 'G';
        }
        if ("image/jpeg".equals(mime)) {
            return data.length >= 3 && data[0] == (byte) 0xff && data[1] == (byte) 0xd8
                    && data[2] == (byte) 0xff;
        }
        return "image/webp".equals(mime) && data.length >= 12 && data[0] == 'R'
                && data[1] == 'I' && data[2] == 'F' && data[3] == 'F'
                && data[8] == 'W' && data[9] == 'E' && data[10] == 'B' && data[11] == 'P';
    }

    private void setClipboard(String text) {
        if (text == null || text.isEmpty() || !Prefs.receiveText(ctx)) return;
        lastFromComputer = text;
        lastFromComputerAt = SystemClock.elapsedRealtime();
        ClipboardWatcher.get(ctx).setByUs();
        main.post(() -> {
            ClipboardManager cm = ctx.getSystemService(ClipboardManager.class);
            if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("From " + Prefs.deviceName(ctx), text));
        });
    }

    // --------------------------------------------------------- notifications --

    private void channel() {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null && nm.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "File transfers", NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("Files going to and from your computer");
            nm.createNotificationChannel(ch);
        }
    }

    /**
     * The computer answered our introduction, so both devices are connected:
     * tell the user, and keep the notification up until the link drops.
     */
    private void notifyConnected() {
        String name = Prefs.deviceName(ctx);
        if (name.equals(lastConnectedName) && connectedNotificationShown && ConnectionService.running()) {
            postConnectionNotification();   // it may say "Reconnecting"
            return;
        }
        lastConnectedName = name;
        connectedNotificationShown = true;
        postConnectionNotification();
        ConnectionService.start(ctx);
    }

    /**
     * Android 14 and newer let the user swipe away even ongoing notifications,
     * so put the connection notice back if the link is still up.
     */
    void restoreConnectedNotification() {
        if (BluetoothSender.get(ctx).state() != BluetoothSender.State.CONNECTED) {
            return; // the computer really is gone: let it stay dismissed
        }
        connectedNotificationShown = true;
        if (lastConnectedName.isEmpty()) lastConnectedName = Prefs.deviceName(ctx);
        postConnectionNotification();
        if (!ConnectionService.running()) ConnectionService.start(ctx);
        // Some Android builds drop the first re-post that comes straight out of
        // the dismissal broadcast, so refresh it once more a moment later.
        main.postDelayed(this::postConnectionNotification, 1000);
    }

    private void postConnectionNotification() {
        if (BluetoothSender.get(ctx).state() != BluetoothSender.State.CONNECTED && !ConnectionService.running()) return;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;
        try {
            nm.notify(CONNECTION_ID, buildConnectionNotification());
        } catch (SecurityException ignored) {
        }
    }

    /** The session-key handshake failed: say so instead of retrying silently. */
    void sessionFailed(String why) {
        android.util.Log.w("PhoneLink", "Session rejected: " + why);
        main.post(() -> android.widget.Toast.makeText(
                ctx, "PhoneLink: " + why, android.widget.Toast.LENGTH_LONG).show());
    }

    /** The "Connected" notification, also used as the background service's notice. */
    Notification buildConnectionNotification() {
        String name = noticeName = Prefs.deviceName(ctx);
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null && nm.getNotificationChannel(CONNECTION_CHANNEL) == null) {
            NotificationChannel ch = new NotificationChannel(CONNECTION_CHANNEL, "Connection",
                    NotificationManager.IMPORTANCE_DEFAULT);
            ch.setDescription("Shows when the phone and the computer are connected");
            nm.createNotificationChannel(ch);
        }
        Intent open = new Intent(ctx, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        Intent pick = new Intent(ctx, MainActivity.class)
                .putExtra(MainActivity.EXTRA_PICK_FILES, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP
                        | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        boolean up = BluetoothSender.get(ctx).state() == BluetoothSender.State.CONNECTED;
        noticeSaysConnected = up;
        return new Notification.Builder(ctx, CONNECTION_CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .setContentTitle((up ? "Connected to " : "Waiting for ") + name)
                .setContentText(up ? "PhoneLink is connected to your computer."
                        : "PhoneLink connects by itself when the computer is near.")
                .setCategory(Notification.CATEGORY_STATUS)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setDeleteIntent(PendingIntent.getBroadcast(ctx, 5,
                        new Intent(ctx, AnswerReceiver.class).setAction(ACTION_KEEP_CONNECTION),
                        PendingIntent.FLAG_IMMUTABLE))
                .setContentIntent(PendingIntent.getActivity(ctx, 3, open,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
                .addAction(new Notification.Action.Builder(null, "Send file",
                        PendingIntent.getActivity(ctx, 6, pick, PendingIntent.FLAG_IMMUTABLE))
                        .build())
                .addAction(new Notification.Action.Builder(null, "Disconnect",
                        connectionAction(ACTION_DISCONNECT, 7)).build())
                .build();
    }

    private PendingIntent connectionAction(String action, int requestCode) {
        Intent i = new Intent(ctx, AnswerReceiver.class).setAction(action);
        return PendingIntent.getBroadcast(ctx, requestCode, i, PendingIntent.FLAG_IMMUTABLE);
    }

    /** The connection notification's "Disconnect" button. */
    void disconnectFromNotification() {
        BluetoothSender.get(ctx).disconnect();
    }

    /** The Bluetooth link to the computer is gone: stop showing the connection notification. */
    void clearConnectedNotification() {
        if (RemoteLink.get(ctx).active() || BluetoothSender.get(ctx).stayAlive()) {
            // Another route is up, or we wait for the computer: the service stays.
            boolean up = BluetoothSender.get(ctx).state() == BluetoothSender.State.CONNECTED;
            if (ConnectionService.running() && (noticeSaysConnected != up || !noticeName.equals(Prefs.deviceName(ctx)))) {
                postConnectionNotification();
            }
            return;
        }
        ConnectionService.stop(ctx);
        connectedNotificationShown = false;
        lastConnectedName = "";
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(CONNECTION_ID);
    }

    private void post(int id, Notification.Builder b) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;
        try {
            nm.notify(id, b.build());
        } catch (SecurityException ignored) {
        }
    }

    private void cancelNotification() {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(PROGRESS_ID);
    }

    private Notification.Builder builder(int icon, String title, String text) {
        channel();
        Intent screen = new Intent(ctx, TransferActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return new Notification.Builder(ctx, CHANNEL)
                .setSmallIcon(icon)
                .setContentTitle(title)
                .setContentText(text)
                .setOnlyAlertOnce(true)
                .setContentIntent(PendingIntent.getActivity(ctx, 1, screen,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
    }

    private void progress(String title, String text, int percent, boolean indeterminate) {
        post(PROGRESS_ID, builder(android.R.drawable.stat_sys_upload, title, text)
                .setOngoing(true).setProgress(100, percent, indeterminate));
    }

    private void done(String title, String text, boolean ok) {
        // Files that came in are news: that notice pops up, the progress one stays quiet.
        boolean arrived = false;
        for (Transfer x : list) arrived |= !x.outgoing;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (arrived && nm != null && resumed == null) {
            nm.createNotificationChannel(new NotificationChannel(RECEIVED, "Files received",
                    NotificationManager.IMPORTANCE_HIGH));
            cancelNotification();
            post(PROGRESS_ID + 1, builder(ok ? android.R.drawable.stat_sys_download_done : android.R.drawable.stat_notify_error,
                    title, text).setChannelId(RECEIVED).setOnlyAlertOnce(false).setAutoCancel(true));
            return;
        }
        post(PROGRESS_ID, builder(ok ? android.R.drawable.stat_sys_upload_done : android.R.drawable.stat_notify_error,
                title, text).setOngoing(false).setAutoCancel(true));
    }

    /**
     * A file arrived. No notification of its own: the one live transfer
     * notification (progress, then "Done · N files") covers the whole batch, and
     * the transfer screen opens each file.
     */
    void received(Transfer t) {
    }

    // -------------------------------------------------------------- helpers --

    /** Same format as the computer (hub.human_size), so both screens show the same numbers. */
    static String size(long b) {
        if (b < 1024) return b + " B";
        if (b < 1 << 20) return String.format(Locale.US, "%.1f KB", b / 1024.0);
        if (b < 1L << 30) return String.format(Locale.US, "%.1f MB", b / 1048576.0);
        if (b < 1L << 40) return String.format(Locale.US, "%.1f GB", b / 1073741824.0);
        return String.format(Locale.US, "%.1f TB", b / 1099511627776.0);
    }

    static String guessMime(String name) {
        int dot = name.lastIndexOf('.');
        String ext = dot >= 0 ? name.substring(dot + 1).toLowerCase(Locale.US) : "";
        String m = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
        return m != null ? m : "application/octet-stream";
    }

    private static void closeQuietly(java.io.Closeable c) {
        try {
            if (c != null) c.close();
        } catch (IOException ignored) {
        }
    }

    // ------------------------------------------------------ phone status/ring --

    void startStatusReporter() {
        if (!Prefs.phoneStatus(ctx)) return;
        if (statusReporterRunning) {
            sendPhoneStatus();
            return;
        }
        statusReporterRunning = true;
        new Thread(() -> {
            while (statusReporterRunning && Prefs.phoneStatus(ctx) && Prefs.deviceAddress(ctx) != null) {
                sendPhoneStatus();
                try { Thread.sleep(60_000); } catch (InterruptedException e) { return; }
            }
            statusReporterRunning = false;
        }, "phone-status").start();
        sendPhoneStatus();
    }

    /** No computer here (Presence): nothing to report, and no notice. */
    void rest() {
        statusReporterRunning = false;
        clearConnectedNotification();
    }

    void sendPhoneStatus() {
        if (!Prefs.phoneStatus(ctx)) return;
        try {
            JSONObject st = collectPhoneStatus();
            st.put("type", "phone_status");
            BluetoothSender.get(ctx).sendNow(st);
        } catch (Exception ignored) { }
    }

    void clearPhoneStatus() {
        try {
            JSONObject status = new JSONObject();
            status.put("type", "phone_status");
            status.put("disabled", true);
            BluetoothSender.get(ctx).sendNow(status);
        } catch (JSONException ignored) { }
    }

    /** The computer's battery is low or full. */
    private void batteryNotice(String event, int percent) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null || !Prefs.batteryAlerts(ctx)) return;
        boolean low = "low".equals(event);
        if (!low && !"full".equals(event)) return;
        nm.createNotificationChannel(new NotificationChannel("pc_battery", "Computer's battery", NotificationManager.IMPORTANCE_DEFAULT));
        nm.notify(BATTERY_ID, new Notification.Builder(ctx, "pc_battery")
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle(low ? Prefs.deviceName(ctx) + ": battery low" : Prefs.deviceName(ctx) + " is charged")
                .setContentText(low ? percent + "% left. Plug it in." : "You can unplug it.")
                .setAutoCancel(true)
                .setContentIntent(PendingIntent.getActivity(ctx, 8, new Intent(ctx, MainActivity.class), PendingIntent.FLAG_IMMUTABLE))
                .build());
    }

    void disablePhoneRing() {
        stopRinging();
    }

    private JSONObject collectPhoneStatus() throws JSONException {
        JSONObject j = new JSONObject();
        IntentFilter f = new IntentFilter(Intent.ACTION_BATTERY_CHANGED);
        Intent b = ctx.registerReceiver(null, f);
        if (b != null) {
            int level = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
            int scale = b.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
            int status = b.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
            if (level >= 0 && scale > 0) j.put("battery", Math.round(level * 100f / scale));
            boolean charging = status == BatteryManager.BATTERY_STATUS_CHARGING
                    || status == BatteryManager.BATTERY_STATUS_FULL;
            j.put("charging", charging);
        }
        Boolean hotspot = Hotspot.isOn(ctx);
        if (hotspot != null) j.put("hotspot", hotspot.booleanValue());
        try {
            TelephonyManager tm = (TelephonyManager) ctx.getSystemService(Context.TELEPHONY_SERVICE);
            if (tm != null && Build.VERSION.SDK_INT >= 28) {
                android.telephony.SignalStrength ss = tm.getSignalStrength();
                if (ss != null) j.put("signal", ss.getLevel());
            }
        } catch (SecurityException ignored) { }
        return j;
    }

    private void ringPhone() {
        silence();
        try {
            Uri alarm = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
            if (alarm == null) alarm = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
            if (alarm == null) alarm = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
            if (alarm != null) {
                ringing = RingtoneManager.getRingtone(ctx, alarm);
                if (ringing != null) {
                    if (Build.VERSION.SDK_INT >= 21) {
                        ringing.setAudioAttributes(new AudioAttributes.Builder()
                                .setUsage(AudioAttributes.USAGE_ALARM)
                                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                                .build());
                    }
                    if (Build.VERSION.SDK_INT >= 28) ringing.setLooping(true);
                    ringing.play();
                }
            }
        } catch (RuntimeException e) {
            android.util.Log.w("PhoneLink", "Couldn't play phone ringtone", e);
        }
        try {
            Vibrator v = (Vibrator) ctx.getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null) {
                long[] pattern = {0, 800, 400, 800, 400, 800};
                if (Build.VERSION.SDK_INT >= 26) v.vibrate(VibrationEffect.createWaveform(pattern, -1));
                else v.vibrate(pattern, -1);
            }
        } catch (RuntimeException e) {
            android.util.Log.w("PhoneLink", "Couldn't vibrate phone while ringing", e);
        }
        stopRing = this::stopRinging;
        main.postDelayed(stopRing, RING_MS);
        ringState(true, null);
        RingActivity.show(ctx);
    }

    boolean isRinging() { return stopRing != null; }

    /** Stopped on the phone, from the computer, or by itself: both popups close. Main thread. */
    void stopRinging() {
        silence();
        RingActivity.hide(ctx);
        ringState(false, null);
    }

    private void ringState(boolean on, String error) {
        try {
            JSONObject j = new JSONObject().put("type", "ring_state").put("on", on);
            if (error != null) j.put("error", error);
            BluetoothSender.get(ctx).sendNow(j);
        } catch (JSONException ignored) { }
    }

    private void silence() {
        if (stopRing != null) {
            main.removeCallbacks(stopRing);
            stopRing = null;
        }
        try {
            if (ringing != null) ringing.stop();
        } catch (RuntimeException e) {
            android.util.Log.w("PhoneLink", "Couldn't stop phone ringtone", e);
        }
        ringing = null;
        Vibrator vibrator = (Vibrator) ctx.getSystemService(Context.VIBRATOR_SERVICE);
        if (vibrator != null) {
            try {
                vibrator.cancel();
            } catch (SecurityException e) {
                android.util.Log.w("PhoneLink", "Couldn't stop phone vibration", e);
            }
        }
    }

}
