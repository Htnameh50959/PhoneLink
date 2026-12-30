package com.notifybridge;

import android.Manifest;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.function.Consumer;
import java.util.concurrent.LinkedBlockingDeque;
import java.util.concurrent.TimeUnit;

/**
 * Keeps one RFCOMM connection to the chosen computer and writes queued
 * messages to it as newline-delimited JSON. Reconnects automatically.
 */
final class BluetoothSender {

    /** Must match SERVICE_UUID in desktop/phone_notify_receiver.py */
    static final UUID SERVICE_UUID = UUID.fromString("8f3d6a2e-4c1b-4b7e-9a51-2f6c0d9e7b13");
    /** Session protocol: 2 adds the HMAC-SHA256 key handshake and capabilities. */
    static final int PROTOCOL = 2;

    enum State { IDLE, CONNECTING, CONNECTED, OFFLINE }

    /** A notification that reached the computer, for the "Recently sent" list. */
    static final class Sent {
        final String app, title, text;
        final long time;

        Sent(String app, String title, String text, long time) {
            this.app = app;
            this.title = title;
            this.text = text;
            this.time = time;
        }
    }

    private static final int MAX_QUEUE = 200;
    private static final int MAX_RECENT = 15;
    private static final long RETRY_WHEN_OFFLINE_MS = 30_000;

    private static BluetoothSender instance;

    static synchronized BluetoothSender get(Context context) {
        if (instance == null) instance = new BluetoothSender(context.getApplicationContext());
        return instance;
    }

    private final Context ctx;
    private final LinkedBlockingDeque<JSONObject> queue = new LinkedBlockingDeque<>();
    /** Notifications waiting for Bluetooth while the internet link is in use. */
    private final ArrayDeque<JSONObject> held = new ArrayDeque<>();
    private final ArrayDeque<Sent> recent = new ArrayDeque<>();
    private final Object wake = new Object();
    private Thread worker;
    private Thread keeper;

    /*
     * Connecting holds this object's lock for as long as the radio tries (many seconds when the
     * computer is away). So nothing the screen calls may wait for that lock: Android shows a
     * black screen while the app can't draw. "threads" guards only the starting of threads.
     */
    private final Object threads = new Object();
    private volatile BluetoothSocket socket;
    private volatile BluetoothSocket connecting;
    private OutputStream out;
    private volatile String connectedAddress;
    /** Close what is open before connecting again: another computer or key was chosen. */
    private volatile boolean renew;

    private volatile State state = State.IDLE;
    private volatile String lastError;
    private volatile int sentCount;
    private volatile int changeCounter; // bumps whenever the recent list changes
    private volatile boolean reconnectSuppressed;
    private volatile boolean sessionAuthenticated;
    /** This connection: the computer asked for the key; it said hello; when it began. */
    private volatile boolean challenged, greeted;
    private volatile long connectedAt;
    private volatile String lastNonce;
    /** Keys this computer refused since it last accepted one, and: connecting again with another. */
    private final java.util.Set<String> triedKeys = java.util.Collections.synchronizedSet(new java.util.HashSet<>());
    private volatile boolean changingKey;

    private BluetoothSender(Context ctx) {
        this.ctx = ctx;
        reconnectSuppressed = Prefs.stayAway(ctx);
    }

    /** Remembered, or the computer's next call would undo "Disconnect" once Android closed the app. */
    private void stayAway(boolean on) {
        reconnectSuppressed = on;
        if (Prefs.stayAway(ctx) != on) Prefs.setStayAway(ctx, on);
    }

    /** No computer here (Presence): stop trying. Notifications are caught up on when it's back. */
    void rest() {
        queue.clear();
        synchronized (held) {
            held.clear();
        }
        wakeUp();
        stopConnecting();
    }

