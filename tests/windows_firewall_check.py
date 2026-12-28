"""Run by GitHub on a throwaway Windows computer: changes its real firewall, so don't run it on your own.
Block this program, see that iDrop notices, run the fix, see that iDrop is happy again."""
import os
import socket
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import winfirewall  # noqa: E402

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("Only for GitHub's test computers.")


def ps(cmd):
    subprocess.run(["powershell", "-NoProfile", "-Command", "$ErrorActionPreference='Stop'; " + cmd], check=True,
                   env=dict(os.environ, IDROP_PID=str(os.getpid())), timeout=90)


def expect(want, when):
    got = winfirewall.check(PORT)
    print(f"{when}: {got}", flush=True)
    if got != want:
        sys.exit(f"expected {want}")


PORT = 8799   # not the usual one, so this also checks that the fix is told the port
s = socket.socket()
s.bind(("0.0.0.0", PORT))
s.listen()
ps("Set-NetFirewallProfile -All -Enabled True -DefaultInboundAction Block; "
   "Get-NetConnectionProfile | Where-Object NetworkCategory -eq Public | Set-NetConnectionProfile -NetworkCategory Private; "
   "Get-NetConnectionProfile | Format-Table Name, NetworkCategory; "
   "New-NetFirewallRule -DisplayName 'cancelled question' -Direction Inbound -Action Block "
   "-Program (Get-Process -Id $env:IDROP_PID).Path | Out-Null")
expect("blocked", "after a cancelled Windows question")
out = subprocess.run(["cmd", "/c", winfirewall.FIX, str(PORT)], stdin=subprocess.DEVNULL, capture_output=True,
                     timeout=120).stdout.decode("utf-8", "replace")
print(out, flush=True)
expect("ok", "after the fix")
