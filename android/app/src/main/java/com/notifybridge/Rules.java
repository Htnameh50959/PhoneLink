package com.notifybridge;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * What PhoneLink accepts from the outside: links, names, files that may open by
 * themselves, and one-time codes. No Android in here, so desktop/tests/test_phone_rules.py
 * runs it as it is. The computers have the same rules (url_utils.py, arrival.py; Links.cs).
 */
final class Rules {

    private Rules() {
    }

    // ------------------------------------------------------------- links --

    private static final Pattern LINK = Pattern.compile("\\b(?:https?://|www\\.)[^\\s<>\"'`]+", Pattern.CASE_INSENSITIVE);
    private static final String TRAILING = ".,;:!?…";

    /** An http or https link ready to open, or null. No user name in it, no spaces, a real host. */
    static String link(String value) {
        if (value == null) return null;
        String url = value.trim();
        if (url.isEmpty() || url.length() > 8_000) return null;
        for (int i = 0; i < url.length(); i++) {
            char ch = url.charAt(i);
            if (ch < 0x20 || ch == 0x7f || ch == '\\' || Character.isWhitespace(ch) || Character.isSpaceChar(ch)) return null;
        }
        if (!url.contains("://")) url = "https://" + url;
        int slashes = url.indexOf("://");
        String scheme = url.substring(0, slashes).toLowerCase(Locale.ROOT);
        if (!scheme.equals("http") && !scheme.equals("https")) return null;
        int end = slashes + 3;
        while (end < url.length() && "/?#".indexOf(url.charAt(end)) < 0) end++;
        String site = url.substring(slashes + 3, end);
        try {
            // Only the site part: people paste paths with characters URI refuses.
            URI uri = new URI("http://" + java.net.IDN.toASCII(site) + "/");
            if (uri.getHost() == null || uri.getUserInfo() != null || uri.getPort() > 65_535) return null;
        } catch (URISyntaxException | IllegalArgumentException e) {
            return null;
        }
        return scheme + url.substring(slashes);
    }

    /** The first web link in a text, or null. */
    static String firstLink(String text) {
        if (text == null) return null;
        Matcher m = LINK.matcher(text.length() > 20_000 ? text.substring(0, 20_000) : text);
        while (m.find()) {
            String url = link(trimmed(m.group()));
            if (url != null) return url;
        }
        return null;
    }

    /** The link when the text is a web link and nothing else, or null. */
    static String onlyLink(String text) {
        if (text == null) return null;
        String t = text.trim();
        return LINK.matcher(t).matches() ? link(t) : null;
    }

    /** Without the full stop or bracket that belongs to the sentence around it. */
    private static String trimmed(String found) {
        while (!found.isEmpty()) {
            char last = found.charAt(found.length() - 1);
            int pair = ")]}".indexOf(last);
            if (TRAILING.indexOf(last) < 0 && (pair < 0 || count(found, last) <= count(found, "([{".charAt(pair)))) break;
            found = found.substring(0, found.length() - 1);
        }
        return found;
    }

    private static int count(String s, char ch) {
        int n = 0;
        for (int i = 0; i < s.length(); i++) if (s.charAt(i) == ch) n++;
        return n;
    }

    // ------------------------------------------------------------- names --

    /** A device's name: one line, nothing invisible or reversed, at most 60 long. */
    static String deviceName(String value, String fallback) {
        return oneLine(value, fallback, 60);
    }

    static String oneLine(String value, String fallback, int most) {
        if (value == null) return fallback;
        String t = value.replaceAll("[\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u2069\\ufeff]", "")
                .replaceAll("[\\p{Cntrl}\\p{Z}\\s]+", " ").trim();
        if (t.codePointCount(0, t.length()) > most) t = t.substring(0, t.offsetByCodePoints(0, most)).trim();
        return t.isEmpty() ? fallback : t;
    }

    /**
     * A new name for a received file, or null when it can't be one. The file keeps
     * its ending, so it stays the kind of file it is.
     */
    static String fileName(String old, String wanted) {
        String name = wanted == null ? "" : wanted.trim();
        if (name.isEmpty() || name.startsWith(".") || name.endsWith(".") || name.length() > 120) return null;
        for (int i = 0; i < name.length(); i++) {
            char ch = name.charAt(i);
            if (ch < 0x20 || ch == 0x7f || "/\\:*?\"<>|".indexOf(ch) >= 0
                    || (ch >= 0x202a && ch <= 0x202e) || (ch >= 0x2066 && ch <= 0x2069)) return null;
        }
        String ending = ending(old);
        return name.toLowerCase(Locale.ROOT).endsWith(ending) && name.length() > ending.length() ? name : name + ending;
    }

    /** ".jpg", in lower case, or "". */
    private static String ending(String name) {
        int dot = name == null ? -1 : name.lastIndexOf('.');
        return dot <= 0 || name.length() - dot > 12 || name.indexOf(' ', dot) > 0 ? "" : name.substring(dot).toLowerCase(Locale.ROOT);
    }

