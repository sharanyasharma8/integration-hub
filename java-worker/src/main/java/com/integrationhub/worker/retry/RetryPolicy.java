package com.integrationhub.worker.retry;

import java.util.concurrent.ThreadLocalRandom;
import org.springframework.stereotype.Component;

@Component
public class RetryPolicy {
    public long nextDelaySeconds(int attemptNumber, long baseSeconds, long maxSeconds) {
        if (attemptNumber < 1 || baseSeconds < 1 || maxSeconds < baseSeconds) {
            throw new IllegalArgumentException("Retry delay inputs are invalid.");
        }
        long ceiling = baseSeconds;
        for (int index = 1; index < attemptNumber && ceiling < maxSeconds; index++) {
            ceiling = Math.min(maxSeconds, ceiling > maxSeconds / 2 ? maxSeconds : ceiling * 2);
        }
        double jitter = ThreadLocalRandom.current().nextDouble(0.5, 1.5);
        long delay = Math.round(ceiling * jitter);
        return Math.max(1, Math.min(maxSeconds, delay));
    }

    public boolean isRetryableStatus(int statusCode) {
        return statusCode == 408 || statusCode == 425 || statusCode == 429
                || (statusCode >= 500 && statusCode <= 599);
    }
}
