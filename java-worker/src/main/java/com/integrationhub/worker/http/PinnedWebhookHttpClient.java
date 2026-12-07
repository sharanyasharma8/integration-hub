package com.integrationhub.worker.http;

import java.io.IOException;
import java.io.InputStream;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.apache.hc.client5.http.DnsResolver;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.impl.classic.CloseableHttpClient;
import org.apache.hc.client5.http.impl.classic.HttpClients;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.client5.http.classic.methods.HttpPost;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.io.entity.ByteArrayEntity;
import org.apache.hc.core5.util.Timeout;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class PinnedWebhookHttpClient implements WebhookHttpClient {
    private final int timeoutSeconds;
    private final int maxResponseBytes;

    public PinnedWebhookHttpClient(
            @Value("${worker.delivery-timeout-seconds:10}") int timeoutSeconds,
            @Value("${worker.response-body-max-bytes:4096}") int maxResponseBytes) {
        this.timeoutSeconds = timeoutSeconds;
        this.maxResponseBytes = maxResponseBytes;
    }

    @Override
    public HttpDeliveryResponse post(
            ValidatedWebhookUrl target, byte[] body, Map<String, String> headers) throws IOException {
        DnsResolver pinnedResolver = requestedHost -> {
            if (!requestedHost.equalsIgnoreCase(target.hostname())) {
                throw new UnknownHostException("Unexpected hostname requested by the pinned HTTP client.");
            }
            return target.addresses().toArray(java.net.InetAddress[]::new);
        };

        ConnectionConfig connectionConfig = ConnectionConfig.custom()
                .setConnectTimeout(Timeout.ofSeconds(timeoutSeconds))
                .build();
        var connectionManager = PoolingHttpClientConnectionManagerBuilder.create()
                .setDnsResolver(pinnedResolver)
                .setDefaultConnectionConfig(connectionConfig)
                .build();
        RequestConfig requestConfig = RequestConfig.custom()
                .setConnectionRequestTimeout(Timeout.ofSeconds(timeoutSeconds))
                .setResponseTimeout(Timeout.ofSeconds(timeoutSeconds))
                .build();

        try (CloseableHttpClient client = HttpClients.custom()
                .setConnectionManager(connectionManager)
                .disableAutomaticRetries()
                .disableRedirectHandling()
                .disableCookieManagement()
                .build()) {
            HttpPost request = new HttpPost(target.uri());
            request.setConfig(requestConfig);
            request.setEntity(new ByteArrayEntity(body, ContentType.APPLICATION_JSON));
            headers.forEach(request::setHeader);

            return client.execute(request, response -> {
                String responseBody = "";
                if (response.getEntity() != null) {
                    try (InputStream input = response.getEntity().getContent()) {
                        byte[] snippet = input.readNBytes(maxResponseBytes);
                        responseBody = new String(snippet, StandardCharsets.UTF_8);
                    }
                }
                return new HttpDeliveryResponse(response.getCode(), responseBody);
            });
        }
    }
}
