"""Sound files are valid, and a burst of events plays one sound rather than many."""
import os
import sys
import unittest
import wave

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import idrop  # noqa: E402


class SoundTest(unittest.TestCase):
    def test_sound_files(self):
        for name in ("received", "sent", "error"):
            with wave.open(os.path.join(idrop.SOUND_DIR, name + ".wav")) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth()), (1, 2))
                self.assertLess(w.getnframes() / w.getframerate(), 1.5)   # short

    def test_burst_plays_once(self):
        calls, orig = [], idrop._run_quietly
        idrop._run_quietly = lambda cmd, env=None: calls.append(cmd)
        idrop._last_sound.clear()
        try:
            if idrop.WINDOWS:
                self.skipTest("Windows plays through winsound, not a command")
            for _ in range(10):
                idrop.play_sound("sent")
        finally:
            idrop._run_quietly = orig
        self.assertLessEqual(len(calls), 1)
        self.assertFalse(idrop.play_sound("does-not-exist"))


if __name__ == "__main__":
    unittest.main()
