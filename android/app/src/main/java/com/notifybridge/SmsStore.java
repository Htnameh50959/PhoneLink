package com.notifybridge;

import android.Manifest;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.provider.Telephony;
import android.telephony.SmsManager;
import android.telephony.SubscriptionManager;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * The phone's text messages for the computer: conversations, one conversation, sending.
 * Text only (SMS); pictures and group chats (MMS, RCS) aren't in Android's SMS list.
 */
final class SmsStore {

    static final int THREADS = 100, MESSAGES = 100;
    static final String HIDDEN = "One-time code hidden (PhoneLink's settings on the phone)";

    private SmsStore() {}

    /** Was this APK built with the permission in it? Without it Android would refuse without asking. */
    static boolean inThisApk(Context c) {
        try {
            PackageInfo p = c.getPackageManager().getPackageInfo(c.getPackageName(), PackageManager.GET_PERMISSIONS);
            if (p.requestedPermissions != null) {
                for (String s : p.requestedPermissions) if (Manifest.permission.READ_SMS.equals(s)) return true;
            }
        } catch (PackageManager.NameNotFoundException ignored) {
        }
        return false;
    }

    static boolean allowed(Context c) {
        return AccessActivity.granted(c, Manifest.permission.READ_SMS) && AccessActivity.granted(c, Manifest.permission.SEND_SMS);
    }

    /** What the computer may see of a message: codes follow the same switch as in notifications. */
    private static String shown(Context c, String body) {
        String text = body == null ? "" : body;
        return !Prefs.shareVerificationCodes(c) && Rules.code(text) != null ? HIDDEN : text;
    }

    /** The newest message of each conversation, newest first. */
    static JSONArray threads(Context c) throws JSONException {
        JSONArray out = new JSONArray();
        Map<Long, JSONObject> seen = new HashMap<>();
        Map<String, String> names = new HashMap<>();
        try (Cursor q = c.getContentResolver().query(Telephony.Sms.CONTENT_URI, new String[]{Telephony.Sms.THREAD_ID,
                Telephony.Sms.ADDRESS, Telephony.Sms.BODY, Telephony.Sms.DATE, Telephony.Sms.TYPE, Telephony.Sms.READ},
                Telephony.Sms.TYPE + "!=" + Telephony.Sms.MESSAGE_TYPE_DRAFT, null, Telephony.Sms.DATE + " DESC")) {
            while (q != null && q.moveToNext()) {
                long id = q.getLong(0);
                boolean unread = q.getInt(5) == 0 && q.getInt(4) == Telephony.Sms.MESSAGE_TYPE_INBOX;
                JSONObject t = seen.get(id);
                if (t == null) {
                    if (seen.size() >= THREADS) continue;       // still counts the unread of those shown
                    String address = q.getString(1) == null ? "" : q.getString(1);
                    if (!names.containsKey(address)) names.put(address, CallRelay.contactName(c, address));
                    String name = names.get(address);
                    String text = shown(c, q.getString(2));
                    t = new JSONObject().put("id", id).put("address", address).put("name", name == null ? "" : name)
                            .put("text", text.length() > 160 ? text.substring(0, 160) + "…" : text)
                            .put("date", q.getLong(3)).put("mine", q.getInt(4) != Telephony.Sms.MESSAGE_TYPE_INBOX)
                            .put("unread", 0);
                    seen.put(id, t);
                    out.put(t);
                }
                if (unread) t.put("unread", t.getInt("unread") + 1);
            }
        }
        return out;
    }

