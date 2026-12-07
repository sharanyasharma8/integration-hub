package com.integrationhub.worker.http;

import java.io.IOException;
import java.util.Map;

public interface WebhookHttpClient {
    HttpDeliveryResponse post(ValidatedWebhookUrl target, byte[] body, Map<String, String> headers)
            throws IOException;

    record HttpDeliveryResponse(int statusCode, String responseBody) {
    }
}
