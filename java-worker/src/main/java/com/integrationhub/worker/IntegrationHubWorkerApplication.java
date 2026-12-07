package com.integrationhub.worker;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
public class IntegrationHubWorkerApplication {
    public static void main(String[] args) {
        SpringApplication.run(IntegrationHubWorkerApplication.class, args);
    }
}
