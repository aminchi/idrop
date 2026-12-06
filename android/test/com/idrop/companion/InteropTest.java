package com.idrop.companion;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Runs the phone's networking code on a normal computer so tests/test_android_interop.py can check it
 * against the computer version (nearby.py). Not part of the app.
 *   serve <dir> <accept|decline> <beaconPort> <beaconToPort>
 *   send  <ip> <port> <peerName> <file>...
 */
public class InteropTest {
    // always UTF-8, so names like "Café" survive on Windows (where Java otherwise prints in the old code page)
    static final java.io.PrintStream OUT;
    static {
        try {
            OUT = new java.io.PrintStream(new java.io.FileOutputStream(java.io.FileDescriptor.out), true, "UTF-8");
        } catch (java.io.UnsupportedEncodingException e) {
            throw new RuntimeException(e);
        }
    }

    static void say(String s) {
        synchronized (OUT) { OUT.println(s); OUT.flush(); }
    }

    public static void main(String[] a) throws Exception {
        if (a[0].equals("serve")) serve(new File(a[1]), a[2].equals("accept"), Integer.parseInt(a[3]), Integer.parseInt(a[4]));
        else if (a[0].equals("sendto")) send(a[1], Integer.parseInt(a[2]), a[3], a[4], Arrays.copyOfRange(a, 5, a.length));
        else send(a[1], Integer.parseInt(a[2]), a[3], null, Arrays.copyOfRange(a, 4, a.length));
    }

    static void serve(File dir, boolean accept, int beaconPort, int beaconTo) throws Exception {
        PeerServer[] srv = new PeerServer[1];
        PeerServer.Sink sink = (name, mime, size) -> {
            File f = new File(dir, name);
            for (int i = 1; f.exists(); i++) f = new File(dir, name.replaceFirst("(\\.[^.]*)?$", " (" + i + ")$1"));
            File out = f;
            OutputStream o = new FileOutputStream(out);
            return new PeerServer.Target() {
                public OutputStream out() { return o; }
                public String commit() throws IOException { o.close(); return out.getName(); }
                public void abort() { try { o.close(); } catch (IOException ignored) { } out.delete(); }
            };
        };
        srv[0] = new PeerServer(new PeerServer.Listener() {
            public boolean accepting() { return true; }
            public void onAsk(PeerServer.Ask ask) {
                say("ASK " + ask.from + " | " + ask.names.size() + " | " + String.join(",", ask.names));
                new Thread(() -> say("ANSWERED " + srv[0].answer(ask.ticket, accept))).start();
            }
            public void onReceiveStart(String id, String name, long size, String from) { }
            public void onReceiveProgress(String id, long done, long size) { }
            public void onReceiveDone(String id, String saved, long size, String from) { say("DONE " + saved + " from " + from); }
            public void onReceiveFailed(String id, String name, String reason) { say("FAILED " + name + ": " + reason); }
        }, sink);
        int port = srv[0].start(0);
        Map<String, Object> info = new LinkedHashMap<>();
        info.put("name", "Java Pixel"); info.put("kind", "phone"); info.put("port", port);
        Beacon b = new Beacon("java-1", () -> info, peers -> {
            List<String> names = new ArrayList<>();
            for (Beacon.Peer p : peers) names.add(p.name + "/" + p.kind + "/" + p.port);
            say("PEERS " + String.join(",", names));
        }, beaconPort, beaconTo, Arrays.asList("127.0.0.1")).start();
        say("PORT " + port);
        new BufferedReader(new InputStreamReader(System.in)).readLine();   // run until the test closes stdin
        b.stop();
        srv[0].stop();
    }

    static void send(String ip, int port, String peer, String peerId, String[] files) {
        List<PeerClient.Source> items = new ArrayList<>();
        for (String f : files) {
            File file = new File(f);
            items.add(new PeerClient.Source() {
                public String name() { return file.getName(); }
                public long size() { return file.length(); }
                public String mime() { return "application/octet-stream"; }
                public InputStream open() throws IOException { return new FileInputStream(file); }
            });
        }
        PeerClient.send(ip, port, peer, peerId, items, "Java Pixel", "java-1", new PeerClient.Events() {
            public void waiting() { say("WAITING"); }
            public void accepted() { say("ACCEPTED"); }
            public void progress(int i, long d, long s) { }
            public void fileDone(int i, String saved) { say("SENT " + saved); }
            public void finished() { say("FINISHED"); }
            public void failed(String reason) { say("FAILED " + reason); }
        }, null);
    }
}
