package com.notifybridge;

import android.Manifest;
import android.app.Notification;
import android.app.PendingIntent;
import android.app.Person;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.service.notification.StatusBarNotification;
import android.telecom.TelecomManager;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Calls on the computer, the KDE Connect way: the phone's ringing / in-call
 * notification (from the dialer, or WhatsApp and other calling apps) goes to
 * the computer as {"type": "call", "state": ringing | active | ended}, and the
 * computer's Answer / Decline / Hang up come back as "call_action". Those press
 * the notification's own buttons, so they work for any calling app; for the
 * phone's own calls, Android's answer/end-call API is the fallback.
 */
final class CallRelay {

    private static final class Call {
        String state, name;
        PendingIntent answer, decline, hangup;
    }

    private static final Map<String, Call> calls = new ConcurrentHashMap<>();
    private static final ExecutorService out = Executors.newSingleThreadExecutor();

    private CallRelay() {}

    static boolean isCall(Notification n) {
        return Notification.CATEGORY_CALL.equals(n.category);
    }

    static boolean canControlCalls(Context c) {
        return c.checkSelfPermission(Manifest.permission.ANSWER_PHONE_CALLS) == PackageManager.PERMISSION_GRANTED;
    }

    @SuppressWarnings("deprecation")
    static void posted(Context ctx, StatusBarNotification sbn, String app) {
        Notification n = sbn.getNotification();
        Bundle ex = n.extras;
        Call c = new Call();
        int type = 0;
        String name = null;
        if (Build.VERSION.SDK_INT >= 31) {
            // Apps using Notification.CallStyle say exactly what this is.
            type = ex.getInt(Notification.EXTRA_CALL_TYPE, 0);
            c.answer = ex.getParcelable(Notification.EXTRA_ANSWER_INTENT);
            c.decline = ex.getParcelable(Notification.EXTRA_DECLINE_INTENT);
            c.hangup = ex.getParcelable(Notification.EXTRA_HANG_UP_INTENT);
            Person p = ex.getParcelable(Notification.EXTRA_CALL_PERSON);
            if (p != null && p.getName() != null) name = p.getName().toString();
        }
        // Otherwise: the buttons on the notification, by what they say.
        if (n.actions != null) {
            for (Notification.Action a : n.actions) {
                String t = a.title == null ? "" : a.title.toString().toLowerCase(Locale.ROOT);
                if (c.answer == null && says(t, "answer|accept|pick up")) {
                    c.answer = a.actionIntent;
                } else if (c.decline == null && says(t, "decline|reject|dismiss")) {
                    c.decline = a.actionIntent;
                } else if (c.hangup == null && says(t, "hang up|end|end call|disconnect")) {
                    c.hangup = a.actionIntent;
                }
            }
        }
        if (type == 1 || type == 3) {
            c.state = "ringing";
        } else if (type == 2) {
            c.state = "active";
        } else {
            c.state = c.answer != null || n.fullScreenIntent != null ? "ringing" : "active";
        }
        if (name == null) name = str(ex.getCharSequence(Notification.EXTRA_TITLE));
        c.name = name.isEmpty() ? "Unknown caller" : name;

        String key = sbn.getKey();
        Call prev = calls.put(key, c);
        if (prev != null && prev.state.equals(c.state) && prev.name.equals(c.name)) return; // just an update

        boolean phoneCall = isPhoneApp(sbn.getPackageName());
        JSONObject j = new JSONObject();
        try {
            j.put("type", "call");
            j.put("key", key);
            j.put("state", c.state);
            j.put("name", c.name);
            j.put("detail", str(ex.getCharSequence(Notification.EXTRA_TEXT)));
            j.put("app", app);
            j.put("can_answer", c.answer != null || (phoneCall && canControlCalls(ctx)));
            j.put("can_decline", c.decline != null || c.hangup != null || (phoneCall && canControlCalls(ctx)));
        } catch (JSONException e) {
            return;
        }
        send(ctx, j);
    }

    static void removed(Context ctx, StatusBarNotification sbn) {
        if (calls.remove(sbn.getKey()) == null) return;
        JSONObject j = new JSONObject();
        try {
            j.put("type", "call");
            j.put("key", sbn.getKey());
            j.put("state", "ended");
        } catch (JSONException e) {
            return;
        }
        send(ctx, j);
    }

    /** Answer, Decline or Hang up pressed on the computer. */
    @SuppressWarnings({"deprecation", "MissingPermission"})
    static void act(Context ctx, String key, String action) {
        Call c = calls.get(key);
        PendingIntent pi = null;
        if (c != null) {
            switch (action) {
                case "answer": pi = c.answer; break;
                case "decline": pi = c.decline != null ? c.decline : c.hangup; break;
                case "hangup": pi = c.hangup != null ? c.hangup : c.decline; break;
            }
        }
        if (pi != null) {
            try {
                pi.send();
                return;
            } catch (PendingIntent.CanceledException ignored) {
                // fall through to Android's own call control
            }
        }
        if (!canControlCalls(ctx)) return;
        TelecomManager tm = ctx.getSystemService(TelecomManager.class);
        if (tm == null) return;
        try {
            if ("answer".equals(action)) {
                tm.acceptRingingCall();
            } else if (Build.VERSION.SDK_INT >= 28) {
                tm.endCall();
            }
        } catch (SecurityException ignored) {
        }
    }

    private static boolean isPhoneApp(String pkg) {
        return pkg.contains("dialer") || pkg.contains("incallui") || pkg.contains("telecom") || pkg.contains("phone");
    }

    /** Right away or not at all: a "ringing" delivered after the call is over would be wrong. */
    private static void send(Context ctx, JSONObject j) {
        out.execute(() -> {
            BluetoothSender bt = BluetoothSender.get(ctx);
            if (!bt.sendLive(j)) {
                bt.connectNow();
                android.os.SystemClock.sleep(2500); // the link may just be reconnecting
                bt.sendLive(j);
            }
        });
    }

    /** Whole words only: "end" mustn't match "Send message". */
    private static boolean says(String title, String words) {
        return java.util.regex.Pattern.compile("\\b(" + words + ")\\b").matcher(title).find();
    }

    private static String str(CharSequence cs) {
        return cs == null ? "" : cs.toString().trim();
    }
}
