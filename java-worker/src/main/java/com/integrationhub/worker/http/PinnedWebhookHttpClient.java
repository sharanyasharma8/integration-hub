package com.integrationhub.worker.http;

import com.integrationhub.worker.service.ResolvedDestination;
import org.apache.hc.client5.http.DnsResolver;
import org.apache.hc.client5.http.classic.methods.HttpPost;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.impl.classic.CloseableHttpClient;
import org.apache.hc.client5.http.impl.classic.HttpClients;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManager;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.io.entity.ByteArrayEntity;
import org.apache.hc.core5.util.Timeout;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.InputStream;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.List;
import java.util.Locale;

@Component
public class PinnedWebhookHttpClient {
    public HttpResult post(
            ResolvedDestination destination,
            byte[] body,
            String signature,
            String eventType,
            String deliveryId,
            String eventId,
            int timeoutSeconds,
            int maxResponseBytes) throws IOException {
        DnsResolver pinnedResolver = new DnsResolver() {
            @Override
            public InetAddress[] resolve(String host) throws UnknownHostException {
                if (!destination.hostname().equalsIgnoreCase(host)) {
                    throw new UnknownHostException("Unexpected DNS lookup for webhook connection.");
                }
                return destination.addresses().toArray(InetAddress[]::new);
            }

            @Override
            public String resolveCanonicalHostname(String host) {
                return host;
            }
        };

        ConnectionConfig connectionConfig = ConnectionConfig.custom()
                .setConnectTimeout(Timeout.ofSeconds(timeoutSeconds))
                .build();
        PoolingHttpClientConnectionManager manager = PoolingHttpClientConnectionManagerBuilder.create()
                .setDnsResolver(pinnedResolver)
                .setDefaultConnectionConfig(connectionConfig)
                .build();
        RequestConfig requestConfig = RequestConfig.custom()
                .setConnectionRequestTimeout(Timeout.ofSeconds(timeoutSeconds))
                .setResponseTimeout(Timeout.ofSeconds(timeoutSeconds))
                .build();

        try (CloseableHttpClient client = HttpClients.custom()
                .setConnectionManager(manager)
                .setDefaultRequestConfig(requestConfig)
                .disableRedirectHandling()
                .disableAutomaticRetries()
                .build()) {
            HttpPost request = new HttpPost(destination.uri());
            request.setEntity(new ByteArrayEntity(body, ContentType.APPLICATION_JSON));
            request.setHeader("X-IntegrationHub-Signature", signature);
            request.setHeader("X-IntegrationHub-Event", eventType);
            request.setHeader("X-IntegrationHub-Delivery-Id", deliveryId);
            request.setHeader("X-IntegrationHub-Event-ID", eventId);

            return client.execute(request, response -> {
                int status = response.getCode();
                byte[] responseBody = new byte[0];
                if (response.getEntity() != null) {
                    try (InputStream input = response.getEntity().getContent()) {
                        responseBody = input.readNBytes(maxResponseBytes);
                    }
                }
                return new HttpResult(status, new String(responseBody, java.nio.charset.StandardCharsets.UTF_8));
            });
        } finally {
            manager.close();
        }
    }

    public record HttpResult(int statusCode, String responseBody) {
    }
}
