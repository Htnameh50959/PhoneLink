package com.notifybridge;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.Locale;

import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/**
 * One encrypted connection to the computer (desktop/remote_access.py) through the
 * relay Worker: TLS, then a WebSocket (RFC 6455, only what we need), then our own
 * end-to-end encryption.
 */
final class RelaySocket implements RemoteLine {

    static final int CHUNK = 64 * 1024;
    private static final int MAX_FRAME = (1 << 20) + 64;
    private static final int TEXT = 1, BINARY = 2, CLOSE = 8, PING = 9, PONG = 10;

    private final SSLSocket socket;
    private final DataInputStream in;
    private final OutputStream out;
    private final SecureRandom random = new SecureRandom();
    private RelayCrypto.Box box;

    /** Connect, prove the key both ways, and say what this connection is for. */
    RelaySocket(String host, byte[] key, JSONObject opening) throws IOException {
        socket = (SSLSocket) SSLSocketFactory.getDefault().createSocket();
        try {
            socket.connect(new InetSocketAddress(host, 443), 8000);
            socket.setSoTimeout(15_000);
            socket.setTcpNoDelay(true);
            SSLSocket tls = socket;
            SSLParameters p = tls.getSSLParameters();
            p.setEndpointIdentificationAlgorithm("HTTPS");   // the certificate must be for this host
            p.setServerNames(java.util.Collections.singletonList(new javax.net.ssl.SNIHostName(host)));
            tls.setSSLParameters(p);
            tls.startHandshake();
            in = new DataInputStream(new BufferedInputStream(socket.getInputStream(), CHUNK));
            out = socket.getOutputStream();
            upgrade(host, "/c/" + RelayCrypto.roomId(key));
            byte[] go = read();   // the computer has picked up
            if (go == null || !"go".equals(new String(go, StandardCharsets.UTF_8))) {
                throw new IOException("The computer didn't pick up");
            }

            RelayCrypto.Handshake shake = new RelayCrypto.Handshake(key);
            frame(TEXT, new JSONObject().put("v", 1).put("kid", shake.kid).put("nonce", shake.nonce)
                    .put("pub", shake.pub).toString().getBytes(StandardCharsets.UTF_8));
            byte[] reply = read();
            if (reply == null) throw new IOException("The computer refused this phone's key");
            JSONObject answer = new JSONObject(new String(reply, StandardCharsets.UTF_8));
            RelayCrypto.Box b = shake.finish(answer.getString("nonce"), answer.getString("pub"),
                    answer.getString("mac"));
            frame(TEXT, new JSONObject().put("mac", shake.proof()).toString().getBytes(StandardCharsets.UTF_8));
            box = b;
            byte[] first = opening.toString().getBytes(StandardCharsets.UTF_8);
            send(first, first.length);
            // Control: a pong every 45 s at least. An upload can wait a minute for an answer.
            socket.setSoTimeout(100_000);
        } catch (JSONException | GeneralSecurityException e) {
            close();
            throw new IOException("Couldn't verify the computer", e);
        } catch (IOException | RuntimeException e) {
            close();
            throw e;
        }
    }

    private void upgrade(String host, String path) throws IOException, GeneralSecurityException {
        byte[] raw = new byte[16];
        random.nextBytes(raw);
        String wsKey = Base64.getEncoder().encodeToString(raw);
        out.write(("GET " + path + " HTTP/1.1\r\nHost: " + host + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                + "User-Agent: phonelink\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + wsKey
                + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
        String status = line();
        if (status.startsWith("HTTP/1.1 503")) {
            throw new IOException("The computer is offline or asleep");
        }
        if (!status.startsWith("HTTP/1.1 101")) throw new IOException("The relay answered: " + status);
        String accept = null;
        for (String l = line(); !l.isEmpty(); l = line()) {
            if (l.toLowerCase(Locale.ROOT).startsWith("sec-websocket-accept:")) {
                accept = l.substring(l.indexOf(':') + 1).trim();
            }
        }
        String expected = Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-1").digest(
                (wsKey + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").getBytes(StandardCharsets.US_ASCII)));
        if (!expected.equals(accept)) throw new IOException("Not a WebSocket");
    }

    private String line() throws IOException {
        StringBuilder s = new StringBuilder();
        for (int c = in.read(); c != '\n'; c = in.read()) {
            if (c < 0) throw new EOFException("The relay hung up");
            if (c != '\r') s.append((char) c);
            if (s.length() > 8192) throw new IOException("Header too long");
        }
        return s.toString();
    }

    @Override
    public synchronized void send(byte[] data, int length) throws IOException {
        frame(BINARY, box.seal(data, length));
    }

    /** The next message, or null when the other side closed. */
    @Override
    public byte[] receive() throws IOException {
        byte[] data = read();
        return data == null ? null : box.open(data);
    }

    private synchronized void frame(int opcode, byte[] data) throws IOException {
        int n = data.length, header = n < 126 ? 2 : n < 65536 ? 4 : 10;
        byte[] f = new byte[header + 4 + n];
        f[0] = (byte) (0x80 | opcode);
        if (header == 2) {
            f[1] = (byte) (0x80 | n);
        } else if (header == 4) {
            f[1] = (byte) (0x80 | 126);
            f[2] = (byte) (n >> 8);
            f[3] = (byte) n;
        } else {
            f[1] = (byte) (0x80 | 127);
            for (int i = 0; i < 4; i++) f[6 + i] = (byte) (n >> (24 - 8 * i));
        }
        byte[] mask = new byte[4];
        random.nextBytes(mask);
        System.arraycopy(mask, 0, f, header, 4);
        for (int i = 0; i < n; i++) f[header + 4 + i] = (byte) (data[i] ^ mask[i & 3]);
        out.write(f);
        out.flush();
    }

    private byte[] read() throws IOException {
        byte[] whole = null;
        while (true) {
            int b0 = in.read();
            if (b0 < 0) return null;
            int b1 = in.readUnsignedByte(), opcode = b0 & 15;
            long n = b1 & 127;
            if (n == 126) n = in.readUnsignedShort();
            else if (n == 127) n = in.readLong();
            if ((b1 & 128) != 0 || n < 0 || n > MAX_FRAME) throw new IOException("Bad frame");
            byte[] data = new byte[(int) n];
            in.readFully(data);
            if (opcode == CLOSE) return null;
            if (opcode == PING) {
                frame(PONG, data);
                continue;
            }
            if (opcode == PONG) continue;
            if (whole == null) {
                whole = data;
            } else {
                if (whole.length + data.length > MAX_FRAME) throw new IOException("Message too long");
                byte[] joined = java.util.Arrays.copyOf(whole, whole.length + data.length);
                System.arraycopy(data, 0, joined, whole.length, data.length);
                whole = joined;
            }
            if ((b0 & 128) != 0) return whole;
        }
    }

    @Override
    public void close() {
        try {
            socket.close();
        } catch (IOException ignored) {
        }
    }
}
