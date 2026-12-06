package com.idrop.companion;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;

import java.net.URLDecoder;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class MainActivity extends Activity implements Peers.Ui {
    private static final int REQ_FILES = 1, REQ_SEND = 2;

    private Peers peers;
    private boolean home;                    // the home screen (Nearby + Activity) is showing
    private LinearLayout peerList, activityList;
    private TextView homeStatus, nameLine;
    private final Map<String, View> rowViews = new HashMap<>();
    private List<Beacon.Peer> pendingPeers;  // who the file picker is choosing files for
    private final java.util.Set<String> selected = new java.util.HashSet<>();
    private TextView nearbyTitle;

    private Ui ui;
    private FrameLayout root;
    private WebView web;
    private Conn conn;
    private ValueCallback<Uri[]> fileCallback;
    private TextView setupStatus;
    private EditText linkInput;
    private Button connectBtn;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        ui = new Ui(this);
        root = new FrameLayout(this);
        root.setBackgroundColor(ui.bg);
        ui.fitSystemBars(root);
        setContentView(root);

        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::goBack);
        }
        peers = Peers.get(this);
        conn = Conn.load(this);
        if (!handleLink(getIntent())) showHome();
    }

    @Override
    protected void onResume() {
        super.onResume();
        peers.attach(this);   // visible to nearby devices only while iDrop is open
    }

    @Override
    protected void onPause() {
        peers.detach(this);
        super.onPause();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleLink(intent);
    }

    /** idrop://connect?url=... from the "Connect the iDrop app" button on the iDrop page. */
    private boolean handleLink(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data == null || !"idrop".equals(data.getScheme())) return false;
        Conn c = Conn.parse(data.toString());
        showSetup(null, false);
        if (c == null) {
            setStatus("That connect link didn't work. Type the link shown under the QR code in iDrop instead.", true);
        } else {
            linkInput.setText(c.label() + "/" + c.code);
            connect(c);
        }
        return true;
    }

    // ---------------------------------------------------------------- home: Nearby + Activity
    private void showHome() {
        destroyWeb();
        root.removeAllViews();
        home = true;
        rowViews.clear();
        ScrollView sv = new ScrollView(this);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(ui.dp(20), ui.dp(20), ui.dp(20), ui.dp(24));
        sv.addView(col);
        root.addView(sv);

        col.addView(ui.text("iDrop", 32, ui.fg, true));
        nameLine = ui.text("", 15, ui.mut, false);
        nameLine.setPadding(0, ui.dp(2), 0, ui.dp(2));
        nameLine.setOnClickListener(v -> settingsDialog());
        col.addView(nameLine);
        paintName();
        homeStatus = ui.text("", 15, ui.mut, false);
        homeStatus.setVisibility(View.GONE);
        col.addView(homeStatus, ui.matchWrap(8));

        LinearLayout nearby = ui.cardBox();
        col.addView(nearby, ui.matchWrap(16));
        nearbyTitle = ui.text("Nearby", 19, ui.fg, true);
        nearby.addView(nearbyTitle);
        nearby.addView(ui.text("Tick one or more devices, or tap a device's Send. Each one is asked to accept.",
                14, ui.mut, false), ui.matchWrap(2));
        peerList = new LinearLayout(this);
        peerList.setOrientation(LinearLayout.VERTICAL);
        nearby.addView(peerList, ui.matchWrap(8));
        peersChanged(peers.peers());

        LinearLayout act = ui.cardBox();
        col.addView(act, ui.matchWrap(16));
        act.addView(ui.text("Activity", 19, ui.fg, true));
        activityList = new LinearLayout(this);
        activityList.setOrientation(LinearLayout.VERTICAL);
        act.addView(activityList, ui.matchWrap(4));
        List<Peers.Row> rs = peers.rows();
        if (rs.isEmpty()) activityList.addView(ui.text("Nothing sent or received yet.", 14, ui.mut, false));
        for (Peers.Row r : rs) row(r);

        LinearLayout link = ui.cardBox();
        col.addView(link, ui.matchWrap(16));
        conn = Conn.load(this);
        if (conn != null) {
            link.addView(ui.text("Computer page", 19, ui.fg, true));
            link.addView(ui.text("Files shared on the page of " + conn.label() + ", and older iDrop computers.",
                    14, ui.mut, false), ui.matchWrap(2));
            Button open = ui.button("Open the page", false);
            open.setOnClickListener(v -> showWeb());
            link.addView(open, ui.matchWrap(10));
        } else {
            link.addView(ui.text("Computer page (optional)", 19, ui.fg, true));
            link.addView(ui.text("Computers with iDrop appear under Nearby by themselves. To use a computer's "
                    + "page instead (for files it shares there), connect with the link under its QR code.",
                    14, ui.mut, false), ui.matchWrap(2));
            Button add = ui.button("Connect with a link", false);
            add.setOnClickListener(v -> showSetup(null, false));
            link.addView(add, ui.matchWrap(10));
        }
    }

    private void paintName() {
        if (nameLine == null) return;
        nameLine.setText((peers.visible() ? "Visible as “" + peers.name() + "”" : "Hidden from nearby devices")
                + "  ·  Change");
        nameLine.setTextColor(peers.visible() ? ui.mut : ui.bad);
    }

    private void settingsDialog() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(ui.dp(22), ui.dp(8), ui.dp(22), 0);
        box.addView(ui.text("Name others see", 14, ui.mut, false));
        EditText name = new EditText(this);
        name.setSingleLine(true);
        name.setText(peers.name());
        name.setSelectAllOnFocus(true);
        box.addView(name);
        Switch vis = new Switch(this);
        vis.setText("Visible to nearby devices");
        vis.setChecked(peers.visible());
        box.addView(vis, ui.matchWrap(10));
        Switch snd = new Switch(this);
        snd.setText("Sounds");
        snd.setChecked(peers.soundsOn());
        box.addView(snd, ui.matchWrap(6));
        new AlertDialog.Builder(this).setTitle("iDrop on this phone").setView(box)
                .setPositiveButton("Save", (d, w) -> {
                    peers.setName(name.getText().toString());
                    peers.setVisible(vis.isChecked());
                    peers.setSounds(snd.isChecked());
                    paintName();
                    peersChanged(peers.peers());
                })
                .setNegativeButton("Cancel", null).show();
    }

    private void pickFilesFor(List<Beacon.Peer> to) {
        pendingPeers = to;
        Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
        pick.addCategory(Intent.CATEGORY_OPENABLE);
        pick.setType("*/*");
        pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        try {
            startActivityForResult(Intent.createChooser(pick, to.size() == 1 ? "Send to " + to.get(0).name
                    : "Send to " + to.size() + " devices"), REQ_SEND);
        } catch (RuntimeException e) {
            message("No app found to pick files.", false);
        }
    }

    // ---------------------------------------------------------------- Peers.Ui
    @Override
    public void peersChanged(List<Beacon.Peer> list) {
        if (!home || peerList == null) return;
        nearbyTitle.setText(list.isEmpty() ? "Nearby" : "Nearby (" + list.size() + ")");
        peerList.removeAllViews();
        if (!peers.visible()) {
            peerList.addView(ui.text("You're hidden. Tap “Change” above to be visible again.", 14, ui.bad, false));
            return;
        }
        if (list.isEmpty()) {
            LinearLayout r = new LinearLayout(this);
            r.setGravity(Gravity.CENTER_VERTICAL);
            ProgressBar spin = new ProgressBar(this);
            r.addView(spin, new LinearLayout.LayoutParams(ui.dp(22), ui.dp(22)));
            TextView t = ui.text("Looking for devices… Open iDrop on another phone or a computer on the same Wi-Fi.",
                    14, ui.mut, false);
            t.setPadding(ui.dp(10), 0, 0, 0);
            r.addView(t, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
            peerList.addView(r);
            return;
        }
        DeviceList.render(this, ui, peerList, list, selected, this::pickFilesFor);
    }

    @Override
    public void ask(PeerServer.Ask a) {
        Peers.showAsk(this, peers, a, this);
    }

    @Override
    public void row(Peers.Row r) {
        if (!home || activityList == null) return;
        if (rowViews.isEmpty()) activityList.removeAllViews();   // drop the "Nothing yet" line
        LinearLayout box = (LinearLayout) rowViews.get(r.id);
        if (box == null) {
            box = new LinearLayout(this);
            box.setOrientation(LinearLayout.VERTICAL);
            box.setPadding(0, ui.dp(8), 0, ui.dp(8));
            box.addView(ui.text("", 15, ui.fg, true));
            box.addView(ui.text("", 13, ui.mut, false));
            activityList.addView(box, 0);
            rowViews.put(r.id, box);
        }
        TextView title = (TextView) box.getChildAt(0), status = (TextView) box.getChildAt(1);
        title.setText(r.title);
        status.setText((r.size >= 0 ? Conn.size(r.size) + " · " : "") + r.status);
        status.setTextColor(r.state == Peers.OK ? ui.ok : r.state == Peers.BAD ? ui.bad
                : r.state == Peers.BUSY ? ui.acc : ui.mut);
    }

    @Override
    public void message(String text, boolean ok) {
        if (home && homeStatus != null) {
            homeStatus.setVisibility(View.VISIBLE);
            homeStatus.setText(text);
            homeStatus.setTextColor(ok ? ui.ok : ui.bad);
        } else {
            Toast.makeText(this, text, Toast.LENGTH_LONG).show();
        }
    }

    // ---------------------------------------------------------------- setup screen
    private void showSetup(String error, boolean prefill) {
        home = false;
        destroyWeb();
        root.removeAllViews();
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(ui.dp(20), ui.dp(24), ui.dp(20), ui.dp(24));
        sv.addView(col);
        root.addView(sv);

        col.addView(ui.text("iDrop", 32, ui.fg, true));
        TextView sub = ui.text("Send photos and files between this phone and your computer.", 16, ui.mut, false);
        col.addView(sub, ui.matchWrap(4));

        LinearLayout card = ui.cardBox();
        col.addView(card, ui.matchWrap(24));
        card.addView(ui.text("Connect to your computer", 19, ui.fg, true));
        card.addView(ui.text("1. On your computer (Windows, Mac or Linux), open iDrop.\n"
                + "2. Type the link shown under the QR code:", 15, ui.fg, false), ui.matchWrap(8));

        linkInput = new EditText(this);
        linkInput.setHint("192.168.1.50:8765/abcd");
        linkInput.setSingleLine(true);
        linkInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        linkInput.setImeOptions(EditorInfo.IME_ACTION_GO);
        linkInput.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
        linkInput.setTextColor(ui.fg);
        linkInput.setHintTextColor(ui.mut);
        GradientDrawable box = new GradientDrawable();
        box.setCornerRadius(ui.dp(10));
        box.setColor(ui.bg);
        box.setStroke(ui.dp(1), ui.mut);
        linkInput.setBackground(box);
        linkInput.setPadding(ui.dp(14), ui.dp(12), ui.dp(14), ui.dp(12));
        linkInput.setOnEditorActionListener((v, id, ev) -> {
            if (id == EditorInfo.IME_ACTION_GO || (ev != null && ev.getKeyCode() == KeyEvent.KEYCODE_ENTER)) {
                tryConnect();
                return true;
            }
            return false;
        });
        Conn old = Conn.load(this);
        if (prefill && old != null) linkInput.setText(old.label() + "/" + old.code);
        card.addView(linkInput, ui.matchWrap(10));

        connectBtn = ui.button("Connect", true);
        connectBtn.setOnClickListener(v -> tryConnect());
        card.addView(connectBtn, ui.matchWrap(12));

        Button paste = ui.button("Paste link", false);
        paste.setOnClickListener(v -> {
            ClipboardManager cm = getSystemService(ClipboardManager.class);
            ClipData clip = cm == null ? null : cm.getPrimaryClip();
            CharSequence t = clip != null && clip.getItemCount() > 0 ? clip.getItemAt(0).coerceToText(this) : null;
            if (t == null || t.toString().trim().isEmpty()) {
                setStatus("Nothing to paste. Copy the link first, or type it.", true);
            } else {
                linkInput.setText(t.toString().trim());
                tryConnect();
            }
        });
        card.addView(paste, ui.matchWrap(8));

        setupStatus = ui.text("", 15, ui.mut, false);
        setupStatus.setVisibility(View.GONE);
        card.addView(setupStatus, ui.matchWrap(12));

        LinearLayout tip = ui.cardBox();
        col.addView(tip, ui.matchWrap(16));
        tip.addView(ui.text("Other ways to connect", 16, ui.fg, true));
        tip.addView(ui.text("Scan the QR code in iDrop with your camera, open the page, "
                + "then tap “Connect the iDrop app”.", 15, ui.mut, false), ui.matchWrap(6));
        tip.addView(ui.text("After connecting", 16, ui.fg, true), ui.matchWrap(14));
        tip.addView(ui.text("In Photos, Files or any app, tap Share and choose “Send to computer”.",
                15, ui.mut, false), ui.matchWrap(6));

        if (error != null) setStatus(error, true);
    }

    private void setStatus(String msg, boolean isError) {
        if (setupStatus == null) return;
        setupStatus.setVisibility(msg == null || msg.isEmpty() ? View.GONE : View.VISIBLE);
        setupStatus.setText(msg);
        setupStatus.setTextColor(isError ? ui.bad : ui.mut);
    }

    private void tryConnect() {
        String raw = linkInput.getText().toString();
        Conn c = Conn.parse(raw);
        if (c == null) {
            setStatus(raw.trim().isEmpty() ? "Type the link shown under the QR code in iDrop on your computer."
                    : "That doesn't look like an iDrop link. It should look like 192.168.1.50:8765/abcd", true);
            return;
        }
        connect(c);
    }

    private void connect(Conn c) {
        connectBtn.setEnabled(false);
        connectBtn.setText("Connecting…");
        setStatus("Connecting to " + c.label() + "…", false);
        new Thread(() -> {
            String err = c.check();
            runOnUiThread(() -> {
                if (isFinishing()) return;
                connectBtn.setEnabled(true);
                connectBtn.setText("Connect");
                if (err == null) {
                    c.save(this);
                    conn = c;
                    Toast.makeText(this, "✓ Connected", Toast.LENGTH_SHORT).show();
                    showHome();
                } else {
                    setStatus("✗ " + err, true);
                }
            });
        }).start();
    }

    // ---------------------------------------------------------------- the iDrop page
    private void showWeb() {
        home = false;
        destroyWeb();
        root.removeAllViews();
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        root.addView(col);

        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(ui.dp(16), ui.dp(4), ui.dp(8), 0);
        TextView where = ui.text("Computer · " + conn.label(), 13, ui.mut, false);
        bar.addView(where, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        TextView change = ui.text("Change", 14, ui.acc, true);
        change.setPadding(ui.dp(12), ui.dp(10), ui.dp(12), ui.dp(10));
        change.setOnClickListener(v -> showSetup(null, true));
        bar.addView(change);
        col.addView(bar);

        web = new WebView(this);
        web.setBackgroundColor(ui.bg);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setUserAgentString(s.getUserAgentString() + " iDropApp/1.0");
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());
        web.setDownloadListener(this::download);
        col.addView(web, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1));
        web.loadUrl(conn.pageUrl());
    }

    private void showError(String msg) {
        home = false;
        destroyWeb();
        root.removeAllViews();
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setGravity(Gravity.CENTER_VERTICAL);
        col.setPadding(ui.dp(20), ui.dp(20), ui.dp(20), ui.dp(20));
        root.addView(col, new FrameLayout.LayoutParams(-1, -1));
        LinearLayout card = ui.cardBox();
        col.addView(card);
        card.addView(ui.text("⚠ Not connected", 20, ui.bad, true));
        card.addView(ui.text(msg, 16, ui.fg, false), ui.matchWrap(8));
        Button retry = ui.button("Try again", true);
        retry.setOnClickListener(v -> showWeb());
        card.addView(retry, ui.matchWrap(16));
        Button other = ui.button("Connect to a different computer", false);
        other.setOnClickListener(v -> showSetup(null, true));
        card.addView(other, ui.matchWrap(8));
    }

    private void destroyWeb() {
        if (web != null) {
            web.stopLoading();
            web.destroy();
            web = null;
        }
    }

    private boolean sameServer(Uri u) {
        Uri b = Uri.parse(conn.base);
        return b.getHost() != null && b.getHost().equalsIgnoreCase(u.getHost()) && b.getPort() == u.getPort();
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            Uri u = r.getUrl();
            if ("idrop".equals(u.getScheme())) return true;   // already in the app
            if (conn != null && sameServer(u)) return false;
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, u));   // other links open in the browser
            } catch (RuntimeException ignored) { }
            return true;
        }

        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (r.isForMainFrame() && conn != null)
                showError("Can't reach the computer at " + conn.label()
                        + ".\n\nMake sure iDrop is open on the computer and this phone is on the same Wi-Fi.");
        }

        @Override
        public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse resp) {
            int code = resp.getStatusCode();
            if (r.isForMainFrame() && (code == 403 || code == 429)) showError(Conn.whyStatus(code, null));
        }
    }

    private class Chrome extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams params) {
            if (fileCallback != null) fileCallback.onReceiveValue(null);
            fileCallback = cb;
            Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
            pick.addCategory(Intent.CATEGORY_OPENABLE);
            pick.setType("*/*");
            pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
            try {
                startActivityForResult(Intent.createChooser(pick, "Choose photos or files"), REQ_FILES);
            } catch (RuntimeException e) {
                fileCallback = null;
                Toast.makeText(MainActivity.this, "No app found to pick files.", Toast.LENGTH_LONG).show();
                return false;
            }
            return true;
        }
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == REQ_SEND) {
            List<Beacon.Peer> to = pendingPeers;
            pendingPeers = null;
            List<Uri> picked = new ArrayList<>();
            if (res == RESULT_OK && data != null) {
                ClipData clip = data.getClipData();
                if (clip != null) for (int i = 0; i < clip.getItemCount(); i++) picked.add(clip.getItemAt(i).getUri());
                else if (data.getData() != null) picked.add(data.getData());
            }
            if (to != null && !picked.isEmpty()) {
                new Thread(() -> {
                    try {
                        List<PeerClient.Source> items = Sources.fromUris(this, picked);
                        runOnUiThread(() -> {
                            for (Beacon.Peer p : to) peers.send(p, items);   // all at the same time
                            if (to.size() > 1) message("Asking " + to.size() + " devices to accept\u2026", true);
                        });
                    } catch (Exception e) {
                        runOnUiThread(() -> message("\u2717 Couldn't read those files: " + e.getMessage(), false));
                    }
                }).start();
            }
            return;
        }
        if (req != REQ_FILES || fileCallback == null) return;
        Uri[] result = null;
        if (res == RESULT_OK && data != null) {
            ClipData clip = data.getClipData();
            if (clip != null && clip.getItemCount() > 0) {
                result = new Uri[clip.getItemCount()];
                for (int i = 0; i < result.length; i++) result[i] = clip.getItemAt(i).getUri();
            } else if (data.getData() != null) {
                result = new Uri[]{data.getData()};
            }
        }
        fileCallback.onReceiveValue(result);
        fileCallback = null;
    }

    /** "Download" on the page: save into Downloads/iDrop with Android's own progress notification. */
    private void download(String url, String userAgent, String disposition, String mime, long length) {
        String name = null;
        Matcher m = Pattern.compile("filename\\*=UTF-8''([^;]+)").matcher(disposition == null ? "" : disposition);
        if (m.find()) {
            try {
                name = URLDecoder.decode(m.group(1), "UTF-8");
            } catch (Exception ignored) { }
        }
        if (name == null || name.trim().isEmpty()) name = URLUtil.guessFileName(url, disposition, mime);
        name = name.replaceAll("[/\\\\:*?\"<>|]", "_");
        try {
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
            r.setTitle(name);
            r.setDescription("From your computer");
            if (mime != null) r.setMimeType(mime);
            r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, "iDrop/" + name);
            getSystemService(DownloadManager.class).enqueue(r);
            Toast.makeText(this, "Downloading " + name + "\nIt will be in Downloads › iDrop", Toast.LENGTH_LONG).show();
        } catch (RuntimeException e) {
            Toast.makeText(this, "✗ Couldn't start the download: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    // ---------------------------------------------------------------- back button
    private void goBack() {
        if (web != null && web.canGoBack()) web.goBack();
        else if (!home) showHome();
        else finish();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        goBack();   // only used before Android 13; newer versions use the callback registered in onCreate
    }

    @Override
    protected void onDestroy() {
        destroyWeb();
        super.onDestroy();
    }
}
