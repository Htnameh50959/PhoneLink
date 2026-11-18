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
import android.telephony.TelephonyManager;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Calls on the computer, the KDE Connect way. The computer gets
 * {"type": "call", "state": ringing | active | ended} and sends back
 * "call_action" (Answer / Decline / Hang up).
 *
 *   SIM calls       from Android's phone state (ringing, off-hook, idle), with
 *                   the caller's name from contacts: this works with any
 *                   dialer, whatever its notification looks like
 *   calling apps    (WhatsApp…) from their live call notification; its own
 *                   buttons answer and decline
 *
 * Missed-call notifications share the "call" category but aren't calls: only
 * ongoing / full-screen ones count.
 */
final class CallRelay {

    private static final class Call {
        String state, name;
        PendingIntent answer, decline, hangup;
    }

    private static final Map<String, Call> calls = new ConcurrentHashMap<>();
    /** Key for the phone's own (SIM) call, from the phone state. */
    static final String TEL = "tel";
    private static volatile String telNumber;
    private static volatile String telState = TelephonyManager.EXTRA_STATE_IDLE;
    /** The dialer's notification for the SIM call: its caller name and buttons, if it has them. */
    private static volatile Call dialer;
    private static final ExecutorService out = Executors.newSingleThreadExecutor();

    private CallRelay() {}

    static boolean isCall(Notification n) {
        return Notification.CATEGORY_CALL.equals(n.category);
    }

    static boolean hasPhoneState(Context c) {
        return c.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED;
    }

    /** What the permissions dialog asks for when calls are switched on. */
    static String[] permissions() {
        return new String[]{Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_CALL_LOG,
                Manifest.permission.READ_CONTACTS, Manifest.permission.ANSWER_PHONE_CALLS};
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

        // A missed-call notice (same category) isn't a call: live calls are ongoing or full-screen.
        if (!sbn.isOngoing() && n.fullScreenIntent == null && type == 0) return;

        if (isPhoneApp(sbn.getPackageName()) && hasPhoneState(ctx)) {
            // SIM calls come from the phone state; keep the dialer's name and buttons for them.
            dialer = c;
            Call tel = calls.get(TEL);
            if (tel != null) {
                tel.answer = c.answer;
                tel.decline = c.decline;
                tel.hangup = c.hangup;
                // No name yet (an outgoing call, or no contacts access): the dialer knows it.
                boolean unnamed = "Unknown caller".equals(tel.name) || (telNumber != null && telNumber.equals(tel.name));
                if (unnamed && !"Unknown caller".equals(c.name)) {
                    Call named = new Call();
                    named.state = tel.state;
                    named.name = c.name;
                    named.answer = c.answer;
                    named.decline = c.decline;
                    named.hangup = c.hangup;
                    boolean control = canControlCalls(ctx);
                    publish(ctx, TEL, named, telNumber != null ? telNumber : "", "Phone",
                            control || c.answer != null, control || c.decline != null || c.hangup != null);
                }
            }
            return;
        }
        publish(ctx, sbn.getKey(), c, str(ex.getCharSequence(Notification.EXTRA_TEXT)), app,
                c.answer != null, c.decline != null || c.hangup != null);
    }

    /** The phone's own call changed state (TelephonyManager.ACTION_PHONE_STATE_CHANGED). */
    static void phoneState(Context ctx, String state, String number) {
        if (state == null || !Prefs.calls(ctx)) return;
        telState = state;
        if (number != null && !number.isEmpty()) telNumber = number;
        if (TelephonyManager.EXTRA_STATE_IDLE.equals(state)) {
            telNumber = null;
            dialer = null;
            ended(ctx, TEL);
            return;
        }
        boolean ringing = TelephonyManager.EXTRA_STATE_RINGING.equals(state);
        if (ringing && telNumber == null && !calls.containsKey(TEL)
                && ctx.checkSelfPermission(Manifest.permission.READ_CALL_LOG) == PackageManager.PERMISSION_GRANTED) {
            // Android sends "ringing" twice: first without the number, then with it a
            // moment later. Wait for the second so the computer shows the name at once.
            later.postDelayed(() -> {
                // still ringing, still unannounced (it may have been answered or ended meanwhile)
                if (TelephonyManager.EXTRA_STATE_RINGING.equals(telState) && !calls.containsKey(TEL)) {
                    report(ctx, true);
                }
            }, 1500);
            return;
        }
        report(ctx, ringing);
    }

