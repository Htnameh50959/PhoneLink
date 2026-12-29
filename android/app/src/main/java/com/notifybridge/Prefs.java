package com.notifybridge;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.Iterator;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

final class Prefs {
    private static SharedPreferences sp(Context c) {
        return c.getSharedPreferences("notify_bridge", Context.MODE_PRIVATE);
    }

    static String deviceAddress(Context c) { return sp(c).getString("addr", null); }
    static String deviceName(Context c) { return sp(c).getString("name", "computer"); }

    static void setDevice(Context c, String addr, String name) {
        SharedPreferences.Editor e = sp(c).edit();
        if (addr != null && !addr.equalsIgnoreCase(deviceAddress(c))) {
            // Each computer has its own keys: put the old one's away, take out the new one's.
            JSONObject all = stored(c);
            keepCurrent(c, all);
            JSONObject known = all.optJSONObject(addr.toUpperCase(Locale.US));
            for (String key : PER_COMPUTER) {
                String value = known == null ? "" : known.optString(key);
                if (value.isEmpty()) e.remove(key); else e.putString(key, value);
            }
            int port = known == null ? 0 : known.optInt("pc_port");
            if (port == 0) e.remove("pc_port"); else e.putInt("pc_port", port);
            e.putString("computers", all.toString());
        }
        e.putString("addr", addr).putString("name", name).apply();
    }

    /** What belongs to one computer (and "pc_port", a number). The plain keys are the chosen one's. */
    private static final String[] PER_COMPUTER = {"pair_secret", "pair_others", "pc_fp", "pc_ips", "remote_key", "remote_relay"};

    /** Computers used before, by address. The chosen one is only added when another takes its place. */
    private static JSONObject stored(Context c) {
        try {
            return new JSONObject(sp(c).getString("computers", "{}"));
        } catch (JSONException damaged) {
            return new JSONObject();
        }
    }

    private static void keepCurrent(Context c, JSONObject all) {
        String addr = deviceAddress(c);
        if (addr == null) return;
        try {
            JSONObject o = new JSONObject().put("name", deviceName(c)).put("pc_port", sp(c).getInt("pc_port", 0));
            for (String key : PER_COMPUTER) o.put(key, sp(c).getString(key, ""));
            all.put(addr.toUpperCase(Locale.US), o);
        } catch (JSONException ignored) {
        }
    }

    /** Every computer this phone was linked to: address and name, the chosen one included. */
    static Map<String, String> computers(Context c) {
        JSONObject all = stored(c);
        keepCurrent(c, all);
        Map<String, String> out = new TreeMap<>();
        for (Iterator<String> i = all.keys(); i.hasNext(); ) {
            String addr = i.next();
            JSONObject o = all.optJSONObject(addr);
            if (o != null) out.put(addr, o.optString("name", addr));
        }
        return out;
    }

    /** Forget the chosen computer; the others stay. */
    static void clearDevice(Context c) {
        JSONObject all = stored(c);
        String addr = deviceAddress(c);
        if (addr != null) all.remove(addr.toUpperCase(Locale.US));
        sp(c).edit().putString("computers", all.toString()).remove("addr").remove("name").remove("pc_fp").remove("pc_port")
                .remove("pc_ips").remove("pair_secret").remove("pair_others").apply();
        clearRemote(c);
    }

    /** Forget one that isn't the chosen one. */
    static void forgetComputer(Context c, String addr) {
        JSONObject all = stored(c);
        all.remove(addr.toUpperCase(Locale.US));
        sp(c).edit().putString("computers", all.toString()).apply();
    }

    /** Internet access (RemoteLink): this phone's key, and the relay Worker's address. */
    static String remoteKey(Context c) { return sp(c).getString("remote_key", null); }
    static String remoteRelay(Context c) { return sp(c).getString("remote_relay", null); }
    static void setRemote(Context c, String key, String relay) {
        sp(c).edit().putString("remote_key", key).putString("remote_relay", relay).apply();
    }
    static void clearRemote(Context c) {
        sp(c).edit().remove("remote_key").remove("remote_relay").apply();
    }

    /** The session key from the computer's QR code (null when paired by address only). */
    static String pairingSecret(Context c) { return sp(c).getString("pair_secret", null); }
    static void setPairingSecret(Context c, String secret) {
        sp(c).edit().putString("pair_others", SpareKeys.keep(secret, pairingSecret(c), sp(c).getString("pair_others", "")))
                .putString("pair_secret", secret).apply();
    }
    static void clearPairingSecret(Context c) { sp(c).edit().remove("pair_secret").remove("pair_others").apply(); }

    /**
     * Linux and Windows on one computer have one Bluetooth address but a key each.
     * Take the next key that isn't in "tried"; false when there is none.
     */
    static boolean nextPairingSecret(Context c, java.util.Set<String> tried) {
        String next = SpareKeys.next(sp(c).getString("pair_others", ""), tried);
        if (next == null) return false;
        setPairingSecret(c, next);
        return true;
    }

