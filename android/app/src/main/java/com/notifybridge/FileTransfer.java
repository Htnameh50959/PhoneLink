package com.notifybridge;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.provider.MediaStore;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.RandomAccessFile;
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
 * PhoneLink's file transfer protocol (the same one desktop/filetransfer.py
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
    /** Where a computer answered, by fingerprint: Linux and Windows on one computer are two. */
    private final Map<String, Seen> pcSeen = new HashMap<>();
    private static final class Seen {
        final Peer at;
        final long when = SystemClock.elapsedRealtime();
        final int link;
        Seen(Peer at, int link) {
            this.at = at;
            this.link = link;
        }
    }

    /** The one incoming session at a time. */
    private volatile Session session;

    private static final class Session {
        final String id, ip;
        /** "Continue on phone": the computer asks to open the one file it sends. */
        boolean open;
        final Map<String, In> files = new HashMap<>();
        volatile boolean cancelled;
        /** Ended by a lost connection or a newer attempt: its partial files must stay. */
        volatile boolean keepParts;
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
        File partial;
        long size;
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
            j.put("alias", Prefs.phoneName(ctx));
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
        pool.execute(this::cleanOldParts);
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

    /** No computer here (Presence). */
    synchronized void stop() {
        if (server == null) return;
        try {
            server.close();
        } catch (IOException ignored) {
        }
        server = null;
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
            // A link that died mid-file must not leave a read blocked forever.
            sock.setSoTimeout(30_000);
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

            if (!Prefs.receiveFiles(ctx)
                    && (path.equals(API + "/offset") || path.equals(API + "/prepare-upload")
                    || path.equals(API + "/upload") || path.equals(API + "/cancel"))) {
                reply(out, 403, msg("File transfers are turned off"));
                return;
            }
            if (method.equals("GET") && path.equals(API + "/info")) {
                reply(out, 200, info(false));
            } else if (method.equals("GET") && path.equals(API + "/offset")) {
                offset(out, ip, query);
            } else if (method.equals("POST") && path.equals(API + "/register")) {
                JSONObject body = new JSONObject(readBody(in, length));
                for (Prefs.Pc pc : Prefs.pcs(ctx)) {
                    if (pc.fp.equals(body.optString("fingerprint"))) {
                        seenPc(pc.fp, new Peer(ip, body.optInt("port", PORT)), body.optInt("link"));
                    }
                }
                reply(out, 200, info(false));
            } else if (method.equals("POST") && path.equals(API + "/prepare-upload")) {
                prepareUpload(out, ip, new JSONObject(readBody(in, length)));
            } else if (method.equals("POST") && path.equals(API + "/upload")) {
                upload(in, out, ip, query, length);
            } else if (method.equals("POST") && path.equals(API + "/cancel")) {
                cancelIncoming(query.get("sessionId"));
                reply(out, 200, null);
            } else if (PhoneApi.handles(path)) {
                new PhoneApi(ctx).handle(method, path, query, in, out, length);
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
        boolean oldBusy = false;
        if (old != null) {
            for (In pending : old.files.values()) oldBusy |= !pending.done;
        }
        if (old != null && !old.cancelled && oldBusy) {
            // Only the paired computer gets here: it came back after a lost
            // connection. Drop the old session but keep its partial files, so the
            // same files continue where they stopped.
            old.keepParts = true;
            old.cancelled = true;
            for (In pending : old.files.values()) {
                if (!pending.transfer.finished()) {
                    pending.transfer.state = FastLink.Transfer.State.CANCELED;
                    pending.transfer.error = "Continued in a new attempt";
                    pending.transfer.endedAt = SystemClock.elapsedRealtime();
                }
            }
        }
        seenPc(info.optString("fingerprint"), new Peer(ip, info.optInt("port", PORT)), info.optInt("link"));
        Session s = new Session(randomHex(12), ip);
        s.open = files.length() == 1 && Boolean.TRUE.equals(req.opt("open"));
        java.util.Set<String> usedKeys = new java.util.HashSet<>();
        JSONObject tokens = new JSONObject();
        for (Iterator<String> it = files.keys(); it.hasNext(); ) {
            String id = it.next();
            JSONObject f = files.getJSONObject(id);
            In inFile = new In();
            inFile.token = randomHex(16);
            inFile.size = f.optLong("size", -1);
            if (inFile.size < 0) {
                reply(out, 400, msg("Invalid file size"));
                return;
            }
            String sha = f.optString("sha256", "");
            if (sha.matches("[0-9a-fA-F]{64}")) inFile.sha256 = sha.toLowerCase(java.util.Locale.ROOT);
            String name = safeName(f.optString("fileName", "file"));
            String mime = f.optString("fileType", "");
            if (mime.isEmpty()) mime = FastLink.guessMime(name);
            inFile.transfer = FastLink.get(ctx).track(name, mime, f.optLong("size"), false);
            File dir = new File(ctx.getCacheDir(), "phonelink-transfers");
            if (!dir.exists() && !dir.mkdirs()) throw new IOException("Couldn't create transfer cache");
            // Named after the file itself (not this session): a resend after a lost
            // connection finds what already arrived and continues from there.
            String key = partKey(name, inFile.size, inFile.sha256);
            if (!usedKeys.add(key)) key += "-" + id;   // the same file twice in one batch
            inFile.partial = new File(dir, key + ".part");
            if (!inFile.partial.isFile() || inFile.partial.length() > inFile.size) {
                try (OutputStream ignored = new java.io.FileOutputStream(inFile.partial, false)) {
                }
            } else if (inFile.partial.length() > 0) {
                inFile.transfer.done = inFile.partial.length();
            }
            s.files.put(id, inFile);
            tokens.put(id, inFile.token);
        }
        session = s; // holds the slot while we ask
        List<FastLink.Transfer> offered = new ArrayList<>();
        for (In x : s.files.values()) offered.add(x.transfer);
        String from = info.optString("alias", "Your computer");
        if (!FastLink.get(ctx).askToReceive(from, offered)) {
            if (session == s) session = null;
            for (In file : s.files.values()) file.partial.delete();
            reply(out, 403, msg(FastLink.get(ctx).refusal()));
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
        long offset;
        try {
            offset = Long.parseLong(q.getOrDefault("offset", "0"));
        } catch (NumberFormatException e) {
            reply(out, 400, msg("Invalid upload offset"));
            return;
        }
        if (offset < 0 || offset > f.size || length != f.size - offset || f.partial.length() != offset) {
            reply(out, 409, msg("Upload offset does not match partial file"));
            return;
        }
        t.state = FastLink.Transfer.State.ACTIVE;
        t.done = offset;
        t.startedAt = SystemClock.elapsedRealtime();
        long remaining = length;
        try {
            try (RandomAccessFile file = new RandomAccessFile(f.partial, "rw")) {
                file.seek(offset);
                byte[] buf = new byte[BUF];
                while (remaining > 0) {
                    if (s.cancelled || t.state == FastLink.Transfer.State.CANCELED) throw new IOException("cancelled");
                    int n = in.read(buf, 0, (int) Math.min(buf.length, remaining));
                    if (n < 0) throw new IOException("connection lost mid-file");
                    file.write(buf, 0, n);
                    remaining -= n;
                    t.done += n;
                    s.last = SystemClock.elapsedRealtime();
                    t.movedAt = s.last;
                    FastLink.get(ctx).moved(n);
                }
            }
        } catch (IOException e) {
            if (s.keepParts) {
                throw e; // a newer attempt carries on with this partial file
            }
            if (s.cancelled || t.state == FastLink.Transfer.State.CANCELED) {
                f.partial.delete();
                f.done = true;
                FastLink.get(ctx).finished(t, false, "cancelled");
            } else {
                t.state = FastLink.Transfer.State.WAITING;
            }
            throw e;
        }
        if (f.partial.length() != f.size) {
            t.state = FastLink.Transfer.State.WAITING;
            reply(out, 409, msg("Upload ended before all bytes arrived"));
            return;
        }
        if (f.sha256 != null) {
            MessageDigest sha = newSha256();
            try (InputStream source = new FileInputStream(f.partial)) {
                byte[] buf = new byte[BUF];
                for (int n; (n = source.read(buf)) > 0; ) {
                    sha.update(buf, 0, n);
                    t.movedAt = SystemClock.elapsedRealtime();
                }
            }
            if (!hex(sha.digest()).equals(f.sha256)) {
                f.partial.delete();
                t.done = 0;
                t.state = FastLink.Transfer.State.WAITING;
                reply(out, 422, msg("Checksum mismatch"));
                return;
            }
        }
        Uri uri = savePartial(f, t);
        t.savedAs = uri;
        t.done = t.size;
        FastLink.get(ctx).finished(t, true, null);
        FastLink.get(ctx).received(t);
        if (s.open) FastLink.get(ctx).openArrived(t);
        f.done = true;
        f.partial.delete();
        reply(out, 200, null);
    }

    private Uri savePartial(In file, FastLink.Transfer transfer) throws IOException {
        if (Build.VERSION.SDK_INT < 29) throw new IOException("needs Android 10");
        ContentResolver resolver = ctx.getContentResolver();
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, transfer.name);
        values.put(MediaStore.MediaColumns.MIME_TYPE, transfer.mime);
        values.put(MediaStore.MediaColumns.RELATIVE_PATH, "Download/PhoneLink");
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
        if (uri == null) throw new IOException("can't save to Downloads");
        boolean published = false;
        try {
            try (InputStream source = new FileInputStream(file.partial);
                 OutputStream target = resolver.openOutputStream(uri)) {
                if (target == null) throw new IOException("can't save to Downloads");
                byte[] buf = new byte[BUF];
                for (int n; (n = source.read(buf)) > 0; ) {
                    target.write(buf, 0, n);
                    transfer.movedAt = SystemClock.elapsedRealtime();
                }
            }
            ContentValues ready = new ContentValues();
            ready.put(MediaStore.MediaColumns.IS_PENDING, 0);
            if (resolver.update(uri, ready, null, null) <= 0) {
                throw new IOException("Couldn't publish transferred file");
            }
            published = true;
            return uri;
        } finally {
            if (!published) resolver.delete(uri, null, null);
        }
    }

    private void offset(OutputStream out, String ip, Map<String, String> q) throws IOException {
        Session s = session;
        String sid = q.get("sessionId"), fid = q.get("fileId"), token = q.get("token");
        In f = s != null && s.id.equals(sid) ? s.files.get(fid) : null;
        if (s == null || s.cancelled || f == null || !f.token.equals(token) || !s.ip.equals(ip)) {
            reply(out, 403, msg("Invalid token or IP address"));
            return;
        }
        JSONObject response = new JSONObject();
        try {
            response.put("offset", f.done ? f.size : f.partial.length());
            response.put("done", f.done);
        } catch (JSONException e) {
            throw new IOException("Couldn't report transfer progress", e);
        }
        reply(out, 200, response);
    }

    private void cancelIncoming(String sid) {
        Session s = session;
        if (s == null || sid == null || !s.id.equals(sid)) return;
        s.cancelled = true;
        session = null;
        for (In f : s.files.values()) {
            f.partial.delete();
            if (!f.transfer.finished()) FastLink.get(ctx).finished(f.transfer, false, "cancelled by the computer");
        }
    }

    /** Partial-file name for one file: the same file from the same computer gets the same name. */
    private String partKey(String name, long size, String sha) {
        String id = Prefs.pcFingerprint(ctx) + "|" + name + "|" + size + "|" + (sha != null ? sha : "");
        MessageDigest d = newSha256();
        if (d == null) return safeName(name) + "-" + size;
        return hex(d.digest(id.getBytes(StandardCharsets.UTF_8))).substring(0, 32);
    }

    /** Lost connection: forget the session, keep its partial files for a resend. */
    void dropIncomingKeepParts() {
        Session s = session;
        if (s != null) {
            s.keepParts = true;
            s.cancelled = true;
            session = null;
        }
    }

    /** Partial files nobody came back for in a day. */
    private void cleanOldParts() {
        File dir = new File(ctx.getCacheDir(), "phonelink-transfers");
        File[] parts = dir.listFiles();
        if (parts == null) return;
        long old = System.currentTimeMillis() - 24 * 3600_000L;
        for (File f : parts) {
            if (f.lastModified() < old) //noinspection ResultOfMethodCallIgnored
                f.delete();
        }
    }

    /** Cancel what's coming in (from the transfer screen). */
    void cancelIncomingLocally() {
        Session s = session;
        if (s != null) {
            s.cancelled = true;
            session = null;
            for (In file : s.files.values()) file.partial.delete();
        }
    }

    // ---------------------------------------------------------- discovery --

    /** "link": the port where it answers on Wi-Fi without Bluetooth; it can change when it restarts. */
    private void seenPc(String fp, Peer at, int link) {
        if (fp == null) return;
        synchronized (pcSeen) {
            Seen before = pcSeen.get(fp);
            pcSeen.put(fp, new Seen(at, link > 0 || before == null ? link : before.link));
            pcSeen.notifyAll();
        }
    }

    /** That port as it said last, or the one we were told over Bluetooth. */
    int linkOf(Prefs.Pc pc) {
        synchronized (pcSeen) {
            Seen seen = pcSeen.get(pc.fp);
            return seen == null || seen.link <= 0 ? pc.link : seen.link;
        }
    }

    /** The computer's transfer server, if we can reach it now (same Wi-Fi or an existing link). */
    Peer findPc(long waitMs) {
        Prefs.Pc pc = Prefs.pc(ctx);
        return pc == null ? null : findPc(pc, waitMs);
    }

    /**
     * Asks everywhere at once: at the addresses it had, and on the network, where it answers with
     * /register (Wi-Fi only). An old address can take seconds to turn out dead.
     */
    Peer findPc(Prefs.Pc pc, long waitMs) {
        long since = SystemClock.elapsedRealtime();
        List<Peer> candidates = new ArrayList<>();
        synchronized (pcSeen) {
            Seen seen = pcSeen.get(pc.fp);
            if (seen != null) candidates.add(seen.at);
        }
        for (String ip : pc.ips) candidates.add(new Peer(ip, pc.port));
        announce();
        for (Peer p : candidates) new Thread(() -> probe(p, pc.fp), "find-computer").start();
        long deadline = since + (candidates.isEmpty() ? waitMs : Math.max(waitMs, 2600));
        synchronized (pcSeen) {
            while (SystemClock.elapsedRealtime() < deadline) {
                Seen seen = pcSeen.get(pc.fp);
                if (seen != null && seen.when >= since) return seen.at;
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
            c.setConnectTimeout(2500);
            c.setReadTimeout(2500);
            if (c.getResponseCode() != 200) return false;
            JSONObject info = new JSONObject(readAll(c.getInputStream()));
            if (!fp.equals(info.optString("fingerprint"))) return false;
            seenPc(fp, p, info.optInt("link"));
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
            seenPc(Prefs.pcFingerprint(ctx), pc, 0);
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
    void send(Peer pc, List<FastLink.OutFile> files, boolean open) {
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
            if (open) req.put("open", true);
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
            boolean userCancelled = false;
            for (FastLink.OutFile f : files) userCancelled |= f.transfer.state == FastLink.Transfer.State.CANCELED;
            // After a lost connection the computer keeps what arrived, so sending the
            // same files again continues; only a real cancel throws it away.
            if (userCancelled) {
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
        IOException lastError = null;
        long lastProgressAt = SystemClock.elapsedRealtime();
        long progressMark = 0;
        try {
            // Keep trying while the link comes back (Wi-Fi Direct hiccups, screen-off
            // power save): resume from the computer's offset, give up after a minute
            // with nothing moving.
            for (int attempt = 0; attempt < 15; attempt++) {
                if (t.state == FastLink.Transfer.State.CANCELED) throw new IOException("cancelled");
                FastLink link = FastLink.get(ctx);
                while (link.paused() && t.state != FastLink.Transfer.State.CANCELED) {
                    SystemClock.sleep(300);        // Pause: hold, then resume from the offset
                    lastProgressAt = SystemClock.elapsedRealtime();
                }
                HttpURLConnection c = null;
                try {
                    JSONObject state = getUploadOffset(pc, sid, id, token);
                    if (state.optBoolean("done")) {
                        FastLink.get(ctx).finished(t, true, null);
                        return;
                    }
                    long offset = state.optLong("offset", -1);
                    if (offset < 0 || offset > f.size) throw new IOException("computer reported an invalid offset");
                    URL url = new URL(pc.base() + "/upload?sessionId=" + sid + "&fileId=" + id + "&token=" + token
                            + "&offset=" + offset);
                    c = (HttpURLConnection) url.openConnection();
                    t.connection = c;
                    c.setRequestMethod("POST");
                    c.setDoOutput(true);
                    c.setConnectTimeout(5000);
                    c.setReadTimeout(60_000);
                    c.setFixedLengthStreamingMode(f.size - offset);
                    c.setRequestProperty("Content-Type", "application/octet-stream");
                    t.state = FastLink.Transfer.State.ACTIVE;
                    t.startedAt = SystemClock.elapsedRealtime();
                    t.done = offset;
                    byte[] buf = new byte[BUF];
                    try (ParcelFileDescriptor duplicate = ParcelFileDescriptor.dup(f.pfd.getFileDescriptor());
                         FileInputStream in = new FileInputStream(duplicate.getFileDescriptor());
                         OutputStream out = c.getOutputStream()) {
                        in.getChannel().position(offset);
                        long position = offset;
                        while (position < f.size) {
                            if (t.state == FastLink.Transfer.State.CANCELED) throw new IOException("cancelled");
                            if (FastLink.get(ctx).paused()) throw new IOException("paused");
                            long remaining = f.size - position;
                            int n = in.read(buf, 0, (int) Math.min(buf.length, remaining));
                            if (n < 0) throw new IOException("file ended early");
                            out.write(buf, 0, n);
                            position += n;
                            t.done += n;
                            t.movedAt = SystemClock.elapsedRealtime();
                            FastLink.get(ctx).moved(n);
                        }
                    }
                    int code = c.getResponseCode();
                    if (code == 422) throw new IOException("damaged on the way (checksum mismatch)");
                    if (code == 403) throw new GiveUp("the computer stopped this transfer");
                    if (code >= 300) throw new IOException("the computer answered " + code);
                    FastLink.get(ctx).finished(t, true, null);
                    return;
                } catch (IOException e) {
                    lastError = e;
                    if (e instanceof GiveUp || t.state == FastLink.Transfer.State.CANCELED) break;
                    if (FastLink.get(ctx).paused()) {
                        attempt--;                  // not a failure: wait at the top until Resume
                        if (t.state == FastLink.Transfer.State.ACTIVE) t.state = FastLink.Transfer.State.WAITING;
                        continue;
                    }
                    long now = SystemClock.elapsedRealtime();
                    if (t.done > progressMark) {
                        progressMark = t.done;
                        lastProgressAt = now;
                    }
                    if (now - lastProgressAt > 60_000) break;
                    if (t.state == FastLink.Transfer.State.ACTIVE) t.state = FastLink.Transfer.State.WAITING; // "Reconnecting…"
                    if (attempt < 14) {
                        try {
                            Thread.sleep(Math.min(1000L << Math.min(attempt, 3), 8000));
                        } catch (InterruptedException interrupted) {
                            Thread.currentThread().interrupt();
                            throw new IOException("transfer interrupted", interrupted);
                        }
                    }
                } finally {
                    t.connection = null;
                    if (c != null) c.disconnect();
                }
            }
            throw lastError != null ? lastError : new IOException("transfer failed");
        } catch (IOException e) {
            FastLink.get(ctx).finished(t, false, e.getMessage());
        } finally {
            closeQuietly(f.pfd);
        }
    }

    /** The other side said this transfer is over: retrying won't help. */
    private static final class GiveUp extends IOException {
        GiveUp(String m) { super(m); }
    }

    private JSONObject getUploadOffset(Peer pc, String sid, String id, String token) throws IOException {
        String query = "sessionId=" + sid + "&fileId=" + id + "&token=" + token;
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(pc.base() + "/offset?" + query).openConnection();
            connection.setConnectTimeout(5000);
            connection.setReadTimeout(5000);
            int code = connection.getResponseCode();
            if (code >= 300) throw new IOException("computer answered " + code + " when checking transfer offset");
            try {
                return new JSONObject(readAll(connection.getInputStream()));
            } catch (JSONException e) {
                throw new IOException("computer returned invalid transfer progress", e);
            }
        } finally {
            if (connection != null) connection.disconnect();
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
