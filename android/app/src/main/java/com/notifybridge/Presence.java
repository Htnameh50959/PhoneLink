package com.notifybridge;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

/**
 * Works like headphones: PhoneLink runs while a computer is connected. Without one it stops
 * everything a little later (service and its notice, reconnecting, the servers, notification
 * access), and starts again when the computer calls (BluetoothWatcher) or PhoneLink is opened.
 * Only with computers that do call (desktop/phone_caller.py); for others it keeps waiting as before.
 */
final class Presence {
    private Presence() {}

    static final long GRACE_MS = 90_000;
    private static final long LOOK_MS = 15_000;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static volatile boolean resting;
    private static volatile long since = SystemClock.elapsedRealtime();   // last connected or used
    private static boolean looking;

    static boolean resting() { return resting; }

    /** The computer called, or the person uses PhoneLink: be there. */
    static void active(Context c) {
        since = SystemClock.elapsedRealtime();
        boolean back = resting;
        resting = false;
        watch(c);
        if (!back) return;
        Context app = c.getApplicationContext();
        NotificationForwarder.requestRebind(app);
        FileTransfer.get(app).start();
        ClipboardWatcher.get(app).start(false);
        BluetoothSender.get(app).keepConnected();
    }

    /** Look now and then whether there is still somebody to be there for. */
    static void watch(Context c) {
        Context app = c.getApplicationContext();
        MAIN.post(() -> {
            if (looking) return;
            looking = true;
            MAIN.postDelayed(() -> look(app), LOOK_MS);
        });
    }

    private static void look(Context c) {
        long now = SystemClock.elapsedRealtime();
        boolean used = RemoteLink.get(c).wanted();
        if (used || BluetoothSender.get(c).state() == BluetoothSender.State.CONNECTED) since = now;
        if (Delivery.rest(Prefs.pcCan(c, "calls_phone"), used, now - since)) {
            looking = false;
            resting = true;
            BluetoothSender.get(c).rest();
            FastLink.get(c).rest();
            RemoteLink.get(c).rest();
            ClipboardWatcher.get(c).stop();
            FileTransfer.get(c).stop();
            NotificationForwarder.rest();
            android.util.Log.i("PhoneLink", "No computer here: resting until it calls");
            return;
        }
        MAIN.postDelayed(() -> look(c), LOOK_MS);
    }
}
