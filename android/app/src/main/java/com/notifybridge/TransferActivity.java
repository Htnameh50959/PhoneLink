package com.notifybridge;

import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Transfer progress, the LocalSend way: where the files are going, one bar for
 * the whole batch with speed and time left, then every file with its own bar
 * and state. Cancel while it runs, Done when it's finished.
 */
public class TransferActivity extends Activity {

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            render();
            handler.postDelayed(this, 250);
        }
    };

    private TextView title, subtitle, counts, nowText, percent, speedText, leftText, empty, requestText;
    private int shownBatch = -1;
    private LinearLayout requestCard, overallCard;
    private ProgressBar overall;
    private LinearLayout rows;
    private Button action, pauseButton;
    private LinearLayout historyBox;
    private TextView historyLabel;
    private long historyAt;
    private String historyShown = "";
    private final Map<Integer, Row> rowViews = new HashMap<>();

    // smoothed speed
    private long lastBytes = -1, lastAt;
    private double bytesPerSec;

    private final class Row {
        final ImageView icon;
        final TextView name, detail;
        final ProgressBar bar;

        Row(FastLink.Transfer t) {
            LinearLayout row = new LinearLayout(TransferActivity.this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(16), dp(12), dp(16), dp(12));

            Object[] look = kind(t.mime);
            icon = Ui.hueIcon(TransferActivity.this, (Integer) look[0], (Ui.Hue) look[1], 44);
            row.addView(icon);

            LinearLayout col = new LinearLayout(TransferActivity.this);
            col.setOrientation(LinearLayout.VERTICAL);
            col.setPadding(dp(14), 0, 0, 0);
            name = text(15, R.color.text, true);
            name.setSingleLine(true);
            name.setEllipsize(TextUtils.TruncateAt.MIDDLE);
            name.setText(t.name);
            col.addView(name);
            bar = new ProgressBar(TransferActivity.this, null, android.R.attr.progressBarStyleHorizontal);
            bar.setMax(1000);
            Ui.meter(bar);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(6));
            lp.topMargin = dp(8);
            lp.bottomMargin = dp(6);
            col.addView(bar, lp);
            detail = text(12.5f, R.color.text2, false);
            col.addView(detail);
            row.addView(col, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

            if (rows.getChildCount() > 0) rows.addView(Ui.divider(TransferActivity.this, 74));
            rows.addView(row);
        }

        void update(FastLink.Transfer t, boolean asking) {
            if (!t.name.contentEquals(name.getText())) name.setText(t.name);
            int p = (int) (t.done * 1000 / Math.max(1, t.size));
            bar.setProgress(t.state == FastLink.Transfer.State.DONE ? 1000 : p);
            int tint;
            String d;
            switch (t.state) {
                case WAITING:
                    if (FastLink.get(TransferActivity.this).paused() && t.startedAt > 0) {
                        d = FastLink.size(t.done) + " of " + FastLink.size(t.size) + " · Paused";
                        tint = R.color.warn;
                    } else if (t.reconnecting()) {
                        d = FastLink.size(t.done) + " of " + FastLink.size(t.size) + " · Reconnecting…";
                        tint = R.color.warn;
                    } else {
                        d = FastLink.size(t.size) + (asking && !t.outgoing ? " · Waiting for you to accept" : " · Waiting");
                        tint = R.color.idle;
                    }
                    break;
                case ACTIVE:
                    d = FastLink.size(t.done) + " of " + FastLink.size(t.size) + " · " + (p / 10) + "%"
                            + (t.outgoing ? " · Sending" : " · Receiving");
                    tint = R.color.accent;
                    break;
                case DONE:
                    long ms = Math.max(1, t.endedAt - t.startedAt);
                    d = FastLink.size(t.size) + " · " + (t.outgoing ? "Sent" : "Saved") + " · " + mbit(t.size * 1000.0 / ms);
                    tint = R.color.good;
                    if (!t.outgoing && t.savedAs != null) {
                        d += " · Tap to open, hold to rename";
                        View row = (View) name.getParent().getParent();
                        row.setOnClickListener(v -> open(t.savedAs, t.mime));
                        row.setOnLongClickListener(v -> {
                            rename(t.savedAs, t.name);
                            return true;
                        });
                    }
                    break;
                case CANCELED:
                    d = FastLink.size(t.size) + " · " + (t.error != null ? t.error : "Cancelled");
                    tint = R.color.idle;
                    break;
                default:
                    d = "Failed" + (t.error != null ? " · " + t.error : "");
                    tint = R.color.bad;
            }
            detail.setText(d);
            detail.setTextColor(color(t.state == FastLink.Transfer.State.FAILED ? R.color.bad : R.color.text2));
            bar.setProgressTintList(ColorStateList.valueOf(color(tint)));
            bar.setIndeterminate(false);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        ScrollView scroll = new ScrollView(this);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        content.setPadding(pad, dp(28), pad, dp(28));
        scroll.addView(content);
        setContentView(scroll);
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            int top, bottom;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars());
                top = bars.top;
                bottom = bars.bottom;
            } else {
                top = insets.getSystemWindowInsetTop();
                bottom = insets.getSystemWindowInsetBottom();
            }
            content.setPadding(pad, dp(28) + top, pad, dp(28) + bottom);
            return insets;
        });

        title = Ui.bold(this, 28, R.color.text);
        title.setLetterSpacing(-0.02f);
        content.addView(title);
        subtitle = text(14, R.color.text2, false);
        LinearLayout.LayoutParams sl = wrap();
        sl.topMargin = dp(4);
        content.addView(subtitle, sl);
        // "5 selected · 2 transferring · 3 done": always visible, also while connecting
        counts = text(13.5f, R.color.on_tonal, true);
        LinearLayout.LayoutParams cnl = wrap();
        cnl.topMargin = dp(8);
        content.addView(counts, cnl);

        // incoming request: Accept / Decline before anything moves
        requestCard = new LinearLayout(this);
        requestCard.setOrientation(LinearLayout.VERTICAL);
        requestCard.setBackgroundResource(R.drawable.hero_card);
        requestCard.setPadding(dp(20), dp(20), dp(20), dp(20));
        requestCard.setVisibility(View.GONE);
        LinearLayout.LayoutParams rl = wrapWide();
        rl.topMargin = dp(20);
        content.addView(requestCard, rl);
        requestText = text(15, R.color.text, false);
        requestText.setLineSpacing(dp(3), 1f);
        LinearLayout requestHead = new LinearLayout(this);
        requestHead.setGravity(Gravity.CENTER_VERTICAL);
        ImageView requestIcon = Ui.hueIcon(this, R.drawable.ic_download, Ui.Hue.BLUE, 48);
        ((LinearLayout.LayoutParams) requestIcon.getLayoutParams()).setMarginEnd(dp(14));
        requestHead.addView(requestIcon);
        requestHead.addView(requestText, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        requestCard.addView(requestHead);
        LinearLayout answers = new LinearLayout(this);
        answers.setOrientation(LinearLayout.HORIZONTAL);
        Button decline = pill("Decline", false);
        decline.setOnClickListener(v -> FastLink.get(this).answer(false));
        Button accept = pill("Accept", true);
        accept.setOnClickListener(v -> FastLink.get(this).answer(true));
        answers.addView(decline, new LinearLayout.LayoutParams(0, dp(48), 1f));
        LinearLayout.LayoutParams accl = new LinearLayout.LayoutParams(0, dp(48), 1f);
        accl.setMarginStart(dp(10));
        answers.addView(accept, accl);
        LinearLayout.LayoutParams ansl = wrapWide();
        ansl.topMargin = dp(16);
        requestCard.addView(answers, ansl);

        // overall card: big percent, bar, speed and time left
        LinearLayout card = new LinearLayout(this);
        overallCard = card;
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackgroundResource(R.drawable.card);
        card.setPadding(dp(20), dp(20), dp(20), dp(20));
        LinearLayout.LayoutParams cl = wrapWide();
        cl.topMargin = dp(20);
        content.addView(card, cl);

        percent = Ui.bold(this, 44, R.color.text);
        percent.setLetterSpacing(-0.03f);
        card.addView(percent);
        nowText = text(13.5f, R.color.text2, false);
        nowText.setSingleLine(true);
        nowText.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        card.addView(nowText);
        overall = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        overall.setMax(1000);
        Ui.meter(overall);
        overall.setProgressTintList(ColorStateList.valueOf(color(R.color.accent)));
        LinearLayout.LayoutParams ol = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(10));
        ol.topMargin = dp(10);
        card.addView(overall, ol);
        LinearLayout stats = new LinearLayout(this);
        stats.setOrientation(LinearLayout.HORIZONTAL);
        speedText = text(13.5f, R.color.text2, false);
        leftText = text(13.5f, R.color.text2, false);
        leftText.setGravity(Gravity.END);
        stats.addView(speedText, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        stats.addView(leftText, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        LinearLayout.LayoutParams stl = wrapWide();
        stl.topMargin = dp(10);
        card.addView(stats, stl);

        TextView filesLabel = Ui.section(this, "Files");
        content.addView(filesLabel, wrap());

        rows = new LinearLayout(this);
        rows.setOrientation(LinearLayout.VERTICAL);
        rows.setBackgroundResource(R.drawable.card);
        content.addView(rows, wrapWide());

        empty = text(14, R.color.text2, false);
        empty.setText("Nothing is being sent or received.\nShare files to PhoneLink, or send them from the computer.");
        empty.setPadding(dp(20), dp(20), dp(20), dp(20));
        rows.addView(empty);

        action = new Button(this);
        action.setAllCaps(false);
        action.setTextSize(16);
        action.setStateListAnimator(null);
        action.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        // Pause / Resume: both sides hold what they send, and continue from where each file stopped
        pauseButton = pill("Pause", false);
        pauseButton.setTextSize(16);
        LinearLayout.LayoutParams pl = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(52));
        pl.topMargin = dp(24);
        content.addView(pauseButton, pl);
        pauseButton.setOnClickListener(v -> {
            FastLink link = FastLink.get(this);
            link.setPaused(!link.paused(), true);
            render();
        });

        LinearLayout.LayoutParams al = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(52));
        al.topMargin = dp(12);
        content.addView(action, al);

        // Saved history: one line per batch, kept after the app closes
        LinearLayout hh = new LinearLayout(this);
        hh.setOrientation(LinearLayout.HORIZONTAL);
        hh.setGravity(Gravity.CENTER_VERTICAL);
        historyLabel = Ui.bold(this, 16, R.color.text);
        historyLabel.setText("History");
        historyLabel.setPadding(dp(6), 0, 0, 0);
        hh.addView(historyLabel, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        TextView clear = text(13, R.color.on_tonal, true);
        clear.setText("Clear");
        Ui.stylePill(clear, Ui.Pill.TONAL);
        clear.setPadding(dp(14), dp(6), dp(14), dp(6));
        clear.setOnClickListener(v -> {
            TransferHistory.clear(this);
            historyAt = 0;
            render();
        });
        hh.addView(clear);
        LinearLayout.LayoutParams hl = wrapWide();
        hl.topMargin = dp(28);
        hl.bottomMargin = dp(2);
        content.addView(hh, hl);
        historyBox = new LinearLayout(this);
        historyBox.setOrientation(LinearLayout.VERTICAL);
        historyBox.setBackgroundResource(R.drawable.card);
        LinearLayout.LayoutParams hbl = wrapWide();
        hbl.topMargin = dp(8);
        content.addView(historyBox, hbl);
    }

    @Override
    protected void onResume() {
        super.onResume();
        handler.post(tick);
    }

    @Override
    protected void onPause() {
        super.onPause();
        handler.removeCallbacks(tick);
    }

    private Button pill(String label, boolean primary) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(15);
        b.setStateListAnimator(null);
        Ui.stylePill(b, primary ? Ui.Pill.PRIMARY : Ui.Pill.TONAL);
        return b;
    }

    private void render() {
        FastLink link = FastLink.get(this);
        List<FastLink.Transfer> list = link.transfers();
        FastLink.Summary sum = link.summary();
        if (sum.batch != shownBatch) {
            // a new batch replaced the list: drop the old rows
            shownBatch = sum.batch;
            rows.removeAllViews();
            rows.addView(empty);
            rowViews.clear();
            lastBytes = -1;
            bytesPerSec = 0;
        }
        String pc = Prefs.deviceName(this);
        String phase = link.phase();
        FastLink.Request req = link.pendingRequest();
        requestCard.setVisibility(req != null ? View.VISIBLE : View.GONE);
        overallCard.setVisibility(req != null ? View.GONE : View.VISIBLE);
        action.setVisibility(req != null ? View.GONE : View.VISIBLE);
        if (req != null) {
            if (req.downloadRequest) {
                requestText.setText(req.from + " wants to download " + req.files.get(0).name + " ("
                        + FastLink.size(req.bytes()) + ").\nAccept to send this file to your computer.");
            } else {
                requestText.setText(req.from + " wants to send you " + req.files.size() + " file"
                        + (req.files.size() == 1 ? "" : "s") + " (" + FastLink.size(req.bytes()) + ").\n"
                        + "They'll be saved in Download/PhoneLink.");
            }
        }

        long total = 0, done = 0;
        int finished = 0, failed = 0, outgoing = 0;
        boolean running = phase != null;
        for (FastLink.Transfer t : list) {
            total += t.size;
            done += t.state == FastLink.Transfer.State.DONE ? t.size : t.done;
            if (t.outgoing) outgoing++;
            if (t.finished()) finished++;
            else running = true;
            if (t.state == FastLink.Transfer.State.FAILED) failed++;
        }

        // The computer's queue told us the whole batch: percent and counts cover all of it.
        total = Math.max(total, sum.bytes);
        if (sum.running && sum.queued > 0) running = true;
        boolean sending = outgoing * 2 >= list.size();
        if (req != null) {
            title.setText("Incoming files");
        } else if (list.isEmpty()) {
            title.setText("Transfers");
        } else {
            title.setText(sum.byComputer
                    ? pc + (sending ? " is downloading from this phone" : " is uploading to this phone")
                    : (sending ? "Sending to " : "Receiving from ") + pc);
        }
        if (req != null) {
            subtitle.setText("From " + req.from);
        } else if (phase != null) {
            subtitle.setText(phase);
        } else if (list.isEmpty()) {
            subtitle.setText("Same Wi-Fi, or Wi-Fi Direct straight between the phone and " + pc
                    + " when you're not on the same network.");
        } else {
            subtitle.setText(running ? (sum.reconnecting > 0 && sum.active == 0
                    ? "Connection dropped · picking up where it stopped…" : "Transferring…")
                    : failed > 0 ? "Finished with problems" : sending ? "All sent to " + pc : "All done · saved in Download/PhoneLink");
        }

        counts.setVisibility(list.isEmpty() ? View.GONE : View.VISIBLE);
        counts.setText(sum.counts() + " · " + FastLink.size(done) + " of " + FastLink.size(total));
        if (sum.current != null && running) {
            nowText.setVisibility(View.VISIBLE);
            nowText.setText((sum.reconnecting > 0 && sum.active == 0 ? "Reconnecting · " : "Now: ") + sum.current);
        } else {
            nowText.setVisibility(View.GONE);
        }

        int p = total > 0 ? (int) (done * 1000 / total) : 0;
        overall.setIndeterminate(phase != null && done == 0);
        overall.setProgress(p);
        percent.setText(list.isEmpty() ? "—" : (p / 10) + "%");
        overall.setProgressTintList(ColorStateList.valueOf(color(
                !running && failed > 0 ? R.color.bad : !running && !list.isEmpty() ? R.color.good : R.color.accent)));

        // speed: smoothed over the last samples
        long now = SystemClock.elapsedRealtime();
        if (lastBytes >= 0 && now > lastAt && done >= lastBytes) {
            double inst = (done - lastBytes) * 1000.0 / (now - lastAt);
            bytesPerSec = bytesPerSec == 0 ? inst : bytesPerSec * 0.7 + inst * 0.3;
        }
        lastBytes = done;
        lastAt = now;
        if (running && phase == null && bytesPerSec > 1) {
            speedText.setText(mbit(bytesPerSec));
            long secs = (long) ((total - done) / bytesPerSec);
            leftText.setText(secs < 1 ? "almost done" : "about " + duration(secs) + " left");
        } else if (!running && !list.isEmpty()) {
            long first = Long.MAX_VALUE, last = 0;
            for (FastLink.Transfer t : list) {
                if (t.startedAt > 0) first = Math.min(first, t.startedAt);
                last = Math.max(last, t.endedAt);
            }
            speedText.setText(first < last ? "Average " + mbit(done * 1000.0 / (last - first)) : "");
            leftText.setText(failed > 0 ? failed + " failed" : "Finished");
        } else {
            speedText.setText(phase != null ? "Wi-Fi Direct" : "");
            leftText.setText("");
        }

        // rows
        empty.setVisibility(list.isEmpty() ? View.VISIBLE : View.GONE);
        if (list.isEmpty() && !rowViews.isEmpty()) {
            rows.removeAllViews();
            rows.addView(empty);
            rowViews.clear();
        }
        for (FastLink.Transfer t : list) {
            Row r = rowViews.get(t.id);
            if (r == null) {
                if (rowViews.isEmpty()) {
                    rows.removeAllViews();
                    rows.addView(empty);
                    empty.setVisibility(View.GONE);
                }
                r = new Row(t);
                rowViews.put(t.id, r);
            }
            r.update(t, req != null);
        }

        // the computer's own downloads are paused on the computer
        pauseButton.setVisibility(running && req == null && !sum.byComputer && sum.phase == null
                ? View.VISIBLE : View.GONE);
        pauseButton.setText(sum.paused ? "Resume" : "Pause");
        if (sum.paused) {
            subtitle.setText("Paused · tap Resume to continue where it stopped");
            leftText.setText("paused");
        }
        renderHistory();
        if (running) {
            action.setText("Cancel");
            Ui.stylePill(action, Ui.Pill.DANGER);
            action.setOnClickListener(v -> link.cancelAll());
        } else {
            action.setText("Done");
            Ui.stylePill(action, Ui.Pill.PRIMARY);
            action.setOnClickListener(v -> finish());
        }
    }

    /** Batches from the saved history (read at most every few seconds). */
    private void renderHistory() {
        long now = SystemClock.elapsedRealtime();
        if (now - historyAt < 3000) return;
        historyAt = now;
        List<TransferHistory.Batch> batches = TransferHistory.batches(this, 20);
        StringBuilder key = new StringBuilder();
        for (TransferHistory.Batch b : batches) key.append(b.id).append(':').append(b.files).append(b.done).append(';');
        if (key.toString().equals(historyShown)) return;
        historyShown = key.toString();
        historyBox.removeAllViews();
        if (batches.isEmpty()) {
            TextView none = text(14, R.color.text2, false);
            none.setText("Finished transfers show up here.");
            none.setPadding(dp(20), dp(16), dp(20), dp(16));
            historyBox.addView(none);
            return;
        }
        String pc = Prefs.deviceName(this);
        java.text.DateFormat time = android.text.format.DateFormat.getTimeFormat(this);
        java.text.DateFormat day = android.text.format.DateFormat.getMediumDateFormat(this);
        for (TransferHistory.Batch b : batches) {
            if (historyBox.getChildCount() > 0) historyBox.addView(Ui.divider(this, 18));
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.VERTICAL);
            row.setPadding(dp(18), dp(13), dp(18), dp(13));
            TextView what = text(15, R.color.text, true);
            what.setSingleLine(true);
            what.setEllipsize(TextUtils.TruncateAt.MIDDLE);
            String files = b.files == 1 ? b.firstName : b.files + " files";
            String dir = b.byComputer ? (b.outgoing ? pc + " downloaded " : pc + " uploaded ")
                    : (b.outgoing ? "Sent " : "Received ");
            what.setText((b.outgoing ? "↑ " : "↓ ") + dir + files);
            row.addView(what);
            TextView detail = text(12.5f, b.failed > 0 ? R.color.bad : R.color.text2, false);
            boolean today = android.text.format.DateUtils.isToday(b.at);
            StringBuilder dt = new StringBuilder(FastLink.size(b.bytes));
            if (b.failed > 0) dt.append(" · ").append(b.failed).append(" failed");
            if (b.cancelled > 0) dt.append(" · ").append(b.cancelled).append(" cancelled");
            dt.append(" · ").append(today ? "" : day.format(new java.util.Date(b.at)) + " ")
                    .append(time.format(new java.util.Date(b.at)));
            detail.setText(dt.toString());
            row.addView(detail);
            if (!b.outgoing && b.done > 0) {
                row.setBackgroundResource(R.drawable.row_bg);
                row.setOnClickListener(v -> openBatch(b.id));
            }
            historyBox.addView(row);
        }
    }

    /** Received files from the history: choose one, then open or rename it. */
    private void openBatch(long id) {
        List<String[]> files = TransferHistory.received(this, id);
        if (files.isEmpty()) return;
        if (files.size() == 1) {
            openOrRename(files.get(0));
            return;
        }
        String[] names = new String[files.size()];
        for (int i = 0; i < names.length; i++) names[i] = files.get(i)[0];
        new android.app.AlertDialog.Builder(this).setTitle("Received files")
                .setItems(names, (d, which) -> openOrRename(files.get(which)))
                .setNegativeButton("Close", null).show();
    }

    private void openOrRename(String[] file) {
        Uri uri = Uri.parse(file[1]);
        new android.app.AlertDialog.Builder(this).setTitle(file[0])
                .setItems(new String[]{"Open", "Rename"}, (d, which) -> {
                    if (which == 1) rename(uri, file[0]);
                    else open(uri, getContentResolver().getType(uri));
                })
                .setNegativeButton("Close", null).show();
    }

    private void open(Uri uri, String mime) {
        if (uri == null) return;
        try {
            startActivity(new Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
        } catch (android.content.ActivityNotFoundException e) {
            toast("No app can open this file");
        } catch (RuntimeException e) {
            toast("The file isn't there any more");
        }
    }

    /** Rename a received file; it keeps its ending, and Android adds "(1)" when the name is taken. */
    private void rename(Uri uri, String old) {
        Ui.askName(this, "Rename file", null, old, wanted -> {
            String name = Rules.fileName(old, wanted);
            if (name == null) {
                toast("That isn't a valid file name");
                return;
            }
            if (name.equals(old)) return;
            android.content.Context app = getApplicationContext();
            new Thread(() -> {
                String now = null;
                try {
                    ContentValues v = new ContentValues();
                    v.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
                    if (app.getContentResolver().update(uri, v, null, null) > 0) {
                        now = name;
                        try (android.database.Cursor c = app.getContentResolver().query(uri,
                                new String[]{MediaStore.MediaColumns.DISPLAY_NAME}, null, null, null)) {
                            if (c != null && c.moveToFirst() && c.getString(0) != null) now = c.getString(0);
                        }
                    }
                } catch (RuntimeException e) {   // moved, deleted, or no longer ours (PhoneLink was reinstalled)
                    android.util.Log.w("PhoneLink", "Couldn't rename a received file", e);
                }
                if (now == null) {
                    toast("Couldn't rename it. It may have been moved or deleted.");
                    return;
                }
                TransferHistory.renamed(app, uri.toString(), now);
                for (FastLink.Transfer t : FastLink.get(app).transfers()) if (uri.equals(t.savedAs)) t.name = now;
                handler.post(() -> {
                    historyShown = "";
                    historyAt = 0;
                });
            }, "rename-file").start();
        });
    }

    private void toast(String s) {
        handler.post(() -> android.widget.Toast.makeText(getApplicationContext(), s, android.widget.Toast.LENGTH_LONG).show());
    }

    // ------------------------------------------------------------- helpers --

    /** Icon and hue for a file's type (the same colours as Computer files). */
    private static Object[] kind(String mime) {
        if (mime == null) return new Object[]{R.drawable.ic_file, Ui.Hue.GREY};
        if (mime.startsWith("image/")) return new Object[]{R.drawable.ic_photo, Ui.Hue.GREEN};
        if (mime.startsWith("video/")) return new Object[]{R.drawable.ic_video, Ui.Hue.RED};
        if (mime.startsWith("audio/")) return new Object[]{R.drawable.ic_music, Ui.Hue.PURPLE};
        if (mime.contains("pdf")) return new Object[]{R.drawable.ic_doc, Ui.Hue.RED};
        if (mime.contains("zip") || mime.contains("compressed") || mime.contains("archive")) {
            return new Object[]{R.drawable.ic_archive, Ui.Hue.AMBER};
        }
        if (mime.contains("android.package")) return new Object[]{R.drawable.ic_file, Ui.Hue.GREEN};
        return new Object[]{R.drawable.ic_file, Ui.Hue.BLUE};
    }

    /** Speed in MB/s (what people compare with ShareMe), with Mbit/s alongside. */
    private static String mbit(double bytesPerSec) {
        double mb = bytesPerSec / 1048576.0;
        double m = bytesPerSec * 8 / 1e6;
        return String.format(Locale.US, mb >= 10 ? "%.0f MB/s" : "%.1f MB/s", mb)
                + String.format(Locale.US, m >= 10 ? " (%.0f Mbit/s)" : " (%.1f Mbit/s)", m);
    }

    private static String duration(long s) {
        if (s < 60) return s + " s";
        if (s < 3600) return (s / 60) + " min " + (s % 60) + " s";
        return (s / 3600) + " h " + (s % 3600 / 60) + " min";
    }

    private TextView text(float sp, int colorRes, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color(colorRes));
        if (bold) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    private LinearLayout.LayoutParams wrap() {
        return new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
    }

    private LinearLayout.LayoutParams wrapWide() {
        return new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
    }

    private int color(int res) {
        return getColor(res);
    }

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
