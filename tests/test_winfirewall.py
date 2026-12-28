"""The Windows Firewall verdict, from rule lists like the ones Windows gives."""
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import winfirewall as wf  # noqa: E402


def net(kind=wf.PRIVATE, on=True, open=False):
    return {"type": kind, "on": on, "open": open}


def rule(allow=True, mine=True, proto=wf.ANY, ports="*", nets=wf.PRIVATE, remote="*"):
    return dict(allow=allow, mine=mine, proto=proto, ports=ports, nets=nets, remote=remote)


FIXED = [rule(mine=False, proto=wf.TCP, ports="8765", remote="LocalSubnet"),
         rule(mine=False, proto=wf.UDP, ports="8766", remote="LocalSubnet")]


class VerdictTest(unittest.TestCase):
    def check(self, want, nets, rules, port=8765):
        self.assertEqual(wf.verdict({"nets": nets, "rules": rules}, port), want)

    def test_no_rule_means_blocked(self):
        self.check("blocked", [net()], [])

    def test_allowed_program(self):
        self.check("ok", [net()], [rule(proto=wf.TCP), rule(proto=wf.UDP)])

    def test_both_ports_are_needed(self):
        self.check("blocked", [net()], [rule(proto=wf.TCP)])   # phones could connect, but Nearby stays empty

    def test_rules_made_by_the_fix(self):
        self.check("ok", [net()], FIXED)
        self.check("blocked", [net()], FIXED, port=9000)

    def test_block_rule_wins(self):
        self.check("blocked", [net()], FIXED + [rule(allow=False, proto=wf.TCP)])

    def test_public_network(self):
        self.check("public", [net(wf.PUBLIC)], FIXED)
        self.check("blocked", [net(wf.PUBLIC)], [])

    def test_extra_public_adapter_is_no_alarm(self):
        self.check("ok", [net(), net(wf.PUBLIC)], FIXED)

    def test_firewall_off_open_or_offline(self):
        self.check("ok", [net(on=False)], [])
        self.check("ok", [net(open=True)], [])
        self.check("ok", [], [])

    def test_other_rules_dont_count(self):
        self.check("blocked", [net()], [rule(mine=False), rule(remote="10.0.0.5/255.255.255.255")])

    def test_port_lists_and_ranges(self):
        self.check("ok", [net()], [rule(mine=False, proto=wf.TCP, ports="80, 8000-9000"),
                                   rule(mine=False, proto=wf.UDP, ports="8766")])

    def test_fix_file_is_there(self):
        with open(wf.FIX, "rb") as f:
            self.assertIn(b"iDrop-TCP", f.read())


if __name__ == "__main__":
    unittest.main()
