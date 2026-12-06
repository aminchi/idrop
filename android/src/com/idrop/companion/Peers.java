package com.idrop.companion;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.media.AudioAttributes;
import android.media.SoundPool;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.provider.Settings;
import android.webkit.MimeTypeMap;

import java.io.IOException;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

/**
 * Nearby sharing for the whole app: while an iDrop screen is open, this phone announces itself, lists nearby
 * iDrop devices, accepts requests (after asking the user) and saves files to Downloads/iDrop.
 */
final class Peers implements PeerServer.Listener {
    static final int WAIT = 0, BUSY = 1, OK = 2, BAD = 3;

    /** One line in the Activity list. Immutable snapshots are handed to the screen. */
    static final class Row {
        final String id, title, status;
        final long size;
        final int state;

        Row(String id, String title, long size, String status, int state) {
            this.id = id; this.title = title; this.size = size; this.status = status; this.state = state;
        }

        Row with(String newStatus, int newState) { return new Row(id, title, size, newStatus, newState); }
    }

    interface Ui {
        void peersChanged(List<Beacon.Peer> peers);
        void ask(PeerServer.Ask ask);
        void row(Row row);
        void message(String text, boolean ok);
    }

    private static Peers instance;

    static synchronized Peers get(Context c) {
        if (instance == null) instance = new Peers(c.getApplicationContext());
        return instance;
    }

    private final Context app;
    final Handler main = new Handler(Looper.getMainLooper());
    private final SharedPreferences prefs;
    private final Map<String, Row> rows = new LinkedHashMap<>();
    private final Map<String, Long> lastSound = new HashMap<>();
    private final Map<String, Integer> soundIds = new HashMap<>();
    private volatile Ui ui;   // read by the receiving server's threads
    private PeerServer server;
    private Beacon beacon;
    private WifiManager.MulticastLock lock;
    private SoundPool sounds;
    private volatile int port;
    private volatile List<Beacon.Peer> peers = new ArrayList<>();
    private int sending, jobs;
    private boolean starting;

    private Peers(Context app) {
        this.app = app;
        prefs = app.getSharedPreferences("idrop_device", Context.MODE_PRIVATE);   // separate from the link settings
    }

    // ---------------------------------------------------------------- settings
    String deviceId() {
        String id = prefs.getString("id", null);
        if (id == null) {
            id = UUID.randomUUID().toString().replace("-", "").substring(0, 16);
            prefs.edit().putString("id", id).apply();
        }
        return id;
    }

    String name() {
        String n = prefs.getString("name", null);
        if (n != null && !n.trim().isEmpty()) return n;
        String dn = null;
        try {
            dn = Settings.Global.getString(app.getContentResolver(), "device_name");
        } catch (RuntimeException ignored) { }
        return dn != null && !dn.trim().isEmpty() ? dn.trim() : Build.MODEL;
    }

    void setName(String n) {
        n = n == null ? "" : n.trim().replaceAll("\\s+", " ");
        if (n.length() > 40) n = n.substring(0, 40);
        prefs.edit().putString("name", n).apply();
        if (beacon != null) beacon.poke();
    }

    boolean visible() { return prefs.getBoolean("visible", true); }

    void setVisible(boolean v) {
        prefs.edit().putBoolean("visible", v).apply();
        if (beacon != null) beacon.poke();
    }

    boolean soundsOn() { return prefs.getBoolean("sounds", true); }

    void setSounds(boolean on) { prefs.edit().putBoolean("sounds", on).apply(); }

    // ---------------------------------------------------------------- start / stop with the screens
    void attach(Ui u) {
        ui = u;
        main.removeCallbacks(stopIfIdle);
        if (server == null && !starting) start();
        u.peersChanged(peers);
    }

    void detach(Ui u) {
        if (ui == u) ui = null;
        main.removeCallbacks(stopIfIdle);
        main.postDelayed(stopIfIdle, 2000);   // switching between iDrop screens doesn't restart everything
    }

    private final Runnable stopIfIdle = () -> {
        if (ui == null && sending == 0) stop();
    };

    List<Beacon.Peer> peers() { return peers; }

    List<Row> rows() {
        synchronized (rows) {
            return new ArrayList<>(rows.values());
        }
    }

