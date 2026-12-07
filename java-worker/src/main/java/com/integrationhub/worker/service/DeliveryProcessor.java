package com.integrationhub.worker.service;

import com.integrationhub.worker.config.WorkerProperties;
import com.integrationhub.worker.crypto.PayloadSigner;
import com.integrationhub.worker.crypto.SecretDecryptionException;
import com.integrationhub.worker.crypto.SigningSecretDecryptor;
import com.integrationhub.worker.http.DnsResolutionException;
import com.integrationhub.worker.http.PublicUrlPolicy;
import com.integrationhub.worker.http.ValidatedWebhookUrl;
import com.integrationhub.worker.http.WebhookHttpClient;
import com.integrationhub.worker.model.DeliveryRecord;
import com.integrationhub.worker.model.DeliveryStatus;
import com.integrationhub.worker.model.WebhookRecord;
import com.integrationhub.worker.repository.DeliveryRepository;
import com.integrationhub.worker.retry.RetryPolicy;
import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

@Component
public class DeliveryProcessor {
    private static final Logger logger = LoggerFactory.getLogger(DeliveryProcessor.class);
    private static final Set<Integer> SUPPORTED_PAYLOAD_FORMATS = Set.of(1, 2);

    private final DeliveryRepository repository;
    private final PublicUrlPolicy urlPolicy;
    private final WebhookHttpClient httpClient;
    private final SigningSecretDecryptor secretDecryptor;
    private final RetryPolicy retryPolicy;
    private final WorkerProperties properties;

    public DeliveryProcessor(
            DeliveryRepository repository,
            PublicUrlPolicy urlPolicy,
            WebhookHttpClient httpClient,
            SigningSecretDecryptor secretDecryptor,
            RetryPolicy retryPolicy,
            WorkerProperties properties) {
        this.repository = repository;
        this.urlPolicy = urlPolicy;
        this.httpClient = httpClient;
        this.secretDecryptor = secretDecryptor;
        this.retryPolicy = retryPolicy;
        this.properties = properties;
    }

    public void process(UUID deliveryId, UUID leaseToken) {
        Instant started = Instant.now();
        DeliveryRecord delivery = repository.getDelivery(deliveryId);
        if (delivery == null) {
            return;
        }

        if (!SUPPORTED_PAYLOAD_FORMATS.contains(delivery.payloadFormatVersion())
                || delivery.payloadBody() == null || delivery.payloadBody().length == 0) {
            markTerminal(
                    delivery,
                    leaseToken,
                    DeliveryStatus.EXHAUSTED,
                    null,
                    null,
                    "Unsupported or invalid persisted webhook request body.",
                    elapsedMillis(started));
            logger.error("Delivery rejected an unsupported or invalid payload format; deliveryId={}", deliveryId);
            return;
        }

        WebhookRecord webhook = repository.getWebhook(delivery.webhookId());
        if (webhook == null || !webhook.active()) {
            markTerminal(
                    delivery,
                    leaseToken,
                    DeliveryStatus.FAILED,
                    null,
                    null,
                    "Webhook is inactive.",
                    elapsedMillis(started));
            logger.warn("Delivery skipped because webhook is inactive; deliveryId={}", deliveryId);
            return;
        }

        final ValidatedWebhookUrl target;
        try {
            target = urlPolicy.validateAndResolve(webhook.targetUrl(), properties.isProduction());
        } catch (DnsResolutionException exception) {
            recordFailure(
                    delivery, leaseToken, null, null,
                    "Webhook DNS resolution failed.", true, elapsedMillis(started));
            return;
        } catch (IllegalArgumentException exception) {
            markTerminal(
                    delivery,
                    leaseToken,
                    DeliveryStatus.EXHAUSTED,
                    null,
                    null,
                    "Webhook destination rejected by security policy.",
                    elapsedMillis(started));
            logger.warn("Delivery rejected by destination security policy; deliveryId={}", deliveryId);
            return;
        }

        final String signingSecret;
        try {
            signingSecret = secretDecryptor.decrypt(webhook.signingSecret(), webhook.id());
        } catch (SecretDecryptionException exception) {
            markTerminal(
                    delivery,
                    leaseToken,
                    DeliveryStatus.EXHAUSTED,
                    null,
                    null,
                    "Webhook signing secret could not be decrypted.",
                    elapsedMillis(started));
            logger.error("Delivery signing secret could not be decrypted; deliveryId={}", deliveryId);
            return;
        }

        if (containsHeaderControl(delivery.eventType())) {
            markTerminal(
                    delivery,
                    leaseToken,
                    DeliveryStatus.EXHAUSTED,
                    null,
                    null,
                    "Webhook event type contains invalid header characters.",
                    elapsedMillis(started));
            return;
        }

        byte[] body = delivery.payloadBody();
        Map<String, String> headers = Map.of(
                "Content-Type", "application/json",
                "X-IntegrationHub-Signature", PayloadSigner.signBody(body, signingSecret),
                "X-IntegrationHub-Event", delivery.eventType(),
                "X-IntegrationHub-Delivery-Id", delivery.id().toString(),
                "X-IntegrationHub-Event-ID", delivery.eventId().toString());

        final WebhookHttpClient.HttpDeliveryResponse response;
        try {
            response = httpClient.post(target, body, headers);
        } catch (IOException exception) {
            recordFailure(
                    delivery,
                    leaseToken,
                    null,
                    null,
                    "Network delivery failed (" + exception.getClass().getSimpleName() + ").",
                    true,
                    elapsedMillis(started));
            return;
        }

        int durationMs = elapsedMillis(started);
        if (response.statusCode() >= 200 && response.statusCode() < 300) {
            boolean updated = repository.markSuccess(
                    delivery.id(),
                    leaseToken,
                    response.statusCode(),
                    response.responseBody(),
                    durationMs);
            if (updated) {
                logger.info(
                        "Webhook delivered; deliveryId={}, eventId={}, statusCode={}, durationMs={}",
                        delivery.id(), delivery.eventId(), response.statusCode(), durationMs);
            } else {
                logger.info("Ignoring stale webhook success result; deliveryId={}", delivery.id());
            }
            return;
        }

        recordFailure(
                delivery,
                leaseToken,
                response.statusCode(),
                response.responseBody(),
                "Webhook receiver returned HTTP " + response.statusCode() + ".",
                retryPolicy.isRetryableStatus(response.statusCode()),
                durationMs);
    }

