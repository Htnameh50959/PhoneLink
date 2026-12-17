package com.notifybridge;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Log;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.Locale;

/**
 * Sends text copied on the phone to the computer by itself.
 *
 * Android 10+ lets an app read the clipboard only while one of its windows has
 * focus. While PhoneLink is open, the clip-changed listener is enough. In the
 * background PhoneLink still hears that the clipboard changed, because Android
 * logs "Denying clipboard access to com.notifybridge" when it refuses to tell
 * us (the same trick KDE Connect uses). With the log permission granted once
 * over USB:
 *     adb shell pm grant com.notifybridge android.permission.READ_LOGS
 * we watch for that line, then open ClipboardActivity (an invisible screen
 * that gets focus for a moment) to read the copy and send it.
 *
 * Opening that screen from the background needs "Display over other apps":
 *     adb shell appops set com.notifybridge SYSTEM_ALERT_WINDOW allow
 * Without it, a notification offers "tap to send" instead.
 *
 * This needs no Accessibility service. Payment apps flag those as risky.
 */
final class ClipboardWatcher {

    private static final String TAG = "PhoneLinkClip";
    private static final String CHANNEL = "clipboard";
    private static final int NOTE_ID = 7301;
    private static ClipboardWatcher instance;

    static synchronized ClipboardWatcher get(Context c) {
        if (instance == null) instance = new ClipboardWatcher(c.getApplicationContext());
        return instance;
    }

    private final Context ctx;
    private final Handler main = new Handler(Looper.getMainLooper());
    private boolean listening;
    private volatile Process logcat;
    private volatile long setByUsAt;
    private volatile long lastDeniedAt;
    private volatile String lastSent = "";
    private volatile long lastSentAt;

    private ClipboardWatcher(Context ctx) {
        this.ctx = ctx;
    }

    /** Whether READ_LOGS was granted over adb (needed to notice copies in the background). */
    boolean canHearCopies() {
        return Build.VERSION.SDK_INT < 29
                || ctx.checkSelfPermission("android.permission.READ_LOGS") == PackageManager.PERMISSION_GRANTED;
    }

    /** Whether a background copy can open the invisible reader screen without a tap. */
    boolean canReadWithoutTap() {
        return Settings.canDrawOverlays(ctx) || PhoneControlService.enabled();
    }

    /**
     * Start (or keep) watching. {@code foreground}: one of PhoneLink's screens is
     * showing. Android 13+ asks the user before giving an app the full log, and only
     * while the app is visible, so the log watcher is started from there.
     */
    void start(boolean foreground) {
        main.post(() -> startOnMain(foreground));
    }

    private void startOnMain(boolean foreground) {
        if (!Prefs.clipboardText(ctx)) {
            stop();
            return;
        }
        if (!listening) {
            ClipboardManager cm = ctx.getSystemService(ClipboardManager.class);
            if (cm != null) {
                cm.addPrimaryClipChangedListener(this::onClipChanged);
                listening = true;
            }
        }
        if (Build.VERSION.SDK_INT < 29 || !canHearCopies()) return;
        Process p = logcat;
        if (p != null && p.isAlive()) return;
        if (Build.VERSION.SDK_INT >= 33 && !foreground) return;
        startLogcat();
    }

    void stop() {
        Process p = logcat;
        logcat = null;
        if (p != null) p.destroy();
    }

    /** The computer just put something on the phone's clipboard: don't send it back. */
    void setByUs() {
        setByUsAt = SystemClock.elapsedRealtime();
    }

    // ------------------------------------------------------------ noticing --

    /** Called when Android lets us see the change (PhoneLink is open, or Android 9 and older). */
    private void onClipChanged() {
        if (recentlySetByUs()) return;
        ClipboardManager cm = ctx.getSystemService(ClipboardManager.class);
        if (cm == null) return;
        try {
            ClipData clip = cm.getPrimaryClip();
            if (!isSensitive(clip)) send(textOf(clip, ctx));
        } catch (SecurityException e) {
            // not in focus after all: the log watcher (if allowed) picks it up
        }
    }

