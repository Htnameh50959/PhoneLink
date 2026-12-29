package com.notifybridge;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.text.format.DateUtils;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * "Clipboard history": what was copied on the computer or sent to it. Tap to copy
 * here; the menu opens a link here or on the computer, and pins. Deleting is only
 * possible on the computer.
 */
public final class ClipHistoryActivity extends Activity {

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final long ANSWER_MS = 12_000;
    private static ClipHistoryActivity current;

    private final ExecutorService out = Executors.newSingleThreadExecutor();
    private LinearLayout card;
    private TextView state;
    private final Runnable noAnswer = () -> say("No answer from " + Prefs.deviceName(this) + ". This is what it said last time.");

    static void onReply(boolean ok, List<ClipHistory.Item> items, String error) {
        MAIN.post(() -> {
            ClipHistoryActivity a = current;
            if (a == null) return;
            MAIN.removeCallbacks(a.noAnswer);
            a.show(items);
            a.say(!error.isEmpty() ? Rules.oneLine(error, "", 200) : items.isEmpty() ? "Nothing copied yet" : "Tap to copy to this phone");
        });
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        // Copied text can be private: not in the app switcher's picture, not in screenshots.
        getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);
        setTitle("Clipboard history");
        ScrollView scroll = new ScrollView(this);
        scroll.setClipToPadding(false);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        int pad = Ui.dp(this, 20), top = Ui.dp(this, 16);
        page.setPadding(pad, top, pad, pad);
        scroll.addView(page);
        setContentView(scroll);
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            int[] bars = Ui.bars(insets);
            page.setPadding(pad + bars[0], top + bars[1], pad + bars[2], pad + bars[3]);
            return insets;
        });

        LinearLayout head = new LinearLayout(this);
        head.addView(Ui.circleButton(this, R.drawable.ic_back, "Back", v -> finish()));
        head.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1));
        head.addView(Ui.circleButton(this, R.drawable.ic_refresh, "Refresh", v -> refresh()));
        page.addView(head);
        TextView title = Ui.pageTitle(this, "Clipboard history");
        title.setPadding(Ui.dp(this, 2), top, 0, 0);
        page.addView(title);
        state = Ui.text(this, 14, R.color.text2, false);
        state.setPadding(Ui.dp(this, 2), Ui.dp(this, 4), 0, top);
        page.addView(state);
        card = Ui.card(this);
        page.addView(card);
        current = this;
        show(ClipHistory.kept(this));
    }

    @Override
    protected void onResume() {
        super.onResume();
        current = this;
        RemoteLink.get(this).want();
        refresh();
    }

    @Override
    protected void onDestroy() {
        if (current == this) current = null;
        MAIN.removeCallbacks(noAnswer);
        out.shutdown();
        super.onDestroy();
    }

    private void refresh() {
        String pc = Prefs.deviceName(this);
        if (Prefs.deviceAddress(this) == null) {
            say("Choose your computer in PhoneLink first");
        } else if (BluetoothSender.get(this).state() != BluetoothSender.State.CONNECTED) {
            say("Not connected to " + pc + (card.getChildCount() > 0 ? ". This is what it said last time." : ""));
        } else if (!Prefs.pcCan(this, "clip_history")) {
            say("Update PhoneLink on " + pc + " to see its clipboard history here");
        } else {
            say("Asking " + pc + "…");
            send(() -> ClipHistory.ask(this));
        }
    }

    private void send(java.util.concurrent.Callable<Boolean> message) {
        MAIN.removeCallbacks(noAnswer);
        MAIN.postDelayed(noAnswer, ANSWER_MS);
        out.execute(() -> {
            boolean ok = false;
            try {
                ok = message.call();
            } catch (Exception ignored) {
            }
            if (!ok) MAIN.post(() -> {
                MAIN.removeCallbacks(noAnswer);
                say("Not connected to " + Prefs.deviceName(this));
            });
        });
    }

    private void say(String s) { state.setText(s); }

    private void show(List<ClipHistory.Item> items) {
        card.removeAllViews();
        card.setVisibility(items.isEmpty() ? View.GONE : View.VISIBLE);
        for (ClipHistory.Item item : items) {
            if (card.getChildCount() > 0) card.addView(Ui.divider(this, 68));
            String link = Rules.onlyLink(item.text);
            Ui.Row row = new Ui.Row(this, link != null ? R.drawable.ic_link : R.drawable.ic_clipboard,
                    link != null ? Ui.Hue.BLUE : Ui.Hue.INDIGO, item.text.trim(), about(item));
            row.title.setMaxLines(3);
            row.title.setEllipsize(TextUtils.TruncateAt.END);
            row.view.setGravity(Gravity.CENTER_VERTICAL);
            row.view.setOnClickListener(v -> copy(item));
            View more = Ui.circleButton(this, R.drawable.ic_more, "More", v -> menu(v, item));
            row.view.addView(more);
            card.addView(row.view);
        }
    }

    private static String about(ClipHistory.Item i) {
        StringBuilder s = new StringBuilder(i.pinned ? "Pinned" : "");
        for (String part : new String[]{i.from, i.at <= 0 ? "" : String.valueOf(DateUtils.getRelativeTimeSpanString(
                i.at, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS)), i.cut ? "Shortened" : "",
                i.soon ? "Forgotten soon" : ""}) {
            if (!part.isEmpty()) s.append(s.length() > 0 ? " · " : "").append(part);
        }
        return s.toString();
    }

    private void menu(View anchor, ClipHistory.Item item) {
        String link = Rules.firstLink(item.text);
        PopupMenu m = new PopupMenu(this, anchor);
        m.getMenu().add(0, 1, 0, "Copy");
        if (link != null) {
            m.getMenu().add(0, 2, 0, "Open link here");
            m.getMenu().add(0, 3, 0, "Open link on computer");
        }
        m.getMenu().add(0, 4, 0, item.pinned ? "Unpin" : "Pin");
        m.setOnMenuItemClickListener(i -> {
            switch (i.getItemId()) {
                case 1: copy(item); break;
                case 2:
                    try {
                        startActivity(FastLink.viewLink(link));
                    } catch (RuntimeException e) {
                        toast("No app can open this link");
                    }
                    break;
                case 3: out.execute(() -> {
                    String why = FastLink.get(this).openOnComputer(link);
                    toast(why == null ? "Opening on " + Prefs.deviceName(this) : why);
                }); break;
                default: send(() -> ClipHistory.pin(this, item.id, !item.pinned));
            }
            return true;
        });
        m.show();
    }

    private void copy(ClipHistory.Item item) {
        ClipboardManager cm = getSystemService(ClipboardManager.class);
        if (cm == null) return;
        ClipData clip = ClipData.newPlainText("From " + Prefs.deviceName(this), item.text);
        if (item.soon) FastLink.markSensitive(clip);
        ClipboardWatcher.get(this).setByUs();
        cm.setPrimaryClip(clip);
        if (android.os.Build.VERSION.SDK_INT < 33) toast("Copied");   // newer Android shows its own
    }

    private void toast(String s) {
        MAIN.post(() -> Toast.makeText(getApplicationContext(), s, Toast.LENGTH_SHORT).show());
    }
}
