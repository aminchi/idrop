"""Checks the built-in QR encoder against the `qrcode` library, module for module."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import qr  # noqa: E402

try:
    import qrcode
    from qrcode.util import QRData, MODE_8BIT_BYTE
except ImportError:
    qrcode = None

LEVELS = {qr.L: "ERROR_CORRECT_L", qr.M: "ERROR_CORRECT_M", qr.Q: "ERROR_CORRECT_Q", qr.H: "ERROR_CORRECT_H"}


@unittest.skipIf(qrcode is None, "qrcode library not installed")
class QRTest(unittest.TestCase):
    def reference(self, data, ecl, mask, version):
        q = qrcode.QRCode(version=version, error_correction=getattr(qrcode.constants, LEVELS[ecl]),
                          border=0, mask_pattern=mask)
        q.add_data(QRData(data.encode(), mode=MODE_8BIT_BYTE))
        q.make(fit=False)
        return q.get_matrix()

    def check(self, data, ecl, mask):
        mine = qr.encode(data, ecl=ecl, mask=mask)
        version = (len(mine) - 17) // 4
        self.assertEqual(mine, self.reference(data, ecl, mask, version), f"{data!r} level={ecl} mask={mask} v{version}")

    def test_idrop_links_all_masks(self):
        for link in ("http://192.168.1.50:8765/abcd", "http://10.0.0.7:8765/xyzw",
                     "http://[fe80::1]:8765/pqrs", "http://my-laptop.local:9000/token123"):
            for mask in range(8):
                self.check(link, qr.M, mask)

    def test_every_version_and_level(self):
        rnd = random.Random(7)
        for ecl in (qr.L, qr.M, qr.Q, qr.H):
            for n in range(1, 272, 3):   # lengths covering versions 1-10
                s = "".join(rnd.choice("abcdefghijklmnopqrstuvwxyz0123456789:/.-?=&") for _ in range(n))
                try:
                    qr.encode(s, ecl=ecl, mask=0)
                except ValueError:
                    continue   # longer than version 10 at this level
                self.check(s, ecl, rnd.randrange(8))

    def test_auto_mask_gives_valid_code(self):
        m = qr.encode("http://192.168.1.50:8765/abcd")
        self.assertIn(m, [self.reference("http://192.168.1.50:8765/abcd", qr.M, k, (len(m) - 17) // 4) for k in range(8)])


if __name__ == "__main__":
    unittest.main()
