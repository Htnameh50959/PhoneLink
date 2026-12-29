package com.notifybridge;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Log;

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
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * The computer's clipboard history, as the phone shows it. The computer keeps it;
 * the phone holds the last answer, to look at while the computer is away. That
 * copy is encrypted with a key in Android's key store, which never leaves it, and
 * leaves out what the computer is about to forget (codes, private text).
 */
final class ClipHistory {

    private static final String TAG = "ClipHistory", KEY = "clip_history", CIPHER = "AES/GCM/NoPadding";
    private static final int MOST = 60, LONGEST = 20_000;

    static final class Item {
        final long id, at;
        final String text, from;
        final boolean pinned, cut, soon;

        Item(JSONObject j) {
            id = j.optLong("id");
            at = j.optLong("at") * 1000;
            String t = j.optString("text");
            text = t.length() > LONGEST ? t.substring(0, LONGEST) : t;
            from = Rules.deviceName(j.optString("from"), "");
            pinned = j.optBoolean("pinned");
            cut = j.optBoolean("cut") || t.length() > LONGEST;
            soon = j.optBoolean("soon");
        }

        JSONObject json() throws JSONException {
            return new JSONObject().put("id", id).put("at", at / 1000).put("text", text).put("from", from)
                    .put("pinned", pinned).put("cut", cut);
        }
    }

    private ClipHistory() {
    }

    /** Ask the computer; false when it can't be reached. Not on the main thread. */
    static boolean ask(Context c) {
        return send(c, new JSONObject());
    }

    static boolean pin(Context c, long id, boolean on) {
        try {
            return send(c, new JSONObject().put("action", "pin").put("id", id).put("pinned", on));
        } catch (JSONException e) {
            return false;
        }
    }

    private static boolean send(Context c, JSONObject j) {
        try {
            return BluetoothSender.get(c).sendLive(j.put("type", "clip_history"));
        } catch (JSONException e) {
            return false;
        }
    }

    static List<Item> items(JSONArray a) {
        List<Item> out = new ArrayList<>();
        for (int i = 0; a != null && i < a.length() && out.size() < MOST; i++) {
            JSONObject j = a.optJSONObject(i);
            if (j != null && !j.optString("text").isEmpty()) out.add(new Item(j));
        }
        return out;
    }

    /** The computer's answer (link thread). */
    static void onReply(Context c, JSONObject msg) {
        String addr = Prefs.deviceAddress(c);
        List<Item> items = items(msg.optJSONArray("items"));
        if (msg.optBoolean("ok")) keep(c, addr, items); else forget(c, addr);
        ClipHistoryActivity.onReply(msg.optBoolean("ok"), items, msg.optString("error"));
    }

    // ------------------------------------------------------ the kept copy --

    private static File file(Context c, String addr) {
        return new File(c.getFilesDir(), "clip-history-" + addr.toUpperCase(Locale.US).replaceAll("[^0-9A-F]", ""));
    }

    private static synchronized void keep(Context c, String addr, List<Item> items) {
        if (addr == null) return;
        try {
            JSONArray a = new JSONArray();
            for (Item i : items) if (!i.soon) a.put(i.json());
            Cipher cipher = Cipher.getInstance(CIPHER);
            cipher.init(Cipher.ENCRYPT_MODE, key());
            byte[] sealed = cipher.doFinal(a.toString().getBytes(StandardCharsets.UTF_8));
            File tmp = new File(c.getFilesDir(), "clip-history.tmp");
            try (OutputStream o = new FileOutputStream(tmp)) {
                o.write(cipher.getIV().length);
                o.write(cipher.getIV());
                o.write(sealed);
            }
            if (!tmp.renameTo(file(c, addr))) throw new IOException("couldn't replace the file");
        } catch (Exception e) {
            Log.w(TAG, "Not keeping the history: " + e);
            forget(c, addr);   // never an old copy, never a plain one
        }
    }

    /** What the computer said last time; empty when there is nothing (or it can't be read). */
    static synchronized List<Item> kept(Context c) {
        String addr = Prefs.deviceAddress(c);
        if (addr == null || !file(c, addr).isFile()) return new ArrayList<>();
        try (InputStream in = new FileInputStream(file(c, addr))) {
            ByteArrayOutputStream all = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            for (int n; (n = in.read(buf)) > 0; ) all.write(buf, 0, n);
            byte[] data = all.toByteArray();
            int iv = data.length == 0 ? 0 : data[0];
            if (iv < 12 || iv > 16 || data.length < 1 + iv + 16) throw new IOException("damaged");
            Cipher cipher = Cipher.getInstance(CIPHER);
            cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, data, 1, iv));
            return items(new JSONArray(new String(cipher.doFinal(data, 1 + iv, data.length - 1 - iv), StandardCharsets.UTF_8)));
        } catch (Exception e) {
            Log.w(TAG, "The kept history can't be read: " + e);
            forget(c, addr);
            return new ArrayList<>();
        }
    }

    static synchronized void forget(Context c, String addr) {
        //noinspection ResultOfMethodCallIgnored
        if (addr != null) file(c, addr).delete();
    }

    private static SecretKey key() throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey) store.getKey(KEY, null);
        if (key != null) return key;
        KeyGenerator maker = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        maker.init(new KeyGenParameterSpec.Builder(KEY, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build());
        return maker.generateKey();
    }
}
