package com.notifybridge;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import java.util.Base64;

import javax.crypto.Cipher;
import javax.crypto.KeyAgreement;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * End-to-end encryption for the internet link and the Wi-Fi link: the phone's
 * half of desktop/relay_crypto.py, which describes the handshake. Whoever
 * carries the bytes can't read or change them. Plain Java, so that the tests can
 * hold it to tests/vectors/.
 */
final class RelayCrypto {

    /** What a handshake is for; one for the internet is worthless on the Wi-Fi link. */
    enum Purpose {
        RELAY("phonelink-relay-v1", "phonelink-relay-id"),
        LAN("phonelink-lan-v1", "phonelink-lan-id"),
        /** The key is the QR code's one-time secret. */
        PAIR("phonelink-pair-v1", "phonelink-pair-id");

        final String label, idName;

        Purpose(String label, String idName) {
            this.label = label;
            this.idName = idName;
        }
    }

    /** How every P-256 key starts in X.509 DER: anything else isn't one. */
    private static final String P256 = "3059301306072a8648ce3d020106082a8648ce3d03010703420004";

    private RelayCrypto() {}

    static String keyId(byte[] key) throws GeneralSecurityException { return keyId(key, Purpose.RELAY); }

    static String keyId(byte[] key, Purpose purpose) throws GeneralSecurityException {
        return hex(hmac(key, purpose.idName.getBytes(StandardCharsets.UTF_8))).substring(0, 32);
    }

    /** Where to call the computer on the relay Worker. */
    static String roomId(byte[] key) throws GeneralSecurityException {
        return hex(hmac(key, "phonelink-room-id".getBytes(StandardCharsets.UTF_8))).substring(0, 32);
    }

    /** One connection's handshake. */
    static final class Handshake {
        final String kid, nonce, pub;
        private final Purpose purpose;
        private final byte[] key, reveal;
        private final KeyPair pair;
        private String proof, number;

        Handshake(byte[] key) throws GeneralSecurityException { this(key, Purpose.RELAY); }

        Handshake(byte[] key, Purpose purpose) throws GeneralSecurityException {
            this(key, purpose, newPair(), random());
        }

        /** With a given throwaway key and nonce: for the tests only. */
        Handshake(byte[] key, Purpose purpose, KeyPair pair, byte[] reveal) throws GeneralSecurityException {
            this.key = key;
            this.purpose = purpose;
            this.pair = pair;
            this.reveal = reveal;
            kid = keyId(key, purpose);
            nonce = Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-256").digest(reveal));
            pub = Base64.getEncoder().encodeToString(pair.getPublic().getEncoded());
        }

        private static KeyPair newPair() throws GeneralSecurityException {
            KeyPairGenerator g = KeyPairGenerator.getInstance("EC");
            g.initialize(new ECGenParameterSpec("secp256r1"));
            return g.generateKeyPair();
        }

        private static byte[] random() {
            byte[] random = new byte[32];
            new SecureRandom().nextBytes(random);
            return random;
        }

        /** Check the computer's proof; then {@link #proof()} is ours to send. */
        Box finish(String pcNonce, String pcPub, String mac) throws GeneralSecurityException {
            byte[] theirs = decode(pcPub);
            if (decode(pcNonce).length != 32 || theirs.length != 91 || !hex(theirs).startsWith(P256)) {
                throw new GeneralSecurityException("bad handshake");
            }
            KeyAgreement agreement = KeyAgreement.getInstance("ECDH");
            agreement.init(pair.getPrivate());
            agreement.doPhase(KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(theirs)), true);
            byte[][] d = derive(purpose, key, agreement.generateSecret(), kid, nonce, pub, pcNonce, pcPub);
            if (!MessageDigest.isEqual(hex(d[2]).getBytes(StandardCharsets.UTF_8),
                    mac.getBytes(StandardCharsets.UTF_8))) {
                throw new GeneralSecurityException("the computer doesn't have the key");
            }
            proof = hex(d[3]);
            if (purpose == Purpose.PAIR) number = RelayCrypto.number(d[4], reveal);
            return new Box(d[0], d[1]);
        }

        /** What the nonce was the hash of: only sent, last, while pairing. */
        String reveal() { return Base64.getEncoder().encodeToString(reveal); }

        /** The six digits both screens show while pairing over Wi-Fi. */
        String number() { return number; }

