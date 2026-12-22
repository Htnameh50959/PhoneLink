package com.notifybridge;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.InsetDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.Editable;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.text.format.DateUtils;
import android.text.format.Formatter;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.Menu;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.PopupMenu;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * The computer's files on the phone: the mirror of File EasyShare, where the
 * computer browses the phone (desktop/pc_files.py).
 *
 * Folder listings come over Bluetooth, so browsing works without a shared
 * network. Tapping a file downloads it: the computer sends it as an ordinary
 * transfer (same Wi-Fi, else Wi-Fi Direct) into Download/PhoneLink, and since we
 * asked for it, it's taken without the Accept prompt. Long-press selects, for
 * several downloads, rename or Trash. "Upload here" sends phone files into the
 * folder on screen. Changes are allowed only inside the computer's home folder.
 */
public final class PcFilesActivity extends Activity {

    private static final int PICK_UPLOAD = 41;
    private static final long ANSWER_MS = 15_000;
    private static final AtomicInteger NEXT_ID = new AtomicInteger(1);
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static volatile PcFilesActivity current;

    /** A reply from the computer (FastLink.onControl, Bluetooth thread). */
    static void onReply(JSONObject msg) {
        MAIN.post(() -> {
            PcFilesActivity a = current;
            if (a != null) a.handle(msg);
        });
    }

    /** Label, path (relative to home, or "/"), icon, hue. */
    private static final Object[][] PLACES = {
            {"Home", "", R.drawable.ic_home, Ui.Hue.BLUE},
            {"Desktop", "Desktop", R.drawable.ic_desktop, Ui.Hue.INDIGO},
            {"Documents", "Documents", R.drawable.ic_doc, Ui.Hue.TEAL},
            {"Downloads", "Downloads", R.drawable.ic_download, Ui.Hue.GREEN},
            {"Pictures", "Pictures", R.drawable.ic_photo, Ui.Hue.ORANGE},
            {"Music", "Music", R.drawable.ic_music, Ui.Hue.PINK},
            {"Videos", "Videos", R.drawable.ic_video, Ui.Hue.RED},
            {"Computer", "/", R.drawable.ic_storage, Ui.Hue.GREY},
    };
    private static final String[] SORTS = {"Name", "Newest", "Largest"};

    private final ExecutorService out = Executors.newSingleThreadExecutor();
    private final List<JSONObject> loaded = new ArrayList<>();
    private final List<JSONObject> shown = new ArrayList<>();
    private final Set<String> selected = new LinkedHashSet<>();
    private final List<Uri> pendingUpload = new ArrayList<>();

    private String path = "";          // as the computer names it ("" until the first answer)
    private String parent = "";
    private String home = "";
    private boolean writable;
    private boolean more;
    private int listId;                // the listing we are waiting for
    private int uploadId;
    private boolean hidden;
    private int sort;
    private String problem;            // why the folder couldn't be shown, if it couldn't

