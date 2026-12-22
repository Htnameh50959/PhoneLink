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
 * End-to-end encryption for the internet link: the phone's half of
 * desktop/relay_crypto.py, which describes the handshake. Cloudflare carries
 * the bytes but can't read or change them.
 */
final class RelayCrypto {

    private static final String LABEL = "phonelink-relay-v1";

    private RelayCrypto() {}

    static String keyId(byte[] key) throws GeneralSecurityException {
        return hex(hmac(key, "phonelink-relay-id".getBytes(StandardCharsets.UTF_8))).substring(0, 32);
    }

    /** Where to call the computer on the relay Worker. */
    static String roomId(byte[] key) throws GeneralSecurityException {
        return hex(hmac(key, "phonelink-room-id".getBytes(StandardCharsets.UTF_8))).substring(0, 32);
    }

    /** One connection's handshake. */
    static final class Handshake {
        final String kid, nonce, pub;
        private final byte[] key;
        private final KeyPair pair;
        private String proof;

        Handshake(byte[] key) throws GeneralSecurityException {
            this.key = key;
            KeyPairGenerator g = KeyPairGenerator.getInstance("EC");
            g.initialize(new ECGenParameterSpec("secp256r1"));
            pair = g.generateKeyPair();
            byte[] random = new byte[32];
            new SecureRandom().nextBytes(random);
            kid = keyId(key);
            nonce = Base64.getEncoder().encodeToString(random);
            pub = Base64.getEncoder().encodeToString(pair.getPublic().getEncoded());
        }

        /** Check the computer's proof; then {@link #proof()} is ours to send. */
        Box finish(String pcNonce, String pcPub, String mac) throws GeneralSecurityException {
            KeyAgreement agreement = KeyAgreement.getInstance("ECDH");
            agreement.init(pair.getPrivate());
            try {
                agreement.doPhase(KeyFactory.getInstance("EC").generatePublic(
                        new X509EncodedKeySpec(Base64.getDecoder().decode(pcPub))), true);
            } catch (IllegalArgumentException e) {
                throw new GeneralSecurityException("bad public key");
            }
            byte[][] d = derive(key, agreement.generateSecret(), kid, nonce, pub, pcNonce, pcPub);
            if (!MessageDigest.isEqual(hex(d[2]).getBytes(StandardCharsets.UTF_8),
                    mac.getBytes(StandardCharsets.UTF_8))) {
                throw new GeneralSecurityException("the computer doesn't have the key");
            }
            proof = hex(d[3]);
            return new Box(d[0], d[1]);
        }

        String proof() { return proof; }
    }

    /** phone→pc key, pc→phone key, pc proof, phone proof. */
    static byte[][] derive(byte[] key, byte[] shared, String kid, String nonce, String pub,
                           String pcNonce, String pcPub) throws GeneralSecurityException {
        byte[] transcript = MessageDigest.getInstance("SHA-256").digest(
                String.join("\n", LABEL, kid, nonce, pub, pcNonce, pcPub).getBytes(StandardCharsets.UTF_8));
        byte[] secret = Arrays.copyOf(key, key.length + shared.length);
        System.arraycopy(shared, 0, secret, key.length, shared.length);
        byte[] k = hkdf(secret, transcript, LABEL, 128);
        return new byte[][]{Arrays.copyOfRange(k, 0, 32), Arrays.copyOfRange(k, 32, 64),
                hmac(Arrays.copyOfRange(k, 64, 96), transcript), hmac(Arrays.copyOfRange(k, 96, 128), transcript)};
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
