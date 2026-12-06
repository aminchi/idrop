package com.idrop.companion;

import android.app.Activity;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.res.AssetFileDescriptor;
import android.content.res.ColorStateList;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.view.View;
import android.view.WindowManager;
import android.webkit.MimeTypeMap;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/** "Send to computer" in Android's Share menu: uploads what was shared, with progress and a clear result. */
public class ShareActivity extends Activity implements Peers.Ui {

    private static final class Item {
        Uri uri;          // a shared file...
        byte[] text;      // ...or shared text
        String name, mime;
        long size = -1;
        boolean done;
        TextView status;
        ProgressBar bar;
    }

    private Ui ui;
    private Conn conn;
    private final List<Item> items = new ArrayList<>();
    private LinearLayout col;
    private TextView title;
    private LinearLayout buttons;
    private volatile boolean running;
    private Peers peers;
    private LinearLayout choices, peerRows;
    private boolean choosing;
    private final java.util.Set<String> selected = new java.util.HashSet<>();
    private final java.util.Map<String, Beacon.Peer> rowPeer = new java.util.HashMap<>();
    private final java.util.Map<String, Integer> rowState = new java.util.HashMap<>();
    private boolean sentDone;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        ui = new Ui(this);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(ui.bg);
        ui.fitSystemBars(root);
        ScrollView sv = new ScrollView(this);
        col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(ui.dp(20), ui.dp(24), ui.dp(20), ui.dp(24));
        sv.addView(col);
        root.addView(sv);
        setContentView(root);

        title = ui.text("Send to computer", 26, ui.fg, true);
        col.addView(title);

        conn = Conn.load(this);
        collect(getIntent());

