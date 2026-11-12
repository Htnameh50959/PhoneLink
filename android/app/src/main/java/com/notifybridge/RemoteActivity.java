package com.notifybridge;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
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
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * Control the computer from the phone: touchpad and keyboard, its screen live,
 * media with volume, sound delay and brightness, a slide clicker, and power.
 */
public class RemoteActivity extends Activity {

    private static final String[] TABS = {"Touchpad", "Screen", "Media", "Slides", "Power"};
    private static final int TOUCHPAD = 0, SCREEN = 1, MEDIA = 2, SLIDES = 3, POWER = 4;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private RemoteControl rc;
    private ScreenStream stream;
    private boolean resumed, fullScreen;
    private int tab;
    private long lastStatusAsk;
    private int shownStatus = -1;

    private LinearLayout root, header, tabBar;
    private TextView subtitle;
    private final TextView[] tabViews = new TextView[TABS.length];
    private final View[] pages = new View[TABS.length];
    private final List<TextView> modKeys = new ArrayList<>();
    private KeySink keys;
    private ScreenView screen;
    private View screenControls;
    private LinearLayout fullBar;
    private boolean landscape;
    private final List<TextView> qualityChips = new ArrayList<>();

    // media page
    private TextView npApp, npTitle, npArtist, volValue, delayValue, delayHint, brightValue;
    private ImageButton playBtn, muteBtn;
    private SeekBar volBar, brightBar, delayBar;
    private static final int MAX_DELAY_MS = 15000;
    private boolean delayTouching;
    private View brightCard, delayCard;
    private boolean volTouching, brightTouching;
    private long lastVolSent, lastBrightSent;

