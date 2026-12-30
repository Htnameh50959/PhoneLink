package com.notifybridge;

import android.Manifest;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.media.MediaScannerConnection;
import android.net.Uri;
import android.os.Build;
import android.os.SystemClock;
import android.os.Environment;
import android.os.StatFs;
import android.provider.CalendarContract;
import android.provider.MediaStore;
import android.util.Size;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Map;
import java.util.TimeZone;

/**
 * The phone's own data for the paired computer: shared storage, photos and
 * videos and calendar, served from the transfer server under
 * /api/notifybridge/v1/phone/…
 *
 * Every request carries {@code key=}: a random 256-bit value made once per app
 * run and handed to the computer only over the authenticated Bluetooth link
 * ("api_key_request" → "api_key"). File paths are relative to shared storage
 * and resolved canonically, so nothing outside it (app data, other apps'
 * private folders) can be reached. Each area also needs its Android permission;
 * without it the reply is 403 with {"permission": "files" | "media" | "calendar"}.
 *
 *   GET  phone/status
 *   GET  phone/files/list?path=            GET  phone/files/get?path=&offset=
 *   GET  phone/files/hash?path=            (SHA-256, for integrity checks)
 *   POST phone/files/put?dir=&name=&size=&offset=&conflict=rename|overwrite|skip   (raw body)
 *   POST phone/files/mkdir?path=&name=     POST phone/files/rename?path=&name=
 *   POST phone/files/delete?path=&recursive=
 *   GET  phone/media/list?kind=image|video&offset=&limit=&album=
 *   GET  phone/media/thumb?kind=&id=&size= GET  phone/media/file?kind=&id=&offset=
 *   POST phone/media/upload?name=          (raw body → Pictures/PhoneLink)
 *   GET  phone/calendar/calendars          GET  phone/calendar/events?from=&to=  (ms)
 *   POST phone/calendar/create|update?id=|delete?id=   (JSON body)
 *   GET  phone/sms/threads
 *   GET  phone/sms/messages?thread=&before=(ms)
 *   POST phone/sms/send                    {"address","text"}
 */
final class PhoneApi {

    private static final String PREFIX = FileTransfer.API + "/phone/";
    private static final int BUF = 1 << 18;
    private static String key;

    static synchronized String key() {
        if (key == null) key = FileTransfer.randomHex(32);
        return key;
    }

    static boolean handles(String path) {
        return path.startsWith(PREFIX);
    }

    private final Context ctx;

    PhoneApi(Context ctx) {
        this.ctx = ctx.getApplicationContext();
    }

    // ---------------------------------------------------------------- entry --

    void handle(String method, String path, Map<String, String> q, InputStream in, OutputStream out,
                long length) throws IOException {
        String given = q.get("key");
        if (given == null || !MessageDigest.isEqual(given.getBytes(StandardCharsets.US_ASCII),
                key().getBytes(StandardCharsets.US_ASCII))) {
            json(out, 403, msg("Not allowed"));
            return;
        }
        String route = method + " " + path.substring(PREFIX.length());
        try {
            switch (route) {
                case "GET status": json(out, 200, status()); break;
                case "GET files/list": filesList(out, q); break;
                case "GET files/get": filesGet(out, q); break;
                case "GET files/hash": filesHash(out, q); break;
                case "POST files/put": filesPut(in, out, q, length); break;
                case "POST files/mkdir": filesMkdir(out, q); break;
                case "POST files/rename": filesRename(out, q); break;
                case "POST files/delete": filesDelete(out, q); break;
                case "GET media/list": mediaList(out, q); break;
                case "GET media/thumb": mediaThumb(out, q); break;
                case "GET media/file": mediaFile(out, q); break;
                case "POST media/upload": mediaUpload(in, out, q, length); break;
                case "GET calendar/calendars": calendars(out); break;
                case "GET calendar/events": events(out, q); break;
                case "POST calendar/create": eventWrite(out, null, body(in, length)); break;
                case "POST calendar/update": eventWrite(out, q.get("id"), body(in, length)); break;
                case "POST calendar/delete": eventDelete(out, q.get("id")); break;
                case "GET sms/threads": if (needSms(out)) json(out, 200, new JSONObject().put("threads", SmsStore.threads(ctx))); break;
                case "GET sms/messages":
                    if (needSms(out)) json(out, 200, new JSONObject().put("messages", SmsStore.messages(ctx,
                            Long.parseLong(q.getOrDefault("thread", "")),
                            Long.parseLong(q.getOrDefault("before", String.valueOf(Long.MAX_VALUE))))));
                    break;
                case "POST sms/send": smsSend(out, body(in, length)); break;
                default: json(out, 404, msg("Unknown request"));
            }
        } catch (JSONException | NumberFormatException e) {
            json(out, 400, msg("Bad request: " + e.getMessage()));
        } catch (SecurityException e) {
            json(out, 403, msg("Android refused: " + e.getMessage()));
        }
    }

