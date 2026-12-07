package com.integrationhub.worker.crypto;

import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import static org.junit.jupiter.api.Assertions.*;

class CryptoContractTest {
    private static String fixture(String file) throws IOException {
        return Files.readString(Path.of("..", "contracts", "fixtures", file), StandardCharsets.UTF_8);
    }

    private static String value(String json, String name) {
        Matcher matcher = Pattern.compile("\"" + Pattern.quote(name) + "\"\\s*:\\s*\"([^\"]*)\"")
                .matcher(json);
        assertTrue(matcher.find(), "Missing fixture field: " + name);
        return matcher.group(1);
    }

    @Test
    void hmacMatchesSharedGoldenVectorByteForByte() throws IOException {
        String json = fixture("webhook-hmac-sha256-v1.json");
        byte[] body = Base64.getDecoder().decode(value(json, "canonical_body_base64"));
        assertEquals(
                value(json, "hmac_sha256_hex"),
                HmacSigner.sign(body, value(json, "secret"))
        );
        assertTrue(HmacSigner.verify(body, value(json, "secret"), value(json, "hmac_sha256_hex")));
        assertFalse(HmacSigner.verify(body, value(json, "secret"), "0".repeat(64)));
    }

    @Test
    void aesGcmDecryptsSharedPythonFixtureAndBindsItToWebhookId() throws IOException {
        String json = fixture("webhook-secret-aes256gcm-v1.json");
        UUID webhookId = UUID.fromString(value(json, "webhook_id"));
        byte[] key = AesGcmEnvelope.decodeKey(value(json, "key_base64"));

        assertEquals(
                value(json, "plaintext"),
                AesGcmEnvelope.decrypt(value(json, "envelope"), webhookId, Map.of(value(json, "key_id"), key))
        );
        assertThrows(
                IllegalArgumentException.class,
                () -> AesGcmEnvelope.decrypt(value(json, "envelope"), UUID.randomUUID(), Map.of(value(json, "key_id"), key))
        );
    }

    @Test
    void aesGcmRoundTripUsesFreshNonceAndRejectsTampering() throws IOException {
        String json = fixture("webhook-secret-aes256gcm-v1.json");
        UUID webhookId = UUID.fromString(value(json, "webhook_id"));
        byte[] key = AesGcmEnvelope.decodeKey(value(json, "key_base64"));
        Map<String, byte[]> keys = Map.of(value(json, "key_id"), key);
        String first = AesGcmEnvelope.encrypt(value(json, "plaintext"), webhookId, value(json, "key_id"), key);
        String second = AesGcmEnvelope.encrypt(value(json, "plaintext"), webhookId, value(json, "key_id"), key);

        assertNotEquals(first, second);
        assertEquals(value(json, "plaintext"), AesGcmEnvelope.decrypt(first, webhookId, keys));
        String[] parts = first.split(":", -1);
        parts[4] = (parts[4].charAt(0) == 'A' ? "B" : "A") + parts[4].substring(1);
        assertThrows(IllegalArgumentException.class,
                () -> AesGcmEnvelope.decrypt(String.join(":", parts), webhookId, keys));
    }

    @Test
    void fernetDecryptsPythonEnvelopeFixture() throws IOException {
        String json = fixture("webhook-secret-fernet-v1.json");
        assertEquals(
                value(json, "plaintext"),
                FernetDecryptor.decrypt(
                        value(json, "envelope"),
                        java.util.List.of(value(json, "key_base64"))
                )
        );
    }

    @Test
    void productionRefusesPlaintextWhileDevelopmentCompatibilityIsExplicit() {
        UUID id = UUID.randomUUID();
        assertThrows(IllegalArgumentException.class,
                () -> WebhookSecretDecryptor.decrypt("legacy-plaintext", id, java.util.List.of(), Map.of(), true));
        assertEquals("legacy-plaintext",
                WebhookSecretDecryptor.decrypt("legacy-plaintext", id, java.util.List.of(), Map.of(), false));
    }
}
