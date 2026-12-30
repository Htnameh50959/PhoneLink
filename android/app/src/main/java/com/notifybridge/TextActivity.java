package com.notifybridge;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import com.google.mlkit.common.MlKitException;
import com.google.mlkit.vision.common.InputImage;
import com.google.mlkit.vision.text.TextRecognition;
import com.google.mlkit.vision.text.TextRecognizer;
import com.google.mlkit.vision.text.latin.TextRecognizerOptions;

import java.io.IOException;
import java.util.Set;

/**
 * The text in a picture, to copy or put on the computer's clipboard. The picture is read on this
 * phone (Google Play services does it, and fetches what it needs the first time).
 */
public class TextActivity extends Activity {

    private static final int PICK = 1, TRIES = 12;
    private TextRecognizer reader;
    private TextView note;
    private EditText words;
    private View buttons;
    private boolean closed;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        int pad = Ui.dp(this, 16);
        page.setOnApplyWindowInsetsListener((v, insets) -> {
            int[] bars = Ui.bars(insets);
            int keyboard = android.os.Build.VERSION.SDK_INT >= 30
                    ? insets.getInsets(android.view.WindowInsets.Type.ime()).bottom : 0;
            v.setPadding(bars[0] + pad, bars[1] + pad, bars[2] + pad, Math.max(bars[3], keyboard) + pad);
            return insets;
        });
        page.setPadding(pad, pad, pad, pad);
        page.addView(Ui.pageTitle(this, "Text from a picture"));
        note = Ui.text(this, 14, R.color.text2, false);
        note.setPadding(0, Ui.dp(this, 8), 0, Ui.dp(this, 12));
        page.addView(note);

        words = new EditText(this);
        words.setTextSize(16);
        words.setTextColor(getColor(R.color.text));
        words.setBackground(null);
        words.setGravity(Gravity.TOP);
        words.setPadding(pad, pad, pad, pad);
        words.setInputType(EditorInfo.TYPE_CLASS_TEXT | EditorInfo.TYPE_TEXT_FLAG_MULTI_LINE
                | EditorInfo.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackground(Ui.round(this, getColor(R.color.card), 14));
        scroll.addView(words, new ViewGroup.LayoutParams(-1, -2));
        page.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1f));

        LinearLayout row = new LinearLayout(this);
        row.addView(button("Copy", Ui.Pill.TONAL, v -> copy()), half(false));
        row.addView(button("Send to computer", Ui.Pill.PRIMARY, v -> sendToComputer()), half(true));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = Ui.dp(this, 12);
        page.addView(row, lp);
        buttons = row;
        setContentView(page);

        if (saved != null && saved.getString("text") != null) {
            show(saved.getString("text"));
            return;
        }
        Set<Uri> shared = ShareActivity.shared(getIntent());
        if (!shared.isEmpty()) read(shared.iterator().next());
        else if (saved == null) pick();
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (words.getVisibility() == View.VISIBLE) out.putString("text", words.getText().toString());
    }

    @Override
    protected void onDestroy() {
        closed = true;
        if (reader != null) reader.close();
        super.onDestroy();
    }

    private void pick() {
        busy("Choose a picture");
        try {
            startActivityForResult(new Intent(Intent.ACTION_GET_CONTENT).setType("image/*")
                    .addCategory(Intent.CATEGORY_OPENABLE), PICK);
        } catch (ActivityNotFoundException e) {
            busy("This phone has no app to choose a picture with. Share one to PhoneLink instead.");
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != PICK) return;
        if (result == RESULT_OK && data != null && data.getData() != null) read(data.getData());
        else finish();
    }

    private void read(Uri picture) {
        busy("Reading the picture…");
        try {
            InputImage image = InputImage.fromFilePath(this, picture);
            if (reader == null) reader = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS);
            read(image, 1);
        } catch (IOException | RuntimeException e) {
            busy("That picture can't be opened.");
        }
    }

    private void read(InputImage image, int attempt) {
        reader.process(image).addOnSuccessListener(found -> {
            if (closed) return;
            if (found.getText().trim().isEmpty()) busy("No text was found in this picture. Only Latin letters can be read.");
            else show(found.getText());
        }).addOnFailureListener(e -> {
            if (closed) return;
            boolean fetching = e instanceof MlKitException && ((MlKitException) e).getErrorCode() == MlKitException.UNAVAILABLE;
            if (fetching && attempt < TRIES) {
                busy("Google Play services is getting what it needs to read text. This happens once and needs the internet…");
                note.postDelayed(() -> {
                    if (!closed) read(image, attempt + 1);
                }, 5000);
            } else {
                busy(fetching ? "Google Play services isn't ready to read text yet. Try again in a few minutes, with the internet on."
                        : "The text couldn't be read: " + e.getMessage());
            }
        });
    }

    private void busy(String text) {
        note.setText(text);
        words.setVisibility(View.INVISIBLE);
        buttons.setVisibility(View.GONE);
    }

    private void show(String text) {
        note.setText("You can correct it here first.");
        words.setText(text);
        words.setVisibility(View.VISIBLE);
        buttons.setVisibility(View.VISIBLE);
    }

    private void copy() {
        getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("Text", words.getText().toString()));
        toast("Copied");
    }

    private void sendToComputer() {
        String text = words.getText().toString();
        if (text.trim().isEmpty()) return;
        if (Prefs.deviceAddress(this) == null) toast("Choose your computer in PhoneLink first");
        else if (!Prefs.sendText(this)) toast("Sending copied text is turned off in PhoneLink");
        else {
            FastLink.get(this).sendClipboard(text);
            toast("Copied to " + Prefs.deviceName(this));
            finish();
        }
    }

    private TextView button(String label, Ui.Pill kind, View.OnClickListener click) {
        TextView t = Ui.text(this, 15, R.color.text, true);
        t.setText(label);
        Ui.stylePill(t, kind);
        t.setGravity(Gravity.CENTER);
        t.setClickable(true);
        t.setOnClickListener(click);
        return t;
    }

    private LinearLayout.LayoutParams half(boolean second) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, Ui.dp(this, 48), 1f);
        if (second) lp.setMarginStart(Ui.dp(this, 10));
        return lp;
    }

    private void toast(String s) {
        Toast.makeText(getApplicationContext(), s, Toast.LENGTH_SHORT).show();
    }
}
