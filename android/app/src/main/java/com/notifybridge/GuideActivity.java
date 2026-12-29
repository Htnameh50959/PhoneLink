package com.notifybridge;

import android.app.Activity;
import android.app.StatusBarManager;
import android.content.ComponentName;
import android.content.Intent;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/**
 * Setup guide: how to set up and use every feature. The text is
 * assets/setup_guide.json, generated from desktop/setup_guide.py, so the phone
 * and the computer show the same guide. Tap a section to open it; tap a command
 * to copy it.
 */
public class GuideActivity extends Activity {

    /** Icons for the sections, in setup_guide.py's order (extra sections get the last one). */
    private static final int[] ICONS = {R.drawable.ic_laptop, R.drawable.ic_bell, R.drawable.ic_clipboard,
            R.drawable.ic_folder, R.drawable.ic_mouse, R.drawable.ic_desktop, R.drawable.ic_lock,
            R.drawable.ic_lock, R.drawable.ic_refresh};
    private static final Ui.Hue[] HUES = {Ui.Hue.BLUE, Ui.Hue.RED, Ui.Hue.ORANGE, Ui.Hue.GREEN,
            Ui.Hue.INDIGO, Ui.Hue.CYAN, Ui.Hue.ORANGE, Ui.Hue.PURPLE, Ui.Hue.GREY};

