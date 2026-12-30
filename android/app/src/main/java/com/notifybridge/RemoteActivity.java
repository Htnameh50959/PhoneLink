package com.notifybridge;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.EditText;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * Control the computer from the phone: touchpad and keyboard, its screen live,
 * media with volume and brightness, a slide clicker, and power.
 */
public class RemoteActivity extends Activity implements SensorEventListener {

    private static final String[] TABS = {"Touchpad", "Screen", "Media", "Slides", "Power", "Terminal"};
    private static final int TOUCHPAD = 0, SCREEN = 1, MEDIA = 2, SLIDES = 3, POWER = 4, TERMINAL = 5;
    private static final String[] MOTION_SENSITIVITY_LABELS = {"Low", "Medium", "High"};
    private static final float[] MOTION_POINTER_SENSITIVITIES = {700f, 1100f, 1800f};
    private static final int DEFAULT_MOTION_SENSITIVITY = 1;
    private static final float GYROSCOPE_DEAD_ZONE = 0.035f;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private RemoteControl rc;
    private ScreenStream stream;
    private SensorManager sensorManager;
    private Sensor gyroscope;
    private boolean resumed, fullScreen;
    private boolean motionPointerEnabled;
    private int motionPointerSensitivity;
    private long lastGyroscopeTimestamp;
    private int tab;
    private long lastStatusAsk;
    private int shownStatus = -1;

    private LinearLayout root, header;
    private HorizontalScrollView tabBar;
    private TextView subtitle;
    private final TextView[] tabViews = new TextView[TABS.length];
    private final View[] pages = new View[TABS.length];
    private final List<TextView> modKeys = new ArrayList<>();
    private KeySink keys;
    private ScreenView screen;
    private View screenControls;
    private TouchpadView touchpadPad;
    private View touchpadButtons, touchpadKeyBar, screenKeyBar;
    private View fullKeyboardButton, computerPowerControls, computerLinkControl, customCommandsSection;
    private TextView motionPointerButton;
    private final TextView[] motionSensitivityButtons = new TextView[MOTION_SENSITIVITY_LABELS.length];
    private LinearLayout fullBar;
    private boolean landscape;

    // media page
    private TextView npApp, npTitle, npArtist, volValue, brightValue;
    private ImageButton playBtn, muteBtn;
    private SeekBar volBar, brightBar;
    private View brightCard;
    private boolean volTouching, brightTouching;
    private long lastVolSent, lastBrightSent;

