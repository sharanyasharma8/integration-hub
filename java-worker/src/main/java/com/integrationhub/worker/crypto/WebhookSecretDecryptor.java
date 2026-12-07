package com.integrationhub.worker.crypto;

import java.util.List;
import java.util.Map;
import java.util.UUID;

public final class WebhookSecretDecryptor {
    private WebhookSecretDecryptor() {
    }

    public static String decrypt(
            String storedValue,
            UUID webhookId,
            List<String> fernetKeys,
            Map<String, byte[]> aesGcmKeys,
            boolean production) {
        if (storedValue == null) {
            throw new IllegalArgumentException("Stored webhook signing secret is missing.");
        }
        if (storedValue.startsWith("ihub-fernet:v1:")) {
            return FernetDecryptor.decrypt(storedValue, fernetKeys);
        }
        if (storedValue.startsWith("ihub-aes256gcm:v1:")) {
            return AesGcmEnvelope.decrypt(storedValue, webhookId, aesGcmKeys);
        }
        if (production) {
            throw new IllegalArgumentException("Refusing to use an unencrypted webhook secret in production.");
        }
        return storedValue;
    }
}
