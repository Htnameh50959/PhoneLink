package com.notifybridge;

import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.content.Context;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Connection problems, crashes and freezes, for the person to read and copy (ErrorLogActivity).
 * It stays on this phone, and never has a notification's or the clipboard's text in it.
 */
final class ErrorLog {
    private static final long FROZEN_MS = 3000;
    private static boolean installed;
    private static volatile Thread watcher;

    private ErrorLog() {}

    private static File file(Context c) { return new File(c.getFilesDir(), "errors.log"); }

    private static String time(long at) {
        return new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date(at));
    }

    static void add(Context c, String what) {
        android.util.Log.w("PhoneLink", what);
        String now = time(System.currentTimeMillis());
        synchronized (ErrorLog.class) {
            try (FileOutputStream out = new FileOutputStream(new File(c.getFilesDir(), "errors.tmp"))) {
                out.write(LogText.add(read(c), now, what).getBytes(StandardCharsets.UTF_8));
            } catch (IOException e) {
                return;
            }
            new File(c.getFilesDir(), "errors.tmp").renameTo(file(c));
        }
    }

    static synchronized String read(Context c) {
        try {
            return new String(Files.readAllBytes(file(c).toPath()), StandardCharsets.UTF_8);
        } catch (IOException none) {
            return "";
        }
    }

    static synchronized void clear(Context c) { file(c).delete(); }

    /** Crashes are written down before Android closes the app. */
    static synchronized void install(Context context) {
        if (installed) return;
        installed = true;
        Context c = context.getApplicationContext();
        Thread.UncaughtExceptionHandler before = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            try {
                add(c, "Crash in " + thread.getName() + ": " + android.util.Log.getStackTraceString(error));
            } catch (Throwable ignored) {
            }
            if (before != null) before.uncaughtException(thread, error);
        });
    }

    /** While PhoneLink is on screen: when it can't draw for a while (a black screen), note what it waits for. */
    static void watchScreen(Context context) {
        if (watcher != null) return;
        Context c = context.getApplicationContext();
        Handler main = new Handler(Looper.getMainLooper());
        Thread t = new Thread(() -> {
            while (watcher == Thread.currentThread()) {
                boolean[] drew = {false};
                main.post(() -> {
                    synchronized (drew) {
                        drew[0] = true;
                        drew.notifyAll();
                    }
                });
                try {
                    synchronized (drew) {
                        if (!drew[0]) drew.wait(FROZEN_MS);
                        if (!drew[0] && watcher == Thread.currentThread()) {
                            StringBuilder at = new StringBuilder("The screen froze. It was busy with:");
                            StackTraceElement[] stack = Looper.getMainLooper().getThread().getStackTrace();
                            for (int i = 0; i < Math.min(stack.length, 14); i++) at.append("\n    ").append(stack[i]);
                            add(c, at.toString());
                            while (!drew[0]) drew.wait();
                        }
                    }
                    Thread.sleep(1000);
                } catch (InterruptedException e) {
                    return;
                }
            }
        }, "screen-watch");
        t.setDaemon(true);
        watcher = t;
        t.start();
    }

    static void stopWatching() {
        Thread t = watcher;
        watcher = null;
        if (t != null) t.interrupt();
    }

    /** This phone, why Android last closed the app, then the log. */
    static String report(Context c) {
        StringBuilder out = new StringBuilder();
        String version = "?";
        try {
            version = c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName;
        } catch (android.content.pm.PackageManager.NameNotFoundException ignored) {
        }
        out.append("PhoneLink ").append(version).append(" on ").append(Build.MANUFACTURER).append(' ')
                .append(Build.MODEL).append(", Android ").append(Build.VERSION.RELEASE).append('\n');
        BluetoothSender sender = BluetoothSender.get(c);
        out.append("Computer: ").append(Prefs.deviceAddress(c) == null ? "none chosen" : Prefs.deviceName(c))
                .append(" · ").append(sender.state());
        if (sender.lastError() != null) out.append(" · ").append(sender.lastError());
        out.append('\n');
        if (Build.VERSION.SDK_INT >= 30) {
            ActivityManager am = c.getSystemService(ActivityManager.class);
            int n = 0;
            for (ApplicationExitInfo info : am.getHistoricalProcessExitReasons(null, 0, 15)) {
                String why = info.getReason() == ApplicationExitInfo.REASON_ANR ? "it didn't respond"
                        : info.getReason() == ApplicationExitInfo.REASON_CRASH
                        || info.getReason() == ApplicationExitInfo.REASON_CRASH_NATIVE ? "it crashed"
                        : info.getReason() == ApplicationExitInfo.REASON_LOW_MEMORY ? "the phone was low on memory" : null;
                if (why == null || n++ == 5) continue;
                out.append("Android closed PhoneLink at ").append(time(info.getTimestamp())).append(": ").append(why).append('\n');
            }
        }
        String log = read(c);
        return out.append('\n').append(log.isEmpty() ? "No problems recorded.\n" : log).toString();
    }
}
