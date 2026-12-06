package com.idrop.companion;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

/** Sends files to a nearby iDrop: ask, wait for Accept, then upload each file. Plain Java (testable off the phone). */
final class PeerClient {
    private PeerClient() { }

    interface Source {
        String name();
        long size();              // must be known (>= 0)
        String mime();
        InputStream open() throws IOException;
    }

    interface Events {
        void waiting();
        void accepted();
        void progress(int index, long done, long size);
        void fileDone(int index, String saved);
        void finished();
        void failed(String reason);
    }

    static final class Fail extends IOException {
        Fail(String m) { super(m); }
    }

    /** Blocking: run on a background thread. */
    /** peerId: the device's Nearby id (lets a computer pass files on to an iPhone it stands in for); may be null. */
    static void send(String ip, int port, String peerName, String peerId, List<Source> items, String myName, String myId,
                     Events ev, AtomicBoolean cancel) {
        String base = "http://" + (ip.contains(":") ? "[" + ip + "]" : ip) + ":" + port;
        try {
            List<Object> list = new ArrayList<>();
            for (Source s : items) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("name", s.name());
                m.put("size", s.size());
                list.add(m);
            }
            Map<String, Object> ask = new LinkedHashMap<>();
            ask.put("from", myName);
            ask.put("fromId", myId);
            ask.put("items", list);
            if (peerId != null) ask.put("to", peerId);
            Object[] r = request(base + "/ask", Json.str(ask));
            int code = (Integer) r[0];
            if (code == 429) throw new Fail(peerName + " is busy with another request. Try again in a moment.");
            if (code == 403) throw new Fail(peerName + " isn't accepting files right now.");
            Map<String, Object> body = parse((String) r[1]);
            String ticket = Json.getStr(body, "ticket", null);
            if (code != 200 || ticket == null) throw new Fail(peerName + " didn't understand the request. Is its iDrop up to date?");
            ev.waiting();
            long deadline = System.currentTimeMillis() + PeerServer.ASK_TIMEOUT_MS + 5000;
            String key;
            while (true) {
                if (cancel != null && cancel.get()) throw new Fail("Cancelled.");
                Thread.sleep(800);
                r = request(base + "/ask/" + enc(ticket), null);
                body = parse((String) r[1]);
                String state = Json.getStr(body, "state", "");
                if ("accepted".equals(state)) { key = Json.getStr(body, "key", null); break; }
                if ("declined".equals(state)) throw new Fail(peerName + " declined.");
                if ("expired".equals(state) || (Integer) r[0] != 200 || System.currentTimeMillis() > deadline)
                    throw new Fail(peerName + " didn't answer.");
            }
            ev.accepted();
            for (int i = 0; i < items.size(); i++) {
                if (cancel != null && cancel.get()) throw new Fail("Cancelled.");
                final int index = i;
                String saved = upload(base, key, items.get(i), peerName, (d, s) -> ev.progress(index, d, s));
                ev.fileDone(i, saved);
            }
            ev.finished();
        } catch (Fail e) {
            ev.failed(e.getMessage());
        } catch (SocketTimeoutException e) {
            ev.failed(peerName + " stopped responding.");
        } catch (IOException e) {
            ev.failed("Can't reach " + peerName + ". Is it still on the same Wi-Fi?");
        } catch (InterruptedException e) {
            ev.failed("Cancelled.");
        }
    }

    interface Progress { void update(long done, long size); }

    private static String upload(String base, String key, Source s, String peerName, Progress p) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(base + "/upload?k=" + enc(key)).openConnection();
        try {
            c.setConnectTimeout(8000);
            c.setReadTimeout(60_000);
            c.setDoOutput(true);
            c.setRequestMethod("POST");
            c.setFixedLengthStreamingMode(s.size());
            c.setRequestProperty("X-Filename", enc(s.name()));
            c.setRequestProperty("Content-Type", s.mime() == null ? "application/octet-stream" : s.mime());
            long done = 0, last = 0;
            byte[] buf = new byte[64 * 1024];
            try (InputStream in = s.open(); OutputStream out = c.getOutputStream()) {
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    done += n;
                    long now = System.currentTimeMillis();
                    if (now - last > 150) { last = now; p.update(done, s.size()); }
                }
            }
            if (done != s.size()) throw new Fail(s.name() + " changed size while sending. Try again.");
            p.update(done, s.size());
            int code = c.getResponseCode();
            String body = read(code < 400 ? c.getInputStream() : c.getErrorStream());
            if (code != 200) throw new Fail(peerName + " couldn't save " + s.name() + (body.isEmpty() ? "." : ": " + body));
            return Json.getStr(parse(body), "saved", s.name());
        } finally {
            c.disconnect();
        }
    }

    /** Returns {status, body}. */
    private static Object[] request(String url, String json) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(6000);
            c.setReadTimeout(10_000);
            if (json != null) {
                byte[] data = json.getBytes(StandardCharsets.UTF_8);
                c.setDoOutput(true);
                c.setRequestMethod("POST");
                c.setRequestProperty("Content-Type", "application/json");
                c.setFixedLengthStreamingMode(data.length);
                try (OutputStream o = c.getOutputStream()) {
                    o.write(data);
                }
            }
            int code = c.getResponseCode();
            return new Object[]{code, read(code < 400 ? c.getInputStream() : c.getErrorStream())};
        } finally {
            c.disconnect();
        }
    }

    private static Map<String, Object> parse(String s) {
        try {
            return Json.obj(s);
        } catch (RuntimeException e) {
            return new LinkedHashMap<>();
        }
    }

    private static String read(InputStream in) throws IOException {
        if (in == null) return "";
        try (InputStream i = in) {
            ByteArrayOutputStream b = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = i.read(buf)) > 0) b.write(buf, 0, n);
            return b.toString("UTF-8");
        }
    }

    static String enc(String s) {
        try {
            return URLEncoder.encode(s, "UTF-8").replace("+", "%20");
        } catch (java.io.UnsupportedEncodingException e) {
            return s;
        }
    }
}