        String proof() { return proof; }
    }

    /** Only the one correct way to write it: the text itself goes into the transcript. */
    private static byte[] decode(String text) throws GeneralSecurityException {
        try {
            byte[] data = Base64.getDecoder().decode(text);
            if (Base64.getEncoder().encodeToString(data).equals(text)) return data;
        } catch (IllegalArgumentException ignored) {
        }
        throw new GeneralSecurityException("bad base64");
    }

    static String number(byte[] transcript, byte[] reveal) throws GeneralSecurityException {
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        sha.update("phonelink-pair-number".getBytes(StandardCharsets.UTF_8));
        sha.update(transcript);
        long n = java.nio.ByteBuffer.wrap(sha.digest(reveal)).getLong();
        return String.format(java.util.Locale.ROOT, "%06d", Long.remainderUnsigned(n, 1_000_000));
    }

    /** phone→pc key, pc→phone key, pc proof, phone proof, transcript. */
    static byte[][] derive(Purpose purpose, byte[] key, byte[] shared, String kid, String nonce, String pub,
                           String pcNonce, String pcPub) throws GeneralSecurityException {
        byte[] transcript = MessageDigest.getInstance("SHA-256").digest(
                String.join("\n", purpose.label, kid, nonce, pub, pcNonce, pcPub).getBytes(StandardCharsets.UTF_8));
        byte[] secret = Arrays.copyOf(key, key.length + shared.length);
        System.arraycopy(shared, 0, secret, key.length, shared.length);
        byte[] k = hkdf(secret, transcript, purpose.label, 128);
        return new byte[][]{Arrays.copyOfRange(k, 0, 32), Arrays.copyOfRange(k, 32, 64),
                hmac(Arrays.copyOfRange(k, 64, 96), transcript), hmac(Arrays.copyOfRange(k, 96, 128), transcript), transcript};
    }

    /**
     * Encrypts what we send and decrypts what arrives, in order. One thread may
     * seal while another opens; the caller keeps seals in sending order.
     */
    static final class Box {
        private final SecretKeySpec sendKey, receiveKey;
        private long sent, received;

        Box(byte[] sendKey, byte[] receiveKey) {
            this.sendKey = new SecretKeySpec(sendKey, "AES");
            this.receiveKey = new SecretKeySpec(receiveKey, "AES");
        }

        byte[] seal(byte[] data, int length) throws IOException {
            return run(Cipher.ENCRYPT_MODE, sendKey, sent++, data, length);
        }

        byte[] open(byte[] data) throws IOException {
            return run(Cipher.DECRYPT_MODE, receiveKey, received++, data, data.length);
        }

        private static byte[] run(int mode, SecretKeySpec key, long count, byte[] data, int length)
                throws IOException {
            byte[] nonce = new byte[12];
            for (int i = 11; count != 0; i--, count >>>= 8) nonce[i] = (byte) count;
            try {
                Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
                c.init(mode, key, new GCMParameterSpec(128, nonce));
                return c.doFinal(data, 0, length);
            } catch (GeneralSecurityException e) {
                throw new IOException("a frame was changed, repeated or out of order", e);
            }
        }
    }

    private static byte[] hmac(byte[] key, byte[]... parts) throws GeneralSecurityException {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key.length == 0 ? new byte[32] : key, "HmacSHA256"));
        for (byte[] part : parts) mac.update(part);
        return mac.doFinal();
    }

    static byte[] hkdf(byte[] secret, byte[] salt, String info, int length) throws GeneralSecurityException {
        byte[] prk = hmac(salt, secret), out = new byte[length], block = new byte[0];
        byte[] label = info.getBytes(StandardCharsets.UTF_8);
        for (int at = 0, i = 1; at < length; i++) {
            block = hmac(prk, block, label, new byte[]{(byte) i});
            int n = Math.min(block.length, length - at);
            System.arraycopy(block, 0, out, at, n);
            at += n;
        }
        return out;
    }

    static String hex(byte[] data) {
        StringBuilder s = new StringBuilder(data.length * 2);
        for (byte b : data) s.append(Character.forDigit((b >> 4) & 15, 16)).append(Character.forDigit(b & 15, 16));
        return s.toString();
    }

    static byte[] unhex(String s) {
        if (s == null || !s.matches("[0-9a-f]{64}")) return null;
        byte[] out = new byte[32];
        for (int i = 0; i < 32; i++) out[i] = (byte) Integer.parseInt(s.substring(i * 2, i * 2 + 2), 16);
        return out;
    }
}