    // ---------------------------------------------------- open on arrival --

    /** Only a picture or a PDF opens by itself, going by the saved file's name and first bytes. */
    static boolean mayOpen(String name, byte[] head) {
        if (head == null) return false;
        switch (ending(name)) {
            case ".png": return starts(head, 0, 0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n');
            case ".jpg":
            case ".jpeg": return starts(head, 0, 0xff, 0xd8, 0xff);
            case ".gif": return starts(head, 0, 'G', 'I', 'F', '8', '7', 'a') || starts(head, 0, 'G', 'I', 'F', '8', '9', 'a');
            case ".webp": return starts(head, 0, 'R', 'I', 'F', 'F') && starts(head, 8, 'W', 'E', 'B', 'P');
            case ".pdf": return starts(head, 0, '%', 'P', 'D', 'F', '-');
            default: return false;
        }
    }

    /** The type to open it as; never what the sender said. */
    static String openAs(String name) {
        String e = ending(name);
        return ".pdf".equals(e) ? "application/pdf" : ".jpg".equals(e) ? "image/jpeg" : "image/" + e.replace(".", "");
    }

    private static boolean starts(byte[] data, int at, int... want) {
        if (data.length < at + want.length) return false;
        for (int i = 0; i < want.length; i++) if ((data[at + i] & 0xff) != want[i]) return false;
        return true;
    }

    // ---------------------------------------------------- one-time codes --

    private static final Pattern NUMBER = Pattern.compile(
            "(?<![\\w.,/+*#-])(?:[A-Z]-)?([0-9]{3}[ -][0-9]{3}|[0-9]{4,8})(?![\\w/*-])(?![.,][0-9])(?! ?[0-9])");
    private static final Pattern MIXED = Pattern.compile(
            "(?i:\\b(?:code|otp|passcode)\\b(?: is|:| -)*) ?(?=[A-Z0-9]*[0-9])(?=[A-Z0-9]*[A-Z])([A-Z0-9]{5,8})(?![\\w-])");
    private static final String WORDS = "otp|passcode|one[- ]?time|verification|verify|2fa|two[- ]factor|authentication|"
            + "security code|log-?in code|sign-?in code|\\bcode\\b|\\bpin\\b(?! ?code)";
    private static final Pattern LABEL = Pattern.compile(WORDS, Pattern.CASE_INSENSITIVE);
    /** "zip code", "promo code": not what is asked for at a login. */
    private static final Pattern OTHER_CODE = Pattern.compile(
            "\\b(?:zip|postal|post|pin|promo|coupon|discount|voucher|referral|area|country|error|status|source|dress|bar|qr|order|tracking) ?code\\b",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern RIGHT_BEFORE = Pattern.compile("(?:\\bis|\\buse|\\benter|\\bcode|\\botp|\\bpin|:|=)\\s*$", Pattern.CASE_INSENSITIVE);
    private static final Pattern RIGHT_AFTER = Pattern.compile("^\\W{0,4}(?:is (?:your|the)|as your|to (?:verify|log|sign|confirm))", Pattern.CASE_INSENSITIVE);
    /** Amounts, account and order numbers. */
    private static final Pattern NOT_A_CODE = Pattern.compile(
            "(?:[$€£₹¥]|\\b(?:rs|inr|usd|eur|gbp)\\.?|\\b(?:ending|ends)(?: in| with)?|\\b(?:a/c|acct|account|card|order|ref|invoice|flight|room|no|number|call|bus)\\.?(?: no\\.?| number)?(?: is)?:?)\\s*$",
            Pattern.CASE_INSENSITIVE);

    /** The one-time code in a message, without the spaces it is shown with, or null. */
    static String code(String text) {
        if (text == null) return null;
        String t = OTHER_CODE.matcher(text.length() > 2_000 ? text.substring(0, 2_000) : text).replaceAll("~");
        if (!LABEL.matcher(t).find()) return null;
        String best = null;
        int bestScore = 0;
        Matcher m = NUMBER.matcher(t);
        while (m.find()) {
            String before = t.substring(Math.max(0, m.start() - 60), m.start());
            String after = t.substring(m.end(), Math.min(t.length(), m.end() + 60));
            if (NOT_A_CODE.matcher(before).find()) continue;
            String digits = m.group(1).replaceAll("[ -]", "");
            int score;
            if (RIGHT_AFTER.matcher(after).find()) score = 3;
            else if (RIGHT_BEFORE.matcher(before).find()) score = 2;
            else if (LABEL.matcher(before).find() || LABEL.matcher(after.substring(0, Math.min(30, after.length()))).find()) score = 1;
            else continue;
            if (score == 1 && digits.matches("(?:19|20)[0-9]{2}")) continue;   // a year
            if (score > bestScore) {
                bestScore = score;
                best = digits;
            }
        }
        if (best != null) return best;
        m = MIXED.matcher(t);
        return m.find() ? m.group(1) : null;
    }
}