    // --------------------------------------------------------------- status --

    private JSONObject status() throws JSONException {
        JSONObject j = new JSONObject();
        JSONObject perms = new JSONObject();
        perms.put("files", allFiles());
        perms.put("media", media());
        perms.put("calendar", granted(Manifest.permission.READ_CALENDAR)
                && granted(Manifest.permission.WRITE_CALENDAR));
        perms.put("sms", SmsStore.allowed(ctx));
        perms.put("camera", granted(Manifest.permission.CAMERA));
        perms.put("rotate", Build.VERSION.SDK_INT < 23 || android.provider.Settings.System.canWrite(ctx));
        perms.put("control", PhoneControlService.available(ctx));
        j.put("permissions", perms);
        File root = root();
        StatFs fs = new StatFs(root.getPath());
        j.put("storage", new JSONObject().put("total", fs.getTotalBytes()).put("free", fs.getAvailableBytes()));
        j.put("root", root.getPath());
        j.put("model", Build.MANUFACTURER + " " + Build.MODEL);
        j.put("android", Build.VERSION.RELEASE);
        return j;
    }

    private boolean granted(String permission) {
        return ctx.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    private boolean allFiles() {
        if (Build.VERSION.SDK_INT >= 30) return Environment.isExternalStorageManager();
        return granted(Manifest.permission.READ_EXTERNAL_STORAGE)
                && granted(Manifest.permission.WRITE_EXTERNAL_STORAGE);
    }

    private boolean media() {
        if (allFiles()) return true;
        if (Build.VERSION.SDK_INT >= 33) {
            return granted(Manifest.permission.READ_MEDIA_IMAGES) && granted(Manifest.permission.READ_MEDIA_VIDEO);
        }
        return granted(Manifest.permission.READ_EXTERNAL_STORAGE);
    }

    // ---------------------------------------------------------------- files --

    private static File root() {
        return Environment.getExternalStorageDirectory();
    }

    /** A path relative to shared storage, or null if it escapes it. */
    static File resolve(String relative) throws IOException {
        File root = root().getCanonicalFile();
        String rel = relative == null ? "" : relative;
        while (rel.startsWith("/")) rel = rel.substring(1);
        File f = (rel.isEmpty() ? root : new File(root, rel)).getCanonicalFile();
        String r = root.getPath();
        if (!f.getPath().equals(r) && !f.getPath().startsWith(r + File.separator)) return null;
        return f;
    }

    private static String relative(File f) throws IOException {
        String r = root().getCanonicalPath();
        String p = f.getCanonicalPath();
        return p.equals(r) ? "" : p.substring(r.length() + 1);
    }

    private boolean needFiles(OutputStream out) throws IOException {
        if (allFiles()) return true;
        JSONObject j = msg("Allow PhoneLink to access all files on the phone (Computer access)");
        try {
            j.put("permission", "files");
        } catch (JSONException ignored) {
        }
        json(out, 403, j);
        return false;
    }

    private void filesList(OutputStream out, Map<String, String> q) throws IOException, JSONException {
        if (!needFiles(out)) return;
        File dir = resolve(q.get("path"));
        if (dir == null || !dir.isDirectory()) {
            json(out, 404, msg("No such folder"));
            return;
        }
        boolean hidden = "1".equals(q.get("hidden"));
        File[] items = dir.listFiles();
        if (items == null) items = new File[0];
        Arrays.sort(items, (a, b) -> a.isDirectory() != b.isDirectory() ? (a.isDirectory() ? -1 : 1)
                : a.getName().compareToIgnoreCase(b.getName()));
        JSONArray list = new JSONArray();
        for (File f : items) {
            if (!hidden && f.getName().startsWith(".")) continue;
            if (f.getName().endsWith(".phonelink-part")) continue;
            JSONObject e = new JSONObject();
            e.put("name", f.getName());
            e.put("dir", f.isDirectory());
            e.put("size", f.isDirectory() ? 0 : f.length());
            e.put("mtime", f.lastModified() / 1000);
            if (f.isDirectory()) {
                String[] kids = f.list();
                e.put("items", kids == null ? 0 : kids.length);
            }
            list.put(e);
        }
        JSONObject j = new JSONObject();
        j.put("path", relative(dir));
        j.put("entries", list);
        json(out, 200, j);
    }

    private void filesGet(OutputStream out, Map<String, String> q) throws IOException {
        if (!needFiles(out)) return;
        File f = resolve(q.get("path"));
        if (f == null || !f.isFile()) {
            json(out, 404, msg("No such file"));
            return;
        }
        long offset = q.containsKey("offset") ? Long.parseLong(q.get("offset")) : 0;
        if (!FastLink.get(ctx).askToDownload(f.getName(), mime(f.getName()), f.length())) {
            json(out, 403, msg("Download declined on phone"));
            return;
        }
        FastLink.Transfer t = shown(q, f.getName(), mime(f.getName()), f.length(), offset, true);
        try (InputStream in = new FileInputStream(f)) {
            stream(out, in, f.length(), offset, mime(f.getName()), t);
            end(t, null);
        } catch (IOException e) {
            end(t, e);
            throw e;
        }
    }

    private void filesHash(OutputStream out, Map<String, String> q) throws IOException, JSONException {
        if (!needFiles(out)) return;
        File f = resolve(q.get("path"));
        if (f == null || !f.isFile()) {
            json(out, 404, msg("No such file"));
            return;
        }
        MessageDigest sha;
        try {
            sha = MessageDigest.getInstance("SHA-256");
        } catch (java.security.NoSuchAlgorithmException e) {
            json(out, 500, msg("No SHA-256"));
            return;
        }
        try (InputStream in = new FileInputStream(f)) {
            byte[] buf = new byte[BUF];
            for (int n; (n = in.read(buf)) > 0; ) sha.update(buf, 0, n);
        }
        StringBuilder hex = new StringBuilder();
        for (byte b : sha.digest()) hex.append(String.format("%02x", b));
        json(out, 200, new JSONObject().put("sha256", hex.toString()).put("size", f.length()));
    }

    private void filesPut(InputStream in, OutputStream out, Map<String, String> q, long length)
            throws IOException, JSONException {
        if (!needFiles(out)) return;
        File dir = resolve(q.get("dir"));
        String name = FileTransfer.safeName(q.getOrDefault("name", "file"));
        if (dir == null || !dir.isDirectory()) {
            json(out, 404, msg("No such folder"));
            return;
        }
        long size = Long.parseLong(q.getOrDefault("size", String.valueOf(Math.max(0, length))));
        long offset = Long.parseLong(q.getOrDefault("offset", "0"));
        File part = new File(dir, name + ".phonelink-part");
        if (offset == 0) {
            File target = new File(dir, name);
            String conflict = q.getOrDefault("conflict", "rename");
            if (target.exists() && "skip".equals(conflict)) {
                drain(in, length);
                json(out, 200, new JSONObject().put("complete", true).put("skipped", true)
                        .put("name", name));
                return;
            }
            //noinspection ResultOfMethodCallIgnored
            part.delete();
        } else if (!part.isFile() || part.length() != offset) {
            json(out, 409, new JSONObject().put("message", "Resume offset does not match")
                    .put("offset", part.isFile() ? part.length() : 0));
            return;
        }
        long written = 0;
        FastLink.Transfer t = FastLink.get(ctx).trackForComputer(name, mime(name), size, offset, false);
        batch(q);
        try (FileOutputStream o = new FileOutputStream(part, offset > 0)) {
            byte[] buf = new byte[BUF];
            while (length < 0 || written < length) {
                if (t.state == FastLink.Transfer.State.CANCELED) throw new IOException("cancelled on the phone");
                int n = in.read(buf, 0, (int) (length < 0 ? buf.length : Math.min(buf.length, length - written)));
                if (n < 0) break;
                o.write(buf, 0, n);
                written += n;
                t.done = offset + written;
                t.movedAt = SystemClock.elapsedRealtime();
            }
        } catch (IOException e) {
            end(t, e);
            throw e;
        }
        if (part.length() >= size) end(t, null);
        else end(t, new IOException("stopped at " + FastLink.size(part.length()) + ", will resume"));
        JSONObject j = new JSONObject();
        long have = part.length();
        j.put("received", have);
        if (have >= size) {
            File target = new File(dir, name);
            if (target.exists() && !"overwrite".equals(q.getOrDefault("conflict", "rename"))) {
                target = unique(dir, name);
            } else if (target.exists()) {
                //noinspection ResultOfMethodCallIgnored
                target.delete();
            }
            if (!part.renameTo(target)) {
                json(out, 500, msg("Could not finish the file"));
                return;
            }
            MediaScannerConnection.scanFile(ctx, new String[]{target.getPath()}, null, null);
            j.put("complete", true).put("name", target.getName());
        } else {
            j.put("complete", false);
        }
        json(out, 200, j);
    }

    private static File unique(File dir, String name) {
        int dot = name.lastIndexOf('.');
        String stem = dot > 0 ? name.substring(0, dot) : name, ext = dot > 0 ? name.substring(dot) : "";
        for (int i = 1; i < 1000; i++) {
            File f = new File(dir, stem + " (" + i + ")" + ext);
            if (!f.exists()) return f;
        }
        return new File(dir, stem + " " + System.currentTimeMillis() + ext);
    }

    private void filesMkdir(OutputStream out, Map<String, String> q) throws IOException {
        if (!needFiles(out)) return;
        File dir = resolve(q.get("path"));
        String name = FileTransfer.safeName(q.getOrDefault("name", "New folder"));
        if (dir == null || !dir.isDirectory()) {
            json(out, 404, msg("No such folder"));
            return;
        }
        File made = new File(dir, name);
        if (made.exists()) {
            json(out, 409, msg("Something with that name already exists"));
            return;
        }
        json(out, made.mkdir() ? 200 : 500, msg(made.isDirectory() ? "Created" : "Could not create the folder"));
    }

    private void filesRename(OutputStream out, Map<String, String> q) throws IOException {
        if (!needFiles(out)) return;
        File f = resolve(q.get("path"));
        String name = FileTransfer.safeName(q.getOrDefault("name", ""));
        if (f == null || !f.exists() || f.equals(root().getCanonicalFile())) {
            json(out, 404, msg("No such file"));
            return;
        }
        File to = new File(f.getParentFile(), name);
        if (to.exists()) {
            json(out, 409, msg("Something with that name already exists"));
            return;
        }
        boolean ok = f.renameTo(to);
        if (ok) MediaScannerConnection.scanFile(ctx, new String[]{f.getPath(), to.getPath()}, null, null);
        json(out, ok ? 200 : 500, msg(ok ? "Renamed" : "Could not rename"));
    }

    private void filesDelete(OutputStream out, Map<String, String> q) throws IOException {
        if (!needFiles(out)) return;
        File f = resolve(q.get("path"));
        if (f == null || !f.exists() || f.equals(root().getCanonicalFile())) {
            json(out, 404, msg("No such file"));
            return;
        }
        String[] kids = f.isDirectory() ? f.list() : null;
        if (kids != null && kids.length > 0 && !"1".equals(q.get("recursive"))) {
            json(out, 409, msg("The folder is not empty"));
            return;
        }
        boolean ok = deleteTree(f);
        MediaScannerConnection.scanFile(ctx, new String[]{f.getPath()}, null, null);
        json(out, ok ? 200 : 500, msg(ok ? "Deleted" : "Could not delete everything"));
    }

    private static boolean deleteTree(File f) {
        boolean ok = true;
        File[] kids = f.isDirectory() ? f.listFiles() : null;
        if (kids != null) for (File k : kids) ok &= deleteTree(k);
        return f.delete() && ok;
    }

    // ---------------------------------------------------------------- media --

    private boolean needMedia(OutputStream out) throws IOException {
        if (media()) return true;
        JSONObject j = msg("Allow PhoneLink to read photos and videos (Computer access)");
        try {
            j.put("permission", "media");
        } catch (JSONException ignored) {
        }
        json(out, 403, j);
        return false;
    }

    private static Uri collection(String kind) {
        return "video".equals(kind) ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI
                : MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
    }

    private void mediaList(OutputStream out, Map<String, String> q) throws IOException, JSONException {
        if (!needMedia(out)) return;
        String kind = q.getOrDefault("kind", "image");
        int offset = Integer.parseInt(q.getOrDefault("offset", "0"));
        int limit = Math.min(500, Integer.parseInt(q.getOrDefault("limit", "200")));
        String album = q.get("album");
        boolean video = "video".equals(kind);
        String[] cols = video
                ? new String[]{MediaStore.MediaColumns._ID, MediaStore.MediaColumns.DISPLAY_NAME,
                MediaStore.MediaColumns.BUCKET_DISPLAY_NAME, MediaStore.MediaColumns.SIZE,
                MediaStore.MediaColumns.DATE_TAKEN, MediaStore.MediaColumns.DATE_MODIFIED,
                MediaStore.MediaColumns.MIME_TYPE, MediaStore.MediaColumns.WIDTH,
                MediaStore.MediaColumns.HEIGHT, MediaStore.Video.Media.DURATION}
                : new String[]{MediaStore.MediaColumns._ID, MediaStore.MediaColumns.DISPLAY_NAME,
                MediaStore.MediaColumns.BUCKET_DISPLAY_NAME, MediaStore.MediaColumns.SIZE,
                MediaStore.MediaColumns.DATE_TAKEN, MediaStore.MediaColumns.DATE_MODIFIED,
                MediaStore.MediaColumns.MIME_TYPE, MediaStore.MediaColumns.WIDTH,
                MediaStore.MediaColumns.HEIGHT};
        String where = album != null ? MediaStore.MediaColumns.BUCKET_DISPLAY_NAME + "=?" : null;
        String[] args = album != null ? new String[]{album} : null;
        JSONArray items = new JSONArray();
        int total = 0;
        try (Cursor c = ctx.getContentResolver().query(collection(kind), cols, where, args,
                MediaStore.MediaColumns.DATE_MODIFIED + " DESC")) {
            if (c != null) {
                total = c.getCount();
                if (c.moveToPosition(offset)) {
                    do {
                        JSONObject e = new JSONObject();
                        e.put("id", c.getLong(0));
                        e.put("name", c.getString(1));
                        e.put("album", c.getString(2));
                        e.put("size", c.getLong(3));
                        long taken = c.getLong(4);
                        e.put("taken", taken > 0 ? taken / 1000 : c.getLong(5));
                        e.put("modified", c.getLong(5));
                        e.put("mime", c.getString(6));
                        e.put("width", c.getInt(7));
                        e.put("height", c.getInt(8));
                        if (video) e.put("duration", c.getLong(9) / 1000);
                        e.put("kind", kind);
                        items.put(e);
                    } while (items.length() < limit && c.moveToNext());
                }
            }
        }
        json(out, 200, new JSONObject().put("total", total).put("offset", offset).put("items", items));
    }

    private void mediaThumb(OutputStream out, Map<String, String> q) throws IOException {
        if (!needMedia(out)) return;
        Uri uri = ContentUris.withAppendedId(collection(q.get("kind")), Long.parseLong(q.get("id")));
        Bitmap b;
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                int px = 320;   // the grid; the viewer asks for a bigger preview (over Bluetooth)
                try {
                    px = Math.max(96, Math.min(1600, Integer.parseInt(q.getOrDefault("size", "320"))));
                } catch (NumberFormatException ignored) {
                }
                if (px > 512 && !"video".equals(q.get("kind")) && Build.VERSION.SDK_INT >= 28) {
                    // The thumbnail cache tops out around 512 px: decode the photo itself.
                    final int edge = px;
                    b = android.graphics.ImageDecoder.decodeBitmap(
                            android.graphics.ImageDecoder.createSource(ctx.getContentResolver(), uri),
                            (decoder, info, src) -> {
                                int w = info.getSize().getWidth(), h = info.getSize().getHeight();
                                float scale = Math.min(1f, edge / (float) Math.max(w, h));
                                decoder.setTargetSize(Math.max(1, Math.round(w * scale)),
                                        Math.max(1, Math.round(h * scale)));
                                decoder.setAllocator(android.graphics.ImageDecoder.ALLOCATOR_SOFTWARE);
                            });
                } else {
                    b = ctx.getContentResolver().loadThumbnail(uri, new Size(px, px), null);
                }
            } else if ("video".equals(q.get("kind"))) {
                b = MediaStore.Video.Thumbnails.getThumbnail(ctx.getContentResolver(),
                        Long.parseLong(q.get("id")), MediaStore.Video.Thumbnails.MINI_KIND, null);
            } else {
                b = MediaStore.Images.Thumbnails.getThumbnail(ctx.getContentResolver(),
                        Long.parseLong(q.get("id")), MediaStore.Images.Thumbnails.MINI_KIND, null);
            }
        } catch (IOException | RuntimeException e) {
            b = null;
        }
        if (b == null) {
            json(out, 404, msg("No thumbnail"));
            return;
        }
        ByteArrayOutputStream jpeg = new ByteArrayOutputStream();
        b.compress(Bitmap.CompressFormat.JPEG, 82, jpeg);
        byte[] data = jpeg.toByteArray();
        head(out, 200, "image/jpeg", data.length, null);
        out.write(data);
        out.flush();
    }

    private void mediaFile(OutputStream out, Map<String, String> q) throws IOException {
        if (!needMedia(out)) return;
        Uri uri = ContentUris.withAppendedId(collection(q.get("kind")), Long.parseLong(q.get("id")));
        long size = -1;
        String name = "media", type = "application/octet-stream";
        try (Cursor c = ctx.getContentResolver().query(uri, new String[]{MediaStore.MediaColumns.SIZE,
                MediaStore.MediaColumns.DISPLAY_NAME, MediaStore.MediaColumns.MIME_TYPE}, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                size = c.getLong(0);
                name = c.getString(1);
                type = c.getString(2) != null ? c.getString(2) : type;
            }
        }
        if (size < 0) {
            json(out, 404, msg("No such item"));
            return;
        }
        long offset = q.containsKey("offset") ? Long.parseLong(q.get("offset")) : 0;
        if (!FastLink.get(ctx).askToDownload(name, type, size)) {
            json(out, 403, msg("Download declined on phone"));
            return;
        }
        FastLink.Transfer t = null;
        try (InputStream in = ctx.getContentResolver().openInputStream(uri)) {
            if (in == null) {
                json(out, 404, msg("No such item"));
                return;
            }
            t = shown(q, name, type, size, offset, true);
            stream(out, in, size, offset, type, t);
            end(t, null);
        } catch (IOException e) {
            end(t, e);
            throw e;
        }
    }

    private void mediaUpload(InputStream in, OutputStream out, Map<String, String> q, long length)
            throws IOException, JSONException {
        if (!needMedia(out)) return;
        String name = FileTransfer.safeName(q.getOrDefault("name", "photo.jpg"));
        String type = mime(name);
        boolean video = type.startsWith("video/");
        FastLink.Transfer t = FastLink.get(ctx).trackForComputer(name, type, Math.max(0, length), 0, false);
        try {
            mediaUploadInto(in, out, name, type, video, length, t);
            end(t, null);
        } catch (IOException | JSONException | RuntimeException e) {
            end(t, e instanceof IOException ? (IOException) e : new IOException(e.getMessage()));
            throw e;
        }
    }

    private void mediaUploadInto(InputStream in, OutputStream out, String name, String type, boolean video,
                                 long length, FastLink.Transfer t) throws IOException, JSONException {
        ContentResolver cr = ctx.getContentResolver();
        ContentValues v = new ContentValues();
        v.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        v.put(MediaStore.MediaColumns.MIME_TYPE, type);
        Uri target;
        if (Build.VERSION.SDK_INT >= 29) {
            v.put(MediaStore.MediaColumns.RELATIVE_PATH,
                    (video ? Environment.DIRECTORY_MOVIES : Environment.DIRECTORY_PICTURES) + "/PhoneLink");
            v.put(MediaStore.MediaColumns.IS_PENDING, 1);
            target = cr.insert(video ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI
                    : MediaStore.Images.Media.EXTERNAL_CONTENT_URI, v);
        } else {
            File dir = new File(Environment.getExternalStoragePublicDirectory(
                    video ? Environment.DIRECTORY_MOVIES : Environment.DIRECTORY_PICTURES), "PhoneLink");
            //noinspection ResultOfMethodCallIgnored
            dir.mkdirs();
            File f = unique(dir, name);
            try (FileOutputStream o = new FileOutputStream(f)) {
                copy(in, o, length, t);
            }
            MediaScannerConnection.scanFile(ctx, new String[]{f.getPath()}, null, null);
            json(out, 200, new JSONObject().put("complete", true).put("name", f.getName()));
            return;
        }
        if (target == null) {
            json(out, 500, msg("Android would not create the item"));
            return;
        }
        try (OutputStream o = cr.openOutputStream(target)) {
            if (o == null) throw new IOException("no output");
            copy(in, o, length, t);
        }
        v.clear();
        v.put(MediaStore.MediaColumns.IS_PENDING, 0);
        cr.update(target, v, null, null);
        json(out, 200, new JSONObject().put("complete", true).put("id", ContentUris.parseId(target)));
    }

    // ------------------------------------------------------------- calendar --

    private boolean needCalendar(OutputStream out) throws IOException {
        if (granted(Manifest.permission.READ_CALENDAR) && granted(Manifest.permission.WRITE_CALENDAR)) return true;
        JSONObject j = msg("Allow PhoneLink to use the calendar (Computer access)");
        try {
            j.put("permission", "calendar");
        } catch (JSONException ignored) {
        }
        json(out, 403, j);
        return false;
    }

    // ------------------------------------------------------------- messages --

    private boolean needSms(OutputStream out) throws IOException, JSONException {
        if (SmsStore.allowed(ctx)) return true;
        // "apk": there is nothing to allow in this one
        if (SmsStore.inThisApk(ctx)) {
            json(out, 403, msg("Allow PhoneLink to read and send SMS (Computer access)").put("permission", "sms"));
        } else {    // nothing to allow in this one
            json(out, 501, msg("This phone app can't read SMS. Install NotifyBridge-messages.apk from PhoneLink's "
                    + "releases page over it: your pairing stays"));
        }
        return false;
    }

    private void smsSend(OutputStream out, JSONObject m) throws IOException, JSONException {
        if (!needSms(out)) return;
        String problem = SmsStore.send(ctx, m.optString("address"), m.optString("text"));
        json(out, problem == null ? 200 : 502, problem == null ? new JSONObject().put("ok", true) : msg(problem));
    }

    private void calendars(OutputStream out) throws IOException, JSONException {
        if (!needCalendar(out)) return;
        JSONArray list = new JSONArray();
        try (Cursor c = ctx.getContentResolver().query(CalendarContract.Calendars.CONTENT_URI,
                new String[]{CalendarContract.Calendars._ID, CalendarContract.Calendars.CALENDAR_DISPLAY_NAME,
                        CalendarContract.Calendars.ACCOUNT_NAME, CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL,
                        CalendarContract.Calendars.CALENDAR_COLOR, CalendarContract.Calendars.VISIBLE},
                null, null, null)) {
            while (c != null && c.moveToNext()) {
                list.put(new JSONObject().put("id", c.getLong(0)).put("name", c.getString(1))
                        .put("account", c.getString(2))
                        .put("writable", c.getInt(3) >= CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR)
                        .put("color", String.format("#%06X", 0xFFFFFF & c.getInt(4)))
                        .put("visible", c.getInt(5) == 1));
            }
        }
        json(out, 200, new JSONObject().put("calendars", list));
    }

    private void events(OutputStream out, Map<String, String> q) throws IOException, JSONException {
        if (!needCalendar(out)) return;
        long now = System.currentTimeMillis();
        long from = Long.parseLong(q.getOrDefault("from", String.valueOf(now - 30L * 86_400_000)));
        long to = Long.parseLong(q.getOrDefault("to", String.valueOf(now + 90L * 86_400_000)));
        Uri.Builder b = CalendarContract.Instances.CONTENT_URI.buildUpon();
        ContentUris.appendId(b, from);
        ContentUris.appendId(b, to);
        JSONArray list = new JSONArray();
        try (Cursor c = ctx.getContentResolver().query(b.build(), new String[]{
                CalendarContract.Instances.EVENT_ID, CalendarContract.Instances.TITLE,
                CalendarContract.Instances.BEGIN, CalendarContract.Instances.END,
                CalendarContract.Instances.ALL_DAY, CalendarContract.Instances.EVENT_LOCATION,
                CalendarContract.Instances.DESCRIPTION, CalendarContract.Instances.CALENDAR_ID,
                CalendarContract.Instances.CALENDAR_DISPLAY_NAME, CalendarContract.Instances.RRULE},
                null, null, CalendarContract.Instances.BEGIN + " ASC")) {
            while (c != null && c.moveToNext()) {
                list.put(new JSONObject().put("id", c.getLong(0)).put("title", c.getString(1))
                        .put("start", c.getLong(2)).put("end", c.getLong(3)).put("all_day", c.getInt(4) == 1)
                        .put("location", c.getString(5)).put("description", c.getString(6))
                        .put("calendar_id", c.getLong(7)).put("calendar", c.getString(8))
                        .put("recurring", c.getString(9) != null));
            }
        }
        json(out, 200, new JSONObject().put("events", list));
    }

    private long firstWritableCalendar() {
        try (Cursor c = ctx.getContentResolver().query(CalendarContract.Calendars.CONTENT_URI,
                new String[]{CalendarContract.Calendars._ID},
                CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL + ">=? AND " + CalendarContract.Calendars.VISIBLE + "=1",
                new String[]{String.valueOf(CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR)},
                CalendarContract.Calendars.IS_PRIMARY + " DESC")) {
            if (c != null && c.moveToFirst()) return c.getLong(0);
        }
        return -1;
    }

    private void eventWrite(OutputStream out, String id, JSONObject e) throws IOException, JSONException {
        if (!needCalendar(out)) return;
        ContentValues v = new ContentValues();
        if (e.has("title")) v.put(CalendarContract.Events.TITLE, e.getString("title"));
        if (e.has("start")) v.put(CalendarContract.Events.DTSTART, e.getLong("start"));
        if (e.has("end")) v.put(CalendarContract.Events.DTEND, e.getLong("end"));
        if (e.has("all_day")) v.put(CalendarContract.Events.ALL_DAY, e.getBoolean("all_day") ? 1 : 0);
        if (e.has("location")) v.put(CalendarContract.Events.EVENT_LOCATION, e.getString("location"));
        if (e.has("description")) v.put(CalendarContract.Events.DESCRIPTION, e.getString("description"));
        ContentResolver cr = ctx.getContentResolver();
        long eventId;
        if (id == null) {
            long cal = e.optLong("calendar_id", -1);
            if (cal < 0) cal = firstWritableCalendar();
            if (cal < 0) {
                json(out, 409, msg("The phone has no calendar it can write to"));
                return;
            }
            v.put(CalendarContract.Events.CALENDAR_ID, cal);
            v.put(CalendarContract.Events.EVENT_TIMEZONE, TimeZone.getDefault().getID());
            if (!v.containsKey(CalendarContract.Events.DTEND)) {
                v.put(CalendarContract.Events.DTEND, e.getLong("start") + 3_600_000);
            }
            Uri made = cr.insert(CalendarContract.Events.CONTENT_URI, v);
            if (made == null) {
                json(out, 500, msg("Android would not create the event"));
                return;
            }
            eventId = ContentUris.parseId(made);
        } else {
            eventId = Long.parseLong(id);
            int n = cr.update(ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, eventId), v, null, null);
            if (n == 0) {
                json(out, 404, msg("No such event"));
                return;
            }
        }
        if (e.has("reminder_minutes")) {
            cr.delete(CalendarContract.Reminders.CONTENT_URI, CalendarContract.Reminders.EVENT_ID + "=?",
                    new String[]{String.valueOf(eventId)});
            int minutes = e.getInt("reminder_minutes");
            if (minutes >= 0) {
                ContentValues r = new ContentValues();
                r.put(CalendarContract.Reminders.EVENT_ID, eventId);
                r.put(CalendarContract.Reminders.MINUTES, minutes);
                r.put(CalendarContract.Reminders.METHOD, CalendarContract.Reminders.METHOD_ALERT);
                cr.insert(CalendarContract.Reminders.CONTENT_URI, r);
            }
        }
        json(out, 200, new JSONObject().put("id", eventId));
    }

    private void eventDelete(OutputStream out, String id) throws IOException {
        if (!needCalendar(out)) return;
        int n = ctx.getContentResolver().delete(
                ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, Long.parseLong(id)), null, null);
        json(out, n > 0 ? 200 : 404, msg(n > 0 ? "Deleted" : "No such event"));
    }

    // -------------------------------------------------------------- helpers --

    static String mime(String name) {
        String ext = name.contains(".") ? name.substring(name.lastIndexOf('.') + 1).toLowerCase() : "";
        String t = android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
        return t != null ? t : "application/octet-stream";
    }

    /** A transfer for the phone's transfer screen, when the computer asked for it to be shown. */
    private FastLink.Transfer shown(Map<String, String> q, String name, String mime, long size, long offset,
                                    boolean outgoing) {
        if (!"1".equals(q.get("show"))) return null;
        FastLink.Transfer t = FastLink.get(ctx).trackForComputer(name, mime, size, Math.max(0, offset), outgoing);
        batch(q);
        return t;
    }

    /** The computer's queue says how big the whole batch is (files and bytes). */
    private void batch(Map<String, String> q) {
        try {
            FastLink.get(ctx).computerBatch(q.get("batch"),
                    Integer.parseInt(q.getOrDefault("total", "0")),
                    Long.parseLong(q.getOrDefault("total_bytes", "0")));
        } catch (NumberFormatException ignored) {
        }
    }

    private void end(FastLink.Transfer t, IOException error) {
        if (t == null || t.finished()) return;
        if (error == null) t.done = t.size;
        FastLink.get(ctx).finished(t, error == null, error != null ? "Stopped: " + error.getMessage() : null);
    }

    private static void stream(OutputStream out, InputStream in, long size, long offset, String type,
                               FastLink.Transfer t) throws IOException {
        if (offset < 0 || offset > size) offset = 0;
        long skipped = 0;
        while (skipped < offset) {
            long n = in.skip(offset - skipped);
            if (n <= 0) break;
            skipped += n;
        }
        head(out, 200, type, size - skipped, "X-Size: " + size + "\r\nX-Offset: " + skipped + "\r\n");
        byte[] buf = new byte[BUF];
        long left = size - skipped;
        if (t != null) t.done = skipped;
        while (left > 0) {
            if (t != null && t.state == FastLink.Transfer.State.CANCELED) throw new IOException("cancelled on the phone");
            int n = in.read(buf, 0, (int) Math.min(buf.length, left));
            if (n < 0) break;
            out.write(buf, 0, n);
            left -= n;
            if (t != null) {
                t.done += n;
                t.movedAt = SystemClock.elapsedRealtime();
            }
        }
        out.flush();
        if (left > 0) throw new IOException("file ended early");
    }

    private static void copy(InputStream in, OutputStream out, long length) throws IOException {
        copy(in, out, length, null);
    }

    private static void copy(InputStream in, OutputStream out, long length, FastLink.Transfer t) throws IOException {
        byte[] buf = new byte[BUF];
        long done = 0;
        while (length < 0 || done < length) {
            int n = in.read(buf, 0, (int) (length < 0 ? buf.length : Math.min(buf.length, length - done)));
            if (n < 0) break;
            out.write(buf, 0, n);
            done += n;
            if (t != null) {
                t.done = done;
                t.movedAt = SystemClock.elapsedRealtime();
            }
        }
    }

    private static void drain(InputStream in, long length) throws IOException {
        copy(in, new OutputStream() {
            @Override public void write(int b) { }
            @Override public void write(byte[] b, int off, int len) { }
        }, length);
    }

    private static JSONObject body(InputStream in, long length) throws IOException, JSONException {
        if (length <= 0) return new JSONObject();
        if (length > (16 << 20)) throw new IOException("body too large");
        byte[] b = new byte[(int) length];
        int off = 0;
        while (off < b.length) {
            int n = in.read(b, off, b.length - off);
            if (n < 0) throw new IOException("short body");
            off += n;
        }
        return new JSONObject(new String(b, StandardCharsets.UTF_8));
    }

    private static void head(OutputStream out, int code, String type, long length, String extra)
            throws IOException {
        String reason = code == 200 ? "OK" : code == 400 ? "Bad Request" : code == 403 ? "Forbidden"
                : code == 404 ? "Not Found" : code == 409 ? "Conflict" : "Error";
        String h = "HTTP/1.1 " + code + " " + reason + "\r\nContent-Type: " + type + "\r\nContent-Length: "
                + length + "\r\n" + (extra != null ? extra : "") + "Connection: close\r\n\r\n";
        out.write(h.getBytes(StandardCharsets.US_ASCII));
    }

    static void json(OutputStream out, int code, JSONObject body) throws IOException {
        byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
        head(out, code, "application/json", data.length, null);
        out.write(data);
        out.flush();
    }

    static JSONObject msg(String m) {
        JSONObject j = new JSONObject();
        try {
            j.put("message", m);
        } catch (JSONException ignored) {
        }
        return j;
    }
}