    private void start() {
        starting = true;
        loadSounds();
        new Thread(() -> {
            try {
                WifiManager wm = app.getSystemService(WifiManager.class);
                if (wm != null) {
                    lock = wm.createMulticastLock("idrop");   // Wi-Fi chips drop broadcasts without this
                    lock.setReferenceCounted(false);
                    lock.acquire();
                }
                PeerServer s = new PeerServer(this, this::openTarget);
                port = s.start(8765);
                Beacon b = new Beacon(deviceId(), () -> {
                    if (!visible()) return null;
                    Map<String, Object> i = new LinkedHashMap<>();
                    i.put("name", name());
                    i.put("kind", "phone");
                    i.put("port", port);
                    return i;
                }, list -> main.post(() -> {
                    peers = list;
                    if (ui != null) ui.peersChanged(list);
                })).start();
                main.post(() -> {
                    server = s;
                    beacon = b;
                    starting = false;
                });
            } catch (IOException | RuntimeException e) {
                main.post(() -> {
                    starting = false;
                    if (ui != null) ui.message("Nearby sharing isn't available on this network.", false);
                });
            }
        }, "idrop-start").start();
    }

    private void stop() {
        Beacon b = beacon;
        PeerServer s = server;
        WifiManager.MulticastLock l = lock;
        beacon = null;
        server = null;
        peers = new ArrayList<>();
        new Thread(() -> {   // closing sockets off the main thread
            if (b != null) b.stop();
            if (s != null) s.stop();
            if (l != null && l.isHeld()) l.release();
        }, "idrop-stop").start();
    }

    // ---------------------------------------------------------------- receiving
    @Override
    public boolean accepting() { return visible() && ui != null; }   // only while iDrop is open on screen

    @Override
    public void onAsk(PeerServer.Ask ask) {
        main.post(() -> {
            if (ui != null && server != null) {
                play("received");
                ui.ask(ask);
            } else if (server != null) {
                server.answer(ask.ticket, false);
            }
        });
    }

    boolean answer(PeerServer.Ask ask, boolean yes) {
        return server != null && server.answer(ask.ticket, yes);
    }

    @Override
    public void onReceiveStart(String id, String name, long size, String from) {
        update(new Row("in-" + id, "↓  " + name + "  · from " + from, size, "Receiving…", BUSY));
    }

    @Override
    public void onReceiveProgress(String id, long done, long size) {
        Row r = row("in-" + id);
        if (r != null) update(r.with("Receiving " + (size > 0 ? done * 100 / size : 100) + "%", BUSY));
    }

    @Override
    public void onReceiveDone(String id, String saved, long size, String from) {
        Row r = row("in-" + id);
        if (r != null) update(new Row(r.id, "↓  " + saved + "  · from " + from, size,
                "✓ Saved in Downloads › iDrop", OK));
        main.post(() -> {
            play("received");
            if (ui != null) ui.message("✓ Received " + saved + " from " + from, true);
        });
    }

    @Override
    public void onReceiveFailed(String id, String name, String reason) {
        Row r = row("in-" + id);
        if (r != null) update(r.with("✗ " + reason, BAD));
        main.post(() -> play("error"));
    }

    /** Saves into Downloads/iDrop through MediaStore (no storage permission needed on Android 10+). */
    private PeerServer.Target openTarget(String name, String mime, long size) throws IOException {
        ContentResolver cr = app.getContentResolver();
        if (mime == null || mime.isEmpty() || mime.startsWith("application/octet-stream")) {
            int dot = name.lastIndexOf('.');
            String guess = dot > 0 ? MimeTypeMap.getSingleton().getMimeTypeFromExtension(
                    name.substring(dot + 1).toLowerCase(Locale.ROOT)) : null;
            mime = guess != null ? guess : "application/octet-stream";
        }
        ContentValues v = new ContentValues();
        v.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        v.put(MediaStore.MediaColumns.MIME_TYPE, mime.split(";")[0].trim());
        v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/iDrop");
        v.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
        if (uri == null) throw new IOException("The phone couldn't create the file.");
        OutputStream out = cr.openOutputStream(uri);
        if (out == null) {
            cr.delete(uri, null, null);
            throw new IOException("The phone couldn't create the file.");
        }
        return new PeerServer.Target() {
            public OutputStream out() { return out; }

            public String commit() throws IOException {
                out.close();
                ContentValues done = new ContentValues();
                done.put(MediaStore.MediaColumns.IS_PENDING, 0);
                cr.update(uri, done, null, null);
                try (Cursor c = cr.query(uri, new String[]{MediaStore.MediaColumns.DISPLAY_NAME}, null, null, null)) {
                    if (c != null && c.moveToFirst() && !c.isNull(0)) return c.getString(0);   // e.g. "photo (1).jpg"
                }
                return name;
            }

            public void abort() {
                try {
                    out.close();
                } catch (IOException ignored) { }
                cr.delete(uri, null, null);
            }
        };
    }

