package com.notifybridge;

import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import android.util.Range;
import android.util.Size;
import android.view.Surface;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * The phone as the computer's webcam: Camera2 into the hardware H.264 encoder,
 * streamed to the computer's transfer server (POST /camera) in the same packet
 * format as {@link MirrorService}:
 *   kind 0  JSON {"w","h","facing","orientation","fps","camera":true}
 *   kind 1  parameter sets   kind 2  frame   kind 3  keep-alive   kind 4  timing
 *   kind 5  microphone: 16-bit little-endian mono samples at 48 kHz
 * The computer decodes it into a v4l2loopback device ("PhoneLink Camera") that
 * any Linux app can open, plus a preview window.
 *
 * "mode" picks what is used: "both", "camera" or "mic". The other one is not even opened.
 * With "mic" the kind 0 packet has "camera":false and there is no picture.
 *
 * "camera_config" from the computer switches mode, camera, resolution or frame rate
 * live (the encoder restarts at the new settings).
 */
public final class CameraService extends Service {

    static final String EXTRA_CONFIG = "config";
    private static final String ACTION_STOP = "com.notifybridge.CAMERA_STOP";
    private static final String CHANNEL = "camera", ASK_CHANNEL = "camera_ask";
    private static final int NOTE_ID = 7501, ASK_ID = 7502;
    private static final String TAG = "PhoneLinkCamera";

    private static volatile CameraService instance;
    private static volatile String facing = "back";
    private static volatile int width = 1280, height = 720, fps = 30;
    private static volatile String mode = "both";
    private static volatile boolean reconfigure;

    static boolean running() { return instance != null; }

    static boolean usesCamera() { return !mode.equals("mic"); }

    static boolean usesMic() { return !mode.equals("camera"); }