    private LinearLayout list;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setTitle("Setup guide");
        ScrollView scroll = new ScrollView(this);
        scroll.setClipToPadding(false);
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        list.setPadding(pad, dp(16), pad, dp(28));
        scroll.addView(list);
        setContentView(scroll);
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            int[] bars = Ui.bars(insets);
            list.setPadding(pad + bars[0], dp(16) + bars[1], pad + bars[2], dp(28) + bars[3]);
            return insets;
        });
        build();
    }

    private void build() {
        list.addView(Ui.circleButton(this, R.drawable.ic_back, "Back", v -> finish()));
        TextView title = Ui.pageTitle(this, "Setup guide");
        title.setPadding(dp(2), dp(16), 0, 0);
        list.addView(title);
        TextView sub = Ui.text(this, 14, R.color.text2, false);
        sub.setText("How to set up and use every feature on the phone and on " + Prefs.deviceName(this)
                + ". Tap a command to copy it.");
        sub.setLineSpacing(dp(2), 1f);
        sub.setPadding(dp(2), dp(4), 0, dp(20));
        list.addView(sub);

        JSONArray sections = load();
        LinearLayout card = Ui.card(this);
        card.setPadding(0, dp(4), 0, dp(4));
        list.addView(card);
        for (int i = 0; i < sections.length(); i++) {
            JSONObject section = sections.optJSONObject(i);
            if (section == null) continue;
            if (card.getChildCount() > 0) card.addView(Ui.divider(this, 68));
            addSection(card, section, ICONS[Math.min(i, ICONS.length - 1)], HUES[Math.min(i, HUES.length - 1)]);
        }
        list.addView(Ui.footer(this, "The same guide is in the computer's PhoneLink › Settings › Setup guide."));
    }

    private void addSection(LinearLayout card, JSONObject section, int icon, Ui.Hue hue) {
        Ui.Row row = new Ui.Row(this, icon, hue, section.optString("title"), null);
        ImageView chevron = new ImageView(this);
        chevron.setImageResource(R.drawable.ic_chevron);
        chevron.setColorFilter(getColor(R.color.text2));
        row.view.addView(chevron, new LinearLayout.LayoutParams(dp(8), dp(14)));
        card.addView(row.view);

        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(68), 0, dp(16), dp(14));
        body.setVisibility(View.GONE);
        JSONArray steps = section.optJSONArray("steps");
        for (int i = 0; steps != null && i < steps.length(); i++) body.addView(step(steps.optString(i)));
        JSONArray actions = section.optJSONArray("actions");
        if (actions != null && actions.length() > 0) {
            LinearLayout buttons = new LinearLayout(this);
            buttons.setOrientation(LinearLayout.VERTICAL);
            buttons.setPadding(0, dp(12), 0, 0);
            for (int i = 0; i < actions.length(); i++) {
                JSONObject a = actions.optJSONObject(i);
                if (a == null) continue;
                TextView b = Ui.text(this, 15, R.color.text, true);
                b.setText(a.optString("label"));
                b.setGravity(Gravity.CENTER);
                b.setMinHeight(dp(44));
                b.setPadding(dp(16), dp(10), dp(16), dp(10));
                Ui.stylePill(b, i == 0 ? Ui.Pill.PRIMARY : Ui.Pill.TONAL);
                String action = a.optString("action");
                b.setOnClickListener(v -> run(action));
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
                lp.topMargin = dp(8);
                buttons.addView(b, lp);
            }
            body.addView(buttons);
        }
        card.addView(body);

        row.view.setOnClickListener(v -> {
            boolean open = body.getVisibility() != View.VISIBLE;
            body.setVisibility(open ? View.VISIBLE : View.GONE);
            chevron.animate().rotation(open ? 90f : 0f).setDuration(150).start();
        });
    }

    /** One step; a shell command (adb …, sudo …) is monospace on a tinted field and copies on tap. */
    private View step(String text) {
        String trimmed = text.trim();
        boolean command = trimmed.startsWith("adb ") || trimmed.startsWith("sudo ")
                || trimmed.startsWith("systemctl ") || trimmed.startsWith("journalctl ");
        TextView t = Ui.text(this, command ? 13 : 14, command ? R.color.text : R.color.text2, false);
        t.setLineSpacing(dp(2), 1f);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(command ? 4 : 8);
        t.setLayoutParams(lp);
        if (!command) {
            t.setText("•  " + trimmed);
            return t;
        }
        // "sudo … — explanation": copy only the command part
        String[] parts = trimmed.split(" {2,}— ", 2);
        String copy = parts[0].trim();
        t.setText(parts.length > 1 ? copy + "\n" + parts[1] : copy);
        t.setTypeface(Typeface.MONOSPACE);
        t.setBackgroundResource(R.drawable.field_bg);
        t.setPadding(dp(10), dp(8), dp(10), dp(8));
        t.setGravity(Gravity.CENTER_VERTICAL);
        t.setOnClickListener(v -> {
            ClipboardManager cm = getSystemService(ClipboardManager.class);
            if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("command", copy));
            Toast.makeText(this, "Copied", Toast.LENGTH_SHORT).show();
        });
        return t;
    }

    /** A setup button (setup_guide.py "phone:" actions). */
    private void run(String action) {
        try {
            switch (action) {
                case "notification_access":
                    startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS));
                    break;
                case "bluetooth":
                    home("GUIDE_BLUETOOTH");
                    break;
                case "choose_computer":
                    home("GUIDE_CHOOSE");
                    break;
                case "send_test":
                    home("GUIDE_TEST");
                    break;
                case "error_log":
                    startActivity(new Intent(this, ErrorLogActivity.class));
                    break;
                case "app_settings":
                    startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.parse("package:" + getPackageName())));
                    toast("Battery › No restrictions (or Allow background activity)");
                    break;
                case "overlay":
                    startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:" + getPackageName())));
                    break;
                case "accessibility":
                    startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
                    break;
                case "transfers":
                    startActivity(new Intent(this, TransferActivity.class));
                    break;
                case "access":
                    startActivity(new Intent(this, AccessActivity.class));
                    break;
                case "remote":
                    if (!Prefs.remoteControl(this)) toast("Turn on Computer controls in Features first");
                    else startActivity(new Intent(this, RemoteActivity.class));
                    break;
                case "login_unlock":
                    startActivity(new Intent(this, LoginUnlockActivity.class));
                    break;
                case "add_tile":
                    addTile();
                    break;
                default:
                    toast("Not available on this phone");
            }
        } catch (RuntimeException e) {
            toast("Couldn't open it on this phone");
        }
    }

    private void home(String what) {
        startActivity(new Intent(this, MainActivity.class).setAction(MainActivity.SHORTCUT + what)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP));
    }

    /** Offer the "Unlock laptop" Quick Settings tile (Android 13+ asks in one tap). */
    private void addTile() {
        if (Build.VERSION.SDK_INT >= 33) {
            StatusBarManager sbm = getSystemService(StatusBarManager.class);
            if (sbm != null) {
                sbm.requestAddTileService(new ComponentName(this, LoginTileService.class), "Unlock laptop",
                        Icon.createWithResource(this, R.drawable.ic_lock), getMainExecutor(),
                        result -> toast(result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ADDED
                                || result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ALREADY_ADDED
                                ? "Unlock laptop is in Quick Settings" : "Not added"));
                return;
            }
        }
        toast("Pull down Quick Settings › edit (pencil) › drag in Unlock laptop");
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_LONG).show();
    }

    private JSONArray load() {
        try (InputStream in = getAssets().open("setup_guide.json")) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return new JSONArray(out.toString(StandardCharsets.UTF_8.name()));
        } catch (Exception e) {
            return new JSONArray();
        }
    }

    private int dp(float v) {
        return Ui.dp(this, v);
    }
}
