package com.notifybridge;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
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
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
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
    private Button btnConnect, btnWake, btnAddDevice;
    private LinearLayout steps, recentList;
    private View restrictedHelp, setupSection;
    private Step stepAccess, stepBluetooth, stepComputer, stepWifi, stepBackground;
    private int shownRecentVersion = -1;
    private static final int REQUEST_QR_CAMERA_PERMISSION = 4;
    private static final int REQUEST_QR_BLUETOOTH_PERMISSION = 5;
    private static final int REQUEST_QR_SCAN = 9003;
    /** The connection notification's "Send file" button asks us to open the file picker. */
    static final String EXTRA_PICK_FILES = "com.notifybridge.PICK_FILES";
    private String pendingBondAddress;
    private boolean waitingForBond;
    private final BroadcastReceiver bondReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (!BluetoothDevice.ACTION_BOND_STATE_CHANGED.equals(intent.getAction())) return;
            BluetoothDevice device = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
            if (device == null || pendingBondAddress == null
                    || !pendingBondAddress.equalsIgnoreCase(device.getAddress())) return;
            int bondState = intent.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, BluetoothDevice.ERROR);
            if (bondState == BluetoothDevice.BOND_BONDED && waitingForBond) {
                waitingForBond = false;
                pendingBondAddress = null;
                connectPairedComputer();
            } else if (bondState == BluetoothDevice.BOND_NONE && waitingForBond) {
                int previous = intent.getIntExtra(
                        BluetoothDevice.EXTRA_PREVIOUS_BOND_STATE, BluetoothDevice.ERROR);
                if (previous == BluetoothDevice.BOND_BONDING) {
                    waitingForBond = false;
                    pendingBondAddress = null;
                    new AlertDialog.Builder(MainActivity.this)
                            .setTitle("Pairing didn't finish")
                            .setMessage("Keep Bluetooth on and approve the pairing request on both devices, "
                                    + "then tap Add device to try again.")
                            .setPositiveButton("OK", null)
                            .show();
                }
            }
        }
    };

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
        final View row, line;

        Step(int number, String titleText, View.OnClickListener onClick) {
            row = LayoutInflater.from(MainActivity.this).inflate(R.layout.row_step, steps, false);
            this.number = number;
            badge = row.findViewById(R.id.badge);
            title = row.findViewById(R.id.title);
            subtitle = row.findViewById(R.id.subtitle);
            action = row.findViewById(R.id.action);
            title.setText(titleText);
            action.setOnClickListener(onClick);
            line = steps.getChildCount() > 0 ? divider() : null;
            if (line != null) steps.addView(line);
            steps.addView(row);
        }

        void set(boolean done, String sub, String doneAction, String todoAction) {
            // Only what's still missing: finished steps would push the page down.
            row.setVisibility(done ? View.GONE : View.VISIBLE);
            if (line != null) line.setVisibility(View.GONE);
            subtitle.setText(sub);
            badge.setText(done ? "✓" : String.valueOf(number));
            badge.setTextColor(color(done ? R.color.on_hue : R.color.on_accent));
            badge.setBackground(done ? Ui.hue(MainActivity.this, Ui.Hue.GREEN) : circle(color(R.color.accent)));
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
        ErrorLog.install(this);
        setContentView(R.layout.activity_main);
        IntentFilter bondFilter = new IntentFilter(BluetoothDevice.ACTION_BOND_STATE_CHANGED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(bondReceiver, bondFilter, Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(bondReceiver, bondFilter);
        }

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
            content.setPadding(content.getPaddingLeft(), baseTop,
                    content.getPaddingRight(), baseBottom);
            findViewById(R.id.root).setPadding(0, top, 0, 0);
            findViewById(R.id.nav).setPadding(0, 0, 0, bottom);
            return insets;
        });
        findViewById(R.id.tabHome).setOnClickListener(v -> showPage(false));
        findViewById(R.id.tabSettings).setOnClickListener(v -> showPage(true));
        showPage(savedInstanceState != null && savedInstanceState.getBoolean("settings"));
        findViewById(R.id.tileClipboard).setOnClickListener(v -> sendPhoneClipboard());
        try {
            ((TextView) findViewById(R.id.version)).setText("PhoneLink "
                    + getPackageManager().getPackageInfo(getPackageName(), 0).versionName + " • Made with Codebuff");
        } catch (android.content.pm.PackageManager.NameNotFoundException ignored) {
        }

        statusHalo = findViewById(R.id.statusHalo);
        statusDot = findViewById(R.id.statusDot);
        statusTitle = findViewById(R.id.statusTitle);
        statusDetail = findViewById(R.id.statusDetail);
        statSent = findViewById(R.id.statSent);
        statWaiting = findViewById(R.id.statWaiting);
        btnConnect = findViewById(R.id.btnConnect);
        btnWake = findViewById(R.id.btnWake);
        btnWake.setOnClickListener(v -> wakeComputer());
        steps = findViewById(R.id.steps);
        recentList = findViewById(R.id.recent);
        restrictedHelp = findViewById(R.id.restrictedHelp);
        setupSection = findViewById(R.id.setupSection);
        btnAddDevice = findViewById(R.id.btnAddDevice);
        btnAddDevice.setOnClickListener(v -> chooseDevice());

        setupFeatureSection(R.id.rowNotifications, R.id.bodyNotifications,
                R.id.chevronNotifications, "open_notifications");
        setupFeatureSection(R.id.rowClipboard, R.id.bodyClipboard,
                R.id.chevronClipboard, "open_clipboard");
        setupFeatureSection(R.id.rowFiles, R.id.bodyFiles,
                R.id.chevronFiles, "open_files");
        setupFeatureSection(R.id.rowComputerControls, R.id.bodyComputerControls,
                R.id.chevronComputerControls, "open_computer_controls");
        setupFeatureSection(R.id.rowPhoneControls, R.id.bodyPhoneControls,
                R.id.chevronPhoneControls, "open_phone_controls");
        setupFeatureSection(R.id.rowHistory, R.id.bodyHistory,
                R.id.chevronHistory, "open_history");
        Prefs.forgetUnlock(this);
        findViewById(R.id.rowSystem).setOnClickListener(v -> chooseSystem());
        findViewById(R.id.rowGuide).setOnClickListener(
                v -> startActivity(new Intent(this, GuideActivity.class)));

        stepAccess = new Step(1, "Notification access", v -> openNotificationAccess());
        stepBluetooth = new Step(2, "Bluetooth permission", v -> requestBluetoothPermission());
        stepComputer = new Step(3, "Your computer", v -> chooseDevice());
        stepWifi = new Step(4, "Fast transfers", v -> requestWifiPermission());
        stepBackground = new Step(5, "Work with the app closed", v -> allowBackground());
        FileTransfer.get(this).start();
        BluetoothWatcher.register(this);

        findViewById(R.id.btnTest).setOnClickListener(v -> sendTest());
        findViewById(R.id.btnLaptopLock).setOnClickListener(v -> laptopLockTapped());
        findViewById(R.id.btnSendClipboard).setOnClickListener(v -> sendPhoneClipboard());
        findViewById(R.id.btnSendPhotos).setOnClickListener(v -> pickToSend(true));
        findViewById(R.id.btnSendFiles).setOnClickListener(v -> pickToSend(false));
        findViewById(R.id.btnTransfers).setOnClickListener(v ->
                startActivity(new Intent(this, TransferActivity.class)));
        findViewById(R.id.btnTransferAccept).setOnClickListener(v -> {
            FastLink.get(this).answer(true);
            renderTransfers();
        });
        findViewById(R.id.btnTransferDecline).setOnClickListener(v -> {
            FastLink.get(this).answer(false);
            renderTransfers();
        });
        findViewById(R.id.transferCard).setOnClickListener(v ->
                startActivity(new Intent(this, TransferActivity.class)));
        findViewById(R.id.rowRemote).setOnClickListener(v -> {
            if (!Prefs.remoteControl(this)) {
                toast("Turn on Control computer in Settings first");
                return;
            }
            if (Prefs.deviceAddress(this) == null) {
                chooseDevice();
                return;
            }
            startActivity(new Intent(this, RemoteActivity.class));
        });
        findViewById(R.id.rowMirror).setOnClickListener(v -> {
            if (!Prefs.screenSharing(this)) {
                toast("Turn on Share phone screen in Settings first");
                return;
            }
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
            startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
        });
        findViewById(R.id.rowPcFiles).setOnClickListener(v -> startActivity(new Intent(this, PcFilesActivity.class)));
        findViewById(R.id.rowAccess).setOnClickListener(v -> startActivity(new Intent(this, AccessActivity.class)));
        btnConnect.setOnClickListener(v -> {
            if (Prefs.deviceAddress(this) == null) {
                chooseDevice();
            } else {
                connectNow();
            }
        });
        findViewById(R.id.btnDisconnect).setOnClickListener(v -> {
            if (Prefs.deviceAddress(this) == null) {
                toast("No computer is selected");
                return;
            }
            BluetoothSender sender = BluetoothSender.get(this);
            sender.disconnect();
            overInternet = false;
            toast("Disconnected");
            refresh();
        });
        findViewById(R.id.btnForget).setOnClickListener(v -> {
            if (Prefs.deviceAddress(this) == null) {
                toast("No computer is saved");
                return;
            }
            confirmDelete(Prefs.deviceAddress(this), Prefs.deviceName(this));
        });
        findViewById(R.id.btnAppInfo).setOnClickListener(v -> startActivity(new Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.fromParts("package", getPackageName(), null))));

        View btnMore = findViewById(R.id.btnMore);
        btnMore.setOnClickListener(v -> {
            PopupMenu menu = new PopupMenu(this, v);
            if (Prefs.deviceAddress(this) == null) {
                menu.getMenu().add("Choose computer");
            } else {
                if (btnConnect.getVisibility() == View.VISIBLE) {
                    menu.getMenu().add("Connect now");
                }
                menu.getMenu().add("Disconnect");
                menu.getMenu().add("Computer runs…");
                menu.getMenu().add("Rename computer");
                menu.getMenu().add("Forget computer");
            }
            menu.getMenu().add("Text from a picture");
            menu.getMenu().add("Fix connection");
            menu.getMenu().add("Rename this phone");
            menu.getMenu().add("Error log");
            menu.setOnMenuItemClickListener(item -> {
                String label = String.valueOf(item.getTitle());
                if ("Error log".equals(label)) {
                    startActivity(new Intent(this, ErrorLogActivity.class));
                    return true;
                }
                if ("Text from a picture".equals(label)) startActivity(new Intent(this, TextActivity.class));
                if ("Fix connection".equals(label)) fixConnection();
                if ("Computer runs…".equals(label)) chooseSystem();
                if ("Rename computer".equals(label)) renameComputer();
                if ("Rename this phone".equals(label)) renamePhone();
                if ("Choose computer".equals(label)) return btnAddDevice.performClick();
                if ("Connect now".equals(label)) return btnConnect.performClick();
                if ("Disconnect".equals(label)) return findViewById(R.id.btnDisconnect).performClick();
                if ("Forget computer".equals(label)) return findViewById(R.id.btnForget).performClick();
                return false;
            });
            menu.show();
        });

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
        // asked_calls3: Phone calls + SMS joined the list (Call a number, Reply with message).
        if (Prefs.calls(this) && CallRelay.missingPermission(this)
                && !getSharedPreferences("notify_bridge", MODE_PRIVATE).getBoolean("asked_calls3", false)) {
            getSharedPreferences("notify_bridge", MODE_PRIVATE).edit().putBoolean("asked_calls3", true).apply();
            askCallPermission();
        }
        Switch calls = findViewById(R.id.swCalls);
        calls.setChecked(Prefs.calls(this));
        calls.setOnCheckedChangeListener((b, on) -> {
            Prefs.setCalls(this, on);
            if (on) {
                askCallPermission();
            } else {
                CallRelay.disable(this);
            }
        });
        bindFeatureSwitch(R.id.swNotificationOpen, Prefs.notificationOpen(this),
                (button, on) -> Prefs.setNotificationOpen(this, on));
        bindFeatureSwitch(R.id.swNotificationDismiss, Prefs.notificationDismiss(this),
                (button, on) -> Prefs.setNotificationDismiss(this, on));
        bindFeatureSwitch(R.id.swNotificationReply, Prefs.notificationReply(this),
                (button, on) -> Prefs.setNotificationReply(this, on));
        bindFeatureSwitch(R.id.swNotificationLinks, Prefs.notificationLinks(this),
                (button, on) -> Prefs.setNotificationLinks(this, on));
        bindFeatureSwitch(R.id.swShareCodes, Prefs.shareVerificationCodes(this),
                (button, on) -> Prefs.setShareVerificationCodes(this, on));
        bindFeatureSwitch(R.id.swSendText, Prefs.sendText(this), (button, on) -> {
            Prefs.setSendText(this, on);
            ClipboardWatcher.get(this).start(true);
            refresh();
        });
        bindFeatureSwitch(R.id.swSendPictures, Prefs.sendPictures(this), (button, on) -> {
            Prefs.setSendPictures(this, on);
            ClipboardWatcher.get(this).start(true);
            refresh();
        });
        bindFeatureSwitch(R.id.swReceiveText, Prefs.receiveText(this),
                (button, on) -> Prefs.setReceiveText(this, on));
        bindFeatureSwitch(R.id.swReceivePictures, Prefs.receivePictures(this),
                (button, on) -> Prefs.setReceivePictures(this, on));
        findViewById(R.id.rowClipHistory).setOnClickListener(v ->
                startActivity(new Intent(this, ClipHistoryActivity.class)));
        bindFeatureSwitch(R.id.swOpenArrivals, Prefs.openArrivals(this),
                (button, on) -> Prefs.setOpenArrivals(this, on));
        bindFeatureSwitch(R.id.swSendFiles, Prefs.sendFiles(this), (button, on) -> {
            Prefs.setSendFiles(this, on);
            if (!on) FastLink.get(this).cancelOutgoing();
            refresh();
        });
        bindFeatureSwitch(R.id.swReceiveFiles, Prefs.receiveFiles(this), (button, on) -> {
            Prefs.setReceiveFiles(this, on);
            if (!on) FastLink.get(this).cancelIncoming();
            refresh();
        });
        bindFeatureSwitch(R.id.swRemoteTouchpad, Prefs.remoteTouchpad(this),
                (button, on) -> Prefs.setRemoteTouchpad(this, on));
        bindFeatureSwitch(R.id.swRemoteKeyboard, Prefs.remoteKeyboard(this),
                (button, on) -> Prefs.setRemoteKeyboard(this, on));
        bindFeatureSwitch(R.id.swRemoteScreen, Prefs.remoteScreen(this),
                (button, on) -> Prefs.setRemoteScreen(this, on));
        bindFeatureSwitch(R.id.swRemoteMedia, Prefs.remoteMedia(this),
                (button, on) -> Prefs.setRemoteMedia(this, on));
        bindFeatureSwitch(R.id.swRemoteSlides, Prefs.remoteSlides(this),
                (button, on) -> Prefs.setRemoteSlides(this, on));
        bindFeatureSwitch(R.id.swRemotePower, Prefs.remotePower(this),
                (button, on) -> Prefs.setRemotePower(this, on));
        bindFeatureSwitch(R.id.swRemoteURL, Prefs.remoteURL(this),
                (button, on) -> Prefs.setRemoteURL(this, on));
        bindFeatureSwitch(R.id.swRemoteKeepAwake, Prefs.remoteKeepAwake(this),
                (button, on) -> Prefs.setRemoteKeepAwake(this, on));
        bindFeatureSwitch(R.id.swRemoteCommands, Prefs.remoteCommands(this),
                (button, on) -> Prefs.setRemoteCommands(this, on));
        bindFeatureSwitch(R.id.swLockOnDisconnect, Prefs.lockOnDisconnect(this),
                (button, on) -> {
                    Prefs.setLockOnDisconnect(this, on);
                    FastLink.get(this).syncLockOnDisconnect();
                    if (on) {
                        toast("Lock on disconnect enabled - computer will lock when Bluetooth is lost");
                    }
                });
        bindFeatureSwitch(R.id.swScreenSharing, Prefs.screenSharing(this), (button, on) -> {
            Prefs.setScreenSharing(this, on);
            if (!on) MirrorService.disable(this);
            refresh();
        });
        bindFeatureSwitch(R.id.swPhoneControl, Prefs.controlWanted(this), (button, on) -> {
            Prefs.setControlWanted(this, on);
            if (on && !PhoneControlService.canSwitch(this) && !PhoneControlService.allowed(this)) {
                startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
            }
            PhoneControlService.repair(this);
            refresh();
        });
        bindFeatureSwitch(R.id.swPhoneRing, Prefs.phoneRing(this), (button, on) -> {
            Prefs.setPhoneRing(this, on);
            if (!on) FastLink.get(this).disablePhoneRing();
        });
        bindFeatureSwitch(R.id.swPhoneMedia, Prefs.phoneMedia(this),
                (button, on) -> Prefs.setPhoneMedia(this, on));
        bindFeatureSwitch(R.id.swPhoneLinks, Prefs.phoneLinks(this),
                (button, on) -> Prefs.setPhoneLinks(this, on));
        bindFeatureSwitch(R.id.swBatteryAlerts, Prefs.batteryAlerts(this),
                (button, on) -> Prefs.setBatteryAlerts(this, on));
        bindFeatureSwitch(R.id.swPhoneStatus, Prefs.phoneStatus(this), (button, on) -> {
            Prefs.setPhoneStatus(this, on);
            if (on) {
                FastLink.get(this).startStatusReporter();
            } else {
                FastLink.get(this).clearPhoneStatus();
            }
        });
        bindFeatureSwitch(R.id.swRecentHistory, Prefs.recentHistory(this), (button, on) -> {
            Prefs.setRecentHistory(this, on);
            if (!on) BluetoothSender.get(this).clearRecent();
            refresh();
        });
        handlePickFilesIntent();
    }

    /** Home, or the settings: the two pages of this screen. */
    private void showPage(boolean settings) {
        boolean changed = settingsShown != settings;
        settingsShown = settings;
        findViewById(R.id.homePage).setVisibility(settings ? View.GONE : View.VISIBLE);
        findViewById(R.id.settingsPage).setVisibility(settings ? View.VISIBLE : View.GONE);
        int on = color(R.color.on_tonal), off = color(R.color.text2);
        ((ImageView) findViewById(R.id.tabHomeIcon)).setColorFilter(settings ? off : on);
        ((TextView) findViewById(R.id.tabHomeLabel)).setTextColor(settings ? off : on);
        ((ImageView) findViewById(R.id.tabSettingsIcon)).setColorFilter(settings ? on : off);
        ((TextView) findViewById(R.id.tabSettingsLabel)).setTextColor(settings ? on : off);
        findViewById(R.id.tabHome).setSelected(!settings);
        findViewById(R.id.tabSettings).setSelected(settings);
        if (changed) findViewById(R.id.scroll).scrollTo(0, 0);
    }

    private boolean settingsShown;

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putBoolean("settings", settingsShown);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (settingsShown) showPage(false);
        else super.onBackPressed();
    }

    private void sendPhoneClipboard() {
        if (Prefs.deviceAddress(this) == null) {
            toast("Choose your computer in PhoneLink first");
            chooseDevice();
            return;
        }
        toast(ClipboardWatcher.get(this).readAndSend(this, true));
    }

    /** What the computer runs. PhoneLink there says so when it connects; until then, or for older ones, choose. */
    private void chooseSystem() {
        if (Prefs.deviceAddress(this) == null) {
            chooseDevice();
            return;
        }
        ComputerSystem[] all = ComputerSystem.values();
        String[] labels = new String[all.length];
        int checked = -1;
        for (int i = 0; i < all.length; i++) {
            labels[i] = all[i].label;
            if (all[i] == Prefs.system(this)) checked = i;
        }
        new AlertDialog.Builder(this)
                .setTitle("What does " + Prefs.deviceName(this) + " run?")
                .setSingleChoiceItems(labels, checked, (dialog, which) -> {
                    Prefs.pickSystem(this, all[which]);
                    RemoteLink.get(this).connectNow();
                    dialog.dismiss();
                    refresh();
                    toast("Set up for " + all[which].shortName() + ": keys, shortcuts and the setup guide");
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void renameComputer() {
        String address = Prefs.deviceAddress(this);
        if (address == null) return;
        Ui.askName(this, "Rename computer", "What it is called on this phone. Its own name is "
                + Prefs.ownName(this) + "; leave this empty to use that.", Prefs.deviceName(this), name -> {
            Prefs.setNickname(this, address, name.trim().equals(Prefs.ownName(this)) ? "" : name);
            FastLink.get(this).restoreConnectedNotification();
            refresh();
        });
    }

    private void renamePhone() {
        Ui.askName(this, "Rename this phone", "What computers call it. A name you gave it on a computer stays there. "
                + "Leave this empty for " + Prefs.model() + ".", Prefs.phoneName(this), name -> {
            Prefs.setPhoneName(this, name);
            // Connected computers hear it now, the others when they connect.
            new Thread(() -> {
                try {
                    BluetoothSender.get(this).sendLive(BluetoothSender.get(this).hello());
                } catch (org.json.JSONException ignored) {
                }
            }, "say-name").start();
            toast("This phone is called " + Prefs.phoneName(this));
        });
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handlePickFilesIntent();
    }

    /** Came from the connection notification's "Send file" button. */
    private void handlePickFilesIntent() {
        Intent intent = getIntent();
        if (intent == null) return;
        String action = intent.getAction() != null ? intent.getAction() : "";
        if (action.startsWith(SHORTCUT)) {
            // Long-press app-icon shortcuts (res/xml/shortcuts.xml).
            intent.setAction(Intent.ACTION_MAIN);
            switch (action.substring(SHORTCUT.length())) {
                case "SEND_PHOTOS":
                    handler.post(() -> pickToSend(true));
                    break;
                case "SEND_FILES":
                    handler.post(() -> pickToSend(false));
                    break;
                case "SEND_CLIPBOARD":
                    // read from a screen that has focus (Android 10+ rule)
                    startActivity(new Intent(this, ClipboardActivity.class)
                            .putExtra(ClipboardActivity.EXTRA_MANUAL, true));
                    break;
                case "TRANSFERS":
                    startActivity(new Intent(this, TransferActivity.class));
                    break;
                case "CONNECT":
                    if (Prefs.deviceAddress(this) == null) {
                        chooseDevice();
                    } else {
                        connectNow();
                    }
                    break;
                case "CONTROL_COMPUTER":
                    findViewById(R.id.rowRemote).performClick();
                    break;
                case "SHARE_SCREEN":
                    findViewById(R.id.rowMirror).performClick();
                    break;
                case "COMPUTER_FILES":
                    if (Prefs.deviceAddress(this) == null) chooseDevice();
                    else startActivity(new Intent(this, PcFilesActivity.class));
                    break;
                // Setup guide buttons (GuideActivity)
                case "GUIDE_BLUETOOTH":
                    requestBluetoothPermission();
                    break;
                case "GUIDE_CHOOSE":
                    chooseDevice();
                    break;
                case "GUIDE_TEST":
                    sendTest();
                    break;
                default:
                    break;
            }
            return;
        }
        if (!intent.getBooleanExtra(EXTRA_PICK_FILES, false)) return;
        intent.removeExtra(EXTRA_PICK_FILES);
        handler.post(() -> pickToSend(false));
    }

    static final String SHORTCUT = "com.notifybridge.shortcut.";

    private void bindFeatureSwitch(int id, boolean enabled,
                                   android.widget.CompoundButton.OnCheckedChangeListener listener) {
        Switch feature = findViewById(id);
        feature.setChecked(enabled);
        feature.setOnCheckedChangeListener(listener);
    }

    /** A category header that opens its switches below it, like a dropdown. */
    private void setupFeatureSection(int headerId, int bodyId, int chevronId, String key) {
        View header = findViewById(headerId);
        LinearLayout body = findViewById(bodyId);
        ImageView chevron = findViewById(chevronId);
        android.content.SharedPreferences prefs =
                getSharedPreferences("notify_bridge", MODE_PRIVATE);
        boolean expanded = prefs.getBoolean(key, false);
        setSectionExpanded(body, chevron, expanded, false);
        header.setOnClickListener(v -> {
            boolean open = body.getVisibility() != View.VISIBLE;
            prefs.edit().putBoolean(key, open).apply();
            setSectionExpanded(body, chevron, open, true);
        });
    }

    private void setSectionExpanded(LinearLayout body, ImageView chevron,
                                    boolean expanded, boolean animate) {
        if (expanded) {
            body.setVisibility(View.VISIBLE);
            body.setAlpha(animate ? 0f : 1f);
            body.animate().alpha(1f).setDuration(animate ? 140 : 0).start();
        } else {
            body.animate().cancel();
            body.setAlpha(1f);
            body.setVisibility(View.GONE);
        }
        chevron.animate()
                .rotation(expanded ? 90f : 0f)
                .setDuration(animate ? 160 : 0)
                .start();
    }

    @Override
    protected void onResume() {
        super.onResume();
        ErrorLog.watchScreen(this);
        PhoneControlService.repair(this);
        // Visible: Android may ask once to allow reading the log (copies in other apps).
        ClipboardWatcher.get(this).start(true);
        // The app is visible now (allowed to start a foreground service): keep the
        // link, and the "Connected" notice, alive after the app is closed again.
        ConnectionService.start(this);
        handler.post(refresher);
        handler.post(transferTick);
    }

    @Override
    protected void onPause() {
        super.onPause();
        ErrorLog.stopWatching();
        handler.removeCallbacks(refresher);
        handler.removeCallbacks(transferTick);
    }

    @Override
    protected void onDestroy() {
        unregisterReceiver(bondReceiver);
        super.onDestroy();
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
        if (requestCode == REQUEST_QR_CAMERA_PERMISSION) {
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
                openQrScanner();
            } else {
                toast("Camera permission is needed to scan a QR code");
            }
            return;
        }
        if (requestCode == REQUEST_QR_BLUETOOTH_PERMISSION) {
            if (hasBluetoothPermission()) {
                connectToSavedComputer();
            } else {
                toast("Bluetooth connect and scan permissions are needed");
            }
            return;
        }
        if (hasBluetoothPermission() && Prefs.deviceAddress(this) == null) chooseDevice();
    }

    /** The live transfer card on the home screen: how many, what's moving, how far. */
    private final Runnable transferTick = new Runnable() {
        @Override public void run() {
            renderTransfers();
            handler.postDelayed(this, 400);
        }
    };

    private void renderTransfers() {
        View card = findViewById(R.id.transferCard);
        FastLink.Summary sum = FastLink.get(this).summary();
        // Only while something is moving (or waiting to be accepted): no "last transfer" card.
        boolean live = sum.running || sum.settling;
        card.setVisibility(live ? View.VISIBLE : View.GONE);
        findViewById(R.id.transferAsk).setVisibility(live && sum.asking ? View.VISIBLE : View.GONE);
        if (!live) return;
        String pc = Prefs.deviceName(this);
        TextView title = findViewById(R.id.transferTitle);
        TextView counts = findViewById(R.id.transferCounts);
        TextView detail = findViewById(R.id.transferDetail);
        android.widget.ProgressBar bar = findViewById(R.id.transferBar);
        if (sum.asking) {
            FastLink.Request req = FastLink.get(this).pendingRequest();
            String what = req == null ? "files" : req.files.size() == 1 ? req.files.get(0).name
                    : req.files.size() + " files";
            title.setText(req != null && req.downloadRequest
                    ? pc + " wants to download " + what : pc + " wants to send you " + what);
        } else if (sum.running) {
            title.setText((sum.byComputer
                    ? pc + (sum.outgoing ? " is downloading from this phone" : " is uploading to this phone")
                    : (sum.outgoing ? "Sending to " : "Receiving from ") + pc) + " · " + sum.percent() + "%");
        }
        if (sum.paused) title.setText("Paused · " + title.getText());
        counts.setText(sum.counts());
        bar.setIndeterminate(sum.running && sum.moved == 0);
        bar.setProgress(sum.bytes > 0 ? (int) (sum.moved * 1000 / sum.bytes) : 0);
        bar.setProgressTintList(android.content.res.ColorStateList.valueOf(getColor(
                sum.running ? R.color.accent : sum.failed > 0 ? R.color.bad : R.color.good)));
        String line;
        if (sum.phase != null) line = sum.phase;
        else if (sum.running && sum.current != null) line = (sum.reconnecting > 0 && sum.active == 0 ? "Reconnecting · " : "Now: ") + sum.current;
        else line = FastLink.size(sum.moved) + " of " + FastLink.size(sum.bytes) + " · tap for details";
        detail.setText(line);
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
        // Setup steps only while something's missing.
        boolean notices = getSystemService(android.app.NotificationManager.class).areNotificationsEnabled();
        boolean background = getSystemService(android.os.PowerManager.class).isIgnoringBatteryOptimizations(getPackageName());
        stepBackground.set(notices && background,
                !notices ? "Allow PhoneLink's own notifications, so it can ask you about files"
                        : background ? "Files and notifications arrive while PhoneLink is closed"
                        : "Leave PhoneLink out of battery saving, or files and notifications stop when it's closed",
                null, "Allow");
        setupSection.setVisibility(access && bt && addr != null && wifi && notices && background ? View.GONE : View.VISIBLE);
        boolean hasDevice = addr != null;
        btnAddDevice.setText(hasDevice ? "Switch" : "Add device");
        btnAddDevice.setBackgroundResource(hasDevice ? R.drawable.btn_tonal : R.drawable.btn_primary);
        btnAddDevice.setTextColor(color(hasDevice ? R.color.on_tonal : R.color.on_accent));

        ((TextView) findViewById(R.id.mirrorTitle)).setText(MirrorService.running()
                ? "Stop showing" : "Show this screen");
        ((TextView) findViewById(R.id.phoneControlSub)).setText(PhoneControlService.canSwitch(this)
                ? (Prefs.controlWanted(this)
                        ? "On: Accessibility turns on only while the computer controls the phone"
                        : "Off")
                : PhoneControlService.allowed(this)
                ? (Prefs.controlWanted(this)
                        ? "On, always. Payment apps may warn while Accessibility stays on"
                        : "Off in PhoneLink; turn off PhoneLink in Accessibility too")
                : (Prefs.controlWanted(this) ? "Turn on PhoneLink in Accessibility" : "Off"));
        ClipboardWatcher clip = ClipboardWatcher.get(this);
        ((TextView) findViewById(R.id.clipboardAutoSub)).setText(!Prefs.clipboardOut(this)
                ? "Turn on sending text or pictures"
                : !clip.canHearCopies()
                ? "Only while PhoneLink is open. For copies in any app, allow log access (see README)"
                : clip.canReadWithoutTap()
                ? "On: what you copy in any app goes to the computer"
                : "On: a notification asks you to tap to send each copy");
        boolean sendFiles = Prefs.sendFiles(this);
        findViewById(R.id.btnSendPhotos).setEnabled(sendFiles);
        findViewById(R.id.btnSendFiles).setEnabled(sendFiles);
        findViewById(R.id.btnTransfers).setEnabled(true);
        Switch openArrivals = findViewById(R.id.swOpenArrivals);   // each computer has its own
        openArrivals.setEnabled(addr != null);
        openArrivals.setChecked(Prefs.openArrivals(this));
        boolean remote = Prefs.remoteControl(this);
        View rowRemote = findViewById(R.id.rowRemote);
        rowRemote.setEnabled(remote);
        rowRemote.setAlpha(remote ? 1f : 0.45f);
        boolean mirror = Prefs.screenSharing(this);
        View rowMirror = findViewById(R.id.rowMirror);
        rowMirror.setEnabled(mirror);
        rowMirror.setAlpha(mirror ? 1f : 0.45f);
        int historyVisibility = Prefs.recentHistory(this) ? View.VISIBLE : View.GONE;
        findViewById(R.id.recentTitle).setVisibility(historyVisibility);
        recentList.setVisibility(historyVisibility);
        renderStatus(access, bt, addr);
        renderLaptopLock(addr);
        renderRecent();
    }

    private long lastLockStatusAsk;

    private void renderLaptopLock(String addr) {
        findViewById(R.id.rowSystem).setVisibility(addr != null ? View.VISIBLE : View.GONE);
        ComputerSystem system = Prefs.system(this);
        ((TextView) findViewById(R.id.systemName)).setText(system == null ? "Choose" : system.shortName());
        View button = findViewById(R.id.btnLaptopLock);
        RemoteControl rc = RemoteControl.get(this);
        button.setVisibility(addr != null && Prefs.remotePower(this) && rc.connected() ? View.VISIBLE : View.GONE);
        if (addr == null) return;
        long now = System.currentTimeMillis();
        if (rc.connected() && now - lastLockStatusAsk > 10_000) {
            lastLockStatusAsk = now;
            rc.requestStatus();   // the laptop answers with remote_status (locked: true/false)
        }
        JSONObject s = rc.status();
        boolean locked = rc.connected() && s != null && s.optBoolean("locked");
        button.setEnabled(rc.connected() && !locked);
        button.setAlpha(rc.connected() && !locked ? 1f : 0.45f);
        String label = locked ? "Laptop is locked" : "Lock laptop";
        ((TextView) findViewById(R.id.laptopLockLabel)).setText(label);
        button.setContentDescription(label);
    }

    private void laptopLockTapped() {
        RemoteControl.get(this).command("power", "lock");
        toast("Locking " + Prefs.deviceName(this) + "…");
    }

    /** "Connect now" went on without Bluetooth: say how that goes. */
    private boolean overInternet;

    /** By every route at once: Bluetooth, the same Wi-Fi, the internet (when that's set up). */
    private void connectNow() {
        toast("Connecting to " + Prefs.deviceName(this) + "…");
        overInternet = false;
        RemoteLink.get(this).connectNow();
        BluetoothSender.get(this).connectNow(error -> {
            if (error == null || !RemoteLink.get(this).configured()) return;   // the status line says why
            handler.post(() -> {
                if (isDestroyed()) return;
                overInternet = true;
                refresh();
            });
        });
    }

    private void renderStatus(boolean access, boolean bt, String addr) {
        RemoteLink internet = RemoteLink.get(this);
        if (BluetoothSender.get(this).bluetoothUp()) overInternet = false;
        if (!BluetoothSender.get(this).suppressed()) internet.want();   // open: in use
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
        } else if (internet.active()) {
            title = Prefs.deviceName(this);
            detail = "Connected over " + internet.route();
            tone = R.color.good;
            showConnect = false;
        } else if (overInternet) {
            title = Prefs.deviceName(this);
            detail = internet.error() == null ? "Connecting over Wi-Fi or the internet…" : "Can't reach it · " + internet.error();
            tone = internet.error() == null ? R.color.warn : R.color.bad;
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
                    detail = "Can't reach it · " + friendly(sender.lastError(), Prefs.systemOrGuess(this));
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
        statusHalo.setBackground(Ui.round(this, (c & 0x00FFFFFF) | 0x24000000, 20));
        btnConnect.setVisibility(showConnect ? View.VISIBLE : View.GONE);
        btnWake.setVisibility(showConnect && WakePc.possible(this) ? View.VISIBLE : View.GONE);
    }

    /** Only from sleep, and only on the network it sleeps in: nothing answers, so say what to expect. */
    private void wakeComputer() {
        String name = Prefs.deviceName(this);
        btnWake.setEnabled(false);
        new Thread(() -> {
            int networks = WakePc.send(this);
            runOnUiThread(() -> {
                btnWake.setEnabled(true);
                if (networks == 0) {
                    toast("Connect this phone to the Wi-Fi " + name + " uses first");
                    return;
                }
                toast("Asked " + name + " to wake up. It takes a few seconds, on the same network and only from sleep");
                btnWake.postDelayed(() -> BluetoothSender.get(this).connectNow(), 6000);
                btnWake.postDelayed(() -> BluetoothSender.get(this).connectNow(), 15_000);
            });
        }, "wake").start();
    }

    private static String friendly(String error, ComputerSystem system) {
        if (error == null) return system.checkHint();
        String e = error.toLowerCase();
        if (e.contains("bluetooth is off")) return "Bluetooth is off on this phone.";
        if (e.contains("permission")) return "Bluetooth permission is missing.";
        if (e.contains("read failed") || e.contains("timeout") || e.contains("refused")
                || e.contains("closed") || e.contains("disconnected")) {
            return system.checkHint();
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
            empty.setPadding(dp(18), dp(18), dp(18), dp(18));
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
            initial.setBackground(Ui.hue(this, Ui.hueFor(app)));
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
                || (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED
                && checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED);
    }

    private void openNotificationAccess() {
        startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS));
    }

    private void requestBluetoothPermission() {
        requestBluetoothPermission(1);
    }

    private void requestBluetoothPermission(int requestCode) {
        if (!hasBluetoothPermission()) {
            if (Build.VERSION.SDK_INT >= 31) {
                requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT,
                        Manifest.permission.BLUETOOTH_SCAN}, requestCode);
            } else {
                requestPermissions(new String[]{Manifest.permission.BLUETOOTH}, requestCode);
            }
        }
    }

    private static final int PICK_FILES = 10;

    /** Pick photos/videos (the system photo picker) or any files, then send them to the computer. */
    private void pickToSend(boolean photos) {
        if (!Prefs.sendFiles(this)) {
            toast("Sending files is turned off in Settings");
            return;
        }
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
        if (requestCode == REQUEST_QR_SCAN) {
            if (resultCode == RESULT_OK && data != null) {
                handleQRResult(data.getStringExtra(QrScannerActivity.EXTRA_QR_CONTENT));
            }
            return;
        }
        if (requestCode != PICK_FILES || resultCode != RESULT_OK || data == null) return;
        if (!Prefs.sendFiles(this)) {
            toast("Sending files is turned off in Settings");
            return;
        }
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

    /** Our notifications first, then the battery exemption: both are needed with the app closed. */
    private void allowBackground() {
        if (!getSystemService(android.app.NotificationManager.class).areNotificationsEnabled()) {
            startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()));
            return;
        }
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName())));
        } catch (android.content.ActivityNotFoundException e) {
            startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName())));
            toast("Battery › No restrictions (or Allow background activity)");
        }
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

        // The computers used before, then the others that are paired in Bluetooth settings.
        java.util.Map<String, String> known = Prefs.computers(this);
        java.util.Map<String, String> own = Prefs.ownNames(this);   // stored; "known" has the names given here
        List<String> addresses = new ArrayList<>(known.keySet());
        List<String> names = new ArrayList<>(known.values());
        java.util.Set<String> bonded = new java.util.HashSet<>();
        for (BluetoothDevice device : adapter.getBondedDevices()) {
            bonded.add(device.getAddress());
            if (known.containsKey(device.getAddress())) continue;
            android.bluetooth.BluetoothClass bluetoothClass = device.getBluetoothClass();
            if (bluetoothClass != null
                    && bluetoothClass.getMajorDeviceClass()
                    == android.bluetooth.BluetoothClass.Device.Major.COMPUTER) {
                addresses.add(device.getAddress());
                names.add(device.getName() == null ? device.getAddress() : device.getName());
            }
        }
        if (addresses.isEmpty()) {
            new AlertDialog.Builder(this)
                    .setTitle("No paired computers")
                    .setMessage("Pair your computer in Bluetooth settings, or add it by scanning its PhoneLink QR code.")
                    .setPositiveButton("Add by QR code",
                            (d, w) -> showQrAddOptions())
                    .setNeutralButton("Bluetooth settings",
                            (d, w) -> startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)))
                    .setNegativeButton("Cancel", null)
                    .show();
            return;
        }
        String current = Prefs.deviceAddress(this);
        String[] labels = names.toArray(new String[0]);
        int checked = -1;
        for (int i = 0; i < labels.length; i++) {
            if (addresses.get(i).equalsIgnoreCase(current)) checked = i;
        }
        new AlertDialog.Builder(this)
                .setTitle("Select a computer")
                .setSingleChoiceItems(labels, checked, (dlg, which) -> {
                    Prefs.setDevice(this, addresses.get(which),
                            own.containsKey(addresses.get(which)) ? own.get(addresses.get(which)) : labels[which]);
                    BluetoothSender.get(this).reset();
                    dlg.dismiss();
                    // no longer paired in Bluetooth settings: that asks to pair again
                    if (bonded.contains(addresses.get(which))) BluetoothSender.get(this).connectNow();
                    else connectToSavedComputer();
                    refresh();
                    if (Prefs.system(this) == null) chooseSystem();
                })
                .setNeutralButton("Add by QR code", (dlg, which) -> showQrAddOptions())
                .setPositiveButton("Delete…", (dlg, which) -> new AlertDialog.Builder(this)
                        .setTitle("Delete which computer?")
                        .setItems(labels, (d, i) -> confirmDelete(addresses.get(i), labels[i]))
                        .setNegativeButton("Cancel", null)
                        .show())
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void confirmDelete(String address, String name) {
        new AlertDialog.Builder(this)
                .setTitle("Delete " + name + "?")
                .setMessage("This removes it from PhoneLink and from this phone's Bluetooth devices. "
                        + "To use it again, pair it and scan its QR code.")
                .setPositiveButton("Delete", (d, w) -> deleteComputer(address, name))
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void deleteComputer(String address, String name) {
        if (address.equalsIgnoreCase(Prefs.deviceAddress(this))) {
            BluetoothSender.get(this).disconnect();
            overInternet = false;
            Prefs.clearDevice(this);
        } else {
            Prefs.forgetComputer(this, address);
        }
        refresh();
        if (unpair(address)) {
            toast(name + " deleted");
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle(name + " removed from PhoneLink")
                .setMessage("Android didn't let PhoneLink remove the Bluetooth pairing, so it stays in the list. "
                        + "In Bluetooth settings, open " + name + " and tap Unpair or Forget.")
                .setPositiveButton("Bluetooth settings", (d, w) -> startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)))
                .setNegativeButton("Later", null)
                .show();
    }

    /** True when the phone isn't paired with it (any more). Android has this call, but not in its public list. */
    private boolean unpair(String address) {
        try {
            BluetoothDevice device = getSystemService(BluetoothManager.class).getAdapter().getRemoteDevice(address);
            if (device.getBondState() == BluetoothDevice.BOND_NONE) return true;
            return Boolean.TRUE.equals(BluetoothDevice.class.getMethod("removeBond").invoke(device));
        } catch (ReflectiveOperationException | RuntimeException e) {
            return false;
        }
    }

    private void showQrAddOptions() {
        String[] actions = {"Scan a computer QR code", "Show this phone's QR code",
                "Enter a code manually", "Find computers on this network"};
        new AlertDialog.Builder(this)
                .setTitle("Add a computer")
                .setItems(actions, (dialog, which) -> {
                    if (which == 0) scanQRCode();
                    else if (which == 1) showQRCode();
                    else if (which == 2) showManualQRDialog();
                    else findComputersOnLan();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    /** Browse mDNS for computers advertising _phonelink._tcp, then pick one by name. */
    private void findComputersOnLan() {
        android.app.ProgressDialog progress = new android.app.ProgressDialog(this);
        progress.setMessage("Looking for PhoneLink computers on this network…");
        progress.setCancelable(true);
        progress.show();
        LanDiscovery.browse(this, 4500, computers -> {
            progress.dismiss();
            if (computers.isEmpty()) {
                toast("No PhoneLink computer answered. Use its QR code instead.");
                return;
            }
            java.util.List<String> labels = new java.util.ArrayList<>();
            for (LanDiscovery.Computer computer : computers) {
                labels.add(computer.bluetooth == null
                        ? computer.name + " (no Bluetooth address advertised)"
                        : computer.name + " · " + computer.bluetooth);
            }
            new AlertDialog.Builder(this)
                    .setTitle("Computers on this network")
                    .setItems(labels.toArray(new String[0]), (dialog, which) -> {
                        LanDiscovery.Computer computer = computers.get(which);
                        if (computer.bluetooth == null) {
                            toast("That computer did not advertise a Bluetooth address");
                            return;
                        }
                        Prefs.setDevice(this, computer.bluetooth, computer.name);
                        toast("Selected " + computer.name
                                + " — scan its QR code if it does not accept the connection");
                        connectToSavedComputer();
                        refresh();
                    })
                    .setNegativeButton("Cancel", null)
                    .show();
        });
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

        try {
            com.google.zxing.common.BitMatrix matrix =
                    new com.google.zxing.MultiFormatWriter().encode(
                            qrContent, com.google.zxing.BarcodeFormat.QR_CODE, dp(220), dp(220));
            android.graphics.Bitmap bitmap = android.graphics.Bitmap.createBitmap(
                    matrix.getWidth(), matrix.getHeight(), android.graphics.Bitmap.Config.RGB_565);
            int qrDark = color(R.color.qr_dark), qrLight = color(R.color.qr_light);
            for (int y = 0; y < matrix.getHeight(); y++) {
                for (int x = 0; x < matrix.getWidth(); x++) {
                    // dark on light in both modes, so any camera can read it
                    bitmap.setPixel(x, y, matrix.get(x, y) ? qrDark : qrLight);
                }
            }
            android.widget.ImageView qrImage = new android.widget.ImageView(this);
            qrImage.setImageBitmap(bitmap);
            qrImage.setAdjustViewBounds(true);
            qrImage.setPadding(dp(8), dp(8), dp(8), dp(8));
            layout.addView(qrImage);
        } catch (com.google.zxing.WriterException e) {
            toast("Couldn't create QR code");
        }

        // Display the BTPAIR string as large, copyable text
        TextView qrText = new TextView(this);
        qrText.setText(qrContent);
        qrText.setTextSize(16);
        qrText.setTextColor(color(R.color.text));
        qrText.setGravity(android.view.Gravity.CENTER);
        qrText.setTextIsSelectable(true);
        qrText.setPadding(dp(16), dp(16), dp(16), dp(16));
        qrText.setBackground(Ui.round(this, color(R.color.code_bg), 14));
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
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, REQUEST_QR_CAMERA_PERMISSION);
            return;
        }
        openQrScanner();
    }

    private void openQrScanner() {
        startActivityForResult(new Intent(this, QrScannerActivity.class), REQUEST_QR_SCAN);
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
        if (parts.length >= 2 && parts[0].equals("BTPAIR2")) {
            String address = parts[1].trim();
            String name = parts.length > 2 ? parts[2].trim() : address;
            String secret = parts.length > 3
                    ? parts[3].trim().toLowerCase(java.util.Locale.US) : "";
            if (!secret.matches("[0-9a-f]{64}")) {
                toast("That pairing code has no valid session key");
                return;
            }
            if (parts.length > 4) {
                try {
                    long expires = Long.parseLong(parts[4].trim());
                    if (System.currentTimeMillis() / 1000 > expires) {
                        toast("That pairing code expired — create a new one on the computer");
                        return;
                    }
                } catch (NumberFormatException ignored) {
                }
            }
            Prefs.setDevice(this, address, name);
            Prefs.setPairingSecret(this, secret);
            if (!hasBluetoothPermission()) {
                requestBluetoothPermission(REQUEST_QR_BLUETOOTH_PERMISSION);
                return;
            }
            toast("Connecting to " + name + "…");
            connectToSavedComputer();
            refresh();
        } else if (parts.length >= 2 && parts[0].equals("BTPAIR")) {
            String address = parts[1].trim();
            String name = parts.length > 2 ? parts[2].trim() : address;
            Prefs.setDevice(this, address, name);
            Prefs.clearPairingSecret(this);
            if (!hasBluetoothPermission()) {
                requestBluetoothPermission(REQUEST_QR_BLUETOOTH_PERMISSION);
                return;
            }
            connectToSavedComputer();
            refresh();
        } else {
            toast("Invalid pairing code. Expected: BTPAIR2|address|name|session key|expiry");
        }
    }

    private void connectToSavedComputer() {
        String address = Prefs.deviceAddress(this);
        if (address == null) {
            toast("Choose a computer first");
            return;
        }
        if (!hasBluetoothPermission()) {
            requestBluetoothPermission(REQUEST_QR_BLUETOOTH_PERMISSION);
            return;
        }
        BluetoothManager manager = getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            showQrConnectionResult(Prefs.deviceName(this), "Bluetooth is off on this phone");
            return;
        }
        BluetoothDevice device;
        try {
            device = adapter.getRemoteDevice(address);
            if (device.getBondState() != BluetoothDevice.BOND_BONDED) {
                promptToPair(device);
                return;
            }
        } catch (IllegalArgumentException | SecurityException error) {
            showQrConnectionResult(Prefs.deviceName(this), error.getMessage());
            return;
        }
        connectPairedComputer();
    }

    private void promptToPair(BluetoothDevice device) {
        String name = Prefs.deviceName(this);
        String address = Prefs.deviceAddress(this);
        new AlertDialog.Builder(this)
                .setTitle("Pair with " + name + "?")
                .setMessage("This phone and the computer still have to be paired in Bluetooth. Continue, then approve the pairing request on your phone "
                        + "and computer.")
                .setPositiveButton("Pair", (dialog, which) -> {
                    pendingBondAddress = address;
                    waitingForBond = true;
                    try {
                        if (!device.createBond()) {
                            waitingForBond = false;
                            pendingBondAddress = null;
                            new AlertDialog.Builder(this)
                                    .setTitle("Couldn't start pairing")
                                    .setMessage("Open Bluetooth settings and pair with " + name
                                            + ", then return to PhoneLink.")
                                    .setPositiveButton("Bluetooth settings", (d, w) -> startActivity(
                                            new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)))
                                    .setNegativeButton("OK", null)
                                    .show();
                        }
                    } catch (SecurityException error) {
                        waitingForBond = false;
                        pendingBondAddress = null;
                        showQrConnectionResult(name, error.getMessage());
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void connectPairedComputer() {
        String name = Prefs.deviceName(this);
        BluetoothSender sender = BluetoothSender.get(this);
        sender.reset();
        sender.connectNow(error -> runOnUiThread(() -> showQrConnectionResult(name, error)));
    }

    private void showQrConnectionResult(String name, String error) {
        if (isFinishing() || isDestroyed()) return;
        AlertDialog.Builder result = new AlertDialog.Builder(this)
                .setPositiveButton("OK", null);
        if (error == null) {
            result.setTitle("Connected to " + name)
                    .setMessage("PhoneLink is connected to your computer.");
        } else {
            result.setTitle("Couldn't connect to " + name)
                    .setMessage(friendly(error, Prefs.systemOrGuess(this)) + "\n\nConnection detail: " + error
                            + "\n\nMake sure the computer is paired in Bluetooth settings and PhoneLink "
                            + "is running on it.")
                    .setNegativeButton("Error log",
                            (dialog, which) -> startActivity(new Intent(this, ErrorLogActivity.class)))
                    .setNeutralButton("Fix connection", (dialog, which) -> fixConnection());
        }
        result.show();
    }

    // ------------------------------------------------------ fix connection --
    private static final int CHECK_MS = 15_000;

    /** Finds out why the computer can't be reached over Bluetooth, and offers what helps. */
    private void fixConnection() {
        BluetoothManager manager = getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
        String address = Prefs.deviceAddress(this);
        boolean allowed = hasBluetoothPermission();
        BluetoothDevice device = null;
        boolean on = adapter != null && adapter.isEnabled(), paired = false;
        try {
            if (address != null && allowed && on) {
                device = adapter.getRemoteDevice(address);
                paired = device.getBondState() == BluetoothDevice.BOND_BONDED;
            }
        } catch (IllegalArgumentException | SecurityException e) {
            allowed = !(e instanceof SecurityException) && allowed;
        }
        ConnectionCheck.Verdict now = ConnectionCheck.before(address != null, allowed, on, paired);
        if (now != null) {
            offerFix(now, null);
            return;
        }
        if (BluetoothSender.get(this).bluetoothReady()) {
            toast("Connected to " + Prefs.deviceName(this) + ": nothing to fix");
            return;
        }
        new Check(device).start();
    }

    /** Connects; when that fails, asks the computer which services it has, which needs no pairing. */
    private final class Check extends BroadcastReceiver {
        private final BluetoothDevice device;
        private AlertDialog wait;
        private String error;
        private boolean reached, asking, over;

        Check(BluetoothDevice device) {
            this.device = device;
        }

        void start() {
            wait = new AlertDialog.Builder(MainActivity.this).setTitle("Checking the connection…")
                    .setMessage("Trying to reach " + Prefs.deviceName(MainActivity.this) + ". This takes up to half a minute.")
                    .setNegativeButton("Cancel", null).setOnDismissListener(d -> end()).show();
            IntentFilter filter = new IntentFilter(BluetoothDevice.ACTION_ACL_CONNECTED);
            filter.addAction(BluetoothDevice.ACTION_UUID);
            if (Build.VERSION.SDK_INT >= 33) registerReceiver(this, filter, Context.RECEIVER_EXPORTED);
            else registerReceiver(this, filter);
            BluetoothSender.get(MainActivity.this).connectNow(failed -> handler.post(() -> tried(failed)));
        }

        private void tried(String failed) {
            if (over) return;
            if (failed == null) {
                wait.dismiss();
                toast("Connected to " + Prefs.deviceName(MainActivity.this));
                refresh();
                return;
            }
            error = failed;
            if (ConnectionCheck.wrongKey(failed)) {
                answer(false);
                return;
            }
            asking = true;
            try {
                if (!device.fetchUuidsWithSdp()) {
                    answer(false);
                    return;
                }
            } catch (SecurityException e) {
                answer(false);
                return;
            }
            handler.postDelayed(() -> answer(false), CHECK_MS);
        }

        @Override
        public void onReceive(Context context, Intent intent) {
            BluetoothDevice from = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
            if (over || from == null || !from.getAddress().equals(device.getAddress())) return;
            if (BluetoothDevice.ACTION_ACL_CONNECTED.equals(intent.getAction())) {
                reached = true;
                return;
            }
            if (!asking) return;
            boolean ours = false;
            android.os.Parcelable[] all = intent.getParcelableArrayExtra(BluetoothDevice.EXTRA_UUID);
            if (all != null) for (android.os.Parcelable one : all) ours |= BluetoothSender.SERVICE_UUID.toString().equalsIgnoreCase(String.valueOf(one));
            answer(ours);
        }

        private void answer(boolean lists) {
            if (over) return;
            wait.dismiss();
            offerFix(ConnectionCheck.after(error, reached, lists), device);
        }

        private void end() {
            if (over) return;
            over = true;
            unregisterReceiver(this);
        }
    }

    private void offerFix(ConnectionCheck.Verdict v, BluetoothDevice device) {
        if (isFinishing() || isDestroyed()) return;
        ErrorLog.add(this, "Fix connection: " + ConnectionCheck.title(v));
        new AlertDialog.Builder(this)
                .setTitle(ConnectionCheck.title(v))
                .setMessage(ConnectionCheck.text(v, Prefs.deviceName(this)))
                .setPositiveButton(ConnectionCheck.button(v), (d, w) -> {
                    switch (v) {
                        case NO_COMPUTER: chooseDevice(); break;
                        case NO_PERMISSION: requestBluetoothPermission(); break;
                        case BLUETOOTH_OFF:
                            startActivity(new Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE));
                            break;
                        case NOT_PAIRED: connectToSavedComputer(); break;
                        case WRONG_KEY: showQrAddOptions(); break;
                        case OLD_PAIRING:
                            if (unpair(device.getAddress())) handler.postDelayed(() -> { if (!isDestroyed()) promptToPair(device); }, 1500);
                            else startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS));
                            break;
                        default: fixConnection();
                    }
                })
                .setNegativeButton("Close", null)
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
            j.put("app", "PhoneLink");
            j.put("package", getPackageName());
            j.put("test", true);
            j.put("title", "Test from " + Build.MODEL);
            j.put("text", "If you can read this on your computer, it works 🎉");
            j.put("time", System.currentTimeMillis());
            BluetoothSender.get(this).send(j);
            toast("Test sent — check your computer");
        } catch (JSONException ignored) {
        }
    }

    // ------------------------------------------------------------- helpers --
    /** Hairline between rows, starting where the row text starts (after the round icon). */
    private View divider() {
        return Ui.divider(this, 68);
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
