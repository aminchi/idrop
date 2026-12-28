"""Windows only: is Windows Firewall keeping other devices away from iDrop? And the button that fixes it.

Reading the rules needs no special rights. Changing them does, so the fix is a separate file
(fix-windows-firewall.bat) that Windows starts after asking the user for permission."""
import json
import os
import subprocess
import sys

import nearby

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fix-windows-firewall.bat")
DOMAIN, PRIVATE, PUBLIC = 1, 2, 4     # Windows' numbers for the kinds of network
TCP, UDP, ANY = 6, 17, 256            # ... and for protocols

# Prints the active networks and the inbound rules that mention this program, or that open a port for every program.
_QUERY = r"""
$ErrorActionPreference = 'Stop'
$app = (Get-Process -Id $env:IDROP_PID).Path
$p = New-Object -ComObject HNetCfg.FwPolicy2
$active = $p.CurrentProfileTypes
$nets = @(foreach ($t in 1, 2, 4) { if ($active -band $t) {
    @{ type = $t; on = [bool]$p.FirewallEnabled($t); open = ($p.DefaultInboundAction($t) -eq 1) } } })
$rules = @(foreach ($r in $p.Rules) {
    if (-not $r.Enabled -or $r.Direction -ne 1) { continue }
    $prog = $r.ApplicationName
    if ($prog) { if ([Environment]::ExpandEnvironmentVariables($prog) -ne $app) { continue } }
    elseif ($r.serviceName -or -not $r.LocalPorts -or $r.LocalPorts -eq '*') { continue }
    @{ allow = ($r.Action -eq 1); mine = [bool]$prog; proto = [int]$r.Protocol; ports = [string]$r.LocalPorts
       nets = [int]$r.Profiles; remote = [string]$r.RemoteAddresses }
})
ConvertTo-Json -Compress -Depth 4 @{ nets = $nets; rules = $rules }
"""


def _covers(rule, net, proto, port):
    if not rule["nets"] & net or rule["proto"] not in (proto, ANY):
        return False
    if rule["remote"].lower() not in ("", "*", "localsubnet"):
        return False                                  # only about particular other computers
    ports = rule["ports"].replace(" ", "")
    if ports in ("", "*"):
        return rule["mine"]
    for part in ports.split(","):
        lo, _, hi = part.partition("-")
        if lo.isdigit() and int(lo) <= port <= int(hi if hi.isdigit() else lo):
            return True
    return False


def verdict(info, port):
    """"ok", "blocked", or "public" (allowed at home, but Windows treats this network as a public one)."""
    def reachable(net):
        for proto, p in ((TCP, port), (UDP, nearby.BEACON_PORT)):
            hits = [r["allow"] for r in info["rules"] if _covers(r, net["type"], proto, p)]
            if False in hits or not (hits or net["open"]):   # one block rule beats any number of allow rules
                return False
        return True
    nets = info["nets"]
    # Any reachable network is enough: virtual adapters often add an extra "public" one
    if not nets or any(not n["on"] or reachable(n) for n in nets):
        return "ok"
    if all(n["type"] == PUBLIC for n in nets) and reachable({"type": PRIVATE, "open": False}):
        return "public"
    return "blocked"


def check(port):
    """The verdict for this computer, or None if it can't be told (never guess: a false alarm is worse)."""
    if not sys.platform.startswith("win"):
        return None
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _QUERY],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
                             env=dict(os.environ, IDROP_PID=str(os.getpid())),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return verdict(json.loads(out.decode("ascii", "replace")), port)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def fix(port):
    """Start the fix. Windows asks for permission first; returns False if the user said no. Blocks until answered."""
    import ctypes
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", FIX, str(int(port)), None, 1) > 32
