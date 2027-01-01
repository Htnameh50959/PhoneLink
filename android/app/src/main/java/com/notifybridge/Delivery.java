package com.notifybridge;

/** When the phone stays reachable, and which notifications wait (no Android in here: see desktop/tests). */
final class Delivery {
    private Delivery() {}

    /**
     * Keep the background service: while connected or trying, not while resting (Presence).
     */
    static boolean stayAlive(boolean hasComputer, boolean anythingToSync, boolean disconnectedByUser, boolean resting) {
        return hasComputer && anythingToSync && !disconnectedByUser && !resting;
    }

    /** Nobody here for a while: stop, if the computer calls when it is back. */
    static boolean rest(boolean computerCalls, boolean inUse, long aloneMs) {
        return computerCalls && !inUse && aloneMs >= 90_000;
    }

    /**
     * The Bluetooth link to the computer came up: did the computer call? Our own attempts raise it
     * too, even when PhoneLink isn't running there, and must not wake us or start the next attempt.
     */
    static boolean called(boolean connecting, long sinceAttemptMs) {
        return !connecting && sinceAttemptMs >= 3000;
    }

    /** Close completely: only still in memory, and nobody connected, waited for or using it. */
    static boolean leave(boolean onlyInMemory, boolean waiting, boolean connected, boolean inUse) {
        return onlyInMemory && !waiting && !connected && !inUse;
    }

    /**
     * Another computer than the chosen one called. Like headphones, go to whichever linked one is
     * here, but never away from one that is connected or in use, nor after "Disconnect".
     */
    static boolean switchTo(boolean linked, boolean disconnectedByUser, boolean connected, boolean inUse) {
        return linked && !disconnectedByUser && !connected && !inUse;
    }

    /** Phone notifications don't go over the internet: they wait for Bluetooth or the same Wi-Fi. */
    static boolean waitsForBluetooth(boolean notification, boolean test, boolean internet, boolean bluetooth) {
        return notification && !test && internet && !bluetooth;
    }

    /**
     * May we talk yet? A computer with a key throws away what comes before the key was accepted.
     * One without a key greets us, and one from before that greeting says nothing at all.
     */
    static boolean open(boolean challenged, boolean keyAccepted, boolean greeted, long waitedMs) {
        return keyAccepted || (!challenged && (greeted || waitedMs >= 4000));
    }

    /** Still on the phone and newer than the last one delivered: it came while PhoneLink wasn't running. */
    static boolean missed(long postedAt, long lastDelivered) {
        return lastDelivered > 0 && postedAt > lastDelivered;
    }
}
