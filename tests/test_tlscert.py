"""HTTPS with iDrop's own certificates: made in plain Python, accepted by real TLS clients and by OpenSSL."""
import hashlib
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import idrop     # noqa: E402
import tlscert   # noqa: E402


class TLSTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.crt, cls.key, cls.ca = tlscert.ensure(os.path.join(cls.tmp, "tls"), "testbox")

        class H(idrop.Handler):
            token, outdir, name, ca_path = "wxyz", cls.tmp, "Test box", cls.ca
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.srv = idrop.Server(("127.0.0.1", cls.port), H)
        cls.srv.ssl_ctx = tlscert.server_context(cls.crt, cls.key)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.client = ssl.create_default_context(cafile=cls.ca)   # a device that installed the iDrop certificate

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.tmp)

    def setUp(self):
        idrop._FAILS.clear()   # another test file checks the wrong-code lockout on this same address

    def get(self, url, ctx=None):
        with urllib.request.urlopen(url, context=ctx, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace")

    def test_https_and_http_on_the_same_port(self):
        for host in ("127.0.0.1", "localhost"):
            code, body = self.get(f"https://{host}:{self.port}/wxyz", self.client)
            self.assertEqual(code, 200)
        self.assertIn('id="pageurl">https://', body)                   # the QR code and link now use https
        code, body = self.get(f"http://127.0.0.1:{self.port}/wxyz")      # old links keep working
        self.assertEqual(code, 200)
        self.assertIn('data-secure="https://', body)                    # ...and offer the secure page

    def test_certificate_download(self):
        code, body = self.get(f"https://127.0.0.1:{self.port}/idrop-certificate.crt", self.client)
        self.assertEqual(code, 200)
        self.assertTrue(body.startswith("-----BEGIN CERTIFICATE-----"))
        with open(self.ca) as f:
            self.assertEqual(body, f.read())

    def test_refuses_to_pose_as_another_name(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as raw:
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.client.wrap_socket(raw, server_hostname="bank.com")

    def test_untrusting_browser_is_warned_not_silently_accepted(self):
        with self.assertRaises(urllib.error.URLError):
            self.get(f"https://127.0.0.1:{self.port}/wxyz", ssl.create_default_context())

    def test_garbage_handshake_does_not_break_the_server(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(b"\x16\x03\x01\x00\x05hello")
            s.shutdown(socket.SHUT_WR)
            s.recv(100)
        self.assertEqual(self.get(f"https://127.0.0.1:{self.port}/wxyz", self.client)[0], 200)

    def test_kept_and_renewed(self):
        folder = os.path.join(self.tmp, "tls")
        with open(self.crt) as f:
            before = f.read()
        tlscert.ensure(folder, "testbox")
        with open(self.crt) as f:
            self.assertEqual(f.read(), before)                          # nothing to do: kept
        old = tlscert.local_ips
        tlscert.local_ips = lambda: old() + ["192.168.77.77"]           # the Wi-Fi address changed
        try:
            tlscert.ensure(folder, "testbox")
        finally:
            tlscert.local_ips = old
        with open(self.crt) as f:
            renewed = f.read()
        self.assertNotEqual(renewed, before)
        self.assertIn("192.168.77.77", {v for _, v in ssl._ssl._test_decode_cert(self.crt)["subjectAltName"]})
        with open(self.ca) as f:
            self.assertIn(f.read(), renewed)                             # same authority: installed certs stay valid
        tlscert.ensure(folder, "testbox")                                # back to normal for the other tests
        self.srv.ssl_ctx = tlscert.server_context(self.crt, self.key)

    def test_rsa_and_key_file(self):
        k = tlscert.rsa_key(1024)
        self.assertEqual(tlscert._key_from_pem(tlscert.key_pem(k)), k)
        sig = tlscert._sign(k, b"hello")
        em = pow(int.from_bytes(sig, "big"), k["e"], k["n"]).to_bytes(len(sig), "big")
        self.assertTrue(em.startswith(b"\x00\x01\xff"))
        self.assertTrue(em.endswith(hashlib.sha256(b"hello").digest()))

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl")
    def test_openssl_agrees(self):
        leaf = os.path.join(self.tmp, "leaf.pem")
        subprocess.run(["openssl", "x509", "-in", self.crt, "-out", leaf], check=True)
        ok = subprocess.run(["openssl", "verify", "-CAfile", self.ca, "-purpose", "sslserver", leaf],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        # the authority can't be misused for a real website, even by someone who stole it
        with open(os.path.join(self.tmp, "tls", "idrop-ca.key")) as f:
            ca_key = tlscert._key_from_pem(f.read())
        with open(self.ca) as f:
            ca_der = tlscert._pem_to_der(f.read())
        _, forged = tlscert.make_server_cert(ca_key, ca_der, "testbox", ["8.8.8.8"], extra_dns=["bank.com"])
        path = os.path.join(self.tmp, "forged.pem")
        with open(path, "w") as f:
            f.write(tlscert._pem("CERTIFICATE", forged))
        bad = subprocess.run(["openssl", "verify", "-CAfile", self.ca, path], capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("permitted subtree violation", bad.stdout + bad.stderr)


if __name__ == "__main__":
    unittest.main()
