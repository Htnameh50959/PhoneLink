package com.notifybridge;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.hardware.Camera;
import android.os.Bundle;
import android.view.Gravity;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.BarcodeFormat;
import com.google.zxing.DecodeHintType;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.PlanarYUVLuminanceSource;

import java.io.IOException;
import java.util.Collections;
import java.util.EnumMap;
import java.util.Map;

@SuppressWarnings("deprecation")
public final class QrScannerActivity extends Activity implements SurfaceHolder.Callback,
        Camera.PreviewCallback {
    static final String EXTRA_QR_CONTENT = "qr_content";
    private static final int CAMERA_PERMISSION_REQUEST = 1;
    private static final long DECODE_INTERVAL_MS = 180;

    private final MultiFormatReader reader = new MultiFormatReader();
    private SurfaceView preview;
    private Camera camera;
    private TextView flashlight;
    private TextView instruction;
    private boolean scanning;
    private boolean torchOn;
    private boolean torchSupported;
    private long lastDecode;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        // A camera view: dark in both modes, so the picture is what stands out.
        getWindow().setStatusBarColor(getColor(R.color.camera_bg));
        getWindow().setNavigationBarColor(getColor(R.color.camera_bg));

        Map<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
        hints.put(DecodeHintType.POSSIBLE_FORMATS, Collections.singletonList(BarcodeFormat.QR_CODE));
        hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
        reader.setHints(hints);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.camera_bg));
        preview = new SurfaceView(this);
        root.addView(preview, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(new ScanOverlay(this), new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        LinearLayout header = new LinearLayout(this);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(20), dp(12), dp(20), dp(12));
        header.setBackground(new android.graphics.drawable.GradientDrawable(
                android.graphics.drawable.GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{getColor(R.color.scrim_strong), getColor(android.R.color.transparent)}));
        TextView close = control("×");
        close.setTextSize(26);
        close.setPadding(0, 0, 0, dp(2));
        close.setContentDescription("Close scanner");
        close.setOnClickListener(v -> finish());
        header.addView(close, new LinearLayout.LayoutParams(dp(48), dp(48)));

        LinearLayout heading = new LinearLayout(this);
        heading.setOrientation(LinearLayout.VERTICAL);
        heading.setPadding(dp(14), 0, 0, 0);
        TextView title = new TextView(this);
        title.setText("Scan a QR code");
        title.setTextColor(getColor(R.color.on_scrim));
        title.setTextSize(20);
        title.setTypeface(null, android.graphics.Typeface.BOLD);
        heading.addView(title);
        instruction = new TextView(this);
        instruction.setText("Point at the code on your computer");
        instruction.setTextColor(getColor(R.color.on_scrim2));
        instruction.setTextSize(13);
        LinearLayout.LayoutParams instructionParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        instructionParams.topMargin = dp(3);
        heading.addView(instruction, instructionParams);
        header.addView(heading, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        FrameLayout.LayoutParams headerParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP);
        root.addView(header, headerParams);

        LinearLayout footer = new LinearLayout(this);
        footer.setGravity(Gravity.CENTER);
        footer.setOrientation(LinearLayout.VERTICAL);
        footer.setPadding(dp(24), dp(12), dp(24), dp(24));
        footer.setBackground(new android.graphics.drawable.GradientDrawable(
                android.graphics.drawable.GradientDrawable.Orientation.BOTTOM_TOP,
                new int[]{getColor(R.color.scrim_strong), getColor(android.R.color.transparent)}));
        TextView hint = new TextView(this);
        hint.setText("Hold steady and keep the whole code inside the frame");
        hint.setTextColor(getColor(R.color.on_scrim));
        hint.setTextSize(14);
        hint.setGravity(Gravity.CENTER);
        footer.addView(hint);

        flashlight = control("Turn on flashlight");
        flashlight.setOnClickListener(v -> toggleFlashlight());
        flashlight.setPadding(dp(22), 0, dp(22), 0);
        LinearLayout.LayoutParams flashParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(48));
        flashParams.topMargin = dp(16);
        footer.addView(flashlight, flashParams);
        FrameLayout.LayoutParams footerParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM);
        root.addView(footer, footerParams);

        root.setOnApplyWindowInsetsListener((view, insets) -> {
            int top;
            int bottom;
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(
                        android.view.WindowInsets.Type.systemBars());
                top = bars.top;
                bottom = bars.bottom;
            } else {
                top = insets.getSystemWindowInsetTop();
                bottom = insets.getSystemWindowInsetBottom();
            }
            header.setPadding(dp(20), dp(12) + top, dp(20), dp(12));
            footer.setPadding(dp(24), dp(12), dp(24), dp(24) + bottom);
            return insets;
        });

        setContentView(root);
        preview.getHolder().addCallback(this);
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA_PERMISSION_REQUEST);
        }
    }

    private TextView control(String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextColor(getColor(R.color.on_scrim));
        view.setTextSize(14);
        view.setTypeface(android.graphics.Typeface.create("sans-serif-medium", android.graphics.Typeface.NORMAL));
        view.setGravity(Gravity.CENTER);
        view.setPadding(dp(16), 0, dp(16), 0);
        // a frosted pill over the camera picture
        view.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(getColor(R.color.glass)),
                Ui.pillShape(this, getColor(R.color.glass)), null));
        view.setClickable(true);
        view.setFocusable(true);
        return view;
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == CAMERA_PERMISSION_REQUEST
                && (results.length == 0 || results[0] != PackageManager.PERMISSION_GRANTED)) {
            Toast.makeText(this, "Camera permission is needed to scan a QR code", Toast.LENGTH_LONG).show();
            setResult(RESULT_CANCELED);
            finish();
        }
    }

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        startCamera(holder);
    }

    private void startCamera(SurfaceHolder holder) {
        if (camera != null || checkSelfPermission(Manifest.permission.CAMERA)
                != PackageManager.PERMISSION_GRANTED) return;
        try {
            int id = backCameraId();
            if (id < 0) throw new IOException("No rear camera is available");
            camera = Camera.open(id);
            camera.setPreviewDisplay(holder);
            camera.setDisplayOrientation(displayOrientation(id));
            Camera.Parameters parameters = camera.getParameters();
            java.util.List<String> focusModes = parameters.getSupportedFocusModes();
            if (focusModes != null && focusModes.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) {
                parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            } else if (focusModes != null && focusModes.contains(Camera.Parameters.FOCUS_MODE_AUTO)) {
                parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_AUTO);
            }
            java.util.List<String> flashModes = parameters.getSupportedFlashModes();
            torchSupported = flashModes != null && flashModes.contains(Camera.Parameters.FLASH_MODE_TORCH);
            flashlight.setVisibility(torchSupported ? View.VISIBLE : View.GONE);
            camera.setParameters(parameters);
            camera.setPreviewCallback(this);
            camera.startPreview();
            scanning = true;
        } catch (IOException | RuntimeException error) {
            android.util.Log.e("PhoneLink", "Couldn't start QR scanner camera", error);
            Toast.makeText(this, "Couldn't start the camera. Check camera access and try again.",
                    Toast.LENGTH_LONG).show();
            setResult(RESULT_CANCELED);
            finish();
        }
    }

    @Override
    public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {
        stopCamera();
    }

    @Override
    public void onPreviewFrame(byte[] data, Camera source) {
        long now = System.currentTimeMillis();
        if (!scanning || data == null || now - lastDecode < DECODE_INTERVAL_MS) return;
        lastDecode = now;
        Camera.Size size = source.getParameters().getPreviewSize();
        if (size == null) return;
        try {
            PlanarYUVLuminanceSource luminance = new PlanarYUVLuminanceSource(
                    data, size.width, size.height, 0, 0, size.width, size.height, false);
            Result result = reader.decodeWithState(new BinaryBitmap(new HybridBinarizer(luminance)));
            if (result != null && result.getText() != null) {
                scanning = false;
                setResult(RESULT_OK, new Intent().putExtra(EXTRA_QR_CONTENT, result.getText()));
                finish();
            }
        } catch (com.google.zxing.NotFoundException ignored) {
        } catch (RuntimeException error) {
            android.util.Log.w("PhoneLink", "Couldn't decode QR preview frame", error);
        } finally {
            reader.reset();
        }
    }

    private void toggleFlashlight() {
        if (camera == null || !torchSupported) return;
        try {
            Camera.Parameters parameters = camera.getParameters();
            torchOn = !torchOn;
            parameters.setFlashMode(torchOn ? Camera.Parameters.FLASH_MODE_TORCH
                    : Camera.Parameters.FLASH_MODE_OFF);
            camera.setParameters(parameters);
            flashlight.setText(torchOn ? "Turn off flashlight" : "Turn on flashlight");
        } catch (RuntimeException error) {
            torchOn = false;
            flashlight.setText("Turn on flashlight");
            Toast.makeText(this, "Couldn't change the flashlight", Toast.LENGTH_SHORT).show();
        }
    }

    @Override
    protected void onPause() {
        scanning = false;
        stopCamera();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (preview != null && preview.getHolder().getSurface().isValid()) {
            startCamera(preview.getHolder());
        }
    }

    private void stopCamera() {
        Camera active = camera;
        camera = null;
        torchOn = false;
        if (active == null) return;
        try {
            active.setPreviewCallback(null);
            active.stopPreview();
        } catch (RuntimeException error) {
            android.util.Log.w("PhoneLink", "Couldn't stop QR preview cleanly", error);
        } finally {
            active.release();
        }
    }

    private int backCameraId() {
        Camera.CameraInfo info = new Camera.CameraInfo();
        for (int id = 0; id < Camera.getNumberOfCameras(); id++) {
            Camera.getCameraInfo(id, info);
            if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) return id;
        }
        return -1;
    }

    private int displayOrientation(int id) {
        Camera.CameraInfo info = new Camera.CameraInfo();
        Camera.getCameraInfo(id, info);
        int rotation = getWindowManager().getDefaultDisplay().getRotation();
        int degrees = rotation == android.view.Surface.ROTATION_90 ? 90
                : rotation == android.view.Surface.ROTATION_180 ? 180
                : rotation == android.view.Surface.ROTATION_270 ? 270 : 0;
        return (info.orientation - degrees + 360) % 360;
    }

    private final class ScanOverlay extends View {
        private final Paint scrim = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint corners = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path shade = new Path();

        ScanOverlay(Activity context) {
            super(context);
            setLayerType(View.LAYER_TYPE_SOFTWARE, null);
            scrim.setColor(context.getColor(R.color.scrim));
            corners.setColor(context.getColor(R.color.scan_frame));
            corners.setStyle(Paint.Style.STROKE);
            corners.setStrokeWidth(dp(5));
            corners.setStrokeCap(Paint.Cap.ROUND);
            corners.setStrokeJoin(Paint.Join.ROUND);
            setClickable(false);
        }

        @Override
        protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            float box = Math.min(getWidth() * 0.78f, getHeight() * 0.52f);
            float left = (getWidth() - box) / 2f;
            float top = (getHeight() - box) / 2f;
            RectF frame = new RectF(left, top, left + box, top + box);

            shade.reset();
            shade.setFillType(Path.FillType.EVEN_ODD);
            shade.addRect(0, 0, getWidth(), getHeight(), Path.Direction.CW);
            shade.addRoundRect(frame, dp(26), dp(26), Path.Direction.CW);
            canvas.drawPath(shade, scrim);

            float cornerLength = box * 0.14f;
            float radius = dp(26);
            canvas.drawArc(frame.left, frame.top, frame.left + radius * 2,
                    frame.top + radius * 2, 180, 90, false, corners);
            canvas.drawArc(frame.right - radius * 2, frame.top, frame.right,
                    frame.top + radius * 2, 270, 90, false, corners);
            canvas.drawArc(frame.left, frame.bottom - radius * 2, frame.left + radius * 2,
                    frame.bottom, 90, 90, false, corners);
            canvas.drawArc(frame.right - radius * 2, frame.bottom - radius * 2, frame.right,
                    frame.bottom, 0, 90, false, corners);
            canvas.drawLine(frame.left + radius, frame.top, frame.left + cornerLength, frame.top, corners);
            canvas.drawLine(frame.left, frame.top + radius, frame.left, frame.top + cornerLength, corners);
            canvas.drawLine(frame.right - radius, frame.top, frame.right - cornerLength, frame.top, corners);
            canvas.drawLine(frame.right, frame.top + radius, frame.right, frame.top + cornerLength, corners);
            canvas.drawLine(frame.left + radius, frame.bottom, frame.left + cornerLength, frame.bottom, corners);
            canvas.drawLine(frame.left, frame.bottom - radius, frame.left, frame.bottom - cornerLength, corners);
            canvas.drawLine(frame.right - radius, frame.bottom, frame.right - cornerLength, frame.bottom, corners);
            canvas.drawLine(frame.right, frame.bottom - radius, frame.right, frame.bottom - cornerLength, corners);
        }
    }
}
