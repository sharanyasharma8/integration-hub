package com.integrationhub.worker;

import com.integrationhub.worker.config.WorkerProperties;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
@EnableConfigurationProperties(WorkerProperties.class)
public class IntegrationHubWorkerApplication {
    public static void main(String[] args) {
        SpringApplication.run(IntegrationHubWorkerApplication.class, args);
    }
}
