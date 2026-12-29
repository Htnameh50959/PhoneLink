package com.notifybridge;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * The PhoneLink look for screens built in code, matching res/values/styles.xml:
 * iOS style. Inset grouped cards on the grouped background, rounded-square
 * coloured icons, capsule buttons and bold large titles. Every colour comes from
 * resources, so dark mode follows the system automatically.
 */
final class Ui {

    private Ui() {
    }

    /** Feature colours: the iOS system colours, each with a slightly lighter top for depth. */
    enum Hue {
        BLUE(R.color.hue_blue_a, R.color.hue_blue_b),
        INDIGO(R.color.hue_indigo_a, R.color.hue_indigo_b),
        PURPLE(R.color.hue_purple_a, R.color.hue_purple_b),
        PINK(R.color.hue_pink_a, R.color.hue_pink_b),
        RED(R.color.hue_red_a, R.color.hue_red_b),
        ORANGE(R.color.hue_orange_a, R.color.hue_orange_b),
        AMBER(R.color.hue_amber_a, R.color.hue_amber_b),
        GREEN(R.color.hue_green_a, R.color.hue_green_b),
        TEAL(R.color.hue_teal_a, R.color.hue_teal_b),
        CYAN(R.color.hue_cyan_a, R.color.hue_cyan_b),
        GREY(R.color.hue_grey_a, R.color.hue_grey_b);

        final int light, deep;

        Hue(int light, int deep) {
            this.light = light;
            this.deep = deep;
        }
    }

    /** Colours for things named by the user (apps, people): the same name keeps its hue. */
    private static final Hue[] NAMED = {Hue.BLUE, Hue.ORANGE, Hue.GREEN, Hue.INDIGO, Hue.PINK, Hue.TEAL, Hue.PURPLE, Hue.CYAN};

    static Hue hueFor(String name) {
        return NAMED[Math.abs((name == null ? "" : name).hashCode() % NAMED.length)];
    }

    /** Button looks: accent pill, soft accent pill, soft red pill, neutral pill. */
    enum Pill { PRIMARY, TONAL, DANGER, QUIET }

    // ----------------------------------------------------------- basics --

    static int dp(Context c, float v) {
        return Math.round(v * c.getResources().getDisplayMetrics().density);
    }

    static int color(Context c, int res) {
        return c.getColor(res);
    }

    static GradientDrawable round(Context c, int color, float radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    /** A fully rounded (stadium) shape. */
    static GradientDrawable pillShape(Context c, int color) {
        return round(c, color, 999);
    }

    static GradientDrawable circle(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.OVAL);
        d.setColor(color);
        return d;
    }

    /** An iOS-style rounded-square badge in one of the feature hues (10 dp corners). */
    static GradientDrawable hue(Context c, Hue hue) {
        return hue(c, hue, 10);
    }

