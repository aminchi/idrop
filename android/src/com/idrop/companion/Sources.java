package com.idrop.companion;

import android.content.ContentResolver;
import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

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

/** Turns picked or shared photos/files/text into things PeerClient can send. Call off the UI thread. */
final class Sources {
    private Sources() { }

    static List<PeerClient.Source> fromUris(Context c, List<Uri> uris) throws IOException {
        ContentResolver cr = c.getContentResolver();
        File tmpDir = new File(c.getCacheDir(), "idrop-send");
        //noinspection ResultOfMethodCallIgnored
        tmpDir.mkdirs();
        File[] old = tmpDir.listFiles();
        if (old != null) for (File f : old) if (System.currentTimeMillis() - f.lastModified() > 3_600_000) //noinspection ResultOfMethodCallIgnored
            f.delete();
        List<PeerClient.Source> out = new ArrayList<>();
        for (Uri u : uris) {
            String name = null, mime = cr.getType(u);
            long size = -1;
            try (Cursor q = cr.query(u, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null)) {
                if (q != null && q.moveToFirst()) {
                    if (!q.isNull(0)) name = q.getString(0);
                    if (!q.isNull(1)) size = q.getLong(1);
                }
            } catch (RuntimeException ignored) { }
            if (name == null || name.trim().isEmpty()) name = u.getLastPathSegment();
            if (name == null || name.trim().isEmpty()) name = "file-" + stamp();
            if (!name.contains(".") && mime != null) {
                String ext = MimeTypeMap.getSingleton().getExtensionFromMimeType(mime);
                if (ext != null) name += "." + ext;
            }
            if (size < 0) {
                try (AssetFileDescriptor fd = cr.openAssetFileDescriptor(u, "r")) {
                    if (fd != null) size = fd.getLength();
                } catch (IOException | RuntimeException ignored) { }
            }
            if (size < 0) {   // the app didn't say how big it is: copy it so the size is known
                File tmp = File.createTempFile("send", ".tmp", tmpDir);
                try (InputStream in = cr.openInputStream(u); OutputStream o = new FileOutputStream(tmp)) {
                    if (in == null) throw new IOException("Couldn't open " + name + ".");
                    Conn.copy(in, o);
                }
                out.add(file(tmp, name, mime));
                continue;
            }
            final String n = name, m = mime;
            final long s = size;
            out.add(new PeerClient.Source() {
                public String name() { return n; }
                public long size() { return s; }
                public String mime() { return m; }
                public InputStream open() throws IOException {
                    InputStream in = cr.openInputStream(u);
                    if (in == null) throw new IOException("Couldn't open " + n + ".");
                    return in;
                }
            });
        }
        return out;
    }

    static PeerClient.Source text(String text) {
        byte[] b = text.getBytes(StandardCharsets.UTF_8);
        String n = "text-" + stamp() + ".txt";
        return new PeerClient.Source() {
            public String name() { return n; }
            public long size() { return b.length; }
            public String mime() { return "text/plain"; }
            public InputStream open() { return new ByteArrayInputStream(b); }
        };
    }

    static PeerClient.Source file(File f, String name, String mime) {
        return new PeerClient.Source() {
            public String name() { return name; }
            public long size() { return f.length(); }
            public String mime() { return mime; }
            public InputStream open() throws IOException { return new FileInputStream(f); }
        };
    }

    static String stamp() {
        return new SimpleDateFormat("yyyy-MM-dd-HHmmss", Locale.US).format(new Date());
    }
}
