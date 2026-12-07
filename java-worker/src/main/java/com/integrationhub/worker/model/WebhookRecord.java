package com.integrationhub.worker.model;

import java.util.UUID;

public record WebhookRecord(
        UUID id,
        String targetUrl,
        boolean active,
        String signingSecret) {
}
