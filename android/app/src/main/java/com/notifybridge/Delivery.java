package com.notifybridge;

/** When the phone stays reachable, and which notifications wait (no Android in here: see desktop/tests). */
final class Delivery {
    private Delivery() {}

    /**
     * Keep the background service, also while the computer is away: without it Android may
     * stop PhoneLink, and nothing arrives until the app is opened again.
     */
    static boolean stayAlive(boolean hasComputer, boolean anythingToSync, boolean disconnectedByUser) {
        return hasComputer && anythingToSync && !disconnectedByUser;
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