    private void recordFailure(
            DeliveryRecord delivery,
            UUID leaseToken,
            Integer responseStatus,
            String responseBody,
            String errorMessage,
            boolean retryable,
            int durationMs) {
        if (!retryable) {
            markTerminal(
                    delivery,
                    leaseToken,
                    DeliveryStatus.FAILED,
                    responseStatus,
                    responseBody,
                    errorMessage,
                    durationMs);
            return;
        }

        if (delivery.attemptNumber() >= properties.getMaxRetryAttempts()) {
            markTerminal(
                    delivery,
                    leaseToken,
                    DeliveryStatus.EXHAUSTED,
                    responseStatus,
                    responseBody,
                    errorMessage,
                    durationMs);
            return;
        }

        long delaySeconds = retryPolicy.nextDelaySeconds(
                delivery.attemptNumber(),
                properties.getRetryBaseDelaySeconds(),
                properties.getRetryMaxDelaySeconds());
        Instant nextRetryAt = Instant.now().plusSeconds(delaySeconds);
        boolean scheduled = repository.markFailureAndScheduleRetry(
                delivery,
                leaseToken,
                responseStatus,
                responseBody,
                errorMessage,
                durationMs,
                nextRetryAt);
        if (scheduled) {
            logger.info(
                    "Webhook retry scheduled; eventId={}, attemptNumber={}, retryDelaySeconds={}, statusCode={}",
                    delivery.eventId(), delivery.attemptNumber() + 1, delaySeconds, responseStatus);
        } else {
            logger.info("Ignoring stale webhook retry result; deliveryId={}", delivery.id());
        }
    }

    private void markTerminal(
            DeliveryRecord delivery,
            UUID leaseToken,
            DeliveryStatus status,
            Integer responseStatus,
            String responseBody,
            String errorMessage,
            int durationMs) {
        boolean updated = repository.markTerminal(
                delivery.id(),
                leaseToken,
                status,
                responseStatus,
                responseBody,
                errorMessage,
                durationMs);
        if (!updated) {
            logger.info("Ignoring stale terminal webhook result; deliveryId={}", delivery.id());
        }
    }

    private static boolean containsHeaderControl(String value) {
        return value == null || value.indexOf('\r') >= 0 || value.indexOf('\n') >= 0;
    }

    private static int elapsedMillis(Instant started) {
        long elapsed = Duration.between(started, Instant.now()).toMillis();
        return (int) Math.max(0, Math.min(Integer.MAX_VALUE, elapsed));
    }
}
