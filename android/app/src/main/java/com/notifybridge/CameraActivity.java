package com.notifybridge;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.List;

/** Starts the webcam from a screen the user is on (Android only allows camera use then). */
public final class CameraActivity extends Activity {

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        List<String> missing = new ArrayList<>();
        if (CameraService.usesCamera() && !allowed(Manifest.permission.CAMERA)) missing.add(Manifest.permission.CAMERA);
        if (CameraService.usesMic() && !allowed(Manifest.permission.RECORD_AUDIO)) missing.add(Manifest.permission.RECORD_AUDIO);
        if (missing.isEmpty()) {
            begin();
        } else {
            requestPermissions(missing.toArray(new String[0]), 1);
        }
    }

    /** With the camera, the microphone is optional: without it the computer gets the picture only. */
    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (allowed(CameraService.usesCamera() ? Manifest.permission.CAMERA : Manifest.permission.RECORD_AUDIO)) {
            begin();
        } else {
            Toast.makeText(this, "The computer can't use the " + (CameraService.usesCamera() ? "camera" : "microphone")
                    + " without permission", Toast.LENGTH_LONG).show();
            finish();
        }
    }

    private boolean allowed(String permission) {
        return checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    private void begin() {
        if (!CameraService.running()) startForegroundService(new Intent(this, CameraService.class));
        finish();
    }
}