    // ------------------------------------------------------------- status --
    /** Connected by any route: Bluetooth, or the same Wi-Fi or the internet while that is out of range. */
    State state() { return RemoteLink.get(ctx).active() ? State.CONNECTED : state; }
    boolean bluetoothUp() { return state == State.CONNECTED; }
    /** Connected, and the computer accepted us. Until then another route stays in use. */
    boolean bluetoothReady() { return bluetoothUp() && linkUp() && open(); }
    /** The person tapped Disconnect (or the computer refused us): stay away until asked. */
    boolean suppressed() { return reconnectSuppressed; }
    /** The link that just came up is the computer calling, not our own attempt. */
    boolean called() {
        return Delivery.called(connecting != null,
                attemptedAt == 0 ? Long.MAX_VALUE : android.os.SystemClock.elapsedRealtime() - attemptedAt);
    }
    private volatile long attemptedAt;      // our last attempt began or ended
    /** Wi-Fi or the internet just came up: send what is waiting. */
    void routeUp() {
        if (!RemoteLink.get(ctx).overInternet()) releaseHeld();
        wakeUp();
    }
    String lastError() { return lastError; }
    int sentCount() { return sentCount; }
    int waiting() {
        synchronized (held) {
            return queue.size() + held.size();
        }
    }
    /** The background service belongs up: there is a computer, and the person didn't disconnect. */
    boolean stayAlive() {
        return Delivery.stayAlive(Prefs.deviceAddress(ctx) != null, Prefs.backgroundConnection(ctx), reconnectSuppressed, Presence.resting());
    }
    int changeCounter() { return changeCounter; }

    List<Sent> recent() {
        synchronized (recent) {
            return new ArrayList<>(recent);
        }
    }

    void clearRecent() {
        synchronized (recent) {
            recent.clear();
        }
        changeCounter++;
    }

    // ------------------------------------------------------------ actions --
    void send(JSONObject message) {
        if (Presence.resting()) return;     // caught up on when the computer is back
        if (!deliveryEnabled(message)) return;
        if ("notification_removed".equals(message.optString("type"))) forgetHeld(message.optString("key"));
        if (hold(message)) return;
        while (queue.size() >= MAX_QUEUE) queue.pollFirst(); // drop oldest
        queue.offerLast(message);
        ensureWorker();
        wakeUp();
    }

    /** Puts a notification aside while only the internet link is up. False: send it now. */
    private boolean hold(JSONObject message) {
        if (!Delivery.waitsForBluetooth("notification".equals(message.optString("type")), message.optBoolean("test"),
                RemoteLink.get(ctx).overInternet(), bluetoothUp())) return false;
        synchronized (held) {
            while (held.size() >= MAX_QUEUE) held.pollFirst();
            held.offerLast(message);
        }
        if (bluetoothUp()) releaseHeld();   // came up just now
        return true;
    }

    /** Dismissed on the phone before it could be sent. */
    private void forgetHeld(String key) {
        synchronized (held) {
            held.removeIf(m -> key.equals(m.optString("key")));
        }
    }

    private void releaseHeld() {
        synchronized (held) {
            if (held.isEmpty()) return;
            queue.addAll(held);
            held.clear();
        }
        ensureWorker();
        wakeUp();
    }

    /** Send ahead of queued notifications (control messages for the fast link, clipboard). */
    void sendNow(JSONObject message) {
        if (Presence.resting()) Presence.active(ctx);     // shared from the phone just now
        queue.offerFirst(message);
        ensureWorker();
        wakeUp();
    }

    /**
     * Remote control (pointer, keys, commands): send now or not at all. Never
     * queued: a click or "shut down" replayed minutes later would be wrong.
     */
    boolean sendLive(JSONObject message) {
        if (!deliveryEnabled(message)) return false;
        RemoteLink internet = RemoteLink.get(ctx);
        if (internet.active()) return internet.send(message);
        // Our lock is held for seconds while we try a computer that is out of range;
        // don't make a tap wait for that when the internet link is on its way.
        if (internet.configured() && internet.wanted() && !bluetoothUp()) return false;
        // Ask the socket, not the state flag: the flag can lag behind a link that
        // works (a reconnect racing the sender's "offline"), and then every call
        // and remote reply would be dropped while notifications still go through.
        if (!linkUp() || !open()) return false;
        try {
            write(message);
            return true;
        } catch (IOException | SecurityException e) {
            synchronized (this) { closeSocket(); }
            fail(e);
            return false;
        }
    }

