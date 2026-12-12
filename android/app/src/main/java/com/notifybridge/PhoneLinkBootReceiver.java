package com.notifybridge;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

public final class PhoneLinkBootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())
                && Prefs.deviceAddress(context) != null) {
            NotificationForwarder.requestRebind(context);
            BluetoothWatcher.register(context);
            BluetoothSender.get(context).autoConnect();
        }
    }
}
