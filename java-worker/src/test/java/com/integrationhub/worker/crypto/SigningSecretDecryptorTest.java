package com.integrationhub.worker.crypto;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;

class SigningSecretDecryptorTest {
    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void reproducesTheSharedHmacSha256GoldenVector() throws IOException {
        JsonNode fixture = loadFixture("/contracts/webhook-hmac-sha256-v1.json");
        byte[] body = fixture.get("canonical_body_utf8").asText().getBytes(StandardCharsets.UTF_8);

        assertEquals(
                fixture.get("hmac_sha256_hex").asText(),
                PayloadSigner.signBody(body, fixture.get("secret").asText()));
    }

    @Test
    void decryptsTheSharedAesGcmGoldenVectorAndBindsItToWebhookId() throws IOException, SecretDecryptionException {
        JsonNode fixture = loadFixture("/contracts/webhook-secret-aes256gcm-v1.json");
        UUID webhookId = UUID.fromString(fixture.get("webhook_id").asText());
        String keyId = fixture.get("key_id").asText();
        String key = fixture.get("key_base64").asText();
        SigningSecretDecryptor decryptor = new SigningSecretDecryptor(
                "development", "", "[]", mapper.writeValueAsString(Map.of(keyId, key)));

        assertEquals(
                fixture.get("plaintext").asText(),
                decryptor.decrypt(fixture.get("envelope").asText(), webhookId));
        assertThrows(
                SecretDecryptionException.class,
                () -> decryptor.decrypt(fixture.get("envelope").asText(), UUID.randomUUID()));
    }

    @Test
    void decryptsSecretsCreatedByThePythonFernetImplementation() throws IOException, SecretDecryptionException {
        JsonNode fixture = loadFixture("/contracts/webhook-secret-fernet-v1.json");
        SigningSecretDecryptor decryptor = new SigningSecretDecryptor(
                "production",
                fixture.get("fernet_key").asText(),
                "[]",
                "{}");

        assertEquals(
                fixture.get("plaintext").asText(),
                decryptor.decrypt(
                        fixture.get("stored_value").asText(),
                        UUID.fromString("018f5b8a-7c2d-7e31-9a42-3e3f01d9c0a1")));
    }

    @Test
    void rejectsPlaintextSecretsInProductionAndUnknownEnvelopeVersions() {
        SigningSecretDecryptor decryptor = new SigningSecretDecryptor("production", "", "[]", "{}");

        assertThrows(
                SecretDecryptionException.class,
                () -> decryptor.decrypt("plain-secret", UUID.randomUUID()));
        assertThrows(
                SecretDecryptionException.class,
                () -> decryptor.decrypt("ihub-other:v1:secret", UUID.randomUUID()));
    }

    private JsonNode loadFixture(String path) throws IOException {
        try (var stream = getClass().getResourceAsStream(path)) {
            if (stream == null) {
                throw new IOException("Missing interoperability fixture: " + path);
            }
            return mapper.readTree(stream);
        }
    }
}
