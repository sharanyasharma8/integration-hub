package com.integrationhub.worker.http;

import java.net.InetAddress;
import java.net.URI;
import java.util.List;

public record ValidatedWebhookUrl(URI uri, String hostname, int port, List<InetAddress> addresses) {
    public ValidatedWebhookUrl {
        addresses = List.copyOf(addresses);
    }
}
