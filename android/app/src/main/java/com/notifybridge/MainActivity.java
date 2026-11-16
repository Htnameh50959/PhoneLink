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
    private View restrictedHelp, setupSection, actionSplit;
    private TextView computerName;
    private Step stepAccess, stepBluetooth, stepComputer, stepWifi;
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
            badge.setTextColor(0xFFFFFFFF);
            badge.setBackground(tile(color(done ? R.color.good : R.color.accent)));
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
        setupSection = findViewById(R.id.setupSection);
        actionSplit = findViewById(R.id.actionSplit);
        computerName = findViewById(R.id.computerName);
        findViewById(R.id.rowComputer).setOnClickListener(v -> chooseDevice());

        stepAccess = new Step(1, "Notification access", v -> openNotificationAccess());
        stepBluetooth = new Step(2, "Bluetooth permission", v -> requestBluetoothPermission());
        stepComputer = new Step(3, "Your computer", v -> chooseDevice());
        stepWifi = new Step(4, "Fast transfers", v -> requestWifiPermission());
        FileTransfer.get(this).start();

        findViewById(R.id.btnTest).setOnClickListener(v -> sendTest());
        findViewById(R.id.btnSendPhotos).setOnClickListener(v -> pickToSend(true));
        findViewById(R.id.btnSendFiles).setOnClickListener(v -> pickToSend(false));
        findViewById(R.id.btnTransfers).setOnClickListener(v ->
                startActivity(new Intent(this, TransferActivity.class)));
        findViewById(R.id.rowRemote).setOnClickListener(v -> {
            if (Prefs.deviceAddress(this) == null) {
                chooseDevice();
                return;
            }
            startActivity(new Intent(this, RemoteActivity.class));
        });
        findViewById(R.id.rowMirror).setOnClickListener(v -> {
            if (Prefs.deviceAddress(this) == null) {
                chooseDevice();
            } else if (MirrorService.running()) {
                stopService(new Intent(this, MirrorService.class));
                handler.postDelayed(this::refresh, 300);
            } else {
                MirrorService.start(this);
            }
        });
        findViewById(R.id.rowPhoneControl).setOnClickListener(v -> {
            if (!PhoneControlService.allowed(this)) {
                toast("Turn on \"PhoneLink: control from computer\"");
            } else {
                Prefs.setControlWanted(this, false); // turning it off here: don't switch it back on
                toast("You can turn it off here");
            }
            startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
        });
        btnConnect.setOnClickListener(v -> {
            if (Prefs.deviceAddress(this) == null) {
                chooseDevice();
            } else {
                BluetoothSender.get(this).connectNow();
                toast("Connecting…");
            }
        });
        findViewById(R.id.btnShowQR).setOnClickListener(v -> showQRCode());
        findViewById(R.id.btnScanQR).setOnClickListener(v -> scanQRCode());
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
        // Ask once, so Answer / Decline on the computer work even without buttons on the call notification.
        if (Prefs.calls(this) && !CallRelay.hasPhoneState(this)
                && !getSharedPreferences("notify_bridge", MODE_PRIVATE).getBoolean("asked_calls2", false)) {
            getSharedPreferences("notify_bridge", MODE_PRIVATE).edit().putBoolean("asked_calls2", true).apply();
            askCallPermission();
        }
        Switch calls = findViewById(R.id.swCalls);
        calls.setChecked(Prefs.calls(this));
        calls.setOnCheckedChangeListener((b, on) -> {
            Prefs.setCalls(this, on);
            if (on) askCallPermission();
        });
        Switch clipboard = findViewById(R.id.swClipboard);
        clipboard.setChecked(Prefs.clipboardSync(this));
        clipboard.setOnCheckedChangeListener((b, on) -> Prefs.setClipboardSync(this, on));
    }

    @Override
    protected void onResume() {
        super.onResume();
        PhoneControlService.repair(this);
        handler.post(refresher);
    }

    @Override
    protected void onPause() {
        super.onPause();
        handler.removeCallbacks(refresher);
    }

    /** Phone state (when it rings), call log and contacts (who), answer/end calls (the buttons). */
    private void askCallPermission() {
        for (String p : CallRelay.permissions()) {
            if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(CallRelay.permissions(), 3);
                return;
            }
        }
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
                access ? "PhoneLink can read new notifications" : "Lets the app see notifications",
                null, "Allow");
        stepBluetooth.set(bt,
                bt ? "Allowed" : "Needed to talk to your computer",
                null, "Allow");
        stepComputer.set(addr != null,
                addr != null ? Prefs.deviceName(this) : "Pick it from your paired devices",
                "Change", "Choose");
        boolean wifi = FastLink.hasPermission(this);
        stepWifi.set(wifi,
                wifi ? "Files go over Wi-Fi Direct: share them to PhoneLink"
                        : "Nearby devices, for sending files over Wi-Fi Direct",
                null, "Allow");
        restrictedHelp.setVisibility(access ? View.GONE : View.VISIBLE);
        // Setup steps only while something's missing; the computer stays in Options.
        setupSection.setVisibility(access && bt && addr != null && wifi ? View.GONE : View.VISIBLE);
        computerName.setText(addr != null ? Prefs.deviceName(this) : "Choose");

        ((TextView) findViewById(R.id.mirrorTitle)).setText(MirrorService.running()
                ? "Stop showing this screen" : "Show this screen on computer");
        ((TextView) findViewById(R.id.phoneControlSub)).setText(PhoneControlService.allowed(this)
                ? "On: clicks, scrolling and typing from the computer"
                : "Off. Tap, then turn on PhoneLink in Accessibility");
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
            title = "Not set up yet";
            detail = "Finish the steps below";
            tone = R.color.warn;
            showConnect = false;
        } else if (!Prefs.enabled(this)) {
            title = Prefs.deviceName(this);
            detail = "Paused · forwarding is off";
            tone = R.color.idle;
        } else {
            switch (sender.state()) {
                case CONNECTED:
                    title = Prefs.deviceName(this);
                    detail = "Connected";
                    tone = R.color.good;
                    showConnect = false;
                    break;
                case CONNECTING:
                    title = Prefs.deviceName(this);
                    detail = "Connecting…";
                    tone = R.color.warn;
                    break;
                case OFFLINE:
                    title = Prefs.deviceName(this);
                    detail = "Can't reach it · " + friendly(sender.lastError());
                    tone = R.color.bad;
                    break;
                default:
                    title = Prefs.deviceName(this);
                    detail = "Ready · connects when something arrives";
                    tone = R.color.accent;
            }
        }
        statusTitle.setText(title);
        statusDetail.setText(detail);
        int c = color(tone);
        GradientDrawable dot = circle(c);
        dot.setStroke(dp(2), color(R.color.card)); // a ring so it sits cleanly on the halo
        statusDot.setBackground(dot);
        statusHalo.setBackground(circle(color(R.color.tonal)));
        btnConnect.setVisibility(showConnect ? View.VISIBLE : View.GONE);
        actionSplit.setVisibility(showConnect ? View.VISIBLE : View.GONE);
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
            // each app keeps its own colour, so the list is easy to scan
            int[] palette = {0xFF0A84FF, 0xFFFF9500, 0xFF34C759, 0xFF5856D6, 0xFFFF2D55, 0xFF30B0C7, 0xFFAF52DE};
            initial.setBackground(tile(palette[Math.abs(app.hashCode()) % palette.length]));
            ((TextView) row.findViewById(R.id.app)).setText(app);
            long ago = System.currentTimeMillis() - s.time;
            ((TextView) row.findViewById(R.id.time)).setText(ago < 60_000 ? "Now"
                    : DateUtils.getRelativeTimeSpanString(s.time, System.currentTimeMillis(),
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

    private static final int PICK_FILES = 10;

    /** Pick photos/videos (the system photo picker) or any files, then send them to the computer. */
    private void pickToSend(boolean photos) {
        if (Prefs.deviceAddress(this) == null) {
            toast("Choose your computer first");
            chooseDevice();
            return;
        }
        if (!FastLink.hasPermission(this)) {
            toast("Allow Nearby devices first, for Wi-Fi Direct");
            requestWifiPermission();
            return;
        }
        Intent pick;
        if (photos && Build.VERSION.SDK_INT >= 33) {
            pick = new Intent(android.provider.MediaStore.ACTION_PICK_IMAGES)
                    .putExtra(android.provider.MediaStore.EXTRA_PICK_IMAGES_MAX,
                            android.provider.MediaStore.getPickImagesMaxLimit());
        } else {
            pick = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                    .addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*")
                    .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
            if (photos) pick.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"image/*", "video/*"});
        }
        try {
            startActivityForResult(pick, PICK_FILES);
        } catch (android.content.ActivityNotFoundException e) {
            toast("No file picker on this phone");
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == 9002) {
            // Camera photo taken - now show manual entry dialog
            // (Android has no built-in QR decoder without external libraries)
            showManualQRDialog();
            return;
        }
        if (requestCode == 9001) {
            if (resultCode == RESULT_OK && data != null) {
                String contents = data.getStringExtra("SCAN_RESULT");
                if (contents != null) handleQRResult(contents);
            }
            return;
        }
        if (requestCode != PICK_FILES || resultCode != RESULT_OK || data == null) return;
        List<Uri> uris = new ArrayList<>();
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                Uri u = data.getClipData().getItemAt(i).getUri();
                if (u != null) uris.add(u);
            }
        } else if (data.getData() != null) {
            uris.add(data.getData());
        }
        List<FastLink.OutFile> files = ShareActivity.open(this, uris);
        if (files.isEmpty()) {
            toast("Couldn't open those files");
            return;
        }
        FastLink.get(this).sendFiles(files);
        startActivity(new Intent(this, TransferActivity.class));
    }

    /** Nearby devices (Wi-Fi Direct) and notifications (transfer progress). */
    private void requestWifiPermission() {
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{Manifest.permission.NEARBY_WIFI_DEVICES,
                    Manifest.permission.POST_NOTIFICATIONS}, 2);
        } else {
            requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION}, 2);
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

    private void showQRCode() {
        BluetoothManager bm = getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = bm == null ? null : bm.getAdapter();
        String addr = (adapter == null) ? null : adapter.getAddress();
        String name = Build.MODEL;
        if (addr == null) addr = Prefs.deviceAddress(this);
        if (addr == null) {
            toast("Turn on Bluetooth first");
            return;
        }
        if (Prefs.deviceAddress(this) != null) name = Prefs.deviceName(this);
        String qrContent = "BTPAIR|" + addr + "|" + name;

        // Build a simple dialog with the QR code content
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(24), dp(24), dp(24), dp(24));

        TextView title = new TextView(this);
        title.setText("QR code for laptop connection");
        title.setTextSize(18);
        title.setTextColor(color(R.color.text));
        title.setGravity(android.view.Gravity.CENTER);
        layout.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("Scan this with your PC camera, or type it on the laptop:");
        subtitle.setTextSize(13);
        subtitle.setTextColor(color(R.color.text2));
        subtitle.setGravity(android.view.Gravity.CENTER);
        subtitle.setPadding(0, dp(8), 0, dp(16));
        layout.addView(subtitle);

        // Display the BTPAIR string as large, copyable text
        TextView qrText = new TextView(this);
        qrText.setText(qrContent);
        qrText.setTextSize(16);
        qrText.setTextColor(color(R.color.text));
        qrText.setGravity(android.view.Gravity.CENTER);
        qrText.setTextIsSelectable(true);
        qrText.setPadding(dp(16), dp(16), dp(16), dp(16));
        android.graphics.drawable.GradientDrawable bg = new android.graphics.drawable.GradientDrawable();
        bg.setColor(0xFFF2F2F2);
        bg.setCornerRadius(dp(8));
        qrText.setBackground(bg);
        layout.addView(qrText);

        TextView instructions = new TextView(this);
        instructions.setText("On your laptop, run:\npython3 phone_notify_receiver.py --qr-scan \"" + qrContent + "\"");
        instructions.setTextSize(12);
        instructions.setTextColor(color(R.color.text2));
        instructions.setGravity(android.view.Gravity.CENTER);
        instructions.setPadding(0, dp(16), 0, 0);
        layout.addView(instructions);

        new AlertDialog.Builder(this)
                .setView(layout)
                .setPositiveButton("Copy to clipboard", (d, w) -> {
                    android.content.ClipboardManager cm = (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                    android.content.ClipData clip = android.content.ClipData.newPlainText("PhoneLink QR", qrContent);
                    cm.setPrimaryClip(clip);
                    toast("Copied to clipboard");
                })
                .setNegativeButton("Close", null)
                .show();
    }

    private void scanQRCode() {
        // Open the device camera so the user can photograph the QR code on the laptop screen
        Intent cameraIntent = new Intent(android.provider.MediaStore.ACTION_IMAGE_CAPTURE);
        try {
            startActivityForResult(cameraIntent, 9002);
        } catch (android.content.ActivityNotFoundException e) {
            // No camera app available - show manual entry directly
            showManualQRDialog();
        }
    }

    private void showManualQRDialog() {
        android.widget.EditText input = new android.widget.EditText(this);
        input.setHint("BTPAIR|AA:BB:CC:DD:EE:FF|Name");
        input.setTextIsSelectable(true);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(24), dp(24), dp(24), dp(24));
        TextView title = new TextView(this);
        title.setText("Connect to laptop");
        title.setTextSize(18);
        title.setTextColor(color(R.color.text));
        title.setGravity(android.view.Gravity.CENTER);
        layout.addView(title);
        TextView subtitle = new TextView(this);
        subtitle.setText("1. On your laptop, run: python3 phone_notify_receiver.py --qr-generate\n2. A QR code image will open on your laptop screen\n3. Type the code shown below the QR code here:");
        subtitle.setTextSize(13);
        subtitle.setTextColor(color(R.color.text2));
        subtitle.setGravity(android.view.Gravity.LEFT);
        subtitle.setPadding(0, dp(8), 0, dp(16));
        layout.addView(subtitle);
        layout.addView(input);
        TextView hint = new TextView(this);
        hint.setText("Or use your phone camera to photograph the QR code, then type the code shown below it.");
        hint.setTextSize(12);
        hint.setTextColor(color(R.color.text2));
        hint.setGravity(android.view.Gravity.CENTER);
        hint.setPadding(0, dp(16), 0, 0);
        layout.addView(hint);

        new AlertDialog.Builder(this)
                .setView(layout)
                .setPositiveButton("Trust", (d, w) -> {
                    String code = input.getText().toString().trim();
                    handleQRResult(code);
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void handleQRResult(String code) {
        if (code == null || code.isEmpty()) {
            toast("No code entered");
            return;
        }
        String[] parts = code.split("\\|");
        if (parts.length >= 2 && parts[0].equals("BTPAIR")) {
            String address = parts[1].trim();
            String name = parts.length > 2 ? parts[2].trim() : address;
            Prefs.setDevice(this, address, name);
            BluetoothSender.get(this).reset();
            BluetoothSender.get(this).connectNow();
            toast("Trusted " + name + " (" + address + ")");
            refresh();
        } else {
            toast("Invalid QR code format. Expected: BTPAIR|address|name");
        }
    }

    private void sendTest() {
        if (Prefs.deviceAddress(this) == null) {
            chooseDevice();
            return;
        }
        try {
            JSONObject j = new JSONObject();
            j.put("type", "notification");
            j.put("app", "PhoneLink");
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
    /** Hairline between rows, starting where the row text starts (after the icon tile). */
    private View divider() {
        View v = new View(this);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                Math.max(1, Math.round(0.6f * getResources().getDisplayMetrics().density)));
        lp.setMarginStart(dp(60));
        v.setLayoutParams(lp);
        v.setBackgroundColor(color(R.color.divider));
        return v;
    }

    private GradientDrawable tile(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setCornerRadius(dp(8));
        d.setColor(color);
        return d;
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
