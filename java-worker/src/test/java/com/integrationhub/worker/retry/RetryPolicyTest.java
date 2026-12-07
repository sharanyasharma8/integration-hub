package com.integrationhub.worker.retry;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class RetryPolicyTest {
    private final RetryPolicy policy = new RetryPolicy();

    @Test
    void retriesOnlyTheDocumentedTransientStatuses() {
        assertTrue(policy.isRetryableStatus(408));
        assertTrue(policy.isRetryableStatus(425));
        assertTrue(policy.isRetryableStatus(429));
        assertTrue(policy.isRetryableStatus(500));
        assertTrue(policy.isRetryableStatus(599));
        assertFalse(policy.isRetryableStatus(301));
        assertFalse(policy.isRetryableStatus(400));
        assertFalse(policy.isRetryableStatus(404));
    }

    @Test
    void retryDelayIsBoundedByTheExponentialCeilingAndMaximum() {
        for (int attempt = 1; attempt <= 12; attempt++) {
            long delay = policy.nextDelaySeconds(attempt, 10, 120);
            long ceiling = Math.min(120, 10L << Math.min(attempt - 1, 30));
            assertTrue(delay >= 1);
            assertTrue(delay <= 120);
            assertTrue(delay <= ceiling * 1.5 + 1);
        }
    }
}
