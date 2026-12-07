package com.integrationhub.worker.config;

import com.integrationhub.worker.crypto.AesGcmEnvelope;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@Component
public final class WorkerSettings {
    private final boolean enabled;
    private final int pollIntervalMs;
    private final int batchSize;
    private final int processingConcurrency;
    private final int leaseSeconds;
    private final int deliveryTimeoutSeconds;
    private final int responseBodyMaxBytes;
    private final int maxRetryAttempts;
    private final int retryBaseDelaySeconds;
    private final int retryMaxDelaySeconds;
    private final String environment;
    private final String databaseUrl;
    private final List<String> fernetKeys;
    private final Map<String, byte[]> aesGcmKeys;

    public WorkerSettings(
            @Value("${worker.enabled:false}") boolean enabled,
            @Value("${worker.poll-interval-ms:1000}") int pollIntervalMs,
            @Value("${worker.batch-size:5}") int batchSize,
            @Value("${worker.processing-concurrency:5}") int processingConcurrency,
            @Value("${worker.lease-seconds:300}") int leaseSeconds,
            @Value("${worker.delivery-timeout-seconds:10}") int deliveryTimeoutSeconds,
            @Value("${worker.response-body-max-bytes:4096}") int responseBodyMaxBytes,
            @Value("${worker.max-retry-attempts:5}") int maxRetryAttempts,
            @Value("${worker.retry-base-delay-seconds:10}") int retryBaseDelaySeconds,
            @Value("${worker.retry-max-delay-seconds:3600}") int retryMaxDelaySeconds,
            @Value("${worker.environment:development}") String environment,
            @Value("${worker.database-url:}") String databaseUrl,
            @Value("${worker.webhook-encryption-key:}") String activeFernetKey,
            @Value("${worker.webhook-encryption-key-previous:[]}") String previousFernetKeys,
            @Value("${worker.webhook-aes256-gcm-keys:}") String aesKeys) {
        if (pollIntervalMs < 100 || batchSize < 1 || batchSize > 100
                || processingConcurrency < 1 || processingConcurrency > 32 || batchSize > processingConcurrency
                || leaseSeconds < 120 || deliveryTimeoutSeconds < 1 || deliveryTimeoutSeconds > 60
                || responseBodyMaxBytes < 256 || responseBodyMaxBytes > 65536
                || maxRetryAttempts < 1 || maxRetryAttempts > 20
                || retryBaseDelaySeconds < 1 || retryMaxDelaySeconds < retryBaseDelaySeconds) {
            throw new IllegalArgumentException("Invalid Java worker operational limits.");
        }
        this.enabled = enabled;
        this.pollIntervalMs = pollIntervalMs;
        this.batchSize = batchSize;
        this.processingConcurrency = processingConcurrency;
        this.leaseSeconds = leaseSeconds;
        this.deliveryTimeoutSeconds = deliveryTimeoutSeconds;
        this.responseBodyMaxBytes = responseBodyMaxBytes;
        this.maxRetryAttempts = maxRetryAttempts;
        this.retryBaseDelaySeconds = retryBaseDelaySeconds;
        this.retryMaxDelaySeconds = retryMaxDelaySeconds;
        this.environment = environment == null ? "development" : environment;
        this.databaseUrl = databaseUrl;
        List<String> keys = new ArrayList<>();
        if (activeFernetKey != null && !activeFernetKey.isBlank()) {
            keys.add(activeFernetKey.trim());
        }
        keys.addAll(parseJsonStringArray(previousFernetKeys));
        this.fernetKeys = List.copyOf(keys);
        this.aesGcmKeys = parseAesKeyring(aesKeys);
        if (enabled && (databaseUrl == null || databaseUrl.isBlank())) {
            throw new IllegalArgumentException("DATABASE_URL is required when the Java worker is enabled.");
        }
        if (enabled && isProduction() && this.fernetKeys.isEmpty()) {
            throw new IllegalArgumentException("WEBHOOK_ENCRYPTION_KEY is required in production.");
        }
    }

    public boolean enabled() { return enabled; }
    public int pollIntervalMs() { return pollIntervalMs; }
    public int batchSize() { return batchSize; }
    public int processingConcurrency() { return processingConcurrency; }
    public int leaseSeconds() { return leaseSeconds; }
    public int deliveryTimeoutSeconds() { return deliveryTimeoutSeconds; }
    public int responseBodyMaxBytes() { return responseBodyMaxBytes; }
    public int maxRetryAttempts() { return maxRetryAttempts; }
    public int retryBaseDelaySeconds() { return retryBaseDelaySeconds; }
    public int retryMaxDelaySeconds() { return retryMaxDelaySeconds; }
    public String environment() { return environment; }
    public String databaseUrl() { return databaseUrl; }
    public List<String> fernetKeys() { return fernetKeys; }
    public Map<String, byte[]> aesGcmKeys() { return aesGcmKeys; }
    public boolean isProduction() { return "production".equalsIgnoreCase(environment); }

    private static List<String> parseJsonStringArray(String raw) {
        if (raw == null || raw.isBlank() || "[]".equals(raw.trim())) {
            return List.of();
        }
        String value = raw.trim();
        if (value.startsWith("[") && value.endsWith("]")) {
            value = value.substring(1, value.length() - 1);
        }
        List<String> result = new ArrayList<>();
        for (String item : value.split(",")) {
            String cleaned = item.trim();
            if (cleaned.length() >= 2 && cleaned.startsWith("\"") && cleaned.endsWith("\"")) {
                cleaned = cleaned.substring(1, cleaned.length() - 1);
            }
            if (!cleaned.isBlank()) {
                result.add(cleaned);
            }
        }
        return List.copyOf(result);
    }

    private static Map<String, byte[]> parseAesKeyring(String raw) {
        if (raw == null || raw.isBlank()) {
            return Map.of();
        }
        Map<String, byte[]> result = new LinkedHashMap<>();
        for (String entry : raw.split(";")) {
            String[] pair = entry.trim().split("=", 2);
            if (pair.length != 2 || pair[0].isBlank()) {
                throw new IllegalArgumentException("WEBHOOK_AES256_GCM_KEYS must use key-id=base64 pairs separated by semicolons.");
            }
            if (result.putIfAbsent(pair[0], AesGcmEnvelope.decodeKey(pair[1])) != null) {
                throw new IllegalArgumentException("Duplicate AES-GCM key identifier.");
            }
        }
        return Map.copyOf(result);
    }
}
