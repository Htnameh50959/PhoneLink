package com.notifybridge;

import java.io.Closeable;
import java.io.IOException;

/** An encrypted connection to the computer without Bluetooth: through the relay, or on the same Wi-Fi. */
interface RemoteLine extends Closeable {
    void send(byte[] data, int length) throws IOException;
    /** The next message, or null when the other side closed. */
    byte[] receive() throws IOException;
    @Override void close();
}
