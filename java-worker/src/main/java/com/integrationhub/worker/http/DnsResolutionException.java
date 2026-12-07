package com.integrationhub.worker.http;

import java.io.IOException;

public class DnsResolutionException extends IOException {
    public DnsResolutionException(String message, Throwable cause) {
        super(message, cause);
    }
}
