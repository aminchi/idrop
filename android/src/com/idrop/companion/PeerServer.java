package com.idrop.companion;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The phone's own small iDrop receiver (same rules as nearby.py on computers):
 *   POST /ask        someone nearby asks to send files -> the user is asked to Accept / Decline
 *   GET  /ask/{t}    the sender polls for the answer; only the asking device can see the one-time key
 *   POST /upload?k=  one file per request, only with a key from an accepted ask
 * Plain Java (no Android classes) so it can be tested against the computer version.
 */
final class PeerServer {
    static final long ASK_TIMEOUT_MS = 60_000, KEY_LIFETIME_MS = 30 * 60_000;
    static final int ASKS_PER_MINUTE = 6;
    static final long MAX_BYTES = 20L * 1024 * 1024 * 1024;

    static final class Ask {
        final String ticket, ip, from;
        final List<String> names;
        final long total;
        final long created = System.currentTimeMillis();
        String state = "pending", key;
        int left;
        long acceptedAt;

        Ask(String ticket, String ip, String from, List<String> names, long total) {
            this.ticket = ticket; this.ip = ip; this.from = from; this.names = names; this.total = total;
        }
    }

    interface Listener {
        boolean accepting();
        void onAsk(Ask ask);   // show the prompt, then call answer()
        void onReceiveStart(String id, String name, long size, String from);
        void onReceiveProgress(String id, long done, long size);
        void onReceiveDone(String id, String saved, long size, String from);
        void onReceiveFailed(String id, String name, String reason);
    }

    /** Where received files go (MediaStore Downloads on the phone, a folder in tests). */
    interface Sink { Target open(String name, String mime, long size) throws IOException; }

    interface Target {
        OutputStream out();
        String commit() throws IOException;   // returns the saved name
        void abort();
    }

