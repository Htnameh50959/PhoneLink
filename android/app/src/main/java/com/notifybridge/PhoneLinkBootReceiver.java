package com.notifybridge;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

public final class PhoneLinkBootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent.getAction();
        if ((Intent.ACTION_BOOT_COMPLETED.equals(action) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action))
                && Prefs.deviceAddress(context) != null) {
            NotificationForwarder.requestRebind(context);
            ConnectionService.start(context);   // allowed right after these two
            BluetoothWatcher.register(context);
            BluetoothSender.get(context).autoConnect();
        }
    }
}
