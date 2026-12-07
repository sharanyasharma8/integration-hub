package com.integrationhub.worker.model;

public enum DeliveryStatus {
    FAILED("failed"),
    EXHAUSTED("exhausted");

    private final String databaseValue;

    DeliveryStatus(String databaseValue) {
        this.databaseValue = databaseValue;
    }

    public String databaseValue() {
        return databaseValue;
    }
}
