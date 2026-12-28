"""iPhones (and any browser) in Nearby: the computer announces the page as a device and passes files on."""
import json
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

GUEST, GUEST2 = "aaaaaaaaaaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbbbbbbbbbb"


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class GuestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        idrop.notify = lambda *a, **k: None
        cls.tmp = tempfile.mkdtemp()
        cls.d_inbox = os.path.join(cls.tmp, "d")
        os.makedirs(cls.d_inbox)
        pc, pd = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_DGRAM)
        cls.cport, cls.dport = free_port(), free_port()

        class Computer(idrop.Handler):     # the computer the iPhone's page is open on
            token, outdir, name, nearby_policy, device_id = "code", os.path.join(cls.tmp, "c"), "Laptop", "prompt", "laptop-1"

        class Device(idrop.Handler):       # another nearby device (accepts everything)
            token, outdir, name, nearby_policy, device_id = "other", cls.d_inbox, "Pixel", "accept", "pixel-1"
        cls.events = []
        idrop.Handler.on_event = cls.events.append
        Computer.beacon = nearby.Beacon("laptop-1", lambda: {"name": "Laptop", "kind": "computer", "port": cls.cport},
                                        port=pc, to_port=pd, targets=["127.0.0.1"]).start()
        Device.beacon = nearby.Beacon("pixel-1", lambda: {"name": "Pixel", "kind": "phone", "port": cls.dport},
                                      port=pd, to_port=pc, targets=["127.0.0.1"]).start()
        cls.C, cls.D = Computer, Device
        cls.servers = []
        for handler, port in ((Computer, cls.cport), (Device, cls.dport)):
            srv = idrop.Server(("127.0.0.1", port), handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            cls.servers.append(srv)

    @classmethod
    def tearDownClass(cls):
        for b in (cls.C.beacon, cls.D.beacon):
            b.stop()
        for srv in cls.servers:
            srv.shutdown()
            srv.server_close()
        idrop.Handler.on_event = None
        shutil.rmtree(cls.tmp)

    def setUp(self):
        nearby._ASKS.clear()
        nearby._ASK_LOG.clear()

    def tearDown(self):
        nearby._GUESTS.clear()

    # ---------- what the iPhone page does ----------
    def page(self, path, data=None, raw=None, headers=None, guest=GUEST):
        sep = "&" if "?" in path else "?"
        url = f"http://127.0.0.1:{self.cport}{path}{sep}k=code&g={guest}"
        body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
        h = dict(headers or {})
        if data is not None:
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def checkin(self, name="Sam's iPhone", guest=GUEST):
        code, body = self.page("/api/nearby?n=" + urllib.request.quote(name), guest=guest)
        self.assertEqual(code, 200)
        return json.loads(body)

    def wait(self, cond, secs=8):
        for _ in range(int(secs * 20)):
            v = cond()
            if v:
                return v
            time.sleep(0.05)
        self.fail("timed out")

    def guest_peer(self, name="Sam's iPhone"):
        """The iPhone as the other device sees it on Nearby."""
        # Both computers live in this one process and share its guest list, so skip the device's "own" guests:
        # only the entry that arrived by beacon is what a separate device would see.
        return self.wait(lambda: next((d for d in self.D.beacon.devices()
                                       if d["name"] == name and "guest" not in d), None))

    def make(self, name, size):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write(os.urandom(size))
        return p

    # ---------- tests ----------
    def test_iphone_appears_on_nearby_and_sees_devices(self):
        st = self.checkin()
        self.assertTrue(st["available"])
        peer = self.guest_peer()
        self.assertEqual((peer["kind"], peer["port"]), ("phone", self.cport))
        st = self.wait(lambda: (lambda s: s if s["devices"] else None)(self.checkin()))
        self.assertEqual([d["name"] for d in st["devices"]], ["Pixel"])
        self.assertIn("Sam's iPhone", [d["name"] for d in self.C.beacon.devices()])   # the laptop can send to it too
        code, page = self.page("/code")
        self.assertIn("From Laptop", page.decode())        # the page shows the name of the computer serving it

    def test_device_sends_to_iphone(self):
        self.checkin()
        peer = self.guest_peer()
        f = self.make("beach.jpg", 400_000)
        got = []
        t = threading.Thread(target=nearby.send_files, args=(peer, [f], "Pixel", "pixel-1", got.append))
        t.start()
        ask = self.wait(lambda: (self.checkin()["asks"] or [None])[0])                # the page shows the prompt
        self.assertEqual((ask["from"], ask["count"], ask["names"]), ("Pixel", 1, ["beach.jpg"]))
        self.assertEqual(self.page("/api/nearby/answer", {"ticket": ask["ticket"], "accept": True}, guest=GUEST2)[0], 404)
        self.assertEqual(json.loads(self.page("/api/nearby/answer", {"ticket": ask["ticket"], "accept": True})[1]), {"ok": True})
        t.join(20)
        self.assertEqual(got[-1]["type"], "finished")
        items = json.loads(self.page("/api/shared")[1])                                # appears on the iPhone's page
        item = next(i for i in items if i["name"] == "beach.jpg")
        self.assertEqual(item["sender"], "Pixel")
        with urllib.request.urlopen(f"http://127.0.0.1:{self.cport}/dl/{item['id']}?k=code") as r, open(f, "rb") as x:
            self.assertEqual(r.read(), x.read())
        others = json.loads(self.page("/api/shared", guest=GUEST2)[1])                 # nobody else sees it
        self.assertNotIn("beach.jpg", [i["name"] for i in others])
        self.assertFalse(os.path.exists(os.path.join(self.C.outdir, "beach.jpg")))     # not in the laptop's own folder

    def test_iphone_declines(self):
        self.checkin()
        peer = self.guest_peer()
        got = []
        t = threading.Thread(target=nearby.send_files, args=(peer, [self.make("no.txt", 3)], "Pixel", "pixel-1", got.append))
        t.start()
        ask = self.wait(lambda: (self.checkin()["asks"] or [None])[0])
        self.page("/api/nearby/answer", {"ticket": ask["ticket"], "accept": False})
        t.join(20)
        self.assertIn("declined", got[-1]["reason"])

    def test_iphone_sends_to_device(self):
        self.checkin()
        pixel = self.wait(lambda: next((d for d in self.checkin()["devices"] if d["name"] == "Pixel"), None))
        files = {"IMG_0001.HEIC": os.urandom(250_000), "notes.txt": b"hello"}
        for name, data in files.items():
            code, _ = self.page("/api/relay/upload?job=job12345", raw=data, headers={"X-Filename": name})
            self.assertEqual(code, 200)
        self.assertEqual(self.page("/api/relay/send", {"job": "job12345", "to": pixel["id"]})[0], 200)
        job = self.wait(lambda: self.finished_job("job12345"), secs=20)
        self.assertEqual(job["targets"][0]["state"], "finished", job["targets"][0]["reason"])
        for name, data in files.items():
            with open(os.path.join(self.d_inbox, name), "rb") as x:
                self.assertEqual(x.read(), data)
        senders = {e.get("sender") for e in self.events if e["type"] == "rx_done" and not e.get("relay")}
        self.assertIn("Sam's iPhone", senders)

    def test_relay_to_vanished_device(self):
        self.checkin()
        self.page("/api/relay/upload?job=job99999", raw=b"x", headers={"X-Filename": "x.txt"})
        self.page("/api/relay/send", {"job": "job99999", "to": "no-such-device"})
        job = self.wait(lambda: self.finished_job("job99999"))
        self.assertEqual(job["targets"][0]["state"], "failed")
        self.assertIn("isn't nearby", job["targets"][0]["reason"])

    def finished_job(self, job_id):
        j = next((j for j in self.checkin()["jobs"] if j["job"] == job_id), None)
        return j if j and all(t["state"] in ("finished", "failed") for t in j["targets"]) else None

    def test_iphone_sends_to_several_devices_at_once(self):
        """One upload from the iPhone, passed on to two devices in parallel (and a third that has gone)."""
        e_inbox = os.path.join(self.tmp, "e")
        os.makedirs(e_inbox)

        class Tablet(idrop.Handler):
            token, outdir, name, nearby_policy, device_id = "t", e_inbox, "Tablet", "accept", "tab-1"
        eport = free_port()
        srv = idrop.Server(("127.0.0.1", eport), Tablet)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        with self.C.beacon._lock:   # as if the tablet's announcement had been heard
            self.C.beacon.peers["tab-1"] = {"id": "tab-1", "name": "Tablet", "kind": "phone", "port": eport,
                                            "ip": "127.0.0.1", "seen": time.time() + 3600}
        self.addCleanup(lambda: self.C.beacon.peers.pop("tab-1", None))
        self.checkin()
        devs = self.wait(lambda: (lambda d: d if {"Pixel", "Tablet"} <= {x["name"] for x in d} else None)(self.checkin()["devices"]))
        ids = [d["id"] for d in devs if d["name"] in ("Pixel", "Tablet")] + ["gone-device"]
        data = os.urandom(500_000)
        self.page("/api/relay/upload?job=multi0001", raw=data, headers={"X-Filename": "group photo.jpg"})
        self.page("/api/relay/send", {"job": "multi0001", "to": ids})
        job = self.wait(lambda: self.finished_job("multi0001"), secs=20)
        states = {t["to"]: t["state"] for t in job["targets"]}
        self.assertEqual(states, {"Pixel": "finished", "Tablet": "finished", "That device": "failed"})
        for box in (self.d_inbox, e_inbox):
            with open(os.path.join(box, "group photo.jpg"), "rb") as x:
                self.assertEqual(x.read(), data)

    def test_needs_link_code_and_valid_ids(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(f"http://127.0.0.1:{self.cport}/api/nearby?g={GUEST}&n=x", timeout=5)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 403)
        self.assertEqual(self.page("/api/nearby?n=x", guest="short")[0], 400)   # ids must be 8-40 safe characters

    def test_android_app_sends_to_iphone(self):
        if not (shutil.which("javac") and shutil.which("java")):
            self.skipTest("needs a JDK")
        classes = os.path.join(self.tmp, "classes")
        src = os.path.join(ROOT, "android", "src", "com", "idrop", "companion")
        subprocess.run(["javac", "--release", "11", "-encoding", "UTF-8", "-d", classes]
                       + [os.path.join(src, f) for f in ("Json.java", "Beacon.java", "PeerServer.java", "PeerClient.java")]
                       + [os.path.join(ROOT, "android", "test", "com", "idrop", "companion", "InteropTest.java")], check=True)
        self.checkin()
        peer = self.guest_peer()
        f = self.make("from-android.png", 123_456)
        p = subprocess.Popen(["java", "-cp", classes, "com.idrop.companion.InteropTest", "sendto", "127.0.0.1",
                              str(peer["port"]), peer["name"], peer["id"], f], stdout=subprocess.PIPE, text=True)
        ask = self.wait(lambda: (self.checkin()["asks"] or [None])[0])
        self.assertEqual(ask["from"], "Java Pixel")
        self.page("/api/nearby/answer", {"ticket": ask["ticket"], "accept": True})
        out = p.communicate(timeout=30)[0].split()
        self.assertEqual(out[-1], "FINISHED")
        self.assertIn("from-android.png", [i["name"] for i in json.loads(self.page("/api/shared")[1])])


if __name__ == "__main__":
    unittest.main()
