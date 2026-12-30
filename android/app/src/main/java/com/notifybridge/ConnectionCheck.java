package com.notifybridge;

/** Why the computer can't be reached over Bluetooth, and what helps (no Android in here: see desktop/tests). */
final class ConnectionCheck {
    enum Verdict { NO_COMPUTER, NO_PERMISSION, BLUETOOTH_OFF, NOT_PAIRED, WRONG_KEY, AWAY, NOT_RUNNING, OLD_PAIRING }

    private ConnectionCheck() {}

    /** What can be told without trying; null: try to connect. */
    static Verdict before(boolean chosen, boolean permission, boolean on, boolean paired) {
        if (!chosen) return Verdict.NO_COMPUTER;
        if (!permission) return Verdict.NO_PERMISSION;
        if (!on) return Verdict.BLUETOOTH_OFF;
        return paired ? null : Verdict.NOT_PAIRED;
    }

    /** The computer answered, and doesn't know this phone's key (or has another one). */
    static boolean wrongKey(String error) {
        return error != null && (error.startsWith("wrong session key") || error.contains("prove the session key")
                || error.contains("didn't accept the key"));
    }

    /**
     * Connecting failed.
     * reached: the radios did connect, so the computer is on and near. Asking which services it has works
     * without the pairing, so one that lists PhoneLink and still won't connect no longer has our pairing.
     */
    static Verdict after(String error, boolean reached, boolean listsPhoneLink) {
        if (wrongKey(error)) return Verdict.WRONG_KEY;
        if (!reached) return Verdict.AWAY;
        return listsPhoneLink ? Verdict.OLD_PAIRING : Verdict.NOT_RUNNING;
    }

    static String title(Verdict v) {
        switch (v) {
            case NO_COMPUTER: return "No computer chosen";
            case NO_PERMISSION: return "Bluetooth isn't allowed";
            case BLUETOOTH_OFF: return "Bluetooth is off";
            case NOT_PAIRED: return "Not paired";
            case WRONG_KEY: return "Scan the QR code again";
            case AWAY: return "The computer doesn't answer";
            case NOT_RUNNING: return "PhoneLink isn't running there";
            default: return "The pairing no longer matches";
        }
    }

    static String text(Verdict v, String name) {
        switch (v) {
            case NO_COMPUTER: return "Choose the computer to connect to.";
            case NO_PERMISSION: return "PhoneLink needs the Nearby devices permission to reach " + name + ".";
            case BLUETOOTH_OFF: return "Turn on Bluetooth on this phone.";
            case NOT_PAIRED: return name + " isn't paired with this phone in Bluetooth.";
            case WRONG_KEY: return name + " answered, but it has a different key. With two systems on one computer, "
                    + "each has its own.\n\nOn the computer open PhoneLink, show the QR code, and scan it here.";
            case AWAY: return name + " is off, asleep or too far away, or its Bluetooth is off.\n\n"
                    + "Wake it, check that Bluetooth is on there, and try again.";
            case NOT_RUNNING: return name + " is on, but PhoneLink isn't answering there.\n\n"
                    + "Open PhoneLink on the computer and try again. With two systems on one computer, check which one is running.";
            default: return name + " is on and PhoneLink is running, but it refuses the Bluetooth connection.\n\n"
                    + "1. On the computer, open Bluetooth settings and remove this phone.\n"
                    + "2. Tap Pair again here and accept on both.";
        }
    }

    static String button(Verdict v) {
        switch (v) {
            case NO_COMPUTER: return "Choose";
            case NO_PERMISSION: return "Allow";
            case BLUETOOTH_OFF: return "Turn on";
            case NOT_PAIRED: return "Pair";
            case WRONG_KEY: return "Scan QR code";
            case OLD_PAIRING: return "Pair again";
            default: return "Try again";
        }
    }
}
