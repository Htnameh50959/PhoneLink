package com.notifybridge;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.SystemClock;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.util.UUID;

/**
 * Unlock the computer at its login screen (GDM) or lock screen.
 *
 * The computer runs a root service (desktop/login/phonelink_login.py) with its own
 * Bluetooth service, LOGIN_UUID. This phone registers a P-256 key once, kept in
 * the Android Keystore and usable only for a few seconds after the owner's
 * fingerprint / PIN. To unlock, it signs the computer's one-time challenge. A
 * locked session unlocks at once. At the login screen the computer accepts the
 * approval when the person clicks their name within a minute.
 *
 * While the main link is down (computer at the login screen, or asleep and just
 * woken), {@link #probe} looks for the login service by itself and offers an
 * "Unlock" notification when the computer is waiting for its user.
 */
final class LoginUnlock {

    static final UUID LOGIN_UUID = UUID.fromString("8f3d6a2e-4c1b-4b7e-9a51-2f6c0d9e7b14");
    private static final String TAG = "PhoneLinkLogin";
    private static final String KEY_ALIAS = "phonelink_login";
    private static final int AUTH_VALID_S = 15;
    private static final String CHANNEL = "login_unlock";
    static final int NOTE_ID = 7401;
    private static final long PROBE_EVERY_MS = 60_000;

    private static LoginUnlock instance;

    static synchronized LoginUnlock get(Context c) {
        if (instance == null) instance = new LoginUnlock(c.getApplicationContext());
        return instance;
    }

    private final Context ctx;
    private volatile long lastProbe;
    private volatile boolean probing;

    private LoginUnlock(Context ctx) {
        this.ctx = ctx;
    }

    private SharedPreferences prefs() {
        return ctx.getSharedPreferences("login_unlock", Context.MODE_PRIVATE);
    }

    /** This phone registered its key with the computer it's paired with. */
    boolean enrolled() {
        String addr = Prefs.deviceAddress(ctx);
        return addr != null && addr.equals(prefs().getString("enrolled_with", null)) && hasKey();
    }

    void markEnrolled(boolean yes) {
        prefs().edit().putString("enrolled_with", yes ? Prefs.deviceAddress(ctx) : null).apply();
    }

    // ------------------------------------------------------------------ key --

    private boolean hasKey() {
        try {
            KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
            ks.load(null);
            return ks.containsAlias(KEY_ALIAS);
        } catch (Exception e) {
            return false;
        }
    }

