package com.integrationhub.worker.http;

import com.integrationhub.worker.service.ResolvedDestination;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class PinnedWebhookHttpClientTest {
    private HttpServer server;
    private int port;
    private final PinnedWebhookHttpClient client = new PinnedWebhookHttpClient();

    @BeforeEach
    void startServer() throws Exception {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0), 0);
        port = server.getAddress().getPort();
    }

    @AfterEach
    void stopServer() {
        if (server != null) {
            server.stop(0);
        }
    }

    @Test
    void sendsTheExactSignedBytesAndBoundsTheCapturedResponse() throws Exception {
        byte[] requestBody = "{\"event\":\"order.paid\",\"amount\":250}".getBytes(StandardCharsets.UTF_8);
        AtomicReference<byte[]> receivedBody = new AtomicReference<>();
        AtomicReference<String> receivedSignature = new AtomicReference<>();
        AtomicReference<String> receivedEventId = new AtomicReference<>();

        server.createContext("/hook", exchange -> {
            receivedBody.set(exchange.getRequestBody().readAllBytes());
            receivedSignature.set(exchange.getRequestHeaders().getFirst("X-IntegrationHub-Signature"));
            receivedEventId.set(exchange.getRequestHeaders().getFirst("X-IntegrationHub-Event-ID"));
            byte[] response = "response-body-longer-than-limit".getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(202, response.length);
            try (var output = exchange.getResponseBody()) {
                output.write(response);
            }
        });
        server.start();

        String eventId = "018f5b8a-7c2d-7e31-9a42-3e3f01d9c0a1";
        ResolvedDestination destination = destination("/hook");
        PinnedWebhookHttpClient.HttpResult response = client.post(
                destination,
                requestBody,
                "c".repeat(64),
                "order.paid",
                "delivery-123",
                eventId,
                3,
                8
        );

        assertEquals(202, response.statusCode());
        assertEquals("response", response.responseBody());
        assertArrayEquals(requestBody, receivedBody.get());
        assertEquals("c".repeat(64), receivedSignature.get());
        assertEquals(eventId, receivedEventId.get());
    }

    @Test
    void doesNotFollowRedirectsToASecondHostname() throws Exception {
        AtomicBoolean redirectTargetCalled = new AtomicBoolean(false);
        server.createContext("/redirect", exchange -> {
            exchange.getResponseHeaders().add("Location", "http://other-host.test:" + port + "/target");
            exchange.sendResponseHeaders(302, -1);
            exchange.close();
        });
        server.createContext("/target", exchange -> {
            redirectTargetCalled.set(true);
            exchange.sendResponseHeaders(204, -1);
            exchange.close();
        });
        server.start();

        PinnedWebhookHttpClient.HttpResult response = client.post(
                destination("/redirect"),
                "{}".getBytes(StandardCharsets.UTF_8),
                "d".repeat(64),
                "redirect.test",
                "delivery-redirect",
                "event-redirect",
                3,
                32
        );

        assertEquals(302, response.statusCode());
        assertFalse(redirectTargetCalled.get());
    }

    private ResolvedDestination destination(String path) throws Exception {
        return new ResolvedDestination(
                URI.create("http://delivery-host.test:" + port + path),
                "delivery-host.test",
                port,
                List.of(InetAddress.getByName("127.0.0.1"))
        );
    }
}
