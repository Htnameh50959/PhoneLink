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

    private static final long[] LEAVE_MS = {1_000, 3_000, 6_000, 9_000};     // later Android freezes us

    /**
     * End the process once nothing of PhoneLink is used. Android 14 and newer keep a computer's call
     * from an app that is only still in memory ("deferred"), but start one that isn't for it.
     * Nothing visible, no service and no tile: otherwise we aren't "cached", and calls do arrive.
     */
    static void leave(Context c) {
        Context app = c.getApplicationContext();
        for (long after : LEAVE_MS) {
            MAIN.postDelayed(() -> {
                android.app.ActivityManager.RunningAppProcessInfo me = new android.app.ActivityManager.RunningAppProcessInfo();
                android.app.ActivityManager.getMyMemoryState(me);
                BluetoothSender sender = BluetoothSender.get(app);
                if (!Delivery.leave(me.importance >= android.app.ActivityManager.RunningAppProcessInfo.IMPORTANCE_CACHED,
                        sender.stayAlive() && !sender.suppressed() && looking,
                        sender.state() == BluetoothSender.State.CONNECTED, RemoteLink.get(app).wanted())) return;
                Prefs.flush(app);
                android.util.Log.i("PhoneLink", "Closed until a computer calls");
                android.os.Process.killProcess(android.os.Process.myPid());
            }, after);
        }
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
            leave(c);
            return;
        }
        MAIN.postDelayed(() -> look(c), LOOK_MS);
    }
}