    private BaseAdapter adapter;
    private EditText search;
    private LinearLayout places, crumbs, emptyView;
    private HorizontalScrollView crumbScroll;
    private TextView summary, sortLabel, emptyText, moreButton, banner, selectionLabel;
    private ProgressBar emptySpinner;
    private ImageView emptyIcon;
    private View fab, selectionBar, renameAction;
    private final Runnable hideBanner = () -> { if (banner != null) banner.setVisibility(View.GONE); };

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setTitle("Computer files");
        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundResource(R.drawable.canvas);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(16), dp(12), dp(16), 0);
        frame.addView(root, new FrameLayout.LayoutParams(-1, -1));

        root.addView(topBar());
        root.addView(searchBox(), lp(-1, -2, 0, dp(12), 0, 0));

        places = new LinearLayout(this);
        HorizontalScrollView placeScroll = new HorizontalScrollView(this);
        placeScroll.setHorizontalScrollBarEnabled(false);
        placeScroll.setClipToPadding(false);
        placeScroll.addView(places);
        root.addView(placeScroll, lp(-1, -2, 0, dp(12), 0, 0));
        buildPlaces();

        crumbs = new LinearLayout(this);
        crumbs.setGravity(Gravity.CENTER_VERTICAL);
        crumbScroll = new HorizontalScrollView(this);
        crumbScroll.setHorizontalScrollBarEnabled(false);
        crumbScroll.addView(crumbs);
        root.addView(crumbScroll, lp(-1, -2, 0, dp(14), 0, 0));

        LinearLayout info = new LinearLayout(this);
        info.setGravity(Gravity.CENTER_VERTICAL);
        summary = text("", 13, R.color.text2);
        info.addView(summary, new LinearLayout.LayoutParams(0, -2, 1));
        sortLabel = text("Sort: Name", 13, R.color.on_tonal);
        sortLabel.setTypeface(Typeface.DEFAULT_BOLD);
        sortLabel.setPadding(dp(12), dp(6), dp(12), dp(6));
        sortLabel.setBackgroundResource(R.drawable.btn_tonal);
        sortLabel.setOnClickListener(v -> {
            sort = (sort + 1) % SORTS.length;
            sortLabel.setText("Sort: " + SORTS[sort]);
            filter();
        });
        info.addView(sortLabel);
        root.addView(info, lp(-1, -2, dp(4), dp(4), dp(2), dp(4)));

        root.addView(listCard(), new LinearLayout.LayoutParams(-1, 0, 1));

        // Floating actions over the list
        banner = text("", 14, R.color.text);
        banner.setPadding(dp(18), dp(14), dp(18), dp(14));
        banner.setBackground(round(color(R.color.tonal), 14));
        banner.setElevation(dp(6));
        banner.setVisibility(View.GONE);
        banner.setOnClickListener(v -> startActivity(new Intent(this, TransferActivity.class)));
        FrameLayout.LayoutParams bp = new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM);
        bp.setMargins(dp(16), 0, dp(16), dp(92));
        frame.addView(banner, bp);

        fab = fab();
        FrameLayout.LayoutParams fp = new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.END);
        fp.setMargins(0, 0, dp(20), dp(24));
        frame.addView(fab, fp);

        selectionBar = selectionBar();
        FrameLayout.LayoutParams sp = new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM);
        sp.setMargins(dp(12), 0, dp(12), dp(16));
        frame.addView(selectionBar, sp);

        setContentView(frame);
        // Edge to edge (Android 15+): keep clear of the status bar and the gesture/nav bar.
        frame.setOnApplyWindowInsetsListener((v, insets) -> {
            int left, top, right, bottom;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(android.view.WindowInsets.Type.systemBars()
                        | android.view.WindowInsets.Type.displayCutout());
                android.graphics.Insets ime = insets.getInsets(android.view.WindowInsets.Type.ime());
                left = bars.left;
                top = bars.top;
                right = bars.right;
                bottom = Math.max(bars.bottom, ime.bottom);
            } else {
                left = insets.getSystemWindowInsetLeft();
                top = insets.getSystemWindowInsetTop();
                right = insets.getSystemWindowInsetRight();
                bottom = insets.getSystemWindowInsetBottom();
            }
            root.setPadding(dp(16) + left, dp(12) + top, dp(16) + right, dp(12) + bottom);
            bp.setMargins(dp(16) + left, 0, dp(16) + right, dp(92) + bottom);
            fp.setMargins(0, 0, dp(28) + right, dp(28) + bottom);
            sp.setMargins(dp(12) + left, 0, dp(12) + right, dp(20) + bottom);
            banner.setLayoutParams(bp);
            fab.setLayoutParams(fp);
            selectionBar.setLayoutParams(sp);
            return insets;
        });
        current = this;
        // Where the person left off; the home folder if that is gone.
        reopening = getPreferences(MODE_PRIVATE).getString(lastFolderKey(), "");
        open(reopening);
    }

    @Override
    protected void onResume() {
        super.onResume();
        current = this;
        MAIN.post(transferTick);
    }

    @Override
    protected void onPause() {
        MAIN.removeCallbacks(transferTick);
        super.onPause();
    }

    // Downloads and uploads started here run as ordinary transfers: show them live
    // in the banner (tap for the full transfer screen) instead of only a notification.
    private boolean liveShown;
    private final Runnable transferTick = new Runnable() {
        @Override public void run() {
            RemoteLink.get(PcFilesActivity.this).want();   // over the internet if Bluetooth is out of range
            renderTransferBanner();
            MAIN.postDelayed(this, 500);
        }
    };

    private void renderTransferBanner() {
        if (banner == null) return;
        FastLink.Summary sum = FastLink.get(this).summary();
        if ((sum.running || sum.settling) && (sum.files > 0 || sum.phase != null)) {
            String head = sum.asking ? Prefs.deviceName(this) + " wants to send files · tap to accept"
                    : (sum.outgoing ? "Uploading " : "Downloading ") + sum.percent() + "% · "
                    + FastLink.size(sum.moved) + " of " + FastLink.size(sum.bytes);
            String now = sum.phase != null ? sum.phase
                    : sum.current != null ? (sum.reconnecting > 0 && sum.active == 0 ? "Reconnecting · " : "Now: ") + sum.current
                    : "";
            banner.setText(head + "\n" + sum.counts() + (now.isEmpty() ? "" : "\n" + now));
            banner.setClickable(true);
            banner.setVisibility(View.VISIBLE);
            MAIN.removeCallbacks(hideBanner);
            liveShown = true;
        } else if (liveShown) {
            // finished: just go away, no "last transfer" banner
            liveShown = false;
            banner.setVisibility(View.GONE);
        }
    }

    @Override
    protected void onDestroy() {
        if (current == this) current = null;
        MAIN.removeCallbacks(hideBanner);
        MAIN.removeCallbacks(transferTick);
        out.shutdown();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (!selected.isEmpty()) {
            selected.clear();
            selectionChanged();
        } else if (search.length() > 0) {
            search.setText("");
        } else if (!parent.isEmpty() && !path.equals(home)) {
            open(parent);
        } else {
            super.onBackPressed();
        }
    }

    // ----------------------------------------------------------- building --

    private View topBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.addView(Ui.circleButton(this, R.drawable.ic_back, "Back", v -> finish()));

        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        titles.setPadding(dp(12), 0, 0, 0);
        TextView title = text("Computer files", 22, R.color.text);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setLetterSpacing(-0.01f);
        titles.addView(title);
        LinearLayout who = new LinearLayout(this);
        who.setGravity(Gravity.CENTER_VERTICAL);
        View dot = new View(this);
        dot.setBackground(round(color(BluetoothSender.get(this).state() == BluetoothSender.State.CONNECTED ? R.color.good : R.color.idle), 4));
        who.addView(dot, lp(dp(8), dp(8), 0, 0, dp(6), 0));
        TextView device = text(Prefs.deviceName(this), 13, R.color.text2);
        device.setSingleLine(true);
        device.setEllipsize(TextUtils.TruncateAt.END);
        who.addView(device);
        titles.addView(who);
        bar.addView(titles, new LinearLayout.LayoutParams(0, -2, 1));

        bar.addView(Ui.circleButton(this, R.drawable.ic_refresh, "Refresh", v -> open(path)));
        View moreButtonView = Ui.circleButton(this, R.drawable.ic_more, "More", this::showMenu);
        ((LinearLayout.LayoutParams) moreButtonView.getLayoutParams()).setMarginStart(dp(8));
        bar.addView(moreButtonView);
        return bar;
    }

    private View searchBox() {
        LinearLayout box = new LinearLayout(this);
        box.setGravity(Gravity.CENTER_VERTICAL);
        box.setPadding(dp(16), 0, dp(6), 0);
        box.setBackground(round(color(R.color.card), 12));
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.ic_search);
        icon.setImageTintList(ColorStateList.valueOf(color(R.color.text2)));
        box.addView(icon, new LinearLayout.LayoutParams(dp(20), dp(20)));
        search = new EditText(this);
        search.setHint("Search this folder");
        search.setHintTextColor(color(R.color.text2));
        search.setTextColor(color(R.color.text));
        search.setTextSize(15);
        search.setSingleLine(true);
        search.setBackground(null);
        search.setImeOptions(EditorInfo.IME_ACTION_SEARCH);
        search.setPadding(dp(10), dp(12), dp(10), dp(12));
        search.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
            @Override public void onTextChanged(CharSequence s, int a, int b, int c) { filter(); }
            @Override public void afterTextChanged(Editable s) { }
        });
        box.addView(search, new LinearLayout.LayoutParams(0, -2, 1));
        View clear = iconButton(R.drawable.ic_close, R.color.text2, "Clear search", v -> search.setText(""));
        box.addView(clear);
        clear.setVisibility(View.GONE);
        search.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
            @Override public void onTextChanged(CharSequence s, int a, int b, int c) {
                clear.setVisibility(s.length() > 0 ? View.VISIBLE : View.GONE);
            }
            @Override public void afterTextChanged(Editable s) { }
        });
        return box;
    }

    private void buildPlaces() {
        places.removeAllViews();
        for (Object[] p : PLACES) {
            String where = (String) p[1];
            boolean active = !path.isEmpty() && path.equals(placePath(where));
            LinearLayout chip = new LinearLayout(this);
            chip.setGravity(Gravity.CENTER_VERTICAL);
            chip.setPadding(dp(6), dp(6), dp(16), dp(6));
            chip.setBackground(Ui.ripple(this, round(color(active ? R.color.accent : R.color.card), 999)));
            ImageView icon = new ImageView(this);
            icon.setImageResource((Integer) p[2]);
            icon.setImageTintList(ColorStateList.valueOf(color(R.color.on_hue)));
            icon.setPadding(dp(7), dp(7), dp(7), dp(7));
            icon.setBackground(active ? round(color(R.color.on_accent), 8) : Ui.hue(this, (Ui.Hue) p[3], 8));
            if (active) icon.setImageTintList(ColorStateList.valueOf(color(R.color.accent)));
            chip.addView(icon, new LinearLayout.LayoutParams(dp(32), dp(32)));
            TextView label = text((String) p[0], 14, active ? R.color.on_accent : R.color.text);
            label.setTypeface(Typeface.DEFAULT_BOLD);
            label.setPadding(dp(8), 0, 0, 0);
            chip.addView(label);
            chip.setOnClickListener(v -> open(where));
            places.addView(chip, lp(-2, -2, 0, 0, dp(8), 0));
        }
    }

    private String placePath(String where) {
        if (where.startsWith("/")) return where;
        if (home.isEmpty()) return null;
        return where.isEmpty() ? home : home + "/" + where;
    }

    private void buildCrumbs() {
        crumbs.removeAllViews();
        List<String[]> parts = new ArrayList<>();   // label, path
        String rest;
        if (!home.isEmpty() && (path.equals(home) || path.startsWith(home + "/"))) {
            parts.add(new String[]{"Home", home});
            rest = path.substring(home.length());
            String at = home;
            for (String seg : rest.split("/")) {
                if (seg.isEmpty()) continue;
                at = at + "/" + seg;
                parts.add(new String[]{seg, at});
            }
        } else {
            parts.add(new String[]{"Computer", "/"});
            String at = "";
            for (String seg : path.split("/")) {
                if (seg.isEmpty()) continue;
                at = at + "/" + seg;
                parts.add(new String[]{seg, at});
            }
        }
        for (int i = 0; i < parts.size(); i++) {
            String[] part = parts.get(i);
            boolean last = i == parts.size() - 1;
            if (i > 0) {
                TextView sep = text("›", 16, R.color.text2);
                sep.setPadding(dp(4), 0, dp(4), 0);
                crumbs.addView(sep);
            }
            TextView c = text(part[0], 14, last ? R.color.text : R.color.on_tonal);
            c.setTypeface(last ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
            c.setPadding(dp(12), dp(6), dp(12), dp(6));
            if (last) {
                c.setBackground(round(color(R.color.tonal), 999));
            } else {
                c.setOnClickListener(v -> open(part[1]));
            }
            crumbs.addView(c);
        }
        crumbScroll.post(() -> crumbScroll.fullScroll(View.FOCUS_RIGHT));
    }

    private View listCard() {
        FrameLayout card = new FrameLayout(this);
        card.setBackground(round(color(R.color.card), 14));
        card.setClipToOutline(true);

        ListView list = new ListView(this);
        list.setDivider(new InsetDrawable(new ColorDrawable(color(R.color.divider)), dp(72), 0, dp(16), 0));
        list.setDividerHeight(1);
        list.setSelector(new ColorDrawable(color(R.color.pressed)));
        list.setClipToPadding(false);
        list.setPadding(0, dp(4), 0, dp(4));
        adapter = new BaseAdapter() {
            @Override public int getCount() { return shown.size(); }
            @Override public Object getItem(int i) { return shown.get(i); }
            @Override public long getItemId(int i) { return i; }
            @Override public View getView(int i, View convert, ViewGroup parent) { return row(shown.get(i)); }
        };
        moreButton = text("Show more", 14, R.color.on_tonal);
        moreButton.setTypeface(Typeface.DEFAULT_BOLD);
        moreButton.setPadding(dp(20), dp(10), dp(20), dp(10));
        moreButton.setBackgroundResource(R.drawable.btn_tonal);
        moreButton.setOnClickListener(v -> list(path, loaded.size()));
        LinearLayout footer = new LinearLayout(this);
        footer.setGravity(Gravity.CENTER);
        footer.setPadding(0, dp(8), 0, dp(96));   // room above the Upload button
        footer.addView(moreButton);
        list.addFooterView(footer, null, false);
        list.setAdapter(adapter);
        list.setOnItemClickListener((p, v, i, id) -> {
            if (i < shown.size()) tap(shown.get(i));
        });
        list.setOnItemLongClickListener((p, v, i, id) -> {
            if (i >= shown.size()) return false;
            v.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
            toggle(shown.get(i));
            return true;
        });
        card.addView(list, new FrameLayout.LayoutParams(-1, -1));

        emptyView = new LinearLayout(this);
        emptyView.setOrientation(LinearLayout.VERTICAL);
        emptyView.setGravity(Gravity.CENTER);
        emptyView.setPadding(dp(32), dp(32), dp(32), dp(96));
        emptySpinner = new ProgressBar(this);
        emptyView.addView(emptySpinner, new LinearLayout.LayoutParams(dp(36), dp(36)));
        emptyIcon = new ImageView(this);
        emptyIcon.setImageResource(R.drawable.ic_folder);
        emptyIcon.setImageTintList(ColorStateList.valueOf(color(R.color.text2)));
        emptyIcon.setAlpha(0.5f);
        emptyView.addView(emptyIcon, new LinearLayout.LayoutParams(dp(56), dp(56)));
        emptyText = text("", 15, R.color.text2);
        emptyText.setGravity(Gravity.CENTER);
        emptyText.setPadding(0, dp(12), 0, 0);
        emptyView.addView(emptyText);
        card.addView(emptyView, new FrameLayout.LayoutParams(-1, -1));
        return card;
    }

    private View fab() {
        LinearLayout b = new LinearLayout(this);
        b.setGravity(Gravity.CENTER_VERTICAL);
        b.setPadding(dp(18), dp(14), dp(22), dp(14));
        b.setBackgroundResource(R.drawable.btn_primary);
        b.setElevation(dp(6));
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.ic_upload);
        icon.setImageTintList(ColorStateList.valueOf(color(R.color.on_accent)));
        b.addView(icon, new LinearLayout.LayoutParams(dp(22), dp(22)));
        TextView label = text("Upload here", 15, R.color.on_accent);
        label.setTypeface(Typeface.DEFAULT_BOLD);
        label.setPadding(dp(10), 0, 0, 0);
        b.addView(label);
        b.setContentDescription("Upload phone files into this folder");
        b.setOnClickListener(v -> pickUpload());
        b.setVisibility(View.GONE);
        return b;
    }

    private View selectionBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(8), dp(8), dp(8), dp(8));
        bar.setBackground(round(color(R.color.card), 16));
        bar.setElevation(dp(8));
        bar.addView(iconButton(R.drawable.ic_close, R.color.text, "Clear selection", v -> {
            selected.clear();
            selectionChanged();
        }));
        selectionLabel = text("", 16, R.color.text);
        selectionLabel.setTypeface(Typeface.DEFAULT_BOLD);
        bar.addView(selectionLabel, new LinearLayout.LayoutParams(0, -2, 1));
        bar.addView(action(R.drawable.ic_download, "Download", R.color.on_tonal,
                v -> download(new ArrayList<>(selected))));
        renameAction = action(R.drawable.ic_edit, "Rename", R.color.text, v -> rename());
        bar.addView(renameAction);
        bar.addView(action(R.drawable.ic_delete, "Trash", R.color.bad, v -> trash()));
        bar.setVisibility(View.GONE);
        return bar;
    }

    private View action(int iconRes, String label, int tint, View.OnClickListener click) {
        LinearLayout a = new LinearLayout(this);
        a.setOrientation(LinearLayout.VERTICAL);
        a.setGravity(Gravity.CENTER);
        a.setPadding(dp(12), dp(6), dp(12), dp(6));
        a.setBackground(Ui.ripple(this, round(color(R.color.card), 16)));
        ImageView icon = new ImageView(this);
        icon.setImageResource(iconRes);
        icon.setImageTintList(ColorStateList.valueOf(color(tint)));
        a.addView(icon, new LinearLayout.LayoutParams(dp(22), dp(22)));
        TextView t = text(label, 12, tint);
        t.setPadding(0, dp(2), 0, 0);
        a.addView(t);
        a.setOnClickListener(click);
        return a;
    }

    private void showMenu(View anchor) {
        PopupMenu m = new PopupMenu(this, anchor);
        Menu menu = m.getMenu();
        menu.add(0, 1, 0, "Show hidden files").setCheckable(true).setChecked(hidden);
        menu.add(0, 2, 1, "New folder").setEnabled(writable);
        menu.add(0, 3, 2, "Select all").setEnabled(!shown.isEmpty());
        menu.add(0, 4, 3, "Transfers");
        m.setOnMenuItemClickListener(item -> {
            switch (item.getItemId()) {
                case 1:
                    hidden = !hidden;
                    open(path);
                    return true;
                case 2:
                    askName("New folder", "Create", "", name -> {
                        JSONObject j = request("mkdir");
                        put(j, "path", path);
                        put(j, "name", name);
                        send(j);
                    });
                    return true;
                case 3:
                    for (JSONObject e : shown) selected.add(child(e));
                    selectionChanged();
                    return true;
                case 4:
                    startActivity(new Intent(this, TransferActivity.class));
                    return true;
                default:
                    return false;
            }
        });
        m.show();
    }

    // ------------------------------------------------------------ browsing --

    private String reopening = "";

    private String lastFolderKey() { return "folder_" + Prefs.deviceAddress(this); }

    private void open(String where) {
        selected.clear();
        selectionChanged();
        list(where, 0);
    }

    private void list(String where, int offset) {
        JSONObject j = request("list");
        listId = j.optInt("id");
        put(j, "path", where);
        put(j, "hidden", hidden);
        put(j, "offset", offset);
        if (offset == 0) {
            problem = null;
            loaded.clear();
            filter();
        }
        send(j);
        int waiting = listId;
        MAIN.postDelayed(() -> {
            if (listId == waiting && current == this) {
                listId = 0;
                problem = "No answer from " + Prefs.deviceName(this)
                        + ".\nIs PhoneLink running there and connected?";
                filter();
            }
        }, ANSWER_MS);
    }

    private void handle(JSONObject msg) {
        String action = msg.optString("action");
        int id = msg.optInt("id");
        boolean ok = msg.optBoolean("ok");
        if ("list".equals(action)) {
            if (id != listId) return;          // an older folder
            listId = 0;
            if (!ok && !reopening.isEmpty()) {
                reopening = "";
                open("");
                return;
            }
            reopening = "";
            if (!ok) {
                problem = msg.optString("error", "Couldn't open that folder");
                filter();
                return;
            }
            problem = null;
            if (msg.optInt("offset") == 0) loaded.clear();
            path = msg.optString("path");
            getPreferences(MODE_PRIVATE).edit().putString(lastFolderKey(), path).apply();
            parent = msg.optString("parent");
            home = msg.optString("home");
            writable = msg.optBoolean("writable");
            more = msg.optBoolean("more");
            JSONArray entries = msg.optJSONArray("entries");
            if (entries != null) {
                for (int i = 0; i < entries.length(); i++) {
                    JSONObject e = entries.optJSONObject(i);
                    if (e != null) loaded.add(e);
                }
            }
            buildPlaces();
            buildCrumbs();
            filter();
            return;
        }
        if (!ok) {
            if (id == uploadId) pendingUpload.clear();
            showBanner(msg.optString("error", "Didn't work"), false);
            return;
        }
        switch (action) {
            case "get": {
                int n = msg.optInt("count");
                int skipped = msg.optInt("skipped");
                showBanner("Downloading " + n + (n == 1 ? " file" : " files") + " to Download/PhoneLink"
                        + (skipped > 0 ? " (folders skipped)" : "") + "  ·  View", true);
                break;
            }
            case "upload":
                if (id == uploadId) startUpload();
                break;
            case "mkdir":
            case "rename":
            case "trash":
                if (msg.optString("path").equals(path)) open(path);
                break;
            default:
                break;
        }
    }

    private void filter() {
        String q = search.getText().toString().trim().toLowerCase(Locale.ROOT);
        shown.clear();
        int dirs = 0, files = 0;
        for (JSONObject e : loaded) {
            if (e.optBoolean("d")) dirs++; else files++;
            if (q.isEmpty() || e.optString("n").toLowerCase(Locale.ROOT).contains(q)) shown.add(e);
        }
        Comparator<JSONObject> folderFirst = Comparator.comparing(e -> !e.optBoolean("d"));
        if (sort == 1) {
            shown.sort(folderFirst.thenComparing(e -> -e.optLong("m")));
        } else if (sort == 2) {
            shown.sort(folderFirst.thenComparing(e -> -e.optLong("s")));
        }   // "Name" is the computer's own order
        adapter.notifyDataSetChanged();
        moreButton.setVisibility(more && q.isEmpty() ? View.VISIBLE : View.GONE);

        boolean loading = listId != 0 && loaded.isEmpty();
        boolean empty = shown.isEmpty();
        emptyView.setVisibility(loading || empty || problem != null ? View.VISIBLE : View.GONE);
        emptySpinner.setVisibility(loading ? View.VISIBLE : View.GONE);
        emptyIcon.setVisibility(loading ? View.GONE : View.VISIBLE);
        if (problem != null) {
            emptyText.setText(problem);
        } else if (loading) {
            emptyText.setText("Opening…");
        } else if (loaded.isEmpty()) {
            emptyText.setText(hidden ? "This folder is empty" : "This folder is empty\n(hidden files aren't shown)");
        } else if (empty) {
            emptyText.setText("Nothing here matches “" + q + "”");
        }
        if (loading || problem != null) {
            summary.setText(loading ? "Loading…" : "");
        } else {
            String s = plural(dirs, "folder") + "  ·  " + plural(files, "file");
            if (more) s += "  ·  more to show";
            summary.setText(s);
        }
        fab.setVisibility(writable && selected.isEmpty() && problem == null ? View.VISIBLE : View.GONE);
    }

    private static String plural(int n, String what) {
        return n + " " + what + (n == 1 ? "" : "s");
    }

    private void tap(JSONObject e) {
        if (!selected.isEmpty()) {
            toggle(e);
        } else if (e.optBoolean("d")) {
            search.setText("");
            open(child(e));
        } else {
            List<String> one = new ArrayList<>();
            one.add(child(e));
            download(one);
        }
    }

    private void toggle(JSONObject e) {
        String p = child(e);
        if (!selected.remove(p)) selected.add(p);
        selectionChanged();
    }

    private void selectionChanged() {
        if (selectionBar == null) return;
        selectionBar.setVisibility(selected.isEmpty() ? View.GONE : View.VISIBLE);
        selectionLabel.setText(selected.size() + " selected");
        renameAction.setVisibility(selected.size() == 1 ? View.VISIBLE : View.GONE);
        if (fab != null) fab.setVisibility(writable && selected.isEmpty() && problem == null
                ? View.VISIBLE : View.GONE);
        if (adapter != null) adapter.notifyDataSetChanged();
    }

    private void showBanner(String message, boolean clickable) {
        banner.setText(message);
        banner.setClickable(clickable);
        banner.setVisibility(View.VISIBLE);
        MAIN.removeCallbacks(hideBanner);
        MAIN.postDelayed(hideBanner, 8000);
    }

    // ------------------------------------------------------------- actions --

    private void download(List<String> paths) {
        if (paths.isEmpty()) return;
        if (!Prefs.receiveFiles(this)) {
            showBanner("Receiving files is turned off in Features", false);
            return;
        }
        if (!FastLink.hasPermission(this)) {
            toast("Allow Nearby devices, for Wi-Fi Direct when there's no shared Wi-Fi");
            requestWifiPermission();
            return;
        }
        List<String> names = new ArrayList<>();
        JSONArray list = new JSONArray();
        for (String p : paths) {
            JSONObject e = entry(p);
            if (e != null && e.optBoolean("d")) continue;   // folders can't be sent
            names.add(p.substring(p.lastIndexOf('/') + 1));
            list.put(p);
        }
        if (list.length() == 0) {
            showBanner("Pick files to download: folders can't be sent", false);
            return;
        }
        FastLink.get(this).expectFromPc(names);
        JSONObject j = request("get");
        put(j, "paths", list);
        send(j);
        showBanner("Asking " + Prefs.deviceName(this) + " for "
                + (names.size() == 1 ? names.get(0) : names.size() + " files") + "…", false);
        selected.clear();
        selectionChanged();
    }

    private void rename() {
        if (selected.size() != 1) return;
        String p = selected.iterator().next();
        String name = p.substring(p.lastIndexOf('/') + 1);
        askName("Rename", "Rename", name, newName -> {
            JSONObject j = request("rename");
            put(j, "path", p);
            put(j, "name", newName);
            send(j);
            selected.clear();
            selectionChanged();
        });
    }

    private void trash() {
        if (selected.isEmpty()) return;
        int n = selected.size();
        new AlertDialog.Builder(this)
                .setTitle("Move " + (n == 1 ? "this item" : n + " items") + " to Trash?")
                .setMessage("They go to the Trash on " + Prefs.deviceName(this)
                        + ", where you can restore them.")
                .setPositiveButton("Move to Trash", (d, w) -> {
                    JSONObject j = request("trash");
                    put(j, "paths", new JSONArray(selected));
                    send(j);
                    selected.clear();
                    selectionChanged();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void pickUpload() {
        if (!writable) {
            showBanner("You can upload only into folders inside your home folder", false);
            return;
        }
        if (!Prefs.sendFiles(this)) {
            showBanner("Sending files is turned off in Features", false);
            return;
        }
        if (!FastLink.hasPermission(this)) {
            toast("Allow Nearby devices, for Wi-Fi Direct when there's no shared Wi-Fi");
            requestWifiPermission();
            return;
        }
        Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE)
                .setType("*/*")
                .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        try {
            startActivityForResult(pick, PICK_UPLOAD);
        } catch (android.content.ActivityNotFoundException e) {
            toast("No file picker on this phone");
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != PICK_UPLOAD || resultCode != RESULT_OK || data == null) return;
        pendingUpload.clear();
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                Uri u = data.getClipData().getItemAt(i).getUri();
                if (u != null) pendingUpload.add(u);
            }
        } else if (data.getData() != null) {
            pendingUpload.add(data.getData());
        }
        if (pendingUpload.isEmpty()) return;
        // Tell the computer where these go first; send once it says yes.
        JSONObject j = request("upload");
        uploadId = j.optInt("id");
        put(j, "dir", path);
        send(j);
        showBanner("Getting " + pretty(path) + " ready…", false);
    }

    private void startUpload() {
        List<FastLink.OutFile> files = ShareActivity.open(this, pendingUpload);
        pendingUpload.clear();
        if (files.isEmpty()) {
            toast("Couldn't open those files");
            return;
        }
        FastLink.get(this).sendFiles(files);
        startActivity(new Intent(this, TransferActivity.class));
    }

    private void requestWifiPermission() {
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{android.Manifest.permission.NEARBY_WIFI_DEVICES,
                    android.Manifest.permission.POST_NOTIFICATIONS}, 2);
        } else {
            requestPermissions(new String[]{android.Manifest.permission.ACCESS_FINE_LOCATION}, 2);
        }
    }

    // ------------------------------------------------------------ messages --

    private JSONObject request(String action) {
        JSONObject j = new JSONObject();
        put(j, "type", "pc_files");
        put(j, "id", NEXT_ID.getAndIncrement());
        put(j, "action", action);
        return j;
    }

    private void send(JSONObject j) {
        out.execute(() -> {
            if (!BluetoothSender.get(this).sendLive(j)) {
                BluetoothSender.get(this).connectNow();
                MAIN.post(() -> {
                    String why = "Not connected to " + Prefs.deviceName(this)
                            + ".\nReconnecting… then tap Refresh.";
                    if ("list".equals(j.optString("action"))) {
                        listId = 0;
                        problem = why;
                        filter();
                    } else {
                        showBanner(why, false);
                    }
                });
            }
        });
    }

    private static void put(JSONObject j, String k, Object v) {
        try {
            j.put(k, v);
        } catch (JSONException ignored) {
        }
    }

    // ---------------------------------------------------------------- rows --

    private View row(JSONObject e) {
        boolean dir = e.optBoolean("d");
        String name = e.optString("n");
        boolean picked = selected.contains(child(e));
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(64));
        row.setPadding(dp(14), dp(8), dp(8), dp(8));
        if (picked) row.setBackgroundColor(color(R.color.tonal));

        int[] kind = kind(name, dir);
        ImageView icon = Ui.hueIcon(this, kind[0], Ui.Hue.values()[kind[1]], 42);
        if (name.startsWith(".")) icon.setAlpha(0.55f);
        row.addView(icon);

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        texts.setPadding(dp(14), 0, dp(8), 0);
        TextView title = text(name, 16, R.color.text);
        title.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        title.setSingleLine(true);
        title.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        texts.addView(title);
        long m = e.optLong("m") * 1000L;
        String when = m > 0 ? DateUtils.getRelativeTimeSpanString(m, System.currentTimeMillis(),
                DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE | DateUtils.FORMAT_ABBREV_MONTH).toString() : "";
        String detail = dir ? "Folder" : Formatter.formatShortFileSize(this, e.optLong("s"));
        TextView sub = text(when.isEmpty() ? detail : detail + "  ·  " + when, 13, R.color.text2);
        sub.setPadding(0, dp(2), 0, 0);
        texts.addView(sub);
        row.addView(texts, new LinearLayout.LayoutParams(0, -2, 1));

        ImageView end = new ImageView(this);
        end.setPadding(dp(10), dp(10), dp(10), dp(10));
        if (!selected.isEmpty()) {
            end.setImageResource(picked ? R.drawable.ic_check : 0);
            end.setImageTintList(ColorStateList.valueOf(color(R.color.on_accent)));
            GradientDrawable ring = new GradientDrawable();
            ring.setShape(GradientDrawable.OVAL);
            if (picked) ring.setColor(color(R.color.accent));
            else ring.setStroke(dp(2), color(R.color.text2));
            end.setPadding(dp(4), dp(4), dp(4), dp(4));
            end.setBackground(ring);
            LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(dp(24), dp(24));
            cp.setMargins(dp(10), 0, dp(10), 0);
            row.addView(end, cp);
        } else if (dir) {
            end.setImageResource(R.drawable.ic_chevron);
            end.setImageTintList(ColorStateList.valueOf(color(R.color.text2)));
            row.addView(end, new LinearLayout.LayoutParams(dp(40), dp(40)));
        } else {
            end.setImageResource(R.drawable.ic_download);
            end.setImageTintList(ColorStateList.valueOf(color(R.color.on_tonal)));
            end.setBackground(getDrawable(R.drawable.icon_button));
            end.setContentDescription("Download " + name);
            end.setOnClickListener(v -> tap(e));
            LinearLayout.LayoutParams dl = new LinearLayout.LayoutParams(dp(40), dp(40));
            dl.setMarginEnd(dp(6));
            row.addView(end, dl);
        }
        return row;
    }

    /** Icon and hue (its ordinal) for a folder or a file type. */
    private static int[] kind(String name, boolean dir) {
        if (dir) return new int[]{R.drawable.ic_folder, Ui.Hue.BLUE.ordinal()};
        int dot = name.lastIndexOf('.');
        String ext = dot > 0 ? name.substring(dot + 1).toLowerCase(Locale.ROOT) : "";
        switch (ext) {
            case "jpg": case "jpeg": case "png": case "gif": case "webp": case "heic": case "bmp": case "svg":
                return new int[]{R.drawable.ic_photo, Ui.Hue.GREEN.ordinal()};
            case "mp4": case "mkv": case "mov": case "avi": case "webm": case "3gp":
                return new int[]{R.drawable.ic_video, Ui.Hue.RED.ordinal()};
            case "mp3": case "wav": case "flac": case "m4a": case "ogg": case "aac": case "opus":
                return new int[]{R.drawable.ic_music, Ui.Hue.PURPLE.ordinal()};
            case "pdf":
                return new int[]{R.drawable.ic_doc, Ui.Hue.RED.ordinal()};
            case "doc": case "docx": case "odt": case "txt": case "md": case "rtf": case "xls": case "xlsx":
            case "csv": case "ods": case "ppt": case "pptx": case "odp":
                return new int[]{R.drawable.ic_doc, Ui.Hue.BLUE.ordinal()};
            case "zip": case "tar": case "gz": case "xz": case "7z": case "rar": case "bz2": case "zst":
            case "deb": case "rpm": case "iso":
                return new int[]{R.drawable.ic_archive, Ui.Hue.AMBER.ordinal()};
            case "py": case "js": case "ts": case "java": case "kt": case "c": case "cpp": case "h": case "sh":
            case "json": case "xml": case "html": case "css": case "go": case "rs": case "yml": case "yaml":
                return new int[]{R.drawable.ic_code, Ui.Hue.TEAL.ordinal()};
            case "apk":
                return new int[]{R.drawable.ic_file, Ui.Hue.GREEN.ordinal()};
            default:
                return new int[]{R.drawable.ic_file, Ui.Hue.GREY.ordinal()};
        }
    }

    // ------------------------------------------------------------- helpers --

    private ImageView iconButton(int res, int tint, String label, View.OnClickListener click) {
        ImageView b = new ImageView(this);
        b.setImageResource(res);
        b.setImageTintList(ColorStateList.valueOf(color(tint)));
        b.setPadding(dp(10), dp(10), dp(10), dp(10));
        b.setBackground(getDrawable(R.drawable.row_bg));
        b.setContentDescription(label);
        b.setOnClickListener(click);
        b.setLayoutParams(new LinearLayout.LayoutParams(dp(44), dp(44)));
        return b;
    }

    private GradientDrawable round(int c, int radiusDp) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(c);
        g.setCornerRadius(dp(radiusDp));
        return g;
    }

    private TextView text(String s, int sp, int colorRes) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(color(colorRes));
        return t;
    }

    private LinearLayout.LayoutParams lp(int w, int h, int l, int t, int r, int b) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
        p.setMargins(l, t, r, b);
        return p;
    }

    private int color(int res) {
        return getColor(res);
    }

    private interface NameAction {
        void run(String name);
    }

    private void askName(String heading, String verb, String initial, NameAction action) {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setText(initial);
        int dot = initial.lastIndexOf('.');
        input.setSelection(0, dot > 0 ? dot : initial.length());
        LinearLayout box = new LinearLayout(this);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        box.addView(input, new LinearLayout.LayoutParams(-1, -2));
        new AlertDialog.Builder(this)
                .setTitle(heading)
                .setView(box)
                .setPositiveButton(verb, (d, w) -> {
                    String name = input.getText().toString().trim();
                    if (name.isEmpty() || name.contains("/") || name.equals(".") || name.equals("..")) {
                        toast("That isn't a valid name");
                    } else {
                        action.run(name);
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private String child(JSONObject e) {
        String name = e.optString("n");
        return path.endsWith("/") ? path + name : path + "/" + name;
    }

    private JSONObject entry(String fullPath) {
        for (JSONObject e : loaded) if (child(e).equals(fullPath)) return e;
        return null;
    }

    /** ~ for the home folder, like a terminal. */
    private String pretty(String p) {
        if (!home.isEmpty() && (p.equals(home) || p.startsWith(home + "/"))) return "~" + p.substring(home.length());
        return p;
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_LONG).show();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
