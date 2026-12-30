package com.notifybridge;

/** When a battery is worth a message: once when it gets low, once when it is full (no Android in here: see desktop/tests). */
final class BatteryRule {
    static final int LOW = 20;
    static final int FULL = 100;

    private boolean saidLow, saidFull;

    /** "low", "full", or null for nothing new. */
    synchronized String next(int percent, boolean charging) {
        if (percent < 0 || percent > 100) return null;
        if (charging || percent > LOW + 5) saidLow = false;
        if (!charging || percent < FULL - 5) saidFull = false;
        if (!charging && percent <= LOW && !saidLow) {
            saidLow = true;
            return "low";
        }
        if (charging && percent >= FULL && !saidFull) {
            saidFull = true;
            return "full";
        }
        return null;
    }
}