    static boolean enabled(Context c) { return sp(c).getBoolean("enabled", true); }

    /** "Control from computer" was turned on (and not turned off from PhoneLink since). */
    static boolean controlWanted(Context c) { return sp(c).getBoolean("control_wanted", false); }
    static void setControlWanted(Context c, boolean on) { sp(c).edit().putBoolean("control_wanted", on).apply(); }
    static void setEnabled(Context c, boolean on) { sp(c).edit().putBoolean("enabled", on).apply(); }

    /** This phone's transfer identity (a random string, made once). */
    static String fingerprint(Context c) {
        String fp = sp(c).getString("fp", null);
        if (fp == null) {
            fp = FileTransfer.randomHex(32);
            sp(c).edit().putString("fp", fp).apply();
        }
        return fp;
    }

    /** The paired computer's transfer identity and addresses (from its Bluetooth hello). */
    static String pcFingerprint(Context c) { return sp(c).getString("pc_fp", null); }
    static int pcPort(Context c) { return sp(c).getInt("pc_port", FileTransfer.PORT); }

    static java.util.List<String> pcIps(Context c) {
        String s = sp(c).getString("pc_ips", "");
        java.util.List<String> out = new java.util.ArrayList<>();
        for (String ip : s.split(",")) if (!ip.trim().isEmpty()) out.add(ip.trim());
        return out;
    }

    static void setComputer(Context c, String fp, int port, java.util.List<String> ips) {
        if (fp == null || fp.isEmpty()) return;
        sp(c).edit().putString("pc_fp", fp).putInt("pc_port", port)
                .putString("pc_ips", android.text.TextUtils.join(",", ips)).apply();
    }

    static boolean clipboardText(Context c) {
        return sp(c).getBoolean("clipboard_text", sp(c).getBoolean("clipboard", true));
    }
    static boolean clipboardImage(Context c) {
        return sp(c).getBoolean("clipboard_image", sp(c).getBoolean("clipboard", true));
    }
    static boolean clipboardSync(Context c) { return clipboardText(c) || clipboardImage(c); }
    static void setClipboardText(Context c, boolean on) { sp(c).edit().putBoolean("clipboard_text", on).apply(); }
    static void setClipboardImage(Context c, boolean on) { sp(c).edit().putBoolean("clipboard_image", on).apply(); }

    static boolean sendFiles(Context c) {
        return sp(c).getBoolean("send_files", sp(c).getBoolean("file_transfers", true));
    }
    static boolean receiveFiles(Context c) {
        return sp(c).getBoolean("receive_files", sp(c).getBoolean("file_transfers", true));
    }
    static boolean fileTransfers(Context c) { return sendFiles(c) || receiveFiles(c); }
    static void setSendFiles(Context c, boolean on) { sp(c).edit().putBoolean("send_files", on).apply(); }
    static void setReceiveFiles(Context c, boolean on) { sp(c).edit().putBoolean("receive_files", on).apply(); }

    private static boolean remoteFeature(Context c, String key) {
        return sp(c).getBoolean(key, sp(c).getBoolean("remote_control", true));
    }
    static boolean remoteTouchpad(Context c) { return remoteFeature(c, "remote_touchpad"); }
    static boolean remoteKeyboard(Context c) { return remoteFeature(c, "remote_keyboard"); }
    static boolean remoteScreen(Context c) { return remoteFeature(c, "remote_screen"); }
    static boolean remoteMedia(Context c) { return remoteFeature(c, "remote_media"); }
    static boolean remoteSlides(Context c) { return remoteFeature(c, "remote_slides"); }
    static boolean remotePower(Context c) { return remoteFeature(c, "remote_power"); }
    static boolean remoteCommands(Context c) { return remoteFeature(c, "remote_commands"); }
    static boolean remoteControl(Context c) {
        return remoteTouchpad(c) || remoteKeyboard(c) || remoteScreen(c) || remoteMedia(c)
                || remoteSlides(c) || remotePower(c) || remoteCommands(c) || remoteURL(c);
    }
    static void setRemoteTouchpad(Context c, boolean on) { sp(c).edit().putBoolean("remote_touchpad", on).apply(); }
    static void setRemoteKeyboard(Context c, boolean on) { sp(c).edit().putBoolean("remote_keyboard", on).apply(); }
    static void setRemoteScreen(Context c, boolean on) { sp(c).edit().putBoolean("remote_screen", on).apply(); }
    static void setRemoteMedia(Context c, boolean on) { sp(c).edit().putBoolean("remote_media", on).apply(); }
    static void setRemoteSlides(Context c, boolean on) { sp(c).edit().putBoolean("remote_slides", on).apply(); }
    static void setRemotePower(Context c, boolean on) { sp(c).edit().putBoolean("remote_power", on).apply(); }
    static void setRemoteCommands(Context c, boolean on) { sp(c).edit().putBoolean("remote_commands", on).apply(); }
    static boolean remoteBluetooth(Context c) { return remoteFeature(c, "remote_bluetooth"); }
    static void setRemoteBluetooth(Context c, boolean on) { sp(c).edit().putBoolean("remote_bluetooth", on).apply(); }
    static boolean remoteURL(Context c) { return remoteFeature(c, "remote_url"); }
    /** Remote control keeps the phone awake on its Screen and Slides tabs. */
    static boolean remoteKeepAwake(Context c) { return sp(c).getBoolean("remote_keep_awake", true); }
    static void setRemoteKeepAwake(Context c, boolean on) { sp(c).edit().putBoolean("remote_keep_awake", on).apply(); }
    /** "Unlock" notification when the computer locks or waits at its login screen. */
    static boolean unlockOffer(Context c) { return sp(c).getBoolean("unlock_offer", true); }
    static void setUnlockOffer(Context c, boolean on) { sp(c).edit().putBoolean("unlock_offer", on).apply(); }
    static void setRemoteURL(Context c, boolean on) { sp(c).edit().putBoolean("remote_url", on).apply(); }

