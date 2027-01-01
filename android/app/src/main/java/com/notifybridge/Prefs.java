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

    /** Wait until what was changed is stored. */
    static void flush(Context c) { sp(c).edit().commit(); }

    static String deviceAddress(Context c) { return sp(c).getString("addr", null); }
    /** What the chosen computer is called here: the name given on this phone, else its own. */
    static String deviceName(Context c) {
        String nickname = nickname(c, deviceAddress(c));
        return nickname.isEmpty() ? ownName(c) : nickname;
    }
    /** The name the computer gave itself. */
    static String ownName(Context c) { return sp(c).getString("name", "computer"); }

    // Names given on this phone, by address. Apart from "computers", so choosing or
    // scanning a computer again doesn't lose them.
    private static JSONObject nicknames(Context c) {
        try {
            return new JSONObject(sp(c).getString("nicknames", "{}"));
        } catch (JSONException damaged) {
            return new JSONObject();
        }
    }
    private static String nickname(Context c, String addr) {
        return addr == null ? "" : nicknames(c).optString(addr.toUpperCase(Locale.US));
    }
    /** Call a computer {@code name} on this phone; empty: its own name again. */
    static void setNickname(Context c, String addr, String name) {
        if (addr == null) return;
        JSONObject all = nicknames(c);
        String clean = Rules.deviceName(name, "");
        try {
            if (clean.isEmpty()) all.remove(addr.toUpperCase(Locale.US)); else all.put(addr.toUpperCase(Locale.US), clean);
        } catch (JSONException ignored) {
        }
        sp(c).edit().putString("nicknames", all.toString()).apply();
    }

    static String model() { return android.os.Build.MANUFACTURER + " " + android.os.Build.MODEL; }
    /** What this phone is called on computers. */
    static String phoneName(Context c) { return Rules.deviceName(sp(c).getString("phone_name", null), model()); }
    static void setPhoneName(Context c, String name) {
        String clean = Rules.deviceName(name, "");
        if (clean.isEmpty() || clean.equals(model())) sp(c).edit().remove("phone_name").apply();
        else sp(c).edit().putString("phone_name", clean).apply();
    }

    /** What the chosen computer said it can do ("" before 1.3, which didn't say). */
    static boolean pcCan(Context c, String capability) {
        return ("," + sp(c).getString("pc_caps", "") + ",").contains("," + capability + ",");
    }
    static void setPcCapabilities(Context c, java.util.List<String> names) {
        sp(c).edit().putString("pc_caps", android.text.TextUtils.join(",", names)).apply();
    }

    /** The network cards that can wake this computer from sleep; empty when none, or it never said. */
    static java.util.List<String> wakeCards(Context c) {
        java.util.List<String> out = new java.util.ArrayList<>();
        for (String mac : sp(c).getString("pc_wake", "").split(",")) if (!mac.isEmpty()) out.add(mac);
        return out;
    }
    static void setWakeCards(Context c, java.util.List<String> macs) {
        sp(c).edit().putString("pc_wake", android.text.TextUtils.join(",", macs)).apply();
    }

    /** Pictures and PDFs this computer sends with "Continue on phone" open by themselves (off unless chosen). */
    static boolean openArrivals(Context c) { return "1".equals(sp(c).getString("open_arrivals", "")); }
    static void setOpenArrivals(Context c, boolean on) {
        sp(c).edit().putString("open_arrivals", on ? "1" : "").apply();
    }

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
    private static final String[] PER_COMPUTER = {"pair_secret", "pair_others", "pc_fp", "pc_ips", "remote_key", "remote_relay",
            "pc_caps", "open_arrivals", "pc_os", "os_pick", "pc_link", "pc_systems", "pc_wake"};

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
            JSONObject o = new JSONObject().put("name", ownName(c)).put("pc_port", sp(c).getInt("pc_port", 0));
            for (String key : PER_COMPUTER) o.put(key, sp(c).getString(key, ""));
            all.put(addr.toUpperCase(Locale.US), o);
        } catch (JSONException ignored) {
        }
    }

    /** Every computer this phone was linked to: address and what it's called here, the chosen one included. */
    static Map<String, String> computers(Context c) {
        Map<String, String> out = ownNames(c);
        for (Map.Entry<String, String> e : out.entrySet()) {
            String nickname = nickname(c, e.getKey());
            if (!nickname.isEmpty()) e.setValue(nickname);
        }
        return out;
    }

    /** The same, by the names they gave themselves. */
    static Map<String, String> ownNames(Context c) {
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
                .remove("pc_ips").remove("pair_secret").remove("pair_others").remove("pc_caps").remove("open_arrivals")
                .remove("pc_os").remove("os_pick").remove("pc_link").remove("pc_systems").apply();
        clearRemote(c);
        setNickname(c, addr, "");
        ClipHistory.forget(c, addr);
    }

    /** Forget one that isn't the chosen one. */
    static void forgetComputer(Context c, String addr) {
        JSONObject all = stored(c);
        all.remove(addr.toUpperCase(Locale.US));
        sp(c).edit().putString("computers", all.toString()).apply();
        setNickname(c, addr, "");
        ClipHistory.forget(c, addr);
    }

    /** Without Bluetooth (RemoteLink): this phone's key, and the relay Worker's address ("": only on the same Wi-Fi). */
    static String remoteKey(Context c) { return sp(c).getString("remote_key", null); }
    static String remoteRelay(Context c) { return sp(c).getString("remote_relay", null); }
    static synchronized void setRemote(Context c, String key, String relay) {
        sp(c).edit().putString("remote_key", key).putString("remote_relay", relay).apply();
    }
    static void clearRemote(Context c) {
        sp(c).edit().remove("remote_key").remove("remote_relay").apply();
    }

    /** The port where the computer answers on the same Wi-Fi without Bluetooth; 0: it doesn't. */
    static int pcLink(Context c) {
        try {
            return Integer.parseInt(sp(c).getString("pc_link", "0"));
        } catch (NumberFormatException e) {
            return 0;
        }
    }
    static void setPcLink(Context c, int port) { sp(c).edit().putString("pc_link", String.valueOf(port)).apply(); }

    /** What the computer runs: what it said last, or what was chosen here. Null: unknown. */
    static ComputerSystem system(Context c) {
        ComputerSystem picked = ComputerSystem.of(sp(c).getString("os_pick", ""));
        return picked != null ? picked : ComputerSystem.of(sp(c).getString("pc_os", ""));
    }
    /** The same, never null. */
    static ComputerSystem systemOrGuess(Context c) {
        ComputerSystem s = system(c);
        return s == null ? ComputerSystem.LINUX : s;
    }
    /** The computer said it. */
    static void setSystem(Context c, ComputerSystem s) { sp(c).edit().putString("pc_os", s.id).remove("os_pick").apply(); }
    /** Chosen here. Every system keeps its own keys; one that connected before comes back with all of its things. */
    static synchronized void pickSystem(Context c, ComputerSystem s) {
        JSONObject all = systems(c);
        for (Iterator<String> i = all.keys(); i.hasNext() && !s.id.equals(sp(c).getString("pc_os", "")); ) {
            String fp = i.next();
            JSONObject o = all.optJSONObject(fp);
            if (o != null && s.id.equals(o.optString("pc_os"))) {
                useSystem(c, fp);
                break;
            }
        }
        if (s.id.equals(sp(c).getString("pc_os", ""))) sp(c).edit().remove("os_pick").apply();
        else sp(c).edit().putString("os_pick", s.id).apply();
    }

    /** What belongs to one of a computer's systems. The plain keys are the one that connected last. */
    private static final String[] PER_SYSTEM = {"pc_ips", "remote_key", "remote_relay", "pc_link", "pc_os", "pc_caps"};

    /**
     * Linux and Windows on one computer share its Bluetooth address, but each is a computer of
     * its own on the network. Puts the current one's things away and takes out the ones of "fp".
     */
    private static synchronized void useSystem(Context c, String fp) {
        String before = pcFingerprint(c);
        if (fp.equals(before)) return;
        try {
            JSONObject all = systems(c);
            if (before != null) {
                JSONObject o = new JSONObject().put("pc_port", pcPort(c));
                for (String key : PER_SYSTEM) o.put(key, sp(c).getString(key, ""));
                all.put(before, o);
            }
            JSONObject known = all.optJSONObject(fp);
            all.remove(fp);
            SharedPreferences.Editor e = sp(c).edit().putString("pc_systems", all.toString()).putString("pc_fp", fp);
            // Not known yet: nothing of the other system applies, but the choice made here does.
            for (String key : PER_SYSTEM) {
                String value = known == null ? "" : known.optString(key);
                if (value.isEmpty() && key.equals("pc_os")) value = sp(c).getString("os_pick", "");
                if (!value.isEmpty()) e.putString(key, value);
                else if (known != null || before != null) e.remove(key);
            }
            e.remove("os_pick");
            if (known != null) e.putInt("pc_port", known.optInt("pc_port", FileTransfer.PORT));
            e.apply();
        } catch (JSONException ignored) {
        }
    }

    private static JSONObject systems(Context c) {
        try {
            return new JSONObject(sp(c).getString("pc_systems", "{}"));
        } catch (JSONException damaged) {
            return new JSONObject();
        }
    }

    /** What it takes to reach a computer without Bluetooth, as it was when asked for. */
    static final class Pc {
        final String fp, key, relay;
        final java.util.List<String> ips;
        final int port, link;

        private Pc(String fp, int port, JSONObject o) {
            this.fp = fp;
            this.port = port;
            key = o.optString("remote_key");
            relay = o.optString("remote_relay");
            ips = split(o.optString("pc_ips"));
            int n = 0;
            try {
                n = Integer.parseInt(o.optString("pc_link", "0"));
            } catch (NumberFormatException ignored) {
            }
            link = n;
        }
    }

    /** The system that connected last; null before there was one. */
    static synchronized Pc pc(Context c) {
        String fp = pcFingerprint(c);
        if (fp == null) return null;
        JSONObject o = new JSONObject();
        try {
            for (String key : PER_SYSTEM) o.put(key, sp(c).getString(key, ""));
        } catch (JSONException ignored) {
        }
        return new Pc(fp, pcPort(c), o);
    }

    /** That one, then the computer's other systems. Trying one changes nothing here: {@link #found} does. */
    static synchronized java.util.List<Pc> pcs(Context c) {
        java.util.List<Pc> out = new java.util.ArrayList<>();
        Pc now = pc(c);
        if (now != null) out.add(now);
        JSONObject all = systems(c);
        for (Iterator<String> i = all.keys(); i.hasNext(); ) {
            String fp = i.next();
            JSONObject o = all.optJSONObject(fp);
            if (o != null) out.add(new Pc(fp, o.optInt("pc_port", FileTransfer.PORT), o));
        }
        return out;
    }

    /**
     * It answered as this system, on Wi-Fi at "link" (0: over the internet). False when another
     * computer was chosen, or another system said hello, since "before" was the one in use.
     */
    static synchronized boolean found(Context c, String before, Pc pc, int link) {
        if (!java.util.Objects.equals(before, pcFingerprint(c))) return false;
        boolean known = false;
        for (Pc p : pcs(c)) known |= p.fp.equals(pc.fp) && p.key.equals(pc.key);
        if (!known) return false;
        useSystem(c, pc.fp);
        if (link > 0) setPcLink(c, link);
        return true;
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
        return split(sp(c).getString("pc_ips", ""));
    }

    private static java.util.List<String> split(String s) {
        java.util.List<String> out = new java.util.ArrayList<>();
        for (String ip : s.split(",")) if (!ip.trim().isEmpty()) out.add(ip.trim());
        return out;
    }

    static synchronized void setComputer(Context c, String fp, int port, java.util.List<String> ips) {
        if (fp == null || fp.isEmpty()) return;
        useSystem(c, fp);
        sp(c).edit().putString("pc_fp", fp).putInt("pc_port", port)
                .putString("pc_ips", android.text.TextUtils.join(",", ips)).apply();
    }

    private static boolean clipboardText(Context c) {
        return sp(c).getBoolean("clipboard_text", sp(c).getBoolean("clipboard", true));
    }
    private static boolean clipboardImage(Context c) {
        return sp(c).getBoolean("clipboard_image", sp(c).getBoolean("clipboard", true));
    }
    // One switch per direction. Until one is touched it follows the old switch for both.
    static boolean sendText(Context c) { return sp(c).getBoolean("clip_text_send", clipboardText(c)); }
    static boolean receiveText(Context c) { return sp(c).getBoolean("clip_text_receive", clipboardText(c)); }
    static boolean sendPictures(Context c) { return sp(c).getBoolean("clip_image_send", clipboardImage(c)); }
    static boolean receivePictures(Context c) { return sp(c).getBoolean("clip_image_receive", clipboardImage(c)); }
    static boolean clipboardOut(Context c) { return sendText(c) || sendPictures(c); }
    static boolean clipboardSync(Context c) { return clipboardOut(c) || receiveText(c) || receivePictures(c); }
    static void setSendText(Context c, boolean on) { sp(c).edit().putBoolean("clip_text_send", on).apply(); }
    static void setReceiveText(Context c, boolean on) { sp(c).edit().putBoolean("clip_text_receive", on).apply(); }
    static void setSendPictures(Context c, boolean on) { sp(c).edit().putBoolean("clip_image_send", on).apply(); }
    static void setReceivePictures(Context c, boolean on) { sp(c).edit().putBoolean("clip_image_receive", on).apply(); }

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

    /** Up to 1.6 the phone could unlock the computer: take away its key, notification and settings, once. */
    static void forgetUnlock(Context c) {
        SharedPreferences old = c.getSharedPreferences("login_unlock", Context.MODE_PRIVATE);
        if (sp(c).getBoolean("unlock_gone", false)) return;
        old.edit().clear().apply();
        android.app.NotificationManager nm = c.getSystemService(android.app.NotificationManager.class);
        if (nm != null) {
            nm.cancel(7401);
            nm.deleteNotificationChannel("login_unlock");
        }
        try {
            java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore");
            keys.load(null);
            keys.deleteEntry("phonelink_login");
        } catch (java.security.GeneralSecurityException | java.io.IOException ignored) {   // there was none
        }
        sp(c).edit().remove("unlock_offer").putBoolean("unlock_gone", true).apply();
    }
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
    static void setPhoneLinks(Context c, boolean on) { sp(c).edit().putBoolean("phone_links", on).apply(); }
    static boolean phoneStatus(Context c) { return sp(c).getBoolean("phone_status", true); }
    static void setPhoneStatus(Context c, boolean on) { sp(c).edit().putBoolean("phone_status", on).apply(); }

    /** Tell me here when the computer's battery is low or full. */
    static boolean batteryAlerts(Context c) { return sp(c).getBoolean("battery_alerts", true); }
    static void setBatteryAlerts(Context c, boolean on) { sp(c).edit().putBoolean("battery_alerts", on).apply(); }

    static boolean lockOnDisconnect(Context c) { return sp(c).getBoolean("lock_on_disconnect", false); }
    static boolean hasLockOnDisconnectSetting(Context c) { return sp(c).contains("lock_on_disconnect"); }
    static void setLockOnDisconnect(Context c, boolean on) { sp(c).edit().putBoolean("lock_on_disconnect", on).apply(); }

    static boolean recentHistory(Context c) { return sp(c).getBoolean("recent_history", true); }

    static void setRecentHistory(Context c, boolean on) { sp(c).edit().putBoolean("recent_history", on).apply(); }

    /** When the newest notification that reached the computer was posted. */
    static long lastDelivered(Context c) { return sp(c).getLong("last_delivered", 0); }
    static void setLastDelivered(Context c, long at) { sp(c).edit().putLong("last_delivered", at).apply(); }

    /** "Disconnect" was tapped (or the computer refused us): stay away until asked. */
    static boolean stayAway(Context c) { return sp(c).getBoolean("stay_away", false); }
    static void setStayAway(Context c, boolean on) { sp(c).edit().putBoolean("stay_away", on).apply(); }

    static boolean backgroundConnection(Context c) {
        return enabled(c) || calls(c) || clipboardSync(c) || sendFiles(c) || receiveFiles(c)
                || screenSharing(c) || controlWanted(c) || phoneRing(c) || phoneMedia(c)
                || phoneLinks(c) || phoneStatus(c);
    }
}
