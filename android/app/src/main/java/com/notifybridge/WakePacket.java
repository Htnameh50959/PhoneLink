package com.notifybridge;

/** What wakes a sleeping computer's network card: six times FF, then the card's own address sixteen times. */
final class WakePacket {

    private WakePacket() {}

    /** Null when that isn't a card's address. */
    static byte[] of(String mac) {
        if (mac == null || !mac.matches("[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}")) return null;
        byte[] out = new byte[6 + 16 * 6];
        for (int i = 0; i < 6; i++) out[i] = (byte) 0xFF;
        String[] parts = mac.split(":");
        for (int i = 0; i < 16 * 6; i++) out[6 + i] = (byte) Integer.parseInt(parts[i % 6], 16);
        return out;
    }
}
