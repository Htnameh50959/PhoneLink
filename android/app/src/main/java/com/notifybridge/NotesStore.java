package com.notifybridge;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/**
 * PhoneLink notes on the phone, kept in one JSON file, synchronised with the
 * computer's Notes workspace.
 *
 * Each note: {id (uuid), title, body, category, favorite, updated (ms),
 * deleted, version}. {@code version} goes up by one on every change on either
 * side. The computer pushes each note it changed together with the version it
 * last saw ({@code base}):
 *   base == current version   → the change applies (fast-forward)
 *   base != current version   → both sides changed it: the phone keeps its own
 *                               text and adds the computer's as a conflict copy
 * The reply is the full list, which the computer then adopts. Deleted notes
 * stay as tombstones so a deletion syncs too.
 */
final class NotesStore {

    private static NotesStore instance;

    static synchronized NotesStore get(Context c) {
        if (instance == null) instance = new NotesStore(c.getApplicationContext());
        return instance;
    }

    private final File file;
    private final List<JSONObject> notes = new ArrayList<>();

    private NotesStore(Context c) {
        file = new File(c.getFilesDir(), "notes.json");
        load();
    }

    private void load() {
        notes.clear();
        if (!file.isFile()) return;
        try (FileInputStream in = new FileInputStream(file)) {
            byte[] b = new byte[(int) file.length()];
            int off = 0;
            while (off < b.length) {
                int n = in.read(b, off, b.length - off);
                if (n < 0) break;
                off += n;
            }
            JSONArray a = new JSONArray(new String(b, 0, off, StandardCharsets.UTF_8));
            for (int i = 0; i < a.length(); i++) {
                JSONObject n = a.optJSONObject(i);
                if (n != null && n.has("id")) notes.add(n);
            }
        } catch (IOException | JSONException ignored) {
        }
    }

    private void save() {
        JSONArray a = new JSONArray();
        for (JSONObject n : notes) a.put(n);
        File tmp = new File(file.getPath() + ".tmp");
        try (FileOutputStream out = new FileOutputStream(tmp)) {
            out.write(a.toString().getBytes(StandardCharsets.UTF_8));
            out.getFD().sync();
        } catch (IOException e) {
            return;
        }
        //noinspection ResultOfMethodCallIgnored
        tmp.renameTo(file);
    }

    private JSONObject find(String id) {
        for (JSONObject n : notes) if (id.equals(n.optString("id"))) return n;
        return null;
    }

    synchronized int count() {
        int c = 0;
        for (JSONObject n : notes) if (!n.optBoolean("deleted")) c++;
        return c;
    }

    /** Live notes for the phone's own list, newest first. */
    synchronized List<JSONObject> visible() {
        List<JSONObject> out = new ArrayList<>();
        for (JSONObject n : notes) if (!n.optBoolean("deleted")) out.add(n);
        out.sort((a, b) -> Long.compare(b.optLong("updated"), a.optLong("updated")));
        return out;
    }

    synchronized JSONObject note(String id) {
        JSONObject n = find(id);
        return n == null ? null : copy(n);
    }

    /** A local edit on the phone (id null = new note). Returns the id. */
    synchronized String edit(String id, String title, String body) {
        JSONObject n = id != null ? find(id) : null;
        try {
            if (n == null) {
                n = new JSONObject();
                n.put("id", UUID.randomUUID().toString());
                n.put("category", "General");
                n.put("favorite", false);
                n.put("version", 0);
                notes.add(n);
            }
            n.put("title", title == null || title.trim().isEmpty() ? "Untitled note" : title.trim());
            n.put("body", body == null ? "" : body);
            n.put("deleted", false);
            n.put("updated", System.currentTimeMillis());
            n.put("version", n.optInt("version") + 1);
        } catch (JSONException ignored) {
        }
        save();
        return n.optString("id");
    }

    synchronized void delete(String id) {
        JSONObject n = find(id);
        if (n == null) return;
        try {
            n.put("deleted", true);
            n.put("updated", System.currentTimeMillis());
            n.put("version", n.optInt("version") + 1);
        } catch (JSONException ignored) {
        }
        save();
    }

    synchronized JSONObject listJson() {
        JSONArray a = new JSONArray();
        for (JSONObject n : notes) a.put(n);
        JSONObject j = new JSONObject();
        try {
            j.put("notes", a);
        } catch (JSONException ignored) {
        }
        return j;
    }

    /** Merge the computer's changes (see the class comment). */
    synchronized JSONObject merge(JSONObject body) throws JSONException {
        JSONArray incoming = body.optJSONArray("notes");
        JSONArray conflicts = new JSONArray();
        int applied = 0;
        if (incoming != null) {
            for (int i = 0; i < incoming.length(); i++) {
                JSONObject in = incoming.optJSONObject(i);
                if (in == null || in.optString("id").isEmpty()) continue;
                JSONObject local = find(in.getString("id"));
                int base = in.optInt("base", 0);
                if (local == null) {
                    JSONObject n = fields(new JSONObject().put("id", in.getString("id")), in);
                    n.put("version", 1);
                    notes.add(n);
                    applied++;
                } else if (local.optInt("version") == base) {
                    fields(local, in);
                    local.put("version", base + 1);
                    applied++;
                } else if (!sameContent(local, in)) {
                    if (in.optBoolean("deleted")) continue;   // deleted there, changed here: keep ours
                    JSONObject copy = fields(new JSONObject().put("id", UUID.randomUUID().toString()), in);
                    copy.put("title", in.optString("title", "Untitled note") + " (conflict from computer)");
                    copy.put("version", 1);
                    copy.put("deleted", false);
                    notes.add(copy);
                    conflicts.put(copy.getString("id"));
                }
            }
        }
        save();
        JSONObject out = listJson();
        out.put("applied", applied);
        out.put("conflicts", conflicts);
        return out;
    }

    private static boolean sameContent(JSONObject a, JSONObject b) {
        return a.optString("title").equals(b.optString("title"))
                && a.optString("body").equals(b.optString("body"))
                && a.optBoolean("deleted") == b.optBoolean("deleted");
    }

    private static JSONObject fields(JSONObject to, JSONObject from) throws JSONException {
        to.put("title", from.optString("title", "Untitled note"));
        to.put("body", from.optString("body", ""));
        to.put("category", from.optString("category", "General"));
        to.put("favorite", from.optBoolean("favorite"));
        to.put("deleted", from.optBoolean("deleted"));
        to.put("updated", from.optLong("updated", System.currentTimeMillis()));
        return to;
    }

    private static JSONObject copy(JSONObject n) {
        try {
            return new JSONObject(n.toString());
        } catch (JSONException e) {
            return new JSONObject();
        }
    }
}
