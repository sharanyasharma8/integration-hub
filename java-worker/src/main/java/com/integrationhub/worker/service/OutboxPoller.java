package com.integrationhub.worker.service;

import com.integrationhub.worker.config.WorkerProperties;
import com.integrationhub.worker.repository.DeliveryRepository;
import java.util.List;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.task.TaskExecutor;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.core.task.TaskRejectedException;

@Component
@ConditionalOnProperty(prefix = "worker", name = "enabled", havingValue = "true")
public class OutboxPoller {
    private static final Logger logger = LoggerFactory.getLogger(OutboxPoller.class);

    private final DeliveryRepository repository;
    private final DeliveryProcessor processor;
    private final WorkerProperties properties;
    private final TaskExecutor executor;

    public OutboxPoller(
            DeliveryRepository repository,
            DeliveryProcessor processor,
            WorkerProperties properties,
            @Qualifier("deliveryExecutor") TaskExecutor executor) {
        this.repository = repository;
        this.processor = processor;
        this.properties = properties;
        this.executor = executor;
        this.properties.validate();
        logger.info(
                "Java delivery worker enabled; batchSize={}, maxConcurrency={}, leaseSeconds={}",
                properties.getBatchSize(),
                properties.getMaxConcurrency(),
                properties.getProcessingLeaseSeconds());
    }

    @Scheduled(fixedDelayString = "${worker.poll-interval-ms:1000}")
    public void poll() {
        List<UUID> candidates = repository.findDueCandidates(
                properties.getBatchSize(),
                properties.getProcessingLeaseSeconds());
        for (UUID deliveryId : candidates) {
            UUID leaseToken = repository.claimForProcessing(
                    deliveryId,
                    properties.getProcessingLeaseSeconds());
            if (leaseToken == null) {
                continue;
            }
            try {
                executor.execute(() -> {
                    try {
                        processor.process(deliveryId, leaseToken);
                    } catch (Exception exception) {
                        // Keep the lease until expiry. An outbound send may already
                        // have reached the receiver, so immediate release could duplicate it.
                        logger.error("Webhook delivery worker failed; deliveryId={}", deliveryId, exception);
                    }
                });
            } catch (TaskRejectedException exception) {
                repository.releaseClaim(deliveryId, leaseToken);
                logger.warn("Java delivery executor is saturated; claim released; deliveryId={}", deliveryId);
            }
        }
    }
}
