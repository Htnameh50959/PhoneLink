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
    static void setEnabled(Context c, boolean on) { sp(c).edit().putBoolean("enabled", on).apply(); }

    static boolean includeOngoing(Context c) { return sp(c).getBoolean("ongoing", false); }
    static void setIncludeOngoing(Context c, boolean on) { sp(c).edit().putBoolean("ongoing", on).apply(); }
}
