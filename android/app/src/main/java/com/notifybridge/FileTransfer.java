package com.notifybridge;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.SystemClock;
import android.provider.MediaStore;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.net.URLDecoder;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/**
 * Notify Bridge's file transfer protocol (the same one desktop/filetransfer.py
 * speaks): each device runs a small HTTP server; the sender makes a
 * prepare-upload call with the file list, gets a session and one token per
 * file, then uploads every file on a request of its own, several at once.
 *
 *   GET  /api/notifybridge/v1/info
 *   POST /api/notifybridge/v1/register          (discovery answer)
 *   POST /api/notifybridge/v1/prepare-upload    {info, files} → {sessionId, files: id→token}
 *   POST /api/notifybridge/v1/upload?sessionId&fileId&token   raw bytes
 *   POST /api/notifybridge/v1/cancel?sessionId
 *
 * Each file's SHA-256 goes in prepare-upload (like LocalSend); the receiver
 * hashes the bytes as they arrive and answers 422 instead of keeping a file
 * that doesn't match.
 *
 * Discovery: the computer's fingerprint and addresses arrive over Bluetooth;
 * otherwise a multicast announcement on 224.0.0.168:53318 makes the computer
 * register with us. Only the paired computer may send files here.
 */
final class FileTransfer {

    static final int PORT = 53318;
    static final String API = "/api/notifybridge/v1";
    static final String MCAST = "224.0.0.168";
    static final int PARALLEL = 3;
    private static final int BUF = 1 << 20;

    private static FileTransfer instance;

    static synchronized FileTransfer get(Context c) {
        if (instance == null) instance = new FileTransfer(c.getApplicationContext());
        return instance;
    }

    /** Where the computer's transfer server is. */
    static final class Peer {
        final String ip;
        final int port;

        Peer(String ip, int port) {
            this.ip = ip;
            this.port = port;
        }

        String base() {
            return "http://" + ip + ":" + port + API;
        }
    }

    private final Context ctx;
    private final ExecutorService pool = Executors.newCachedThreadPool();
    private volatile ServerSocket server;
    private volatile int port = PORT;
    private volatile Peer lastPc;
    private volatile long lastPcAt;
    private final Object pcSeen = new Object();

    /** The one incoming session at a time. */
    private volatile Session session;

    private static final class Session {
        final String id, ip;
        final Map<String, In> files = new HashMap<>();
        volatile boolean cancelled;
        volatile long last = SystemClock.elapsedRealtime();

        Session(String id, String ip) {
            this.id = id;
            this.ip = ip;
        }
    }

    private static final class In {
        String token;
        String sha256; // what the sender says the file hashes to, or null
        FastLink.Transfer transfer;
        volatile boolean done;
    }

    private FileTransfer(Context ctx) {
        this.ctx = ctx;
    }

    // ------------------------------------------------------------ identity --

    String fingerprint() {
        return Prefs.fingerprint(ctx);
    }

    int port() {
        return port;
    }

    JSONObject info(boolean withNet) {
        JSONObject j = new JSONObject();
        try {
            j.put("alias", Build.MANUFACTURER + " " + Build.MODEL);
            j.put("version", "1.0");
            j.put("deviceModel", Build.MODEL);
            j.put("deviceType", "mobile");
            j.put("fingerprint", fingerprint());
            j.put("download", false);
            if (withNet) {
                j.put("port", port);
                j.put("protocol", "http");
            }
        } catch (JSONException ignored) {
        }
        return j;
    }

