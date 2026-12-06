package com.idrop.companion;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Announces this device on the Wi-Fi and keeps a list of nearby iDrop devices (same protocol as nearby.py):
 * a small JSON message on UDP port 8766 every 2 seconds. Plain Java (no Android classes) so it can be tested
 * against the computer version off the phone.
 */
final class Beacon {
    static final int PORT = 8766;
    static final long EVERY_MS = 2000, TIMEOUT_MS = 7000;

    static final class Peer {
        final String id, name, kind, ip;
        final int port;
        volatile long seen;

        Peer(String id, String name, String kind, String ip, int port) {
            this.id = id; this.name = name; this.kind = kind; this.ip = ip; this.port = port;
        }

        boolean isPhone() { return "phone".equals(kind); }
    }

    interface Info { Map<String, Object> get(); }   // {"name", "kind", "port"}, or null while hidden
    interface Listener { void changed(List<Peer> peers); }

    private final String id;
    private final Info info;
    private final Listener listener;
    private final int port, toPort;
    private final List<String> fixedTargets;
    private final Map<String, Peer> peers = new LinkedHashMap<>();
    private volatile boolean running;
    private DatagramSocket rx, tx;

    Beacon(String id, Info info, Listener listener) { this(id, info, listener, PORT, PORT, null); }

    /** port/toPort/targets only differ in tests (two beacons on one machine). */
    Beacon(String id, Info info, Listener listener, int port, int toPort, List<String> targets) {
        this.id = id; this.info = info; this.listener = listener;
        this.port = port; this.toPort = toPort; this.fixedTargets = targets;
    }

    synchronized Beacon start() throws java.io.IOException {
        rx = new DatagramSocket(null);
        rx.setReuseAddress(true);
        rx.bind(new InetSocketAddress(port));
        rx.setSoTimeout(500);
        tx = new DatagramSocket();
        tx.setBroadcast(true);
        running = true;
        Thread l = new Thread(this::listen, "idrop-beacon-rx");
        l.setDaemon(true);
        l.start();
        Thread a = new Thread(this::announce, "idrop-beacon-tx");
        a.setDaemon(true);
        a.start();
        return this;
    }

    void stop() {
        if (!running) return;
        running = false;
        Map<String, Object> bye = new LinkedHashMap<>();
        bye.put("app", "idrop"); bye.put("v", 1); bye.put("id", id); bye.put("bye", true);
        DatagramSocket r = rx, t = tx;
        Thread bg = new Thread(() -> {   // Android forbids network use on the main thread
            send(bye, null);
            if (r != null) r.close();
            if (t != null) t.close();
        }, "idrop-beacon-bye");
        bg.setDaemon(true);
        bg.start();
    }

    /** Re-announce now (e.g. after the name changed). */
    void poke() {
        new Thread(() -> send(message(), null)).start();
    }

    List<Peer> peers() {
        synchronized (peers) {
            List<Peer> out = new ArrayList<>(peers.values());
            Collections.sort(out, (x, y) -> x.name.compareToIgnoreCase(y.name));
            return out;
        }
    }

    private Map<String, Object> message() {
        Map<String, Object> i = info.get();
        if (i == null) return null;
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("app", "idrop"); m.put("v", 1); m.put("id", id);
        m.put("name", i.get("name")); m.put("kind", i.get("kind")); m.put("port", i.get("port"));
        return m;
    }

    private List<String> targets() {
        if (fixedTargets != null) return fixedTargets;
        List<String> out = new ArrayList<>();
        out.add("255.255.255.255");
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InterfaceAddress a : ni.getInterfaceAddresses()) {
                    InetAddress b = a.getBroadcast();
                    if (b != null && !out.contains(b.getHostAddress())) out.add(b.getHostAddress());
                }
            }
        } catch (Exception ignored) { }
        return out;
    }

    private void send(Map<String, Object> msg, String to) {
        if (msg == null || tx == null) return;
        byte[] data = Json.str(msg).getBytes(StandardCharsets.UTF_8);
        List<String> hosts = to != null ? Collections.singletonList(to) : targets();
        for (String h : hosts) {
            try {
                tx.send(new DatagramPacket(data, data.length, InetAddress.getByName(h), toPort));
            } catch (Exception ignored) { }
        }
    }

    private void announce() {
        while (running) {
            send(message(), null);
            forgetOld();
            try {
                Thread.sleep(EVERY_MS);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void forgetOld() {
        boolean changed = false;
        long now = System.currentTimeMillis();
        synchronized (peers) {
            for (String k : new ArrayList<>(peers.keySet())) {
                if (now - peers.get(k).seen > TIMEOUT_MS) {
                    peers.remove(k);
                    changed = true;
                }
            }
        }
        if (changed) changed();
    }

    private void listen() {
        byte[] buf = new byte[2048];
        while (running) {
            DatagramPacket p = new DatagramPacket(buf, buf.length);
            Map<String, Object> m;
            try {
                rx.receive(p);
                m = Json.obj(new String(p.getData(), 0, p.getLength(), StandardCharsets.UTF_8));
            } catch (SocketTimeoutException e) {
                continue;
            } catch (Exception e) {
                if (!running) return;
                continue;
            }
            if (!"idrop".equals(m.get("app")) || id.equals(m.get("id"))) continue;
            String pid = String.valueOf(m.get("id"));
            if (Boolean.TRUE.equals(m.get("bye"))) {
                boolean gone;
                synchronized (peers) { gone = peers.remove(pid) != null; }
                if (gone) changed();
                continue;
            }
            long port = Json.getLong(m, "port", -1);
            if (port <= 0 || port > 65535) continue;
            String name = Json.getStr(m, "name", "iDrop").trim().replaceAll("\\s+", " ");
            if (name.length() > 40) name = name.substring(0, 40);
            Peer peer = new Peer(pid, name, "phone".equals(m.get("kind")) ? "phone" : "computer",
                    p.getAddress().getHostAddress(), (int) port);
            peer.seen = System.currentTimeMillis();
            boolean isNew, changed;
            synchronized (peers) {
                Peer old = peers.get(pid);
                isNew = old == null;
                changed = isNew || !old.name.equals(peer.name) || old.port != peer.port || !old.ip.equals(peer.ip);
                peers.put(pid, peer);
            }
            if (isNew) send(message(), peer.ip);   // answer at once so they find us quickly too
            if (changed) changed();
        }
    }

    private void changed() {
        if (listener != null) {
            try {
                listener.changed(peers());
            } catch (RuntimeException ignored) { }
        }
    }
}