        // Shared just an iDrop link (e.g. from Google Lens after scanning the QR)? Use it to connect.
        if (items.size() == 1 && items.get(0).text != null) {
            Conn c = Conn.parse(new String(items.get(0).text, StandardCharsets.UTF_8));
            if (c != null && c.isLocal()) {
                connectFromLink(c);
                return;
            }
        }
        if (items.isEmpty()) {
            message("Nothing to send", "That app didn't share a file or text iDrop can read.", false);
            return;
        }
        peers = Peers.get(this);
        title.setText(items.size() == 1 ? "Send to\u2026" : "Send " + items.size() + " items to\u2026");
        choices = new LinearLayout(this);
        choices.setOrientation(LinearLayout.VERTICAL);
        col.addView(choices, ui.matchWrap(12));
        choosing = true;
        showChoices(peers.peers());
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (peers != null) peers.attach(this);
    }

    @Override
    protected void onPause() {
        if (peers != null) peers.detach(this);
        super.onPause();
    }

    // ---------------------------------------------------------------- choose where to send
    private void showChoices(List<Beacon.Peer> list) {
        choices.removeAllViews();
        LinearLayout devs = new LinearLayout(this);
        devs.setOrientation(LinearLayout.VERTICAL);
        choices.addView(devs);
        DeviceList.render(this, ui, devs, list, selected, this::sendToPeers);
        if (conn != null) {
            Button b = ui.button("\uD83D\uDD17  " + conn.label() + "  (computer link)", false);
            b.setGravity(android.view.Gravity.START | android.view.Gravity.CENTER_VERTICAL);
            b.setOnClickListener(v -> sendToLink());
            choices.addView(b, ui.matchWrap(8));
        }
        if (list.isEmpty()) {
            LinearLayout r = new LinearLayout(this);
            r.setGravity(android.view.Gravity.CENTER_VERTICAL);
            r.addView(new ProgressBar(this), new LinearLayout.LayoutParams(ui.dp(22), ui.dp(22)));
            TextView t = ui.text(peers.visible() ? "Looking for nearby devices\u2026 iDrop must be open on the other "
                    + "phone or computer, on the same Wi-Fi." : "Nearby sharing is off. Turn on \u201cVisible\u201d in iDrop.",
                    14, ui.mut, false);
            t.setPadding(ui.dp(10), 0, 0, 0);
            r.addView(t, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
            choices.addView(r, ui.matchWrap(12));
        }
        Button cancel = ui.button("Cancel", false);
        cancel.setOnClickListener(v -> finish());
        choices.addView(cancel, ui.matchWrap(16));
    }

    /** Saved computer link: upload straight to its page, like before. */
    private void sendToLink() {
        choosing = false;
        col.removeView(choices);
        title.setText("Sending\u2026");
        TextView to = ui.text("To " + conn.label(), 14, ui.mut, false);
        col.addView(to, ui.matchWrap(2));
        for (Item it : items) addRow(it);
        buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.VERTICAL);
        col.addView(buttons, ui.matchWrap(16));
        startSending();
    }

    /** One or more nearby phones/computers: each is asked to accept, all at the same time. */
    private void sendToPeers(List<Beacon.Peer> to) {
        choosing = false;
        sentDone = false;
        rowPeer.clear();
        rowState.clear();
        col.removeView(choices);
        title.setText(to.size() == 1 ? "Sending to " + to.get(0).name : "Sending to " + to.size() + " devices");
        title.setTextColor(ui.fg);
        col.addView(ui.text("Each one is asked to accept.", 14, ui.mut, false), ui.matchWrap(2));
        peerRows = new LinearLayout(this);
        peerRows.setOrientation(LinearLayout.VERTICAL);
        col.addView(peerRows, ui.matchWrap(8));
        buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.VERTICAL);
        col.addView(buttons, ui.matchWrap(16));
        running = true;
        new Thread(() -> {
            try {
                List<PeerClient.Source> sources = new ArrayList<>();
                List<Uri> uris = new ArrayList<>();
                for (Item it : items) {
                    if (it.text != null) sources.add(Sources.text(new String(it.text, StandardCharsets.UTF_8)));
                    else uris.add(it.uri);
                }
                sources.addAll(Sources.fromUris(this, uris));
                runOnUiThread(() -> {
                    for (Beacon.Peer p : to) for (String id : peers.send(p, sources)) rowPeer.put(id, p);
                });
            } catch (Exception e) {
                runOnUiThread(() -> showResult("\u2717 Couldn't read those files: " + e.getMessage(), new ArrayList<>()));
            }
        }).start();
    }

    // ---------------------------------------------------------------- Peers.Ui
    @Override
    public void peersChanged(List<Beacon.Peer> list) {
        if (choosing) showChoices(list);
    }

    @Override
    public void ask(PeerServer.Ask a) {
        Peers.showAsk(this, peers, a, this);
    }

    @Override
    public void row(Peers.Row r) {
        if (peerRows == null || !rowPeer.containsKey(r.id)) return;
        View v = peerRows.findViewWithTag(r.id);
        LinearLayout card;
        if (v == null) {
            card = ui.cardBox();
            card.setTag(r.id);
            card.addView(ui.text(r.title.replaceFirst("^\u2197\\s+", ""), 16, ui.fg, true));
            card.addView(ui.text("", 14, ui.mut, false), ui.matchWrap(2));
            peerRows.addView(card, ui.matchWrap(10));
        } else {
            card = (LinearLayout) v;
        }
        TextView st = (TextView) card.getChildAt(1);
        st.setText((r.size >= 0 ? Conn.size(r.size) + " \u00b7 " : "") + r.status);
        st.setTextColor(r.state == Peers.OK ? ui.ok : r.state == Peers.BAD ? ui.bad : r.state == Peers.BUSY ? ui.acc : ui.mut);
        rowState.put(r.id, r.state);
        int finished = 0;
        java.util.Set<Beacon.Peer> failed = new java.util.LinkedHashSet<>();
        for (String id : rowPeer.keySet()) {
            Integer st2 = rowState.get(id);
            if (st2 != null && (st2 == Peers.OK || st2 == Peers.BAD)) finished++;
            if (st2 != null && st2 == Peers.BAD) failed.add(rowPeer.get(id));
        }
        if (finished == rowPeer.size()) {
            int n = new java.util.HashSet<>(rowPeer.values()).size();
            showResult(failed.isEmpty() ? (n == 1 ? "\u2713 Sent" : "\u2713 Sent to all " + n + " devices")
                    : "\u2717 " + failed.size() + " of " + n + " didn't get it", new ArrayList<>(failed));
        }
    }

    @Override
    public void message(String text, boolean ok) {
        // results are worked out from the Activity rows (see row()); nothing else to show here
    }

    private void showResult(String text, List<Beacon.Peer> failed) {
        if (sentDone || buttons == null) return;
        sentDone = true;
        running = false;
        boolean ok = text.startsWith("\u2713");
        title.setText(text);
        title.setTextColor(ok ? ui.ok : ui.bad);
        buttons.removeAllViews();
        if (!failed.isEmpty()) {
            Button again = ui.button(failed.size() == 1 ? "Try " + failed.get(0).name + " again"
                    : "Try those " + failed.size() + " again", true);
            again.setOnClickListener(v -> {
                col.removeView(peerRows);
                col.removeView(buttons);
                sendToPeers(failed);
            });
            buttons.addView(again, ui.matchWrap(12));
        }
        Button done2 = ui.button("Done", ok);
        done2.setOnClickListener(v -> finish());
        buttons.addView(done2, ui.matchWrap(10));
    }

    // ---------------------------------------------------------------- what was shared
    @SuppressWarnings("deprecation")
    private void collect(Intent in) {
        if (in == null) return;
        List<Uri> uris = new ArrayList<>();
        if (Intent.ACTION_SEND_MULTIPLE.equals(in.getAction())) {
            ArrayList<Uri> list = Build.VERSION.SDK_INT >= 33
                    ? in.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri.class)
                    : in.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (list != null) uris.addAll(list);
        } else {
            Uri u = Build.VERSION.SDK_INT >= 33
                    ? in.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class)
                    : in.getParcelableExtra(Intent.EXTRA_STREAM);
            if (u != null) uris.add(u);
        }
        if (uris.isEmpty() && in.getClipData() != null) {
            ClipData cd = in.getClipData();
            for (int i = 0; i < cd.getItemCount(); i++) if (cd.getItemAt(i).getUri() != null) uris.add(cd.getItemAt(i).getUri());
        }
        ContentResolver cr = getContentResolver();
        for (Uri u : uris) {
            Item it = new Item();
            it.uri = u;
            it.mime = cr.getType(u);
            try (Cursor c = cr.query(u, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null)) {
                if (c != null && c.moveToFirst()) {
                    if (!c.isNull(0)) it.name = c.getString(0);
                    if (!c.isNull(1)) it.size = c.getLong(1);
                }
            } catch (RuntimeException ignored) { }
            if (it.name == null || it.name.trim().isEmpty()) it.name = u.getLastPathSegment();
            if (it.name == null || it.name.trim().isEmpty()) it.name = "file-" + stamp();
            if (!it.name.contains(".") && it.mime != null) {
                String ext = MimeTypeMap.getSingleton().getExtensionFromMimeType(it.mime);
                if (ext != null) it.name += "." + ext;
            }
            items.add(it);
        }
        if (items.isEmpty()) {
            CharSequence t = in.getCharSequenceExtra(Intent.EXTRA_TEXT);
            if (t != null && t.toString().trim().length() > 0) {
                Item it = new Item();
                it.text = t.toString().getBytes(StandardCharsets.UTF_8);
                it.name = "text-" + stamp() + ".txt";
                it.mime = "text/plain";
                it.size = it.text.length;
                items.add(it);
            }
        }
    }

    private static String stamp() {
        return new SimpleDateFormat("yyyy-MM-dd-HHmmss", Locale.US).format(new Date());
    }

    // ---------------------------------------------------------------- sending
    private void addRow(Item it) {
        LinearLayout card = ui.cardBox();
        col.addView(card, ui.matchWrap(12));
        TextView name = ui.text((it.text != null ? "Text" : it.name), 16, ui.fg, true);
        card.addView(name);
        it.status = ui.text(it.size >= 0 ? Conn.size(it.size) + " · waiting" : "waiting", 14, ui.mut, false);
        card.addView(it.status, ui.matchWrap(2));
        it.bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        it.bar.setMax(1000);
        it.bar.setProgressTintList(ColorStateList.valueOf(ui.acc));
        card.addView(it.bar, ui.matchWrap(6));
    }

    private void startSending() {
        running = true;
        buttons.removeAllViews();
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);  // a sleeping phone stops uploads
        new Thread(() -> {
            int total = 0;
            for (Item it : items) if (!it.done) total++;
            int n = 0;
            for (Item it : items) {
                if (it.done) continue;
                n++;
                final int num = n, of = total;
                runOnUiThread(() -> title.setText(of == 1 ? "Sending…" : "Sending " + num + " of " + of + "…"));
                send(it);
            }
            runOnUiThread(this::finished);
        }).start();
    }

    private void send(Item it) {
        File tmp = null;
        try {
            ui(it, "Starting…", ui.mut, 0);
            long size = it.size;
            InputStream in;
            if (it.text != null) {
                in = new ByteArrayInputStream(it.text);
            } else {
                if (size < 0) size = lengthOf(it.uri);
                if (size < 0) {   // the app didn't say how big it is: copy it first so the computer knows
                    tmp = File.createTempFile("idrop", ".tmp", getCacheDir());
                    try (InputStream src = open(it.uri); OutputStream dst = new FileOutputStream(tmp)) {
                        Conn.copy(src, dst);
                    }
                    size = tmp.length();
                    in = new FileInputStream(tmp);
                } else {
                    in = open(it.uri);
                }
            }
            final long total = size;
            String saved;
            try (InputStream src = in) {
                saved = conn.upload(src, total, it.name, it.mime, (done, all) -> {
                    int pct = all > 0 ? (int) (done * 100 / all) : 100;
                    ui(it, pct + "% · " + Conn.size(done) + " of " + Conn.size(all), ui.mut, all > 0 ? done * 1000 / all : 1000);
                });
            }
            it.done = true;
            ui(it, "✓ Saved as " + saved, ui.ok, 1000);
        } catch (IOException | RuntimeException e) {
            String why = e instanceof IOException && e.getMessage() != null ? e.getMessage()
                    : "Couldn't read this file on the phone.";
            if (e instanceof SecurityException) why = "This app wasn't allowed to read the file. Share it again.";
            ui(it, "✗ " + why, ui.bad, -1);
        } finally {
            if (tmp != null) //noinspection ResultOfMethodCallIgnored
                tmp.delete();
        }
    }

    private InputStream open(Uri u) throws IOException {
        InputStream in = getContentResolver().openInputStream(u);
        if (in == null) throw new IOException("Couldn't open this file on the phone.");
        return in;
    }

    private long lengthOf(Uri u) {
        try (AssetFileDescriptor fd = getContentResolver().openAssetFileDescriptor(u, "r")) {
            return fd == null ? -1 : fd.getLength();
        } catch (IOException | RuntimeException e) {
            return -1;
        }
    }

    private void ui(Item it, String status, int color, long progress) {
        runOnUiThread(() -> {
            it.status.setText(status);
            it.status.setTextColor(color);
            if (progress >= 0) it.bar.setProgress((int) progress);
            it.bar.setVisibility(progress < 0 ? View.GONE : View.VISIBLE);
        });
    }

    private void finished() {
        running = false;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        int failed = 0;
        for (Item it : items) if (!it.done) failed++;
        int all = items.size();
        if (failed == 0) {
            title.setText(all == 1 ? "✓ Sent" : "✓ All " + all + " sent");
            title.setTextColor(ui.ok);
        } else {
            title.setText(all == 1 ? "✗ Not sent" : "✗ " + failed + " of " + all + " failed");
            title.setTextColor(ui.bad);
            Button retry = ui.button(failed == 1 ? "Retry" : "Retry " + failed + " failed", true);
            retry.setOnClickListener(v -> {
                title.setTextColor(ui.fg);
                startSending();
            });
            buttons.addView(retry, ui.matchWrap(0));
        }
        Button done = ui.button("Done", failed == 0);
        done.setOnClickListener(v -> finish());
        buttons.addView(done, ui.matchWrap(failed == 0 ? 0 : 10));
    }

    // ---------------------------------------------------------------- not connected / connect from a link
    private void showNotConnected() {
        message("Connect to your computer first",
                "Open the iDrop app and type the link shown under the QR code in iDrop on your computer. "
                        + "Then share again and choose “Send to computer”.", true);
    }

    private void connectFromLink(Conn c) {
        title.setText("Connecting…");
        TextView t = ui.text("Connecting to " + c.label() + "…", 16, ui.mut, false);
        col.addView(t, ui.matchWrap(8));
        new Thread(() -> {
            String err = c.check();
            runOnUiThread(() -> {
                col.removeView(t);
                if (err == null) {
                    c.save(this);
                    title.setText("✓ Connected");
                    title.setTextColor(ui.ok);
                    col.addView(ui.text("Now share any photo or file and choose “Send to computer”.",
                            16, ui.fg, false), ui.matchWrap(8));
                    Button done = ui.button("Done", true);
                    done.setOnClickListener(v -> finish());
                    col.addView(done, ui.matchWrap(20));
                } else {
                    title.setText("✗ Couldn't connect");
                    title.setTextColor(ui.bad);
                    col.addView(ui.text(err, 16, ui.fg, false), ui.matchWrap(8));
                    Button close = ui.button("Close", false);
                    close.setOnClickListener(v -> finish());
                    col.addView(close, ui.matchWrap(20));
                }
            });
        }).start();
    }

    private void message(String head, String body, boolean openApp) {
        title.setText(head);
        col.addView(ui.text(body, 16, ui.fg, false), ui.matchWrap(8));
        if (openApp) {
            Button open = ui.button("Open iDrop", true);
            open.setOnClickListener(v -> {
                startActivity(new Intent(this, MainActivity.class));
                finish();
            });
            col.addView(open, ui.matchWrap(20));
        }
        Button close = ui.button("Close", false);
        close.setOnClickListener(v -> finish());
        col.addView(close, ui.matchWrap(10));
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (!running) super.onBackPressed();
        else moveTaskToBack(true);   // keep sending in the background instead of cancelling
    }
}
