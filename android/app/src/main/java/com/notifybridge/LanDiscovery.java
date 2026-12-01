package com.notifybridge;

import android.content.Context;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.Handler;
import android.os.Looper;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;

/**
 * Finds computers that advertise PhoneLink over mDNS/DNS-SD.
 *
 * The desktop receiver publishes {@code _phonelink._tcp} with a TXT record of
 * {@code bt=<Bluetooth address>} and {@code v=<protocol>}. Browsing it lets the
 * user pick a computer by name instead of typing an address; the Bluetooth
 * address from the TXT record is what the connection then uses. Discovery never
 * grants trust: the receiver still requires its own pairing (a QR session key or
 * an address it already trusts), so a stray advertiser cannot connect.
 */
final class LanDiscovery {

    static final String SERVICE_TYPE = "_phonelink._tcp";

    /** One advertised computer. */
    static final class Computer {
        final String name;
        final String host;
        final int port;
        final String bluetooth;

        Computer(String name, String host, int port, String bluetooth) {
            this.name = name == null || name.isEmpty() ? "PhoneLink computer" : name;
            this.host = host == null ? "" : host;
            this.port = port;
            this.bluetooth = bluetooth == null || bluetooth.isEmpty() ? null : bluetooth;
        }
    }

    private LanDiscovery() {
    }

    /**
     * Browse for {@code timeoutMs}, then hand the deduplicated list to
     * {@code done} on the main thread. Always answers, even when NSD is
     * unavailable or nothing is found.
     */
    static void browse(Context context, long timeoutMs, Consumer<List<Computer>> done) {
        Handler main = new Handler(Looper.getMainLooper());
        NsdManager manager = context.getSystemService(NsdManager.class);
        if (manager == null) {
            main.post(() -> done.accept(new ArrayList<>()));
            return;
        }

        List<Computer> found = new ArrayList<>();
        NsdManager.DiscoveryListener listener = new NsdManager.DiscoveryListener() {
            @Override
            public void onDiscoveryStarted(String serviceType) {
            }

            @Override
            public void onServiceFound(NsdServiceInfo info) {
                if (!SERVICE_TYPE.equals(info.getServiceType())) return;
                try {
                    manager.resolveService(info, new NsdManager.ResolveListener() {
                        @Override
                        public void onResolveFailed(NsdServiceInfo failed, int errorCode) {
                        }

                        @Override
                        public void onServiceResolved(NsdServiceInfo resolved) {
                            Map<String, byte[]> attributes = resolved.getAttributes();
                            byte[] raw = attributes == null ? null : attributes.get("bt");
                            String bluetooth = raw == null ? null
                                    : new String(raw, StandardCharsets.UTF_8).trim();
                            String host = resolved.getHost() == null ? ""
                                    : resolved.getHost().getHostAddress();
                            Computer computer = new Computer(resolved.getServiceName(), host,
                                    resolved.getPort(), bluetooth);
                            synchronized (found) {
                                for (Computer existing : found) {
                                    if (existing.name.equals(computer.name) && existing.bluetooth != null
                                            && existing.bluetooth.equals(computer.bluetooth)) {
                                        return;
                                    }
                                }
                                found.add(computer);
                            }
                        }
                    });
                } catch (IllegalArgumentException ignored) {
                    // The service disappeared between discovery and resolve.
                }
            }

            @Override
            public void onServiceLost(NsdServiceInfo info) {
            }

            @Override
            public void onDiscoveryStopped(String serviceType) {
            }

            @Override
            public void onStartDiscoveryFailed(String serviceType, int errorCode) {
                try {
                    manager.stopServiceDiscovery(this);
                } catch (IllegalArgumentException ignored) {
                }
            }

            @Override
            public void onStopDiscoveryFailed(String serviceType, int errorCode) {
            }
        };

        try {
            manager.discoverServices(SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener);
        } catch (IllegalArgumentException | SecurityException error) {
            main.post(() -> done.accept(new ArrayList<>()));
            return;
        }

        main.postDelayed(() -> {
            try {
                manager.stopServiceDiscovery(listener);
            } catch (IllegalArgumentException ignored) {
                // Already stopped by a failure callback.
            }
            List<Computer> copy;
            synchronized (found) {
                copy = new ArrayList<>(found);
            }
            done.accept(copy);
        }, timeoutMs);
    }
}