    private void startLogcat() {
        long now = System.currentTimeMillis();
        // Only lines from now on, so an old copy isn't sent again.
        String since = String.format(Locale.US, "%d.%03d", now / 1000, now % 1000);
        String[] cmd = {"logcat", "-v", "brief", "-T", since, "ClipboardService:E", "*:S"};
        final Process p;
        try {
            p = Runtime.getRuntime().exec(cmd);
        } catch (java.io.IOException e) {
            Log.w(TAG, "Couldn't start the log watcher", e);
            return;
        }
        logcat = p;
        String needle = "Denying clipboard access to " + ctx.getPackageName();
        Thread t = new Thread(() -> {
            try (BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream()))) {
                String line;
                while ((line = r.readLine()) != null) {
                    if (line.contains(needle)) onCopiedElsewhere();
                }
            } catch (java.io.IOException ignored) {
            } finally {
                if (logcat == p) logcat = null;
            }
        }, "clipboard-log");
        t.setDaemon(true);
        t.start();
        Log.i(TAG, "Watching for copies");
    }

    /** Something was copied in another app (log watcher thread). */
    private void onCopiedElsewhere() {
        long now = SystemClock.elapsedRealtime();
        if (now - lastDeniedAt < 800) return; // one copy can log a few lines
        lastDeniedAt = now;
        if (recentlySetByUs()) return;
        if (!Prefs.clipboardText(ctx) || Prefs.deviceAddress(ctx) == null) return;
        if (BluetoothSender.get(ctx).state() != BluetoothSender.State.CONNECTED) return;
        main.post(() -> {
            Intent read = new Intent(ctx, ClipboardActivity.class)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION
                            | Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS);
            if (canReadWithoutTap()) {
                try {
                    ctx.startActivity(read);
                    return;
                } catch (RuntimeException e) {
                    Log.w(TAG, "Couldn't open the clipboard reader", e);
                }
            }
            offerTap(read);
        });
    }

    /** No permission to open a screen from the background: a tap does it. */
    private void offerTap(Intent read) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "Clipboard", NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("Send text copied on the phone to the computer");
            nm.createNotificationChannel(ch);
        }
        read.putExtra(ClipboardActivity.EXTRA_MANUAL, true);
        PendingIntent pi = PendingIntent.getActivity(ctx, NOTE_ID, read,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(ctx, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_menu_upload)
                .setContentTitle("Copied text")
                .setContentText("Tap to send it to " + Prefs.deviceName(ctx))
                .setContentIntent(pi)
                .setAutoCancel(true)
                .setTimeoutAfter(60_000)
                .build();
        nm.notify(NOTE_ID, n);
    }

    // ------------------------------------------------------------- reading --

    /**
     * Read the clipboard from a focused screen of ours and send it.
     * Returns what happened, for a toast when the user asked for it.
     */
    String readAndSend(Context focused, boolean manual) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(NOTE_ID);
        if (!Prefs.clipboardText(ctx)) return "Turn on Sync text clipboard first";
        if (Prefs.deviceAddress(ctx) == null) return "Choose your computer in PhoneLink first";
        ClipboardManager cm = focused.getSystemService(ClipboardManager.class);
        if (cm == null || !cm.hasPrimaryClip()) return "Nothing to send from the clipboard";
        String text;
        try {
            ClipData clip = cm.getPrimaryClip();
            // Passwords and codes from password managers: only when asked for.
            if (!manual && isSensitive(clip)) return null;
            text = textOf(clip, focused);
        } catch (SecurityException e) {
            return "Android blocked clipboard access. Copy the text again, then retry.";
        }
        if (text == null || text.trim().isEmpty()) return "Clipboard has no text to send";
        if (recentlySetByUs()) return null;
        if (manual) lastSent = ""; // asked for: send even if it's the same text as before
        send(text);
        return "Clipboard sent to " + Prefs.deviceName(ctx);
    }

    private void send(String text) {
        if (text == null || text.trim().isEmpty()) return;
        long now = SystemClock.elapsedRealtime();
        if (text.equals(lastSent) && now - lastSentAt < 5_000) return;
        lastSent = text;
        lastSentAt = now;
        FastLink.get(ctx).sendClipboard(text);
        Log.i(TAG, "Sent copied text (" + text.length() + " characters)");
    }

    private boolean recentlySetByUs() {
        return SystemClock.elapsedRealtime() - setByUsAt < 3_000;
    }

    /** Marked sensitive by the app that copied it (password managers, OTP fields). */
    private static boolean isSensitive(ClipData clip) {
        if (clip == null || clip.getDescription() == null) return false;
        android.os.PersistableBundle extras = clip.getDescription().getExtras();
        return extras != null && extras.getBoolean("android.content.extra.IS_SENSITIVE", false);
    }

    private static String textOf(ClipData clip, Context c) {
        if (clip == null || clip.getItemCount() == 0) return null;
        CharSequence t = clip.getItemAt(0).coerceToText(c);
        return t == null ? null : t.toString();
    }
}
