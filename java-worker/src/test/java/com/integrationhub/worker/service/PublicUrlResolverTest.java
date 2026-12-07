package com.integrationhub.worker.service;

import org.junit.jupiter.api.Test;

import java.net.InetAddress;

import static org.junit.jupiter.api.Assertions.*;

class PublicUrlResolverTest {
    private final PublicUrlResolver resolver = new PublicUrlResolver();

    @Test
    void rejectsLocalHostPrivateAndMetadataRanges() throws Exception {
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("http://localhost/hook", false));
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("http://127.0.0.1/hook", false));
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("http://10.0.0.8/hook", false));
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("http://169.254.169.254/latest/meta-data", false));
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("http://service.internal/hook", false));
    }

    @Test
    void rejectsIpv4MappedPrivateAddressesAndAcceptsMappedPublicAddresses() throws Exception {
        assertFalse(PublicUrlResolver.isGloballyRoutable(InetAddress.getByName("::ffff:127.0.0.1")));
        assertFalse(PublicUrlResolver.isGloballyRoutable(InetAddress.getByName("::ffff:10.1.2.3")));
        assertTrue(PublicUrlResolver.isGloballyRoutable(InetAddress.getByName("::ffff:93.184.216.34")));
    }

    @Test
    void validatesHttpsRequirementCredentialsAndFragments() {
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("http://93.184.216.34/hook", true));
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("https://user:pass@example.com/hook", false));
        assertThrows(IllegalArgumentException.class, () -> resolver.resolve("https://example.com/hook#fragment", false));
    }

    @Test
    void trailingDotHostIsNormalizedForBothRequestAuthorityAndDnsPinning() {
        java.net.URI original = java.net.URI.create("https://example.com.:8443/webhook?source=java");
        java.net.URI normalized = PublicUrlResolver.normalizedRequestUri(original, "example.com");
        assertEquals("https://example.com:8443/webhook?source=java", normalized.toString());
    }

    @Test
    void blocksLocalUseIpv6TranslationPrefix() throws Exception {
        assertFalse(PublicUrlResolver.isGloballyRoutable(InetAddress.getByName("64:ff9b:1::1")));
    }

    @Test
    void publicLiteralAddressCanBePinnedWithoutDnsLookup() throws Exception {
        ResolvedDestination resolved = resolver.resolve("https://93.184.216.34/webhook", true);
        assertEquals("93.184.216.34", resolved.hostname());
        assertEquals(443, resolved.port());
        assertEquals(1, resolved.addresses().size());
        assertTrue(PublicUrlResolver.isGloballyRoutable(InetAddress.getByName("93.184.216.34")));
    }
}
