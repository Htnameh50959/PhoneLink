package com.notifybridge;

import android.app.Notification;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.drawable.Drawable;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.ComponentName;
import android.util.Log;
import android.os.Bundle;
import android.util.Base64;
import android.app.RemoteInput;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Android calls this for every notification once "Notification access" is granted. */
public class NotificationForwarder extends NotificationListenerService {
    private static final Pattern CODE_LABEL = Pattern.compile(
            "(?i)(?:code|otp|verification|2fa|two-factor|authentication)[^0-9]{0,20}([0-9]{4,8})"
                    + "|([0-9]{4,8})[^A-Za-z0-9]{0,20}(?:is your|verification|security|authentication|one[- ]time)");
    private static final Pattern WEB_LINK = Pattern.compile("https?://[^\\s<>\"']+", Pattern.CASE_INSENSITIVE);
    private static volatile NotificationForwarder active;

    private static final class RemoteActions {
        final PendingIntent open;
        final PendingIntent replyIntent;
        final RemoteInput[] remoteInputs;

        RemoteActions(PendingIntent open, PendingIntent replyIntent, RemoteInput[] remoteInputs) {
            this.open = open;
            this.replyIntent = replyIntent;
            this.remoteInputs = remoteInputs;
        }
    }

    private final Map<String, RemoteActions> liveActions = new LinkedHashMap<String, RemoteActions>(64, 0.75f, true) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, RemoteActions> eldest) {
            return size() > 300;
        }
    };

    // Last content sent per notification key, so app updates that don't change the text aren't re-sent.
    private final Map<String, Integer> lastSent = new LinkedHashMap<String, Integer>(64, 0.75f, true) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, Integer> eldest) {
            return size() > 300;
        }
    };

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        Notification n = sbn.getNotification();
        // Ours are about the computer ("… is locked", "Sending to …"): no use on it.
        if (getPackageName().equals(sbn.getPackageName())) return;
        if ((n.flags & Notification.FLAG_GROUP_SUMMARY) != 0) return;
        // Calls get their own message (Answer / Decline on the computer), never a plain notification.
        if (CallRelay.isCall(n)) {
            if (Prefs.calls(this)) {
                CallRelay.posted(this, sbn, appLabel(sbn, n.extras));
            }
            return;
        }
        if (!Prefs.enabled(this)) return;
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

        Notification.Action reply = replyAction(n);
        synchronized (liveActions) {
            liveActions.put(sbn.getKey(), new RemoteActions(
                    n.contentIntent,
                    reply == null ? null : reply.actionIntent,
                    reply == null ? null : reply.getRemoteInputs()));
        }
        int hash = (title + "\u0000" + text).hashCode();
        synchronized (lastSent) {
            Integer prev = lastSent.put(sbn.getKey(), hash);
            if (prev != null && prev == hash) return;
        }

        try {
            JSONObject j = new JSONObject();
            j.put("type", "notification");
            j.put("key", sbn.getKey());
            j.put("app", appLabel(sbn, ex));
            j.put("package", sbn.getPackageName());
            j.put("title", title);
            j.put("text", text);
            j.put("time", sbn.getPostTime());
            j.put("canOpen", Prefs.notificationOpen(this) && n.contentIntent != null);
            j.put("canDismiss", Prefs.notificationDismiss(this));
            j.put("canReply", Prefs.notificationReply(this) && reply != null);
            String otp = Prefs.shareVerificationCodes(this) ? verificationCode(title + " " + text) : null;
            if (otp != null) j.put("otp", otp);
            String url = Prefs.notificationLinks(this) ? webLink(text) : null;
            if (url != null) j.put("url", url);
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
        active = this;
        BluetoothWatcher.register(this);   // reconnect by itself when Bluetooth comes on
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
        ClipboardWatcher.get(this).start(false); // copied on the phone → computer
        ConnectionService.start(this);
        catchUp();
    }

    /** Send what arrived while PhoneLink wasn't running and is still on the phone. */
    private void catchUp() {
        long last = Prefs.lastDelivered(this);
        if (last == 0) {   // never sent any: start from now, not with everything on the phone
            Prefs.setLastDelivered(this, System.currentTimeMillis());
            return;
        }
        StatusBarNotification[] now;
        try {
            now = getActiveNotifications();
        } catch (RuntimeException e) {
            return;
        }
        if (now == null) return;
        java.util.Arrays.sort(now, (a, b) -> Long.compare(a.getPostTime(), b.getPostTime()));
        for (StatusBarNotification sbn : now) {
            if (Delivery.missed(sbn.getPostTime(), last) && !CallRelay.isCall(sbn.getNotification())) onNotificationPosted(sbn);
        }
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
        if (active == this) active = null;
        guard.removeCallbacks(repair);
        if (phoneState != null) {
            unregisterReceiver(phoneState);
            phoneState = null;
        }
        requestRebind(this);
    }

    static void requestRebind(android.content.Context context) {
        try {
            NotificationListenerService.requestRebind(
                    new ComponentName(context, NotificationForwarder.class));
        } catch (SecurityException e) {
            Log.w("PhoneLink", "Cannot rebind notification access; check PhoneLink's notification access setting", e);
        }
    }

    @Override
    public void onNotificationRemoved(StatusBarNotification sbn) {
        if (getPackageName().equals(sbn.getPackageName())) return;
        CallRelay.removed(this, sbn);
        synchronized (lastSent) {
            lastSent.remove(sbn.getKey());
        }
        synchronized (liveActions) {
            liveActions.remove(sbn.getKey());
        }
        try {
            JSONObject message = new JSONObject();
            message.put("type", "notification_removed");
            message.put("key", sbn.getKey());
            BluetoothSender.get(this).send(message);
        } catch (JSONException ignored) {
        }
    }

    static void handleRemoteAction(android.content.Context context, JSONObject message) {
        NotificationForwarder service = active;
        String key = message.optString("key");
        String action = message.optString("action");
        if (("open".equals(action) && !Prefs.notificationOpen(context))
                || ("dismiss".equals(action) && !Prefs.notificationDismiss(context))
                || ("reply".equals(action) && !Prefs.notificationReply(context))) {
            reportAction(context, key, action, false, "This notification action is turned off in PhoneLink");
            return;
        }
        if (service == null || key.isEmpty()) {
            reportAction(context, key, action, false, "Notification access is unavailable");
            return;
        }
        try {
            if ("dismiss".equals(action)) {
                service.cancelNotification(key);
            } else {
                RemoteActions actions;
                synchronized (service.liveActions) {
                    actions = service.liveActions.get(key);
                }
                if (actions == null) throw new IllegalStateException("Notification is no longer available");
                if ("open".equals(action)) {
                    if (actions.open == null) throw new IllegalStateException("This notification cannot be opened");
                    actions.open.send();
                } else if ("reply".equals(action)) {
                    if (actions.replyIntent == null || actions.remoteInputs == null) {
                        throw new IllegalStateException("This notification does not support replies");
                    }
                    String text = message.optString("text").trim();
                    if (text.isEmpty()) throw new IllegalArgumentException("Reply cannot be empty");
                    Intent fillIn = new Intent();
                    Bundle results = new Bundle();
                    for (RemoteInput input : actions.remoteInputs) {
                        if (!input.isDataOnly()) results.putCharSequence(input.getResultKey(), text);
                    }
                    RemoteInput.addResultsToIntent(actions.remoteInputs, fillIn, results);
                    actions.replyIntent.send(context, 0, fillIn);
                } else {
                    throw new IllegalArgumentException("Unknown notification action");
                }
            }
            reportAction(context, key, action, true, null);
        } catch (PendingIntent.CanceledException | IllegalStateException | IllegalArgumentException e) {
            reportAction(context, key, action, false, e.getMessage());
        } catch (SecurityException e) {
            reportAction(context, key, action, false, "Android denied this notification action");
            Log.w("PhoneLink", "Notification action denied", e);
        }
    }

    static void handleMediaAction(android.content.Context context, String action) {
        NotificationForwarder service = active;
        if (service == null) {
            reportAction(context, "media", action, false, "Notification access is unavailable");
            return;
        }
        try {
            MediaSessionManager manager = service.getSystemService(MediaSessionManager.class);
            if (manager == null) throw new IllegalStateException("Phone media controls are unavailable");
            List<MediaController> sessions = manager.getActiveSessions(
                    new android.content.ComponentName(service, NotificationForwarder.class));
            MediaController selected = null;
            for (MediaController controller : sessions) {
                if (controller.getPlaybackState() != null) {
                    selected = controller;
                    break;
                }
            }
            if (selected == null) throw new IllegalStateException("No active phone media session");
            MediaController.TransportControls controls = selected.getTransportControls();
            switch (action) {
                case "play":
                    controls.play();
                    break;
                case "pause":
                    controls.pause();
                    break;
                case "play_pause": {
                    int state = selected.getPlaybackState().getState();
                    if (state == android.media.session.PlaybackState.STATE_PLAYING
                            || state == android.media.session.PlaybackState.STATE_BUFFERING) {
                        controls.pause();
                    } else {
                        controls.play();
                    }
                    break;
                }
                case "next":
                    controls.skipToNext();
                    break;
                case "previous":
                    controls.skipToPrevious();
                    break;
                default:
                    throw new IllegalArgumentException("Unknown media action");
            }
            reportAction(context, "media", action, true, null);
        } catch (SecurityException e) {
            reportAction(context, "media", action, false, "Allow PhoneLink notification access first");
            Log.w("PhoneLink", "Couldn't access phone media sessions", e);
        } catch (IllegalStateException | IllegalArgumentException e) {
            reportAction(context, "media", action, false, e.getMessage());
        }
    }

    static void reportAction(android.content.Context context, String key, String action,
                             boolean ok, String error) {
        try {
            JSONObject result = new JSONObject();
            result.put("type", "notification_action_result");
            result.put("key", key);
            result.put("action", action);
            result.put("ok", ok);
            if (error != null) result.put("error", error);
            BluetoothSender.get(context).sendNow(result);
        } catch (JSONException ignored) {
        }
    }

    private static Notification.Action replyAction(Notification notification) {
        if (notification.actions == null) return null;
        for (Notification.Action action : notification.actions) {
            RemoteInput[] inputs = action.getRemoteInputs();
            if (action.actionIntent != null && inputs != null) {
                for (RemoteInput input : inputs) {
                    if (!input.isDataOnly()) return action;
                }
            }
        }
        return null;
    }

    private static String verificationCode(String text) {
        Matcher matcher = CODE_LABEL.matcher(text);
        if (!matcher.find()) return null;
        return matcher.group(1) != null ? matcher.group(1) : matcher.group(2);
    }

    private static String webLink(String text) {
        Matcher matcher = WEB_LINK.matcher(text);
        if (!matcher.find()) return null;
        String url = matcher.group().replaceAll("[).,!?;:]+$", "");
        return url.length() <= 2048 ? url : null;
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
