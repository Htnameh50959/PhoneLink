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
        String state, name, number;
        PendingIntent answer, decline, hangup;
        boolean phoneApp;   // from the dialer: a SIM call, whatever key it's under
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
                Manifest.permission.READ_CONTACTS, Manifest.permission.ANSWER_PHONE_CALLS,
                Manifest.permission.CALL_PHONE, Manifest.permission.SEND_SMS};
    }

    /** True when any of {@link #permissions()} is still missing. */
    static boolean missingPermission(Context c) {
        for (String p : permissions()) {
            if (c.checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) return true;
        }
        return false;
    }

    static boolean canSms(Context c) {
        return c.checkSelfPermission(Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED;
    }

    static boolean canControlCalls(Context c) {
        return c.checkSelfPermission(Manifest.permission.ANSWER_PHONE_CALLS) == PackageManager.PERMISSION_GRANTED;
    }

    @SuppressWarnings("deprecation")
    static void posted(Context ctx, StatusBarNotification sbn, String app) {
        Notification n = sbn.getNotification();
        Bundle ex = n.extras;
        Call c = new Call();
        c.phoneApp = isPhoneApp(sbn.getPackageName());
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
                    named.number = telNumber;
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
        if (!TelephonyManager.EXTRA_STATE_RINGING.equals(state)) unsilence(ctx);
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
        c.number = num;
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
            j.put("can_silence", "ringing".equals(c.state));
            j.put("can_reply", "ringing".equals(c.state) && c.number != null && !c.number.isEmpty()
                    && canSms(ctx));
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
        if (calls.isEmpty()) unsilence(ctx);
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

    /** Answer, Decline, Hang up, Silence or Reply with message pressed on the computer. */
    static void act(Context ctx, String key, String action, String text) {
        if (!Prefs.calls(ctx)) return;
        if ("silence".equals(action)) {
            silence(ctx);
            return;
        }
        if ("reply".equals(action)) {
            Call c = calls.get(key);
            String number = c != null && c.number != null ? c.number : (TEL.equals(key) ? telNumber : null);
            String message = text == null ? "" : text.trim();
            act(ctx, key, "decline");
            if (number == null || number.isEmpty()) {
                result(ctx, "reply", false, "This call has no number to text");
            } else if (message.isEmpty()) {
                result(ctx, "reply", false, "The message is empty");
            } else {
                sendSms(ctx, number, message);
            }
            return;
        }
        act(ctx, key, action);
    }

    /**
     * Answer, decline or hang up. The SIM call goes through Android's own call
     * control first: the dialer's notification buttons are other apps'
     * PendingIntents, and Android 14+ quietly ignores those when they come from
     * an app in the background (PhoneLink is, while you're at the computer).
     * App calls (WhatsApp…) only have their buttons. Whatever fails is reported
     * to the computer instead of doing nothing.
     */
    static void act(Context ctx, String key, String action) {
        if (!Prefs.calls(ctx)) return;
        if ("answer".equals(action)) unsilence(ctx);
        Call c = calls.get(key);
        boolean sim = TEL.equals(key) || (c != null && c.phoneApp);
        if (sim && telecom(ctx, action)) return;
        PendingIntent pi = null;
        if (c != null) {
            switch (action) {
                case "answer": pi = c.answer; break;
                case "decline": pi = c.decline != null ? c.decline : c.hangup; break;
                case "hangup": pi = c.hangup != null ? c.hangup : c.decline; break;
            }
        }
        if (pi != null && sendFromBackground(ctx, pi)) return;
        if (!sim && telecom(ctx, action)) return;
        String verb = "answer".equals(action) ? "answer" : "end";
        result(ctx, action, false, canControlCalls(ctx)
                ? "The phone didn't let PhoneLink " + verb + " this call"
                : "PhoneLink can't " + verb + " calls: on the phone, allow PhoneLink the Phone permission "
                  + "(Settings → Apps → PhoneLink → Permissions)");
    }

    /** Android's call control (ANSWER_PHONE_CALLS); false if it can't be used. */
    @SuppressWarnings({"deprecation", "MissingPermission"})
    private static boolean telecom(Context ctx, String action) {
        if (!canControlCalls(ctx)) return false;
        TelecomManager tm = ctx.getSystemService(TelecomManager.class);
        if (tm == null) return false;
        try {
            if ("answer".equals(action)) {
                tm.acceptRingingCall();
                return true;
            }
            return Build.VERSION.SDK_INT >= 28 && tm.endCall();
        } catch (SecurityException e) {
            return false;
        }
    }

    /** Press another app's notification button from the background (allowed explicitly on Android 14+). */
    @SuppressWarnings("deprecation")
    private static boolean sendFromBackground(Context ctx, PendingIntent pi) {
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                android.app.ActivityOptions options = android.app.ActivityOptions.makeBasic();
                options.setPendingIntentBackgroundActivityStartMode(Build.VERSION.SDK_INT >= 36
                        ? android.app.ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOW_ALWAYS
                        : android.app.ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED);
                pi.send(ctx, 0, null, null, null, null, options.toBundle());
            } else {
                pi.send();
            }
            return true;
        } catch (PendingIntent.CanceledException e) {
            return false;
        }
    }

    // ------------------------------------------------------------ silence --
    private static volatile boolean ringMuted;

    /** Stop the ringing without declining: mute the ring stream until the call stops ringing. */
    @SuppressWarnings({"deprecation", "MissingPermission"})
    static void silence(Context ctx) {
        try {
            TelecomManager tm = ctx.getSystemService(TelecomManager.class);
            if (tm != null) tm.silenceRinger();   // only the default dialer may; harmless otherwise
        } catch (SecurityException ignored) {
        }
        android.media.AudioManager am = ctx.getSystemService(android.media.AudioManager.class);
        if (am == null || ringMuted) return;
        try {
            am.adjustStreamVolume(android.media.AudioManager.STREAM_RING, android.media.AudioManager.ADJUST_MUTE, 0);
            ringMuted = true;
            result(ctx, "silence", true, "Ringer silenced");
        } catch (SecurityException e) {
            result(ctx, "silence", false, "The phone didn't allow muting the ringer");
        }
    }

    static void unsilence(Context ctx) {
        if (!ringMuted) return;
        ringMuted = false;
        android.media.AudioManager am = ctx.getSystemService(android.media.AudioManager.class);
        if (am == null) return;
        try {
            am.adjustStreamVolume(android.media.AudioManager.STREAM_RING, android.media.AudioManager.ADJUST_UNMUTE, 0);
        } catch (SecurityException ignored) {
        }
    }

    // ------------------------------------------------------- SMS and dial --
    @SuppressWarnings("deprecation")
    private static void sendSms(Context ctx, String number, String text) {
        if (!canSms(ctx)) {
            result(ctx, "reply", false, "PhoneLink needs the SMS permission on the phone");
            return;
        }
        try {
            int sub = android.telephony.SubscriptionManager.getDefaultSmsSubscriptionId();
            android.telephony.SmsManager sms;
            if (Build.VERSION.SDK_INT >= 31) {
                sms = ctx.getSystemService(android.telephony.SmsManager.class);
                if (sms != null && sub != android.telephony.SubscriptionManager.INVALID_SUBSCRIPTION_ID) {
                    sms = sms.createForSubscriptionId(sub);
                }
            } else {
                sms = sub != android.telephony.SubscriptionManager.INVALID_SUBSCRIPTION_ID
                        ? android.telephony.SmsManager.getSmsManagerForSubscriptionId(sub)
                        : android.telephony.SmsManager.getDefault();
            }
            if (sms == null) throw new IllegalStateException("no SMS service");
            sms.sendMultipartTextMessage(number, null, sms.divideMessage(text), null, null);
            result(ctx, "reply", true, "Message sent to " + number);
        } catch (RuntimeException e) {
            result(ctx, "reply", false, "Couldn't send the message: " + e.getMessage());
        }
    }

    /** "Call this number" from the computer: the phone places the call (speaker / earpiece as usual). */
    @SuppressWarnings("MissingPermission")
    static void dial(Context ctx, String number) {
        String n = number == null ? "" : number.replaceAll("[^0-9+*#,;]", "");
        if (n.isEmpty()) {
            result(ctx, "dial", false, "That isn't a phone number");
            return;
        }
        if (ctx.checkSelfPermission(Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            result(ctx, "dial", false, "PhoneLink needs the Phone calls permission on the phone");
            return;
        }
        TelecomManager tm = ctx.getSystemService(TelecomManager.class);
        try {
            if (tm == null) throw new IllegalStateException("no call service");
            tm.placeCall(android.net.Uri.fromParts("tel", n, null), new Bundle());
            result(ctx, "dial", true, "Calling " + n);
        } catch (RuntimeException e) {
            result(ctx, "dial", false, "Couldn't place the call: " + e.getMessage());
        }
    }

    /**
     * Recent calls for the computer's Calls page, over Bluetooth like everything else:
     * {"type": "call_log", "calls": [{name, number, kind, at (ms), seconds}]}, newest first.
     */
    static void sendLog(Context ctx, int limit) {
        out.execute(() -> {
            JSONObject j = new JSONObject();
            org.json.JSONArray list = new org.json.JSONArray();
            String error = null;
            if (ctx.checkSelfPermission(Manifest.permission.READ_CALL_LOG) != PackageManager.PERMISSION_GRANTED) {
                error = "PhoneLink needs the Call log permission on the phone";
            } else {
                String[] cols = {android.provider.CallLog.Calls.CACHED_NAME, android.provider.CallLog.Calls.NUMBER,
                        android.provider.CallLog.Calls.TYPE, android.provider.CallLog.Calls.DATE,
                        android.provider.CallLog.Calls.DURATION};
                try (android.database.Cursor c = ctx.getContentResolver().query(
                        android.provider.CallLog.Calls.CONTENT_URI, cols, null, null,
                        android.provider.CallLog.Calls.DATE + " DESC")) {
                    int n = Math.max(1, Math.min(limit, 100));
                    while (c != null && c.moveToNext() && list.length() < n) {
                        JSONObject e = new JSONObject();
                        String number = c.getString(1);
                        String name = c.getString(0);
                        if (name == null || name.isEmpty()) name = contactName(ctx, number);
                        e.put("name", name == null ? "" : name);
                        e.put("number", number == null ? "" : number);
                        e.put("kind", callKind(c.getInt(2)));
                        e.put("at", c.getLong(3));
                        e.put("seconds", c.getLong(4));
                        list.put(e);
                    }
                } catch (RuntimeException | JSONException e) {
                    error = "Couldn't read the call log: " + e.getMessage();
                }
            }
            try {
                j.put("type", "call_log");
                j.put("calls", list);
                if (error != null) j.put("error", error);
            } catch (JSONException e) {
                return;
            }
            BluetoothSender.get(ctx).sendLive(j);
        });
    }

    private static String callKind(int type) {
        switch (type) {
            case android.provider.CallLog.Calls.INCOMING_TYPE: return "incoming";
            case android.provider.CallLog.Calls.OUTGOING_TYPE: return "outgoing";
            case android.provider.CallLog.Calls.MISSED_TYPE: return "missed";
            case android.provider.CallLog.Calls.REJECTED_TYPE: return "declined";
            case android.provider.CallLog.Calls.BLOCKED_TYPE: return "blocked";
            case android.provider.CallLog.Calls.VOICEMAIL_TYPE: return "voicemail";
            default: return "other";
        }
    }

    /** How a Silence / Reply / Call request went, so the computer can say so. */
    private static void result(Context ctx, String action, boolean ok, String message) {
        JSONObject j = new JSONObject();
        try {
            j.put("type", "call_result");
            j.put("action", action);
            j.put("ok", ok);
            j.put("message", message);
        } catch (JSONException e) {
            return;
        }
        out.execute(() -> BluetoothSender.get(ctx).sendLive(j));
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
