package com.notifybridge;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.SystemClock;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Wakes the computer from sleep. Its Bluetooth is off then, so this is the one command that
 * goes over the network: to everyone on each network this phone is in, its own hotspot too.
 */
final class WakePc {

    private WakePc() {}

    static boolean possible(Context c) {
        return !Prefs.wakeCards(c).isEmpty();
    }

    /** Not on the main thread. How many networks it went out on. */
    static int send(Context c) {
        List<byte[]> packets = new ArrayList<>();
        for (String mac : Prefs.wakeCards(c)) {
            byte[] p = WakePacket.of(mac);
            if (p != null) packets.add(p);
        }
        int networks = 0;
        try {
            for (NetworkInterface n : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!n.isUp() || n.isLoopback() || n.isPointToPoint()) continue;
                for (InterfaceAddress a : n.getInterfaceAddresses()) {
                    if (a.getBroadcast() == null || !(a.getAddress() instanceof Inet4Address)) continue;
                    if (send(c, a, packets)) networks++;
                }
            }
        } catch (SocketException | NullPointerException ignored) {   // no networks at all
        }
        return networks;
    }

    private static boolean send(Context c, InterfaceAddress from, List<byte[]> packets) {
        try (DatagramSocket s = new DatagramSocket(new InetSocketAddress(from.getAddress(), 0))) {
            s.setBroadcast(true);
            Network own = networkOf(c, from.getAddress());
            if (own != null) own.bindSocket(s);     // a Wi-Fi without internet isn't the phone's usual way out
            for (int i = 0; i < 4; i++) {           // nobody answers these: a lost one would go unnoticed
                if (i > 0) SystemClock.sleep(150);
                for (byte[] p : packets) s.send(new DatagramPacket(p, p.length, from.getBroadcast(), 9));
            }
            return !packets.isEmpty();
        } catch (IOException | SecurityException e) {
            return false;
        }
    }

    /** Null for the phone's own hotspot, which Android doesn't list. */
    private static Network networkOf(Context c, InetAddress address) {
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        if (cm == null) return null;
        for (Network n : cm.getAllNetworks()) {
            NetworkCapabilities can = cm.getNetworkCapabilities(n);
            android.net.LinkProperties link = cm.getLinkProperties(n);
            if (can == null || link == null || can.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) continue;
            for (android.net.LinkAddress a : link.getLinkAddresses()) if (a.getAddress().equals(address)) return n;
        }
        return null;
    }
}