    static void configure(JSONObject m) {
        if (m == null) return;
        String use = m.optString("mode", mode);
        if (use.equals("both") || use.equals("camera") || use.equals("mic")) mode = use;
        String f = m.optString("facing", facing);
        if (f.equals("front") || f.equals("back")) facing = f;
        if (m.has("width") && m.has("height")) {
            width = Math.max(320, Math.min(3840, m.optInt("width")));
            height = Math.max(240, Math.min(2160, m.optInt("height")));
        }
        if (m.has("fps")) fps = Math.max(10, Math.min(60, m.optInt("fps")));
        reconfigure = true;
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean stopped;
    private volatile Socket socket;
    private Thread worker;
    private HandlerThread cameraThread;
    private Handler cameraHandler;

    @Override
    public IBinder onBind(Intent intent) { return null; }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (instance != null) return START_NOT_STICKY;
        Notification n = notification(usesCamera() ? "Starting the camera…" : "Starting the microphone…");
        if (Build.VERSION.SDK_INT >= 30) {
            // Both when allowed, whatever the mode: the computer can change it later, when Android
            // no longer lets this start one. Naming one without its permission would stop the start.
            startForeground(NOTE_ID, n, (cameraAllowed() ? ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA : 0)
                    | (micAllowed() ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE : 0));
        } else {
            startForeground(NOTE_ID, n);
        }
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(ASK_ID);
        instance = this;
        cameraThread = new HandlerThread("camera");
        cameraThread.start();
        cameraHandler = new Handler(cameraThread.getLooper());
        worker = new Thread(this::run, "camera-stream");
        worker.start();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        stopped = true;
        instance = null;
        Socket s = socket;
        if (s != null) {
            try {
                s.close();
            } catch (IOException ignored) {
            }
        }
        if (worker != null) worker.interrupt();
        if (cameraThread != null) cameraThread.quitSafely();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    private void run() {
        String pc = Prefs.deviceName(this);
        try {
            RemoteControl rc = RemoteControl.get(this);
            String token = null;
            for (int i = 0; i < 10 && token == null && !stopped; i++) {
                if (!rc.connected()) BluetoothSender.get(this).connectNow();
                token = rc.allowScreen();
                if (token == null) SystemClock.sleep(1000);
            }
            if (token == null) {
                fail("Couldn't reach " + pc + " over Bluetooth");
                return;
            }
            update("Finding " + pc + "…");
            FileTransfer.Peer peer = FastLink.get(this).reachComputer("camera", () -> !stopped);
            if (stopped) return;
            if (peer == null) {
                String why = FastLink.get(this).reachError();
                fail(why != null ? why : "Couldn't reach " + pc + " over Wi-Fi or Wi-Fi Direct");
                return;
            }
            stream(peer, token);
        } catch (IOException e) {
            if (!stopped) Log.i(TAG, "stream ended: " + e);
        } catch (RuntimeException e) {
            Log.e(TAG, "camera failed", e);
            if (!stopped) fail("Webcam stopped: " + e.getMessage());
            return;
        }
        main.post(this::stopSelf);
    }

    private void stream(FileTransfer.Peer peer, String token) throws IOException {
        Socket s = new Socket();
        socket = s;
        s.connect(new InetSocketAddress(peer.ip, peer.port), 5000);
        s.setTcpNoDelay(true);
        OutputStream raw = s.getOutputStream();
        raw.write(("POST " + FileTransfer.API + "/camera?token=" + token + " HTTP/1.1\r\n"
                + "Host: " + peer.ip + ":" + peer.port + "\r\n"
                + "Content-Type: application/x-notifybridge-h264\r\nConnection: close\r\n\r\n")
                .getBytes(StandardCharsets.US_ASCII));
        raw.flush();
        s.setSoTimeout(10_000);
        String status = readHead(s.getInputStream());
        if (!status.contains(" 200")) {
            fail(status.contains(" 403") ? "The computer didn't accept the camera"
                    : "The computer can't use the camera (" + status.trim() + ")");
            return;
        }
        s.setSoTimeout(0);
        new Thread(() -> {
            try {
                InputStream in = s.getInputStream();
                while (in.read() >= 0) { /* the computer closes this to stop */ }
            } catch (IOException ignored) {
            }
            if (!stopped) main.post(this::stopSelf);
        }, "camera-watch").start();
        DataOutputStream out = new DataOutputStream(new BufferedOutputStream(raw, 256 * 1024));
        // Beside the camera, not in capture(): switching camera must not cut the sound.
        Thread mic = new Thread(() -> microphones(out), "camera-mic");
        mic.start();
        try {
            while (!stopped) {
                reconfigure = false;        // before the mode is read, so no change is missed
                if (usesCamera()) capture(out);
                else soundOnly(out);
            }
        } finally {
            mic.interrupt();
            try {
                s.close();      // frees a write the sound may be waiting in
            } catch (IOException ignored) {
            }
            try {
                mic.join(1000);
            } catch (InterruptedException ignored) {
            }
        }
    }

    /** Microphone only: says so, then keeps the connection alive until the settings change. */
    private void soundOnly(DataOutputStream out) throws IOException {
        if (!micAllowed()) {
            fail("Allow the microphone for PhoneLink, then start it again");
            throw new IOException("no microphone permission");
        }
        byte[] head = "{\"camera\":false,\"mode\":\"mic\"}".getBytes(StandardCharsets.UTF_8);
        packet(out, 0, head, head.length);
        update("Microphone for " + Prefs.deviceName(this));
        long sent = SystemClock.elapsedRealtime();
        while (!stopped && !reconfigure) {
            SystemClock.sleep(100);
            long now = SystemClock.elapsedRealtime();
            if (now - sent > 1000) {
                packet(out, 3, head, 0);
                sent = now;
            }
        }
    }

    /** The microphone whenever the mode has it. */
    private void microphones(DataOutputStream out) {
        try {
            while (!stopped) {
                if (usesMic() && micAllowed()) {
                    microphone(out);
                    if (usesMic()) Thread.sleep(2000);      // taken by another app: try again later
                }
                Thread.sleep(100);
            }
        } catch (InterruptedException ignored) {
            // the stream ended
        }
    }

    private boolean cameraAllowed() {
        return checkSelfPermission(android.Manifest.permission.CAMERA)
                == PackageManager.PERMISSION_GRANTED;
    }

    private boolean micAllowed() {
        return checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED;
    }

    /** The phone's microphone until the stream ends or the mode drops it. Without it the picture carries on. */
    @SuppressLint("MissingPermission")
    private void microphone(DataOutputStream out) {
        final int rate = 48_000, chunk = rate / 50 * 2;     // 20 ms
        AudioRecord rec = null;
        try {
            int min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT);
            rec = new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, rate,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(min, chunk * 4));
            if (rec.getState() != AudioRecord.STATE_INITIALIZED) {
                Log.i(TAG, "the microphone is not available");
                return;
            }
            rec.startRecording();
            byte[] buf = new byte[chunk];
            while (!stopped && usesMic() && !Thread.currentThread().isInterrupted()) {
                int n = rec.read(buf, 0, chunk);
                if (n < 0) break;
                if (n > 0) packet(out, 5, buf, n);
            }
        } catch (IOException | RuntimeException e) {
            Log.i(TAG, "microphone ended: " + e);
        } finally {
            if (rec != null) rec.release();
        }
    }

    /** One camera + encoder run; returns on reconfigure or stop. */
    @SuppressLint("MissingPermission")
    private void capture(DataOutputStream out) throws IOException {
        if (!cameraAllowed()) {
            fail("Allow the camera for PhoneLink, then start it again");
            throw new IOException("no camera permission");
        }
        String use = mode;
        CameraManager cm = getSystemService(CameraManager.class);
        String id;
        CameraCharacteristics ch;
        try {
            id = pickCamera(cm, facing);
            ch = cm.getCameraCharacteristics(id);
        } catch (CameraAccessException e) {
            throw new IOException("camera unavailable: " + e.getMessage());
        }
        StreamConfigurationMap map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        Size size = pickSize(map != null ? map.getOutputSizes(MediaCodec.class) : null, width, height);
        Integer orientation = ch.get(CameraCharacteristics.SENSOR_ORIENTATION);
        int rate = fps;
        Range<Integer> range = pickRange(ch.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES), rate);

        MediaCodec codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        MediaFormat f = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, size.getWidth(), size.getHeight());
        f.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        f.setInteger(MediaFormat.KEY_BIT_RATE, Math.max(2_000_000, size.getWidth() * size.getHeight() * rate / 8));
        f.setInteger(MediaFormat.KEY_FRAME_RATE, rate);
        f.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
        if (Build.VERSION.SDK_INT >= 29) f.setInteger(MediaFormat.KEY_PREPEND_HEADER_TO_SYNC_FRAMES, 1);
        if (Build.VERSION.SDK_INT >= 29) f.setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0);
        if (Build.VERSION.SDK_INT >= 30) f.setInteger(MediaFormat.KEY_LOW_LATENCY, 1);
        f.setInteger(MediaFormat.KEY_PRIORITY, 0);
        Surface input = null;
        CameraDevice[] device = new CameraDevice[1];
        CameraCaptureSession[] session = new CameraCaptureSession[1];
        try {
            codec.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            input = codec.createInputSurface();
            codec.start();

            CountDownLatch opened = new CountDownLatch(1);
            String[] error = new String[1];
            cm.openCamera(id, new CameraDevice.StateCallback() {
                @Override public void onOpened(CameraDevice d) { device[0] = d; opened.countDown(); }
                @Override public void onDisconnected(CameraDevice d) { d.close(); error[0] = "camera taken by another app"; opened.countDown(); reconfigure = true; }
                @Override public void onError(CameraDevice d, int e) { d.close(); error[0] = "camera error " + e; opened.countDown(); }
            }, cameraHandler);
            if (!opened.await(5, TimeUnit.SECONDS) || device[0] == null) {
                throw new IOException(error[0] != null ? error[0] : "the camera did not open");
            }
            CountDownLatch configured = new CountDownLatch(1);
            Surface target = input;
            //noinspection deprecation
            device[0].createCaptureSession(Collections.singletonList(target), new CameraCaptureSession.StateCallback() {
                @Override public void onConfigured(CameraCaptureSession s) { session[0] = s; configured.countDown(); }
                @Override public void onConfigureFailed(CameraCaptureSession s) { configured.countDown(); }
            }, cameraHandler);
            if (!configured.await(5, TimeUnit.SECONDS) || session[0] == null) {
                throw new IOException("the camera session could not start");
            }
            CaptureRequest.Builder req = device[0].createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
            req.addTarget(target);
            if (range != null) req.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, range);
            req.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO);
            req.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO);
            session[0].setRepeatingRequest(req.build(), null, cameraHandler);

            JSONObject info = new JSONObject();
            try {
                info.put("w", size.getWidth()).put("h", size.getHeight()).put("facing", facing)
                        .put("orientation", orientation != null ? orientation : 0).put("fps", rate)
                        .put("camera", true).put("mode", use);
            } catch (JSONException ignored) {
            }
            byte[] head = info.toString().getBytes(StandardCharsets.UTF_8);
            packet(out, 0, head, head.length);
            update("Webcam for " + Prefs.deviceName(this) + " · " + facing + " camera · "
                    + size.getWidth() + "×" + size.getHeight());

            MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
            byte[] buf = new byte[256 * 1024];
            long lastSent = SystemClock.elapsedRealtime(), timingAt = 0;
            while (!stopped && !reconfigure) {
                int i = codec.dequeueOutputBuffer(bi, 100_000);
                long now = SystemClock.elapsedRealtime();
                if (i < 0) {
                    if (now - lastSent > 1000) {
                        packet(out, 3, buf, 0);
                        lastSent = now;
                    }
                    continue;
                }
                ByteBuffer bb = codec.getOutputBuffer(i);
                if (bb != null && bi.size > 0) {
                    if (buf.length < bi.size) buf = new byte[bi.size + 64 * 1024];
                    bb.position(bi.offset);
                    bb.get(buf, 0, bi.size);
                    int kind = (bi.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0 ? 1 : 2;
                    if (kind == 2 && now - timingAt > 1000) {
                        long wall = System.currentTimeMillis()
                                - (System.nanoTime() / 1000 - bi.presentationTimeUs) / 1000;
                        byte[] t = ("{\"capture\":" + wall + "}").getBytes(StandardCharsets.UTF_8);
                        packet(out, 4, t, t.length);
                        timingAt = now;
                    }
                    packet(out, kind, buf, bi.size);
                    lastSent = now;
                }
                codec.releaseOutputBuffer(i, false);
            }
        } catch (CameraAccessException | InterruptedException e) {
            throw new IOException("camera: " + e.getMessage());
        } finally {
            if (session[0] != null) {
                try {
                    session[0].close();
                } catch (RuntimeException ignored) {
                }
            }
            if (device[0] != null) device[0].close();
            try {
                codec.stop();
            } catch (IllegalStateException ignored) {
            }
            codec.release();
            if (input != null) input.release();
        }
    }

    private static String pickCamera(CameraManager cm, String want) throws CameraAccessException {
        int lens = "front".equals(want) ? CameraCharacteristics.LENS_FACING_FRONT : CameraCharacteristics.LENS_FACING_BACK;
        String any = null;
        for (String id : cm.getCameraIdList()) {
            Integer l = cm.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING);
            if (any == null) any = id;
            if (l != null && l == lens) return id;
        }
        if (any == null) throw new CameraAccessException(CameraAccessException.CAMERA_ERROR, "no camera");
        return any;
    }

    /** The largest supported size that fits in the request, same shape when possible. */
    static Size pickSize(Size[] sizes, int w, int h) {
        if (sizes == null || sizes.length == 0) return new Size(w, h);
        Size best = null;
        for (Size s : sizes) {
            if (s.getWidth() > w || s.getHeight() > h) continue;
            if (best == null || (long) s.getWidth() * s.getHeight() > (long) best.getWidth() * best.getHeight()) best = s;
        }
        if (best == null) {
            for (Size s : sizes) {
                if (best == null || (long) s.getWidth() * s.getHeight() < (long) best.getWidth() * best.getHeight()) best = s;
            }
        }
        return best;
    }

    private static Range<Integer> pickRange(Range<Integer>[] ranges, int fps) {
        if (ranges == null) return null;
        Range<Integer> best = null;
        for (Range<Integer> r : ranges) {
            if (r.getUpper() != fps) continue;
            if (best == null || r.getLower() > best.getLower()) best = r;   // steadiest rate
        }
        if (best != null) return best;
        for (Range<Integer> r : ranges) {
            if (r.contains(fps) && (best == null || r.getUpper() < best.getUpper())) best = r;
        }
        return best;
    }

    private static void packet(DataOutputStream out, int kind, byte[] b, int len) throws IOException {
        synchronized (out) {        // picture and sound come from two threads
            out.writeInt(len);
            out.writeByte(kind);
            if (len > 0) out.write(b, 0, len);
            out.flush();
        }
    }

    private static String readHead(InputStream in) throws IOException {
        StringBuilder all = new StringBuilder();
        int c;
        while ((c = in.read()) >= 0) {
            all.append((char) c);
            if (all.length() >= 4 && all.substring(all.length() - 4).equals("\r\n\r\n")) break;
            if (all.length() > 8192) break;
        }
        int nl = all.indexOf("\r\n");
        return nl > 0 ? all.substring(0, nl) : all.toString();
    }

    private void update(String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null && !stopped) nm.notify(NOTE_ID, notification(text));
    }

    private void fail(String why) {
        Log.i(TAG, why);
        main.post(() -> {
            android.widget.Toast.makeText(this, why, android.widget.Toast.LENGTH_LONG).show();
            stopSelf();
        });
    }

    private Notification notification(String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null && nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Webcam for computer",
                    NotificationManager.IMPORTANCE_LOW));
        }
        PendingIntent stop = PendingIntent.getService(this, 0,
                new Intent(this, CameraService.class).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle(!usesCamera() ? "Microphone in use by computer"
                        : usesMic() && micAllowed() ? "Camera and microphone in use by computer" : "Camera in use by computer")
                .setContentText(text)
                .setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "Stop", stop).build())
                .build();
    }

    static void stop(Context c) {
        c.stopService(new Intent(c, CameraService.class));
    }

    /** The computer asked for the camera: start from an activity (Android requires the user to be there). */
    static void ask(Context c, JSONObject config) {
        mode = "both";      // what a computer without the choice means
        configure(config);
        if (running()) return;
        Intent open = new Intent(c, CameraActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (PhoneControlService.canOpenScreens(c)) {
            try {
                c.startActivity(open);
                return;
            } catch (RuntimeException ignored) {
            }
        }
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(ASK_CHANNEL) == null) {
            nm.createNotificationChannel(new NotificationChannel(ASK_CHANNEL, "Computer asks for the camera",
                    NotificationManager.IMPORTANCE_HIGH));
        }
        nm.notify(ASK_ID, new Notification.Builder(c, ASK_CHANNEL)
                .setSmallIcon(R.drawable.ic_laptop)
                .setContentTitle("Use this phone as " + Prefs.deviceName(c) + (usesCamera() ? "'s webcam?" : "'s microphone?"))
                .setContentText(!usesCamera() ? "Tap to start the microphone" : usesMic()
                        ? "Tap to start the camera and microphone" : "Tap to start the camera")
                .setContentIntent(PendingIntent.getActivity(c, 2, open,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
                .setAutoCancel(true)
                .setTimeoutAfter(60_000)
                .build());
    }
}
