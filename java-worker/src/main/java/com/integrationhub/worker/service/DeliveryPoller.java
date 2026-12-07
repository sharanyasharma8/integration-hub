package com.integrationhub.worker.service;

import com.integrationhub.worker.config.WorkerSettings;
import com.integrationhub.worker.model.ClaimedDelivery;
import com.integrationhub.worker.repository.DeliveryRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.List;

@Component
public class DeliveryPoller {
    private static final Logger logger = LoggerFactory.getLogger(DeliveryPoller.class);
    private final WorkerSettings settings;
    private final DeliveryRepository repository;
    private final DeliveryProcessor processor;

    public DeliveryPoller(
            WorkerSettings settings,
            DeliveryRepository repository,
            DeliveryProcessor processor) {
        this.settings = settings;
        this.repository = repository;
        this.processor = processor;
    }

    @Scheduled(fixedDelayString = "${worker.poll-interval-ms:1000}")
    public void poll() {
        if (!settings.enabled()) {
            return;
        }
        try {
            List<ClaimedDelivery> claimed = repository.claimBatch(settings.batchSize(), settings.leaseSeconds());
            for (ClaimedDelivery delivery : claimed) {
                try {
                    processor.process(delivery);
                } catch (RuntimeException ex) {
                    logger.error("Delivery processing failed for delivery {}", delivery.id(), ex);
                }
            }
        } catch (RuntimeException ex) {
            logger.error("Java delivery polling cycle failed", ex);
        }
    }
}
