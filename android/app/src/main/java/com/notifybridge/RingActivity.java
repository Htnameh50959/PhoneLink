package com.notifybridge;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * "Your computer is ringing this phone", with a big Stop button. Also over the lock screen.
 * Back and the volume keys stop it too. The notification has the same button, for when
 * Android doesn't let the popup open.
 */
public final class RingActivity extends Activity {

    private static final String CHANNEL = "find_phone";
    private static final int NOTE_ID = 7701;
    private static volatile RingActivity current;

    /** The Stop button of the notification, and swiping it away. */
    public static final class Stop extends BroadcastReceiver {
        @Override
        public void onReceive(Context c, Intent intent) { FastLink.get(c).stopRinging(); }
    }

    static void show(Context c) {
        Intent open = new Intent(c, RingActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_USER_ACTION);
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm != null) {
            if (nm.getNotificationChannel(CHANNEL) == null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL, "Computer rings this phone",
                        NotificationManager.IMPORTANCE_HIGH);
                ch.setSound(null, null);        // the ringing itself is the sound
                ch.enableVibration(false);
                ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
                nm.createNotificationChannel(ch);
            }
            PendingIntent stop = PendingIntent.getBroadcast(c, 0, new Intent(c, Stop.class),
                    PendingIntent.FLAG_IMMUTABLE);
            PendingIntent popup = PendingIntent.getActivity(c, 3, open,
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            nm.notify(NOTE_ID, new Notification.Builder(c, CHANNEL)
                    .setSmallIcon(R.drawable.ic_bell)
                    .setContentTitle(Prefs.deviceName(c) + " is ringing this phone")
                    .setContentText("Tap Stop to end it")
                    .setCategory(Notification.CATEGORY_ALARM)
                    .setVisibility(Notification.VISIBILITY_PUBLIC)
                    .setContentIntent(popup)
                    .setFullScreenIntent(popup, true)
                    .setDeleteIntent(stop)
                    .addAction(new Notification.Action.Builder(null, "Stop ringing", stop).build())
                    .build());
        }
        if (PhoneControlService.canOpenScreens(c)) {
            try {
                c.startActivity(open);
            } catch (RuntimeException ignored) {
            }
        }
    }

    static void hide(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(NOTE_ID);
        RingActivity a = current;
        if (a != null) a.runOnUiThread(a::finish);
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        current = this;
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                    | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setFinishOnTouchOutside(false);     // a tap beside it must not leave it ringing without a button

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setPadding(dp(28), dp(28), dp(28), dp(24));

        ImageView bell = new ImageView(this);
        bell.setImageResource(R.drawable.ic_bell);
        bell.setColorFilter(getColor(R.color.bad));
        box.addView(bell, new LinearLayout.LayoutParams(dp(52), dp(52)));

        TextView title = new TextView(this);
        title.setText(Prefs.deviceName(this) + " is ringing this phone");
        title.setTextColor(getColor(R.color.text));
        title.setTextSize(20);
        title.setGravity(Gravity.CENTER);
        title.setPadding(0, dp(16), 0, dp(22));
        box.addView(title);

        Button stop = new Button(this);
        stop.setText("Stop ringing");
        stop.setAllCaps(false);
        stop.setTextSize(18);
        stop.setTextColor(getColor(R.color.bad));
        stop.setBackgroundResource(R.drawable.btn_danger);
        stop.setStateListAnimator(null);
        stop.setOnClickListener(v -> stop());
        box.addView(stop, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(60)));

        setContentView(box);
        getWindow().setLayout(Math.min(getResources().getDisplayMetrics().widthPixels, dp(420)),
                ViewGroup.LayoutParams.WRAP_CONTENT);
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (!FastLink.get(this).isRinging()) finish();      // it ended while this was opening
    }

    @Override
    protected void onDestroy() {
        if (current == this) current = null;
        super.onDestroy();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() { stop(); }

    @Override
    public boolean onKeyDown(int key, KeyEvent event) {
        if (key == KeyEvent.KEYCODE_VOLUME_DOWN || key == KeyEvent.KEYCODE_VOLUME_UP) {
            stop();
            return true;
        }
        return super.onKeyDown(key, event);
    }

    private void stop() {
        FastLink.get(this).stopRinging();
        finish();
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }
}
