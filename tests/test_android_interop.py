"""The Android app's networking code (plain Java) against the computer version (nearby.py), both directions.

Needs a JDK (javac + java); skipped otherwise. The Android-only screens are not covered here.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import idrop   # noqa: E402
import nearby  # noqa: E402

SRC = os.path.join(ROOT, "android", "src", "com", "idrop", "companion")
PURE = ["Json.java", "Beacon.java", "PeerServer.java", "PeerClient.java"]   # no Android classes in these
HAVE_JDK = shutil.which("javac") and shutil.which("java")


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(HAVE_JDK, "needs a JDK")
class AndroidInteropTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        idrop.notify = lambda *a, **k: None
        cls.tmp = tempfile.mkdtemp()
        cls.classes = os.path.join(cls.tmp, "classes")
        srcs = [os.path.join(SRC, f) for f in PURE] + [
            os.path.join(ROOT, "android", "test", "com", "idrop", "companion", "InteropTest.java")]
        subprocess.run(["javac", "--release", "11", "-encoding", "UTF-8", "-d", cls.classes] + srcs, check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def setUp(self):
        nearby._ASKS.clear()
        nearby._ASK_LOG.clear()

    def java(self, *args):
        return subprocess.Popen(["java", "-cp", self.classes, "com.idrop.companion.InteropTest"] + [str(a) for a in args],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")

    def java_phone(self, policy, beacon_port=None, beacon_to=None):
        """Start the phone code as a receiver; returns (process, http port, folder, output lines)."""
        box = tempfile.mkdtemp(dir=self.tmp)
        p = self.java("serve", box, policy, beacon_port or free_port(socket.SOCK_DGRAM), beacon_to or free_port(socket.SOCK_DGRAM))
        lines = []
        port = None
        for line in p.stdout:
            line = line.rstrip("\n")
            if line.startswith("PORT "):
                port = int(line[5:])
                break
            lines.append(line)
        threading.Thread(target=lambda: [lines.append(x.rstrip("\n")) for x in p.stdout], daemon=True).start()
        self.addCleanup(lambda: (p.stdin.close(), p.wait(10), p.stdout.close()))
        return p, port, box, lines

    def make(self, name, size):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as f:
            f.write(os.urandom(size))
        return path

    def same(self, a, b):
        with open(a, "rb") as x, open(b, "rb") as y:
            return x.read() == y.read()

    # ---------- computer -> phone ----------
    def test_computer_sends_to_phone(self):
        _, port, box, lines = self.java_phone("accept")
        files = [self.make("holiday.mp4", 3_000_000), self.make("Café menu.pdf", 777)]
        got = []
        nearby.send_files({"name": "Java Pixel", "ip": "127.0.0.1", "port": port}, files, "Dad's laptop", "lap-1", got.append)
        self.assertEqual([e["type"] for e in got if e["type"] != "progress"],
                         ["waiting", "accepted", "file_done", "file_done", "finished"])
        for f in files:
            self.assertTrue(self.same(f, os.path.join(box, os.path.basename(f))), f)
        time.sleep(0.3)
        self.assertIn("ASK Dad's laptop | 2 | holiday.mp4,Café menu.pdf", lines)
        self.assertIn("DONE Café menu.pdf from Dad's laptop", lines)

    def test_phone_declines(self):
        _, port, box, _ = self.java_phone("decline")
        got = []
        nearby.send_files({"name": "Java Pixel", "ip": "127.0.0.1", "port": port}, [self.make("x.txt", 5)], "Lap", "l", got.append)
        self.assertEqual(got[-1]["type"], "failed")
        self.assertIn("declined", got[-1]["reason"])
        self.assertEqual(os.listdir(box), [])

    def test_phone_refuses_bad_key_and_spam(self):
        _, port, _, _ = self.java_phone("decline")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/upload?k=made-up", data=b"x", headers={"X-Filename": "evil"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=5)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 403)
        peer = {"name": "J", "ip": "127.0.0.1", "port": port}
        self.assertEqual(nearby._request(peer, "POST", "/ask", {"from": "a", "items": []})[0], 400)
        self.assertEqual(nearby._request(peer, "POST", "/ask", {"from": "a", "items": [{"name": "a", "size": 1}]})[0], 200)

    # ---------- phone -> computer ----------
    def test_phone_sends_to_computer(self):
        inbox = tempfile.mkdtemp(dir=self.tmp)

        class Computer(idrop.Handler):
            token, outdir, name, nearby_policy = "secret", inbox, "Laptop", "accept"
        port = free_port()
        srv = idrop.Server(("127.0.0.1", port), Computer)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        files = [self.make("IMG_0042.jpg", 1_500_000), self.make("voice note.m4a", 12_345)]
        p = self.java("send", "127.0.0.1", port, "Laptop", *files)
        out = p.communicate(timeout=60)[0].splitlines()
        p.stdin.close()
        self.assertEqual(out, ["WAITING", "ACCEPTED", "SENT IMG_0042.jpg", "SENT voice note.m4a", "FINISHED"])
        for f in files:
            self.assertTrue(self.same(f, os.path.join(inbox, os.path.basename(f))))

    def test_computer_not_accepting(self):
        class Computer(idrop.Handler):
            token, outdir, name, nearby_policy = "secret", self.tmp, "Laptop", "decline"
        port = free_port()
        srv = idrop.Server(("127.0.0.1", port), Computer)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        out = self.java("send", "127.0.0.1", port, "Laptop", self.make("y.txt", 3)).communicate(timeout=30)[0]
        self.assertEqual(out.strip(), "FAILED Laptop isn't accepting files right now.")

    # ---------- discovery ----------
    def test_phone_and_computer_find_each_other(self):
        pc, pj = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_DGRAM)
        _, port, _, lines = self.java_phone("accept", beacon_port=pj, beacon_to=pc)
        b = nearby.Beacon("lap-1", lambda: {"name": "Laptop", "kind": "computer", "port": 8765},
                          port=pc, to_port=pj, targets=["127.0.0.1"]).start()
        self.addCleanup(b.stop)
        for _ in range(60):
            if b.devices() and any(x.startswith("PEERS Laptop") for x in lines):
                break
            time.sleep(0.1)
        self.assertEqual([(d["name"], d["kind"], d["port"]) for d in b.devices()], [("Java Pixel", "phone", port)])
        self.assertIn("PEERS Laptop/computer/8765", lines)


if __name__ == "__main__":
    unittest.main()
