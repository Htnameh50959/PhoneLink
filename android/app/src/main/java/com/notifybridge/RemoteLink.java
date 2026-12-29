package com.notifybridge;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The computer over the internet, while Bluetooth is out of range: the same
 * messages as Bluetooth ({@link BluetoothSender} picks the route), so every
 * feature works, except Wi-Fi Direct. It stays connected in the background like
 * Bluetooth does, and hangs up as soon as Bluetooth is back.
 *
 * The key and the relay Worker's address arrive over Bluetooth ("remote_access").
 */
final class RemoteLink {

    private static final String TAG = "RemoteLink";
    private static final Pattern RELAY = Pattern.compile("https://([a-z0-9.-]+\\.workers\\.dev)");
    /** Only make sense over Bluetooth: its own handshake, and Wi-Fi Direct. */
    private static final Set<String> BLUETOOTH_ONLY = new HashSet<>(Arrays.asList("auth_response", "auth_challenge",
            "auth_ok", "auth_failed", "session_reconnect", "remote_access", "p2p_request", "p2p_hosted",
            "p2p_host_failed", "p2p_failed", "p2p_offer", "p2p_host_request", "p2p_joined", "p2p_close"));
    private static final long WANT_MS = 20_000;
    /** Bluetooth gets this long to connect before we use the internet. */
    private static final long BLUETOOTH_FIRST_MS = 4000;
    private static final long PING_MS = 15_000, BACKGROUND_PING_MS = 45_000, PONG_WAIT_MS = 10_000;
    private static final long MAX_BACKOFF_MS = 15_000, BACKGROUND_BACKOFF_MS = 5 * 60_000;
    /** Without the computer for this long, drop the "Reconnecting" notice. */
    private static final long GIVE_UP_NOTICE_MS = 30 * 60_000;
    private static final byte ACK = 1;
    private static final int WINDOW = 1 << 20, LIVE_WINDOW = 128 * 1024;   // files; live pictures

    private static RemoteLink instance;

    static synchronized RemoteLink get(Context c) {
        if (instance == null) instance = new RemoteLink(c.getApplicationContext());
        return instance;
    }

    private final Context ctx;
    private Thread keeper;
    private volatile long wantedUntil;
    private volatile long retryAt, heardAt, lostAt;
    private final Object wake = new Object();
    private volatile RelaySocket control;
    private volatile String error;
    private ServerSocket filesDoor, screenDoor;

    private RemoteLink(Context ctx) {
        this.ctx = ctx;
    }

    // ------------------------------------------------------------------- state --

    boolean configured() { return Prefs.remoteKey(ctx) != null; }
    boolean active() { return control != null; }
    String error() { return error; }
    /** PhoneLink is open on this phone (the computer doesn't lock itself meanwhile). */
    boolean wanted() { return SystemClock.elapsedRealtime() < wantedUntil; }

    /** Stay connected with the app closed, as with Bluetooth. */
    private boolean background() {
        return configured() && Prefs.backgroundConnection(ctx) && !BluetoothSender.get(ctx).suppressed();
    }

    /** Connected, or lost a moment ago and trying: keep the background service. */
    boolean holding() {
        return active() || (background() && SystemClock.elapsedRealtime() - lostAt < GIVE_UP_NOTICE_MS);
    }

    private boolean bluetooth() { return BluetoothSender.get(ctx).bluetoothUp(); }

    /** "remote_access" from the computer, over Bluetooth only. */
    void onInvitation(JSONObject msg) {
        if (!msg.optBoolean("enabled")) {
            Prefs.clearRemote(ctx);
            hangUp();
            return;
        }
        String relay = msg.optString("relay");
        if (RelayCrypto.unhex(msg.optString("key")) == null || !RELAY.matcher(relay).matches()) return;
        Prefs.setRemote(ctx, msg.optString("key"), relay);
        start();
    }

    /** PhoneLink is open: call every few seconds while it is. */
    void want() { want(BLUETOOTH_FIRST_MS); }

    /** "Connect now", after Bluetooth has had its turn. */
    void connectNow() { want(0); }

    private void want(long bluetoothFirst) {
        boolean fresh = !wanted();
        wantedUntil = SystemClock.elapsedRealtime() + WANT_MS;
        if (fresh || bluetoothFirst == 0) {
            retryAt = Math.min(retryAt, SystemClock.elapsedRealtime() + bluetoothFirst);
            wakeKeeper();
        }
        start();
    }

    /** "Disconnect". */
    void disconnect() {
        wantedUntil = 0;
        error = null;
        hangUp();
        wakeKeeper();
    }

    private void wakeKeeper() {
        synchronized (wake) {
            wake.notifyAll();
        }
    }

    /** Make sure something is looking after the link (does nothing if it isn't set up). */
    synchronized void start() {
        if (!configured() || (keeper != null && keeper.isAlive())) return;
        if (!wanted() && !background()) return;
        watchNetwork();
        if (lostAt == 0) lostAt = SystemClock.elapsedRealtime();
        retryAt = SystemClock.elapsedRealtime() + BLUETOOTH_FIRST_MS;
        keeper = new Thread(this::keep, "relay-keeper");
        keeper.setDaemon(true);
        keeper.start();
    }

