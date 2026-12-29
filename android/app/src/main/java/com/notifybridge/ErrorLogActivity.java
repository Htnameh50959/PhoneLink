package com.notifybridge;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/** The error log: read it, copy it, send it, clear it. */
public class ErrorLogActivity extends Activity {
    private TextView log;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setTitle("Error log");
        ScrollView scroll = new ScrollView(this);
        scroll.setClipToPadding(false);
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        int pad = Ui.dp(this, 20);
        list.setPadding(pad, pad, pad, pad);
        scroll.addView(list);
        setContentView(scroll);
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            int[] bars = Ui.bars(insets);
            list.setPadding(pad + bars[0], pad + bars[1], pad + bars[2], pad + bars[3]);
            return insets;
        });

        list.addView(Ui.circleButton(this, R.drawable.ic_back, "Back", v -> finish()));
        TextView title = Ui.pageTitle(this, "Error log");
        title.setPadding(0, Ui.dp(this, 16), 0, 0);
        list.addView(title);
        TextView about = Ui.text(this, 14, R.color.text2, false);
        about.setText("Connection problems, crashes and freezes on this phone. Your notifications' text is never in it, "
                + "but device and file names can be.");
        about.setPadding(0, Ui.dp(this, 4), 0, Ui.dp(this, 12));
        list.addView(about);

        LinearLayout buttons = new LinearLayout(this);
        button(buttons, "Copy", Ui.Pill.PRIMARY, v -> {
            ClipboardManager cm = getSystemService(ClipboardManager.class);
            if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("PhoneLink error log", log.getText()));
            Toast.makeText(this, "Copied", Toast.LENGTH_SHORT).show();
        });
        button(buttons, "Share", Ui.Pill.TONAL, v -> startActivity(Intent.createChooser(
                new Intent(Intent.ACTION_SEND).setType("text/plain")
                        .putExtra(Intent.EXTRA_SUBJECT, "PhoneLink error log")
                        .putExtra(Intent.EXTRA_TEXT, log.getText().toString()), "Share error log")));
        button(buttons, "Clear", Ui.Pill.DANGER, v -> {
            ErrorLog.clear(this);
            fill();
        });
        list.addView(buttons);

        LinearLayout card = Ui.card(this);
        card.setPadding(Ui.dp(this, 14), Ui.dp(this, 14), Ui.dp(this, 14), Ui.dp(this, 14));
        log = Ui.text(this, 12, R.color.text, false);
        log.setTypeface(Typeface.MONOSPACE);
        log.setTextIsSelectable(true);
        card.addView(log);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = Ui.dp(this, 14);
        list.addView(card, lp);
    }

    private void button(LinearLayout row, String text, Ui.Pill kind, View.OnClickListener click) {
        TextView b = Ui.text(this, 15, R.color.text, true);
        b.setText(text);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(Ui.dp(this, 44));
        Ui.stylePill(b, kind);
        b.setOnClickListener(click);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1);
        if (row.getChildCount() > 0) lp.leftMargin = Ui.dp(this, 8);
        row.addView(b, lp);
    }

    @Override
    protected void onResume() {
        super.onResume();
        fill();
    }

    private void fill() { log.setText(ErrorLog.report(this)); }
}
