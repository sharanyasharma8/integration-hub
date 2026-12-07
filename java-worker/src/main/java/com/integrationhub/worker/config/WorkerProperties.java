package com.integrationhub.worker.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "worker")
public class WorkerProperties {
    private boolean enabled;
    private String environment = "development";
    private long pollIntervalMs = 1_000;
    private int batchSize = 8;
    private int maxConcurrency = 8;
    private int processingLeaseSeconds = 300;
    private int deliveryTimeoutSeconds = 10;
    private int maxRetryAttempts = 5;
    private long retryBaseDelaySeconds = 10;
    private long retryMaxDelaySeconds = 3_600;
    private int responseBodyMaxBytes = 4_096;

    public void validate() {
        if (pollIntervalMs < 100 || batchSize < 1 || maxConcurrency < 1) {
            throw new IllegalArgumentException("Worker polling and concurrency settings must be positive.");
        }
        if (processingLeaseSeconds < 120 || deliveryTimeoutSeconds < 1 || deliveryTimeoutSeconds > 60) {
            throw new IllegalArgumentException("Webhook lease must be >=120s and HTTP timeout must be 1-60s.");
        }
        if (processingLeaseSeconds <= deliveryTimeoutSeconds) {
            throw new IllegalArgumentException("Webhook lease must exceed the outbound HTTP timeout.");
        }
        if (maxRetryAttempts < 1 || maxRetryAttempts > 20
                || retryBaseDelaySeconds < 1 || retryMaxDelaySeconds < retryBaseDelaySeconds) {
            throw new IllegalArgumentException("Webhook retry settings are invalid.");
        }
        if (responseBodyMaxBytes < 256 || responseBodyMaxBytes > 65_536) {
            throw new IllegalArgumentException("Response-body cap must be between 256 and 65536 bytes.");
        }
    }

    public boolean isProduction() {
        return "production".equalsIgnoreCase(environment);
    }

    public boolean isEnabled() { return enabled; }
    public void setEnabled(boolean enabled) { this.enabled = enabled; }
    public String getEnvironment() { return environment; }
    public void setEnvironment(String environment) { this.environment = environment; }
    public long getPollIntervalMs() { return pollIntervalMs; }
    public void setPollIntervalMs(long pollIntervalMs) { this.pollIntervalMs = pollIntervalMs; }
    public int getBatchSize() { return batchSize; }
    public void setBatchSize(int batchSize) { this.batchSize = batchSize; }
    public int getMaxConcurrency() { return maxConcurrency; }
    public void setMaxConcurrency(int maxConcurrency) { this.maxConcurrency = maxConcurrency; }
    public int getProcessingLeaseSeconds() { return processingLeaseSeconds; }
    public void setProcessingLeaseSeconds(int value) { this.processingLeaseSeconds = value; }
    public int getDeliveryTimeoutSeconds() { return deliveryTimeoutSeconds; }
    public void setDeliveryTimeoutSeconds(int value) { this.deliveryTimeoutSeconds = value; }
    public int getMaxRetryAttempts() { return maxRetryAttempts; }
    public void setMaxRetryAttempts(int value) { this.maxRetryAttempts = value; }
    public long getRetryBaseDelaySeconds() { return retryBaseDelaySeconds; }
    public void setRetryBaseDelaySeconds(long value) { this.retryBaseDelaySeconds = value; }
    public long getRetryMaxDelaySeconds() { return retryMaxDelaySeconds; }
    public void setRetryMaxDelaySeconds(long value) { this.retryMaxDelaySeconds = value; }
    public int getResponseBodyMaxBytes() { return responseBodyMaxBytes; }
    public void setResponseBodyMaxBytes(int value) { this.responseBodyMaxBytes = value; }
}