    private boolean watching;

    /** On another network the old connection is dead: don't wait to find out. */
    private void watchNetwork() {
        ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
        if (watching || cm == null) return;
        watching = true;
        cm.registerDefaultNetworkCallback(new ConnectivityManager.NetworkCallback() {
            private Network last;

            @Override
            public void onAvailable(Network network) {
                boolean moved = last != null && !last.equals(network);
                last = network;
                RelaySocket c = control;
                if (moved && c != null) new Thread(() -> drop(c), "relay-moved").start();
                retryAt = Math.min(retryAt, SystemClock.elapsedRealtime() + 1000);
                wakeKeeper();
            }
        });
    }

    private void keep() {
        long pingAt = 0, askedAt = 0, backoff = 2000;
        boolean toldUse = false;
        RelaySocket told = null;
        while (true) {
            synchronized (this) {
                if (!wanted() && !background()) {
                    keeper = null;
                    break;
                }
            }
            long now = SystemClock.elapsedRealtime();
            boolean use = wanted();
            RelaySocket c = control;
            if (bluetooth()) {
                if (c != null) hangUp();
                lostAt = now;
                retryAt = now + BLUETOOTH_FIRST_MS;
                backoff = 2000;
            } else if (c == null && now >= retryAt) {
                try {
                    connect();
                    error = null;
                    backoff = 2000;
                    askedAt = 0;
                    pingAt = SystemClock.elapsedRealtime() + PING_MS;
                    continue;
                } catch (IOException e) {
                    error = e.getMessage();
                    ErrorLog.add(ctx, "Internet: couldn't reach the computer: " + e.getMessage());
                    backoff = Math.min(backoff, use ? MAX_BACKOFF_MS : BACKGROUND_BACKOFF_MS);
                    retryAt = SystemClock.elapsedRealtime() + backoff;
                    backoff *= 2;
                    if (!holding()) FastLink.get(ctx).clearConnectedNotification();
                }
            } else if (c != null) {
                try {
                    if (told != c || toldUse != use) {
                        if (use) pingAt = now;     // still alive after a while in the background?
                        send(c, new JSONObject().put("type", "remote_use").put("on", use));
                        told = c;
                        toldUse = use;
                    }
                    if (askedAt > 0 && heardAt >= askedAt) askedAt = 0;
                    if (askedAt > 0 && now - askedAt > PONG_WAIT_MS) throw new IOException("no answer");
                    if (askedAt == 0 && now >= pingAt) {
                        askedAt = now;
                        pingAt = now + (use ? PING_MS : BACKGROUND_PING_MS);
                        send(c, new JSONObject().put("type", "relay_ping"));
                    }
                } catch (IOException | JSONException e) {
                    ErrorLog.add(ctx, "Internet: connection lost: " + e.getMessage());
                    askedAt = 0;
                    drop(c);
                }
            }
            synchronized (wake) {
                try {
                    wake.wait(use || askedAt > 0 ? 300 : 5000);
                } catch (InterruptedException ignored) {
                }
            }
        }
        hangUp();
    }

    private static JSONObject opening(String kind, String id) throws IOException {
        try {
            JSONObject j = new JSONObject().put("open", kind);
            return id == null ? j : j.put("id", id);
        } catch (JSONException e) {
            throw new IOException(e);
        }
    }

    /** A new connection to the computer, through the relay. */
    private RelaySocket dial(JSONObject opening) throws IOException {
        byte[] key = RelayCrypto.unhex(Prefs.remoteKey(ctx));
        String relay = Prefs.remoteRelay(ctx);
        if (key == null || relay == null) throw new IOException("Not set up");
        try {
            return new RelaySocket(relay.substring("https://".length()), key, opening);
        } catch (UnknownHostException e) {
            throw new IOException("This phone has no internet", e);
        } catch (SocketTimeoutException e) {
            throw new IOException("The computer didn't answer", e);
        }
    }

    private void connect() throws IOException {
        RelaySocket c = dial(opening("control", null));
        try {
            send(c, BluetoothSender.get(ctx).hello());   // first, as over Bluetooth
        } catch (JSONException e) {
            c.close();
            throw new IOException(e);
        }
        heardAt = SystemClock.elapsedRealtime();
        control = c;
        Log.i(TAG, "Connected over the internet");
        new Thread(() -> listen(c), "relay-control").start();
        BluetoothSender.get(ctx).routeUp();
        RemoteControl.get(ctx).requestStatus();
    }

