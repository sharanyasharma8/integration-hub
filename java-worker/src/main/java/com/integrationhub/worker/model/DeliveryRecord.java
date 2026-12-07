package com.integrationhub.worker.model;

import java.util.UUID;

public record DeliveryRecord(
        UUID id,
        UUID eventId,
        UUID webhookId,
        String eventType,
        byte[] payloadBody,
        int payloadFormatVersion,
        int attemptNumber) {
    public DeliveryRecord {
        payloadBody = payloadBody == null ? null : payloadBody.clone();
    }

    @Override
    public byte[] payloadBody() {
        return payloadBody == null ? null : payloadBody.clone();
    }
}
