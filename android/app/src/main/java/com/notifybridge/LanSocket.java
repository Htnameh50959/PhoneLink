package com.notifybridge;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.Arrays;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * One encrypted connection to the computer over the same Wi-Fi: the phone's side of
 * desktop/wifi_link.py, which describes the frames. Plain Java, for the tests.
 */
final class LanSocket implements Closeable {

    static final byte LAST = 0, MORE = 1;
    static final int MAX_FRAME = 1 << 20, MAX_MESSAGE = 4 << 20;
    private static final int MAX_HELLO = 2048, HANDSHAKE_MS = 10_000;

    private final Socket socket;
    private final DataInputStream in;
    private final OutputStream out;
    private final RelayCrypto.Box box;
    /** The six digits, when this is a pairing. */
    final String number;

    /** Prove the key both ways over a connected socket, and say what it is for. */
    LanSocket(Socket connected, byte[] key, RelayCrypto.Purpose purpose, String opening) throws IOException {
        socket = connected;
        try {
            socket.setSoTimeout(HANDSHAKE_MS);
            socket.setTcpNoDelay(true);
            in = new DataInputStream(new BufferedInputStream(socket.getInputStream(), 64 * 1024));
            out = socket.getOutputStream();
            RelayCrypto.Handshake shake = new RelayCrypto.Handshake(key, purpose);
            write(("{\"v\":1,\"kid\":\"" + shake.kid + "\",\"nonce\":\"" + shake.nonce + "\",\"pub\":\"" + shake.pub
                    + "\"}").getBytes(StandardCharsets.UTF_8));
            byte[] reply = read(MAX_HELLO);
            if (reply == null) throw new IOException("The computer refused this phone's key");
            String answer = new String(reply, StandardCharsets.UTF_8);
            RelayCrypto.Box b = shake.finish(field(answer, "nonce"), field(answer, "pub"), field(answer, "mac"));
            write(("{\"mac\":\"" + shake.proof() + "\""
                    + (purpose == RelayCrypto.Purpose.PAIR ? ",\"reveal\":\"" + shake.reveal() + "\"" : "")
                    + "}").getBytes(StandardCharsets.UTF_8));
            box = b;
            number = shake.number();
            byte[] first = opening.getBytes(StandardCharsets.UTF_8);
            send(first, first.length);
            socket.setSoTimeout(100_000);     // an upload can wait a minute for its answer
        } catch (GeneralSecurityException e) {
            close();
            throw new IOException("Couldn't verify the computer", e);
        } catch (IOException | RuntimeException e) {
            close();
            throw e;
        }
    }

    /** A value of the computer's answer: only base64 or hex, so no need for a whole JSON reader. */
    static String field(String json, String name) throws GeneralSecurityException {
        Matcher m = Pattern.compile("\"" + name
                + "\"\\s*:\\s*\"((?:[A-Za-z0-9+/=]|\\\\/|\\\\u00[0-7][0-9A-Fa-f])*)\"").matcher(json);
        if (!m.find()) throw new GeneralSecurityException("bad handshake");
        StringBuilder text = new StringBuilder();
        String raw = m.group(1);
        for (int i = 0; i < raw.length(); i++) {
            char c = raw.charAt(i);
            if (c != '\\') {
                text.append(c);
            } else if (raw.charAt(++i) == '/') {
                text.append('/');
            } else {
                text.append((char) Integer.parseInt(raw.substring(i + 1, i + 5), 16));
                i += 4;
            }
        }
        return text.toString();
    }

    void timeout(int ms) throws IOException { socket.setSoTimeout(ms); }

    /** One encrypted frame, up to MAX_FRAME. */
    synchronized void send(byte[] data, int length) throws IOException {
        if (length > MAX_FRAME) throw new IOException("Too much for one frame");
        write(box.seal(data, length));
    }

    /** The next frame, or null when the other side closed. */
    byte[] receive() throws IOException {
        byte[] data = read(MAX_FRAME + 16);
        return data == null ? null : box.open(data);
    }

    /** A message of the control connection, in as many frames as it needs. */
    synchronized void sendMessage(byte[] data) throws IOException {
        if (data.length > MAX_MESSAGE) throw new IOException("The message is too long");
        int step = MAX_FRAME - 1, at = 0;
        do {
            int n = Math.min(step, data.length - at);
            byte[] frame = new byte[n + 1];
            frame[0] = at + n < data.length ? MORE : LAST;
            System.arraycopy(data, at, frame, 1, n);
            send(frame, frame.length);
            at += n;
        } while (at < data.length);
    }

    byte[] receiveMessage() throws IOException {
        ByteArrayOutputStream whole = null;
        while (true) {
            byte[] f = receive();
            if (f == null) {
                if (whole != null) throw new IOException("The connection was cut");
                return null;
            }
            int size = f.length - 1 + (whole == null ? 0 : whole.size());
            if (f.length == 0 || (f[0] != LAST && f[0] != MORE) || size > MAX_MESSAGE) {
                throw new IOException("A message of the wrong kind or size");
            }
            if (f[0] == LAST && whole == null) return Arrays.copyOfRange(f, 1, f.length);
            if (whole == null) whole = new ByteArrayOutputStream();
            whole.write(f, 1, f.length - 1);
            if (f[0] == LAST) return whole.toByteArray();
        }
    }

    private void write(byte[] data) throws IOException {
        byte[] f = new byte[data.length + 4];
        for (int i = 0; i < 4; i++) f[i] = (byte) (data.length >> (24 - 8 * i));
        System.arraycopy(data, 0, f, 4, data.length);
        out.write(f);
        out.flush();
    }

    private byte[] read(int most) throws IOException {
        int first = in.read();
        if (first < 0) return null;
        int size = first << 24 | in.readUnsignedByte() << 16 | in.readUnsignedShort();
        if (size <= 0 || size > most) throw new IOException("A frame of the wrong size");
        byte[] data = new byte[size];
        in.readFully(data);
        return data;
    }

    @Override
    public void close() {
        try {
            socket.close();
        } catch (IOException ignored) {
        }
    }
}
