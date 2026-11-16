package com.notifybridge;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.net.wifi.p2p.WifiP2pConfig;
import android.net.wifi.p2p.WifiP2pManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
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
 *   2. otherwise Wi-Fi Direct: we ask over Bluetooth ("p2p_request"), the
 *      computer starts a private group and invites us ("p2p_offer"), we join
 *      (no prompt on Android 10+) and register with it
 * Bluetooth also carries the clipboard both ways.
 */
final class FastLink {

    private static final String CHANNEL = "transfers";
    private static final String REQUESTS = "requests";
    private static final int REQUEST_ID = 3999;
    static final String ACTION_ACCEPT = "com.notifybridge.ACCEPT";
    static final String ACTION_DECLINE = "com.notifybridge.DECLINE";
    private static final long ANSWER_WAIT_S = 60;
    private static final int PROGRESS_ID = 4000;
    private static final long JOIN_WAIT_MS = 60_000;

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
        final String name, mime;
        final long size;
        final boolean outgoing;
        volatile long done;
        volatile long startedAt, endedAt;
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
    }

    /** Files someone wants to send us, waiting for Accept / Decline. */
    static final class Request {
        final String from;
        final List<Transfer> files;
        final CountDownLatch answered = new CountDownLatch(1);
        volatile boolean accepted;

        Request(String from, List<Transfer> files) {
            this.from = from;
            this.files = files;
        }

        long bytes() {
            long b = 0;
            for (Transfer t : files) b += t.size;
            return b;
        }
    }

    private volatile Request request;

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

    private volatile long batchStartedAt, lastUi;
    private volatile String lastFromComputer = "";
    private volatile long lastFromComputerAt;
    private int notifId = 4100;

    private FastLink(Context ctx) {
        this.ctx = ctx;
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

    Transfer track(String name, String mime, long size, boolean outgoing) {
        boolean allDone = true;
        for (Transfer t : list) allDone &= t.finished();
        if (allDone) {
            list.clear();
            batchStartedAt = SystemClock.elapsedRealtime();
        }
        Transfer t = new Transfer(name, mime, size, outgoing);
        list.add(t);
        return t;
    }

    void incomingStarted() {
        phase = null;
        progress("Receiving from " + Prefs.deviceName(ctx), "Starting…", 0, true);
    }

    void moved(int n) {
        long now = SystemClock.elapsedRealtime();
        if (now - lastUi < 500) return;
        lastUi = now;
        long total = 0, done = 0;
        boolean out = false;
        for (Transfer t : list) {
            total += t.size;
            done += t.state == Transfer.State.DONE ? t.size : t.done;
            out |= t.outgoing;
        }
        double secs = Math.max(0.001, (now - batchStartedAt) / 1000.0);
        progress((out ? "Sending to " : "Receiving from ") + Prefs.deviceName(ctx),
                size(done) + " of " + size(total) + " · " + String.format(Locale.US, "%.0f Mbit/s", done * 8 / secs / 1e6),
                (int) (done * 100 / Math.max(1, total)), false);
    }

    void finished(Transfer t, boolean ok, String error) {
        t.connection = null;
        t.endedAt = SystemClock.elapsedRealtime();
        if (t.state != Transfer.State.CANCELED) {
            t.state = ok ? Transfer.State.DONE : Transfer.State.FAILED;
            if (!ok) t.error = error != null ? error : "transfer failed";
        }
        for (Transfer x : list) if (!x.finished()) return;
        // the whole batch is over
        phase = null;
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
                    t.error != null ? t.error : "", false);
        } else {
            done("Done · " + Prefs.deviceName(ctx), list.size() + " file" + (list.size() == 1 ? "" : "s")
                    + " · " + size(bytes), true);
        }
    }

    /** Stop everything that hasn't finished. */
    void cancelAll() {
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
    }

    // ------------------------------------------------------- accept first --

    Request pendingRequest() { return request; }

    /**
     * Someone wants to send us files: ask (heads-up notification with Accept /
     * Decline, and the transfer screen) and wait for the answer. Nothing is
     * transferred until it's accepted; no answer in a minute means no.
     */
    boolean askToReceive(String from, List<Transfer> files) {
        Request r = new Request(from, files);
        request = r;
        phase = null;
        postRequest(r);
        boolean answered;
        try {
            answered = r.answered.await(ANSWER_WAIT_S, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            answered = false;
        }
        if (request == r) request = null;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(REQUEST_ID);
        boolean ok = answered && r.accepted;
        if (!ok) {
            for (Transfer t : files) {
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
                .setContentTitle(r.from + " wants to send you " + what)
                .setContentText(size(r.bytes()) + " · tap Accept to start")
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

    void sendFiles(List<OutFile> files) {
        for (OutFile f : files) f.transfer = track(f.name, f.mime, f.size, true);
        phase = "Looking for " + Prefs.deviceName(ctx) + "…";
        progress("Sending to " + Prefs.deviceName(ctx), phase, 0, true);
        FileTransfer ft = FileTransfer.get(ctx);
        ft.start();
        new Thread(() -> {
            // Hash the files (for the computer's checksum check) while we look for it.
            Thread hashing = new Thread(() -> {
                for (OutFile f : files) f.sha256 = FileTransfer.sha256(f);
            }, "hash-files");
            hashing.start();
            FileTransfer.Peer pc = ft.findPc(1500);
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
            ft.send(pc, files);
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
        FileTransfer.Peer pc = ft.findPc(1500);
        if (pc != null || !wanted.getAsBoolean()) return pc;
        return viaWifiDirect(reason, wanted);
    }

    String reachError() { return joinError; }

    /** No shared network: ask the computer for Wi-Fi Direct and wait until we've joined it. */
    private FileTransfer.Peer viaWifiDirect(String reason, BooleanSupplier wanted) {
        boolean forFiles = "files".equals(reason);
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
            joinError = Prefs.deviceName(ctx) + " didn't start Wi-Fi Direct";
        }
        return joinedPc;
    }

    // ------------------------------------------------------ from Bluetooth --

    /** A message from the computer over Bluetooth. */
    void onControl(JSONObject msg) {
        switch (msg.optString("type")) {
            case "pc_hello":
                rememberComputer(msg);
                break;
            case "p2p_offer":
                main.post(() -> join(msg));
                break;
            case "p2p_close":
                joinedPc = null;
                leaveGroup();
                break;
            case "clipboard":
                setClipboard(msg.optString("text"));
                break;
            case "call_action":
                CallRelay.act(ctx, msg.optString("key"), msg.optString("action"));
                break;
            case "remote_status":
                RemoteControl.get(ctx).onStatus(msg);
                break;
            case "mirror_request":   // "Phone screen" on the computer
                main.post(() -> MirrorService.ask(ctx));
                break;
            case "mirror_stop":
                main.post(() -> ctx.stopService(new android.content.Intent(ctx, MirrorService.class)));
                break;
            case "phone_input":
                PhoneControlService.handle(msg);
                break;
        }
    }

    private void rememberComputer(JSONObject msg) {
        List<String> ips = new ArrayList<>();
        JSONArray a = msg.optJSONArray("ips");
        if (a != null) for (int i = 0; i < a.length(); i++) ips.add(a.optString(i));
        Prefs.setComputer(ctx, msg.optString("fingerprint"), msg.optInt("port", FileTransfer.PORT), ips);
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
    void sendClipboard(String text) {
        if (text == null || text.trim().isEmpty()) return;
        if (text.equals(lastFromComputer) && SystemClock.elapsedRealtime() - lastFromComputerAt < 15_000) {
            return; // it just came from the computer: don't send it back
        }
        JSONObject j = new JSONObject();
        try {
            j.put("type", "clipboard");
            j.put("text", text.length() > 100_000 ? text.substring(0, 100_000) : text);
        } catch (JSONException e) {
            return;
        }
        BluetoothSender.get(ctx).sendNow(j);
    }

    private void setClipboard(String text) {
        if (text == null || text.isEmpty() || !Prefs.clipboardSync(ctx)) return;
        lastFromComputer = text;
        lastFromComputerAt = SystemClock.elapsedRealtime();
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
        post(PROGRESS_ID, builder(ok ? android.R.drawable.stat_sys_upload_done : android.R.drawable.stat_notify_error,
                title, text).setOngoing(false).setAutoCancel(true));
    }

    void received(Transfer t) {
        if (t.savedAs == null) return;
        Intent view = new Intent(Intent.ACTION_VIEW).setDataAndType(t.savedAs, t.mime)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        int id = notifId++;
        post(id, builder(android.R.drawable.stat_sys_download_done, "Received from " + Prefs.deviceName(ctx), t.name)
                .setAutoCancel(true)
                .setContentIntent(PendingIntent.getActivity(ctx, id, view,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT)));
    }

    // -------------------------------------------------------------- helpers --

    static String size(long b) {
        if (b < 1024) return b + " B";
        if (b < 1 << 20) return String.format(Locale.US, "%.0f KB", b / 1024.0);
        if (b < 1L << 30) return String.format(Locale.US, "%.1f MB", b / 1048576.0);
        return String.format(Locale.US, "%.2f GB", b / 1073741824.0);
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
}
