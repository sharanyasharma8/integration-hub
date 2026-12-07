package com.integrationhub.worker.service;

import java.net.InetAddress;
import java.net.URI;
import java.util.List;

public record ResolvedDestination(URI uri, String hostname, int port, List<InetAddress> addresses) {
    public ResolvedDestination {
        addresses = List.copyOf(addresses);
    }
}