    static boolean screenSharing(Context c) { return sp(c).getBoolean("screen_sharing", true); }
    static void setScreenSharing(Context c, boolean on) { sp(c).edit().putBoolean("screen_sharing", on).apply(); }

    static boolean calls(Context c) { return sp(c).getBoolean("calls", true); }
    static void setCalls(Context c, boolean on) { sp(c).edit().putBoolean("calls", on).apply(); }

    static boolean includeOngoing(Context c) { return sp(c).getBoolean("ongoing", false); }
    static void setIncludeOngoing(Context c, boolean on) { sp(c).edit().putBoolean("ongoing", on).apply(); }

    static boolean notificationOpen(Context c) { return sp(c).getBoolean("notification_open", true); }
    static void setNotificationOpen(Context c, boolean on) {
        sp(c).edit().putBoolean("notification_open", on).apply();
    }
    static boolean notificationDismiss(Context c) { return sp(c).getBoolean("notification_dismiss", true); }
    static void setNotificationDismiss(Context c, boolean on) {
        sp(c).edit().putBoolean("notification_dismiss", on).apply();
    }
    static boolean notificationReply(Context c) { return sp(c).getBoolean("notification_reply", true); }
    static void setNotificationReply(Context c, boolean on) {
        sp(c).edit().putBoolean("notification_reply", on).apply();
    }
    static boolean notificationLinks(Context c) { return sp(c).getBoolean("notification_links", true); }
    static void setNotificationLinks(Context c, boolean on) {
        sp(c).edit().putBoolean("notification_links", on).apply();
    }
    static boolean shareVerificationCodes(Context c) { return sp(c).getBoolean("share_codes", true); }
    static void setShareVerificationCodes(Context c, boolean on) {
        sp(c).edit().putBoolean("share_codes", on).apply();
    }

    static boolean phoneRing(Context c) { return sp(c).getBoolean("phone_ring", true); }
    static void setPhoneRing(Context c, boolean on) { sp(c).edit().putBoolean("phone_ring", on).apply(); }
    static boolean phoneMedia(Context c) { return sp(c).getBoolean("phone_media", true); }
    static void setPhoneMedia(Context c, boolean on) { sp(c).edit().putBoolean("phone_media", on).apply(); }
    static boolean phoneLinks(Context c) { return sp(c).getBoolean("phone_links", true); }
    static void setPhoneLinks(Context c, boolean on) { sp(c).edit().putBoolean("phone_links", on).apply(); }static boolean phoneStatus(Context c) { return sp(c).getBoolean("phone_status", true); }
    static void setPhoneStatus(Context c, boolean on) { sp(c).edit().putBoolean("phone_status", on).apply(); }

    static boolean lockOnDisconnect(Context c) { return sp(c).getBoolean("lock_on_disconnect", false); }
    static boolean hasLockOnDisconnectSetting(Context c) { return sp(c).contains("lock_on_disconnect"); }
    static void setLockOnDisconnect(Context c, boolean on) { sp(c).edit().putBoolean("lock_on_disconnect", on).apply(); }

    static boolean recentHistory(Context c) { return sp(c).getBoolean("recent_history", true); }

    static void setRecentHistory(Context c, boolean on) { sp(c).edit().putBoolean("recent_history", on).apply(); }

    /** When the newest notification that reached the computer was posted. */
    static long lastDelivered(Context c) { return sp(c).getLong("last_delivered", 0); }
    static void setLastDelivered(Context c, long at) { sp(c).edit().putLong("last_delivered", at).apply(); }

    static boolean backgroundConnection(Context c) {
        return enabled(c) || calls(c) || clipboardSync(c) || sendFiles(c) || receiveFiles(c)
                || screenSharing(c) || controlWanted(c) || phoneRing(c) || phoneMedia(c)
                || phoneLinks(c) || phoneStatus(c);
    }
}
