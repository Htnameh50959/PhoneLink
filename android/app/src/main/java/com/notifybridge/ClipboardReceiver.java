package com.notifybridge;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * Copied text from the Island app (it can see copies; Android doesn't let
 * PhoneLink read the clipboard in the background). Protected by a
 * signature permission, so only apps signed with the same key can send it.
 */
public class ClipboardReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (Prefs.deviceAddress(context) == null) return;
        String text = intent.getStringExtra("text");
        if (text != null && Prefs.clipboardText(context)) FastLink.get(context).sendClipboard(text);
        String image = intent.getStringExtra("image");
        if (image != null && Prefs.clipboardImage(context)) {
            FastLink.get(context).sendClipboardImage(intent.getStringExtra("mime"), image);
        }
    }
}
