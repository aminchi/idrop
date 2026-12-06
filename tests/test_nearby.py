"""Nearby: two iDrops find each other and send files after the receiver accepts."""
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import idrop   # noqa: E402
import nearby  # noqa: E402


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class NearbyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        idrop.notify = lambda *a, **k: None
        cls.tmp = tempfile.mkdtemp()
        cls.inbox = os.path.join(cls.tmp, "inbox")
        os.makedirs(cls.inbox)
        cls.events = []

        class Receiver(idrop.Handler):   # its own settings, like a separate device
            token, outdir, name, nearby_policy = "secret", cls.inbox, "Receiver", "accept"
        cls.Receiver = Receiver
        idrop.Handler.on_event = cls.events.append
        cls.port = free_port()
        cls.srv = idrop.Server(("127.0.0.1", cls.port), Receiver)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.peer = {"name": "Receiver", "ip": "127.0.0.1", "port": cls.port}

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        idrop.Handler.on_event = None
        shutil.rmtree(cls.tmp)

    def setUp(self):
        self.Receiver.nearby_policy = "accept"
        nearby._ASKS.clear()
        nearby._ASK_LOG.clear()
        nearby._GUESTS.clear()
        self.events.clear()

    def make(self, name, size):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write(os.urandom(size))
        return p

    def send(self, paths, answer=None):
        got = []
        t = threading.Thread(target=nearby.send_files, args=(self.peer, paths, "Sender", "sender-id", got.append))
        t.start()
        if answer is not None:   # play the receiver's user: wait for the prompt, then answer
            for _ in range(100):
                asks = [e for e in self.events if e["type"] == "ask"]
                if asks:
                    nearby.answer(asks[-1]["ticket"], answer)
                    break
                time.sleep(0.05)
        t.join(30)
        return got

    def test_accepted_files_arrive_intact(self):
        a, b = self.make("photo.jpg", 300_000), self.make("Résumé.pdf", 1234)
        got = self.send([a, b])
        self.assertEqual([e["type"] for e in got if e["type"] != "progress"],
                         ["waiting", "accepted", "file_done", "file_done", "finished"])
        for p in (a, b):
            with open(p, "rb") as x, open(os.path.join(self.inbox, os.path.basename(p)), "rb") as y:
                self.assertEqual(x.read(), y.read())
        senders = {e.get("sender") for e in self.events if e["type"] == "rx_done"}
        self.assertEqual(senders, {"Sender"})

    def test_prompt_accept_and_decline(self):
        self.Receiver.nearby_policy = "prompt"
        got = self.send([self.make("yes.txt", 10)], answer=True)
        self.assertEqual(got[-1]["type"], "finished")
        ask = [e for e in self.events if e["type"] == "ask"][-1]
        self.assertEqual((ask["from"], ask["count"], ask["names"]), ("Sender", 1, ["yes.txt"]))
        nearby._ASK_LOG.clear()
        self.events.clear()
        got = self.send([self.make("no.txt", 10)], answer=False)
        self.assertEqual(got[-1]["type"], "failed")
        self.assertIn("declined", got[-1]["reason"])
        self.assertFalse(os.path.exists(os.path.join(self.inbox, "no.txt")))

    def test_not_accepting(self):
        self.Receiver.nearby_policy = "decline"
        got = self.send([self.make("x.txt", 10)])
        self.assertEqual(got[-1]["type"], "failed")
        self.assertIn("isn't accepting", got[-1]["reason"])

    def test_no_answer_expires(self):
        self.Receiver.nearby_policy = "prompt"
        old = nearby.ASK_TIMEOUT
        nearby.ASK_TIMEOUT = 1
        try:
            got = self.send([self.make("late.txt", 10)])
        finally:
            nearby.ASK_TIMEOUT = old
        self.assertIn("didn't answer", got[-1]["reason"])

    def test_one_pending_ask_per_device(self):
        code, _, _ = nearby.create_ask("10.0.0.9", {"items": [{"name": "a", "size": 1}]})
        self.assertEqual(code, 200)
        code, _, _ = nearby.create_ask("10.0.0.9", {"items": [{"name": "b", "size": 1}]})
        self.assertEqual(code, 429)

    def test_key_limits(self):
        _, r, _ = nearby.create_ask("10.0.0.5", {"from": "X", "items": [{"name": "a", "size": 1}, {"name": "b", "size": 1}]})
        t = r["ticket"]
        self.assertEqual(nearby.status(t, "10.0.0.5"), {"state": "pending"})
        self.assertIsNone(nearby.status(t, "10.0.0.6"))          # another device can't even see it
        nearby.answer(t, True)
        key = nearby.status(t, "10.0.0.5")["key"]
        self.assertFalse(nearby.answer(t, False))                 # can't change the answer later
        self.assertIsNotNone(nearby.use_key(key))
        self.assertIsNotNone(nearby.use_key(key))
        self.assertIsNone(nearby.use_key(key))                    # only as many files as asked for
        nearby.refund(key)                                        # a failed upload gives one back
        self.assertIsNotNone(nearby.use_key(key))
        self.assertIsNone(nearby.use_key("made-up-key"))

    def test_bad_requests(self):
        for data in (None, {}, {"items": []}, {"items": "x"}, {"items": [1]}, {"items": [{}] * 1001}):
            self.assertEqual(nearby.create_ask("10.0.0.7", data)[0], 400)

    def test_wrong_upload_key_refused(self):
        import urllib.request
        import urllib.error
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/upload?k=nope", data=b"x",
                                     headers={"X-Filename": "evil.txt"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=5)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 403)

    def test_beacons_find_each_other(self):
        pa, pb = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_DGRAM)   # on one machine each needs its own port
        seen_a, seen_b = [], []
        a = nearby.Beacon("dev-a", lambda: {"name": "Laptop A", "kind": "computer", "port": 1111},
                          on_change=seen_a.append, port=pa, to_port=pb, targets=["127.0.0.1"]).start()
        b = nearby.Beacon("dev-b", lambda: {"name": "Pixel B", "kind": "phone", "port": 2222},
                          on_change=seen_b.append, port=pb, to_port=pa, targets=["127.0.0.1"]).start()
        try:
            for _ in range(60):
                if a.devices() and b.devices():
                    break
                time.sleep(0.1)
            self.assertEqual([(d["name"], d["kind"], d["port"]) for d in a.devices()], [("Pixel B", "phone", 2222)])
            self.assertEqual([d["name"] for d in b.devices()], ["Laptop A"])
        finally:
            b.stop()
        for _ in range(30):
            if not a.devices():
                break
            time.sleep(0.1)
        a.stop()
        self.assertEqual(a.devices(), [])                          # "bye" removes it at once


if __name__ == "__main__":
    unittest.main()
