package com.notifybridge;

import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

/**
 * Connects to the computer by itself, without opening the app:
 *  - when Bluetooth is switched on (registered while PhoneLink's process runs,
 *    which the notification listener keeps alive), and
 *  - when the computer's Bluetooth link comes up (ACL_CONNECTED, declared in the
 *    manifest, one of the broadcasts Android still delivers to a closed app).
 * Any computer linked before may call, not only the chosen one.
 * It never overrides "Disconnect": a link the person ended stays ended.
 */
public final class BluetoothWatcher extends BroadcastReceiver {

    private static boolean registered;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    /** Listen for Bluetooth being switched on (once per process). */
    static synchronized void register(Context c) {
        if (registered) return;
        Context app = c.getApplicationContext();
        IntentFilter f = new IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED);
        try {
            if (Build.VERSION.SDK_INT >= 33) {
                app.registerReceiver(new BluetoothWatcher(), f, Context.RECEIVER_EXPORTED);
            } else {
                app.registerReceiver(new BluetoothWatcher(), f);
            }
            registered = true;
        } catch (RuntimeException e) {
            android.util.Log.w("PhoneLink", "Couldn't watch Bluetooth", e);
        }
        BluetoothSender.get(app).keepConnected();
    }

    /** Choose the linked computer that called. False when it isn't one, or this isn't the time. */
    private static boolean switchTo(Context app, String address) {
        String name = Prefs.ownNames(app).get(address.toUpperCase(java.util.Locale.US));
        BluetoothSender sender = BluetoothSender.get(app);
        RemoteLink remote = RemoteLink.get(app);
        if (!Delivery.switchTo(name != null, sender.suppressed(),
                sender.state() == BluetoothSender.State.CONNECTED || remote.holding(), remote.wanted())) return false;
        Prefs.setDevice(app, address, name);
        sender.reset();
        return true;
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        Context app = context.getApplicationContext();
        String action = intent.getAction();
        if (BluetoothAdapter.ACTION_STATE_CHANGED.equals(action)) {
            if (intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, -1) == BluetoothAdapter.STATE_ON) {
                Presence.active(app);
                // the adapter needs a moment before RFCOMM connects work
                MAIN.postDelayed(() -> BluetoothSender.get(app).autoConnect(), 2500);
                MAIN.postDelayed(() -> BluetoothSender.get(app).autoConnect(), 12_000);
            }
        } else if (BluetoothDevice.ACTION_ACL_CONNECTED.equals(action)) {
            BluetoothDevice d = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
            String ours = Prefs.deviceAddress(app);
            if (d == null || ours == null || !(ours.equalsIgnoreCase(d.getAddress())
                    ? BluetoothSender.get(app).called()     // else our own attempt raised it
                    : switchTo(app, d.getAddress()))) {
                Presence.leave(app);        // headphones, say: don't stay in memory for them
                return;
            }
            if (Presence.resting()) Presence.active(app);
            else NotificationForwarder.requestRebind(app);      // Android closed us meanwhile
            register(app);
            ConnectionService.start(app);
            MAIN.postDelayed(() -> BluetoothSender.get(app).autoConnect(), 1500);
        }
    }
}
