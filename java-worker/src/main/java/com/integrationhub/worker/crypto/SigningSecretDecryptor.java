package com.integrationhub.worker.crypto;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class SigningSecretDecryptor {
    private static final String FERNET_PREFIX = "ihub-fernet:v1:";
    private static final String AES_PREFIX = "ihub-aes256gcm:v1:";
    private static final Pattern KEY_ID_PATTERN = Pattern.compile("^[A-Za-z0-9._-]{1,64}$");
    private static final int FERNET_HEADER_LENGTH = 25;
    private static final int FERNET_SIGNATURE_LENGTH = 32;

    private final boolean production;
    private final List<FernetKey> fernetKeys;
    private final Map<String, byte[]> aesKeys;

    public SigningSecretDecryptor(
            @Value("${worker.environment:development}") String environment,
            @Value("${worker.secret.active-fernet:}") String activeFernetKey,
            @Value("${worker.secret.previous-fernet:[]}") String previousFernetKeysJson,
            @Value("${worker.secret.aes-gcm-keys:{}}") String aesKeysJson) {
        this.production = "production".equalsIgnoreCase(environment);
        this.fernetKeys = loadFernetKeys(activeFernetKey, previousFernetKeysJson);
        this.aesKeys = loadAesKeys(aesKeysJson);
        if (production && fernetKeys.isEmpty()) {
            throw new IllegalStateException("WEBHOOK_ENCRYPTION_KEY is required in production.");
        }
    }

    public String decrypt(String storedValue, UUID webhookId) throws SecretDecryptionException {
        if (storedValue == null) {
            throw new SecretDecryptionException("Stored webhook signing secret is missing.");
        }
        if (storedValue.startsWith(FERNET_PREFIX)) {
            return decryptFernet(storedValue.substring(FERNET_PREFIX.length()));
        }
        if (storedValue.startsWith(AES_PREFIX)) {
            return decryptAesGcm(storedValue, webhookId);
        }
        if (storedValue.startsWith("ihub-")) {
            throw new SecretDecryptionException("Unsupported webhook signing-secret envelope.");
        }
        if (production) {
            throw new SecretDecryptionException("Refusing to use an unencrypted webhook secret in production.");
        }
        return storedValue;
    }

    private String decryptFernet(String encodedToken) throws SecretDecryptionException {
        final byte[] token;
        try {
            token = Base64.getUrlDecoder().decode(encodedToken);
        } catch (IllegalArgumentException exception) {
            throw new SecretDecryptionException("Fernet token encoding is invalid.", exception);
        }
        if (token.length < FERNET_HEADER_LENGTH + 16 + FERNET_SIGNATURE_LENGTH
                || token[0] != (byte) 0x80
                || (token.length - FERNET_HEADER_LENGTH - FERNET_SIGNATURE_LENGTH) % 16 != 0) {
            throw new SecretDecryptionException("Fernet token structure is invalid.");
        }

        int signedLength = token.length - FERNET_SIGNATURE_LENGTH;
        byte[] signedContent = Arrays.copyOf(token, signedLength);
        byte[] suppliedSignature = Arrays.copyOfRange(token, signedLength, token.length);
        byte[] iv = Arrays.copyOfRange(token, 9, 25);
        byte[] ciphertext = Arrays.copyOfRange(token, FERNET_HEADER_LENGTH, signedLength);

        for (FernetKey key : fernetKeys) {
            try {
                Mac mac = Mac.getInstance("HmacSHA256");
                mac.init(new SecretKeySpec(key.signingKey(), "HmacSHA256"));
                byte[] expected = mac.doFinal(signedContent);
                if (!MessageDigest.isEqual(expected, suppliedSignature)) {
                    continue;
                }
                Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
                cipher.init(
                        Cipher.DECRYPT_MODE,
                        new SecretKeySpec(key.encryptionKey(), "AES"),
                        new javax.crypto.spec.IvParameterSpec(iv));
                return new String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8);
            } catch (GeneralSecurityException exception) {
                throw new SecretDecryptionException("Fernet secret could not be decrypted.", exception);
            }
        }
        throw new SecretDecryptionException("No configured Fernet key authenticated the webhook secret.");
    }

    private String decryptAesGcm(String envelope, UUID webhookId) throws SecretDecryptionException {
        if (webhookId == null) {
            throw new SecretDecryptionException("Webhook identity is required for AES-GCM decryption.");
        }
        String[] parts = envelope.split(":", -1);
        if (parts.length != 5 || !parts[0].equals("ihub-aes256gcm") || !parts[1].equals("v1")) {
            throw new SecretDecryptionException("AES-GCM envelope is malformed or unsupported.");
        }
        String keyId = parts[2];
        if (!KEY_ID_PATTERN.matcher(keyId).matches()) {
            throw new SecretDecryptionException("AES-GCM key identifier is invalid.");
        }
        byte[] key = aesKeys.get(keyId);
        if (key == null) {
            throw new SecretDecryptionException("No AES-GCM key is configured for this webhook secret.");
        }

        try {
            byte[] nonce = Base64.getUrlDecoder().decode(parts[3]);
            byte[] ciphertextAndTag = Base64.getUrlDecoder().decode(parts[4]);
            if (nonce.length != 12 || ciphertextAndTag.length < 16) {
                throw new SecretDecryptionException("AES-GCM nonce or authentication tag has an invalid length.");
            }
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce));
            String aad = "integrationhub:webhook-signing-secret:v1:" + webhookId.toString().toLowerCase();
            cipher.updateAAD(aad.getBytes(StandardCharsets.UTF_8));
            return new String(cipher.doFinal(ciphertextAndTag), StandardCharsets.UTF_8);
        } catch (SecretDecryptionException exception) {
            throw exception;
        } catch (IllegalArgumentException | GeneralSecurityException exception) {
            throw new SecretDecryptionException("AES-GCM webhook secret authentication failed.", exception);
        }
    }

    private static List<FernetKey> loadFernetKeys(String active, String previousJson) {
        List<FernetKey> keys = new ArrayList<>();
        if (active != null && !active.isBlank()) {
            keys.add(decodeFernetKey(active));
        }
        try {
            List<String> previous = new ObjectMapper().readValue(
                    previousJson == null || previousJson.isBlank() ? "[]" : previousJson,
                    new TypeReference<>() {});
            for (String value : previous) {
                if (value != null && !value.isBlank()) {
                    keys.add(decodeFernetKey(value));
                }
            }
        } catch (Exception exception) {
            throw new IllegalArgumentException("WEBHOOK_ENCRYPTION_KEY_PREVIOUS must be a JSON array of Fernet keys.", exception);
        }
        return List.copyOf(keys);
    }

    private static Map<String, byte[]> loadAesKeys(String json) {
        try {
            Map<String, String> encoded = new ObjectMapper().readValue(
                    json == null || json.isBlank() ? "{}" : json,
                    new TypeReference<>() {});
            Map<String, byte[]> decoded = new java.util.HashMap<>();
            for (Map.Entry<String, String> entry : encoded.entrySet()) {
                if (!KEY_ID_PATTERN.matcher(entry.getKey()).matches()) {
                    throw new IllegalArgumentException("AES-GCM key identifier is invalid.");
                }
                byte[] key = Base64.getDecoder().decode(entry.getValue());
                if (key.length != 32) {
                    throw new IllegalArgumentException("AES-GCM keys must be exactly 32 bytes.");
                }
                decoded.put(entry.getKey(), key);
            }
            return Map.copyOf(decoded);
        } catch (Exception exception) {
            throw new IllegalArgumentException("WEBHOOK_AES_GCM_KEYS must be a JSON object of Base64 AES-256 keys.", exception);
        }
    }

    private static FernetKey decodeFernetKey(String encoded) {
        byte[] key = Base64.getUrlDecoder().decode(encoded);
        if (key.length != 32) {
            throw new IllegalArgumentException("Fernet keys must decode to exactly 32 bytes.");
        }
        return new FernetKey(
                Arrays.copyOfRange(key, 0, 16),
                Arrays.copyOfRange(key, 16, 32));
    }

    private record FernetKey(byte[] signingKey, byte[] encryptionKey) {
    }
}
