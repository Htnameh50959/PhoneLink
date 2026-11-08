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

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.LinkedBlockingDeque;
import java.util.concurrent.TimeUnit;

/**
 * Keeps one RFCOMM connection to the chosen computer and writes queued
 * messages to it as newline-delimited JSON. Reconnects automatically.
 */
final class BluetoothSender {

    /** Must match SERVICE_UUID in desktop/phone_notify_receiver.py */
    static final UUID SERVICE_UUID = UUID.fromString("8f3d6a2e-4c1b-4b7e-9a51-2f6c0d9e7b13");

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
    private final ArrayDeque<Sent> recent = new ArrayDeque<>();
    private final Object wake = new Object();
    private Thread worker;

    private BluetoothSocket socket;
    private OutputStream out;
    private String connectedAddress;

    private volatile State state = State.IDLE;
    private volatile String lastError;
    private volatile int sentCount;
    private volatile int changeCounter; // bumps whenever the recent list changes

    private BluetoothSender(Context ctx) {
        this.ctx = ctx;
    }

    // ------------------------------------------------------------- status --
    State state() { return state; }
    String lastError() { return lastError; }
    int sentCount() { return sentCount; }
    int waiting() { return queue.size(); }
    int changeCounter() { return changeCounter; }

    List<Sent> recent() {
        synchronized (recent) {
            return new ArrayList<>(recent);
        }
    }

    // ------------------------------------------------------------ actions --
    void send(JSONObject message) {
        while (queue.size() >= MAX_QUEUE) queue.pollFirst(); // drop oldest
        queue.offerLast(message);
        ensureWorker();
        wakeUp();
    }

    /** Skip the 30-second wait and try right away (also connects with nothing queued). */
    void connectNow() {
        if (!queue.isEmpty()) {
            ensureWorker();
            wakeUp();
            return;
        }
        new Thread(() -> {
            synchronized (this) {
                try {
                    ensureConnected();
                } catch (IOException | SecurityException e) {
                    closeSocket();
                    fail(e);
                }
            }
        }, "bt-connect").start();
    }

    /** Called when the user picks a different computer. */
    synchronized void reset() {
        closeSocket();
        state = State.IDLE;
        lastError = null;
    }

    // ------------------------------------------------------------- worker --
    private synchronized void ensureWorker() {
        if (worker == null || !worker.isAlive()) {
            worker = new Thread(this::loop, "bt-sender");
            worker.setDaemon(true);
            worker.start();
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
        while (true) {
            JSONObject msg;
            try {
                msg = queue.pollFirst(5, TimeUnit.MINUTES);
            } catch (InterruptedException e) {
                return;
            }
            if (msg == null) continue;

            boolean sent = false;
            for (int attempt = 1; attempt <= 3 && !sent; attempt++) {
                try {
                    write(msg);
                    sent = true;
                } catch (IOException | SecurityException e) {
                    synchronized (this) { closeSocket(); }
                    lastError = e.getMessage();
                    pause(1500L * attempt);
                }
            }
            if (sent) {
                remember(msg);
            } else {
                // Computer is probably off or the receiver isn't running. Keep the message and wait.
                queue.offerFirst(msg);
                state = State.OFFLINE;
                pause(RETRY_WHEN_OFFLINE_MS);
            }
        }
    }

    private void remember(JSONObject msg) {
        if (!"notification".equals(msg.optString("type"))) return;
        sentCount++;
        synchronized (recent) {
            recent.addFirst(new Sent(msg.optString("app"), msg.optString("title"),
                    msg.optString("text"), System.currentTimeMillis()));
            while (recent.size() > MAX_RECENT) recent.removeLast();
        }
        changeCounter++;
    }

    private void fail(Exception e) {
        state = State.OFFLINE;
        lastError = e.getMessage();
    }

    private synchronized void write(JSONObject msg) throws IOException {
        ensureConnected();
        out.write((msg.toString().replace('\n', ' ') + "\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
    }

    private void ensureConnected() throws IOException {
        String address = Prefs.deviceAddress(ctx);
        if (address == null) throw new IOException("No computer chosen");

        if (socket != null && socket.isConnected() && address.equals(connectedAddress)) return;
        closeSocket();

        if (Build.VERSION.SDK_INT >= 31
                && ctx.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                != PackageManager.PERMISSION_GRANTED) {
            throw new IOException("Bluetooth permission not granted");
        }

        BluetoothManager bm = ctx.getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = bm == null ? null : bm.getAdapter();
        if (adapter == null) throw new IOException("This phone has no Bluetooth");
        if (!adapter.isEnabled()) throw new IOException("Bluetooth is off");

        state = State.CONNECTING;
        BluetoothDevice device = adapter.getRemoteDevice(address);
        BluetoothSocket s = device.createRfcommSocketToServiceRecord(SERVICE_UUID);
        s.connect();
        socket = s;
        out = s.getOutputStream();
        connectedAddress = address;
        state = State.CONNECTED;
        lastError = null;
        watchForDisconnect(s);

        // Introduce ourselves so the computer can show which phone connected.
        try {
            JSONObject hello = new JSONObject();
            hello.put("type", "hello");
            hello.put("phone", Build.MANUFACTURER + " " + Build.MODEL);
            out.write((hello + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (JSONException ignored) {
        }
    }

    /** The computer never writes back, so a finished read means it hung up. */
    private void watchForDisconnect(BluetoothSocket s) {
        Thread t = new Thread(() -> {
            try {
                InputStream in = s.getInputStream();
                //noinspection StatementWithEmptyBody
                while (in.read() != -1) { }
            } catch (IOException ignored) {
            }
            synchronized (BluetoothSender.this) {
                if (socket == s) {
                    closeSocket();
                    state = State.IDLE;
                    lastError = "Computer disconnected";
                }
            }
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
        if (state == State.CONNECTED) state = State.IDLE;
    }
}
