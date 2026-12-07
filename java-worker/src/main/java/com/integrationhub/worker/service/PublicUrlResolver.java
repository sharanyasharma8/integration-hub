package com.integrationhub.worker.service;

import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.InetAddress;
import java.net.URI;
import java.net.UnknownHostException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

@Component
public class PublicUrlResolver {
    private static final String[] BLOCKED_SUFFIXES = {
            ".localhost", ".local", ".internal", ".lan", ".home.arpa"
    };
    private static final String[] BLOCKED_CIDRS = {
            "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
            "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
            "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15",
            "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
            "::/128", "::1/128", "64:ff9b::/96", "64:ff9b:1::/48",
            "100::/64", "2001:db8::/32", "2001::/23", "2002::/16",
            "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8"
    };

    public ResolvedDestination resolve(String target, boolean requireHttps) throws IOException {
        final URI uri;
        try {
            uri = URI.create(target);
        } catch (IllegalArgumentException ex) {
            throw new IllegalArgumentException("Webhook URL is malformed.");
        }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (!"http".equals(scheme) && !"https".equals(scheme)) {
            throw new IllegalArgumentException("Webhook URL must use HTTP or HTTPS.");
        }
        if (requireHttps && !"https".equals(scheme)) {
            throw new IllegalArgumentException("Webhook destinations must use HTTPS in production.");
        }
        if (uri.getHost() == null || uri.getRawUserInfo() != null || uri.getFragment() != null) {
            throw new IllegalArgumentException("Webhook URL must have a hostname and no embedded credentials or fragment.");
        }

        String host = stripBrackets(uri.getHost()).stripTrailing();
        if (host.endsWith(".")) {
            host = host.substring(0, host.length() - 1);
        }
        String normalizedHost = host.toLowerCase(Locale.ROOT);
        if (normalizedHost.isBlank() || normalizedHost.equals("localhost") || normalizedHost.contains("%")) {
            throw new IllegalArgumentException("Local or scoped webhook hostnames are not allowed.");
        }
        for (String suffix : BLOCKED_SUFFIXES) {
            if (normalizedHost.endsWith(suffix)) {
                throw new IllegalArgumentException("Local or scoped webhook hostnames are not allowed.");
            }
        }

        int port = uri.getPort() == -1 ? ("https".equals(scheme) ? 443 : 80) : uri.getPort();
        if (port < 1 || port > 65535) {
            throw new IllegalArgumentException("Webhook URL port is invalid.");
        }

        InetAddress[] resolved = InetAddress.getAllByName(normalizedHost);
        if (resolved.length == 0) {
            throw new UnknownHostException("Webhook hostname did not resolve.");
        }
        List<InetAddress> publicAddresses = new ArrayList<>();
        for (InetAddress address : resolved) {
            if (!isGloballyRoutable(address)) {
                throw new IllegalArgumentException("Webhook destination resolved to a non-public IP address.");
            }
            publicAddresses.add(address);
        }

        // Use the same canonical host for DNS pinning, HTTP authority and TLS
        // hostname verification. In particular, an allowed trailing dot must
        // not reintroduce a second resolver name in the HTTP client.
        String authorityHost = normalizedHost.contains(":")
                ? "[" + normalizedHost + "]"
                : normalizedHost;
        StringBuilder normalizedUrl = new StringBuilder(scheme).append("://").append(authorityHost);
        if (uri.getPort() != -1) {
            normalizedUrl.append(':').append(uri.getPort());
        }
        String rawPath = uri.getRawPath();
        normalizedUrl.append(rawPath == null || rawPath.isEmpty() ? "/" : rawPath);
        if (uri.getRawQuery() != null) {
            normalizedUrl.append('?').append(uri.getRawQuery());
        }
        URI requestUri = URI.create(normalizedUrl.toString());
        return new ResolvedDestination(requestUri, normalizedHost, port, publicAddresses);
    }

    static boolean isGloballyRoutable(InetAddress address) {
        if (address.isAnyLocalAddress() || address.isLoopbackAddress()
                || address.isLinkLocalAddress() || address.isSiteLocalAddress()
                || address.isMulticastAddress()) {
            return false;
        }
        byte[] bytes = address.getAddress();
        if (isIpv4MappedIpv6(bytes)) {
            bytes = java.util.Arrays.copyOfRange(bytes, 12, 16);
        }
        for (String cidr : BLOCKED_CIDRS) {
            if (matchesCidr(bytes, cidr)) {
                return false;
            }
        }
        return true;
    }

    private static boolean matchesCidr(byte[] address, String cidr) {
        try {
            String[] pieces = cidr.split("/", 2);
            byte[] network = InetAddress.getByName(pieces[0]).getAddress();
            if (network.length != address.length) {
                return false;
            }
            int prefix = Integer.parseInt(pieces[1]);
            int fullBytes = prefix / 8;
            int remainingBits = prefix % 8;
            for (int i = 0; i < fullBytes; i++) {
                if (network[i] != address[i]) {
                    return false;
                }
            }
            if (remainingBits == 0) {
                return true;
            }
            int mask = 0xff << (8 - remainingBits);
            return (network[fullBytes] & mask) == (address[fullBytes] & mask);
        } catch (IOException | NumberFormatException ex) {
            throw new IllegalStateException("Invalid internal IP range configuration.", ex);
        }
    }

    private static boolean isIpv4MappedIpv6(byte[] address) {
        if (address.length != 16) {
            return false;
        }
        for (int i = 0; i < 10; i++) {
            if (address[i] != 0) {
                return false;
            }
        }
        return address[10] == (byte) 0xff && address[11] == (byte) 0xff;
    }

    private static String stripBrackets(String value) {
        if (value.startsWith("[") && value.endsWith("]")) {
            return value.substring(1, value.length() - 1);
        }
        return value;
    }
}