    /** The computer listens to us now (see Delivery.open). */
    private boolean open() {
        return Delivery.open(challenged, sessionAuthenticated, greeted,
                android.os.SystemClock.elapsedRealtime() - connectedAt);
    }

    /** "pc_hello" arrived. */
    void greeted() {
        if (RemoteLink.get(ctx).active() || !bluetoothUp()) return;   // that was the internet link's
        greeted = true;
        wakeUp();
    }

    /** Connect if needed, and don't send anything before the computer listens. For the worker only. */
    private void awaitOpen() throws IOException {
        BluetoothSocket s;
        synchronized (this) {
            ensureConnected();
            s = socket;
        }
        long end = android.os.SystemClock.elapsedRealtime() + 10_000;
        while (!open()) {
            if (reconnectSuppressed || socket != s) throw new IOException("Disconnected");
            if (android.os.SystemClock.elapsedRealtime() > end) throw new IOException("The computer didn't accept the key");
            pause(200);
        }
    }

    /**
     * An open connection isn't a yes: the computer may still refuse this phone.
     * Null once it accepted us, otherwise why not.
     */
    private String awaitAnswer() {
        long end = android.os.SystemClock.elapsedRealtime() + 12_000;
        while (true) {
            if (reconnectSuppressed || (!linkUp() && !changingKey)) return lastError == null ? "The computer hung up" : lastError;
            if (linkUp() && open()) return null;
            if (android.os.SystemClock.elapsedRealtime() > end) return "The computer didn't accept the key";
            pause(200);
        }
    }

    /**
     * An empty line: nothing for the computer to do, but it keeps the Bluetooth
     * link out of power saving ("sniff"), where every message waits up to a few
     * hundred ms for the radio to wake. Only while Remote PC is on screen.
     */
    boolean sendKeepAwake() {
        if (RemoteLink.get(ctx).active()) return true;
        if (!linkUp()) return false;
        try {
            synchronized (this) {
                ensureConnected();
                out.write('\n');
                out.flush();
            }
            return true;
        } catch (IOException | SecurityException e) {
            return false;
        }
    }

    /** A socket to the chosen computer is open (write() won't have to connect first). */
    private boolean linkUp() {
        String address = Prefs.deviceAddress(ctx);
        BluetoothSocket s = socket;
        return !reconnectSuppressed && !renew && s != null && s.isConnected()
                && address != null && address.equals(connectedAddress);
    }

    /** A notification that went over Wi-Fi Direct instead: still count it and list it. */
    void noteSent(JSONObject message) {
        remember(message);
    }

    /**
     * Stay connected so the computer can reach the phone (to send files and
     * clipboard): reconnect after a drop, backing off while the computer is away.
     */
    void keepConnected() {
        if (Presence.resting()) return;
        Presence.watch(ctx);
        RemoteLink.get(ctx).start();
        synchronized (threads) {
            if (keeper == null || !keeper.isAlive()) startKeeper();
        }
    }

    private void startKeeper() {
        keeper = new Thread(() -> {
            long backoff = 10_000;
            while (!Presence.resting()) {
                pause(backoff);
                if (Presence.resting()) return;
                if (reconnectSuppressed || !Prefs.backgroundConnection(ctx) || Prefs.deviceAddress(ctx) == null
                        || state == State.CONNECTED) {
                    backoff = 10_000;
                    continue;
                }
                synchronized (BluetoothSender.this) {
                    try {
                        ensureConnected();
                        backoff = 10_000;
                    } catch (IOException | SecurityException e) {
                        closeSocket();
                        fail(e);
                        // don't wait minutes once the computer is back
                        backoff = Math.min(backoff * 2, 60_000);
                    }
                }
            }
        }, "bt-keeper");
        keeper.setDaemon(true);
        keeper.start();
    }

    /**
     * Connect by ourselves (Bluetooth just came on, or the computer's link came
     * up): only to the chosen computer, only if the person didn't disconnect.
     */
    void autoConnect() {
        if (reconnectSuppressed || Prefs.deviceAddress(ctx) == null || !Prefs.backgroundConnection(ctx)
                || state == State.CONNECTED || Presence.resting()) return;
        connectNow(null);
    }

