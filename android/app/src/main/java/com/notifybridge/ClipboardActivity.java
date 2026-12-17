package com.notifybridge;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;

/**
 * An invisible screen that holds focus for a moment: Android 10+ only lets an
 * app read the clipboard while it has focus. Reads the copy, sends it to the
 * computer (ClipboardWatcher), and closes.
 */
public final class ClipboardActivity extends Activity {

    /** Opened by the user (shortcut, notification): say what happened. */
    static final String EXTRA_MANUAL = "manual";

    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean done;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // Never linger if focus doesn't come (another window on top).
        handler.postDelayed(this::close, 2_000);
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (!hasFocus || done) return;
        done = true;
        boolean manual = getIntent().getBooleanExtra(EXTRA_MANUAL, false);
        String result = ClipboardWatcher.get(this).readAndSend(this, manual);
        if (result != null && manual) {
            Toast.makeText(getApplicationContext(), result, Toast.LENGTH_SHORT).show();
        }
        close();
    }

    private void close() {
        handler.removeCallbacksAndMessages(null);
        if (isFinishing()) return;
        finish();
        overridePendingTransition(0, 0);
    }
}
