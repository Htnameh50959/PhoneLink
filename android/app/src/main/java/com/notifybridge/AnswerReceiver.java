package com.notifybridge;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Accept / Decline on the "wants to send you files" notification. */
public class AnswerReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        FastLink.get(context).answer(FastLink.ACTION_ACCEPT.equals(intent.getAction()));
    }
}