    // ---------------------------------------------------------------- sending
    /** Returns the Activity row ids of this send (one per file). */
    List<String> send(Beacon.Peer to, List<PeerClient.Source> items) {
        int job = ++jobs;
        List<String> ids = new ArrayList<>();
        for (int i = 0; i < items.size(); i++) {
            String id = "out-" + job + "-" + i;
            ids.add(id);
            update(new Row(id, "↗  " + items.get(i).name() + "  · to " + to.name, items.get(i).size(),
                    "Asking…", WAIT));
        }
        sending++;
        new Thread(() -> PeerClient.send(to.ip, to.port, to.name, to.id, items, name(), deviceId(), new PeerClient.Events() {
            public void waiting() {
                for (String id : ids) set(id, "Waiting for " + to.name + " to accept", WAIT);
                msg("Waiting for " + to.name + " to accept…", true);
            }
            public void accepted() { for (String id : ids) set(id, "Accepted", BUSY); }
            public void progress(int i, long done, long size) {
                set(ids.get(i), "Sending " + (size > 0 ? done * 100 / size : 100) + "%", BUSY);
            }
            public void fileDone(int i, String saved) { set(ids.get(i), "✓ Sent", OK); }
            public void finished() {
                main.post(() -> { sending--; play("sent"); });
                msg("✓ Sent " + items.size() + (items.size() == 1 ? " file" : " files") + " to " + to.name, true);
            }
            public void failed(String reason) {
                for (String id : ids) {
                    Row r = row(id);
                    if (r != null && r.state != OK) set(id, reason.contains("declined") ? "✗ Declined" : "✗ Not sent", BAD);
                }
                main.post(() -> { sending--; play("error"); });
                msg("✗ " + reason, false);
            }
        }, null), "idrop-send").start();
        return ids;
    }

    /** The AirDrop-style prompt. Declines by itself after 60 seconds. */
    static void showAsk(android.app.Activity act, Peers peers, PeerServer.Ask a, Ui ui) {
        int n = a.names.size();
        StringBuilder msg = new StringBuilder(n + (n == 1 ? " file" : " files")
                + (a.total > 0 ? " (" + Conn.size(a.total) + ")" : "") + "\n");
        for (int i = 0; i < Math.min(5, n); i++) msg.append("\n\u2022 ").append(a.names.get(i));
        if (n > 5) msg.append("\n\u2026 and ").append(n - 5).append(" more");
        android.app.AlertDialog d = new android.app.AlertDialog.Builder(act)
                .setTitle(a.from + " wants to send you")
                .setMessage(msg.toString())
                .setCancelable(false)
                .setPositiveButton("Accept", (x, w) -> {
                    if (peers.answer(a, true)) ui.message("Receiving from " + a.from + "\u2026", true);
                    else ui.message("Too late: the request expired. Ask them to send again.", false);
                })
                .setNegativeButton("Decline", (x, w) -> peers.answer(a, false))
                .create();
        d.show();
        peers.main.postDelayed(() -> {
            if (d.isShowing()) {
                d.dismiss();
                peers.answer(a, false);
            }
        }, PeerServer.ASK_TIMEOUT_MS);
    }

    // ---------------------------------------------------------------- helpers
    private Row row(String id) {
        synchronized (rows) {
            return rows.get(id);
        }
    }

    private void set(String id, String status, int state) {
        Row r = row(id);
        if (r != null) update(r.with(status, state));
    }

    private void update(Row r) {
        synchronized (rows) {
            rows.put(r.id, r);
            while (rows.size() > 60) rows.remove(rows.keySet().iterator().next());
        }
        main.post(() -> {
            if (ui != null) ui.row(r);
        });
    }

    private void msg(String text, boolean ok) {
        main.post(() -> {
            if (ui != null) ui.message(text, ok);
        });
    }

    private void loadSounds() {
        if (sounds != null) return;
        sounds = new SoundPool.Builder().setMaxStreams(2).setAudioAttributes(new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_NOTIFICATION_EVENT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()).build();
        soundIds.put("received", sounds.load(app, R.raw.received, 1));
        soundIds.put("sent", sounds.load(app, R.raw.sent, 1));
        soundIds.put("error", sounds.load(app, R.raw.error, 1));
    }

    /** Same three sounds as the computer app; one per burst. Call on the main thread. */
    void play(String name) {
        if (!soundsOn() || sounds == null) return;
        long now = System.currentTimeMillis();
        Long last = lastSound.get(name);
        if (last != null && now - last < 700) return;
        lastSound.put(name, now);
        Integer id = soundIds.get(name);
        if (id != null) sounds.play(id, 1f, 1f, 1, 0, 1f);
    }
}
