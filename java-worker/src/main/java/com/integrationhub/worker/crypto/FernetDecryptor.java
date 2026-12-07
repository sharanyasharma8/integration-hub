package com.integrationhub.worker.crypto;

import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;

public final class FernetDecryptor {
    private static final String PREFIX = "ihub-fernet:v1:";
    private static final int FERNET_KEY_BYTES = 32;
    private static final int HEADER_AND_IV_BYTES = 25;
    private static final int HMAC_BYTES = 32;

    private FernetDecryptor() {
    }

    public static String decrypt(String storedValue, List<String> base64Keys) {
        if (storedValue == null || !storedValue.startsWith(PREFIX)) {
            throw new IllegalArgumentException("Webhook secret is not a supported Fernet envelope.");
        }
        String token = storedValue.substring(PREFIX.length());
        for (String encodedKey : base64Keys) {
            try {
                return decryptWithKey(token, encodedKey);
            } catch (IllegalArgumentException ignored) {
                // MultiFernet semantics: try every explicitly configured previous key.
            }
        }
        throw new IllegalArgumentException("Webhook signing secret could not be authenticated or decrypted.");
    }

    private static String decryptWithKey(String token, String encodedKey) {
        try {
            byte[] key = Base64.getUrlDecoder().decode(tokenSafeBase64(encodedKey));
            byte[] raw = Base64.getUrlDecoder().decode(tokenSafeBase64(token));
            if (key.length != FERNET_KEY_BYTES || raw.length < HEADER_AND_IV_BYTES + 16 + HMAC_BYTES
                    || raw[0] != (byte) 0x80 || (raw.length - HEADER_AND_IV_BYTES - HMAC_BYTES) % 16 != 0) {
                throw new IllegalArgumentException("Malformed Fernet token.");
            }

            byte[] signingKey = Arrays.copyOfRange(key, 0, 16);
            byte[] encryptionKey = Arrays.copyOfRange(key, 16, 32);
            byte[] signed = Arrays.copyOf(raw, raw.length - HMAC_BYTES);
            byte[] suppliedHmac = Arrays.copyOfRange(raw, raw.length - HMAC_BYTES, raw.length);

            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(signingKey, "HmacSHA256"));
            if (!MessageDigest.isEqual(mac.doFinal(signed), suppliedHmac)) {
                throw new IllegalArgumentException("Invalid Fernet authentication tag.");
            }

            byte[] iv = Arrays.copyOfRange(raw, 9, HEADER_AND_IV_BYTES);
            byte[] ciphertext = Arrays.copyOfRange(raw, HEADER_AND_IV_BYTES, raw.length - HMAC_BYTES);
            Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
            cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(encryptionKey, "AES"), new IvParameterSpec(iv));
            return new String(cipher.doFinal(ciphertext), java.nio.charset.StandardCharsets.UTF_8);
        } catch (GeneralSecurityException | IllegalArgumentException ex) {
            throw new IllegalArgumentException("Invalid Fernet envelope.");
        }
    }

    private static String tokenSafeBase64(String value) {
        if (value == null || !value.matches("[A-Za-z0-9_-]+={0,2}")) {
            throw new IllegalArgumentException("Invalid Base64URL value.");
        }
        return value;
    }
}
