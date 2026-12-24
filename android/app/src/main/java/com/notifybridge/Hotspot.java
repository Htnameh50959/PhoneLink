package com.notifybridge;

import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.net.TetheringManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * The mobile hotspot, switched from the computer ("hotspot": on true / false).
 *
 * Android has no permission an ordinary app can ask for to do this. So, in order:
 *   1. ask Android directly; some versions up to 15 allow it with "Modify system settings"
 *   2. open the hotspot settings and press the switch there, with PhoneLink's
 *      Accessibility service ("Control from computer"); the phone must be unlocked
 *   3. a notification that opens those settings, to press it yourself
 * The computer is told how it ended ("hotspot_result"), judged by the hotspot's real state.
 */
final class Hotspot {

    private static final String CHANNEL = "hotspot";
    private static final int NOTE_ID = 7402;
    private static final int DISABLED = 11, ENABLING = 12, ENABLED = 13;    // WifiManager.WIFI_AP_STATE_*
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static boolean busy, opened;     // opened: the settings page, to close again

    private Hotspot() { }

    /** On, off, or null when Android doesn't say. */
    static Boolean isOn(Context c) {
        int state = state(c);
        return state == 0 ? null : (Boolean) (state == ENABLED || state == ENABLING);
    }

    private static int state(Context c) {
        try {
            Intent i = c.getApplicationContext().registerReceiver(null,
                    new IntentFilter("android.net.wifi.WIFI_AP_STATE_CHANGED"));    // kept by Android ("sticky")
            return i == null ? 0 : i.getIntExtra("wifi_state", 0);
        } catch (RuntimeException e) {
            return 0;
        }
    }

    /** From the computer; call on the main thread. */
    static void set(Context context, boolean on) {
        Context c = context.getApplicationContext();
        if (busy) {
            report(c, on, "The phone is still working on the last request");
            return;
        }
        if (done(c, on)) {
            report(c, on, null);
            return;
        }
        boolean mayAsk = Build.VERSION.SDK_INT >= 30 && Build.VERSION.SDK_INT <= 35;
        if (mayAsk && !android.provider.Settings.System.canWrite(c)) {
            // The milder permission first: banking apps object to an Accessibility service
            AccessActivity.ask(c, "hotspot");
            report(c, on, "On the phone, tap the PhoneLink notification and allow “Modify system settings”, "
                    + "then try again");
            return;
        }
        busy = true;
        if (mayAsk) askAndroid(c, on);
        else press(c, on);
    }

    private static boolean done(Context c, boolean on) {
        return state(c) == (on ? ENABLED : DISABLED);
    }

    private static void waitFor(Context c, boolean on, long until, Runnable otherwise) {
        if (done(c, on)) finish(c, on, null);
        else if (SystemClock.uptimeMillis() > until + (on && state(c) == ENABLING ? 10_000 : 0)) otherwise.run();
        else MAIN.postDelayed(() -> waitFor(c, on, until, otherwise), 300);
    }

    private static void finish(Context c, boolean on, String error) {
        busy = false;
        if (opened) leave();
        opened = false;
        PhoneControlService.use(c, "hotspot", false);
        if (error == null) {
            NotificationManager nm = c.getSystemService(NotificationManager.class);
            if (nm != null) nm.cancel(NOTE_ID);
        }
        report(c, on, error);
    }

    private static void report(Context c, boolean on, String error) {
        try {
            JSONObject j = new JSONObject().put("type", "hotspot_result").put("wanted", on).put("ok", error == null);
            Boolean now = isOn(c);
            if (error == null) j.put("on", on);
            else if (now != null) j.put("on", now.booleanValue());
            if (error != null) j.put("error", error);
            BluetoothSender.get(c).sendNow(j);
        } catch (JSONException ignored) {
        }
    }

    // ------------------------------------------------------- 1. directly --

