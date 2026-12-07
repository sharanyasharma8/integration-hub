package com.integrationhub.worker.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.core.task.TaskExecutor;

@Configuration
public class DeliveryExecutorConfiguration {
    @Bean(name = "deliveryExecutor")
    public TaskExecutor deliveryExecutor(WorkerProperties properties) {
        properties.validate();
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(properties.getMaxConcurrency());
        executor.setMaxPoolSize(properties.getMaxConcurrency());
        executor.setQueueCapacity(properties.getMaxConcurrency());
        executor.setThreadNamePrefix("webhook-delivery-");
        executor.setWaitForTasksToCompleteOnShutdown(true);
        executor.setAwaitTerminationSeconds(properties.getProcessingLeaseSeconds() / 2);
        executor.initialize();
        return executor;
    }
}
