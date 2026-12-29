package com.notifybridge;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Finished transfers, kept after the app closes (a small JSON file in the
 * app's own storage). The transfer screen shows them grouped by batch.
 */
final class TransferHistory {

    private static final int MAX = 300;
    private static final String FILE = "transfer-history.json";

    /** One batch: files that went together. */
    static final class Batch {
        long id, at;
        boolean outgoing, byComputer;
        int files, done, failed, cancelled;
        long bytes;
        String firstName;
    }

    private TransferHistory() {
    }

    static synchronized void add(Context c, FastLink.Transfer t, long batchId) {
        JSONArray all = load(c);
        JSONObject j = new JSONObject();
        try {
            j.put("batch", batchId);
            j.put("at", System.currentTimeMillis());
            j.put("name", t.name);
            j.put("size", t.size);
            j.put("out", t.outgoing);
            j.put("pc", t.byComputer);
            j.put("state", t.state.name());
            if (t.error != null) j.put("error", t.error);
            if (t.savedAs != null) j.put("uri", t.savedAs.toString());
        } catch (JSONException e) {
            return;
        }
        JSONArray out = new JSONArray();
        out.put(j);
        for (int i = 0; i < all.length() && out.length() < MAX; i++) out.put(all.opt(i));
        save(c, out);
    }

    /** Newest first, grouped by batch. */
    static synchronized List<Batch> batches(Context c, int limit) {
        JSONArray all = load(c);
        List<Batch> list = new ArrayList<>();
        Batch cur = null;
        for (int i = 0; i < all.length(); i++) {
            JSONObject j = all.optJSONObject(i);
            if (j == null) continue;
            long id = j.optLong("batch");
            if (cur == null || cur.id != id) {
                if (list.size() >= limit) break;
                cur = new Batch();
                cur.id = id;
                cur.at = j.optLong("at");
                cur.outgoing = j.optBoolean("out");
                cur.byComputer = j.optBoolean("pc");
                list.add(cur);
            }
            cur.files++;
            cur.firstName = j.optString("name");
            switch (j.optString("state")) {
                case "DONE":
                    cur.done++;
                    cur.bytes += j.optLong("size");
                    break;
                case "FAILED":
                    cur.failed++;
                    break;
                default:
                    cur.cancelled++;
            }
        }
        return list;
    }

    /** The received files of a batch that are still known: {name, content address}. */
    static synchronized List<String[]> received(Context c, long batchId) {
        JSONArray all = load(c);
        List<String[]> out = new ArrayList<>();
        for (int i = 0; i < all.length(); i++) {
            JSONObject j = all.optJSONObject(i);
            if (j == null || j.optLong("batch") != batchId || j.optBoolean("out") || j.optString("uri").isEmpty()) continue;
            out.add(new String[]{j.optString("name"), j.optString("uri")});
        }
        return out;
    }

    static synchronized void renamed(Context c, String uri, String name) {
        JSONArray all = load(c);
        try {
            for (int i = 0; i < all.length(); i++) {
                JSONObject j = all.optJSONObject(i);
                if (j != null && uri.equals(j.optString("uri"))) j.put("name", name);
            }
        } catch (JSONException e) {
            return;
        }
        save(c, all);
    }

    static synchronized void clear(Context c) {
        //noinspection ResultOfMethodCallIgnored
        new File(c.getFilesDir(), FILE).delete();
    }

    private static JSONArray load(Context c) {
        File f = new File(c.getFilesDir(), FILE);
        if (!f.isFile()) return new JSONArray();
        try (InputStream in = new FileInputStream(f)) {
            byte[] b = new byte[(int) Math.min(f.length(), 4 << 20)];
            int off = 0;
            for (int n; off < b.length && (n = in.read(b, off, b.length - off)) > 0; ) off += n;
            return new JSONArray(new String(b, 0, off, StandardCharsets.UTF_8));
        } catch (IOException | JSONException e) {
            return new JSONArray();
        }
    }

    private static void save(Context c, JSONArray a) {
        File tmp = new File(c.getFilesDir(), FILE + ".tmp");
        try (OutputStream o = new FileOutputStream(tmp)) {
            o.write(a.toString().getBytes(StandardCharsets.UTF_8));
        } catch (IOException e) {
            return;
        }
        //noinspection ResultOfMethodCallIgnored
        tmp.renameTo(new File(c.getFilesDir(), FILE));
    }
}
