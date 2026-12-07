package com.integrationhub.worker.crypto;

public class SecretDecryptionException extends Exception {
    public SecretDecryptionException(String message) {
        super(message);
    }

    public SecretDecryptionException(String message, Throwable cause) {
        super(message, cause);
    }
}
