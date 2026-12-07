package com.integrationhub.worker.service;

import com.integrationhub.worker.config.WorkerSettings;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class RetryPolicyTest {
    private static WorkerSettings settings() {
        return new WorkerSettings(
                true, 1000, 5, 5, 300, 10, 4096, 5, 10, 3600,
                "development", "postgresql://u:p@localhost:5432/db",
                "", "[]", "");
    }

    @Test
    void retriesOnlyTransientHttpStatuses() {
        RetryPolicy policy = new RetryPolicy(settings());
        assertTrue(policy.isRetryableStatus(408));
        assertTrue(policy.isRetryableStatus(425));
        assertTrue(policy.isRetryableStatus(429));
        assertTrue(policy.isRetryableStatus(500));
        assertTrue(policy.isRetryableStatus(599));
        assertFalse(policy.isRetryableStatus(301));
        assertFalse(policy.isRetryableStatus(400));
        assertFalse(policy.isRetryableStatus(404));
        assertFalse(policy.isRetryableStatus(600));
    }

    @Test
    void retryDelayIsBoundedAndAttemptsAreCapped() {
        RetryPolicy policy = new RetryPolicy(settings());
        assertTrue(policy.hasAttemptsRemaining(4));
        assertFalse(policy.hasAttemptsRemaining(5));
        for (int i = 0; i < 50; i++) {
            int delay = policy.nextDelaySeconds(1);
            assertTrue(delay >= 5 && delay <= 15);
        }
        assertTrue(policy.nextDelaySeconds(20) <= 3600);
    }
}