    private void listen(RelaySocket c) {
        try {
            byte[] data;
            while ((data = c.receive()) != null) {
                heardAt = SystemClock.elapsedRealtime();
                try {
                    JSONObject msg = new JSONObject(new String(data, StandardCharsets.UTF_8));
                    String type = msg.optString("type");
                    if ("stream_open".equals(type)) {
                        String id = msg.optString("id");
                        new Thread(() -> answer(id), "relay-accept").start();
                    } else if (!"relay_pong".equals(type) && !BLUETOOTH_ONLY.contains(type)) {
                        FastLink.get(ctx).onControl(msg);
                    }
                } catch (JSONException ignored) {
                }
            }
        } catch (IOException e) {
            Log.i(TAG, "Internet link ended: " + e);
        }
        drop(c);
    }

    /** Send now or not at all. */
    boolean send(JSONObject message) {
        if (BLUETOOTH_ONLY.contains(message.optString("type"))) return true;   // nothing to do here
        RelaySocket c = control;
        if (c == null) return false;
        try {
            send(c, message);
            return true;
        } catch (IOException e) {
            drop(c);
            return false;
        }
    }

    private static void send(RelaySocket c, JSONObject message) throws IOException {
        byte[] data = message.toString().getBytes(StandardCharsets.UTF_8);
        c.send(data, data.length);
    }

    private void drop(RelaySocket c) {
        boolean mine;
        synchronized (this) {
            mine = control == c;
            if (mine) {
                control = null;
                lostAt = SystemClock.elapsedRealtime();
                retryAt = Math.min(retryAt, lostAt + 1000);
            }
        }
        new Thread(c::close, "relay-close").start();   // says goodbye over the network: not on the screen's thread
        if (mine) {
            if (!bluetooth()) FastLink.get(ctx).clearConnectedNotification();
            wakeKeeper();
        }
    }

    private void hangUp() {
        RelaySocket c = control;
        if (c != null) drop(c);
    }

    // ------------------------------------------------- the transfer servers --

    /**
     * The computer's transfer server, through a door on this phone; null if not
     * connected. The live picture has its own door: see {@link #join}.
     */
    FileTransfer.Peer peer(boolean screen) {
        if (!active()) return null;
        try {
            return new FileTransfer.Peer("127.0.0.1", door(screen).getLocalPort());
        } catch (IOException e) {
            error = e.getMessage();
            return null;
        }
    }

    private synchronized ServerSocket door(boolean screen) throws IOException {
        ServerSocket open = screen ? screenDoor : filesDoor;
        if (open != null) return open;
        ServerSocket s = new ServerSocket(0, 16, InetAddress.getByName("127.0.0.1"));
        if (screen) screenDoor = s;
        else filesDoor = s;
        Thread t = new Thread(() -> {
            while (true) {
                try {
                    Socket local = s.accept();
                    new Thread(() -> join(local, screen ? "screen" : "tcp", null), "relay-out").start();
                } catch (IOException e) {
                    SystemClock.sleep(200);
                }
            }
        }, "relay-door");
        t.setDaemon(true);
        t.start();
        return s;
    }

    /** The computer wants our transfer server (a download it is sending). */
    private void answer(String id) {
        try {
            join(new Socket(InetAddress.getByName("127.0.0.1"), FileTransfer.get(ctx).port()), "accept", id);
        } catch (IOException e) {
            Log.i(TAG, "Download connection failed: " + e);
        }
    }

    /**
     * Copy both ways between a local connection and a new stream to the computer.
     * Frames start with DATA, or are ACK + how many bytes arrived; neither side has
     * more than WINDOW on the way, so nothing piles up in between.
     */
    private void join(Socket local, String kind, String id) {
        int window = "screen".equals(kind) ? LIVE_WINDOW : WINDOW;
        try (Socket l = local) {
            if (!active()) return;
            l.setTcpNoDelay(true);
            try (RelaySocket far = dial(opening(kind, id))) {
                Object room = new Object();
                long[] onTheWay = {0};
                Thread up = new Thread(() -> {
                    byte[] buf = new byte[RelaySocket.CHUNK];   // buf[0] stays DATA (0)
                    try {
                        InputStream in = l.getInputStream();
                        for (int n; (n = in.read(buf, 1, buf.length - 1)) > 0; ) {
                            synchronized (room) {
                                while (onTheWay[0] >= window) room.wait();
                                onTheWay[0] += n;
                            }
                            far.send(buf, n + 1);
                        }
                    } catch (IOException | InterruptedException ignored) {
                    }
                    far.close();
                }, "relay-up");
                up.start();
                try {
                    OutputStream out = l.getOutputStream();
                    for (byte[] f = far.receive(); f != null; f = far.receive()) {
                        if (f.length == 5 && f[0] == ACK) {
                            synchronized (room) {
                                onTheWay[0] -= ByteBuffer.wrap(f, 1, 4).getInt();
                                room.notifyAll();
                            }
                            continue;
                        }
                        out.write(f, 1, f.length - 1);
                        far.send(ByteBuffer.allocate(5).put(ACK).putInt(f.length - 1).array(), 5);
                    }
                } finally {
                    up.interrupt();
                }
            }
        } catch (IOException e) {
            Log.i(TAG, "Stream ended: " + e);
        }
    }
}