    /** Skip the 30-second wait and try right away (also connects with nothing queued). */
    void connectNow() {
        Presence.active(ctx);
        stayAway(false);
        if (!queue.isEmpty()) {
            ensureWorker();
            wakeUp();
            return;
        }
        connectNow(null);
    }

    void connectNow(Consumer<String> completion) {
        if (completion != null) Presence.active(ctx);
        boolean auto = completion == null && reconnectSuppressed;
        if (auto) return; // autoConnect() must not undo "Disconnect"
        stayAway(false);
        new Thread(() -> {
            String error = null;
            synchronized (this) {
                for (int attempt = 0; attempt < 3; attempt++) {
                    try {
                        ensureConnected();
                        error = null;
                        break;
                    } catch (IOException e) {
                        closeSocket();
                        fail(e);
                        error = e.getMessage();
                        if (attempt < 2) {
                            try {
                                Thread.sleep(750L * (attempt + 1));
                            } catch (InterruptedException interrupted) {
                                Thread.currentThread().interrupt();
                                break;
                            }
                        }
                    } catch (SecurityException e) {
                        closeSocket();
                        fail(e);
                        error = e.getMessage();
                        break;
                    }
                }
            }
            if (completion != null) completion.accept(error == null ? awaitAnswer() : error);
        }, "bt-connect").start();
    }

    /** Called when the user picks a different computer. */
    void reset() {
        stayAway(false);
        renew = true;
        stopConnecting();
        RemoteLink.get(ctx).disconnect();
        state = State.IDLE;
        lastError = null;
        FastLink.get(ctx).clearConnectedNotification();
    }

    /** Close the current session without forgetting or changing the saved computer. */
    void disconnect() {
        stayAway(true);
        stopConnecting();
        RemoteLink.get(ctx).disconnect();
        state = State.OFFLINE;
        lastError = "Disconnected";
        new Thread(() -> {
            synchronized (this) {
                if (!reconnectSuppressed) return;   // connecting again already
                closeSocket();
                state = State.OFFLINE;
                lastError = "Disconnected";
            }
        }, "bt-hangup").start();
        FastLink.get(ctx).clearConnectedNotification();
    }

    /** Gives up an attempt that is under way, so its lock is free soon. */
    private void stopConnecting() {
        BluetoothSocket s = connecting;
        if (s == null) return;
        new Thread(() -> {
            try { s.close(); } catch (IOException ignored) { }
        }, "bt-stop").start();
    }

    // ------------------------------------------------------------- worker --
    private void ensureWorker() {
        synchronized (threads) {
            if (worker == null || !worker.isAlive()) {
                worker = new Thread(this::loop, "bt-sender");
                worker.setDaemon(true);
                worker.start();
            }
        }
    }

    private void wakeUp() {
        synchronized (wake) {
            wake.notifyAll();
        }
    }

    private void pause(long ms) {
        synchronized (wake) {
            try {
                wake.wait(ms);
            } catch (InterruptedException ignored) {
            }
        }
    }

    private void loop() {
        while (!Presence.resting()) {
            JSONObject msg;
            try {
                msg = queue.pollFirst(1, TimeUnit.MINUTES);
            } catch (InterruptedException e) {
                return;
            }
            if (msg == null) continue;

            boolean sent = false;
            for (int attempt = 1; attempt <= 3 && !sent; attempt++) {
                if (!deliveryEnabled(msg)) {
                    sent = true;
                    break;
                }
                if (hold(msg)) {
                    msg = null;
                    break;
                }
                try {
                    RemoteLink internet = RemoteLink.get(ctx);
                    if (!internet.active() || (internet.overInternet() && "notification".equals(msg.optString("type")) && !msg.optBoolean("test"))) {
                        awaitOpen();
                        write(msg);
                    }
                    else if (!internet.send(msg)) throw new IOException("The internet link dropped");
                    sent = true;
                } catch (IOException | SecurityException e) {
                    synchronized (this) { closeSocket(); }
                    note(e);
                    lastError = e.getMessage();
                    pause(1500L * attempt);
                }
            }
            if (msg == null) continue;
            if (sent) {
                noteDelivered(msg);
                remember(msg);
            } else {
                if (Presence.resting()) return;
                // Computer is probably off or the receiver isn't running. Keep the message and wait.
                queue.offerFirst(msg);
                // Another thread (the keeper, a call) may have reconnected while we
                // waited between attempts: don't mark a working link offline.
                boolean offline;
                synchronized (this) {
                    offline = socket == null;
                    if (offline) state = State.OFFLINE;
                }
                if (offline) {
                    FastLink.get(ctx).clearConnectedNotification();
                    pause(RETRY_WHEN_OFFLINE_MS);
                }
            }
        }
    }

