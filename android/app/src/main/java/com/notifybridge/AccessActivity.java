package com.notifybridge;

import android.Manifest;
import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.Settings;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/**
 * "Computer access": one place to grant what the computer's features need —
 * all files (File EasyShare), photos and videos (Gallery and backup), calendar,
 * camera (webcam) and system settings (rotate from the mirror window). Each row
 * shows the real Android state and opens Android's own permission screen.
 */
public final class AccessActivity extends Activity {

    private static final String CHANNEL = "access";
    private static final int NOTE_ID = 7401;
    private LinearLayout list;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setTitle("Computer access");
        ScrollView scroll = new ScrollView(this);
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        list.setPadding(pad, pad, pad, pad);
        scroll.addView(list);
        setContentView(scroll);
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(NOTE_ID);
    }

    @Override
    protected void onResume() {
        super.onResume();
        build();
    }

    private void build() {
        list.removeAllViews();
        TextView title = new TextView(this);
        title.setText("Computer access");
        title.setTextSize(24);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        list.addView(title);
        TextView sub = new TextView(this);
        sub.setText("What " + Prefs.deviceName(this) + " may use on this phone. Only the paired, "
                + "authenticated computer can reach any of it.");
        sub.setPadding(0, dp(4), 0, dp(16));
        list.addView(sub);

        row("All files", "Browse, upload, rename and delete phone files from File EasyShare",
                allFiles(this), this::askFiles);
        row("Photos and videos", "Phone gallery, downloads and automatic photo backup",
                media(this), () -> request(Build.VERSION.SDK_INT >= 33
                        ? new String[]{Manifest.permission.READ_MEDIA_IMAGES, Manifest.permission.READ_MEDIA_VIDEO}
                        : new String[]{Manifest.permission.READ_EXTERNAL_STORAGE}));
        row("Calendar", "See and edit phone calendar events on the computer",
                granted(this, Manifest.permission.READ_CALENDAR) && granted(this, Manifest.permission.WRITE_CALENDAR),
                () -> request(new String[]{Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR}));
        row("Camera", "Use the phone as the computer's webcam",
                granted(this, Manifest.permission.CAMERA),
                () -> request(new String[]{Manifest.permission.CAMERA}));
        row("Rotate screen", "Let the mirror window turn the phone screen (Modify system settings)",
                Build.VERSION.SDK_INT < 23 || Settings.System.canWrite(this),
                () -> startActivity(new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                        Uri.parse("package:" + getPackageName()))));
        row("Control from computer", "Clicks and typing from the computer, second screen and shared mouse",
                PhoneControlService.enabled() && Prefs.controlWanted(this),
                () -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
    }

    private void row(String name, String detail, boolean ok, Runnable grant) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setPadding(0, dp(10), 0, dp(10));
        LinearLayout text = new LinearLayout(this);
        text.setOrientation(LinearLayout.VERTICAL);
        TextView t = new TextView(this);
        t.setText(name);
        t.setTextSize(17);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        TextView d = new TextView(this);
        d.setText(detail + (ok ? "\nAllowed" : "\nNot allowed"));
        text.addView(t);
        text.addView(d);
        row.addView(text, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        Button b = new Button(this);
        b.setText(ok ? "Change" : "Allow");
        b.setOnClickListener(v -> grant.run());
        row.addView(b);
        list.addView(row);
    }

    private void askFiles() {
        if (Build.VERSION.SDK_INT >= 30) {
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:" + getPackageName())));
            } catch (RuntimeException e) {
                startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
            }
        } else {
            request(new String[]{Manifest.permission.READ_EXTERNAL_STORAGE,
                    Manifest.permission.WRITE_EXTERNAL_STORAGE});
        }
    }

    private void request(String[] permissions) {
        requestPermissions(permissions, 1);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        build();
    }

    // ---------------------------------------------------------------- state --

    static boolean granted(Context c, String permission) {
        return c.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    static boolean allFiles(Context c) {
        if (Build.VERSION.SDK_INT >= 30) return Environment.isExternalStorageManager();
        return granted(c, Manifest.permission.READ_EXTERNAL_STORAGE);
    }

    static boolean media(Context c) {
        if (allFiles(c)) return true;
        if (Build.VERSION.SDK_INT >= 33) {
            return granted(c, Manifest.permission.READ_MEDIA_IMAGES) && granted(c, Manifest.permission.READ_MEDIA_VIDEO);
        }
        return granted(c, Manifest.permission.READ_EXTERNAL_STORAGE);
    }

    /** The computer needs a permission it doesn't have: ask with a notification. */
    static void ask(Context c, String what) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Computer asks for access",
                    NotificationManager.IMPORTANCE_HIGH));
        }
        String label;
        switch (what == null ? "" : what) {
            case "files": label = "your files"; break;
            case "media": label = "your photos and videos"; break;
            case "calendar": label = "your calendar"; break;
            case "camera": label = "the camera"; break;
            case "rotate": label = "screen rotation"; break;
            default: label = "more of this phone";
        }
        PendingIntent open = PendingIntent.getActivity(c, 3,
                new Intent(c, AccessActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        nm.notify(NOTE_ID, new Notification.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle(Prefs.deviceName(c) + " asks for " + label)
                .setContentText("Tap to choose what the computer may use")
                .setContentIntent(open)
                .setAutoCancel(true)
                .build());
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
