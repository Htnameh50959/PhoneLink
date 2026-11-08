package com.notifybridge;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.format.DateUtils;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

public class MainActivity extends Activity {

    private View statusHalo, statusDot;
    private TextView statusTitle, statusDetail, statSent, statWaiting;
    private Button btnConnect;
    private LinearLayout steps, recentList;
    private View restrictedHelp;
    private Step stepAccess, stepBluetooth, stepComputer;
    private int shownRecentVersion = -1;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable refresher = new Runnable() {
        @Override public void run() {
            refresh();
            handler.postDelayed(this, 1000);
        }
    };

    /** One row of the setup checklist. */
    private final class Step {
        final TextView badge, title, subtitle;
        final Button action;
        final int number;

        Step(int number, String titleText, View.OnClickListener onClick) {
            View row = LayoutInflater.from(MainActivity.this).inflate(R.layout.row_step, steps, false);
            this.number = number;
            badge = row.findViewById(R.id.badge);
            title = row.findViewById(R.id.title);
            subtitle = row.findViewById(R.id.subtitle);
            action = row.findViewById(R.id.action);
            title.setText(titleText);
            action.setOnClickListener(onClick);
            if (steps.getChildCount() > 0) steps.addView(divider());
            steps.addView(row);
        }

        void set(boolean done, String sub, String doneAction, String todoAction) {
            subtitle.setText(sub);
            badge.setText(done ? "✓" : String.valueOf(number));
            badge.setTextColor(color(done ? R.color.on_accent : R.color.on_tonal));
            badge.setBackground(circle(color(done ? R.color.good : R.color.tonal)));
            if (done && doneAction == null) {
                action.setVisibility(View.GONE);
            } else {
                action.setVisibility(View.VISIBLE);
                action.setText(done ? doneAction : todoAction);
                action.setBackgroundResource(done ? R.drawable.btn_tonal : R.drawable.btn_primary);
                action.setTextColor(color(done ? R.color.on_tonal : R.color.on_accent));
            }
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        View content = findViewById(R.id.content);
        int baseTop = content.getPaddingTop(), baseBottom = content.getPaddingBottom();
        // Android 15 draws apps edge-to-edge: keep content clear of the status and navigation bars.
        findViewById(R.id.scroll).setOnApplyWindowInsetsListener((v, insets) -> {
            int top, bottom;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars());
                top = bars.top;
                bottom = bars.bottom;
            } else {
                top = insets.getSystemWindowInsetTop();
                bottom = insets.getSystemWindowInsetBottom();
            }
            content.setPadding(content.getPaddingLeft(), baseTop + top,
                    content.getPaddingRight(), baseBottom + bottom);
            return insets;
        });

        statusHalo = findViewById(R.id.statusHalo);
        statusDot = findViewById(R.id.statusDot);
        statusTitle = findViewById(R.id.statusTitle);
        statusDetail = findViewById(R.id.statusDetail);
        statSent = findViewById(R.id.statSent);
        statWaiting = findViewById(R.id.statWaiting);
        btnConnect = findViewById(R.id.btnConnect);
        steps = findViewById(R.id.steps);
        recentList = findViewById(R.id.recent);
        restrictedHelp = findViewById(R.id.restrictedHelp);

        stepAccess = new Step(1, "Notification access", v -> openNotificationAccess());
        stepBluetooth = new Step(2, "Bluetooth permission", v -> requestBluetoothPermission());
        stepComputer = new Step(3, "Your computer", v -> chooseDevice());

