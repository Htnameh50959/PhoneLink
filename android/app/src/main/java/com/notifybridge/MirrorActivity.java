package com.notifybridge;

import android.app.Activity;
import android.content.Intent;
import android.media.projection.MediaProjectionManager;
import android.os.Bundle;

/** Asks Android "Start sharing your screen?" and hands the answer to {@link MirrorService}. */
public final class MirrorActivity extends Activity {

    private static final int ASK = 1;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (!Prefs.screenSharing(this)) {
            finish();
            return;
        }
        if (saved != null) return; // the question is already showing
        if (MirrorService.running()) {
            finish();
            return;
        }
        MediaProjectionManager mpm = getSystemService(MediaProjectionManager.class);
        startActivityForResult(mpm.createScreenCaptureIntent(), ASK);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == ASK && resultCode == RESULT_OK && data != null) {
            startForegroundService(new Intent(this, MirrorService.class)
                    .putExtra(MirrorService.EXTRA_CODE, resultCode)
                    .putExtra(MirrorService.EXTRA_DATA, data));
        }
        finish();
    }
}