    // power page
    private TextView battery;
    private TextView[] screenRow;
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
        rc = RemoteControl.get(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= 30) getWindow().setDecorFitsSystemWindows(false);

        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(color(R.color.bg));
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
        rc.requestStatus();
        lastStatusAsk = System.currentTimeMillis();
        updateStream();
        handler.post(tick);
    }

    @Override
    protected void onPause() {
        super.onPause();
        resumed = false;
        handler.removeCallbacks(tick);
        updateStream();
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
        header.setPadding(dp(4), dp(6), dp(16), dp(6));
        ImageButton back = new ImageButton(this);
        back.setImageResource(R.drawable.ic_back);
        back.setImageTintList(ColorStateList.valueOf(color(R.color.text)));
        back.setBackgroundResource(R.drawable.row_bg);
        back.setContentDescription("Back");
        back.setOnClickListener(v -> finish());
        header.addView(back, new LinearLayout.LayoutParams(dp(48), dp(48)));
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(4), 0, 0, 0);
        TextView title = text(20, R.color.text, true);
        title.setText("Control " + Prefs.deviceName(this));
        title.setSingleLine(true);
        title.setEllipsize(TextUtils.TruncateAt.END);
        col.addView(title);
        subtitle = text(13, R.color.text2, false);
        subtitle.setSingleLine(true);
        subtitle.setEllipsize(TextUtils.TruncateAt.END);
        col.addView(subtitle);
        header.addView(col, new LinearLayout.LayoutParams(0, -2, 1f));
        root.addView(header);
    }

    private void buildTabs() {
        tabBar = new LinearLayout(this);
        tabBar.setOrientation(LinearLayout.HORIZONTAL);
        tabBar.setPadding(dp(3), dp(3), dp(3), dp(3));
        tabBar.setBackground(round(color(R.color.tonal), 12));
        for (int i = 0; i < TABS.length; i++) {
            TextView t = text(13.5f, R.color.text, false);
            t.setText(TABS[i]);
            t.setGravity(Gravity.CENTER);
            t.setSingleLine(true);
            int index = i;
            t.setOnClickListener(v -> select(index));
            tabViews[i] = t;
            tabBar.addView(t, new LinearLayout.LayoutParams(0, dp(34), 1f));
        }
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(dp(16), dp(2), dp(16), dp(10));
        root.addView(tabBar, lp);
    }

    private void select(int i) {
        tab = i;
        prefs().edit().putInt("remote_tab", i).apply();
        for (int k = 0; k < TABS.length; k++) {
            boolean on = k == i;
            pages[k].setVisibility(on ? View.VISIBLE : View.GONE);
            tabViews[k].setBackground(on ? round(color(R.color.card), 10) : null);
            tabViews[k].setTypeface(on ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
            tabViews[k].setTextColor(color(on ? R.color.text : R.color.text2));
        }
        if (i != TOUCHPAD && i != SCREEN) keys.hide();
        if (i == MEDIA || i == POWER) rc.requestStatus();
        updateStream();
    }

    private void updateStream() {
        if (stream == null) return;
        if (resumed && tab == SCREEN) {
            stream.start(quality());
        } else {
            stream.stop();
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
        TextView t = text(18, R.color.on_accent, true);
        t.setText(label);
        t.setTextColor(0xFFFFFFFF);
        t.setGravity(Gravity.CENTER);
        t.setContentDescription(description);
        GradientDrawable bg = new GradientDrawable();
        bg.setShape(GradientDrawable.OVAL);
        bg.setColor(0x99000000);
        t.setBackground(bg);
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
        page.addView(pad, new LinearLayout.LayoutParams(-1, 0, 1f));

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        String[][] b = {{"Left", "left"}, {"Middle", "middle"}, {"Right", "right"}};
        for (int i = 0; i < b.length; i++) {
            String which = b[i][1];
            TextView t = bigButton(b[i][0], false, v -> rc.button(which, "click"));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(50), i == 1 ? 0.7f : 1f);
            if (i > 0) lp.setMarginStart(dp(8));
            buttons.addView(t, lp);
        }
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(-1, -2);
        blp.topMargin = dp(8);
        page.addView(buttons, blp);
        page.addView(keyBar(), keyBarParams());
        return page;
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
        for (String mod : new String[]{"Control", "Alt", "Shift", "Super"}) {
            TextView t = keyButton(mod.equals("Control") ? "Ctrl" : mod, false);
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
        t.setMinWidth(dp(46));
        t.setPadding(dp(12), 0, dp(12), 0);
        t.setBackground(round(color(accent ? R.color.accent : R.color.card), 10));
        t.setClickable(true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, dp(42));
        lp.setMarginEnd(dp(6));
        t.setLayoutParams(lp);
        return t;
    }

    private void paintMods() {
        for (TextView t : modKeys) {
            boolean on = rc.isSticky((String) t.getTag());
            t.setBackground(round(color(on ? R.color.accent : R.color.card), 10));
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
        fullBar.addView(floatingButton("⌨", "Keyboard", v -> keys.show()));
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
        for (ScreenStream.Quality q : ScreenStream.Quality.values()) {
            TextView chip = keyButton(q.label, false);
            chip.setTag(q);
            chip.setOnClickListener(v -> {
                prefs().edit().putString("screen_quality", q.name()).apply();
                stream.setQuality(q);
                paintQuality();
            });
            qualityChips.add(chip);
            row.addView(chip);
        }
        View gap = new View(this);
        row.addView(gap, new LinearLayout.LayoutParams(0, 1, 1f));
        TextView fit = keyButton("Fit", false);
        fit.setOnClickListener(v -> screen.resetZoom());
        row.addView(fit);
        TextView full = keyButton("⛶ Full", false);
        full.setContentDescription("Full screen, sideways");
        full.setOnClickListener(v -> setFullScreen(true));
        row.addView(full);
        controls.addView(row);
        TextView help = text(12.5f, R.color.text2, false);
        help.setText("Tap to click · two-finger tap: right-click · long-press to drag · two fingers scroll, pinch to zoom. "
                + "Fast keeps the delay lowest, Sharp shows more detail.");
        help.setPadding(dp(4), dp(6), dp(4), 0);
        controls.addView(help);
        controls.addView(keyBar(), keyBarParams());
        screenControls = controls;
        page.addView(controls);
        paintQuality();
        return page;
    }

    private ScreenStream.Quality quality() {
        try {
            return ScreenStream.Quality.valueOf(prefs().getString("screen_quality", "BALANCED"));
        } catch (IllegalArgumentException e) {
            return ScreenStream.Quality.BALANCED;
        }
    }

    private void paintQuality() {
        ScreenStream.Quality q = quality();
        for (TextView t : qualityChips) {
            boolean on = t.getTag() == q;
            t.setBackground(round(color(on ? R.color.accent : R.color.card), 10));
            t.setTextColor(color(on ? R.color.on_accent : R.color.text));
        }
    }

    // ------------------------------------------------------------- media --

    private View buildMedia() {
        LinearLayout col = scrollPage();

        // now playing
        LinearLayout np = card();
        np.setPadding(dp(18), dp(16), dp(18), dp(18));
        npApp = text(12.5f, R.color.text2, false);
        npTitle = text(18, R.color.text, true);
        npTitle.setMaxLines(2);
        npTitle.setEllipsize(TextUtils.TruncateAt.END);
        npArtist = text(14, R.color.text2, false);
        npArtist.setSingleLine(true);
        np.addView(npApp);
        np.addView(npTitle);
        np.addView(npArtist);
        LinearLayout ctl = new LinearLayout(this);
        ctl.setOrientation(LinearLayout.HORIZONTAL);
        ctl.setGravity(Gravity.CENTER);
        ctl.setPadding(0, dp(14), 0, 0);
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
        vol.setPadding(dp(8), dp(8), dp(16), dp(8));
        muteBtn = new ImageButton(this);
        muteBtn.setImageResource(R.drawable.ic_volume);
        muteBtn.setImageTintList(ColorStateList.valueOf(color(R.color.accent)));
        muteBtn.setBackgroundResource(R.drawable.row_bg);
        muteBtn.setContentDescription("Mute");
        muteBtn.setOnClickListener(v -> rc.command("volume", "mute"));
        vol.addView(muteBtn, new LinearLayout.LayoutParams(dp(44), dp(44)));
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
        volValue = text(14, R.color.text2, false);
        volValue.setMinWidth(dp(42));
        volValue.setGravity(Gravity.END);
        vol.addView(volValue);
        col.addView(vol);

        // sound delay (lip-sync)
        col.addView(section("Sound delay (lip-sync)"));
        LinearLayout delay = card();
        delayCard = delay;
        delay.setPadding(dp(16), dp(12), dp(16), dp(14));
        LinearLayout drow = new LinearLayout(this);
        drow.setOrientation(LinearLayout.HORIZONTAL);
        drow.setGravity(Gravity.CENTER_VERTICAL);
        drow.addView(smallButton("−50 ms", v -> rc.command("audio_delay", "down")));
        delayValue = text(22, R.color.text, true);
        delayValue.setGravity(Gravity.CENTER);
        drow.addView(delayValue, new LinearLayout.LayoutParams(0, -2, 1f));
        drow.addView(smallButton("+50 ms", v -> rc.command("audio_delay", "up")));
        delay.addView(drow);

        // 0–15 s in 50 ms steps; sent when you let go (each change shifts the sound)
        delayBar = new SeekBar(this);
        delayBar.setMax(MAX_DELAY_MS / 50);
        delayBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar sb, int p, boolean user) {
                if (user) delayValue.setText(delayText(p * 50));
            }
            @Override public void onStartTrackingTouch(SeekBar sb) { delayTouching = true; }
            @Override public void onStopTrackingTouch(SeekBar sb) {
                delayTouching = false;
                rc.command("audio_delay", "set", "value", sb.getProgress() * 50);
            }
        });
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(-1, -2);
        blp.topMargin = dp(10);
        delay.addView(delayBar, blp);

        LinearLayout presets = new LinearLayout(this);
        presets.setOrientation(LinearLayout.HORIZONTAL);
        int[] quick = {0, 500, 1000, 2000, 5000, 10000, 15000};
        for (int i = 0; i < quick.length; i++) {
            int ms = quick[i];
            TextView chip = smallButton(ms == 0 ? "Off" : delayText(ms),
                    v -> rc.command("audio_delay", ms == 0 ? "reset" : "set", "value", ms));
            chip.setPadding(0, 0, 0, 0);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(36), 1f);
            if (i > 0) lp.setMarginStart(dp(5));
            presets.addView(chip, lp);
        }
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(-1, -2);
        plp.topMargin = dp(10);
        delay.addView(presets, plp);

        delayHint = text(12.5f, R.color.text2, false);
        delayHint.setPadding(0, dp(10), 0, 0);
        delay.addView(delayHint);
        col.addView(delay);
        col.addView(footer("Holds the computer's sound back, up to 15 s, so it lines up with a picture that runs "
                + "late: the computer's screen here on the phone, a TV or a projector. Drag or pick a time, then "
                + "fine-tune with ±50 ms. Sound can't play earlier than the app makes it, so if it's late on "
                + "Bluetooth, use the player's own audio-sync setting."));

        // brightness
        LinearLayout bwrap = new LinearLayout(this);
        bwrap.setOrientation(LinearLayout.VERTICAL);
        bwrap.addView(section("Screen brightness"));
        LinearLayout bright = card();
        bright.setOrientation(LinearLayout.HORIZONTAL);
        bright.setGravity(Gravity.CENTER_VERTICAL);
        bright.setPadding(dp(16), dp(12), dp(16), dp(12));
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

    private TextView seekButton(String label, int seconds) {
        TextView t = text(13.5f, R.color.accent, true);
        t.setText(label);
        t.setGravity(Gravity.CENTER);
        t.setBackgroundResource(R.drawable.row_bg);
        t.setOnClickListener(v -> rc.command("media", "seek", "seconds", seconds));
        t.setLayoutParams(new LinearLayout.LayoutParams(dp(52), dp(52)));
        return t;
    }

    private ImageButton iconButton(int icon, String label, boolean primary, View.OnClickListener l) {
        ImageButton b = new ImageButton(this);
        b.setImageResource(icon);
        b.setContentDescription(label);
        b.setImageTintList(ColorStateList.valueOf(color(primary ? R.color.on_accent : R.color.text)));
        if (primary) {
            GradientDrawable d = new GradientDrawable();
            d.setShape(GradientDrawable.OVAL);
            d.setColor(color(R.color.accent));
            b.setBackground(d);
        } else {
            b.setBackgroundResource(R.drawable.row_bg);
        }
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
        help.setText("The volume buttons change slides too while you're here. Works with PowerPoint, Google Slides "
                + "(start it with Ctrl+F5), LibreOffice Impress and PDF viewers. Black hides the slide; press it again to bring it back.");
        help.setPadding(dp(4), dp(10), dp(4), 0);
        page.addView(help);
        return page;
    }

    // ------------------------------------------------------------- power --

    private View buildPower() {
        LinearLayout col = scrollPage();
        LinearLayout info = card();
        info.setPadding(dp(18), dp(14), dp(18), dp(14));
        TextView name = text(17, R.color.text, true);
        name.setText(Prefs.deviceName(this));
        info.addView(name);
        battery = text(14, R.color.text2, false);
        info.addView(battery);
        col.addView(info);

        col.addView(section("Power"));
        LinearLayout power = card();
        screenRow = powerRow(power, "Screen off", "Only the display: music and downloads carry on", "screen_toggle", null);
        powerRow(power, "Lock", "Locks the screen", "lock", null);
        powerRow(power, "Sleep", "Suspends the computer", "suspend", "Put the computer to sleep?");
        powerRow(power, "Restart", "Unsaved work in open apps may be lost", "reboot", "Restart the computer?");
        powerRow(power, "Shut down", "Unsaved work in open apps may be lost", "poweroff", "Shut the computer down?");
        powerRow(power, "Sign out", "Closes all your apps", "logout", "Sign out of the computer?");
        col.addView(power);

        col.addView(section("Your commands"));
        commandList = card();
        col.addView(commandList);
        col.addView(footer("Add your own on the computer in ~/.config/phone-notify/commands.json, as a list of "
                + "{\"name\": …, \"command\": …}. Only commands written there can run."));
        renderCommands(new ArrayList<>());
        return (View) col.getParent();
    }

    /** Returns the row's title and subtitle, for rows whose text follows the computer's state. */
    private TextView[] powerRow(LinearLayout group, String title, String sub, String action, String confirm) {
        if (group.getChildCount() > 0) group.addView(divider(16));
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.VERTICAL);
        row.setPadding(dp(16), dp(12), dp(16), dp(12));
        row.setBackgroundResource(R.drawable.row_bg);
        TextView t = text(16, action.equals("poweroff") || action.equals("reboot") ? R.color.bad : R.color.text, false);
        t.setText(title);
        row.addView(t);
        TextView s = text(13, R.color.text2, false);
        s.setText(sub);
        row.addView(s);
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

    private void sendPower(String action, String title) {
        if (!rc.connected()) {
            toast("Not connected to " + Prefs.deviceName(this));
            return;
        }
        rc.command("power", action);
        toast(title + "…");
    }

    private void renderCommands(List<String> cmds) {
        String key = TextUtils.join("\n", cmds);
        if (key.equals(shownCommands) && commandList.getChildCount() > 0) return;
        shownCommands = key;
        commandList.removeAllViews();
        if (cmds.isEmpty()) {
            TextView empty = text(14, R.color.text2, false);
            empty.setText(rc.status() == null ? "Connect to see them" : "None yet");
            empty.setPadding(dp(16), dp(14), dp(16), dp(14));
            commandList.addView(empty);
            return;
        }
        for (int i = 0; i < cmds.size(); i++) {
            if (i > 0) commandList.addView(divider(16));
            String n = cmds.get(i);
            int index = i;
            TextView t = text(16, R.color.text, false);
            t.setText(n);
            t.setPadding(dp(16), dp(15), dp(16), dp(15));
            t.setBackgroundResource(R.drawable.row_bg);
            t.setOnClickListener(v -> {
                rc.runCommand(index, n);
                toast("Running “" + n + "”");
            });
            commandList.addView(t);
        }
    }

    // ----------------------------------------------------------- refresh --

    private void refresh() {
        boolean connected = rc.connected();
        long now = System.currentTimeMillis();
        if (connected && now - lastStatusAsk > 3000) {
            lastStatusAsk = now;
            rc.requestStatus();
        }
        JSONObject s = rc.status();
        String sub;
        if (!connected) {
            sub = "Not connected. Is PhoneLink running on " + Prefs.deviceName(this) + "?";
        } else {
            sub = "Connected over Bluetooth";
            JSONObject bat = s == null ? null : s.optJSONObject("battery");
            if (bat != null) sub += " · battery " + bat.optInt("percent") + "%" + (bat.optBoolean("charging") ? " ⚡" : "");
        }
        subtitle.setText(sub);
        subtitle.setTextColor(color(connected ? R.color.text2 : R.color.warn));
        paintMods();
        if (tab == SCREEN) screen.setStats(stream.stats());
        if (s != null && rc.statusVersion() != shownStatus) {
            shownStatus = rc.statusVersion();
            renderStatus(s);
        }
    }

    private void renderStatus(JSONObject s) {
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
        JSONObject d = s.optJSONObject("audio_delay");
        delayCard.setAlpha(d == null ? 0.5f : 1f);
        if (d != null) {
            int ms = d.optInt("ms");
            if (!delayTouching) {
                delayValue.setText(delayText(ms));
                delayBar.setProgress(ms / 50);
            }
            delayHint.setText((ms == 0 ? "Plays straight to " : "Held back, then played on ") + d.optString("output"));
        } else {
            delayValue.setText("—");
            delayHint.setText("Needs PipeWire on the computer");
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
        if (!s.isNull("display_on")) {
            boolean on = s.optBoolean("display_on");
            screenRow[0].setText(on ? "Screen off" : "Screen on");
            screenRow[1].setText(on ? "Only the display: music and downloads carry on"
                    : "The display is off. Tap to turn it back on (a touch on the touchpad does too)");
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
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setBackgroundResource(R.drawable.card);
        l.setClipToOutline(true);
        return l;
    }

    private TextView section(String label) {
        TextView t = text(13, R.color.text2, false);
        t.setText(label);
        t.setPadding(dp(16), dp(22), dp(16), dp(7));
        return t;
    }

    private TextView footer(String label) {
        TextView t = text(12.5f, R.color.text2, false);
        t.setText(label);
        t.setLineSpacing(dp(2), 1f);
        t.setPadding(dp(16), dp(7), dp(16), 0);
        return t;
    }

    private View divider(int startDp) {
        View v = new View(this);
        v.setBackgroundColor(color(R.color.divider));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, Math.max(1, dp(0.6f)));
        lp.setMarginStart(dp(startDp));
        v.setLayoutParams(lp);
        return v;
    }

    private TextView bigButton(String label, boolean primary, View.OnClickListener l) {
        TextView t = text(16, primary ? R.color.on_accent : R.color.text, true);
        t.setText(label);
        t.setGravity(Gravity.CENTER);
        android.graphics.drawable.RippleDrawable ripple = new android.graphics.drawable.RippleDrawable(
                ColorStateList.valueOf(color(R.color.pressed)),
                round(color(primary ? R.color.accent : R.color.card), 16), null);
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
        t.setGravity(Gravity.CENTER);
        t.setPadding(dp(14), 0, dp(14), 0);
        t.setBackgroundResource(R.drawable.btn_tonal);
        t.setClickable(true);
        t.setOnClickListener(l);
        t.setLayoutParams(new LinearLayout.LayoutParams(-2, dp(36)));
        return t;
    }

    /** 450 ms, 1.25 s, 15 s */
    private static String delayText(int ms) {
        if (ms == 0) return "Off";
        if (ms < 1000) return ms + " ms";
        String s = String.format(java.util.Locale.US, "%.2f", ms / 1000.0).replaceAll("0+$", "").replaceAll("\\.$", "");
        return s + " s";
    }

    private TextView text(float sp, int colorRes, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(sp);
        t.setTextColor(color(colorRes));
        if (bold) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    private GradientDrawable round(int color, float radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(radiusDp));
        return d;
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
