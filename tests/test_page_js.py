"""Loads the real phone page in headless Chromium/Chrome and checks its script runs without errors."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import idrop  # noqa: E402

BROWSER = next((shutil.which(b) for b in ("chromium", "chromium-browser", "google-chrome", "chrome") if shutil.which(b)), None)


@unittest.skipUnless(BROWSER, "needs Chromium or Chrome")
class PageScriptTest(unittest.TestCase):
    def test_page_script_runs(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)

        class H(idrop.Handler):
            token, outdir, name = "wxyz", tmp, "Test laptop"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        srv = idrop.Server(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        for ua in ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile Safari/604.1",
                   "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/140 Mobile Safari/537.36"):
            # --no-sandbox: some CI machines (Ubuntu 24.04) block Chrome's sandbox; this only loads our own local page
            r = subprocess.run([BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", "--no-sandbox", f"--user-data-dir={tmp}/b",
                                "--enable-logging=stderr", "--v=0", "--virtual-time-budget=3000", f"--user-agent={ua}",
                                "--dump-dom", f"http://127.0.0.1:{port}/wxyz"], capture_output=True, text=True, timeout=60)
            self.assertNotIn("Uncaught", r.stderr, r.stderr[-800:])
            self.assertIn('id="nbcard"', r.stdout)
            self.assertNotIn('id="nbcard" hidden', r.stdout)    # the script reached the end and showed the Nearby card
            self.assertIn('id="snd"', r.stdout)
            self.assertIn('id="gosecure" hidden', r.stdout)   # plain http server: no "open secure version" link


if __name__ == "__main__":
    unittest.main()
