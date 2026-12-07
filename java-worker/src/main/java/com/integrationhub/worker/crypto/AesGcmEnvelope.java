package com.integrationhub.worker.crypto;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

public final class AesGcmEnvelope {
    private static final String PREFIX = "ihub-aes256gcm";
    private static final String VERSION = "v1";
    private static final int KEY_BYTES = 32;
    private static final int NONCE_BYTES = 12;
    private static final int TAG_BITS = 128;
    private static final Pattern KEY_ID = Pattern.compile("[A-Za-z0-9._-]{1,64}");
    private static final SecureRandom RANDOM = new SecureRandom();

    private AesGcmEnvelope() {
    }

    public static byte[] decodeKey(String base64Key) {
        try {
            byte[] key = Base64.getDecoder().decode(base64Key);
            if (key.length != KEY_BYTES) {
                throw new IllegalArgumentException("AES-256-GCM keys must contain exactly 32 bytes.");
            }
            return key;
        } catch (IllegalArgumentException ex) {
            throw new IllegalArgumentException("AES-256-GCM key must be valid Base64 containing 32 bytes.");
        }
    }

    public static byte[] associatedData(UUID webhookId) {
        String value = "integrationhub:webhook-signing-secret:v1:" + webhookId.toString().toLowerCase();
        return value.getBytes(StandardCharsets.UTF_8);
    }

    public static String encrypt(String plaintext, UUID webhookId, String keyId, byte[] key) {
        if (plaintext == null || webhookId == null || key == null || key.length != KEY_BYTES
                || keyId == null || !KEY_ID.matcher(keyId).matches()) {
            throw new IllegalArgumentException("Invalid AES-256-GCM envelope input.");
        }
        byte[] nonce = new byte[NONCE_BYTES];
        RANDOM.nextBytes(nonce);
        byte[] encrypted = crypt(Cipher.ENCRYPT_MODE, plaintext.getBytes(StandardCharsets.UTF_8),
                webhookId, nonce, key);
        Base64.Encoder encoder = Base64.getUrlEncoder().withoutPadding();
        return PREFIX + ":" + VERSION + ":" + keyId + ":"
                + encoder.encodeToString(nonce) + ":" + encoder.encodeToString(encrypted);
    }

    public static String decrypt(String envelope, UUID webhookId, Map<String, byte[]> keys) {
        if (envelope == null || webhookId == null || keys == null) {
            throw new IllegalArgumentException("Invalid AES-256-GCM envelope input.");
        }
        String[] parts = envelope.split(":", -1);
        if (parts.length != 5 || !PREFIX.equals(parts[0]) || !VERSION.equals(parts[1])
                || !KEY_ID.matcher(parts[2]).matches()) {
            throw new IllegalArgumentException("Unsupported or malformed AES-GCM envelope.");
        }
        byte[] key = keys.get(parts[2]);
        if (key == null || key.length != KEY_BYTES) {
            throw new IllegalArgumentException("No valid AES-GCM key is configured for this envelope.");
        }
        try {
            Base64.Decoder decoder = Base64.getUrlDecoder();
            byte[] nonce = decoder.decode(parts[3]);
            byte[] ciphertextAndTag = decoder.decode(parts[4]);
            if (nonce.length != NONCE_BYTES || ciphertextAndTag.length < 16) {
                throw new IllegalArgumentException("Malformed AES-GCM nonce or authentication tag.");
            }
            byte[] plaintext = crypt(Cipher.DECRYPT_MODE, ciphertextAndTag, webhookId, nonce, key);
            return new String(plaintext, StandardCharsets.UTF_8);
        } catch (IllegalArgumentException ex) {
            throw ex;
        }
    }

    private static byte[] crypt(int mode, byte[] input, UUID webhookId, byte[] nonce, byte[] key) {
        try {
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(mode, new SecretKeySpec(key, "AES"), new GCMParameterSpec(TAG_BITS, nonce));
            cipher.updateAAD(associatedData(webhookId));
            return cipher.doFinal(input);
        } catch (GeneralSecurityException ex) {
            throw new IllegalArgumentException("AES-GCM authentication or encryption failed.");
        }
    }
}
