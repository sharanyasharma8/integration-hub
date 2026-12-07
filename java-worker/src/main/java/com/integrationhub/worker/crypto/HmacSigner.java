package com.integrationhub.worker.crypto;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.HexFormat;

public final class HmacSigner {
    private static final String ALGORITHM = "HmacSHA256";

    private HmacSigner() {
    }

    public static String sign(byte[] body, String secret) {
        if (body == null || secret == null) {
            throw new IllegalArgumentException("Webhook body and signing secret are required.");
        }
        try {
            Mac mac = Mac.getInstance(ALGORITHM);
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), ALGORITHM));
            return HexFormat.of().formatHex(mac.doFinal(body));
        } catch (GeneralSecurityException ex) {
            throw new IllegalStateException("HMAC-SHA256 is unavailable.", ex);
        }
    }

    public static boolean verify(byte[] body, String secret, String signature) {
        if (signature == null || !signature.matches("[0-9a-f]{64}")) {
            return false;
        }
        byte[] expected = HexFormat.of().parseHex(sign(body, secret));
        byte[] supplied = HexFormat.of().parseHex(signature);
        return MessageDigest.isEqual(expected, supplied);
    }
}