    private void noteDelivered(JSONObject msg) {
        long at = "notification".equals(msg.optString("type")) ? msg.optLong("time") : 0;
        if (at > Prefs.lastDelivered(ctx)) Prefs.setLastDelivered(ctx, at);
    }

    private void remember(JSONObject msg) {
        if (!deliveryEnabled(msg) || !Prefs.recentHistory(ctx)
                || !"notification".equals(msg.optString("type"))) return;
        sentCount++;
        synchronized (recent) {
            recent.addFirst(new Sent(msg.optString("app"), msg.optString("title"),
                    msg.optString("text"), System.currentTimeMillis()));
            while (recent.size() > MAX_RECENT) recent.removeLast();
        }
        changeCounter++;
    }

    private boolean deliveryEnabled(JSONObject message) {
        switch (message.optString("type")) {
            case "notification":
                return Prefs.enabled(ctx);   // over the internet they wait: see hold()
            case "clipboard":
                return Prefs.sendText(ctx);
            case "clipboard_image":
                return Prefs.sendPictures(ctx);
            case "phone_status":
                return Prefs.phoneStatus(ctx) || message.optBoolean("disabled");
            case "call":
                return Prefs.calls(ctx) || "ended".equals(message.optString("state"));
            default:
                return true;
        }
    }

    private void fail(Exception e) {
        note(e);
        state = State.OFFLINE;
        lastError = e.getMessage();
        RemoteLink.get(ctx).start();
        FastLink.get(ctx).clearConnectedNotification();
    }

    private void note(Exception e) {
        if (reconnectSuppressed || renew) return;     // disconnected on purpose, or another computer was chosen
        if (RemoteLink.get(ctx).active()) return;      // connected anyway
        String text = "Couldn't reach " + Prefs.deviceName(ctx) + " over Bluetooth: " + e.getMessage() + paired();
        String why = LogText.explain(e.getMessage());
        ErrorLog.add(ctx, why.isEmpty() ? text : text + "\n    " + why);
    }

    /** Whether Android still has the pairing: the first thing to know when connecting fails. */
    private String paired() {
        try {
            String address = Prefs.deviceAddress(ctx);
            if (address == null) return "";
            int bond = ctx.getSystemService(BluetoothManager.class).getAdapter().getRemoteDevice(address).getBondState();
            return bond == BluetoothDevice.BOND_BONDED ? " [paired in Bluetooth settings]" : " [NOT paired in Bluetooth settings]";
        } catch (RuntimeException e) {
            return "";
        }
    }

