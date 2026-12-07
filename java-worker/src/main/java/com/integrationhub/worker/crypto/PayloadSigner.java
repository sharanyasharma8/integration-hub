package com.integrationhub.worker.crypto;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.HexFormat;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

public final class PayloadSigner {
    private PayloadSigner() {
    }

    public static String signBody(byte[] body, String secret) {
        if (body == null || secret == null) {
            throw new IllegalArgumentException("Webhook body and signing secret are required.");
        }
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(body));
        } catch (GeneralSecurityException exception) {
            throw new IllegalStateException("HMAC-SHA256 is unavailable in this Java runtime.", exception);
        }
    }
}