    private final Listener listener;
    private final Sink sink;
    private final SecureRandom random = new SecureRandom();
    private final Map<String, Ask> asks = new HashMap<>();
    private final Map<String, List<Long>> askLog = new HashMap<>();
    private final ExecutorService pool = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r, "idrop-peer");
        t.setDaemon(true);
        return t;
    });
    private ServerSocket server;
    private volatile boolean running;

    PeerServer(Listener listener, Sink sink) {
        this.listener = listener;
        this.sink = sink;
    }

    /** Listens on 8765 if free, otherwise any free port. Returns the port. */
    int start(int preferred) throws IOException {
        server = new ServerSocket();
        server.setReuseAddress(true);
        try {
            server.bind(new InetSocketAddress(preferred));
        } catch (IOException e) {
            server.bind(new InetSocketAddress(0));
        }
        running = true;
        Thread t = new Thread(() -> {
            while (running) {
                try {
                    Socket s = server.accept();
                    pool.execute(() -> handle(s));
                } catch (IOException e) {
                    if (!running) return;
                }
            }
        }, "idrop-peer-accept");
        t.setDaemon(true);
        t.start();
        return server.getLocalPort();
    }

    void stop() {
        running = false;
        try {
            if (server != null) server.close();
        } catch (IOException ignored) { }
    }

    // ---------------------------------------------------------------- asks
    private String token(int bytes) {
        byte[] b = new byte[bytes];
        random.nextBytes(b);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(b);
    }

    private void expire(long now) {
        for (Ask a : asks.values())
            if ("pending".equals(a.state) && now - a.created > ASK_TIMEOUT_MS) a.state = "expired";
        asks.values().removeIf(a -> now - a.created > KEY_LIFETIME_MS + 120_000);
    }

    /** The user answered the prompt. Returns false if it was too late. */
    boolean answer(String ticket, boolean accept) {
        synchronized (asks) {
            expire(System.currentTimeMillis());
            Ask a = asks.get(ticket);
            if (a == null || !"pending".equals(a.state)) return false;
            a.state = accept ? "accepted" : "declined";
            if (accept) {
                a.key = token(18);
                a.left = a.names.size();
                a.acceptedAt = System.currentTimeMillis();
            }
            return true;
        }
    }

    private Ask useKey(String key) {
        if (key == null || key.isEmpty()) return null;
        synchronized (asks) {
            for (Ask a : asks.values()) {
                if ("accepted".equals(a.state) && a.left > 0
                        && MessageDigest.isEqual(a.key.getBytes(StandardCharsets.UTF_8), key.getBytes(StandardCharsets.UTF_8))
                        && System.currentTimeMillis() - a.acceptedAt < KEY_LIFETIME_MS) {
                    a.left--;
                    return a;
                }
            }
        }
        return null;
    }

    private void refund(Ask a) {
        synchronized (asks) {
            a.left = Math.min(a.names.size(), a.left + 1);
        }
    }

    // ---------------------------------------------------------------- HTTP
    private void handle(Socket s) {
        try (Socket sock = s) {
            sock.setSoTimeout(60_000);
            InputStream in = new BufferedInputStream(sock.getInputStream());
            OutputStream out = sock.getOutputStream();
            String requestLine = readLine(in);
            if (requestLine == null) return;
            String[] parts = requestLine.split(" ");
            if (parts.length < 2) { reply(out, 400, "{\"error\":\"bad request\"}"); return; }
            Map<String, String> headers = new HashMap<>();
            String line;
            while ((line = readLine(in)) != null && !line.isEmpty()) {
                int c = line.indexOf(':');
                if (c > 0) headers.put(line.substring(0, c).trim().toLowerCase(Locale.ROOT), line.substring(c + 1).trim());
            }
            String method = parts[0], target = parts[1];
            String path = target, query = "";
            int q = target.indexOf('?');
            if (q >= 0) { path = target.substring(0, q); query = target.substring(q + 1); }
            String ip = sock.getInetAddress().getHostAddress();
            long length = -1;
            try {
                length = Long.parseLong(headers.getOrDefault("content-length", "-1"));
            } catch (NumberFormatException ignored) { }

            if ("POST".equals(method) && "/ask".equals(path)) {
                handleAsk(in, out, ip, length);
            } else if ("GET".equals(method) && path.startsWith("/ask/")) {
                handleStatus(out, ip, path.substring(5));
            } else if ("POST".equals(method) && "/upload".equals(path)) {
                handleUpload(in, out, ip, length, param(query, "k"), headers);
            } else {
                reply(out, 404, "{\"error\":\"not found\"}");
            }
        } catch (IOException ignored) {
            // connection dropped; nothing to answer
        }
    }

    private void handleAsk(InputStream in, OutputStream out, String ip, long length) throws IOException {
        if (length <= 0 || length > 256 * 1024) { reply(out, 400, "{\"error\":\"bad request\"}"); return; }
        Map<String, Object> data;
        try {
            data = Json.obj(new String(readFully(in, (int) length), StandardCharsets.UTF_8));
        } catch (RuntimeException e) {
            reply(out, 400, "{\"error\":\"bad request\"}");
            return;
        }
        if (!listener.accepting()) { reply(out, 403, "{\"error\":\"not accepting\"}"); return; }
        Object items = data.get("items");
        if (!(items instanceof List) || ((List<?>) items).isEmpty() || ((List<?>) items).size() > 1000) {
            reply(out, 400, "{\"error\":\"bad items\"}");
            return;
        }
        List<String> names = new ArrayList<>();
        long total = 0;
        for (Object o : (List<?>) items) {
            if (!(o instanceof Map)) { reply(out, 400, "{\"error\":\"bad items\"}"); return; }
            @SuppressWarnings("unchecked") Map<String, Object> it = (Map<String, Object>) o;
            String n = Json.getStr(it, "name", "file");
            names.add(n.length() > 200 ? n.substring(0, 200) : n);
            total += Math.max(0, Json.getLong(it, "size", 0));
        }
        String from = Json.getStr(data, "from", "Someone").trim().replaceAll("\\s+", " ");
        if (from.isEmpty()) from = "Someone";
        if (from.length() > 60) from = from.substring(0, 60);
        Ask ask;
        long now = System.currentTimeMillis();
        synchronized (asks) {
            expire(now);
            List<Long> recent = new ArrayList<>();
            for (Long t : askLog.getOrDefault(ip, new ArrayList<>())) if (now - t < 60_000) recent.add(t);
            boolean pending = false;
            for (Ask a : asks.values()) if (a.ip.equals(ip) && "pending".equals(a.state)) pending = true;
            if (recent.size() >= ASKS_PER_MINUTE || pending) { reply(out, 429, "{\"error\":\"busy\"}"); return; }
            recent.add(now);
            askLog.put(ip, recent);
            ask = new Ask(token(12), ip, from, names, total);
            asks.put(ask.ticket, ask);
        }
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("ticket", ask.ticket);
        reply(out, 200, Json.str(r));
        listener.onAsk(ask);
    }

    private void handleStatus(OutputStream out, String ip, String ticket) throws IOException {
        Map<String, Object> r = new LinkedHashMap<>();
        synchronized (asks) {
            expire(System.currentTimeMillis());
            Ask a = asks.get(ticket);
            if (a == null || !a.ip.equals(ip)) {
                r.put("state", "unknown");
                reply(out, 404, Json.str(r));
                return;
            }
            r.put("state", a.state);
            if ("accepted".equals(a.state)) r.put("key", a.key);
        }
        reply(out, 200, Json.str(r));
    }

    private void handleUpload(InputStream in, OutputStream out, String ip, long length, String key,
                              Map<String, String> headers) throws IOException {
        Ask ask = useKey(key);
        if (ask == null) { reply(out, 403, "Forbidden: this upload wasn't accepted"); return; }
        if (length < 0) { refund(ask); reply(out, 411, "Content-Length required"); return; }
        if (length > MAX_BYTES) { refund(ask); reply(out, 413, "File too large"); return; }
        String name = safeName(headers.get("x-filename"));
        String mime = headers.getOrDefault("content-type", "application/octet-stream");
        String id = token(6);
        listener.onReceiveStart(id, name, length, ask.from);
        Target t = null;
        try {
            t = sink.open(name, mime, length);
            OutputStream o = t.out();
            byte[] buf = new byte[64 * 1024];
            long left = length, last = 0;
            while (left > 0) {
                int n = in.read(buf, 0, (int) Math.min(buf.length, left));
                if (n < 0) throw new IOException("The other device disconnected.");
                o.write(buf, 0, n);
                left -= n;
                long now = System.currentTimeMillis();
                if (now - last > 200) {
                    last = now;
                    listener.onReceiveProgress(id, length - left, length);
                }
            }
            String saved = t.commit();
            t = null;
            listener.onReceiveDone(id, saved, length, ask.from);
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("saved", saved);
            r.put("bytes", length);
            reply(out, 200, Json.str(r));
        } catch (IOException e) {
            if (t != null) t.abort();
            refund(ask);
            String why = e.getMessage() != null && e.getMessage().startsWith("The ") ? e.getMessage()
                    : "The phone couldn't save it.";
            listener.onReceiveFailed(id, name, why);
            try {
                reply(out, 500, why);
            } catch (IOException ignored) { }
        }
    }

    // ---------------------------------------------------------------- helpers
    static String safeName(String raw) {
        String n = raw == null ? "" : raw;
        try {
            n = URLDecoder.decode(n.replace("+", "%2B"), "UTF-8");
        } catch (RuntimeException | java.io.UnsupportedEncodingException ignored) { }
        n = n.replace('\\', '/');
        n = n.substring(n.lastIndexOf('/') + 1);
        n = n.replaceAll("[\\x00-\\x1f<>:\"|?*]", "_").trim();
        while (n.startsWith(".") || n.endsWith(".")) n = n.startsWith(".") ? n.substring(1) : n.substring(0, n.length() - 1);
        if (n.length() > 200) n = n.substring(0, 200);
        return n.isEmpty() ? "file-" + System.currentTimeMillis() : n;
    }

    private static String param(String query, String key) {
        for (String kv : query.split("&")) {
            int e = kv.indexOf('=');
            if (e > 0 && kv.substring(0, e).equals(key)) {
                try {
                    return URLDecoder.decode(kv.substring(e + 1), "UTF-8");
                } catch (java.io.UnsupportedEncodingException ex) {
                    return null;
                }
            }
        }
        return null;
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c != '\r') b.write(c);
            if (b.size() > 16 * 1024) throw new IOException("header too long");
        }
        if (c == -1 && b.size() == 0) return null;
        return b.toString("UTF-8");
    }

    private static byte[] readFully(InputStream in, int n) throws IOException {
        byte[] b = new byte[n];
        int off = 0;
        while (off < n) {
            int r = in.read(b, off, n - off);
            if (r < 0) throw new IOException("short body");
            off += r;
        }
        return b;
    }

    private static void reply(OutputStream out, int code, String body) throws IOException {
        byte[] data = body.getBytes(StandardCharsets.UTF_8);
        String reason = code == 200 ? "OK" : code == 403 ? "Forbidden" : code == 404 ? "Not Found"
                : code == 429 ? "Too Many Requests" : code == 400 ? "Bad Request" : "Error";
        String type = body.startsWith("{") ? "application/json" : "text/plain; charset=utf-8";
        String head = "HTTP/1.1 " + code + " " + reason + "\r\nContent-Type: " + type + "\r\nContent-Length: "
                + data.length + "\r\nConnection: close\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.UTF_8));
        out.write(data);
        out.flush();
    }
}