    /** One conversation, oldest first: its newest messages, or those before "before". */
    static JSONArray messages(Context c, long thread, long before) throws JSONException {
        List<JSONObject> list = new ArrayList<>();
        try (Cursor q = c.getContentResolver().query(Telephony.Sms.CONTENT_URI, new String[]{Telephony.Sms._ID,
                Telephony.Sms.BODY, Telephony.Sms.DATE, Telephony.Sms.TYPE},
                Telephony.Sms.THREAD_ID + "=? AND " + Telephony.Sms.DATE + "<? AND " + Telephony.Sms.TYPE + "!="
                        + Telephony.Sms.MESSAGE_TYPE_DRAFT,
                new String[]{String.valueOf(thread), String.valueOf(before)}, Telephony.Sms.DATE + " DESC")) {
            while (q != null && list.size() < MESSAGES && q.moveToNext()) {
                int type = q.getInt(3);
                list.add(new JSONObject().put("id", q.getLong(0)).put("text", shown(c, q.getString(1)))
                        .put("date", q.getLong(2)).put("mine", type != Telephony.Sms.MESSAGE_TYPE_INBOX)
                        .put("failed", type == Telephony.Sms.MESSAGE_TYPE_FAILED));
            }
        }
        JSONArray out = new JSONArray();
        for (int i = list.size() - 1; i >= 0; i--) out.put(list.get(i));
        return out;
    }

    /** Sends and waits until the network took it. Null when it did, else why not. Android stores it by itself. */
    static String send(Context c, String number, String text) {
        String to = number == null ? "" : number.trim();
        if (!to.matches("\\+?[0-9 ()./-]{3,24}")) return "You can't write to " + (to.isEmpty() ? "nobody" : to);
        if (text == null || text.trim().isEmpty() || text.length() > 1600) return "The message is empty or too long";
        String action = c.getPackageName() + ".SMS_SENT." + UUID.randomUUID();
        AtomicInteger bad = new AtomicInteger(0);
        SmsManager sms = manager(c);
        if (sms == null) return "This phone can't send SMS";
        ArrayList<String> parts = sms.divideMessage(text);
        CountDownLatch left = new CountDownLatch(parts.size());
        BroadcastReceiver done = new BroadcastReceiver() {
            @Override public void onReceive(Context x, Intent i) {
                if (getResultCode() != android.app.Activity.RESULT_OK) bad.set(Math.max(1, getResultCode()));
                left.countDown();
            }
        };
        if (Build.VERSION.SDK_INT >= 33) c.registerReceiver(done, new IntentFilter(action), Context.RECEIVER_NOT_EXPORTED);
        else c.registerReceiver(done, new IntentFilter(action));
        try {
            ArrayList<PendingIntent> sent = new ArrayList<>();
            for (int i = 0; i < parts.size(); i++) {
                sent.add(PendingIntent.getBroadcast(c, i, new Intent(action).setPackage(c.getPackageName()),
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_ONE_SHOT));
            }
            sms.sendMultipartTextMessage(to.replaceAll("[ ()./-]", ""), null, parts, sent, null);
            if (!left.await(20, TimeUnit.SECONDS)) return "The network hasn't confirmed it yet. Look at the phone before sending it again";
            switch (bad.get()) {
                case 0: return null;
                case SmsManager.RESULT_ERROR_NO_SERVICE: return "Not sent: the phone has no mobile signal";
                case SmsManager.RESULT_ERROR_RADIO_OFF: return "Not sent: the phone is in aeroplane mode";
                default: return "Not sent: the phone reported error " + bad.get();
            }
        } catch (InterruptedException e) {
            return "Interrupted";
        } catch (RuntimeException e) {
            return "Not sent: " + e.getMessage();
        } finally {
            c.unregisterReceiver(done);
        }
    }

    @SuppressWarnings("deprecation")
    private static SmsManager manager(Context c) {
        int sub = SubscriptionManager.getDefaultSmsSubscriptionId();
        boolean chosen = sub != SubscriptionManager.INVALID_SUBSCRIPTION_ID;
        if (Build.VERSION.SDK_INT >= 31) {
            SmsManager m = c.getSystemService(SmsManager.class);
            return m != null && chosen ? m.createForSubscriptionId(sub) : m;
        }
        return chosen ? SmsManager.getSmsManagerForSubscriptionId(sub) : SmsManager.getDefault();
    }
}
