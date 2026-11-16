package com.notifybridge;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.provider.Settings;
import android.view.accessibility.AccessibilityManager;
import java.util.List;

/**
 * Checks whether PhoneLink's own Accessibility service (PhoneControlService) is
 * enabled, using Android's normal API (never WRITE_SECURE_SETTINGS or a
 * watchdog).
 *
 * If disabled, the app shows a notification / in-app message and lets the user
 * turn it on manually — it never force-re-enables the service.
 *
 * Accessibility is optional in PhoneLink: it is only needed for "Control from
 * computer" (clicks, scrolling, typing while the screen is shown there).
 */
public final class AccessibilityStatus {

    private AccessibilityStatus() {
    }

    /** True when PhoneControlService is turned on in Accessibility settings. */
    public static boolean isAccessibilityEnabled(Context context) {
        AccessibilityManager manager = (AccessibilityManager) context.getSystemService(Context.ACCESSIBILITY_SERVICE);
        if (manager == null) return false;
        List<AccessibilityServiceInfo> services =
                manager.getEnabledAccessibilityServiceList(AccessibilityServiceInfo.FEEDBACK_ALL_MASK);
        String pkg = context.getPackageName();
        for (AccessibilityServiceInfo info : services) {
            if (info.getResolveInfo() != null
                    && info.getResolveInfo().serviceInfo != null
                    && pkg.equals(info.getResolveInfo().serviceInfo.packageName)) {
                return true;
            }
        }
        return false;
    }

    /** Open the system Accessibility settings so the user can turn PhoneLink on. */
    public static void openSettings(Context context) {
        context.startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }

    /** Show a one-shot notification asking the user to enable Accessibility manually. */
    public static void showEnableNotification(Context context) {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        String channel = "phonellink_a11y";
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel a11y = new NotificationChannel(channel, "PhoneLink accessibility",
                    NotificationManager.IMPORTANCE_DEFAULT);
            a11y.setDescription("Turn on PhoneLink's Accessibility service so your computer can control this phone.");
            nm.createNotificationChannel(a11y);
        }
        Intent intent = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
        android.app.PendingIntent pi = android.app.PendingIntent.getActivity(context, 0, intent,
                android.app.PendingIntent.FLAG_IMMUTABLE | android.app.PendingIntent.FLAG_UPDATE_CURRENT);
        Notification n = new Notification.Builder(context, channel)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle("PhoneLink needs Accessibility")
                .setContentText("Turn on \"PhoneLink: control from computer\" in Accessibility settings so your computer can control this phone.")
                .setContentIntent(pi)
                .setAutoCancel(true)
                .build();
        nm.notify(1002, n);
    }
}
