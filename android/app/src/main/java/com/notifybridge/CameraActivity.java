package com.notifybridge;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.widget.Toast;

/** Starts the webcam from a screen the user is on (Android only allows camera use then). */
public final class CameraActivity extends Activity {

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, 1);
            return;
        }
        begin();
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            begin();
        } else {
            Toast.makeText(this, "The computer can't use the camera without permission", Toast.LENGTH_LONG).show();
            finish();
        }
    }

    private void begin() {
        if (!CameraService.running()) startForegroundService(new Intent(this, CameraService.class));
        finish();
    }
}
