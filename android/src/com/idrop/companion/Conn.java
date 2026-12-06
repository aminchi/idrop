package com.idrop.companion;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.net.Uri;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;

/** The saved connection to an iDrop running on a computer, plus the small HTTP calls the app makes. */
final class Conn {
    private static final String PREFS = "idrop";

    final String base;   // e.g. http://192.168.1.50:8765
    final String code;   // the link code, e.g. abcd

    Conn(String base, String code) {
        this.base = base;
        this.code = code;
    }

    String pageUrl() { return base + "/" + enc(code); }
    String uploadUrl() { return base + "/upload?k=" + enc(code); }
    String checkUrl() { return base + "/api/shared?k=" + enc(code); }
    String label() { return base.replaceFirst("^https?://", ""); }

    // ---------- storage ----------
    static Conn load(Context c) {
        SharedPreferences p = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String b = p.getString("base", null), k = p.getString("code", null);
        return b == null || k == null ? null : new Conn(b, k);
    }

    void save(Context c) {
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putString("base", base).putString("code", code).apply();
    }

    static void forget(Context c) {
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().clear().apply();
    }

    // ---------- link parsing ----------
    /**
     * Understands every form of iDrop link:
     *   192.168.1.50:8765/abcd   http://192.168.1.50:8765/abcd   http://192.168.1.50:8765/?k=abcd
     *   idrop://connect?url=http%3A%2F%2F192.168.1.50%3A8765%2Fabcd
     * Returns null if it isn't one.
     */
    static Conn parse(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        int sp = s.indexOf(' ');
        if (sp > 0) s = s.substring(0, sp);  // "http://... " pasted with trailing words
        if (s.isEmpty()) return null;
        if (s.startsWith("idrop://")) {
            return parse(Uri.parse(s).getQueryParameter("url"));
        }
        if (!s.matches("(?i)^https?://.*")) s = "http://" + s;
        Uri u;
        try {
            u = Uri.parse(s);
        } catch (RuntimeException e) {
            return null;
        }
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
        String host = u.getHost();
        if (!(scheme.equals("http") || scheme.equals("https")) || host == null || host.isEmpty()) return null;
        String code = null;
        try {
            code = u.getQueryParameter("k");
        } catch (RuntimeException ignored) { }
        if (code == null || code.isEmpty()) {
            if (u.getPathSegments().size() != 1) return null;
            code = u.getPathSegments().get(0);
        }
        if (!code.matches("[A-Za-z0-9_-]{3,64}")) return null;
        if (host.contains(":")) host = "[" + host + "]";  // IPv6
        int port = u.getPort();
        // iDrop computers answer http and https on the same port. The app uses http, so it doesn't need
        // the computer's own certificate (a browser does; the page has a guide for that).
        return new Conn("http://" + host + (port > 0 ? ":" + port : ""), code);
    }

    /** True for addresses on a home network - used so random shared web links aren't mistaken for iDrop. */
    boolean isLocal() {
        String h = Uri.parse(base).getHost();
        if (h == null) return false;
        return h.startsWith("192.168.") || h.startsWith("10.") || h.matches("172\\.(1[6-9]|2\\d|3[01])\\..*")
                || h.startsWith("169.254.") || h.endsWith(".local") || h.endsWith(".lan") || h.equals("localhost")
                || h.startsWith("fe80:") || h.startsWith("fd");
    }

    // ---------- network ----------
    /** Tries the link. Returns null when it works, otherwise a plain-language reason. Call off the UI thread. */
    String check() {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(checkUrl()).openConnection();
            c.setConnectTimeout(6000);
            c.setReadTimeout(8000);
            int code = c.getResponseCode();
            return code == 200 ? null : whyStatus(code, null);
        } catch (IOException e) {
            return whyNetwork(e);
        } finally {
            if (c != null) c.disconnect();
        }
    }

    interface Progress {
        void update(long done, long total);
    }

    /** Uploads one file. Returns the name the computer saved it as. Throws IOException with a plain-language message. */
    String upload(InputStream in, long size, String name, String mime, Progress p) throws IOException {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(uploadUrl()).openConnection();
            c.setConnectTimeout(8000);
            c.setReadTimeout(60000);
            c.setDoOutput(true);
            c.setRequestMethod("POST");
            c.setFixedLengthStreamingMode(size);
            c.setRequestProperty("X-Filename", enc(name));
            c.setRequestProperty("Content-Type", mime == null ? "application/octet-stream" : mime);
            byte[] buf = new byte[64 * 1024];
            long done = 0, last = 0;
            try (OutputStream out = c.getOutputStream()) {
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    done += n;
                    long now = System.currentTimeMillis();
                    if (now - last > 150) {
                        last = now;
                        p.update(done, size);
                    }
                }
            }
            if (done != size) throw new IOException("The file changed size while sending. Try again.");
            p.update(done, size);
            int code = c.getResponseCode();
            String body = read(code < 400 ? c.getInputStream() : c.getErrorStream());
            if (code != 200) throw new IOException(whyStatus(code, body));
            int i = body.indexOf("\"saved\": \"");
            return i < 0 ? name : body.substring(i + 10, body.indexOf('"', i + 10));
        } catch (IOException e) {
            String m = e.getMessage();
            if (m != null && (m.startsWith("This") || m.startsWith("The ") || m.startsWith("Blocked")))
                throw e;  // already plain language
            throw new IOException(whyNetwork(e));
        } finally {
            if (c != null) c.disconnect();
        }
    }

    // ---------- helpers ----------
    static String whyStatus(int code, String body) {
        switch (code) {
            case 403: return "This link no longer works. Reconnect using the link shown in iDrop on your computer.";
            case 429: return "Blocked for 10 minutes after too many wrong link codes.";
            case 413: return "The file is too big.";
            case 507: return "The computer's disk is full.";
            default:
                if (body != null && body.startsWith("The computer")) return body;
                return "The computer answered with error " + code + ".";
        }
    }

    String whyNetwork(IOException e) {
        if (e instanceof SocketTimeoutException)
            return "The computer stopped responding. Is the phone still on the same Wi-Fi?";
        return "Can't reach the computer at " + label() + ". Make sure iDrop is open on it and this phone is on the same Wi-Fi.";
    }

    static String enc(String s) {
        try {
            return URLEncoder.encode(s, "UTF-8").replace("+", "%20");
        } catch (IOException e) {
            return s;
        }
    }

    private static String read(InputStream in) throws IOException {
        if (in == null) return "";
        try (InputStream i = in) {
            java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
            copy(i, out);   // InputStream.readAllBytes() needs Android 13+
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    /** InputStream.transferTo() only exists on Android 13+, so copy by hand. */
    static long copy(InputStream in, OutputStream out) throws IOException {
        byte[] buf = new byte[64 * 1024];
        long total = 0;
        int n;
        while ((n = in.read(buf)) > 0) {
            out.write(buf, 0, n);
            total += n;
        }
        return total;
    }

    static boolean isNight(Context c) {
        return (c.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
    }

    static String size(long n) {
        if (n < 0) return "";
        if (n < 1024) return n + " B";
        if (n < 1024 * 1024) return String.format("%.1f KB", n / 1024.0);
        if (n < 1024L * 1024 * 1024) return String.format("%.1f MB", n / 1048576.0);
        return String.format("%.2f GB", n / 1073741824.0);
    }
}
