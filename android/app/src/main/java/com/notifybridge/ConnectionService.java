package com.notifybridge;

import android.app.Notification;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;

/**
 * Keeps the link to the computer (and its "Connected" notification) alive
 * while the app isn't open, so the phone doesn't stop being reachable when
 * Android closes the app in the background.
 *
 * Started once the computer confirms the connection (and when the app is
 * open), stopped when the link ends.
 */
public final class ConnectionService extends Service {

    private static volatile boolean running;

    /** Start it where the app is allowed to (foreground, or after a reconnect). */
    static void start(Context c) {
        if (Prefs.deviceAddress(c) == null) return;
        try {
            c.startForegroundService(new Intent(c, ConnectionService.class));
        } catch (RuntimeException e) { // background start not allowed, or no permission
            android.util.Log.w("PhoneLink", "Couldn't keep the connection in the background", e);
        }
    }

    static void stop(Context c) {
        c.stopService(new Intent(c, ConnectionService.class));
    }

    static boolean running() {
        return running;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        running = true;
        Notification notice = FastLink.get(this).buildConnectionNotification();
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(FastLink.CONNECTION_ID, notice, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(FastLink.CONNECTION_ID, notice);
        }
        // Make sure the phone reconnects even if this service is the only thing left.
        BluetoothSender.get(this).keepConnected();
        ClipboardWatcher.get(this).start(false); // copied on the phone → computer
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
