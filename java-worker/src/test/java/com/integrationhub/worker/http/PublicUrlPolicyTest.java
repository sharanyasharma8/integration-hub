package com.integrationhub.worker.http;

import static org.junit.jupiter.api.Assertions.assertThrows;

import org.junit.jupiter.api.Test;

class PublicUrlPolicyTest {
    private final PublicUrlPolicy policy = new PublicUrlPolicy();

    @Test
    void rejectsLoopbackPrivateAndLocalDestinations() {
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("http://127.0.0.1/hook", false));
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("http://[::1]/hook", false));
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("http://service.localhost/hook", false));
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("http://10.0.0.10/hook", false));
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("http://[fd00::1]/hook", false));
    }

    @Test
    void rejectsEmbeddedCredentialsFragmentsAndProductionHttp() {
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("https://user:pass@example.com/hook", false));
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("https://example.com/hook#fragment", false));
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("http://example.com/hook", true));
        assertThrows(IllegalArgumentException.class,
                () -> policy.validateAndResolve("file:///etc/passwd", false));
    }
}