    static GradientDrawable hue(Context c, Hue hue, float radiusDp) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{color(c, hue.light), color(c, hue.deep)});
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    /** Pressed feedback over a shape; the shape is also the ripple's bounds. */
    static RippleDrawable ripple(Context c, Drawable content) {
        return new RippleDrawable(ColorStateList.valueOf(color(c, R.color.pressed)), content, null);
    }

    /** Ask for a name; the part before a file's ending is selected. */
    static void askName(android.app.Activity a, String heading, String message, String initial,
                        java.util.function.Consumer<String> then) {
        android.widget.EditText input = new android.widget.EditText(a);
        input.setSingleLine(true);
        input.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(120)});
        input.setText(initial);
        int dot = initial.lastIndexOf('.');
        input.setSelection(0, dot > 0 ? dot : input.length());
        LinearLayout box = new LinearLayout(a);
        box.setPadding(dp(a, 20), dp(a, 8), dp(a, 20), 0);
        box.addView(input, new LinearLayout.LayoutParams(-1, -2));
        new android.app.AlertDialog.Builder(a).setTitle(heading).setMessage(message).setView(box)
                .setPositiveButton("Rename", (d, w) -> then.accept(input.getText().toString()))
                .setNegativeButton("Cancel", null).show();
    }

    // ------------------------------------------------------------- text --

    static TextView text(Context c, float sp, int colorRes, boolean medium) {
        TextView t = new TextView(c);
        t.setTextSize(sp);
        t.setTextColor(color(c, colorRes));
        if (medium) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    static TextView bold(Context c, float sp, int colorRes) {
        TextView t = text(c, sp, colorRes, false);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    /** A page title: large, bold, slightly tight. */
    static TextView pageTitle(Context c, String s) {
        TextView t = bold(c, 28, R.color.text);
        t.setLetterSpacing(-0.02f);
        t.setText(s);
        return t;
    }

    /** A section heading above a card. */
    static TextView section(Context c, String s) {
        TextView t = bold(c, 16, R.color.text);
        t.setLetterSpacing(-0.01f);
        t.setText(s);
        t.setPadding(dp(c, 6), dp(c, 24), dp(c, 6), dp(c, 10));
        return t;
    }

    /** Small print under a card. */
    static TextView footer(Context c, String s) {
        TextView t = text(c, 12.5f, R.color.text2, false);
        t.setText(s);
        t.setLineSpacing(dp(c, 2), 1f);
        t.setPadding(dp(c, 6), dp(c, 10), dp(c, 6), 0);
        return t;
    }

    // ------------------------------------------------------------ blocks --

    /** A borderless card (vertical). */
    static LinearLayout card(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setBackgroundResource(R.drawable.card);
        l.setClipToOutline(true);
        return l;
    }

    /** A hairline between rows, from startDp to 16 dp before the end. */
    static View divider(Context c, int startDp) {
        View v = new View(c);
        v.setBackgroundColor(color(c, R.color.divider));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, Math.max(1, dp(c, 0.6f)));
        lp.setMarginStart(dp(c, startDp));
        lp.setMarginEnd(dp(c, 16));
        v.setLayoutParams(lp);
        return v;
    }

    /** A rounded-square feature icon with a white glyph, sizeDp across (corners in proportion). */
    static ImageView hueIcon(Context c, int iconRes, Hue hue, int sizeDp) {
        ImageView i = new ImageView(c);
        i.setImageResource(iconRes);
        i.setImageTintList(ColorStateList.valueOf(color(c, R.color.on_hue)));
        i.setBackground(hue(c, hue, sizeDp * 0.24f));
        i.setScaleType(ImageView.ScaleType.FIT_CENTER);
        int pad = dp(c, sizeDp * 0.24f);
        i.setPadding(pad, pad, pad, pad);
        i.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        i.setLayoutParams(new LinearLayout.LayoutParams(dp(c, sizeDp), dp(c, sizeDp)));
        return i;
    }

    /** A settings-style row: coloured icon, title and an optional line under it. */
    static final class Row {
        final LinearLayout view;
        final ImageView icon;
        final TextView title, sub;

        Row(Context c, int iconRes, Hue hue, String titleText, String subText) {
            view = new LinearLayout(c);
            view.setOrientation(LinearLayout.HORIZONTAL);
            view.setGravity(Gravity.CENTER_VERTICAL);
            view.setMinimumHeight(dp(c, 60));
            view.setPadding(dp(c, 16), dp(c, 10), dp(c, 16), dp(c, 10));
            view.setBackgroundResource(R.drawable.row_bg);
            icon = hueIcon(c, iconRes, hue, 38);
            LinearLayout.LayoutParams ilp = (LinearLayout.LayoutParams) icon.getLayoutParams();
            ilp.setMarginEnd(dp(c, 14));
            view.addView(icon, ilp);
            LinearLayout col = new LinearLayout(c);
            col.setOrientation(LinearLayout.VERTICAL);
            title = text(c, 16, R.color.text, true);
            title.setText(titleText);
            col.addView(title);
            sub = text(c, 13, R.color.text2, false);
            sub.setText(subText == null ? "" : subText);
            sub.setPadding(0, dp(c, 2), 0, 0);
            sub.setVisibility(TextUtils.isEmpty(subText) ? View.GONE : View.VISIBLE);
            col.addView(sub);
            view.addView(col, new LinearLayout.LayoutParams(0, -2, 1f));
        }
    }

    /** A small coloured label, e.g. "Allowed" on a soft green pill. */
    static TextView badge(Context c, String s, int fgRes, int bgRes) {
        TextView t = text(c, 12, fgRes, true);
        t.setText(s);
        t.setPadding(dp(c, 10), dp(c, 3), dp(c, 10), dp(c, 3));
        t.setBackground(pillShape(c, color(c, bgRes)));
        return t;
    }

    // ----------------------------------------------------------- buttons --

    /** Give a button (or a tappable TextView) one of the pill looks. */
    static void stylePill(TextView b, Pill kind) {
        Context c = b.getContext();
        switch (kind) {
            case PRIMARY:
                b.setBackgroundResource(R.drawable.btn_primary);
                b.setTextColor(color(c, R.color.on_accent));
                break;
            case TONAL:
                b.setBackgroundResource(R.drawable.btn_tonal);
                b.setTextColor(color(c, R.color.on_tonal));
                break;
            case DANGER:
                b.setBackgroundResource(R.drawable.btn_danger);
                b.setTextColor(color(c, R.color.bad));
                break;
            default:
                b.setBackgroundResource(R.drawable.btn_card);
                b.setTextColor(color(c, R.color.text));
        }
        b.setAllCaps(false);
        b.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        b.setStateListAnimator(null);
        b.setGravity(Gravity.CENTER);
    }

    /** A round icon button on the card colour (back, close, refresh in page headers). */
    static ImageView circleButton(Context c, int iconRes, String description, View.OnClickListener click) {
        ImageView b = new ImageView(c);
        b.setImageResource(iconRes);
        b.setImageTintList(ColorStateList.valueOf(color(c, R.color.text)));
        b.setBackground(ripple(c, circle(color(c, R.color.card))));
        b.setScaleType(ImageView.ScaleType.FIT_CENTER);
        int pad = dp(c, 11);
        b.setPadding(pad, pad, pad, pad);
        b.setContentDescription(description);
        b.setClickable(true);
        b.setFocusable(true);
        b.setOnClickListener(click);
        b.setLayoutParams(new LinearLayout.LayoutParams(dp(c, 42), dp(c, 42)));
        return b;
    }

    /** A rounded meter: sunken track, the fill tinted by the caller (setProgressTintList). */
    static void meter(ProgressBar bar) {
        bar.setProgressDrawable(bar.getContext().getDrawable(R.drawable.progress_track));
    }

    // ------------------------------------------------------------ insets --

    /** The status/navigation bars and cut-out as {left, top, right, bottom}. */
    @SuppressWarnings("deprecation")
    static int[] bars(WindowInsets insets) {
        if (Build.VERSION.SDK_INT >= 30) {
            android.graphics.Insets b = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout());
            return new int[]{b.left, b.top, b.right, b.bottom};
        }
        return new int[]{insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom()};
    }
}
