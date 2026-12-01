package com.notifybridge;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Typeface;
import android.os.Bundle;
import android.text.InputType;
import android.text.format.DateUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * PhoneLink notes on the phone. The computer's Notes workspace syncs with
 * these (see {@link NotesStore}); the computer can also open one here
 * ("open_note") so writing continues on the phone.
 */
public final class NotesActivity extends Activity {

    static final String EXTRA_NOTE = "note_id";

    private final List<JSONObject> items = new ArrayList<>();
    private BaseAdapter adapter;
    private TextView empty;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setTitle("Notes");
        int pad = dp(16);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("Notes");
        title.setTextSize(24);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        root.addView(title);
        TextView sub = new TextView(this);
        sub.setText("Synced with " + Prefs.deviceName(this) + " while PhoneLink is connected");
        sub.setPadding(0, dp(2), 0, dp(12));
        root.addView(sub);

        Button add = new Button(this);
        add.setText("New note");
        add.setOnClickListener(v -> edit(null));
        root.addView(add, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));

        empty = new TextView(this);
        empty.setText("No notes yet. Notes you write here or on the computer appear in both places.");
        empty.setGravity(Gravity.CENTER);
        empty.setPadding(pad, dp(40), pad, pad);
        root.addView(empty);

        ListView list = new ListView(this);
        adapter = new BaseAdapter() {
            @Override public int getCount() { return items.size(); }
            @Override public Object getItem(int i) { return items.get(i); }
            @Override public long getItemId(int i) { return i; }

            @Override
            public View getView(int i, View convert, ViewGroup parent) {
                LinearLayout row = new LinearLayout(NotesActivity.this);
                row.setOrientation(LinearLayout.VERTICAL);
                row.setPadding(dp(4), dp(12), dp(4), dp(12));
                JSONObject n = items.get(i);
                TextView t = new TextView(NotesActivity.this);
                t.setText(n.optString("title"));
                t.setTextSize(17);
                t.setTypeface(Typeface.DEFAULT_BOLD);
                TextView b = new TextView(NotesActivity.this);
                String body = n.optString("body").replace('\n', ' ');
                b.setText((body.length() > 90 ? body.substring(0, 90) + "…" : body) + "  ·  "
                        + DateUtils.getRelativeTimeSpanString(n.optLong("updated")));
                row.addView(t);
                row.addView(b);
                return row;
            }
        };
        list.setAdapter(adapter);
        list.setOnItemClickListener((p, v, i, id) -> edit(items.get(i).optString("id")));
        list.setOnItemLongClickListener((p, v, i, id) -> {
            String noteId = items.get(i).optString("id");
            new AlertDialog.Builder(this).setTitle("Delete this note?")
                    .setMessage("It is deleted on the computer too at the next sync.")
                    .setPositiveButton("Delete", (d, w) -> {
                        NotesStore.get(this).delete(noteId);
                        refresh();
                    })
                    .setNegativeButton("Cancel", null).show();
            return true;
        });
        root.addView(list, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(root);
        refresh();
        String open = getIntent().getStringExtra(EXTRA_NOTE);
        if (open != null) edit(open);
    }

    @Override
    protected void onResume() {
        super.onResume();
        refresh();
    }

    private void refresh() {
        items.clear();
        items.addAll(NotesStore.get(this).visible());
        adapter.notifyDataSetChanged();
        empty.setVisibility(items.isEmpty() ? View.VISIBLE : View.GONE);
    }

    private void edit(String id) {
        JSONObject n = id != null ? NotesStore.get(this).note(id) : null;
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        EditText title = new EditText(this);
        title.setHint("Title");
        title.setSingleLine(true);
        EditText body = new EditText(this);
        body.setHint("Write something");
        body.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        body.setMinLines(6);
        body.setGravity(Gravity.TOP);
        if (n != null) {
            title.setText(n.optString("title"));
            body.setText(n.optString("body"));
        }
        box.addView(title);
        box.addView(body);
        new AlertDialog.Builder(this)
                .setTitle(n != null ? "Edit note" : "New note")
                .setView(box)
                .setPositiveButton("Save", (d, w) -> {
                    NotesStore.get(this).edit(id, title.getText().toString(), body.getText().toString());
                    refresh();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