    private synchronized void write(JSONObject msg) throws IOException {
        ensureConnected();
        out.write((msg.toString().replace('\n', ' ') + "\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
    }

    private void ensureConnected() throws IOException {
        if (reconnectSuppressed) throw new IOException("Disconnected");
        String address = Prefs.deviceAddress(ctx);
        if (address == null) throw new IOException("No computer chosen");
        if (renew) {
            renew = false;
            closeSocket();
        }

        if (socket != null && socket.isConnected() && address.equals(connectedAddress)) {
            state = State.CONNECTED; // heal a flag that fell behind the live socket
            return;
        }
        closeSocket();

        if (Build.VERSION.SDK_INT >= 31) {
            if (ctx.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                    != PackageManager.PERMISSION_GRANTED) {
                throw new IOException("Bluetooth connect permission not granted");
            }
            if (ctx.checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN)
                    != PackageManager.PERMISSION_GRANTED) {
                throw new IOException("Bluetooth scan permission not granted");
            }
        }
        BluetoothManager bm = ctx.getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = bm == null ? null : bm.getAdapter();
        if (adapter == null) throw new IOException("This phone has no Bluetooth");
        if (!adapter.isEnabled()) throw new IOException("Bluetooth is off");
        adapter.cancelDiscovery();
        state = State.CONNECTING;
        BluetoothDevice device = adapter.getRemoteDevice(address);
        BluetoothSocket s = device.createRfcommSocketToServiceRecord(SERVICE_UUID);
        attemptedAt = android.os.SystemClock.elapsedRealtime();
        connecting = s;
        try {
            s.connect();
        } catch (IOException | SecurityException e) {
            try {
                s.close();
            } catch (IOException closeError) {
                e.addSuppressed(closeError);
            }
            throw e;
        } finally {
            attemptedAt = android.os.SystemClock.elapsedRealtime();
            connecting = null;
        }
        socket = s;
        out = s.getOutputStream();
        connectedAddress = address;
        state = State.CONNECTED;
        lastError = null;
        sessionAuthenticated = challenged = greeted = false;
        connectedAt = android.os.SystemClock.elapsedRealtime();
        changingKey = false;
        ErrorLog.add(ctx, "Bluetooth connection to " + Prefs.deviceName(ctx) + " opened");
        watchForDisconnect(s);

        // Introduce ourselves so the computer can show which phone connected.
        try {
            out.write((hello() + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (JSONException ignored) {
        }
        releaseHeld();
    }

    /** Who this phone is and what it can do. */
    JSONObject hello() throws JSONException {
        JSONObject hello = new JSONObject();
        hello.put("type", "hello");
        hello.put("protocol", PROTOCOL);
        hello.put("app", "2.0");
        hello.put("android", Build.VERSION.RELEASE);
        hello.put("phone", Prefs.phoneName(ctx));
        hello.put("model", Prefs.model());   // stays the same when the phone is renamed
        hello.put("auth", true);
        org.json.JSONArray capabilities = new org.json.JSONArray();
        for (String capability : new String[]{"notifications", "clipboard_text",
                "clipboard_image", "files", "ring", "media", "links", "screen",
                "remote", "calls", "status", "auth", "ping", "mirror_quality", "rotate",
                "phone_api", "camera", "extension", "collab", "p2p_host", "terminal", "pc_files", "phone_api_tunnel",
                "remote_access", "hotspot", "open_transfer"}) {
            capabilities.put(capability);
        }
        hello.put("capabilities", capabilities);
        // Who we are for file transfers, and where the computer can reach us.
        FileTransfer ft = FileTransfer.get(ctx);
        ft.start();
        hello.put("fingerprint", ft.fingerprint());
        hello.put("port", ft.port());
        hello.put("ips", new org.json.JSONArray(FileTransfer.localIps()));
        return hello;
    }

    /**
     * Messages from the computer (Wi-Fi Direct invitations, clipboard); a
     * finished read means it hung up.
     */
    private void watchForDisconnect(BluetoothSocket s) {
        Thread t = new Thread(() -> {
            try {
                BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
                String line;
                while ((line = in.readLine()) != null) {
                    try {
                        FastLink.get(ctx).onControl(new JSONObject(line));
                    } catch (JSONException ignored) {
                    }
                }
            } catch (IOException ignored) {
            }
            synchronized (BluetoothSender.this) {
                if (socket == s) {
                    closeSocket();
                    state = State.IDLE;
                    if (!reconnectSuppressed) lastError = "Computer disconnected";   // else it said why
                    ErrorLog.add(ctx, "Bluetooth connection to " + Prefs.deviceName(ctx) + " ended");
                    if (!reconnectSuppressed) RemoteLink.get(ctx).bluetoothLost();
                    FastLink.get(ctx).clearConnectedNotification();
                }
            }
            wakeUp(); // the keeper reconnects
        }, "bt-watch");
        t.setDaemon(true);
        t.start();
    }

    private void closeSocket() {
        if (socket != null) {
            try { socket.close(); } catch (IOException ignored) { }
        }
        socket = null;
        out = null;
        connectedAddress = null;
        sessionAuthenticated = false;
        lastNonce = null;
        if (state == State.CONNECTED) state = State.IDLE;
    }

    // --------------------------------------------------------- session key --
    /**
     * Answer the computer's challenge with HMAC-SHA256 over the pairing secret,
     * bound to the computer's Bluetooth address (so it cannot be replayed for
     * another computer) and to the challenge nonce.
     */
    void answerChallenge(JSONObject challenge) {
        challenged = true;
        String secret = Prefs.pairingSecret(ctx);
        String nonce = challenge.optString("nonce");
        if (secret == null || secret.length() != 64) {
            suppressReconnect("This computer requires a session key: pair again with its QR code");
            return;
        }
        if (nonce.isEmpty()) {
            suppressReconnect("The computer sent an empty authentication challenge");
            return;
        }
        String address = Prefs.deviceAddress(ctx);
        String mac = hmacHex(secret, "phonelink-auth-v1|" + nonce + "|"
                + (address == null ? "" : address.toUpperCase(Locale.US)));
        if (mac == null) {
            suppressReconnect("The saved session key is damaged: pair again");
            return;
        }
        try {
            JSONObject reply = new JSONObject();
            reply.put("type", "auth_response");
            reply.put("v", 1);
            reply.put("nonce", nonce);
            reply.put("mac", mac);
            lastNonce = nonce;
            // Not through the queue: what is in there waits for this.
            if (linkUp()) write(reply);
        } catch (JSONException | IOException ignored) {   // gone again: the next connection asks anew
        }
    }

    /** The computer proved it holds the same key, so both sides are authenticated. */
    void acceptSession(JSONObject message) {
        String secret = Prefs.pairingSecret(ctx);
        String nonce = lastNonce;
        String expected = secret == null || nonce == null ? null
                : hmacHex(secret, "phonelink-auth-v1-pc|" + nonce);
        if (expected == null || !expected.equalsIgnoreCase(message.optString("mac"))) {
            suppressReconnect("The computer could not prove the session key");
            return;
        }
        sessionAuthenticated = true;
        triedKeys.clear();
        lastError = null;
        wakeUp();
    }

    boolean authenticated() {
        return sessionAuthenticated;
    }

    /** The computer said no. It may be running its other system, which has a key of its own. */
    void refused(String why) {
        ErrorLog.add(ctx, Prefs.deviceName(ctx) + " refused this phone: " + why);
        String key = Prefs.pairingSecret(ctx);
        if (key != null && why.startsWith("wrong session key")) {
            triedKeys.add(key);
            if (Prefs.nextPairingSecret(ctx, triedKeys)) {
                changingKey = true;
                reconnectNow();
                return;
            }
        }
        triedKeys.clear();      // the next attempt starts over
        changingKey = false;
        suppressReconnect(why);
    }

    /** Stop retrying until the user connects or pairs again, and say why. */
    void suppressReconnect(String why) {
        stayAway(true);
        lastError = why;
        state = State.OFFLINE;
        FastLink.get(ctx).sessionFailed(why);
        FastLink.get(ctx).clearConnectedNotification();
    }

    /** The computer asked us to drop the link and come back (a real reconnect test). */
    void reconnectNow() {
        sessionAuthenticated = false;
        stayAway(false);
        renew = true;
        state = State.IDLE;
        FastLink.get(ctx).clearConnectedNotification();
        wakeUp();
        connectNow();
    }

    private static String hmacHex(String secretHex, String message) {
        try {
            if (secretHex == null || secretHex.length() != 64) return null;
            byte[] key = new byte[32];
            for (int i = 0; i < key.length; i++) {
                key[i] = (byte) Integer.parseInt(secretHex.substring(i * 2, i * 2 + 2), 16);
            }
            javax.crypto.Mac mac = javax.crypto.Mac.getInstance("HmacSHA256");
            mac.init(new javax.crypto.spec.SecretKeySpec(key, "HmacSHA256"));
            byte[] digest = mac.doFinal(message.getBytes(StandardCharsets.UTF_8));
            StringBuilder text = new StringBuilder(digest.length * 2);
            for (byte value : digest) text.append(String.format(Locale.US, "%02x", value));
            return text.toString();
        } catch (Exception error) {
            return null;
        }
    }
}
