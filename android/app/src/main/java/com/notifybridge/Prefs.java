package com.notifybridge;

import android.content.Context;
import android.content.SharedPreferences;

final class Prefs {
    private static SharedPreferences sp(Context c) {
        return c.getSharedPreferences("notify_bridge", Context.MODE_PRIVATE);
    }

    static String deviceAddress(Context c) { return sp(c).getString("addr", null); }
    static String deviceName(Context c) { return sp(c).getString("name", "computer"); }

    static void setDevice(Context c, String addr, String name) {
        sp(c).edit().putString("addr", addr).putString("name", name).apply();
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

    static boolean clipboardSync(Context c) { return sp(c).getBoolean("clipboard", true); }
    static void setClipboardSync(Context c, boolean on) { sp(c).edit().putBoolean("clipboard", on).apply(); }

    static boolean calls(Context c) { return sp(c).getBoolean("calls", true); }
    static void setCalls(Context c, boolean on) { sp(c).edit().putBoolean("calls", on).apply(); }

    static boolean includeOngoing(Context c) { return sp(c).getBoolean("ongoing", false); }
    static void setIncludeOngoing(Context c, boolean on) { sp(c).edit().putBoolean("ongoing", on).apply(); }
}
