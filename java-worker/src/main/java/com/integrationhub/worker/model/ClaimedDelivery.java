package com.integrationhub.worker.model;

import java.util.UUID;

public record ClaimedDelivery(
        UUID id,
        UUID eventId,
        UUID webhookId,
        String eventType,
        byte[] payloadBody,
        int payloadFormatVersion,
        int attemptNumber,
        UUID leaseToken,
        String targetUrl,
        String encryptedSigningSecret,
        boolean webhookActive) {
    public ClaimedDelivery {
        payloadBody = payloadBody.clone();
    }

    @Override
    public byte[] payloadBody() {
        return payloadBody.clone();
    }
}
