package com.notifybridge;

/** The error log's text (no Android in here: see desktop/tests). */
final class LogText {
    static final int MOST = 60_000;

    private LogText() {}

    /**
     * Adds a line. One that repeats a recent entry is counted there instead: the phone tries again every
     * minute, over Bluetooth and the internet in turn, and that must not push a crash out of the log.
     */
    static String add(String log, String time, String what) {
        what = clean(what);
        int end = log.length();
        for (int back = 0; back < 4 && end > 0; back++) {
            int start = log.lastIndexOf("\n\u2022 ", end - 2) + 1;      // an entry may have several lines
            String entry = log.substring(start, end);
            int body = entry.indexOf(" | ");
            if (!entry.startsWith("\u2022 ") || body < 0) break;
            String text = entry.substring(body + 3).trim();
            int times = 1;
            java.util.regex.Matcher m = COUNTED.matcher(text);
            if (m.matches()) {
                text = m.group(1);
                times = Integer.parseInt(m.group(2));
            }
            if (text.equals(what)) {
                return log.substring(0, start) + entry.substring(0, body) + " | " + what
                        + " (×" + (times + 1) + ", last " + time + ")\n" + log.substring(end);
            }
            end = start;
        }
        String all = log + "\u2022 " + time + " | " + what + "\n";
        if (all.length() <= MOST) return all;
        int cut = all.indexOf("\n\u2022 ", all.length() - MOST * 3 / 4);
        return cut < 0 ? all.substring(all.length() - MOST) : all.substring(cut + 1);
    }

    private static final java.util.regex.Pattern COUNTED =
            java.util.regex.Pattern.compile("(?s)(.*) \\(×(\\d+), last ([^)]*)\\)");

    /** No web addresses (the relay's is private) and no whole Bluetooth addresses. */
    static String clean(String text) {
        return text.replaceAll("(?:https?|wss?)://[^\\s'\"]+|[\\w.-]+\\.workers\\.dev", "(link)")
                .replaceAll("((?:resolve host|connect to)\\s*/?['\"]?)(?=[\\w.-]*[A-Za-z])[\\w.-]+", "$1(link)")
                .replaceAll("(?:[0-9A-Fa-f]{2}:){5}([0-9A-Fa-f]{2})", "…$1").trim();
    }

    /** What Android's words mean. */
    static String explain(String error) {
        String e = error == null ? "" : error.toLowerCase(java.util.Locale.ROOT);
        if (e.contains("read failed") || e.contains("socket might closed")) {
            return "The computer didn't open the Bluetooth connection. It may be off or too far away, PhoneLink may not be "
                    + "running there, or the pairing no longer matches: then unpair on both and pair again. "
                    + "\u22ee \u203a Fix connection finds out which.";
        }
        return "";
    }
}