    /** A new key pair (replacing any old one); returns the public key for the computer. */
    String newKey() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (ks.containsAlias(KEY_ALIAS)) ks.deleteEntry(KEY_ALIAS);
        KeyGenParameterSpec.Builder spec = new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true);
        if (Build.VERSION.SDK_INT >= 30) {
            spec.setUserAuthenticationParameters(AUTH_VALID_S,
                    KeyProperties.AUTH_BIOMETRIC_STRONG | KeyProperties.AUTH_DEVICE_CREDENTIAL);
        } else {
            spec.setUserAuthenticationValidityDurationSeconds(AUTH_VALID_S);
        }
        KeyPairGenerator gen = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore");
        gen.initialize(spec.build());
        byte[] pub = gen.generateKeyPair().getPublic().getEncoded();   // X.509 SubjectPublicKeyInfo
        return Base64.encodeToString(pub, Base64.NO_WRAP);
    }

    /**
     * Sign the computer's challenge. Throws UserNotAuthenticatedException when the
     * owner hasn't confirmed in the last {@value #AUTH_VALID_S} s.
     */
    String sign(String host, String user, String nonce) throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        PrivateKey key = (PrivateKey) ks.getKey(KEY_ALIAS, null);
        if (key == null) throw new IllegalStateException("No login key on this phone");
        Signature s = Signature.getInstance("SHA256withECDSA");
        s.initSign(key);
        s.update(("phonelink-login/1\n" + host + "\n" + user + "\n" + nonce).getBytes(StandardCharsets.UTF_8));
        return Base64.encodeToString(s.sign(), Base64.NO_WRAP);
    }

    // ---------------------------------------------------------- connection --

    /** A line-JSON conversation with the computer's login service. */
    static final class Link implements AutoCloseable {
        final BluetoothSocket socket;
        final BufferedReader in;
        final OutputStream out;
        JSONObject hello;

        Link(BluetoothSocket socket) throws IOException {
            this.socket = socket;
            this.in = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8));
            this.out = socket.getOutputStream();
        }

        void send(JSONObject msg) throws IOException {
            out.write((msg + "\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
        }

        JSONObject read() throws IOException {
            String line;
            while ((line = in.readLine()) != null) {
                if (line.trim().isEmpty()) continue;
                try {
                    return new JSONObject(line);
                } catch (JSONException ignored) {
                }
            }
            throw new IOException("The computer closed the connection");
        }

        @Override
        public void close() {
            try {
                socket.close();
            } catch (IOException ignored) {
            }
        }
    }

    /** Connect to the paired computer's login service and read its hello (off the main thread). */
    Link connect() throws IOException {
        String address = Prefs.deviceAddress(ctx);
        if (address == null) throw new IOException("Choose your computer in PhoneLink first");
        if (Build.VERSION.SDK_INT >= 31 && ctx.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                != PackageManager.PERMISSION_GRANTED) {
            throw new IOException("Bluetooth permission not granted");
        }
        BluetoothManager bm = ctx.getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = bm == null ? null : bm.getAdapter();
        if (adapter == null || !adapter.isEnabled()) throw new IOException("Bluetooth is off");
        BluetoothDevice device = adapter.getRemoteDevice(address);
        BluetoothSocket s = device.createRfcommSocketToServiceRecord(LOGIN_UUID);
        try {
            s.connect();
        } catch (IOException | SecurityException e) {
            try {
                s.close();
            } catch (IOException ignored) {
            }
            throw new IOException("Login unlock isn't set up on " + Prefs.deviceName(ctx)
                    + " (or it's off or out of range)");
        }
        Link link = new Link(s);
        link.hello = link.read();
        return link;
    }

    // --------------------------------------------------------------- probe --

    /**
     * The main link is down: is the computer at its login or lock screen? Then
     * offer "Unlock" in a notification. At most once a minute, only once set up.
     */
    void probe() {
        long now = SystemClock.elapsedRealtime();
        if (probing || now - lastProbe < PROBE_EVERY_MS || !enrolled()) return;
        lastProbe = now;
        probing = true;
        Thread t = new Thread(() -> {
            try (Link link = connect()) {
                String state = link.hello.optString("state");
                if ("login_screen".equals(state) || "locked".equals(state)) offer(state);
                else cancelOffer();
            } catch (IOException e) {
                cancelOffer();
            } finally {
                probing = false;
            }
        }, "login-probe");
        t.setDaemon(true);
        t.start();
    }

    /** The main link reported the computer locked (true) or unlocked. */
    void onComputerLocked(boolean locked) {
        if (locked && enrolled()) offer("locked");
        else cancelOffer();
    }

    private void offer(String state) {
        if (!Prefs.unlockOffer(ctx)) return;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "Unlock computer",
                    NotificationManager.IMPORTANCE_HIGH);
            ch.setDescription("Unlock the computer from the phone when it's at its login or lock screen");
            ch.setShowBadge(false);
            nm.createNotificationChannel(ch);
        }
        Intent open = new Intent(ctx, LoginUnlockActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(ctx, NOTE_ID, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        String name = Prefs.deviceName(ctx);
        Notification n = new Notification.Builder(ctx, CHANNEL)
                .setSmallIcon(R.drawable.ic_lock)
                .setContentTitle("login_screen".equals(state) ? name + " is at the login screen" : name + " is locked")
                .setContentText("Tap to unlock it with your fingerprint or PIN")
                .setContentIntent(pi)
                .setAutoCancel(true)
                .setOnlyAlertOnce(true)
                .setTimeoutAfter(10 * 60_000)
                .setCategory(Notification.CATEGORY_STATUS)
                .addAction(new Notification.Action.Builder(null, "Unlock", pi).build())
                .build();
        try {
            nm.notify(NOTE_ID, n);
        } catch (SecurityException e) {
            Log.w(TAG, "No notification permission", e);
        }
    }

    void cancelOffer() {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(NOTE_ID);
    }
}
