package com.notifybridge;

import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.Set;

/** The other keys of a computer that has more than one system (no Android in here: see desktop/tests). */
final class SpareKeys {
    private static final int MOST = 4;

    private SpareKeys() {}

    /** The spare keys (comma-separated, newest first) once "chosen" takes the place of "before". */
    static String keep(String chosen, String before, String others) {
        Set<String> keys = new LinkedHashSet<>();
        if (before != null) keys.add(before);
        for (String key : others.split(",")) keys.add(key);
        keys.remove("");
        keys.remove(chosen);
        StringBuilder out = new StringBuilder();
        int n = 0;
        for (String key : keys) {
            if (n++ == MOST) break;
            if (out.length() > 0) out.append(',');
            out.append(key);
        }
        return out.toString();
    }

    static String next(String others, Collection<String> tried) {
        for (String key : others.split(",")) if (!key.isEmpty() && !tried.contains(key)) return key;
        return null;
    }
}
