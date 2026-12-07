package com.integrationhub.worker.service;

import com.integrationhub.worker.config.WorkerSettings;
import com.integrationhub.worker.model.ClaimedDelivery;
import com.integrationhub.worker.repository.DeliveryRepository;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.*;

@Component
public class DeliveryPoller {
    private static final Logger logger = LoggerFactory.getLogger(DeliveryPoller.class);
    private final WorkerSettings settings;
    private final DeliveryRepository repository;
    private final DeliveryProcessor processor;
    private final ExecutorService deliveryExecutor;

    public DeliveryPoller(
            WorkerSettings settings,
            DeliveryRepository repository,
            DeliveryProcessor processor) {
        this.settings = settings;
        this.repository = repository;
        this.processor = processor;
        this.deliveryExecutor = Executors.newFixedThreadPool(
                settings.processingConcurrency(),
                Thread.ofPlatform().name("integrationhub-delivery-", 0).factory());
    }

    @Scheduled(fixedDelayString = "${worker.poll-interval-ms:1000}")
    public void poll() {
        if (!settings.enabled()) {
            return;
        }
        try {
            List<ClaimedDelivery> claimed = repository.claimBatch(settings.batchSize(), settings.leaseSeconds());
            List<Future<?>> futures = new ArrayList<>();
            for (ClaimedDelivery delivery : claimed) {
                futures.add(deliveryExecutor.submit(() -> processOne(delivery)));
            }
            for (Future<?> future : futures) {
                try {
                    future.get();
                } catch (InterruptedException ex) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException("Delivery polling interrupted during shutdown.");
                } catch (ExecutionException ex) {
                    logger.error("A delivery task failed outside its processing boundary.", ex.getCause());
                }
            }
        } catch (RuntimeException ex) {
            logger.error("Java delivery polling cycle failed", ex);
        }
    }

    private void processOne(ClaimedDelivery delivery) {
        try {
            processor.process(delivery);
        } catch (RuntimeException ex) {
            logger.error("Delivery processing failed for delivery {}", delivery.id(), ex);
        }
    }

    @PreDestroy
    public void shutdown() {
        deliveryExecutor.shutdown();
        try {
            if (!deliveryExecutor.awaitTermination(settings.deliveryTimeoutSeconds() + 5L, TimeUnit.SECONDS)) {
                deliveryExecutor.shutdownNow();
            }
        } catch (InterruptedException ex) {
            deliveryExecutor.shutdownNow();
            Thread.currentThread().interrupt();
        }
    }
}