        findViewById(R.id.btnTest).setOnClickListener(v -> sendTest());
        btnConnect.setOnClickListener(v -> {
            if (Prefs.deviceAddress(this) == null) {
                chooseDevice();
            } else {
                BluetoothSender.get(this).connectNow();
                toast("Connecting…");
            }
        });
        findViewById(R.id.btnAppInfo).setOnClickListener(v -> startActivity(new Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.fromParts("package", getPackageName(), null))));

        Switch enabled = findViewById(R.id.swEnabled);
        enabled.setChecked(Prefs.enabled(this));
        enabled.setOnCheckedChangeListener((b, on) -> {
            Prefs.setEnabled(this, on);
            refresh();
        });
        Switch ongoing = findViewById(R.id.swOngoing);
        ongoing.setChecked(Prefs.includeOngoing(this));
        ongoing.setOnCheckedChangeListener((b, on) -> Prefs.setIncludeOngoing(this, on));
    }

    @Override
    protected void onResume() {
        super.onResume();
        handler.post(refresher);
    }

    @Override
    protected void onPause() {
        super.onPause();
        handler.removeCallbacks(refresher);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        refresh();
        if (hasBluetoothPermission() && Prefs.deviceAddress(this) == null) chooseDevice();
    }

    // -------------------------------------------------------------- render --
    private void refresh() {
        boolean access = hasNotificationAccess();
        boolean bt = hasBluetoothPermission();
        String addr = Prefs.deviceAddress(this);

        stepAccess.set(access,
                access ? "Notify Bridge can read new notifications" : "Lets the app see notifications",
                null, "Allow");
        stepBluetooth.set(bt,
                bt ? "Allowed" : "Needed to talk to your computer",
                null, "Allow");
        stepComputer.set(addr != null,
                addr != null ? Prefs.deviceName(this) : "Pick it from your paired devices",
                "Change", "Choose");
        restrictedHelp.setVisibility(access ? View.GONE : View.VISIBLE);

        renderStatus(access, bt, addr);
        renderRecent();
    }

    private void renderStatus(boolean access, boolean bt, String addr) {
        BluetoothSender sender = BluetoothSender.get(this);
        int waiting = sender.waiting();
        statSent.setText(String.valueOf(sender.sentCount()));
        statWaiting.setText(String.valueOf(waiting));

        String title, detail;
        int tone;
        boolean showConnect = true;
        if (!access || !bt || addr == null) {
            title = "Finish setup";
            detail = "Complete the steps below to start";
            tone = R.color.warn;
            showConnect = false;
        } else if (!Prefs.enabled(this)) {
            title = "Paused";
            detail = "Forwarding is turned off";
            tone = R.color.idle;
        } else {
            switch (sender.state()) {
                case CONNECTED:
                    title = "Connected";
                    detail = "Sending to " + Prefs.deviceName(this);
                    tone = R.color.good;
                    showConnect = false;
                    break;
                case CONNECTING:
                    title = "Connecting…";
                    detail = "Reaching " + Prefs.deviceName(this);
                    tone = R.color.warn;
                    break;
                case OFFLINE:
                    title = "Can't reach computer";
                    detail = friendly(sender.lastError()) + " Retrying every 30 s.";
                    tone = R.color.bad;
                    break;
                default:
                    title = "Ready";
                    detail = "Connects when the next notification arrives";
                    tone = R.color.accent;
            }
        }
        statusTitle.setText(title);
        statusDetail.setText(detail);
        int c = color(tone);
        statusDot.setBackground(circle(c));
        statusHalo.setBackground(circle((c & 0x00FFFFFF) | 0x33000000));
        btnConnect.setVisibility(showConnect ? View.VISIBLE : View.GONE);
    }

    private static String friendly(String error) {
        if (error == null) return "Is the receiver running on your computer?";
        String e = error.toLowerCase();
        if (e.contains("bluetooth is off")) return "Bluetooth is off on this phone.";
        if (e.contains("permission")) return "Bluetooth permission is missing.";
        if (e.contains("read failed") || e.contains("timeout") || e.contains("refused")
                || e.contains("closed") || e.contains("disconnected")) {
            return "Make sure the receiver is running and the computer's Bluetooth is on.";
        }
        return error + ".";
    }

    private void renderRecent() {
        BluetoothSender sender = BluetoothSender.get(this);
        List<BluetoothSender.Sent> items = sender.recent();
        // relative times change every minute, so rebuild at least that often
        int version = sender.changeCounter() * 1440 + (int) (System.currentTimeMillis() / 60_000 % 1440);
        if (version == shownRecentVersion) return;
        shownRecentVersion = version;

        recentList.removeAllViews();
        if (items.isEmpty()) {
            TextView empty = new TextView(this);
            empty.setText("Nothing sent yet. New notifications will show up here.");
            empty.setTextColor(color(R.color.text2));
            empty.setTextSize(14);
            empty.setPadding(dp(20), dp(16), dp(20), dp(16));
            recentList.addView(empty);
            return;
        }
        LayoutInflater inf = LayoutInflater.from(this);
        for (int i = 0; i < items.size(); i++) {
            BluetoothSender.Sent s = items.get(i);
            View row = inf.inflate(R.layout.row_recent, recentList, false);
            TextView initial = row.findViewById(R.id.initial);
            String app = s.app.isEmpty() ? "App" : s.app;
            initial.setText(app.substring(0, 1).toUpperCase());
            initial.setBackground(circle(color(R.color.tonal)));
            ((TextView) row.findViewById(R.id.app)).setText(app);
            ((TextView) row.findViewById(R.id.time)).setText(
                    DateUtils.getRelativeTimeSpanString(s.time, System.currentTimeMillis(),
                            DateUtils.MINUTE_IN_MILLIS));
            ((TextView) row.findViewById(R.id.title)).setText(s.title.isEmpty() ? app : s.title);
            TextView text = row.findViewById(R.id.text);
            text.setText(s.text);
            text.setVisibility(s.text.isEmpty() ? View.GONE : View.VISIBLE);
            if (i > 0) recentList.addView(divider());
            recentList.addView(row);
        }
    }

    // ------------------------------------------------------------- actions --
    private boolean hasNotificationAccess() {
        String flat = Settings.Secure.getString(getContentResolver(), "enabled_notification_listeners");
        return flat != null && flat.contains(getPackageName());
    }

    private boolean hasBluetoothPermission() {
        return Build.VERSION.SDK_INT < 31
                || checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
    }

    private void openNotificationAccess() {
        startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS));
    }

    private void requestBluetoothPermission() {
        if (!hasBluetoothPermission()) {
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT}, 1);
        }
    }

    private void chooseDevice() {
        if (!hasBluetoothPermission()) {
            requestBluetoothPermission();
            return;
        }
        BluetoothManager bm = getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = bm == null ? null : bm.getAdapter();
        if (adapter == null) { toast("This phone has no Bluetooth"); return; }
        if (!adapter.isEnabled()) { toast("Turn Bluetooth on first"); return; }

        List<BluetoothDevice> devices = new ArrayList<>(adapter.getBondedDevices());
        if (devices.isEmpty()) {
            new AlertDialog.Builder(this)
                    .setTitle("No paired devices")
                    .setMessage("Pair your computer in Bluetooth settings first, then come back.")
                    .setPositiveButton("Open Bluetooth settings",
                            (d, w) -> startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)))
                    .setNegativeButton("Cancel", null)
                    .show();
            return;
        }
        String current = Prefs.deviceAddress(this);
        String[] labels = new String[devices.size()];
        int checked = -1;
        for (int i = 0; i < devices.size(); i++) {
            BluetoothDevice d = devices.get(i);
            labels[i] = d.getName() == null ? d.getAddress() : d.getName();
            if (d.getAddress().equals(current)) checked = i;
        }
        new AlertDialog.Builder(this)
                .setTitle("Send notifications to")
                .setSingleChoiceItems(labels, checked, (dlg, which) -> {
                    BluetoothDevice d = devices.get(which);
                    Prefs.setDevice(this, d.getAddress(), labels[which]);
                    BluetoothSender.get(this).reset();
                    BluetoothSender.get(this).connectNow();
                    dlg.dismiss();
                    refresh();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void sendTest() {
        if (Prefs.deviceAddress(this) == null) {
            chooseDevice();
            return;
        }
        try {
            JSONObject j = new JSONObject();
            j.put("type", "notification");
            j.put("app", "Notify Bridge");
            j.put("package", getPackageName());
            j.put("title", "Test from " + Build.MODEL);
            j.put("text", "If you can read this on your computer, it works 🎉");
            j.put("time", System.currentTimeMillis());
            BluetoothSender.get(this).send(j);
            toast("Test sent — check your computer");
        } catch (JSONException ignored) {
        }
    }

    // ------------------------------------------------------------- helpers --
    private View divider() {
        View v = new View(this);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1));
        lp.setMarginStart(dp(20));
        lp.setMarginEnd(dp(20));
        v.setLayoutParams(lp);
        v.setBackgroundColor(color(R.color.divider));
        return v;
    }

    private static GradientDrawable circle(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.OVAL);
        d.setColor(color);
        return d;
    }

    private int color(int res) {
        return getColor(res);
    }

    private void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
