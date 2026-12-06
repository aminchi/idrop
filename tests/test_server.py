"""End-to-end tests for the iDrop server. Run:  python3 -m unittest discover -s tests -v"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import idrop  # noqa: E402

TOKEN = "wxyz"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.out = os.path.join(cls.tmp, "out")
        os.makedirs(cls.out)
        idrop.Handler.token = TOKEN
        idrop.Handler.outdir = cls.out
        idrop.notify = lambda *a, **k: None          # no desktop pop-ups during tests
        idrop.TX_GRACE = 0.3
        cls.events = []
        idrop.Handler.on_event = cls.events.append
        cls.port = free_port()
        cls.srv = idrop.ThreadingHTTPServer(("127.0.0.1", cls.port), idrop.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.tmp)

    def setUp(self):
        idrop._FAILS.clear()
        idrop.clear_shared()
        self.events.clear()

    def req(self, path, data=None, headers=None, method=None):
        r = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers

    def types(self):
        return [e["type"] for e in self.events]

    # ---------- page & links ----------
    def test_page_short_and_long_link(self):
        for path in (f"/{TOKEN}", f"/?k={TOKEN}"):
            code, body, _ = self.req(path)
            self.assertEqual(code, 200, path)
            self.assertNotIn(b"__HOST__", body)
            self.assertNotIn(b"__APK__", body)
            self.assertNotIn(b"__K__", body)
            self.assertIn(b'id="snd"', body)        # sound on/off button

    def test_page_shows_qr_code_and_link(self):
        import qr
        body = self.req(f"/{TOKEN}", headers={"Host": "192.168.7.20:8765"})[1].decode()
        url = f"http://192.168.7.20:8765/{TOKEN}"            # the address the page was opened with
        self.assertIn(f'id="pageurl">{url}<', body)
        dark = sum(map(sum, qr.encode(url)))
        self.assertEqual(body.count("h1v1h-1z"), dark)        # every dark module of that QR code is drawn
        body = self.req(f"/{TOKEN}")[1].decode()              # opened as 127.0.0.1: show the Wi-Fi address instead
        self.assertNotIn("http://127.0.0.1", body.split('id="pageurl">')[1][:60])

    def test_computer_name_shown_and_escaped(self):
        old = idrop.Handler.name
        idrop.Handler.name = 'Dad\'s <b>"laptop"</b>'
        try:
            body = self.req(f"/{TOKEN}")[1].decode()
        finally:
            idrop.Handler.name = old
        self.assertIn("Dad&#x27;s &lt;b&gt;&quot;laptop&quot;&lt;/b&gt;", body)
        self.assertNotIn("<b>\"laptop\"</b>", body)
        self.assertNotIn("Kali", body)

    def test_windows_reserved_names(self):
        self.assertEqual(idrop.safe_name("CON"), "_CON")
        self.assertEqual(idrop.safe_name("nul.txt"), "_nul.txt")
        self.assertEqual(idrop.safe_name("Console.txt"), "Console.txt")

    def test_wrong_code_refused(self):
        self.assertEqual(self.req("/nope")[0], 403)
        self.assertEqual(self.req("/?k=nope")[0], 403)
        self.assertEqual(self.req("/api/shared")[0], 403)

    def test_icons_public_and_not_counted_as_guesses(self):
        for _ in range(15):
            code, _, h = self.req("/apple-touch-icon.png")
            self.assertEqual(code, 200)
        self.assertEqual(h["Content-Type"], "image/png")
        self.assertEqual(self.req(f"/{TOKEN}")[0], 200)

    def test_manifest_needs_code(self):
        self.assertEqual(self.req("/manifest.webmanifest")[0], 403)
        code, body, _ = self.req(f"/manifest.webmanifest?k={TOKEN}")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["start_url"], "/" + TOKEN)

    # ---------- receiving ----------
    def test_upload_ok(self):
        data = os.urandom(300_000)
        code, body, _ = self.req(f"/upload?k={TOKEN}", data, {"X-Filename": "My%20Photo.jpg"})
        self.assertEqual(code, 200)
        saved = json.loads(body)["saved"]
        with open(os.path.join(self.out, saved), "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertIn("rx_done", self.types())

    def test_upload_never_overwrites(self):
        a = json.loads(self.req(f"/upload?k={TOKEN}", b"1", {"X-Filename": "same.txt"})[1])["saved"]
        b = json.loads(self.req(f"/upload?k={TOKEN}", b"2", {"X-Filename": "same.txt"})[1])["saved"]
        self.assertNotEqual(a, b)

    def test_upload_path_traversal_blocked(self):
        code, body, _ = self.req(f"/upload?k={TOKEN}", b"x", {"X-Filename": "../../etc/evil"})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["saved"], "evil")
        self.assertTrue(os.path.exists(os.path.join(self.out, "evil")))

    def test_upload_raw_utf8_filename(self):  # iOS Shortcuts send UTF-8 bytes unencoded
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(b"POST /upload?k=" + TOKEN.encode() + b" HTTP/1.1\r\nHost: x\r\nX-Filename: "
                  + "Café.jpg".encode() + b"\r\nContent-Length: 1\r\n\r\nx")
        reply = b""
        while True:                      # the reply may arrive in several packets; the server closes when done
            chunk = s.recv(4096)
            if not chunk:
                break
            reply += chunk
        reply = reply.decode()
        s.close()
        self.assertIn("Caf\\u00e9.jpg", reply)

    def test_upload_cut_off_reports_failure_and_leaves_no_file(self):
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(f"POST /upload?k={TOKEN} HTTP/1.1\r\nHost: x\r\nX-Filename: cut.mov\r\n"
                  f"Content-Length: 5000000\r\n\r\n".encode() + b"y" * 100_000)
        time.sleep(0.3)
        s.close()
        for _ in range(50):
            if "rx_fail" in self.types():
                break
            time.sleep(0.05)
        self.assertIn("rx_fail", self.types())
        self.assertFalse([f for f in os.listdir(self.out) if f.startswith("cut")])

    def test_upload_without_code_refused(self):
        self.assertEqual(self.req("/upload", b"x", {"X-Filename": "a"})[0], 403)

    # ---------- sending ----------
    def make_file(self, name, size):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write(os.urandom(size))
        return p

    def test_download_full_range_and_head(self):
        p = self.make_file("Résumé.pdf", 200_000)
        sid = idrop.share_file(p)
        with open(p, "rb") as f:
            original = f.read()
        code, body, h = self.req(f"/dl/{sid}?k={TOKEN}")
        self.assertEqual((code, body), (200, original))
        self.assertIn("filename*=UTF-8''R%C3%A9sum%C3%A9.pdf", h["Content-Disposition"])
        code, body, _ = self.req(f"/dl/{sid}?k={TOKEN}", headers={"Range": "bytes=100-199"})
        self.assertEqual((code, body), (206, original[100:200]))
        code, body, _ = self.req(f"/dl/{sid}?k={TOKEN}", headers={"Range": "bytes=-50"})
        self.assertEqual((code, body), (206, original[-50:]))
        self.assertEqual(self.req(f"/dl/{sid}?k={TOKEN}", headers={"Range": "bytes=999999-"})[0], 416)
        self.assertEqual(self.req(f"/dl/{sid}?k={TOKEN}", method="HEAD")[0], 200)
        self.assertIn("tx_done", self.types())

    def test_shared_list_hides_paths(self):
        idrop.share_file(self.make_file("a.txt", 10))
        idrop.share_text("hello")
        code, body, _ = self.req(f"/api/shared?k={TOKEN}")
        self.assertEqual(code, 200)
        items = json.loads(body)
        self.assertEqual(len(items), 2)
        self.assertNotIn("path", body.decode())

    def test_unshared_or_unknown_ids(self):
        sid = idrop.share_file(self.make_file("b.txt", 10))
        idrop.unshare(sid)
        self.assertEqual(self.req(f"/dl/{sid}?k={TOKEN}")[0], 404)
        self.assertEqual(self.req(f"/dl/../../etc/passwd?k={TOKEN}")[0], 404)

    def test_text_copied_counts(self):
        sid = idrop.share_text("hi")
        self.assertEqual(self.req(f"/api/seen/{sid}?k={TOKEN}", b"", method="POST")[0], 204)
        self.assertEqual(json.loads(self.req(f"/api/shared?k={TOKEN}")[1])[0]["downloads"], 1)

    def test_interrupted_download_reported(self):
        sid = idrop.share_file(self.make_file("big.bin", 30_000_000))
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(f"GET /dl/{sid}?k={TOKEN} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        s.recv(100_000)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
        s.close()
        for _ in range(60):
            if "tx_fail" in self.types():
                break
            time.sleep(0.05)
        self.assertIn("tx_fail", self.types())

    # ---------- Android app download ----------
    def test_apk_route(self):
        if not os.path.exists(idrop.APK_PATH):
            self.skipTest("no iDrop.apk next to idrop.py")
        self.assertEqual(self.req("/app/iDrop.apk")[0], 403)
        code, body, h = self.req(f"/app/iDrop.apk?k={TOKEN}")
        self.assertEqual(code, 200)
        self.assertEqual(h["Content-Type"], "application/vnd.android.package-archive")
        self.assertEqual(body[:2], b"PK")

    # ---------- anti-guessing (keep last: blocks 127.0.0.1) ----------
    def test_zz_lockout_after_10_wrong_codes(self):
        for i in range(10):
            self.assertEqual(self.req(f"/guess{i}")[0], 403)
        self.assertEqual(self.req(f"/{TOKEN}")[0], 429)
        self.assertIn("blocked", self.types())


if __name__ == "__main__":
    unittest.main()
