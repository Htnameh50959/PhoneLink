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
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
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
    private LinearLayout list, group;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setTitle("Computer access");
        ScrollView scroll = new ScrollView(this);
        scroll.setClipToPadding(false);
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        list.setPadding(pad, dp(16), pad, dp(28));
        scroll.addView(list);
        setContentView(scroll);
        // Edge to edge (Android 15+): keep clear of the status and navigation bars.
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            int[] bars = Ui.bars(insets);
            list.setPadding(pad + bars[0], dp(16) + bars[1], pad + bars[2], dp(28) + bars[3]);
            return insets;
        });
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
        View back = Ui.circleButton(this, R.drawable.ic_back, "Back", v -> finish());
        list.addView(back);
        TextView title = Ui.pageTitle(this, "Computer access");
        title.setPadding(dp(2), dp(16), 0, 0);
        list.addView(title);
        TextView sub = Ui.text(this, 14, R.color.text2, false);
        sub.setText("What " + Prefs.deviceName(this) + " may use on this phone. Only the paired, "
                + "authenticated computer can reach any of it.");
        sub.setLineSpacing(Ui.dp(this, 2), 1f);
        sub.setPadding(dp(2), dp(4), 0, dp(20));
        list.addView(sub);
        group = Ui.card(this);
        group.setPadding(0, dp(4), 0, dp(4));
        list.addView(group);

        row(R.drawable.ic_folder, Ui.Hue.ORANGE, "All files", "Browse, upload, rename and delete phone files from File EasyShare",
                allFiles(this), this::askFiles);
        row(R.drawable.ic_photo, Ui.Hue.GREEN, "Photos and videos", "Phone gallery, downloads and automatic photo backup",
                media(this), () -> request(Build.VERSION.SDK_INT >= 33
                        ? new String[]{Manifest.permission.READ_MEDIA_IMAGES, Manifest.permission.READ_MEDIA_VIDEO}
                        : new String[]{Manifest.permission.READ_EXTERNAL_STORAGE}));
        row(R.drawable.ic_calendar, Ui.Hue.RED, "Calendar", "See and edit phone calendar events on the computer",
                granted(this, Manifest.permission.READ_CALENDAR) && granted(this, Manifest.permission.WRITE_CALENDAR),
                () -> request(new String[]{Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR}));
        if (SmsStore.inThisApk(this)) {
            row(R.drawable.ic_bell, Ui.Hue.TEAL, "Messages", "Read and answer SMS chats on the computer",
                    SmsStore.allowed(this),
                    () -> request(new String[]{Manifest.permission.READ_SMS, Manifest.permission.SEND_SMS,
                            Manifest.permission.READ_CONTACTS}));
        }
        row(R.drawable.ic_camera, Ui.Hue.PURPLE, "Camera", "Use the phone as the computer's webcam",
                granted(this, Manifest.permission.CAMERA),
                () -> request(new String[]{Manifest.permission.CAMERA}));
        row(R.drawable.ic_rotate, Ui.Hue.CYAN, "Rotate screen and hotspot", "Turn the screen from the mirror window, and the hotspot on or off (Modify system settings)",
                Build.VERSION.SDK_INT < 23 || Settings.System.canWrite(this),
                () -> startActivity(new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                        Uri.parse("package:" + getPackageName()))));
        row(R.drawable.ic_mouse, Ui.Hue.INDIGO, "Control from computer", "Clicks and typing from the computer, second screen, shared mouse and the hotspot switch",
                PhoneControlService.available(this),
                () -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        list.addView(Ui.footer(this, "Each button opens Android's own permission screen. "
                + "Change your mind there at any time."));
    }

    /** Icon, name, what it's for, Allowed / Not allowed, and the button to change it. */
    private void row(int icon, Ui.Hue hue, String name, String detail, boolean ok, Runnable grant) {
        if (group.getChildCount() > 0) group.addView(Ui.divider(this, 68));
        Ui.Row row = new Ui.Row(this, icon, hue, name, detail);
        row.view.setBackground(null);
        row.view.setGravity(Gravity.TOP);
        ((LinearLayout.LayoutParams) row.icon.getLayoutParams()).topMargin = dp(2);
        LinearLayout col = (LinearLayout) row.title.getParent();
        TextView state = Ui.badge(this, ok ? "Allowed" : "Not allowed",
                ok ? R.color.good : R.color.warn, ok ? R.color.good_soft : R.color.warn_soft);
        LinearLayout.LayoutParams sl = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        sl.topMargin = dp(8);
        col.addView(state, sl);
        Button b = new Button(this);
        b.setText(ok ? "Change" : "Allow");
        b.setTextSize(14);
        Ui.stylePill(b, ok ? Ui.Pill.TONAL : Ui.Pill.PRIMARY);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setPadding(dp(16), 0, dp(16), 0);
        b.setOnClickListener(v -> grant.run());
        LinearLayout.LayoutParams bl = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(36));
        bl.setMarginStart(dp(10));
        bl.topMargin = dp(4);
        row.view.addView(b, bl);
        group.addView(row.view);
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
            case "sms": label = "your SMS messages"; break;
            case "camera": label = "the camera"; break;
            case "rotate": label = "screen rotation"; break;
            case "hotspot": label = "the hotspot (Modify system settings)"; break;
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