    /** Ask, and fall back to the switch in Settings if Android turns it down or never answers. */
    private static void askAndroid(Context c, boolean on) {
        boolean[] answered = {false};
        Runnable refused = () -> {
            if (answered[0]) return;
            answered[0] = true;
            press(c, on);
        };
        try {
            TetheringManager tm = c.getSystemService(TetheringManager.class);
            if (on) {
                tm.startTethering(new TetheringManager.TetheringRequest.Builder(TetheringManager.TETHERING_WIFI).build(),
                        c.getMainExecutor(), new TetheringManager.StartTetheringCallback() {
                            @Override public void onTetheringStarted() {
                                if (answered[0]) return;
                                answered[0] = true;
                                finish(c, true, null);
                            }

                            @Override public void onTetheringFailed(int error) {
                                android.util.Log.i("PhoneLinkHotspot", "Android refused: " + error);
                                refused.run();
                            }
                        });
                MAIN.postDelayed(refused, 12_000);
            } else {
                TetheringManager.class.getMethod("stopTethering", int.class).invoke(tm, TetheringManager.TETHERING_WIFI);
                waitFor(c, false, SystemClock.uptimeMillis() + 4000, refused);     // this one gives no answer
            }
        } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
            android.util.Log.i("PhoneLinkHotspot", "Not allowed directly: " + e);
            refused.run();
        }
    }

    // --------------------------------------------- 2. the switch in Settings --

    private static void press(Context c, boolean on) {
        String word = on ? "on" : "off";
        if (!PhoneControlService.available(c)) {
            offer(c, on);
            finish(c, on, "Tap the notification on the phone to turn the hotspot " + word
                    + ". To do it from here, allow “Control from computer” in PhoneLink › Computer access on the phone.");
            return;
        }
        KeyguardManager lock = c.getSystemService(KeyguardManager.class);
        PowerManager power = c.getSystemService(PowerManager.class);
        if (lock != null && lock.isKeyguardLocked() || power != null && !power.isInteractive()) {
            offer(c, on);
            finish(c, on, "Unlock the phone, then try again");
            return;
        }
        PhoneControlService.use(c, "hotspot", true);
        waitForService(c, on, SystemClock.uptimeMillis() + 6000);
    }

    private static void waitForService(Context c, boolean on, long until) {
        PhoneControlService s = PhoneControlService.running();
        if (s == null) {
            if (SystemClock.uptimeMillis() > until) {
                offer(c, on);
                finish(c, on, "“Control from computer” didn't start on the phone. Tap the notification there instead.");
            } else {
                MAIN.postDelayed(() -> waitForService(c, on, until), 300);
            }
            return;
        }
        try {
            s.startActivity(settings());
            opened = true;
        } catch (RuntimeException e) {
            finish(c, on, "This phone has no hotspot settings to open");
            return;
        }
        MAIN.postDelayed(() -> look(c, on, SystemClock.uptimeMillis() + 9000, 0), 900);
    }

    private static Intent settings() {
        return new Intent("android.settings.TETHER_SETTINGS")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
    }

    /** Find the switch and press it; the page can take a moment, or keep it one level down. */
    private static void look(Context c, boolean on, long until, int levels) {
        PhoneControlService s = PhoneControlService.running();
        AccessibilityNodeInfo root = s == null ? null : s.getRootInActiveWindow();
        int deeper = levels;
        if (root != null && inSettings(root)) {
            List<AccessibilityNodeInfo> labels = new ArrayList<>();
            collect(root, labels, 0);
            for (AccessibilityNodeInfo label : labels) {
                AccessibilityNodeInfo toggle = switchBeside(label);
                if (toggle == null) continue;
                if (toggle.isChecked() != on) click(toggle);
                waitFor(c, on, SystemClock.uptimeMillis() + 6000, () -> {
                    // Android may not say how the hotspot is; then the switch itself does
                    boolean switched = state(c) == 0 && toggle.refresh() && toggle.isChecked() == on;
                    if (!switched) offer(c, on);
                    finish(c, on, switched ? null
                            : "The phone's hotspot switch didn't respond. Tap the notification on the phone.");
                });
                return;
            }
            if (levels < 2 && !labels.isEmpty() && click(labels.get(0))) deeper++;
        }
        if (SystemClock.uptimeMillis() > until) {
            offer(c, on);
            finish(c, on, "Couldn't find the hotspot switch on the phone. Tap the notification there.");
            return;
        }
        int next = deeper;
        MAIN.postDelayed(() -> look(c, on, until, next), next > levels ? 1200 : 400);
    }

    /** Back out of the settings page, if that's still what's showing. */
    private static void leave() {
        PhoneControlService s = PhoneControlService.running();
        AccessibilityNodeInfo root = s == null ? null : s.getRootInActiveWindow();
        if (root != null && inSettings(root)) {
            s.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_HOME);
        }
    }

    /** Never press anything outside Android's own settings. */
    private static boolean inSettings(AccessibilityNodeInfo root) {
        String p = String.valueOf(root.getPackageName());
        return p.startsWith("com.android.settings") || p.startsWith("com.android.wifi")
                || p.startsWith("com.vivo.") && (p.contains("settings") || p.contains("hotspot") || p.contains("tether"));
    }

    /** Texts naming the hotspot itself, not its options ("turn off automatically") or other tethering. */
    private static void collect(AccessibilityNodeInfo n, List<AccessibilityNodeInfo> out, int depth) {
        if (n == null || depth > 40) return;
        CharSequence text = n.getText() != null ? n.getText() : n.getContentDescription();
        if (text != null && isHotspotLabel(text.toString())) out.add(n);
        for (int i = 0; i < n.getChildCount(); i++) collect(n.getChild(i), out, depth + 1);
    }

    static boolean isHotspotLabel(String text) {
        String t = text.toLowerCase(Locale.ROOT);
        if (t.length() > 40 || !(t.contains("hotspot") || t.contains("hot spot"))) return false;
        for (String other : new String[]{"auto", "bluetooth", "usb", "ethernet", "name", "password", "timeout",
                "setting", "config", "set up", "manage", "limit", "share", "devices"}) {
            if (t.contains(other)) return false;
        }
        return true;
    }

    /** The one switch in the same row as a label, or null. */
    private static AccessibilityNodeInfo switchBeside(AccessibilityNodeInfo label) {
        AccessibilityNodeInfo row = label;
        for (int up = 0; up < 4 && row != null; up++, row = row.getParent()) {
            List<AccessibilityNodeInfo> found = new ArrayList<>();
            switches(row, found, 0);
            if (found.size() == 1) return found.get(0);
            if (found.size() > 1) return null;      // already the whole page: can't tell which
        }
        return null;
    }

    private static void switches(AccessibilityNodeInfo n, List<AccessibilityNodeInfo> out, int depth) {
        if (n == null || depth > 20) return;
        if (n.isCheckable()) {
            out.add(n);
            return;
        }
        for (int i = 0; i < n.getChildCount(); i++) switches(n.getChild(i), out, depth + 1);
    }

    /** Press it, or the row it sits in. */
    private static boolean click(AccessibilityNodeInfo n) {
        for (int up = 0; up < 5 && n != null; up++, n = n.getParent()) {
            if (n.isClickable() && n.isEnabled()) return n.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        }
        return false;
    }

    // -------------------------------------------------------- 3. ask you --

    private static void offer(Context c, boolean on) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Computer asks for the hotspot",
                    NotificationManager.IMPORTANCE_HIGH));
        }
        PendingIntent open = PendingIntent.getActivity(c, 4, settings(),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        nm.notify(NOTE_ID, new Notification.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle("Turn the hotspot " + (on ? "on" : "off") + "?")
                .setContentText(Prefs.deviceName(c) + " asked. Tap to open hotspot settings.")
                .setContentIntent(open)
                .setAutoCancel(true)
                .build());
    }
}
