package com.notifybridge;

import android.app.Notification;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.drawable.Drawable;
import android.os.Bundle;
import android.util.Base64;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;

/** Android calls this for every notification once "Notification access" is granted. */
public class NotificationForwarder extends NotificationListenerService {

    // Last content sent per notification key, so app updates that don't change the text aren't re-sent.
    private final Map<String, Integer> lastSent = new LinkedHashMap<String, Integer>(64, 0.75f, true) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, Integer> eldest) {
            return size() > 300;
        }
    };

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        if (!Prefs.enabled(this)) return;

        Notification n = sbn.getNotification();
        if ((n.flags & Notification.FLAG_GROUP_SUMMARY) != 0) return;
        // The Island app's "Only in the island" mode removes an app's notification and
        // puts a quiet copy of it back in the panel. The original was already sent,
        // so sending the copy too shows the same notification twice ("Island (phone)").
        if ("com.staad.island".equals(sbn.getPackageName())
                && "shade_copies".equals(n.getChannelId())) return;
        // Calls get their own message (Answer / Decline on the computer), never a plain notification.
        if (CallRelay.isCall(n)) {
            if (Prefs.calls(this)) CallRelay.posted(this, sbn, appLabel(sbn, n.extras));
            return;
        }
        if (sbn.isOngoing() && !Prefs.includeOngoing(this)) return; // music players, downloads, etc.

        Bundle ex = n.extras;
        String title = str(ex.getCharSequence(Notification.EXTRA_TITLE));
        String text = str(ex.getCharSequence(Notification.EXTRA_BIG_TEXT));
        if (text.isEmpty()) text = str(ex.getCharSequence(Notification.EXTRA_TEXT));
        if (text.isEmpty()) {
            CharSequence[] lines = ex.getCharSequenceArray(Notification.EXTRA_TEXT_LINES);
            if (lines != null && lines.length > 0) text = str(lines[lines.length - 1]);
        }
        if (title.isEmpty() && text.isEmpty()) return;

        int hash = (title + "\u0000" + text).hashCode();
        synchronized (lastSent) {
            Integer prev = lastSent.put(sbn.getKey(), hash);
            if (prev != null && prev == hash) return;
        }

        try {
            JSONObject j = new JSONObject();
            j.put("type", "notification");
            j.put("app", appLabel(sbn, ex));
            j.put("package", sbn.getPackageName());
            j.put("title", title);
            j.put("text", text);
            j.put("time", sbn.getPostTime());
            // The app's icon (small PNG) so the computer can show it next to the name.
            String icon = appIcon(sbn.getPackageName());
            if (icon != null) j.put("icon", icon);
            BluetoothSender.get(this).send(j);
        } catch (JSONException ignored) {
        }
    }

    /** The phone's own calls (ringing, answered, over), for "Calls on computer". */
    private android.content.BroadcastReceiver phoneState;

    @Override
    public void onListenerConnected() {
        if (phoneState == null) {
            phoneState = new android.content.BroadcastReceiver() {
                @Override
                @SuppressWarnings("deprecation")
                public void onReceive(android.content.Context c, android.content.Intent i) {
                    CallRelay.phoneState(c, i.getStringExtra(android.telephony.TelephonyManager.EXTRA_STATE),
                            i.getStringExtra(android.telephony.TelephonyManager.EXTRA_INCOMING_NUMBER));
                }
            };
            android.content.IntentFilter f =
                    new android.content.IntentFilter(android.telephony.TelephonyManager.ACTION_PHONE_STATE_CHANGED);
            if (android.os.Build.VERSION.SDK_INT >= 33) {
                registerReceiver(phoneState, f, RECEIVER_EXPORTED); // sent by the system
            } else {
                registerReceiver(phoneState, f);
            }
        }
        guard.removeCallbacks(repair);
        guard.post(repair);
        // This service lives as long as notification access is on: keep the link to the computer up.
        BluetoothSender.get(this).keepConnected();
        FileTransfer.get(this).start(); // the computer can send us files
    }

    private final android.os.Handler guard = new android.os.Handler(android.os.Looper.getMainLooper());
    private final Runnable repair = new Runnable() {
        @Override public void run() {
            PhoneControlService.repair(NotificationForwarder.this);
            guard.postDelayed(this, 30_000);
        }
    };

    @Override
    public void onListenerDisconnected() {
        guard.removeCallbacks(repair);
        if (phoneState != null) {
            unregisterReceiver(phoneState);
            phoneState = null;
        }
    }

    @Override
    public void onNotificationRemoved(StatusBarNotification sbn) {
        CallRelay.removed(this, sbn);
        synchronized (lastSent) {
            lastSent.remove(sbn.getKey());
        }
    }

    private String appLabel(StatusBarNotification sbn, Bundle ex) {
        // The system attaches the posting app's ApplicationInfo, which avoids needing QUERY_ALL_PACKAGES.
        Object info = ex.get("android.appInfo");
        PackageManager pm = getPackageManager();
        if (info instanceof ApplicationInfo) {
            return pm.getApplicationLabel((ApplicationInfo) info).toString();
        }
        try {
            return pm.getApplicationLabel(pm.getApplicationInfo(sbn.getPackageName(), 0)).toString();
        } catch (PackageManager.NameNotFoundException e) {
            return sbn.getPackageName();
        }
    }

    // Package → base64 PNG of its launcher icon (null if it couldn't be drawn).
    private final Map<String, String> iconCache = new HashMap<>();

    private String appIcon(String pkg) {
        synchronized (iconCache) {
            if (iconCache.containsKey(pkg)) return iconCache.get(pkg);
        }
        String out = null;
        try {
            Drawable d = getPackageManager().getApplicationIcon(pkg);
            int size = 96;
            Bitmap bmp = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
            Drawable copy = d.getConstantState() != null ? d.getConstantState().newDrawable().mutate() : d;
            copy.setBounds(0, 0, size, size);
            copy.draw(new Canvas(bmp));
            ByteArrayOutputStream png = new ByteArrayOutputStream();
            bmp.compress(Bitmap.CompressFormat.PNG, 100, png);
            bmp.recycle();
            out = Base64.encodeToString(png.toByteArray(), Base64.NO_WRAP);
        } catch (PackageManager.NameNotFoundException | RuntimeException ignored) {
        }
        synchronized (iconCache) {
            if (iconCache.size() > 200) iconCache.clear();
            iconCache.put(pkg, out);
        }
        return out;
    }

    private static String str(CharSequence cs) {
        return cs == null ? "" : cs.toString().trim();
    }
}
