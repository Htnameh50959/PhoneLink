package com.notifybridge;

import android.content.Context;
import android.util.Base64;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The phone's data API (PhoneApi) over Bluetooth, for when the computer and the
 * phone share no network (desktop/fastlink.py, PhoneClient's tunnel).
 *
 * Only small requests: folder lists, thumbnails and previews, status, calendar,
 * new folder / rename / delete. File contents (files/get, media/file, files/put,
 * media/upload) are refused here: they go over Wi-Fi Direct, so a big file
 * can't hold up the touchpad and calls that share the link.
 *
 *   computer -> phone  {"type": "phone_api_call", "id": 3, "method": "GET",
 *                       "route": "files/list", "query": {"key": "…", "path": ""}, "body": "<b64>"}
 *   phone -> computer  {"type": "phone_api_reply", "id": 3, "seq": 0, "last": true,
 *                       "data": "<b64 of the raw HTTP response>"}
 *
 * The same key check as over HTTP applies (PhoneApi.handle). Work runs on two
 * threads, never on the Bluetooth reader.
 */
final class PhoneApiTunnel {

    private static final int CHUNK = 36 * 1024;          // raw bytes per Bluetooth line (48 KB as Base64)
    private static final int MAX_REPLY = 4 * 1024 * 1024;
    private static final int MAX_BODY = 1024 * 1024;
    private static final ExecutorService WORK = Executors.newFixedThreadPool(2);

    static boolean contentRoute(String route) {
        return route.equals("files/get") || route.equals("media/file")
                || route.equals("files/put") || route.equals("media/upload");
    }

    static void handle(Context ctx, JSONObject msg) {
        Context app = ctx.getApplicationContext();
        WORK.execute(() -> run(app, msg));
    }

    private static void run(Context ctx, JSONObject msg) {
        int id = msg.optInt("id");
        String method = msg.optString("method", "GET");
        String route = msg.optString("route", "");
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try {
            if (contentRoute(route) || route.contains("..")) {
                PhoneApi.json(out, 400, PhoneApi.msg("Files move over Wi-Fi or Wi-Fi Direct, not Bluetooth"));
            } else {
                Map<String, String> q = new HashMap<>();
                JSONObject query = msg.optJSONObject("query");
                if (query != null) {
                    for (Iterator<String> it = query.keys(); it.hasNext(); ) {
                        String k = it.next();
                        q.put(k, query.optString(k));
                    }
                }
                byte[] body = new byte[0];
                String b64 = msg.optString("body", "");
                if (!b64.isEmpty()) body = Base64.decode(b64, Base64.NO_WRAP);
                if (body.length > MAX_BODY) {
                    PhoneApi.json(out, 400, PhoneApi.msg("Request too large for Bluetooth"));
                } else {
                    new PhoneApi(ctx).handle(method, FileTransfer.API + "/phone/" + route, q,
                            new ByteArrayInputStream(body), out, body.length);
                }
            }
        } catch (IOException | RuntimeException e) {
            out.reset();
            try {
                PhoneApi.json(out, 500, PhoneApi.msg("Phone error: " + e.getMessage()));
            } catch (IOException ignored) {
            }
        }
        byte[] data = out.toByteArray();
        if (data.length > MAX_REPLY) {
            out.reset();
            try {
                PhoneApi.json(out, 413, PhoneApi.msg("Too large for Bluetooth"));
            } catch (IOException ignored) {
            }
            data = out.toByteArray();
        }
        BluetoothSender bt = BluetoothSender.get(ctx);
        int seq = 0;
        for (int at = 0; at < data.length || seq == 0; at += CHUNK, seq++) {
            int n = Math.min(CHUNK, data.length - at);
            JSONObject reply = new JSONObject();
            try {
                reply.put("type", "phone_api_reply");
                reply.put("id", id);
                reply.put("seq", seq);
                reply.put("last", at + n >= data.length);
                reply.put("data", Base64.encodeToString(data, at, Math.max(n, 0), Base64.NO_WRAP));
            } catch (JSONException e) {
                return;
            }
            if (!bt.sendLive(reply)) return;     // the computer gives up on its own
            if (n <= 0) break;
        }
    }

    private PhoneApiTunnel() {
    }
}
