package com.notifybridge;

import android.app.Notification;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import org.json.JSONException;
import org.json.JSONObject;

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
            BluetoothSender.get(this).send(j);
        } catch (JSONException ignored) {
        }
    }

    @Override
    public void onNotificationRemoved(StatusBarNotification sbn) {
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

    private static String str(CharSequence cs) {
        return cs == null ? "" : cs.toString().trim();
    }
}