    private static final android.os.Handler later = new android.os.Handler(android.os.Looper.getMainLooper());

    private static void report(Context ctx, boolean ringing) {
        Call c = new Call();
        c.state = ringing ? "ringing" : "active";
        String num = telNumber;
        String contact = contactName(ctx, num);
        Call d = dialer;
        if (contact != null) {
            c.name = contact;
        } else if (d != null && !d.name.isEmpty() && !"Unknown caller".equals(d.name)) {
            c.name = d.name;
        } else {
            c.name = num != null ? num : "Unknown caller";
        }
        if (d != null) {
            c.answer = d.answer;
            c.decline = d.decline;
            c.hangup = d.hangup;
        }
        boolean control = canControlCalls(ctx);
        publish(ctx, TEL, c, num != null && !num.equals(c.name) ? num : "", "Phone",
                control || c.answer != null, control || c.decline != null || c.hangup != null);
    }

    private static void publish(Context ctx, String key, Call c, String detail, String app,
                                boolean canAnswer, boolean canDecline) {
        Call prev = calls.put(key, c);
        if (prev != null && prev.state.equals(c.state) && prev.name.equals(c.name)) return; // just an update
        JSONObject j = new JSONObject();
        try {
            j.put("type", "call");
            j.put("key", key);
            j.put("state", c.state);
            j.put("name", c.name);
            j.put("detail", detail);
            j.put("app", app);
            j.put("can_answer", canAnswer);
            j.put("can_decline", canDecline);
        } catch (JSONException e) {
            return;
        }
        send(ctx, j);
    }

    /** The caller's name from the phone's contacts, or null. */
    private static String contactName(Context ctx, String number) {
        if (number == null || number.isEmpty()
                || ctx.checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            return null;
        }
        android.net.Uri uri = android.net.Uri.withAppendedPath(
                android.provider.ContactsContract.PhoneLookup.CONTENT_FILTER_URI, android.net.Uri.encode(number));
        try (android.database.Cursor cur = ctx.getContentResolver().query(uri,
                new String[]{android.provider.ContactsContract.PhoneLookup.DISPLAY_NAME}, null, null, null)) {
            if (cur != null && cur.moveToFirst()) return cur.getString(0);
        } catch (RuntimeException ignored) {
        }
        return null;
    }

    static void removed(Context ctx, StatusBarNotification sbn) {
        ended(ctx, sbn.getKey());
    }

    private static void ended(Context ctx, String key) {
        if (calls.remove(key) == null) return;
        JSONObject j = new JSONObject();
        try {
            j.put("type", "call");
            j.put("key", key);
            j.put("state", "ended");
        } catch (JSONException e) {
            return;
        }
        send(ctx, j);
    }

    /** Answer, Decline or Hang up pressed on the computer. */
    @SuppressWarnings({"deprecation", "MissingPermission"})
    static void act(Context ctx, String key, String action) {
        if (!Prefs.calls(ctx)) return;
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

    static void disable(Context ctx) {
        for (String key : new java.util.ArrayList<>(calls.keySet())) {
            ended(ctx, key);
        }
    }

    private static boolean isPhoneApp(String pkg) {
        return pkg.contains("dialer") || pkg.contains("incallui") || pkg.contains("telecom") || pkg.contains("phone");
    }

    /** Right away or not at all: a "ringing" delivered after the call is over would be wrong. */
    private static void send(Context ctx, JSONObject j) {
        if (!Prefs.calls(ctx) && !"ended".equals(j.optString("state"))) return;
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
