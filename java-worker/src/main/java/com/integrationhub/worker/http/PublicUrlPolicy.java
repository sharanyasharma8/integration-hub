package com.integrationhub.worker.http;

import java.net.IDN;
import java.net.Inet4Address;
import java.net.Inet6Address;
import java.net.InetAddress;
import java.net.URI;
import java.net.UnknownHostException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import org.springframework.stereotype.Component;

@Component
public class PublicUrlPolicy {
    private static final List<String> BLOCKED_SUFFIXES =
            List.of(".localhost", ".local", ".internal", ".lan", ".home.arpa");

    public ValidatedWebhookUrl validateAndResolve(String rawUrl, boolean requireHttps)
            throws DnsResolutionException {
        final URI uri;
        try {
            uri = URI.create(rawUrl);
        } catch (IllegalArgumentException exception) {
            throw new IllegalArgumentException("Webhook URL is malformed.", exception);
        }
        String scheme = uri.getScheme();
        String rawHost = uri.getHost();
        if (scheme == null || rawHost == null
                || !(scheme.equalsIgnoreCase("http") || scheme.equalsIgnoreCase("https"))) {
            throw new IllegalArgumentException("Webhook URL must use HTTP or HTTPS and include a hostname.");
        }
        if (requireHttps && !scheme.equalsIgnoreCase("https")) {
            throw new IllegalArgumentException("Webhook destinations must use HTTPS in production.");
        }
        if (uri.getRawUserInfo() != null || uri.getRawFragment() != null) {
            throw new IllegalArgumentException("Webhook URL must not include credentials or a fragment.");
        }
        int port = uri.getPort();
        if (port == 0 || port > 65_535) {
            throw new IllegalArgumentException("Webhook URL port is invalid.");
        }

        String hostname = rawHost;
        if (hostname.startsWith("[") && hostname.endsWith("]")) {
            hostname = hostname.substring(1, hostname.length() - 1);
        }
        if (hostname.indexOf('%') >= 0) {
            throw new IllegalArgumentException("Scoped IP addresses are not allowed as webhook destinations.");
        }
        try {
            if (!hostname.contains(":")) {
                hostname = IDN.toASCII(hostname, IDN.USE_STD3_ASCII_RULES);
            }
        } catch (IllegalArgumentException exception) {
            throw new IllegalArgumentException("Webhook hostname is invalid.", exception);
        }
        hostname = hostname.replaceAll("\\.$", "").toLowerCase(Locale.ROOT);
        if (hostname.isBlank() || hostname.equals("localhost")
                || BLOCKED_SUFFIXES.stream().anyMatch(hostname::endsWith)) {
            throw new IllegalArgumentException("Local or scoped hostnames are not allowed.");
        }

        final InetAddress[] resolved;
        try {
            resolved = InetAddress.getAllByName(hostname);
        } catch (UnknownHostException exception) {
            throw new DnsResolutionException("Webhook hostname could not be resolved.", exception);
        }
        if (resolved.length == 0) {
            throw new DnsResolutionException("Webhook hostname returned no A or AAAA addresses.", null);
        }
        List<InetAddress> addresses = new ArrayList<>(List.of(resolved));
        addresses.sort(Comparator.comparing(InetAddress::getHostAddress));
        if (addresses.stream().anyMatch(address -> !isGlobalAddress(address))) {
            throw new IllegalArgumentException("Webhook destination must resolve only to globally routable IP addresses.");
        }

        int effectivePort = port < 0 ? (scheme.equalsIgnoreCase("https") ? 443 : 80) : port;
        return new ValidatedWebhookUrl(uri, hostname, effectivePort, addresses);
    }

    private static boolean isGlobalAddress(InetAddress address) {
        if (address.isAnyLocalAddress() || address.isLoopbackAddress()
                || address.isLinkLocalAddress() || address.isSiteLocalAddress()
                || address.isMulticastAddress()) {
            return false;
        }
        byte[] bytes = address.getAddress();
        if (address instanceof Inet4Address) {
            return isGlobalIpv4(bytes);
        }
        if (address instanceof Inet6Address) {
            if (isIpv4Mapped(bytes)) {
                return isGlobalIpv4(new byte[] {bytes[12], bytes[13], bytes[14], bytes[15]});
            }
            return isGlobalIpv6(bytes);
        }
        return false;
    }

    private static boolean isGlobalIpv4(byte[] value) {
        int first = Byte.toUnsignedInt(value[0]);
        int second = Byte.toUnsignedInt(value[1]);
        int third = Byte.toUnsignedInt(value[2]);
        if (first == 0 || first == 10 || first == 127 || first >= 224) return false;
        if (first == 100 && second >= 64 && second <= 127) return false;
        if (first == 169 && second == 254) return false;
        if (first == 172 && second >= 16 && second <= 31) return false;
        if (first == 192 && second == 0 && third == 0) return false;
        if (first == 192 && second == 0 && third == 2) return false;
        if (first == 192 && second == 88 && third == 99) return false;
        if (first == 192 && second == 168) return false;
        if (first == 198 && (second == 18 || second == 19)) return false;
        if (first == 198 && second == 51 && third == 100) return false;
        if (first == 203 && second == 0 && third == 113) return false;
        return !(first == 255 && second == 255 && third == 255
                && Byte.toUnsignedInt(value[3]) == 255);
    }

    private static boolean isGlobalIpv6(byte[] value) {
        if ((Byte.toUnsignedInt(value[0]) & 0xE0) != 0x20) return false;
        if (Byte.toUnsignedInt(value[0]) == 0x20
                && Byte.toUnsignedInt(value[1]) == 0x01
                && Byte.toUnsignedInt(value[2]) == 0x0D
                && Byte.toUnsignedInt(value[3]) == 0xB8) return false;
        if (Byte.toUnsignedInt(value[0]) == 0x20
                && Byte.toUnsignedInt(value[1]) == 0x02) return false;
        if (Byte.toUnsignedInt(value[0]) == 0x20
                && Byte.toUnsignedInt(value[1]) == 0x01
                && Byte.toUnsignedInt(value[2]) == 0x00
                && Byte.toUnsignedInt(value[3]) == 0x00) return false;
        return true;
    }

    private static boolean isIpv4Mapped(byte[] value) {
        if (value.length != 16) return false;
        for (int index = 0; index < 10; index++) {
            if (value[index] != 0) return false;
        }
        return value[10] == (byte) 0xFF && value[11] == (byte) 0xFF;
    }
}
