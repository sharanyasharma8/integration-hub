package com.integrationhub.worker.service;

import com.integrationhub.worker.config.WorkerSettings;
import com.integrationhub.worker.crypto.HmacSigner;
import com.integrationhub.worker.crypto.WebhookSecretDecryptor;
import com.integrationhub.worker.http.PinnedWebhookHttpClient;
import com.integrationhub.worker.model.ClaimedDelivery;
import com.integrationhub.worker.repository.DeliveryRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.Set;

@Component
public class DeliveryProcessor {
    private static final Logger logger = LoggerFactory.getLogger(DeliveryProcessor.class);
    private static final Set<Integer> SUPPORTED_PAYLOAD_FORMATS = Set.of(1, 2);

    private final DeliveryRepository repository;
    private final WorkerSettings settings;
    private final RetryPolicy retryPolicy;
    private final PublicUrlResolver urlResolver;
    private final PinnedWebhookHttpClient httpClient;

    public DeliveryProcessor(
            DeliveryRepository repository,
            WorkerSettings settings,
            RetryPolicy retryPolicy,
            PublicUrlResolver urlResolver,
            PinnedWebhookHttpClient httpClient) {
        this.repository = repository;
        this.settings = settings;
        this.retryPolicy = retryPolicy;
        this.urlResolver = urlResolver;
        this.httpClient = httpClient;
    }

    public void process(ClaimedDelivery delivery) {
        Instant started = Instant.now();
        if (!SUPPORTED_PAYLOAD_FORMATS.contains(delivery.payloadFormatVersion())) {
            terminal(delivery, "Unsupported webhook payload format version.", started);
            return;
        }
        if (delivery.payloadBody().length == 0) {
            terminal(delivery, "Persisted webhook request body is empty.", started);
            return;
        }
        if (!delivery.webhookActive()) {
            persistFailure(delivery, "failed", null, null, "Webhook is inactive.", elapsedMs(started), null);
            return;
        }

        final ResolvedDestination destination;
        try {
            destination = urlResolver.resolve(delivery.targetUrl(), settings.isProduction());
        } catch (java.net.UnknownHostException ex) {
            retry(delivery, null, null, "Webhook DNS resolution failed.", elapsedMs(started));
            return;
        } catch (IllegalArgumentException ex) {
            terminal(delivery, "Webhook destination rejected by security policy.", started);
            return;
        } catch (IOException ex) {
            retry(delivery, null, null, "Webhook DNS resolution failed.", elapsedMs(started));
            return;
        }

        final String secret;
        try {
            secret = WebhookSecretDecryptor.decrypt(
                    delivery.encryptedSigningSecret(), delivery.webhookId(),
                    settings.fernetKeys(), settings.aesGcmKeys(), settings.isProduction());
        } catch (IllegalArgumentException ex) {
            terminal(delivery, "Webhook signing secret could not be decrypted.", started);
            return;
        }

        final PinnedWebhookHttpClient.HttpResult response;
        try {
            byte[] body = delivery.payloadBody();
            String signature = HmacSigner.sign(body, secret);
            response = httpClient.post(
                    destination, body, signature, delivery.eventType(),
                    delivery.id().toString(), delivery.eventId().toString(),
                    settings.deliveryTimeoutSeconds(), settings.responseBodyMaxBytes());
        } catch (IOException ex) {
            retry(delivery, null, null, "Network delivery failed.", elapsedMs(started));
            return;
        }

        int status = response.statusCode();
        int durationMs = elapsedMs(started);
        if (status >= 200 && status < 300) {
            boolean recorded = repository.markSuccess(
                    delivery, status, bounded(response.responseBody()), durationMs);
            if (!recorded) {
                logger.info("Ignoring stale Java webhook success result for delivery {}", delivery.id());
            }
            return;
        }
        boolean retryable = retryPolicy.isRetryableStatus(status);
        if (retryable && retryPolicy.hasAttemptsRemaining(delivery.attemptNumber())) {
            retry(delivery, status, bounded(response.responseBody()),
                    "Webhook receiver returned a retryable HTTP response.", durationMs);
        } else {
            String resultStatus = retryable ? "exhausted" : "failed";
            persistFailure(delivery, resultStatus, status, bounded(response.responseBody()),
                    "Webhook receiver returned a non-success HTTP response.", durationMs, null);
        }
    }

    private void retry(
            ClaimedDelivery delivery,
            Integer status,
            String body,
            String message,
            int durationMs) {
        if (!retryPolicy.hasAttemptsRemaining(delivery.attemptNumber())) {
            persistFailure(delivery, "exhausted", status, body, message, durationMs, null);
            return;
        }
        int delay = retryPolicy.nextDelaySeconds(delivery.attemptNumber());
        persistFailure(delivery, "failed", status, body, message, durationMs,
                Instant.now().plusSeconds(delay));
    }

    private void terminal(ClaimedDelivery delivery, String message, Instant started) {
        persistFailure(delivery, "exhausted", null, null, message, elapsedMs(started), null);
    }

    private void persistFailure(
            ClaimedDelivery delivery,
            String status,
            Integer responseCode,
            String responseSnippet,
            String errorMessage,
            int durationMs,
            Instant nextRetryAt) {
        boolean recorded = repository.markFailure(
                delivery, status, responseCode, responseSnippet, errorMessage, durationMs, nextRetryAt);
        if (!recorded) {
            logger.info("Ignoring stale Java webhook failure result for delivery {}", delivery.id());
        }
    }

    private static int elapsedMs(Instant started) {
        return (int) Math.min(Integer.MAX_VALUE, Duration.between(started, Instant.now()).toMillis());
    }

    private String bounded(String value) {
        if (value == null || value.length() <= settings.responseBodyMaxBytes()) {
            return value;
        }
        return value.substring(0, settings.responseBodyMaxBytes());
    }
}