    // power page
    private TextView battery;
    private TextView[] screenRow;
    private TextView[] lockRow;
    /** The computer's lock screen as last reported: null until it says. */
    private Boolean pcLocked;
    /** What everything here was built for. */
    private ComputerSystem system;
    private LinearLayout commandList;
    private String shownCommands = "";

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            refresh();
            handler.postDelayed(this, 500);
        }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (!Prefs.remoteControl(this)) {
            finish();
            return;
        }
        rc = RemoteControl.get(this);
        system = Prefs.systemOrGuess(this);
        motionPointerSensitivity = getMotionPointerSensitivity();
        sensorManager = (SensorManager) getSystemService(SENSOR_SERVICE);
        gyroscope = sensorManager == null ? null : sensorManager.getDefaultSensor(Sensor.TYPE_GYROSCOPE);
        if (Build.VERSION.SDK_INT >= 30) getWindow().setDecorFitsSystemWindows(false);

        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundResource(R.drawable.canvas);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int top, bottom, left, right, imeBottom = 0;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout());
                android.graphics.Insets ime = insets.getInsets(WindowInsets.Type.ime());
                top = bars.top;
                imeBottom = ime.bottom;
                bottom = Math.max(bars.bottom, ime.bottom);
                left = bars.left;
                right = bars.right;
            } else {
                top = insets.getSystemWindowInsetTop();
                bottom = insets.getSystemWindowInsetBottom();
                left = insets.getSystemWindowInsetLeft();
                right = insets.getSystemWindowInsetRight();
            }
            // full screen: edge to edge, but the keyboard still pushes the picture up
            v.setPadding(left, fullScreen ? 0 : top, right, fullScreen ? imeBottom : bottom);
            return insets;
        });

        buildHeader();
        buildTabs();
        FrameLayout content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(-1, 0, 1f));

        keys = new KeySink(this, rc);
        root.addView(keys, new LinearLayout.LayoutParams(1, 1));

        pages[TOUCHPAD] = buildTouchpad();
        pages[SCREEN] = buildScreen();
        pages[MEDIA] = buildMedia();
        pages[SLIDES] = buildSlides();
        pages[POWER] = buildPower();
        pages[TERMINAL] = buildTerminal();
        for (View p : pages) content.addView(p, new FrameLayout.LayoutParams(-1, -1));

        setContentView(root);

        stream = new ScreenStream(this, new ScreenStream.Listener() {
            @Override public boolean ready() { return screen.ready(); }
            @Override public void onFrame(android.graphics.Bitmap b) { screen.setFrame(b); }
            @Override public void onState(String text) { handler.post(() -> screen.setMessage(text)); }
        });

        int start = prefs().getInt("remote_tab", TOUCHPAD);
        select(start >= 0 && start < TABS.length ? start : TOUCHPAD);
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        BluetoothSender.get(this).connectNow();
        rc.keepAwake(true);   // no Bluetooth power saving while controlling: no lag
        rc.requestStatus();
        lastStatusAsk = System.currentTimeMillis();
        updateStream();
        updatePowerFeatures();
        Terminal.get(this).setListener(this::renderTerminal);
        renderTerminal();
        handler.post(tick);
    }

    @Override
    protected void onPause() {
        super.onPause();
        resumed = false;
        stopMotionPointer();
        handler.removeCallbacks(tick);
        Terminal.get(this).setListener(null);
        rc.keepAwake(false);
        updateStream();
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (rc != null && !isChangingConfigurations()) rc.leave();
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        if (!motionPointerEnabled || tab != SLIDES || event.sensor.getType() != Sensor.TYPE_GYROSCOPE) return;
        if (lastGyroscopeTimestamp == 0) {
            lastGyroscopeTimestamp = event.timestamp;
            return;
        }
        float elapsed = Math.min((event.timestamp - lastGyroscopeTimestamp) / 1_000_000_000f, 0.05f);
        lastGyroscopeTimestamp = event.timestamp;
        if (elapsed <= 0) return;

        float horizontal = withoutDeadZone(event.values[2]);
        float vertical = withoutDeadZone(event.values[0]);
        rc.move(-horizontal * elapsed * MOTION_POINTER_SENSITIVITIES[motionPointerSensitivity],
                -vertical * elapsed * MOTION_POINTER_SENSITIVITIES[motionPointerSensitivity]);
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {
    }

    private static float withoutDeadZone(float value) {
        float magnitude = Math.abs(value);
        if (magnitude <= GYROSCOPE_DEAD_ZONE) return 0;
        return Math.copySign(magnitude - GYROSCOPE_DEAD_ZONE, value);
    }

    private void toggleMotionPointer() {
        if (motionPointerEnabled) {
            stopMotionPointer();
            return;
        }
        if (gyroscope == null) {
            Toast.makeText(this, "This phone does not have a gyroscope for motion pointer.", Toast.LENGTH_LONG).show();
            return;
        }
        lastGyroscopeTimestamp = 0;
        if (!sensorManager.registerListener(this, gyroscope, SensorManager.SENSOR_DELAY_GAME)) {
            Toast.makeText(this, "Could not start the phone's gyroscope.", Toast.LENGTH_LONG).show();
            return;
        }
        motionPointerEnabled = true;
        motionPointerButton.setText("Motion pointer: On · tap to stop");
        motionPointerButton.setContentDescription("Motion pointer on. Tap to stop.");
        paintMotionPointerButton();
        motionPointerButton.performHapticFeedback(android.view.HapticFeedbackConstants.VIRTUAL_KEY);
    }

    private void stopMotionPointer() {
        if (!motionPointerEnabled) return;
        sensorManager.unregisterListener(this);
        motionPointerEnabled = false;
        lastGyroscopeTimestamp = 0;
        if (motionPointerButton != null) {
            motionPointerButton.setText("Motion pointer: Off");
            motionPointerButton.setContentDescription("Motion pointer off. Tap to start.");
            paintMotionPointerButton();
        }
    }

    private int getMotionPointerSensitivity() {
        return Math.max(0, Math.min(MOTION_SENSITIVITY_LABELS.length - 1,
                prefs().getInt("motion_pointer_sensitivity", DEFAULT_MOTION_SENSITIVITY)));
    }

    private void setMotionPointerSensitivity(int sensitivity) {
        motionPointerSensitivity = sensitivity;
        prefs().edit().putInt("motion_pointer_sensitivity", sensitivity).apply();
        paintMotionSensitivityButtons();
    }

    private void paintMotionSensitivityButtons() {
        for (int i = 0; i < motionSensitivityButtons.length; i++) {
            TextView button = motionSensitivityButtons[i];
            if (button == null) continue;
            boolean selected = i == motionPointerSensitivity;
            button.setBackground(Ui.pillShape(this, color(selected ? R.color.accent : R.color.card)));
            button.setTextColor(color(selected ? R.color.on_accent : R.color.text));
            button.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        }
    }

    private void paintMotionPointerButton() {
        if (motionPointerButton == null) return;
        if (motionPointerEnabled) {
            GradientDrawable shine = new GradientDrawable(
                    GradientDrawable.Orientation.LEFT_RIGHT,
                    new int[]{color(R.color.hue_cyan_b), color(R.color.accent), color(R.color.hue_indigo_b)});
            shine.setCornerRadius(dp(14));
            motionPointerButton.setBackground(shine);
            motionPointerButton.setTextColor(color(R.color.on_accent));
            motionPointerButton.setElevation(dp(8));
        } else {
            motionPointerButton.setBackground(Ui.ripple(this, round(color(R.color.card), 14)));
            motionPointerButton.setTextColor(color(R.color.text));
            motionPointerButton.setElevation(0);
        }
    }

    @Override
    public void onConfigurationChanged(Configuration c) {
        super.onConfigurationChanged(c);
        root.requestApplyInsets();
    }

    @Override
    public void onBackPressed() {
        if (fullScreen) {
            setFullScreen(false);
            return;
        }
        super.onBackPressed();
    }

    /** On the Slides tab the phone's volume buttons change slides, like a clicker. */
    @Override
    public boolean onKeyDown(int code, KeyEvent e) {
        if (tab == SLIDES && (code == KeyEvent.KEYCODE_VOLUME_DOWN || code == KeyEvent.KEYCODE_VOLUME_UP)) {
            rc.key(code == KeyEvent.KEYCODE_VOLUME_DOWN ? "Page_Down" : "Page_Up");
            return true;
        }
        return super.onKeyDown(code, e);
    }

    @Override
    public boolean onKeyUp(int code, KeyEvent e) {
        if (tab == SLIDES && (code == KeyEvent.KEYCODE_VOLUME_DOWN || code == KeyEvent.KEYCODE_VOLUME_UP)) {
            return true;
        }
        return super.onKeyUp(code, e);
    }

    // ------------------------------------------------------------ chrome --

    private void buildHeader() {
        header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(16), dp(8), dp(16), dp(10));
        View back = Ui.circleButton(this, R.drawable.ic_back, "Back", v -> finish());
        header.addView(back);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(12), 0, 0, 0);
        TextView title = Ui.bold(this, 21, R.color.text);
        title.setText("Control " + Prefs.deviceName(this));
        title.setSingleLine(true);
        title.setEllipsize(TextUtils.TruncateAt.END);
        col.addView(title);
        subtitle = text(13, R.color.text2, false);
        subtitle.setMaxLines(3);
        subtitle.setEllipsize(TextUtils.TruncateAt.END);
        col.addView(subtitle);
        header.addView(col, new LinearLayout.LayoutParams(0, -2, 1f));
        root.addView(header);
    }

    private void buildTabs() {
        // Each tab is as wide as its word; they share spare room, and scroll when there is none.
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        tabBar = new HorizontalScrollView(this);
        tabBar.setHorizontalScrollBarEnabled(false);
        tabBar.setFillViewport(true);
        tabBar.setPadding(dp(3), dp(3), dp(3), dp(3));
        tabBar.setBackground(round(color(R.color.sunken), 10));
        tabBar.addView(row, new FrameLayout.LayoutParams(-2, -2));
        for (int i = 0; i < TABS.length; i++) {
            if (!isTabEnabled(i)) continue;
            TextView t = text(13.5f, R.color.text, false);
            t.setText(TABS[i]);
            t.setGravity(Gravity.CENTER);
            t.setSingleLine(true);
            t.setPadding(dp(7), 0, dp(7), 0);
            int index = i;
            t.setOnClickListener(v -> select(index));
            tabViews[i] = t;
            row.addView(t, new LinearLayout.LayoutParams(-2, dp(36), 1f));
        }
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(dp(16), dp(2), dp(16), dp(12));
        root.addView(tabBar, lp);
    }

    private void select(int i) {
        if (!isTabEnabled(i)) {
            for (int candidate = 0; candidate < TABS.length; candidate++) {
                if (isTabEnabled(candidate)) {
                    i = candidate;
                    break;
                }
            }
        }
        if (!isTabEnabled(i)) {
            finish();
            return;
        }
        tab = i;
        if (i != SLIDES) stopMotionPointer();
        prefs().edit().putInt("remote_tab", i).apply();
        for (int k = 0; k < TABS.length; k++) {
            boolean on = k == i;
            pages[k].setVisibility(on ? View.VISIBLE : View.GONE);
            if (tabViews[k] != null) {
                tabViews[k].setBackground(on ? round(color(R.color.card), 8) : null);
                tabViews[k].setTypeface(on ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
                tabViews[k].setTextColor(color(on ? R.color.text : R.color.text2));
            }
        }
        TextView chosen = tabViews[i];
        if (chosen != null) {
            tabBar.post(() -> tabBar.smoothScrollTo(chosen.getLeft() - (tabBar.getWidth() - chosen.getWidth()) / 2, 0));
        }
        if (i != TOUCHPAD && i != SCREEN) keys.hide();
        if (i == MEDIA || i == POWER) rc.requestStatus();
        if (i == TERMINAL) startTerminal();
        updateStream();
    }

    private ScreenStream.Quality screenQuality() {
        return ScreenStream.Quality.named(prefs().getString("remote_quality", ScreenStream.Quality.VERY_HIGH.name()));
    }

    private void updateStream() {
        // Stay awake only while watching the computer's screen or presenting slides
        // (no touches for minutes). Elsewhere the phone sleeps and locks as usual.
        if (resumed && (tab == SCREEN || tab == SLIDES) && Prefs.remoteKeepAwake(this)) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
        if (stream == null) return;
        if (resumed && tab == SCREEN && Prefs.remoteScreen(this)) {
            stream.start(screenQuality());
        } else {
            stream.stop();
        }
    }

    private boolean isTabEnabled(int i) {
        switch (i) {
            case TOUCHPAD: return Prefs.remoteTouchpad(this) || Prefs.remoteKeyboard(this);
            case SCREEN: return Prefs.remoteScreen(this);
            case MEDIA: return Prefs.remoteMedia(this);
            case SLIDES: return Prefs.remoteSlides(this);
            case POWER: return Prefs.remotePower(this) || Prefs.remoteURL(this) || Prefs.remoteCommands(this);
            case TERMINAL: return Prefs.remoteCommands(this);
            default: return false;
        }
    }

    /** Full screen: the phone turns sideways (like a video) and only the computer's screen shows. */
    private void setFullScreen(boolean on) {
        fullScreen = on;
        header.setVisibility(on ? View.GONE : View.VISIBLE);
        tabBar.setVisibility(on ? View.GONE : View.VISIBLE);
        screenControls.setVisibility(on ? View.GONE : View.VISIBLE);
        fullBar.setVisibility(on ? View.VISIBLE : View.GONE);
        landscape = on;
        setRequestedOrientation(on ? android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                : android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        if (!on) keys.hide();
        screen.resetZoom();
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) {
                if (on) {
                    c.hide(WindowInsets.Type.systemBars());
                    c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                } else {
                    c.show(WindowInsets.Type.systemBars());
                }
            }
        }
        root.requestApplyInsets();
    }

    /** In full screen: sideways ↔ upright. */
    private void toggleRotation() {
        landscape = !landscape;
        setRequestedOrientation(landscape ? android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                : android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT);
        screen.resetZoom();
    }

    private TextView floatingButton(String label, String description, View.OnClickListener l) {
        TextView t = text(18, R.color.on_scrim, true);
        t.setText(label);
        t.setGravity(Gravity.CENTER);
        t.setContentDescription(description);
        t.setBackground(Ui.circle(color(R.color.scrim)));
        t.setClickable(true);
        t.setOnClickListener(l);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(42), dp(42));
        lp.setMarginStart(dp(8));
        t.setLayoutParams(lp);
        return t;
    }

    // ---------------------------------------------------------- touchpad --

    private View buildTouchpad() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(16), 0, dp(16), dp(8));
        TouchpadView pad = new TouchpadView(this, rc, color(R.color.card), color(R.color.text2));
        touchpadPad = pad;
        page.addView(pad, new LinearLayout.LayoutParams(-1, 0, 1f));

        // Pointer speed: how far the computer's pointer travels per swipe.
        float speed = pointerSpeed();
        pad.setSpeed(speed);
        pad.setGestures(rc.gestures());
        LinearLayout speedRow = new LinearLayout(this);
        speedRow.setOrientation(LinearLayout.HORIZONTAL);
        speedRow.setGravity(Gravity.CENTER_VERTICAL);
        speedRow.setPadding(dp(8), 0, dp(4), 0);
        TextView speedLabel = text(13, R.color.text2, false);
        speedLabel.setText("Pointer speed");
        speedRow.addView(speedLabel);
        SeekBar speedBar = new SeekBar(this);
        speedBar.setMax(100);
        speedBar.setProgress(speedProgress(speed));
        TextView speedValue = text(13, R.color.text2, false);
        speedValue.setMinWidth(dp(46));
        speedValue.setGravity(Gravity.END);
        speedValue.setText(formatSpeed(speed));
        speedBar.setContentDescription("Pointer speed");
        speedBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                float v = speedFromProgress(p);
                pad.setSpeed(v);
                speedValue.setText(formatSpeed(v));
                if (user) prefs().edit().putFloat("pointer_speed", v).apply();
            }
            @Override public void onStartTrackingTouch(SeekBar s) { }
            @Override public void onStopTrackingTouch(SeekBar s) {
                prefs().edit().putFloat("pointer_speed", speedFromProgress(s.getProgress())).apply();
            }
        });
        speedRow.addView(speedBar, new LinearLayout.LayoutParams(0, -2, 1f));
        speedRow.addView(speedValue);
        LinearLayout.LayoutParams speedLp = new LinearLayout.LayoutParams(-1, -2);
        speedLp.topMargin = dp(4);
        page.addView(speedRow, speedLp);

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        String[][] b = {{"Left", "left"}, {"Middle", "middle"}, {"Right", "right"}};
        for (int i = 0; i < b.length; i++) {
            String which = b[i][1];
            TextView t = bigButton(b[i][0], false, v -> rc.button(which, "click"));
            if (i == 0) longPressGestures(t);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(50), i == 1 ? 0.7f : 1f);
            if (i > 0) lp.setMarginStart(dp(8));
            buttons.addView(t, lp);
        }
        touchpadButtons = buttons;
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(-1, -2);
        blp.topMargin = dp(8);
        page.addView(buttons, blp);
        touchpadKeyBar = keyBar();
        page.addView(touchpadKeyBar, keyBarParams());
        updateTouchpadFeatures();
        return page;
    }

    /** Holding Left is the laptop's long press of the touchpad button (P03, P04). It doesn't
     *  click then: a click would undo the selection the gesture is about. */
    @android.annotation.SuppressLint("ClickableViewAccessibility")
    private void longPressGestures(View left) {
        left.setOnTouchListener((v, e) -> {
            if (e.getActionMasked() != android.view.MotionEvent.ACTION_UP || !v.isPressed()) return false;
            long held = e.getEventTime() - e.getDownTime();
            String id = held >= 1500 ? "P04" : "P03";
            if (held < 600 || !rc.gestures().contains(id)) return false;
            v.setPressed(false);
            v.performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS);
            rc.gesture(id, null);
            return true;
        });
    }

    /** Keyboard button, sticky modifiers and the keys a phone keyboard lacks. */
    private View keyBar() {
        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        TextView kb = keyButton("⌨ Keyboard", true);
        kb.setOnClickListener(v -> keys.show());
        row.addView(kb);
        TextView speak = keyButton("🎤 Speak", false);
        speak.setOnClickListener(v -> speak());
        row.addView(speak);
        for (String mod : system.modifiers()) {
            TextView t = keyButton(system.keyLabel(mod), false);
            t.setOnClickListener(v -> {
                rc.toggleSticky(mod);
                paintMods();
            });
            t.setTag(mod);
            modKeys.add(t);
            row.addView(t);
        }
        String[][] k = {{"Esc", "Escape"}, {"Tab", "Tab"}, {"↵", "Return"}, {"⌫", "BackSpace"},
                {"←", "Left"}, {"↑", "Up"}, {"↓", "Down"}, {"→", "Right"}, {"Del", "Delete"},
                {"Home", "Home"}, {"End", "End"}, {"PgUp", "Page_Up"}, {"PgDn", "Page_Down"},
                {"F5", "F5"}, {"F11", "F11"}, {"PrtSc", "Print"}};
        for (String[] key : k) {
            TextView t = keyButton(key[0], false);
            t.setOnClickListener(v -> {
                rc.key(key[1]);
                paintMods();
            });
            row.addView(t);
        }
        scroll.addView(row);
        LinearLayout both = new LinearLayout(this);
        both.setOrientation(LinearLayout.VERTICAL);
        both.addView(shortcutBar());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(6);
        both.addView(scroll, lp);
        return both;
    }

    private static final int SPEECH = 41;

    /** The phone's own voice typing; what it understood is typed on the computer. */
    private void speak() {
        try {
            startActivityForResult(new Intent(android.speech.RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(android.speech.RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                            android.speech.RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    .putExtra(android.speech.RecognizerIntent.EXTRA_PROMPT, "Typed on " + Prefs.deviceName(this)), SPEECH);
        } catch (android.content.ActivityNotFoundException | SecurityException e) {
            toast("This phone has no voice typing. Install the Google app, or use the microphone on your keyboard");
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != SPEECH || result != RESULT_OK || data == null) return;
        List<String> heard = data.getStringArrayListExtra(android.speech.RecognizerIntent.EXTRA_RESULTS);
        if (heard == null || heard.isEmpty() || heard.get(0).isEmpty()) return;
        if (!rc.connected()) {
            toast("Not connected to " + Prefs.deviceName(this));
            return;
        }
        rc.clearSticky();       // spoken words are never a shortcut
        rc.text(heard.get(0) + " ");
    }

    /** One tap for what this system's own shortcuts do. */
    private View shortcutBar() {
        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        for (String[] s : system.shortcuts()) {
            TextView t = keyButton(s[0], false);
            t.setOnClickListener(v -> {
                rc.key(s[1], java.util.Arrays.copyOfRange(s, 2, s.length));
                paintMods();
            });
            row.addView(t);
        }
        scroll.addView(row);
        return scroll;
    }

    private LinearLayout.LayoutParams keyBarParams() {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(8);
        return lp;
    }

    private TextView keyButton(String label, boolean accent) {
        TextView t = text(14, accent ? R.color.on_accent : R.color.text, accent);
        t.setText(label);
        t.setGravity(Gravity.CENTER);
        t.setMinWidth(dp(48));
        t.setPadding(dp(14), 0, dp(14), 0);
        t.setBackground(Ui.ripple(this, Ui.pillShape(this, color(accent ? R.color.accent : R.color.card))));
        t.setClickable(true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, dp(42));
        lp.setMarginEnd(dp(6));
        t.setLayoutParams(lp);
        return t;
    }

    private void paintMods() {
        for (TextView t : modKeys) {
            boolean on = rc.isSticky((String) t.getTag());
            t.setBackground(Ui.ripple(this, Ui.pillShape(this, color(on ? R.color.accent : R.color.card))));
            t.setTextColor(color(on ? R.color.on_accent : R.color.text));
        }
    }

    // ------------------------------------------------------------ screen --

    private View buildScreen() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        screen = new ScreenView(this, rc);
        FrameLayout stage = new FrameLayout(this);
        stage.addView(screen, new FrameLayout.LayoutParams(-1, -1));
        // floating buttons, only in full screen
        fullBar = new LinearLayout(this);
        fullBar.setOrientation(LinearLayout.HORIZONTAL);
        fullBar.addView(floatingButton("⟳", "Rotate", v -> toggleRotation()));
        fullKeyboardButton = floatingButton("⌨", "Keyboard", v -> keys.show());
        fullBar.addView(fullKeyboardButton);
        fullBar.addView(floatingButton("✕", "Leave full screen", v -> setFullScreen(false)));
        fullBar.setVisibility(View.GONE);
        FrameLayout.LayoutParams flp = new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.END);
        flp.setMargins(0, dp(10), dp(12), 0);
        stage.addView(fullBar, flp);
        page.addView(stage, new LinearLayout.LayoutParams(-1, 0, 1f));

        LinearLayout controls = new LinearLayout(this);
        controls.setOrientation(LinearLayout.VERTICAL);
        controls.setPadding(dp(16), dp(8), dp(16), dp(8));
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        View gap = new View(this);
        row.addView(gap, new LinearLayout.LayoutParams(0, 1, 1f));
        TextView quality = keyButton(screenQuality().label, false);
        quality.setContentDescription("Picture quality: HD (very high) or Fast");
        quality.setOnClickListener(v -> {
            ScreenStream.Quality next = screenQuality() == ScreenStream.Quality.VERY_HIGH
                    ? ScreenStream.Quality.FAST : ScreenStream.Quality.VERY_HIGH;
            prefs().edit().putString("remote_quality", next.name()).apply();
            quality.setText(next.label);
            Toast.makeText(this, next == ScreenStream.Quality.VERY_HIGH
                    ? "Very high quality: full resolution, sharp text"
                    : "Fast: smaller picture, smoother on a busy Wi-Fi", Toast.LENGTH_SHORT).show();
            updateStream();
        });
        row.addView(quality);
        TextView fit = keyButton("Fit", false);
        fit.setOnClickListener(v -> screen.resetZoom());
        row.addView(fit);
        TextView full = keyButton("⛶ Full", false);
        full.setContentDescription("Full screen, sideways");
        full.setOnClickListener(v -> setFullScreen(true));
        row.addView(full);
        controls.addView(row);
        TextView help = text(12.5f, R.color.text2, false);
        help.setText(system.screenHint() + "Tap to click · two-finger tap: right-click · long-press to drag · two fingers scroll, pinch to zoom. "
                + "HD: the computer's full resolution (over the internet, as sharp as its speed allows); "
                + "Fast: smoother on a busy Wi-Fi, and uses less mobile data.");
        help.setPadding(dp(4), dp(6), dp(4), 0);
        controls.addView(help);
        screenKeyBar = keyBar();
        controls.addView(screenKeyBar, keyBarParams());
        screenControls = controls;
        page.addView(controls);
        updateKeyboardFeatures();
        return page;
    }

    private float pointerSpeed() {
        float s = prefs().getFloat("pointer_speed", 1f);
        return Math.max(0.4f, Math.min(2.5f, s));
    }

    private static int speedProgress(float speed) {
        return Math.round((Math.max(0.4f, Math.min(2.5f, speed)) - 0.4f) / 2.1f * 100);
    }

    private static float speedFromProgress(int progress) {
        return 0.4f + Math.max(0, Math.min(100, progress)) / 100f * 2.1f;
    }

    private static String formatSpeed(float speed) {
        return String.format(java.util.Locale.US, "%.1f×", speed);
    }

    private void updateTouchpadFeatures() {
        if (touchpadPad != null) touchpadPad.setVisibility(Prefs.remoteTouchpad(this) ? View.VISIBLE : View.GONE);
        if (touchpadButtons != null) {
            touchpadButtons.setVisibility(Prefs.remoteTouchpad(this) ? View.VISIBLE : View.GONE);
        }
        if (touchpadKeyBar != null) {
            touchpadKeyBar.setVisibility(Prefs.remoteKeyboard(this) ? View.VISIBLE : View.GONE);
        }
    }

    private void updateKeyboardFeatures() {
        boolean enabled = Prefs.remoteKeyboard(this);
        if (touchpadKeyBar != null) touchpadKeyBar.setVisibility(enabled ? View.VISIBLE : View.GONE);
        if (screenKeyBar != null) screenKeyBar.setVisibility(enabled ? View.VISIBLE : View.GONE);
        if (fullKeyboardButton != null) fullKeyboardButton.setVisibility(enabled ? View.VISIBLE : View.GONE);
    }

    // ------------------------------------------------------------- media --

    private View buildMedia() {
        LinearLayout col = scrollPage();

        // now playing
        LinearLayout np = card();
        np.setBackgroundResource(R.drawable.hero_card);
        np.setPadding(dp(18), dp(18), dp(18), dp(18));
        npApp = text(12.5f, R.color.text2, false);
        npTitle = Ui.bold(this, 19, R.color.text);
        npTitle.setMaxLines(2);
        npTitle.setEllipsize(TextUtils.TruncateAt.END);
        npArtist = text(14, R.color.text2, false);
        npArtist.setSingleLine(true);
        LinearLayout npHead = new LinearLayout(this);
        npHead.setOrientation(LinearLayout.HORIZONTAL);
        npHead.setGravity(Gravity.CENTER_VERTICAL);
        ImageView npIcon = Ui.hueIcon(this, R.drawable.ic_music, Ui.Hue.PURPLE, 52);
        ((LinearLayout.LayoutParams) npIcon.getLayoutParams()).setMarginEnd(dp(14));
        npHead.addView(npIcon);
        LinearLayout npText = new LinearLayout(this);
        npText.setOrientation(LinearLayout.VERTICAL);
        npText.addView(npApp);
        npText.addView(npTitle);
        npText.addView(npArtist);
        npHead.addView(npText, new LinearLayout.LayoutParams(0, -2, 1f));
        np.addView(npHead);
        LinearLayout ctl = new LinearLayout(this);
        ctl.setOrientation(LinearLayout.HORIZONTAL);
        ctl.setGravity(Gravity.CENTER);
        ctl.setPadding(0, dp(18), 0, 0);
        ctl.addView(seekButton("−10s", -10));
        ctl.addView(iconButton(R.drawable.ic_prev, "Previous", false, v -> rc.command("media", "previous")));
        playBtn = iconButton(R.drawable.ic_play, "Play or pause", true, v -> rc.command("media", "playpause"));
        ctl.addView(playBtn);
        ctl.addView(iconButton(R.drawable.ic_next, "Next", false, v -> rc.command("media", "next")));
        ctl.addView(seekButton("+10s", 10));
        np.addView(ctl);
        col.addView(np);

        // volume
        col.addView(section("Volume"));
        LinearLayout vol = card();
        vol.setOrientation(LinearLayout.HORIZONTAL);
        vol.setGravity(Gravity.CENTER_VERTICAL);
        vol.setPadding(dp(10), dp(10), dp(16), dp(10));
        muteBtn = new ImageButton(this);
        muteBtn.setImageResource(R.drawable.ic_volume);
        muteBtn.setImageTintList(ColorStateList.valueOf(color(R.color.on_tonal)));
        muteBtn.setBackgroundResource(R.drawable.icon_button);
        muteBtn.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
        muteBtn.setContentDescription("Mute");
        muteBtn.setOnClickListener(v -> rc.command("volume", "mute"));
        vol.addView(muteBtn, new LinearLayout.LayoutParams(dp(44), dp(44)));
        vol.addView(volumeStep("−", "down"));
        volBar = new SeekBar(this);
        volBar.setMax(100);
        volBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                if (!user) return;
                volValue.setText(p + "%");
                long now = System.currentTimeMillis();
                if (now - lastVolSent > 150) {
                    lastVolSent = now;
                    rc.command("volume", "set", "value", p / 100.0);
                }
            }
            @Override public void onStartTrackingTouch(SeekBar s) { volTouching = true; }
            @Override public void onStopTrackingTouch(SeekBar s) {
                volTouching = false;
                rc.command("volume", "set", "value", s.getProgress() / 100.0);
            }
        });
        vol.addView(volBar, new LinearLayout.LayoutParams(0, -2, 1f));
        vol.addView(volumeStep("+", "up"));
        volValue = text(14, R.color.text2, false);
        volValue.setMinWidth(dp(42));
        volValue.setGravity(Gravity.END);
        vol.addView(volValue);
        col.addView(vol);

        // the computer's sound on this phone
        soundSection = new LinearLayout(this);
        soundSection.setOrientation(LinearLayout.VERTICAL);
        soundSection.addView(section("Sound on this phone"));
        LinearLayout soundCard = card();
        Ui.Row sound = new Ui.Row(this, R.drawable.ic_volume, Ui.Hue.GREEN, "Listen here", SOUND_HINT);
        soundTitle = sound.title;
        soundText = sound.sub;
        sound.view.setOnClickListener(v -> {
            if (SoundService.running()) SoundService.stop(this);
            else SoundService.start(this);
            handler.postDelayed(this::paintSound, 150);
        });
        soundCard.addView(sound.view);
        soundSection.addView(soundCard);
        soundSection.setVisibility(View.GONE);
        col.addView(soundSection);
        paintSound();

        // brightness
        LinearLayout bwrap = new LinearLayout(this);
        bwrap.setOrientation(LinearLayout.VERTICAL);
        bwrap.addView(section("Screen brightness"));
        LinearLayout bright = card();
        bright.setOrientation(LinearLayout.HORIZONTAL);
        bright.setGravity(Gravity.CENTER_VERTICAL);
        bright.setPadding(dp(14), dp(10), dp(16), dp(10));
        ImageView brightIcon = Ui.hueIcon(this, R.drawable.ic_sliders, Ui.Hue.AMBER, 36);
        ((LinearLayout.LayoutParams) brightIcon.getLayoutParams()).setMarginEnd(dp(4));
        bright.addView(brightIcon);
        brightBar = new SeekBar(this);
        brightBar.setMax(99);
        brightBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                if (!user) return;
                brightValue.setText((p + 1) + "%");
                long now = System.currentTimeMillis();
                if (now - lastBrightSent > 150) {
                    lastBrightSent = now;
                    rc.command("brightness", "set", "value", p + 1);
                }
            }
            @Override public void onStartTrackingTouch(SeekBar s) { brightTouching = true; }
            @Override public void onStopTrackingTouch(SeekBar s) {
                brightTouching = false;
                rc.command("brightness", "set", "value", s.getProgress() + 1);
            }
        });
        bright.addView(brightBar, new LinearLayout.LayoutParams(0, -2, 1f));
        brightValue = text(14, R.color.text2, false);
        brightValue.setMinWidth(dp(42));
        brightValue.setGravity(Gravity.END);
        bright.addView(brightValue);
        bwrap.addView(bright);
        brightCard = bwrap;
        col.addView(bwrap);
        col.addView(footer("Media buttons control whichever app is playing on the computer: the browser, Spotify, VLC…"));
        return (View) col.getParent();
    }

    private TextView volumeStep(String label, String action) {
        TextView t = text(20, R.color.on_tonal, true);
        t.setText(label);
        t.setGravity(Gravity.CENTER);
        t.setBackground(Ui.ripple(this, Ui.circle(color(R.color.card_alt))));
        t.setContentDescription("up".equals(action) ? "Volume up" : "Volume down");
        t.setOnClickListener(v -> rc.command("volume", action));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(40), dp(40));
        lp.setMargins(dp(4), 0, dp(4), 0);
        t.setLayoutParams(lp);
        return t;
    }

    private TextView seekButton(String label, int seconds) {
        TextView t = text(13.5f, R.color.on_tonal, true);
        t.setText(label);
        t.setGravity(Gravity.CENTER);
        t.setBackground(Ui.ripple(this, Ui.circle(color(R.color.card_alt))));
        t.setOnClickListener(v -> rc.command("media", "seek", "seconds", seconds));
        t.setLayoutParams(new LinearLayout.LayoutParams(dp(52), dp(52)));
        return t;
    }

    private ImageButton iconButton(int icon, String label, boolean primary, View.OnClickListener l) {
        ImageButton b = new ImageButton(this);
        b.setImageResource(icon);
        b.setContentDescription(label);
        b.setImageTintList(ColorStateList.valueOf(color(primary ? R.color.on_accent : R.color.on_tonal)));
        b.setBackground(Ui.ripple(this, Ui.circle(color(primary ? R.color.accent : R.color.tonal))));
        if (primary) b.setElevation(dp(4));
        b.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
        b.setPadding(dp(14), dp(14), dp(14), dp(14));
        int size = primary ? 64 : 52;
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(size), dp(size));
        lp.setMargins(dp(4), 0, dp(4), 0);
        b.setLayoutParams(lp);
        b.setOnClickListener(l);
        return b;
    }

    // ------------------------------------------------------------ slides --

    private View buildSlides() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(16), 0, dp(16), dp(12));
        TextView next = bigButton("Next  ›", true, v -> rc.key("Page_Down"));
        next.setTextSize(28);
        page.addView(next, new LinearLayout.LayoutParams(-1, 0, 1f));
        TextView prev = bigButton("‹  Previous", false, v -> rc.key("Page_Up"));
        prev.setTextSize(20);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(-1, dp(84));
        plp.topMargin = dp(10);
        page.addView(prev, plp);

        motionPointerButton = bigButton("Motion pointer: Off", false, v -> toggleMotionPointer());
        motionPointerButton.setTextSize(15);
        motionPointerButton.setContentDescription("Motion pointer off. Tap to start.");
        LinearLayout.LayoutParams pointerLp = new LinearLayout.LayoutParams(-1, dp(48));
        pointerLp.topMargin = dp(10);
        page.addView(motionPointerButton, pointerLp);

        TextView sensitivityLabel = text(13, R.color.text2, true);
        sensitivityLabel.setText("Pointer sensitivity");
        LinearLayout.LayoutParams sensitivityLabelLp = new LinearLayout.LayoutParams(-1, -2);
        sensitivityLabelLp.topMargin = dp(10);
        page.addView(sensitivityLabel, sensitivityLabelLp);
        LinearLayout sensitivityRow = new LinearLayout(this);
        sensitivityRow.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < MOTION_SENSITIVITY_LABELS.length; i++) {
            final int sensitivity = i;
            TextView button = keyButton(MOTION_SENSITIVITY_LABELS[i], false);
            button.setGravity(Gravity.CENTER);
            button.setMinWidth(0);
            button.setOnClickListener(v -> setMotionPointerSensitivity(sensitivity));
            motionSensitivityButtons[i] = button;
            LinearLayout.LayoutParams sensitivityButtonLp = new LinearLayout.LayoutParams(0, dp(40), 1f);
            if (i > 0) sensitivityButtonLp.setMarginStart(dp(8));
            sensitivityRow.addView(button, sensitivityButtonLp);
        }
        LinearLayout.LayoutParams sensitivityRowLp = new LinearLayout.LayoutParams(-1, -2);
        sensitivityRowLp.topMargin = dp(6);
        page.addView(sensitivityRow, sensitivityRowLp);
        paintMotionSensitivityButtons();

        String[][] actions = {{"Start", "F5", ""}, {"From here", "F5", "Shift"}, {"Black", "b", ""}, {"End", "Escape", ""}};
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < actions.length; i++) {
            String[] a = actions[i];
            TextView t = bigButton(a[0], false, v -> {
                if (a[2].isEmpty()) rc.key(a[1]);
                else rc.key(a[1], a[2]);
            });
            t.setTextSize(14);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(52), 1f);
            if (i > 0) lp.setMarginStart(dp(8));
            row.addView(t, lp);
        }
        LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(-1, -2);
        rlp.topMargin = dp(10);
        page.addView(row, rlp);
        TextView help = text(12.5f, R.color.text2, false);
        help.setText("Turn on Motion pointer, then tilt your phone to move the computer pointer. Tap again to stop. "
                + "Choose Low, Medium, or High sensitivity above. "
                + "The volume buttons change slides too while you're here. "
                + system.slidesHelp() + " Black hides the slide; press it again to bring it back.");
        help.setPadding(dp(4), dp(10), dp(4), 0);
        page.addView(help);
        return page;
    }

    // ------------------------------------------------------------- power --

    private View buildPower() {
        LinearLayout col = scrollPage();
        LinearLayout info = card();
        info.setBackgroundResource(R.drawable.hero_card);
        info.setOrientation(LinearLayout.HORIZONTAL);
        info.setGravity(Gravity.CENTER_VERTICAL);
        info.setPadding(dp(18), dp(18), dp(18), dp(18));
        ImageView pcIcon = Ui.hueIcon(this, R.drawable.ic_laptop, Ui.Hue.BLUE, 52);
        ((LinearLayout.LayoutParams) pcIcon.getLayoutParams()).setMarginEnd(dp(14));
        info.addView(pcIcon);
        LinearLayout infoText = new LinearLayout(this);
        infoText.setOrientation(LinearLayout.VERTICAL);
        TextView name = Ui.bold(this, 19, R.color.text);
        name.setText(Prefs.deviceName(this));
        infoText.addView(name);
        battery = text(14, R.color.text2, false);
        infoText.addView(battery);
        info.addView(infoText, new LinearLayout.LayoutParams(0, -2, 1f));
        col.addView(info);

        LinearLayout powerSection = new LinearLayout(this);
        powerSection.setOrientation(LinearLayout.VERTICAL);
        powerSection.addView(section("Power"));

        LinearLayout power = card();
        screenRow = powerRow(power, "Screen off", "Only the display: music and downloads carry on", "screen_toggle", null);
        lockRow = powerRow(power, "Lock", "Locks the screen", "lock_toggle", null);
        powerRow(power, "Sleep", "Suspends the computer", "suspend", "Put the computer to sleep?");
        powerRow(power, "Restart", "Unsaved work in open apps may be lost", "reboot", "Restart the computer?");
        switchFrom = power.getChildCount();
        switchRow = powerRow(power, "Restart in the other system", "Unsaved work in open apps may be lost", "switch_system", null);
        switchTo = power.getChildCount();
        powerRow(power, "Shut down", "Unsaved work in open apps may be lost", "poweroff", "Shut the computer down?");
        powerRow(power, "Sign out", "Closes all your apps", "logout", "Sign out of the computer?");
        powerSection.addView(power);
        col.addView(powerSection);
        computerPowerControls = powerSection;

        LinearLayout linkSection = new LinearLayout(this);
        linkSection.setOrientation(LinearLayout.VERTICAL);
        linkSection.addView(section("Open URL on computer"));
        LinearLayout linkCard = card();
        powerRow(linkCard, "Open a link", "Enter an http or https link to open on this computer",
                "open-url", null);
        linkSection.addView(linkCard);
        col.addView(linkSection);
        computerLinkControl = linkSection;

        commandList = card();
        customCommandsSection = new LinearLayout(this);
        ((LinearLayout) customCommandsSection).setOrientation(LinearLayout.VERTICAL);
        ((LinearLayout) customCommandsSection).addView(section("Your commands"));
        ((LinearLayout) customCommandsSection).addView(commandList);
        ((LinearLayout) customCommandsSection).addView(footer(
                "Add your own on the computer in " + system.commandsFile() + ", as a list of "
                        + "{\"name\": …, \"command\": …}. For anything else, use the Terminal tab."));
        col.addView(customCommandsSection);
        updatePowerFeatures();
        paintSwitch(null);
        renderCommands(new ArrayList<>());
        return (View) col.getParent();
    }

    // ---------------------------------------------------------- terminal --

    private TextView termText;
    private ScrollView termScroll;
    private EditText termInput;
    private TextView termStart;
    private final List<String> termHistory = new ArrayList<>();
    private int termHistoryAt;

    private View buildTerminal() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(16), 0, dp(16), dp(10));

        termScroll = new ScrollView(this);
        termScroll.setBackground(round(color(R.color.term_bg), 14));
        termScroll.setPadding(dp(14), dp(12), dp(14), dp(12));
        termScroll.setClipToPadding(false);
        termText = new TextView(this);
        termText.setTypeface(Typeface.MONOSPACE);
        termText.setTextSize(12.5f);
        termText.setTextColor(color(R.color.term_text));
        termText.setTextIsSelectable(true);
        termScroll.addView(termText, new ViewGroup.LayoutParams(-1, -2));
        page.addView(termScroll, new LinearLayout.LayoutParams(-1, 0, 1f));

        LinearLayout keyRow = new LinearLayout(this);
        keyRow.setPadding(0, dp(10), 0, 0);
        keyRow.setBaselineAligned(false);
        String[][] keysRow = {{"Ctrl-C", "\u0003"}, {"Ctrl-D", "\u0004"}, {"↑", "up"}, {"↓", "down"},
                {"Clear", "clear"}};
        for (String[] k : keysRow) {
            if (k[0].equals("Ctrl-D") && !system.hasCtrlD()) continue;
            TextView b = smallButton(k[0], v -> termKey(k[1]));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(36), 1f);
            lp.setMarginEnd(dp(6));
            keyRow.addView(b, lp);
        }
        page.addView(keyRow);

        LinearLayout inputRow = new LinearLayout(this);
        inputRow.setPadding(0, dp(8), 0, 0);
        inputRow.setGravity(Gravity.CENTER_VERTICAL);
        termInput = new EditText(this);
        termInput.setTypeface(Typeface.MONOSPACE);
        termInput.setTextSize(14);
        termInput.setTextColor(color(R.color.text));
        termInput.setHintTextColor(color(R.color.text2));
        termInput.setBackgroundResource(R.drawable.field_bg);
        termInput.setPadding(dp(16), dp(11), dp(16), dp(11));
        termInput.setSingleLine(true);
        termInput.setHint("Type a command");
        termInput.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEND);
        termInput.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        termInput.setOnEditorActionListener((v, actionId, event) -> {
            termSend();
            return true;
        });
        inputRow.addView(termInput, new LinearLayout.LayoutParams(0, -2, 1f));
        termStart = smallButton("Run", v -> termSend());
        Ui.stylePill(termStart, Ui.Pill.PRIMARY);
        LinearLayout.LayoutParams runLp = new LinearLayout.LayoutParams(-2, dp(44));
        runLp.setMarginStart(dp(8));
        termStart.setMinWidth(dp(72));
        inputRow.addView(termStart, runLp);
        page.addView(inputRow);
        return page;
    }

    /** Open the shell on the computer (or pick the open one up again: it replays its recent output). */
    private void startTerminal() {
        if (termText == null) return;
        termText.post(() -> {
            float charWidth = termText.getPaint().measureText("M");
            int width = termScroll.getWidth() - termScroll.getPaddingLeft() - termScroll.getPaddingRight();
            int cols = charWidth > 0 && width > 0 ? (int) (width / charWidth) : 50;
            int rows = Math.max(10, (int) (termScroll.getHeight() / Math.max(1f, termText.getLineHeight())));
            if (!rc.connected()) {
                toast("Not connected to " + Prefs.deviceName(this));
                return;
            }
            Terminal.get(this).open(Math.max(20, cols), rows);
        });
    }

    private void termSend() {
        Terminal t = Terminal.get(this);
        if (!t.isOpen()) {
            startTerminal();
            return;
        }
        String line = termInput.getText().toString();
        boolean secret = isPasswordPrompt();
        if (!line.isEmpty() && !secret) {
            termHistory.remove(line);
            termHistory.add(line);
            if (termHistory.size() > 100) termHistory.remove(0);
        }
        termHistoryAt = termHistory.size();
        t.input(line + "\n");
        termInput.setText("");
    }

    private void termKey(String key) {
        switch (key) {
            case "up":
                if (termHistoryAt > 0) termHistoryAt--;
                if (termHistoryAt < termHistory.size()) termInput.setText(termHistory.get(termHistoryAt));
                termInput.setSelection(termInput.length());
                break;
            case "down":
                if (termHistoryAt < termHistory.size()) termHistoryAt++;
                termInput.setText(termHistoryAt < termHistory.size() ? termHistory.get(termHistoryAt) : "");
                termInput.setSelection(termInput.length());
                break;
            case "clear":
                Terminal.get(this).clear();
                break;
            default:  // Ctrl-C / Ctrl-D
                if (!Terminal.get(this).isOpen()) {
                    startTerminal();
                    return;
                }
                Terminal.get(this).input(key);
        }
    }

    /** sudo and friends ask "[sudo] password for …:" — hide what's typed then. */
    private boolean isPasswordPrompt() {
        String last = Terminal.get(this).lastLine().trim().toLowerCase(java.util.Locale.ROOT);
        return (last.contains("password") || last.contains("passphrase")) && last.endsWith(":");
    }

    private void renderTerminal() {
        if (termText == null) return;
        Terminal t = Terminal.get(this);
        String shown = t.text();
        termText.setText(shown.isEmpty() ? (t.isOpen() ? "" : system.terminal() + " on " + Prefs.deviceName(this)
                + ". Type a command and tap Run.\n") : shown);
        termStart.setText(t.isOpen() ? "Run" : "Start");
        boolean secret = isPasswordPrompt();
        int type = android.text.InputType.TYPE_CLASS_TEXT | (secret
                ? android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD
                : android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        if (termInput.getInputType() != type) {
            termInput.setInputType(type);
            termInput.setTypeface(Typeface.MONOSPACE);
            termInput.setHint(secret ? "Password (not shown)" : "Type a command");
        }
        termScroll.post(() -> termScroll.scrollTo(0, termText.getBottom()));
    }

    private void updatePowerFeatures() {
        if (computerPowerControls != null) {
            computerPowerControls.setVisibility(Prefs.remotePower(this) ? View.VISIBLE : View.GONE);
        }
        if (computerLinkControl != null) {
            computerLinkControl.setVisibility(Prefs.remoteURL(this) ? View.VISIBLE : View.GONE);
        }
        if (customCommandsSection != null) {
            customCommandsSection.setVisibility(Prefs.remoteCommands(this) ? View.VISIBLE : View.GONE);
        }
    }

    private static final String SOUND_HINT = "Plays the computer's sound on this phone or its headphones, on the same Wi-Fi";
    private LinearLayout soundSection;
    private TextView soundTitle, soundText;
    /** The row for a computer with two systems, and its place in the power card (with its line). */
    private TextView[] switchRow;
    private int switchFrom, switchTo;

    private void paintSound() {
        if (soundTitle == null) return;
        boolean on = SoundService.running();
        soundTitle.setText(on ? "Stop listening" : "Listen here");
        soundText.setText(on ? SoundService.state() : SOUND_HINT);
        if (on) soundSection.setVisibility(View.VISIBLE);
    }

    /** "Restart in Windows", only on a computer that has it too. */
    private void paintSwitch(JSONObject other) {
        LinearLayout card = (LinearLayout) switchRow[0].getParent().getParent().getParent();
        for (int i = switchFrom; i < switchTo; i++) card.getChildAt(i).setVisibility(other == null ? View.GONE : View.VISIBLE);
        if (other == null) return;
        String to = other.optString("to", "the other system");
        boolean ready = other.optBoolean("ready");
        switchRow[0].setText("Restart in " + to);
        switchRow[1].setText(ready ? "Unsaved work in open apps may be lost" : "Set it up once on the computer: PhoneLink › Remote PC");
        ((View) switchRow[0].getParent().getParent()).setOnClickListener(v -> {
            if (!ready) {
                toast("Set it up once on the computer: PhoneLink › Remote PC");
                return;
            }
            new AlertDialog.Builder(this)
                    .setTitle("Restart the computer in " + to + "?")
                    .setMessage("Unsaved work in open apps may be lost. PhoneLink connects again when " + to
                            + " has started and you have signed in there.")
                    .setPositiveButton("Restart", (d, w) -> sendPower("switch_system", "Restart in " + to))
                    .setNegativeButton("Cancel", null)
                    .show();
        });
    }

    /** Returns the row's title and subtitle, for rows whose text follows the computer's state. */
    private TextView[] powerRow(LinearLayout group, String title, String sub, String action, String confirm) {
        if (group.getChildCount() > 0) group.addView(divider(68));
        Ui.Row look = new Ui.Row(this, powerIcon(action), powerHue(action), title, sub);
        LinearLayout row = look.view;
        TextView t = look.title;
        if (action.equals("poweroff") || action.equals("reboot")) t.setTextColor(color(R.color.bad));
        TextView s = look.sub;
        row.setOnClickListener(v -> {
            if (confirm == null) {
                sendPower(action, t.getText().toString());
                return;
            }
            new AlertDialog.Builder(this)
                    .setTitle(confirm)
                    .setMessage(sub + ".")
                    .setPositiveButton(title, (d, w) -> sendPower(action, title))
                    .setNegativeButton("Cancel", null)
                    .show();
        });
        group.addView(row);
        return new TextView[]{t, s};
    }

    private static int powerIcon(String action) {
        switch (action) {
            case "screen_toggle": return R.drawable.ic_desktop;
            case "lock_toggle": return R.drawable.ic_lock;
            case "suspend": return R.drawable.ic_moon;
            case "reboot": return R.drawable.ic_refresh;
            case "switch_system": return R.drawable.ic_swap;
            case "poweroff": return R.drawable.ic_power;
            case "logout": return R.drawable.ic_logout;
            case "open-url": return R.drawable.ic_link;
            default: return R.drawable.ic_code;
        }
    }

    private static Ui.Hue powerHue(String action) {
        switch (action) {
            case "screen_toggle": return Ui.Hue.CYAN;
            case "lock_toggle": return Ui.Hue.GREEN;
            case "suspend": return Ui.Hue.INDIGO;
            case "reboot": return Ui.Hue.ORANGE;
            case "switch_system": return Ui.Hue.TEAL;
            case "poweroff": return Ui.Hue.RED;
            case "logout": return Ui.Hue.PURPLE;
            case "open-url": return Ui.Hue.BLUE;
            default: return Ui.Hue.TEAL;
        }
    }

    private void sendPower(String action, String title) {
        if (!rc.connected()) {
            toast("Not connected to " + Prefs.deviceName(this));
            return;
        }
        if ("open-url".equals(action)) {
            showUrlDialog();
        } else if ("lock_toggle".equals(action)) {
            if (Boolean.TRUE.equals(pcLocked)) toast("It is locked already. Unlock it at the computer");
            else {
                rc.command("power", "lock");
                toast("Lock…");
            }
        } else {
            rc.command("power", action);
            toast(title + "…");
        }
    }

    /** Show a dialog asking the user for a URL, then send open-url command. */
    private void showUrlDialog() {
        final EditText input = new EditText(this);
        input.setHint("https://example.com");
        input.setSelectAllOnFocus(true);
        new AlertDialog.Builder(this)
                .setTitle("Open URL on computer")
                .setMessage("Enter the URL to open on the computer:")
                .setView(input)
                .setPositiveButton("Open", (d, w) -> {
                    String url = input.getText().toString().trim();
                    if (!url.isEmpty()) {
                        if (!Prefs.remoteURL(this)) {
                            toast("Enable “Open links on computer” in the phone app first");
                            return;
                        }
                        rc.command("power", "open-url", "value", url);
                        toast("Opening " + url);
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void renderCommands(List<String> cmds) {
        String key = TextUtils.join("\n", cmds);
        if (key.equals(shownCommands) && commandList.getChildCount() > 0) return;
        shownCommands = key;
        commandList.removeAllViews();
        if (cmds.isEmpty()) {
            TextView empty = text(14, R.color.text2, false);
            empty.setText(rc.status() == null ? "Connect to see them" : "None yet");
            empty.setPadding(dp(18), dp(16), dp(18), dp(16));
            commandList.addView(empty);
            return;
        }
        for (int i = 0; i < cmds.size(); i++) {
            if (i > 0) commandList.addView(divider(68));
            String n = cmds.get(i);
            int index = i;
            LinearLayout t = new Ui.Row(this, R.drawable.ic_code, Ui.Hue.TEAL, n, null).view;
            t.setOnClickListener(v -> {
                rc.runCommand(index, n);
                toast("Running “" + n + "”");
            });
            commandList.addView(t);
        }
    }

    // ----------------------------------------------------------- refresh --

    private void refresh() {
        if (system != Prefs.systemOrGuess(this)) {      // it said what it runs, or runs its other system now
            recreate();
            return;
        }
        boolean connected = rc.connected();
        long now = System.currentTimeMillis();
        if (connected && now - lastStatusAsk > 3000) {
            lastStatusAsk = now;
            rc.requestStatus();
        }
        JSONObject s = rc.status();
        String sub;
        if (!connected) {
            String why = RemoteLink.get(this).error();
            sub = why != null ? "Not connected. " + why : "Not connected. Is PhoneLink running on "
                    + Prefs.deviceName(this) + "?";
        } else {
            RemoteLink other = RemoteLink.get(this);
            sub = "Connected over " + (other.active() ? other.route() : "Bluetooth") + " · " + system.shortName();
            JSONObject bat = s == null ? null : s.optJSONObject("battery");
            if (bat != null) sub += " · battery " + bat.optInt("percent") + "%" + (bat.optBoolean("charging") ? " ⚡" : "");
            // Said by computers whose desktop lets no other program move the pointer (anything but GNOME)
            if (s != null && !s.has("control") && s.has("volume") && system == ComputerSystem.GLEAMOS) {
                sub += "\nUpdate PhoneLink on the computer: control of GleamOS needs 1.3.1 or newer";
            } else if (s != null && !s.optBoolean("control", true)) {
                sub += "\nPointer, keyboard and screen don't work with this computer's desktop";
            }
        }
        subtitle.setText(sub);
        subtitle.setTextColor(color(connected ? R.color.text2 : R.color.warn));
        paintMods();
        paintSound();
        if (tab == SCREEN) screen.setStats(stream.stats());
        if (s != null && rc.statusVersion() != shownStatus) {
            shownStatus = rc.statusVersion();
            renderStatus(s);
            // What the computer says about the last command: waiting for a Yes there, or why it failed.
            String note = s.optString("error", s.optString("notice", ""));
            if (!note.isEmpty()) Toast.makeText(this, note, Toast.LENGTH_LONG).show();
        }
    }

    private void renderStatus(JSONObject s) {
        // A failed command's reply can come without the list: keep the one we have
        if (touchpadPad != null && s.has("gestures")) touchpadPad.setGestures(rc.gestures());
        JSONObject p = s.optJSONObject("player");
        if (p != null) {
            npApp.setText(p.optString("app"));
            npTitle.setText(p.optString("title").isEmpty() ? "Nothing playing" : p.optString("title"));
            npArtist.setText(p.optString("artist"));
            npArtist.setVisibility(p.optString("artist").isEmpty() ? View.GONE : View.VISIBLE);
            playBtn.setImageResource(p.optBoolean("playing") ? R.drawable.ic_pause : R.drawable.ic_play);
        } else {
            npApp.setText("");
            npTitle.setText("Nothing playing");
            npArtist.setVisibility(View.GONE);
            playBtn.setImageResource(R.drawable.ic_play);
        }
        if (!s.isNull("volume")) {
            int v = (int) Math.round(s.optDouble("volume", 0) * 100);
            if (!volTouching) {
                volBar.setProgress(v);
                volValue.setText(v + "%");
            }
            boolean muted = s.optBoolean("muted");
            muteBtn.setImageResource(muted ? R.drawable.ic_volume_off : R.drawable.ic_volume);
            muteBtn.setContentDescription(muted ? "Unmute" : "Mute");
        }
        if (s.isNull("brightness")) {
            brightCard.setVisibility(View.GONE);
        } else {
            brightCard.setVisibility(View.VISIBLE);
            int b = s.optInt("brightness");
            if (!brightTouching) {
                brightBar.setProgress(Math.max(0, b - 1));
                brightValue.setText(b + "%");
            }
        }
        // Not every desktop lets a program turn the display off
        ((View) screenRow[0].getParent().getParent()).setVisibility(
                s.has("display_on") && s.isNull("display_on") ? View.GONE : View.VISIBLE);
        if (!s.isNull("display_on")) {
            boolean on = s.optBoolean("display_on");
            screenRow[0].setText(on ? "Screen off" : "Screen on");
            screenRow[1].setText(on ? "Only the display: music and downloads carry on"
                    : "The display is off. Tap to turn it back on (a touch on the touchpad does too)");
        }
        if (!s.isNull("locked") && s.has("locked")) {
            pcLocked = s.optBoolean("locked");
            lockRow[0].setText(pcLocked ? "Locked" : "Lock");
            lockRow[1].setText(pcLocked ? "Unlock it at the computer" : "Locks the screen");
        }
        if (s.has("volume")) {      // a whole status, not a failed command's reply
            soundSection.setVisibility(s.optBoolean("sound") || SoundService.running() ? View.VISIBLE : View.GONE);
            paintSwitch(s.optJSONObject("switch"));
        }
        JSONObject bat = s.optJSONObject("battery");
        battery.setText(bat == null ? "Plugged in"
                : bat.optInt("percent") + "% · " + (bat.optBoolean("charging") ? "charging" : "on battery"));
        renderCommands(rc.commands());
    }

    // ----------------------------------------------------------- helpers --

    private SharedPreferences prefs() {
        return getSharedPreferences("notify_bridge", MODE_PRIVATE);
    }

    /** A scrolling page; returns the column to fill (its parent is the page). */
    private LinearLayout scrollPage() {
        ScrollView sv = new ScrollView(this);
        sv.setClipToPadding(false);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(16), 0, dp(16), dp(24));
        sv.addView(col, new ViewGroup.LayoutParams(-1, -2));
        return col;
    }

    private LinearLayout card() {
        return Ui.card(this);
    }

    private TextView section(String label) {
        return Ui.section(this, label);
    }

    private TextView footer(String label) {
        return Ui.footer(this, label);
    }

    private View divider(int startDp) {
        return Ui.divider(this, startDp);
    }

    private TextView bigButton(String label, boolean primary, View.OnClickListener l) {
        TextView t = text(16, primary ? R.color.on_accent : R.color.text, true);
        t.setText(label);
        t.setGravity(Gravity.CENTER);
        android.graphics.drawable.RippleDrawable ripple = new android.graphics.drawable.RippleDrawable(
                ColorStateList.valueOf(color(R.color.pressed)),
                round(color(primary ? R.color.accent : R.color.card), 14), null);
        t.setBackground(ripple);
        t.setClickable(true);
        t.setOnClickListener(v -> {
            v.performHapticFeedback(android.view.HapticFeedbackConstants.VIRTUAL_KEY);
            l.onClick(v);
        });
        return t;
    }

    private TextView smallButton(String label, View.OnClickListener l) {
        TextView t = text(14, R.color.on_tonal, true);
        t.setText(label);
        Ui.stylePill(t, Ui.Pill.TONAL);
        t.setPadding(dp(10), 0, dp(10), 0);
        // five keys share a row: shrink a long label rather than wrap it
        t.setSingleLine(true);
        t.setAutoSizeTextTypeUniformWithConfiguration(10, 14, 1, android.util.TypedValue.COMPLEX_UNIT_SP);
        t.setClickable(true);
        t.setOnClickListener(l);
        t.setLayoutParams(new LinearLayout.LayoutParams(-2, dp(36)));
        return t;
    }

    private TextView text(float sp, int colorRes, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(sp);
        t.setTextColor(color(colorRes));
        if (bold) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    private GradientDrawable round(int color, float radiusDp) {
        return Ui.round(this, color, radiusDp);
    }

    private int color(int res) {
        return getColor(res);
    }

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void toast(String m) {
        Toast.makeText(this, m, Toast.LENGTH_SHORT).show();
    }
}
