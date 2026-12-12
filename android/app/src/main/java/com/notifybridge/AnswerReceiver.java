package com.notifybridge;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * Buttons and dismissal actions on PhoneLink's own notifications: Accept /
 * Decline for incoming files, and putting the connection notice back if it's
 * swiped away while the link to the computer is still up.
 */
public class AnswerReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent.getAction();
        if (FastLink.ACTION_KEEP_CONNECTION.equals(action)) {
            FastLink.get(context).restoreConnectedNotification();
        } else if (FastLink.ACTION_PAUSE_TRANSFERS.equals(action)) {
            FastLink link = FastLink.get(context);
            link.setPaused(!link.paused(), true);
        } else if (FastLink.ACTION_CANCEL_TRANSFERS.equals(action)) {
            FastLink.get(context).cancelAll();
        } else if (FastLink.ACTION_DISCONNECT.equals(action)) {
            FastLink.get(context).disconnectFromNotification();
        } else {
            FastLink.get(context).answer(FastLink.ACTION_ACCEPT.equals(action));
        }
    }
}
