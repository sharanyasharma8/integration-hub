package com.integrationhub.worker.service;

import com.integrationhub.worker.config.WorkerSettings;
import org.springframework.stereotype.Component;

import java.util.concurrent.ThreadLocalRandom;

@Component
public class RetryPolicy {
    private final WorkerSettings settings;

    public RetryPolicy(WorkerSettings settings) {
        this.settings = settings;
    }

    public boolean isRetryableStatus(int statusCode) {
        return statusCode == 408 || statusCode == 425 || statusCode == 429
                || (statusCode >= 500 && statusCode <= 599);
    }

    public boolean hasAttemptsRemaining(int attemptNumber) {
        return attemptNumber < settings.maxRetryAttempts();
    }

    public int nextDelaySeconds(int attemptNumber) {
        int exponent = Math.max(0, Math.min(attemptNumber - 1, 30));
        long unjittered = Math.min(
                settings.retryMaxDelaySeconds(),
                (long) settings.retryBaseDelaySeconds() * (1L << exponent)
        );
        double jittered = unjittered * ThreadLocalRandom.current().nextDouble(0.5, 1.5);
        return (int) Math.max(1, Math.min(settings.retryMaxDelaySeconds(), Math.round(jittered)));
    }
}