    /** This phone's IPv4 addresses, for the computer to try. */
    static List<String> localIps() {
        List<String> out = new ArrayList<>();
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                String n = ni.getName();
                if (n.startsWith("rmnet") || n.startsWith("ccmni") || n.startsWith("dummy") || n.startsWith("tun")) continue;
                for (InetAddress a : Collections.list(ni.getInetAddresses())) {
                    if (a instanceof Inet4Address) out.add(a.getHostAddress());
                }
            }
        } catch (IOException ignored) {
        }
        return out;
    }

    // -------------------------------------------------------------- server --

    synchronized void start() {
        if (server != null && !server.isClosed()) return;
        for (int p = PORT; p <= PORT + 2; p++) {
            try {
                ServerSocket s = new ServerSocket();
                s.setReuseAddress(true);
                s.bind(new InetSocketAddress(p));
                server = s;
                port = p;
                Thread t = new Thread(() -> acceptLoop(s), "transfer-server");
                t.setDaemon(true);
                t.start();
                return;
            } catch (IOException ignored) {
            }
        }
    }

    private void acceptLoop(ServerSocket s) {
        while (!s.isClosed()) {
            try {
                Socket c = s.accept();
                pool.execute(() -> handle(c));
            } catch (IOException e) {
                return;
            }
        }
    }

    private void handle(Socket c) {
        try (Socket sock = c) {
            sock.setReceiveBufferSize(4 << 20);
            InputStream in = new BufferedInputStream(sock.getInputStream(), BUF);
            OutputStream out = sock.getOutputStream();
            String requestLine = readLine(in);
            if (requestLine == null) return;
            String[] parts = requestLine.split(" ");
            if (parts.length < 2) return;
            String method = parts[0];
            String target = parts[1];
            long length = -1;
            for (String h; (h = readLine(in)) != null && !h.isEmpty(); ) {
                int colon = h.indexOf(':');
                if (colon > 0 && h.substring(0, colon).trim().equalsIgnoreCase("content-length")) {
                    length = Long.parseLong(h.substring(colon + 1).trim());
                }
            }
            int q = target.indexOf('?');
            String path = q >= 0 ? target.substring(0, q) : target;
            Map<String, String> query = parseQuery(q >= 0 ? target.substring(q + 1) : "");
            String ip = sock.getInetAddress().getHostAddress();

            if (method.equals("GET") && path.equals(API + "/info")) {
                reply(out, 200, info(false));
            } else if (method.equals("POST") && path.equals(API + "/register")) {
                JSONObject body = new JSONObject(readBody(in, length));
                if (isPartner(body.optString("fingerprint"))) seenPc(ip, body.optInt("port", PORT));
                reply(out, 200, info(false));
            } else if (method.equals("POST") && path.equals(API + "/prepare-upload")) {
                prepareUpload(out, ip, new JSONObject(readBody(in, length)));
            } else if (method.equals("POST") && path.equals(API + "/upload")) {
                upload(in, out, ip, query, length);
            } else if (method.equals("POST") && path.equals(API + "/cancel")) {
                cancelIncoming(query.get("sessionId"));
                reply(out, 200, null);
            } else {
                reply(out, 404, null);
            }
        } catch (IOException | JSONException | NumberFormatException ignored) {
        }
    }

    private boolean isPartner(String fp) {
        String partner = Prefs.pcFingerprint(ctx);
        return fp != null && !fp.isEmpty() && fp.equals(partner);
    }

    private void prepareUpload(OutputStream out, String ip, JSONObject req) throws IOException, JSONException {
        JSONObject info = req.optJSONObject("info");
        JSONObject files = req.optJSONObject("files");
        if (info == null || !isPartner(info.optString("fingerprint"))) {
            reply(out, 403, msg("Only the paired computer can send files"));
            return;
        }
        if (files == null || files.length() == 0) {
            reply(out, 204, null);
            return;
        }
        Session old = session;
        if (old != null && !old.cancelled && SystemClock.elapsedRealtime() - old.last < 90_000) {
            reply(out, 409, msg("Busy with another transfer"));
            return;
        }
        seenPc(ip, info.optInt("port", PORT));
        Session s = new Session(randomHex(12), ip);
        JSONObject tokens = new JSONObject();
        for (Iterator<String> it = files.keys(); it.hasNext(); ) {
            String id = it.next();
            JSONObject f = files.getJSONObject(id);
            In inFile = new In();
            inFile.token = randomHex(16);
            String sha = f.optString("sha256", "");
            if (sha.matches("[0-9a-fA-F]{64}")) inFile.sha256 = sha.toLowerCase(java.util.Locale.ROOT);
            String name = safeName(f.optString("fileName", "file"));
            String mime = f.optString("fileType", "");
            if (mime.isEmpty()) mime = FastLink.guessMime(name);
            inFile.transfer = FastLink.get(ctx).track(name, mime, f.optLong("size"), false);
            s.files.put(id, inFile);
            tokens.put(id, inFile.token);
        }
        session = s; // holds the slot while we ask
        List<FastLink.Transfer> offered = new ArrayList<>();
        for (In x : s.files.values()) offered.add(x.transfer);
        String from = info.optString("alias", "Your computer");
        if (!FastLink.get(ctx).askToReceive(from, offered)) {
            if (session == s) session = null;
            reply(out, 403, msg("Declined"));
            return;
        }
        FastLink.get(ctx).incomingStarted();
        JSONObject resp = new JSONObject();
        resp.put("sessionId", s.id);
        resp.put("files", tokens);
        reply(out, 200, resp);
    }

    private void upload(InputStream in, OutputStream out, String ip, Map<String, String> q, long length)
            throws IOException {
        Session s = session;
        String sid = q.get("sessionId"), fid = q.get("fileId"), token = q.get("token");
        if (sid == null || fid == null || token == null) {
            reply(out, 400, msg("Missing parameters"));
            return;
        }
        In f = s != null && s.id.equals(sid) ? s.files.get(fid) : null;
        if (s == null || s.cancelled || f == null || !f.token.equals(token) || !s.ip.equals(ip)) {
            reply(out, 403, msg("Invalid token or IP address"));
            return;
        }
        if (length < 0) {
            reply(out, 400, msg("Content-Length required"));
            return;
        }
        FastLink.Transfer t = f.transfer;
        ContentResolver cr = ctx.getContentResolver();
        Uri uri = null;
        t.state = FastLink.Transfer.State.ACTIVE;
        t.startedAt = SystemClock.elapsedRealtime();
        boolean ok = false;
        String error = "transfer failed";
        MessageDigest sha = f.sha256 != null ? newSha256() : null;
        try {
            if (Build.VERSION.SDK_INT < 29) throw new IOException("needs Android 10");
            ContentValues v = new ContentValues();
            v.put(MediaStore.MediaColumns.DISPLAY_NAME, t.name);
            v.put(MediaStore.MediaColumns.MIME_TYPE, t.mime);
            v.put(MediaStore.MediaColumns.RELATIVE_PATH, "Download/Notify Bridge");
            v.put(MediaStore.MediaColumns.IS_PENDING, 1);
            uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            if (uri == null) throw new IOException("can't save to Downloads");
            try (OutputStream file = cr.openOutputStream(uri)) {
                if (file == null) throw new IOException("can't save to Downloads");
                byte[] buf = new byte[BUF];
                long left = length;
                while (left > 0) {
                    if (s.cancelled || t.state == FastLink.Transfer.State.CANCELED) throw new IOException("cancelled");
                    int n = in.read(buf, 0, (int) Math.min(buf.length, left));
                    if (n < 0) throw new IOException("connection lost mid-file");
                    file.write(buf, 0, n);
                    if (sha != null) sha.update(buf, 0, n);
                    left -= n;
                    t.done += n;
                    s.last = SystemClock.elapsedRealtime();
                    FastLink.get(ctx).moved(n);
                }
            }
            if (sha != null && !hex(sha.digest()).equals(f.sha256)) {
                error = "arrived damaged (checksum mismatch)";
                reply(out, 422, msg("Checksum mismatch"));
                return; // the half-written file is deleted below
            }
            ContentValues done = new ContentValues();
            done.put(MediaStore.MediaColumns.IS_PENDING, 0);
            cr.update(uri, done, null, null);
            t.savedAs = uri;
            ok = true;
            reply(out, 200, null);
        } finally {
            if (!ok && uri != null) cr.delete(uri, null, null);
            FastLink.get(ctx).finished(t, ok, ok ? null : error);
            if (ok) FastLink.get(ctx).received(t);
            f.done = true;
            boolean all = true;
            for (In x : s.files.values()) all &= x.done;
            if (all && session == s) session = null;
        }
    }

    private void cancelIncoming(String sid) {
        Session s = session;
        if (s == null || sid == null || !s.id.equals(sid)) return;
        s.cancelled = true;
        session = null;
        for (In f : s.files.values()) {
            if (!f.transfer.finished()) FastLink.get(ctx).finished(f.transfer, false, "cancelled by the computer");
        }
    }

    /** Cancel what's coming in (from the transfer screen). */
    void cancelIncomingLocally() {
        Session s = session;
        if (s != null) {
            s.cancelled = true;
            session = null;
        }
    }

    // ---------------------------------------------------------- discovery --

    private void seenPc(String ip, int port) {
        synchronized (pcSeen) {
            lastPc = new Peer(ip, port);
            lastPcAt = SystemClock.elapsedRealtime();
            pcSeen.notifyAll();
        }
    }

    /** The computer's transfer server, if we can reach it now (same Wi-Fi or an existing link). */
    Peer findPc(long waitMs) {
        String fp = Prefs.pcFingerprint(ctx);
        if (fp == null) return null;
        List<Peer> candidates = new ArrayList<>();
        if (lastPc != null) candidates.add(lastPc);
        int pcPort = Prefs.pcPort(ctx);
        for (String ip : Prefs.pcIps(ctx)) candidates.add(new Peer(ip, pcPort));
        for (Peer p : candidates) {
            if (probe(p, fp)) return p;
        }
        if (waitMs <= 0) return null;
        // Ask the network: the computer answers with /register (Wi-Fi only).
        long since = SystemClock.elapsedRealtime();
        announce();
        long deadline = since + waitMs;
        synchronized (pcSeen) {
            while (SystemClock.elapsedRealtime() < deadline) {
                if (lastPc != null && lastPcAt >= since) return lastPc;
                try {
                    pcSeen.wait(Math.max(1, deadline - SystemClock.elapsedRealtime()));
                } catch (InterruptedException e) {
                    return null;
                }
            }
        }
        return null;
    }

    boolean probe(Peer p, String fp) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(p.base() + "/info").openConnection();
            c.setConnectTimeout(1200);
            c.setReadTimeout(1500);
            if (c.getResponseCode() != 200) return false;
            JSONObject info = new JSONObject(readAll(c.getInputStream()));
            if (!fp.equals(info.optString("fingerprint"))) return false;
            seenPc(p.ip, p.port);
            return true;
        } catch (IOException | JSONException e) {
            return false;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    /** Tell the computer where we are (after joining its Wi-Fi Direct). */
    boolean register(Peer pc) {
        try {
            post(pc, "/register", info(true), null, 3000);
            seenPc(pc.ip, pc.port);
            return true;
        } catch (IOException e) {
            return false;
        }
    }

    private void announce() {
        WifiManager wm = ctx.getSystemService(WifiManager.class);
        WifiManager.MulticastLock lock = wm != null ? wm.createMulticastLock("notifybridge") : null;
        try {
            if (lock != null) lock.acquire();
            JSONObject j = info(true);
            j.put("announce", true);
            byte[] data = j.toString().getBytes(StandardCharsets.UTF_8);
            try (DatagramSocket s = new DatagramSocket()) {
                s.send(new DatagramPacket(data, data.length, InetAddress.getByName(MCAST), PORT));
            }
        } catch (IOException | JSONException | RuntimeException ignored) {
        } finally {
            if (lock != null && lock.isHeld()) lock.release();
        }
    }

    // -------------------------------------------------------------- client --

    /** Send files: prepare-upload, then every file on its own request, PARALLEL at a time. */
    void send(Peer pc, List<FastLink.OutFile> files) {
        JSONObject list = new JSONObject();
        Map<String, FastLink.OutFile> byId = new HashMap<>();
        try {
            for (FastLink.OutFile f : files) {
                String id = randomHex(8);
                byId.put(id, f);
                JSONObject j = new JSONObject();
                j.put("id", id);
                j.put("fileName", f.name);
                j.put("size", f.size);
                j.put("fileType", f.mime);
                j.put("sha256", f.sha256 != null ? f.sha256 : JSONObject.NULL);
                j.put("preview", JSONObject.NULL);
                list.put(id, j);
            }
            JSONObject req = new JSONObject();
            req.put("info", info(true));
            req.put("files", list);
            // waits while the computer asks "Accept?" (up to a minute)
            String resp = post(pc, "/prepare-upload", req, null, 75_000);
            if (resp.isEmpty()) {
                for (FastLink.OutFile f : files) FastLink.get(ctx).finished(f.transfer, true, null);
                return;
            }
            JSONObject r = new JSONObject(resp);
            String sid = r.getString("sessionId");
            JSONObject tokens = r.getJSONObject("files");
            ExecutorService workers = Executors.newFixedThreadPool(PARALLEL);
            List<Future<?>> jobs = new ArrayList<>();
            for (Map.Entry<String, FastLink.OutFile> e : byId.entrySet()) {
                String token = tokens.optString(e.getKey(), null);
                FastLink.OutFile f = e.getValue();
                if (token == null) {
                    closeQuietly(f.pfd);
                    FastLink.get(ctx).finished(f.transfer, false, "the computer didn't accept it");
                    continue;
                }
                jobs.add(workers.submit(() -> uploadOne(pc, sid, e.getKey(), token, f)));
            }
            for (Future<?> j : jobs) {
                try {
                    j.get();
                } catch (Exception ignored) {
                }
            }
            workers.shutdown();
            boolean anyFailed = false;
            for (FastLink.OutFile f : files) anyFailed |= f.transfer.state != FastLink.Transfer.State.DONE;
            if (anyFailed) {
                try {
                    post(pc, "/cancel", null, "sessionId=" + sid, 3000);
                } catch (IOException ignored) {
                }
            }
        } catch (IOException | JSONException e) {
            for (FastLink.OutFile f : files) {
                closeQuietly(f.pfd);
                if (!f.transfer.finished()) FastLink.get(ctx).finished(f.transfer, false, e.getMessage());
            }
        }
    }

    private void uploadOne(Peer pc, String sid, String id, String token, FastLink.OutFile f) {
        FastLink.Transfer t = f.transfer;
        if (t.state == FastLink.Transfer.State.CANCELED) {
            closeQuietly(f.pfd);
            return;
        }
        HttpURLConnection c = null;
        try {
            URL url = new URL(pc.base() + "/upload?sessionId=" + sid + "&fileId=" + id + "&token=" + token);
            c = (HttpURLConnection) url.openConnection();
            t.connection = c;
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setConnectTimeout(5000);
            c.setReadTimeout(60_000);
            c.setFixedLengthStreamingMode(f.size);
            c.setRequestProperty("Content-Type", "application/octet-stream");
            t.state = FastLink.Transfer.State.ACTIVE;
            t.startedAt = SystemClock.elapsedRealtime();
            byte[] buf = new byte[BUF];
            try (OutputStream o = c.getOutputStream();
                 InputStream in = new FileInputStream(f.pfd.getFileDescriptor())) {
                long left = f.size;
                while (left > 0) {
                    if (t.state == FastLink.Transfer.State.CANCELED) throw new IOException("cancelled");
                    int n = in.read(buf, 0, (int) Math.min(buf.length, left));
                    if (n < 0) throw new IOException("file ended early");
                    o.write(buf, 0, n);
                    left -= n;
                    t.done += n;
                    FastLink.get(ctx).moved(n);
                }
            }
            int code = c.getResponseCode();
            if (code == 422) throw new IOException("damaged on the way (checksum mismatch)");
            if (code >= 300) throw new IOException("the computer answered " + code);
            FastLink.get(ctx).finished(t, true, null);
        } catch (IOException e) {
            FastLink.get(ctx).finished(t, false, e.getMessage());
        } finally {
            t.connection = null;
            if (c != null) c.disconnect();
            closeQuietly(f.pfd);
        }
    }

    private String post(Peer pc, String path, JSONObject body, String query, int timeoutMs) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(pc.base() + path + (query != null ? "?" + query : ""))
                .openConnection();
        try {
            c.setRequestMethod("POST");
            c.setConnectTimeout(Math.min(timeoutMs, 5000));
            c.setReadTimeout(timeoutMs);
            byte[] data = body != null ? body.toString().getBytes(StandardCharsets.UTF_8) : new byte[0];
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(data.length);
            c.setRequestProperty("Content-Type", "application/json");
            try (OutputStream o = c.getOutputStream()) {
                o.write(data);
            }
            int code = c.getResponseCode();
            if (code == 204) return "";
            if (code >= 300) {
                String err = "";
                try {
                    InputStream es = c.getErrorStream();
                    if (es != null) err = new JSONObject(readAll(es)).optString("message");
                } catch (JSONException ignored) {
                }
                throw new IOException(err.isEmpty() ? "the computer answered " + code : err);
            }
            return readAll(c.getInputStream());
        } finally {
            c.disconnect();
        }
    }

    // ------------------------------------------------------------- helpers --

    private static void reply(OutputStream out, int code, JSONObject body) throws IOException {
        byte[] data = body != null ? body.toString().getBytes(StandardCharsets.UTF_8) : new byte[0];
        String reason = code == 200 ? "OK" : code == 204 ? "No Content" : code == 400 ? "Bad Request"
                : code == 403 ? "Forbidden" : code == 404 ? "Not Found" : code == 409 ? "Conflict"
                : code == 422 ? "Unprocessable Entity" : "Error";
        String head = "HTTP/1.1 " + code + " " + reason + "\r\n"
                + (body != null ? "Content-Type: application/json\r\n" : "")
                + "Content-Length: " + data.length + "\r\nConnection: close\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.US_ASCII));
        out.write(data);
        out.flush();
    }

    private static JSONObject msg(String m) {
        JSONObject j = new JSONObject();
        try {
            j.put("message", m);
        } catch (JSONException ignored) {
        }
        return j;
    }

    private static String readBody(InputStream in, long length) throws IOException {
        if (length <= 0) return "{}";
        if (length > (8 << 20)) throw new IOException("body too large");
        byte[] b = new byte[(int) length];
        int off = 0;
        while (off < b.length) {
            int n = in.read(b, off, b.length - off);
            if (n < 0) throw new IOException("short body");
            off += n;
        }
        return new String(b, StandardCharsets.UTF_8);
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        for (int n; (n = in.read(buf)) > 0; ) b.write(buf, 0, n);
        return b.toString("UTF-8");
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream(128);
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c != '\r') b.write(c);
            if (b.size() > 16384) throw new IOException("line too long");
        }
        if (c == -1 && b.size() == 0) return null;
        return b.toString("UTF-8");
    }

    private static Map<String, String> parseQuery(String q) {
        Map<String, String> m = new HashMap<>();
        for (String part : q.split("&")) {
            int eq = part.indexOf('=');
            if (eq <= 0) continue;
            try {
                m.put(URLDecoder.decode(part.substring(0, eq), "UTF-8"), URLDecoder.decode(part.substring(eq + 1), "UTF-8"));
            } catch (IllegalArgumentException | java.io.UnsupportedEncodingException ignored) {
            }
        }
        return m;
    }

    /**
     * SHA-256 of a file we're about to send, or null if it can't be read twice
     * (a pipe, say): then the computer just doesn't check it. Reads by position,
     * so the descriptor is still at the start for the upload.
     */
    static String sha256(FastLink.OutFile f) {
        MessageDigest sha = newSha256();
        if (sha == null) return null;
        try (FileInputStream in = new FileInputStream(f.pfd.getFileDescriptor())) {
            FileChannel ch = in.getChannel();
            byte[] buf = new byte[BUF];
            ByteBuffer bb = ByteBuffer.wrap(buf);
            long pos = 0;
            while (pos < f.size) {
                if (f.transfer != null && f.transfer.state == FastLink.Transfer.State.CANCELED) return null;
                bb.clear();
                bb.limit((int) Math.min(buf.length, f.size - pos));
                int n = ch.read(bb, pos);
                if (n < 0) return null; // shorter than it said: the upload will fail anyway
                sha.update(buf, 0, n);
                pos += n;
            }
            return hex(sha.digest());
        } catch (IOException | RuntimeException e) {
            return null;
        }
    }

    private static MessageDigest newSha256() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            return null;
        }
    }

    private static String hex(byte[] b) {
        StringBuilder sb = new StringBuilder(b.length * 2);
        for (byte x : b) sb.append(Character.forDigit((x >> 4) & 0xf, 16)).append(Character.forDigit(x & 0xf, 16));
        return sb.toString();
    }

    private static final SecureRandom random = new SecureRandom();

    static String randomHex(int bytes) {
        byte[] b = new byte[bytes];
        random.nextBytes(b);
        StringBuilder sb = new StringBuilder();
        for (byte x : b) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    static String safeName(String n) {
        n = n.replaceAll("[/\\\\:*?\"<>|\\r\\n\\x00]+", "_").trim();
        if (n.isEmpty() || n.equals(".") || n.equals("..")) n = "file";
        return n.length() > 200 ? n.substring(0, 200) : n;
    }

    private static void closeQuietly(java.io.Closeable c) {
        try {
            if (c != null) c.close();
        } catch (IOException ignored) {
        }
    }
}
