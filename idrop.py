#!/usr/bin/env python3
"""iDrop - AirDrop-style file sharing between phones and this computer (Linux, Windows, macOS) over Wi-Fi.

Run:  python3 idrop.py [--port 8765] [--dir ~/Downloads/iDrop]
Then open the printed URL on your phone (or scan the QR code),
or use the iOS Shortcut described in README.md for Share Sheet sending.
"""
import argparse
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nearby  # noqa: E402

WINDOWS, MACOS = sys.platform.startswith("win"), sys.platform == "darwin"
CHUNK = 1024 * 1024
MAX_BYTES = 20 * 1024 ** 3  # 20 GB per file safety cap

# --- Outbox: things this computer shares for other devices to download ------------------
# Only items explicitly added here are reachable; each gets a random id, never a path.
_SHARED = {}
_LOCK = threading.Lock()


def share_file(path, for_guest=None, sender=None):
    """Offer a file on the page. `for_guest`: only that guest's page sees it (files sent to an iPhone)."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    sid = secrets.token_urlsafe(8)
    with _LOCK:
        _SHARED[sid] = {"id": sid, "kind": "file", "path": path, "name": os.path.basename(path),
                        "size": os.path.getsize(path), "time": time.time(), "downloads": 0}
        if for_guest:
            _SHARED[sid].update({"for": for_guest, "sender": sender})
    return sid


# --- Relay: the computer passes files on for guest pages (iPhones) --------------------------------
_RELAY_DIR = None
_JOBS = {}            # job id -> what a guest is sending through us
RELAY_KEEP = 2 * 3600 # files received for a guest are offered for 2 hours


def relay_dir(*parts):
    global _RELAY_DIR
    if _RELAY_DIR is None:
        _RELAY_DIR = tempfile.mkdtemp(prefix="idrop-relay-")
    d = os.path.join(_RELAY_DIR, *parts)
    os.makedirs(d, exist_ok=True)
    return d


def _relay_cleanup():
    now = time.time()
    with _LOCK:
        old = [sid for sid, i in _SHARED.items() if i.get("for") and now - i["time"] > RELAY_KEEP]
        paths = [_SHARED.pop(sid)["path"] for sid in old]
        for j in [k for k, v in _JOBS.items() if now - v["created"] > RELAY_KEEP]:
            del _JOBS[j]
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


MAX_TARGETS = 20


def _run_relay_target(job_id, tid, peer, guest):
    """Send a guest's staged files to one of the devices it picked, keeping that device's status for its page."""
    job = _JOBS[job_id]
    tgt = job["targets"][tid]
    paths = [f["path"] for f in job["files"]]

    def on(ev):
        t = ev["type"]
        with _LOCK:
            if t == "waiting":
                tgt["state"] = "waiting"
            elif t == "accepted":
                tgt["state"] = "sending"
            elif t == "progress":
                tgt["pct"][ev["index"]] = int(ev["done"] * 100 / ev["size"]) if ev["size"] else 100
            elif t == "file_done":
                tgt["pct"][ev["index"]] = 100
            elif t == "finished":
                tgt["state"] = "finished"
            elif t == "failed":
                tgt["state"] = "failed"
                tgt["reason"] = ev["reason"]
    try:
        nearby.send_files(peer, paths, guest["name"], guest["beacon_id"], on)
    finally:
        with _LOCK:
            job["running"] -= 1
            last = job["running"] == 0
        if last:   # every device is done with the staged copies
            shutil.rmtree(os.path.dirname(paths[0]), ignore_errors=True)


def share_text(text):
    sid = secrets.token_urlsafe(8)
    with _LOCK:
        _SHARED[sid] = {"id": sid, "kind": "text", "text": text, "time": time.time(), "downloads": 0}
    return sid


def unshare(sid):
    with _LOCK:
        _SHARED.pop(sid, None)


def clear_shared():
    with _LOCK:
        _SHARED.clear()


def shared_items():
    with _LOCK:
        return [dict(v) for v in _SHARED.values()]


# --- Anti-guessing: short link codes are fine only if guessing is slow ----------
FAIL_LIMIT = 10        # wrong codes allowed per device...
FAIL_WINDOW = 600      # ...within this many seconds; then blocked for FAIL_WINDOW
_FAILS = {}            # ip -> [count, window_start, blocked_until]


def _record_failure(ip):
    now = time.time()
    with _LOCK:
        c = _FAILS.setdefault(ip, [0, now, 0])
        if now - c[1] > FAIL_WINDOW:
            c[0], c[1] = 0, now
        c[0] += 1
        if c[0] >= FAIL_LIMIT:
            c[2] = now + FAIL_WINDOW
            print(f"  !  {ip} blocked for {FAIL_WINDOW // 60} min after {c[0]} wrong link codes")
            notify(f"Blocked {ip} for {FAIL_WINDOW // 60} minutes after {c[0]} wrong link codes", error=True)
            emit(type="blocked", ip=ip)


def _is_blocked(ip):
    with _LOCK:
        c = _FAILS.get(ip)
        if c and c[2] > time.time():
            return True
        if c and c[2] and c[2] <= time.time():
            del _FAILS[ip]  # block expired: start fresh
        return False

PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="iDrop">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="theme-color" content="#f2f2f7" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#000000" media="(prefers-color-scheme: dark)">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="icon" type="image/png" href="/favicon.png">
<link rel="manifest" href="/manifest.webmanifest?k=__K__">
<title>iDrop</title>
<script>try{const t=localStorage.getItem('idrop-theme');if(t==='light'||t==='dark')document.documentElement.dataset.theme=t}catch(e){}</script>
<style>
:root{--bg:#f2f2f7;--card:#fff;--fg:#111;--mut:#6b6b70;--acc:#0a84ff;--ok:#248a3d;--bad:#d70015;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#000;--card:#1c1c1e;--fg:#f2f2f7;--mut:#98989f;--ok:#30d158;--bad:#ff453a;color-scheme:dark}}
:root[data-theme=dark]{--bg:#000;--card:#1c1c1e;--fg:#f2f2f7;--mut:#98989f;--ok:#30d158;--bad:#ff453a;color-scheme:dark}
body{transition:background .2s,color .2s}
.top{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.tbtns{display:flex;gap:8px;flex:none}
#theme,#snd{flex:none;width:44px;height:44px;margin:8px 0 0;padding:0;border-radius:50%;background:var(--card);color:var(--fg);
 font-size:20px;line-height:44px;box-shadow:0 1px 3px #0002;cursor:pointer}
*{box-sizing:border-box}body{margin:0;font:16px -apple-system,system-ui,sans-serif;background:var(--bg);color:var(--fg)}
main{max-width:560px;margin:0 auto;padding:24px 16px}
h1{font-size:28px;margin:8px 0 4px}p.sub{color:var(--mut);margin:0 0 20px}
.card{background:var(--card);border-radius:14px;padding:16px;margin-bottom:16px}
.pick{display:block;text-align:center;background:var(--acc);color:#fff;border-radius:12px;padding:16px;font-weight:600;font-size:18px;cursor:pointer}
input[type=file]{display:none}
textarea{width:100%;min-height:90px;border-radius:10px;border:1px solid #8884;padding:10px;font:inherit;background:transparent;color:inherit}
button{margin-top:10px;width:100%;padding:12px;border:0;border-radius:10px;background:var(--acc);color:#fff;font:600 16px -apple-system,system-ui,sans-serif}
.item{padding:10px 0;border-bottom:1px solid #8883}.item:last-child{border:0}
.name{font-weight:500;word-break:break-all}.meta{color:var(--mut);font-size:13px}
.bar{height:6px;background:#8883;border-radius:3px;margin-top:6px;overflow:hidden}
.bar i{display:block;height:100%;width:0;background:var(--acc);transition:width .2s}
.done .bar i{background:var(--ok)}.fail .bar i{background:var(--bad);width:100%}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);margin:0 0 6px}
.row{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid #8883}.row:last-child{border:0}
.row .grow{flex:1;min-width:0}.txt{white-space:pre-wrap;word-break:break-word}
.btn{flex:none;padding:8px 14px;border-radius:9px;background:var(--acc);color:#fff;text-decoration:none;font-weight:600;font-size:14px;border:0;width:auto;margin:0}
.empty{color:var(--mut);font-size:14px;padding:6px 0}
.hint{display:none;text-align:center;color:var(--mut);font-size:14px;margin-top:10px}
@media (pointer:fine){.hint{display:block}}
#drop{position:fixed;inset:0;z-index:9;background:rgba(10,132,255,.88);color:#fff;display:flex;align-items:center;
 justify-content:center;flex-direction:column;font:600 26px -apple-system,system-ui,sans-serif;border:6px dashed #fff8}
#drop[hidden]{display:none}#drop small{font-size:15px;font-weight:400;margin-top:8px;opacity:.9}
#warn{color:var(--bad);font-size:14px;text-align:center;margin-top:8px}
#toast{position:fixed;left:12px;right:12px;top:12px;z-index:8;max-width:536px;margin:0 auto;padding:12px 14px;border-radius:12px;
 color:#fff;font-weight:600;box-shadow:0 8px 28px #0005;display:flex;gap:10px;align-items:center;animation:pop .2s ease-out}
#toast.ok{background:#248a3d}#toast.bad{background:#d70015}#toast[hidden]{display:none}#toast span{flex:1}
#toast button{width:auto;margin:0;padding:4px 10px;background:#fff3;font-size:18px;line-height:1}
@keyframes pop{from{transform:translateY(-12px);opacity:0}}
#conn{background:#d70015;color:#fff;border-radius:12px;padding:12px 14px;margin-bottom:16px;font-size:15px}
.ok-t{color:var(--ok);font-weight:600}.bad-t{color:var(--bad);font-weight:600}
.retry{width:auto;margin:8px 0 0;padding:6px 16px;font-size:14px}
.applink{display:block;color:var(--fg);text-decoration:none;font-size:15px;padding-top:12px}.applink[hidden]{display:none}
.applink b{color:var(--acc)}
#nbcard input{width:100%;padding:11px;border-radius:10px;border:1px solid #8884;font:inherit;background:transparent;color:inherit;margin-top:10px}
.dev{display:flex;align-items:center;gap:10px;width:100%;margin:8px 0 0;padding:12px 14px;border-radius:12px;background:var(--bg);
 color:var(--fg);font:600 16px -apple-system,system-ui,sans-serif;text-align:left;border:2px solid transparent;cursor:pointer}
.dev .ck{flex:none;width:22px;height:22px;border-radius:50%;border:2px solid var(--mut);display:flex;align-items:center;
 justify-content:center;font-size:14px;color:#fff}
.dev.sel{border-color:var(--acc)}.dev.sel .ck{background:var(--acc);border-color:var(--acc)}
.dev small{margin-left:auto;color:var(--mut);font-weight:400;font-size:13px}
.nbbar{display:flex;align-items:center;justify-content:space-between;margin-top:10px;font-size:14px}
#nbgo{margin-top:10px}#nbgo[hidden]{display:none}
#askm{position:fixed;inset:0;z-index:9;background:#0009;display:flex;align-items:center;justify-content:center;padding:16px}
#askm[hidden]{display:none}#askm .box{background:var(--card);color:var(--fg);border-radius:16px;padding:20px;max-width:420px;width:100%}
#askm .btns{display:flex;gap:10px;margin-top:16px}#askm .btns button{margin:0}
#qrcard summary{list-style:none;cursor:pointer;color:var(--acc);font-weight:600;font-size:15px}
#qrcard summary::-webkit-details-marker{display:none}#qrcard[open] summary{color:var(--mut);font-size:13px;
 text-transform:uppercase;letter-spacing:.04em}
.qrbox{display:flex;flex-direction:column;align-items:center;gap:10px;margin-top:12px}
.qrimg{background:#fff;padding:10px;border-radius:12px;line-height:0}.qrimg svg{width:200px;height:200px}
.pageurl{font:600 16px ui-monospace,Menlo,Consolas,monospace;color:var(--acc);word-break:break-all;text-align:center;
 background:var(--bg);border-radius:10px;padding:10px 12px;width:100%;user-select:all}
#copyurl{width:auto;padding:10px 22px;margin:0}
.secondary{background:var(--bg)!important;color:var(--acc)!important}.link{color:var(--acc);text-decoration:none}
.steps{margin:8px 0 0;padding-left:22px;font-size:15px;line-height:1.5}.steps li{margin:4px 0}
details{margin-top:12px;font-size:15px}summary{color:var(--acc);font-weight:600;cursor:pointer;padding:4px 0}
.urlbox{display:flex;gap:8px;margin:6px 0}.urlbox input{flex:1;min-width:0;font:13px ui-monospace,Menlo,monospace;padding:8px;
 border-radius:8px;border:1px solid #8884;background:transparent;color:inherit}.urlbox button{width:auto;margin:0;padding:8px 14px;font-size:14px}.apphint{color:var(--mut);font-size:13px;margin-top:10px;line-height:1.4}
#certcard summary{list-style:none;cursor:pointer;color:var(--acc);font-weight:600;font-size:15px}
#certcard summary::-webkit-details-marker{display:none}#certcard ol{padding-left:22px;margin:6px 0;font-size:14px;line-height:1.5}
#certcard h3{font-size:15px;margin:12px 0 0}#certcard .btn{display:inline-block;margin:10px 0 4px}
#gosecure{display:block;text-decoration:none;color:var(--fg);font-size:15px}#gosecure b{color:var(--acc)}#gosecure[hidden]{display:none}
</style></head><body data-name="__NAME__" data-secure="__SECURE__"><div id="drop" hidden>Drop to send to __NAME__<small>Files are saved there right away</small></div><main>
<div id="toast" hidden role="status" aria-live="polite"><span></span><button aria-label="Dismiss">&times;</button></div>
<div class="top"><div><h1>iDrop</h1><p class="sub">Connected to <b>__NAME__</b></p></div>
<div class="tbtns"><button id="snd" type="button" aria-label="Sounds on or off"></button>
<button id="theme" type="button" aria-label="Switch light or dark mode"></button></div></div>
<div id="conn" hidden></div>
<a class="card" id="gosecure" hidden>🔒 <b>Open the secure (https) version of this page</b></a>
<details class="card" id="certcard" hidden><summary>🔒 Seeing a “not private” warning? Remove it for good</summary>
<div class="meta" style="font-size:14px;margin-top:8px">The connection is encrypted. Browsers warn only because __NAME__ made its own
certificate instead of buying one. Install it once on this device and the warning goes away.
It only works for home-network addresses, never for real websites.</div>
<a class="btn" href="/idrop-certificate.crt" download>Download certificate</a>
<div id="cert-ios"><h3>iPhone / iPad</h3><ol><li>Tap <b>Download certificate</b>, then <b>Allow</b>.</li>
<li>Open <b>Settings</b> → <b>Profile Downloaded</b> → <b>Install</b>.</li>
<li><b>Settings → General → About → Certificate Trust Settings</b> → turn on <b>iDrop on __NAME__</b>.</li></ol></div>
<div id="cert-android"><h3>Android</h3><ol><li>Tap <b>Download certificate</b>.</li>
<li><b>Settings → Security → More security settings → Encryption &amp; credentials → Install a certificate → CA certificate</b>
(names vary a little by phone; search Settings for “CA certificate”).</li><li>Pick <b>iDrop-certificate.crt</b> from Downloads.</li></ol></div>
<div id="cert-win"><h3>Windows</h3><ol><li>Download, then double-click <b>iDrop-certificate.crt</b> → <b>Install Certificate</b>.</li>
<li>Choose <b>Current User</b> → <b>Place all certificates in the following store</b> → <b>Trusted Root Certification Authorities</b> → Finish.</li>
<li>Restart the browser.</li></ol></div>
<div id="cert-mac"><h3>Mac</h3><ol><li>Download, then double-click <b>iDrop-certificate.crt</b> (it opens in Keychain Access).</li>
<li>Double-click <b>iDrop on __NAME__</b> → <b>Trust</b> → <b>When using this certificate: Always Trust</b>.</li></ol></div>
</details>
<details class="card" id="qrcard"><summary>📷 Show QR code &amp; link to connect another device</summary>
<div class="qrbox"><div class="qrimg">__QR__</div><div class="pageurl" id="pageurl">__URL__</div>
<button id="copyurl" type="button">Copy link</button>
<div class="meta" style="text-align:center">Scan with a phone camera, or open the link in a browser on the same Wi-Fi.</div></div>
</details>
<div class="card" id="fromk" hidden><h2>From __NAME__</h2><div id="inbox"></div></div>
<div class="card" id="nbcard" hidden><h2>Nearby</h2>
<div id="nboff"><div class="meta" style="font-size:15px">Send to and receive from nearby iDrop phones and computers,
like AirDrop. __NAME__ passes the files on for you.</div>
<input id="nbname" maxlength="40" placeholder="Your name, e.g. Sam's iPhone" autocomplete="off" aria-label="Your name">
<button id="nbon" type="button">Turn on Nearby</button></div>
<div id="nbonbox" hidden><div class="meta">Visible as <b id="nbme"></b> · keep this page open ·
<a href="#" id="nbstop" class="link">Turn off</a></div>
<div class="nbbar"><span class="meta" id="nbcount"></span><a href="#" id="nball" class="link"></a></div>
<div id="nbdevs"></div><button id="nbgo" type="button" hidden></button><div id="nbjobs"></div></div></div>
<input type="file" id="nbfile" multiple hidden>
<div id="askm" hidden role="dialog" aria-modal="true" aria-labelledby="askt"><div class="box">
<h3 id="askt" style="margin:0 0 6px"></h3><div id="askb" class="meta" style="font-size:15px;white-space:pre-line"></div>
<div id="askc" class="meta" style="margin-top:8px"></div>
<div class="btns"><button id="askno" class="secondary" type="button">Decline</button><button id="askyes" type="button">Accept</button></div>
</div></div>
<h2 style="margin-left:4px">Send to __NAME__</h2>
<div class="card"><label class="pick">Choose photos &amp; files<input id="f" type="file" multiple></label>
<div class="hint">or drag files anywhere onto this page</div><div id="warn" hidden></div></div>
<div class="card"><textarea id="t" placeholder="Or paste text / a link..."></textarea><button id="sendt">Send text</button></div>
<div class="card" id="list" hidden></div>
<div class="card" id="appcard" hidden><h2>Android app</h2>
<div class="row"><div class="grow"><div class="name">📱 iDrop for Android</div>
<div class="meta">Share → Send to computer from any app · __APK__</div></div>
<a class="btn" id="apkdl" download="iDrop.apk">Download</a></div>
<a id="applink" class="applink" hidden>Already installed? <b>Tap here to connect it</b></a>
<div class="apphint" id="apphint"></div></div>
<div class="card" id="ioscard" hidden><h2>iPhone app</h2>
<div id="iosadd"><div class="name">📲 Add iDrop to your Home Screen</div>
<ol class="steps"><li>Tap the <b>Share</b> button (the square with an arrow ↑) in Safari.</li>
<li>Scroll down and tap <b>Add to Home Screen</b>.</li>
<li>Tap <b>Add</b>. iDrop now opens from its own icon, like an app.</li></ol></div>
<details id="iosshortcut"><summary>Add “Send with iDrop” to the Share menu</summary>
<ol class="steps">
<li>Open the <b>Shortcuts</b> app, tap <b>+</b>, and name it <b>Send with iDrop</b>.</li>
<li>Tap <b>ⓘ</b> (details) and turn on <b>Show in Share Sheet</b>.</li>
<li>Add the action <b>Repeat with Each</b> (item in <i>Shortcut Input</i>).</li>
<li>Inside it, add <b>Get Contents of URL</b> and paste this address:
<div class="urlbox"><input id="upurl" readonly aria-label="Upload address"><button id="upcopy" type="button">Copy</button></div>
Tap <b>▸</b> to show more: Method <b>POST</b>, Request Body <b>File</b> = <i>Repeat Item</i>,
and add a header <b>X-Filename</b> = <i>Repeat Item</i> › <b>Name</b>.</li>
<li>Optional: after the loop, add <b>Show Notification</b> “Sent ✓”.</li>
<li>Now in Photos or Files, tap <b>Share → Send with iDrop</b>. Allow local network access if asked.</li></ol></details></div>
</main><script>
const NAME=document.body.dataset.name||'the computer';
const K=new URLSearchParams(location.search).get('k')||decodeURIComponent(location.pathname.slice(1));
const list=document.getElementById('list');
(()=>{const ua=navigator.userAgent,android=/Android/i.test(ua),apple=/iPhone|iPad|iPod/i.test(ua)||(/Macintosh/.test(ua)&&navigator.maxTouchPoints>1);
 if(/iDropApp/.test(ua)||apple||!'__APK__')return;  // not in the app itself, not on iPhone/iPad, only if this computer has the APK
 document.getElementById('appcard').hidden=false;
 document.getElementById('apkdl').href='/app/iDrop.apk?k='+encodeURIComponent(K);
 const al=document.getElementById('applink'),hint=document.getElementById('apphint');
 if(android){al.href='idrop://connect?url='+encodeURIComponent(location.origin+'/'+K);al.hidden=false;
  hint.textContent='After downloading, tap the file to install. Android will ask you to allow installing apps from your browser, and may warn that the app is not from the Play Store.'}
 else hint.textContent='Download it here, then send it to an Android phone and open it there to install.'})();
const themeBtn=document.getElementById('theme'),sysDark=matchMedia('(prefers-color-scheme: dark)');
const isDark=()=>{const t=document.documentElement.dataset.theme;return t?t==='dark':sysDark.matches};
function paintThemeBtn(){const d=isDark();themeBtn.textContent=d?'☀️':'🌙';
 themeBtn.title=themeBtn.ariaLabel=d?'Switch to light mode':'Switch to dark mode'}
themeBtn.onclick=()=>{const t=isDark()?'light':'dark';document.documentElement.dataset.theme=t;
 try{localStorage.setItem('idrop-theme',t)}catch(e){}paintThemeBtn()};
sysDark.addEventListener('change',paintThemeBtn);paintThemeBtn();
// ---- sounds: the same notes as the iDrop app on the computer, made live with Web Audio (no files) ----
let actx=null,soundOn=true;try{soundOn=localStorage.getItem('idrop-sound')!=='off'}catch(e){}
const sndBtn=document.getElementById('snd');
function paintSnd(){sndBtn.textContent=soundOn?'🔔':'🔕';
 sndBtn.title=sndBtn.ariaLabel=soundOn?'Sounds on - tap to mute':'Sounds off - tap to turn on'}
function unlockAudio(){if(!soundOn)return;try{actx=actx||new(window.AudioContext||window.webkitAudioContext)();
 if(actx.state!=='running')actx.resume()}catch(e){actx=null}}   // phones only allow sound after a tap
['pointerdown','touchend','click','keydown'].forEach(t=>addEventListener(t,unlockAudio,{passive:true,capture:true}));
const NOTES={received:[[659.25,0,.38,.9,5],[987.77,.11,.34,.9,4.5]],   // [Hz, start, volume, length, decay]
 sent:[[1046.5,0,.28,.4,9],[1568,.06,.26,.5,8]],error:[[440,0,.4,.5,6],[329.63,.16,.42,.6,5]]};
const lastSnd={};
function play(name){if(!soundOn||!actx||actx.state!=='running')return;
 const now=performance.now();if(now-(lastSnd[name]||0)<700)return;lastSnd[name]=now;   // one sound per burst
 const t0=actx.currentTime+0.02,master=actx.createGain();master.gain.value=0.6;master.connect(actx.destination);
 for(const [f,st,vol,len,dec] of NOTES[name]){const env=actx.createGain(),t=t0+st;
  env.gain.setValueAtTime(0,t);env.gain.linearRampToValueAtTime(vol,t+0.006);env.gain.setTargetAtTime(0,t+0.006,1/dec);
  env.connect(master);
  for(const [h,a] of [[1,1],[2,.25],[3,.08]]){const o=actx.createOscillator(),g=actx.createGain();
   o.frequency.value=f*h;g.gain.value=a/1.33;o.connect(g);g.connect(env);o.start(t);o.stop(t+len+0.05)}}}
sndBtn.onclick=()=>{soundOn=!soundOn;try{localStorage.setItem('idrop-sound',soundOn?'on':'off')}catch(e){}
 paintSnd();if(soundOn){unlockAudio();setTimeout(()=>play('sent'),80)}};
paintSnd();
function fmt(n){return n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':n<1073741824?(n/1048576).toFixed(1)+' MB':(n/1073741824).toFixed(2)+' GB'}
function row(name,size){list.hidden=false;const d=document.createElement('div');d.className='item';
 d.innerHTML='<div class="name"></div><div class="meta"></div><div class="bar"><i></i></div>';
 d.querySelector('.name').textContent=name;d.querySelector('.meta').textContent=fmt(size)+' - waiting';list.prepend(d);return d}
const toastEl=document.getElementById('toast'),toastMsg=toastEl.querySelector('span');
toastEl.querySelector('button').onclick=()=>toastEl.hidden=true;
function toast(msg,ok){toastMsg.textContent=msg;toastEl.className=ok?'ok':'bad';toastEl.hidden=false;clearTimeout(toast.t);
 try{navigator.vibrate&&navigator.vibrate(ok?50:[90,60,90])}catch(e){}
 toast.t=setTimeout(()=>toastEl.hidden=true,ok?4000:9000)}
function why(x){if(x.status===0)return "Lost connection to "+NAME+". Check Wi-Fi and that iDrop is open.";
 if(x.status===403)return "This link no longer works. Scan the new QR code in iDrop on "+NAME+".";
 if(x.status===429)return "Blocked for 10 minutes after wrong link codes.";
 if(x.status===413)return "File is too big.";
 return (x.responseText||('Error '+x.status)).slice(0,160)}
let active=0;addEventListener('beforeunload',e=>{if(active){e.preventDefault();e.returnValue=''}});
function up(body,name,el){active++;return new Promise(res=>{const x=new XMLHttpRequest();
 el.classList.remove('done','fail');const old=el.querySelector('.retry');if(old)old.remove();
 x.open('POST','/upload?k='+encodeURIComponent(K));x.setRequestHeader('X-Filename',encodeURIComponent(name));
 const bar=el.querySelector('.bar i'),meta=el.querySelector('.meta');const t0=Date.now();
 bar.style.width='0';meta.className='meta';meta.textContent=fmt(body.size)+' - starting';
 x.upload.onprogress=e=>{if(e.lengthComputable){bar.style.width=(e.loaded/e.total*100)+'%';
  const s=(Date.now()-t0)/1000;meta.textContent=fmt(e.loaded)+' / '+fmt(e.total)+(s>0.5?' - '+fmt(e.loaded/s)+'/s':'')}};
 const fail=msg=>{el.classList.add('fail');meta.className='meta bad-t';meta.textContent='✗ Failed: '+msg;
  const b=document.createElement('button');b.className='retry';b.textContent='Retry';
  b.onclick=()=>up(body,name,el).then(ok=>{toast(ok?'✓ '+name+' sent to '+NAME:'✗ '+name+' failed again',ok);play(ok?'sent':'error')});
  el.append(b);active--;res(false)};
 x.onload=()=>{if(x.status==200){el.classList.add('done');bar.style.width='100%';meta.className='meta ok-t';
   meta.textContent='✓ Saved on '+NAME+' as '+JSON.parse(x.responseText).saved;active--;res(true)}else fail(why(x))};
 x.onerror=()=>fail(why({status:0}));x.ontimeout=()=>fail('Timed out.');x.send(body)})}
let queue=Promise.resolve();
function sendFiles(fs){if(!fs.length)return;const rows=fs.map(f=>row(f.name,f.size));
 queue=queue.then(async()=>{let ok=0;for(let i=0;i<fs.length;i++)if(await up(fs[i],fs[i].name,rows[i]))ok++;
  const bad=fs.length-ok;
  if(!bad)toast(fs.length==1?'\u2713 '+fs[0].name+' sent to '+NAME:'\u2713 All '+fs.length+' files sent to '+NAME,true);
  else toast('\u2717 '+(fs.length==1?fs[0].name+' failed':bad+' of '+fs.length+' failed')+'. Tap Retry below.',false);
  play(bad?'error':'sent')})}
document.getElementById('f').onchange=e=>{sendFiles([...e.target.files]);e.target.value=''};
const drop=document.getElementById('drop'),warn=document.getElementById('warn');let depth=0;
const hasFiles=e=>e.dataTransfer&&[...e.dataTransfer.types].includes('Files');
addEventListener('dragenter',e=>{if(!hasFiles(e))return;e.preventDefault();depth++;drop.hidden=false});
addEventListener('dragover',e=>{if(hasFiles(e)){e.preventDefault();e.dataTransfer.dropEffect='copy'}});
addEventListener('dragleave',e=>{if(!hasFiles(e))return;if(--depth<=0){depth=0;drop.hidden=true}});
addEventListener('drop',e=>{if(!hasFiles(e))return;e.preventDefault();depth=0;drop.hidden=true;
 const items=[...(e.dataTransfer.items||[])];let folders=0;const fs=[];
 [...e.dataTransfer.files].forEach((f,i)=>{const en=items[i]&&items[i].webkitGetAsEntry&&items[i].webkitGetAsEntry();
  if(en&&en.isDirectory)folders++;else fs.push(f)});
 warn.hidden=!folders;if(folders)warn.textContent=folders+' folder(s) skipped - zip a folder first to send it.';
 sendFiles(fs)});
document.getElementById('sendt').onclick=()=>{const v=document.getElementById('t').value;if(!v.trim())return;
 const b=new Blob([v],{type:'text/plain'});const n='text-'+new Date().toISOString().replace(/[:.]/g,'-')+'.txt';
 up(b,n,row(n,b.size)).then(ok=>{if(ok)document.getElementById('t').value='';
  toast(ok?'\u2713 Text sent to '+NAME:'\u2717 Text not sent. Tap Retry below.',ok);play(ok?'sent':'error')})};
const inbox=document.getElementById('inbox');let last='',known=null;
function copyText(t,btn){const a=document.createElement('textarea');a.value=t;a.setAttribute('readonly','');
 a.style.position='fixed';a.style.opacity='0';document.body.appendChild(a);a.select();a.setSelectionRange(0,t.length);
 let ok=false;try{ok=document.execCommand('copy')}catch(e){}a.remove();
 btn.textContent=ok?'\u2713 Copied':'Copy failed';setTimeout(()=>btn.textContent='Copy',1800);
 toast(ok?'\u2713 Copied - paste it anywhere':'\u2717 Couldn’t copy. Press and hold the text to copy it.',ok);return ok}
const conn=document.getElementById('conn');let misses=0;
function banner(msg){conn.hidden=!msg;if(msg)conn.textContent=msg}
async function refresh(){let r;try{r=await fetch('/api/shared?k='+encodeURIComponent(K)+'&g='+nb.gid,{cache:'no-store'})}
 catch(e){if(++misses===2)play('error');if(misses>=2)banner("\u26A0 Can't reach "+NAME+". Make sure iDrop is open there and you're on the same Wi-Fi.");return}
 misses=0;if(r.status===403)return banner("\u26A0 This link no longer works. Scan the new QR code in iDrop on "+NAME+".");
 if(r.status===429)return banner("\u26A0 This device is blocked for 10 minutes after too many wrong link codes.");
 if(!r.ok)return;banner('');try{
 const items=await r.json();const ids=items.map(i=>i.id);
 if(known&&ids.some(id=>!known.has(id)))play('received');known=new Set(ids);const sig=JSON.stringify(items.map(i=>i.id+':'+i.downloads));if(sig===last)return;last=sig;
 inbox.innerHTML='';document.getElementById('fromk').hidden=!items.length;if(!items.length)return;
 for(const it of items){const d=document.createElement('div');d.className='row';const g=document.createElement('div');g.className='grow';
  if(it.kind==='file'){g.innerHTML='<div class="name"></div><div class="meta"></div>';g.children[0].textContent=it.name;g.children[1].textContent=(it.sender?'from '+it.sender+' \u00b7 ':'')+fmt(it.size)+(it.downloads?' \u00b7 \u2713 Downloaded':'');if(it.downloads)g.children[1].className='meta ok-t';
   const a=document.createElement('a');a.className='btn';a.textContent='Download';a.href='/dl/'+it.id+'?k='+encodeURIComponent(K);a.setAttribute('download',it.name);d.append(g,a)}
  else{g.className='grow txt';g.textContent=it.text;const b=document.createElement('button');b.className='btn';b.textContent='Copy';
   b.onclick=()=>{if(copyText(it.text,b))fetch('/api/seen/'+it.id+'?k='+encodeURIComponent(K),{method:'POST'})};d.append(g,b)}
  inbox.append(d)}}catch(e){}}
(()=>{const ua=navigator.userAgent;
 if(!(/iPhone|iPad|iPod/i.test(ua)||(/Macintosh/.test(ua)&&navigator.maxTouchPoints>1)))return;
 document.getElementById('ioscard').hidden=false;
 if(navigator.standalone===true){document.getElementById('iosadd').hidden=true;document.getElementById('iosshortcut').open=false}
 const u=document.getElementById('upurl');u.value=location.origin+'/upload?k='+K;
 document.getElementById('upcopy').onclick=e=>copyText(u.value,e.target);u.onfocus=()=>u.select()})();
// ---- https: offer the secure page, and the certificate guide (with this device's steps first) ----
(()=>{const ua=navigator.userAgent,sec=document.body.dataset.secure,inApp=/iDropApp/.test(ua);
 if(location.protocol==='http:'&&sec&&!inApp){const a=document.getElementById('gosecure');a.href=sec;a.hidden=false}
 if(location.protocol!=='https:'||inApp)return;
 const c=document.getElementById('certcard');c.hidden=false;
 const os=/iPhone|iPad|iPod/.test(ua)||(/Macintosh/.test(ua)&&navigator.maxTouchPoints>1)?'ios':/Android/.test(ua)?'android'
  :/Windows/.test(ua)?'win':/Macintosh/.test(ua)?'mac':'';
 if(os){const mine=document.getElementById('cert-'+os);mine.parentNode.insertBefore(mine,c.querySelector('[id^=cert-]'))}})();
// ---- QR code & link card: open on computers, one tap away on phones ----
(()=>{const q=document.getElementById('qrcard');const phone=/iPhone|iPad|iPod|Android/i.test(navigator.userAgent)
 ||(/Macintosh/.test(navigator.userAgent)&&navigator.maxTouchPoints>1);
 if(/iDropApp/.test(navigator.userAgent))q.hidden=true;else q.open=!phone;
 const sm=q.querySelector('summary'),label=()=>{sm.textContent=q.open?'QR code & link to connect another device'
  :'📷 Show QR code & link to connect another device'};q.addEventListener('toggle',label);label();
 document.getElementById('copyurl').onclick=e=>copyText(document.getElementById('pageurl').textContent.trim(),e.target)})();
// ---- Nearby through the computer (for iPhones and any browser): it announces this page as a device ----
const $=id=>document.getElementById(id);
const rid=n=>Array.from(crypto.getRandomValues(new Uint8Array(n)),b=>b.toString(16).padStart(2,'0')).join('');
const nb={on:false,gid:'',name:'',target:null,seen:new Set(),asking:null,timer:null,jobs:{}};
try{nb.gid=localStorage.getItem('idrop-guest')||'';nb.name=localStorage.getItem('idrop-guest-name')||'';
 nb.on=localStorage.getItem('idrop-nearby')==='on'}catch(e){}
if(!/^[0-9a-f]{24}$/.test(nb.gid)){nb.gid=rid(12);try{localStorage.setItem('idrop-guest',nb.gid)}catch(e){}}
function nbStore(){try{localStorage.setItem('idrop-guest-name',nb.name);localStorage.setItem('idrop-nearby',nb.on?'on':'off')}catch(e){}}
function nbPaint(){$('nboff').hidden=nb.on;$('nbonbox').hidden=!nb.on;$('nbme').textContent=nb.name;$('nbname').value=nb.name}
if(!/iDropApp/.test(navigator.userAgent))$('nbcard').hidden=false;   // the Android app has its own Nearby
$('nbon').onclick=()=>{const n=$('nbname').value.trim();if(!n){$('nbname').focus();toast('Type a name others will see, e.g. Sam\u2019s iPhone',false);return}
 nb.name=n.slice(0,40);nb.on=true;nbStore();nbPaint();$('nbdevs').innerHTML='<div class="empty">Looking for nearby devices\u2026</div>';nbPoll()};
$('nbstop').onclick=e=>{e.preventDefault();nb.on=false;nbStore();nbPaint()};
// Devices: tap to select one or several, then "Choose files". The computer serving this page is listed too.
nb.sel=new Set();nb.list=[];
function nbDevs(list){nb.list=[{id:'@host',name:NAME,kind:'computer',host:true}].concat(list);
 for(const id of [...nb.sel])if(!nb.list.some(d=>d.id===id))nb.sel.delete(id);   // forget devices that left
 const box=$('nbdevs'),sig=JSON.stringify(nb.list)+[...nb.sel];if(box.dataset.sig===sig)return;box.dataset.sig=sig;box.innerHTML='';
 for(const d of nb.list){const b=document.createElement('button');b.type='button';b.className='dev'+(nb.sel.has(d.id)?' sel':'');
  b.setAttribute('aria-pressed',nb.sel.has(d.id));
  b.innerHTML='<span class="ck"></span><span class="nm"></span><small></small>';
  b.querySelector('.ck').textContent=nb.sel.has(d.id)?'✓':'';
  b.querySelector('.nm').textContent=(d.kind==='phone'?'\U0001F4F1 ':'\U0001F4BB ')+d.name;
  b.querySelector('small').textContent=d.host?'this computer':d.kind;
  b.onclick=()=>{nb.sel.has(d.id)?nb.sel.delete(d.id):nb.sel.add(d.id);box.dataset.sig='';nbDevs(list)};box.append(b)}
 const others=list.length;$('nbcount').textContent=others?(others+1)+' devices found':'Looking for other devices…';
 $('nball').textContent=nb.sel.size===nb.list.length?'Clear':'Select all';
 const n=nb.sel.size,go=$('nbgo');go.hidden=!n;go.textContent=n===1?'Choose files for '+nb.list.find(d=>nb.sel.has(d.id)).name
  :'Choose files for '+n+' devices'}
$('nball').onclick=e=>{e.preventDefault();if(nb.sel.size===nb.list.length)nb.sel.clear();else nb.list.forEach(d=>nb.sel.add(d.id));
 $('nbdevs').dataset.sig='';nbDevs(nb.list.filter(d=>!d.host))};
$('nbgo').onclick=()=>$('nbfile').click();
$('nbfile').onchange=e=>{const fs=[...e.target.files];e.target.value='';if(!fs.length||!nb.sel.size)return;
 const targets=nb.list.filter(d=>nb.sel.has(d.id));
 if(targets.some(d=>d.host))sendFiles(fs);                           // straight to the computer, as always
 const others=targets.filter(d=>!d.host);if(others.length)nbSend(others,fs)};
function nbJobCard(targets,files){const c=document.createElement('div');c.className='item';
 c.innerHTML='<div class="name"></div><div class="meta st"></div><div class="tg"></div><div class="files"></div>';
 c.querySelector('.name').textContent='To '+targets.map(d=>d.name).join(', ');
 c.querySelector('.st').textContent='Getting files ready…';
 for(const f of files){const r=document.createElement('div');r.className='meta';r.dataset.base=f.name+' · '+fmt(f.size);
  r.textContent=r.dataset.base;c.querySelector('.files').append(r)}
 $('nbjobs').prepend(c);return c}
function nbFile(c,i,txt){const r=c.querySelector('.files').children[i];if(r)r.textContent=r.dataset.base+' — '+txt}
function nbJobDone(c,ok,msg){if(c.dataset.done)return;c.dataset.done='1';const st=c.querySelector('.st');
 st.textContent=msg;st.className='meta st '+(ok?'ok-t':'bad-t');toast(msg,ok);play(ok?'sent':'error')}
async function nbSend(targets,fs){const job=rid(9),card=nbJobCard(targets,fs);
 for(let i=0;i<fs.length;i++){   // upload once; the computer passes the files on to every chosen device
  const ok=await new Promise(res=>{const x=new XMLHttpRequest();
   x.open('POST','/api/relay/upload?k='+encodeURIComponent(K)+'&g='+nb.gid+'&job='+job);
   x.setRequestHeader('X-Filename',encodeURIComponent(fs[i].name));
   x.upload.onprogress=ev=>{if(ev.lengthComputable)nbFile(card,i,'getting ready '+Math.round(ev.loaded/ev.total*100)+'%')};
   x.onload=()=>res(x.status===200);x.onerror=()=>res(false);x.send(fs[i])});
  if(!ok)return nbJobDone(card,false,'✗ Lost connection to '+NAME+'.');
  nbFile(card,i,'ready')}
 nb.jobs[job]=card;card.querySelector('.st').textContent='Asking…';
 const r=await fetch('/api/relay/send?k='+encodeURIComponent(K)+'&g='+nb.gid,{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify({job,to:targets.map(d=>d.id)})}).catch(()=>null);
 if(!r||!r.ok)nbJobDone(card,false,'✗ Couldn’t start sending.')}
function nbJobs(list){for(const j of list){const c=nb.jobs[j.job];if(!c||c.dataset.done)continue;
 const tg=c.querySelector('.tg');tg.innerHTML='';let done=0,okN=0;
 for(const t of j.targets){const r=document.createElement('div');let txt,cls='meta';
  if(t.state==='asking'||t.state==='waiting')txt='waiting for them to accept…';
  else if(t.state==='sending')txt='sending '+Math.round(t.pct.reduce((a,b)=>a+b,0)/Math.max(1,t.pct.length))+'%';
  else if(t.state==='finished'){txt='✓ sent';cls+=' ok-t';done++;okN++}
  else{txt='✗ '+t.reason;cls+=' bad-t';done++}
  r.className=cls;r.textContent=t.to+' — '+txt;tg.append(r)}
 const n=j.targets.length;
 c.querySelector('.st').textContent=done<n?(n>1?'Sending to '+n+' devices…':'Sending…'):'';
 if(done===n){if(okN===n)nbJobDone(c,true,n===1?'✓ Sent to '+j.targets[0].to:'✓ Sent to all '+n+' devices');
  else nbJobDone(c,false,okN?'✗ '+(n-okN)+' of '+n+' didn’t get it':'✗ Not sent')}}}
function nbAsk(a){if(nb.asking||nb.seen.has(a.ticket))return;nb.asking=a;nb.seen.add(a.ticket);
 $('askt').textContent=a.from+' wants to send you';
 $('askb').textContent=a.count+(a.count==1?' file':' files')+(a.total?' ('+fmt(a.total)+')':'')+'\\n'
  +a.names.slice(0,5).map(n=>'\u2022 '+n).join('\\n')+(a.count>5?'\\n\u2026 and '+(a.count-5)+' more':'');
 let left=a.left||60;const tick=()=>{$('askc').textContent='Closes in '+left+' s';if(left--<=0)nbAnswer(false)};
 tick();nb.timer=setInterval(tick,1000);$('askm').hidden=false;play('received');
 try{navigator.vibrate&&navigator.vibrate(80)}catch(e){}}
async function nbAnswer(yes){const a=nb.asking;if(!a)return;nb.asking=null;clearInterval(nb.timer);$('askm').hidden=true;
 const r=await fetch('/api/nearby/answer?k='+encodeURIComponent(K)+'&g='+nb.gid,{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({ticket:a.ticket,accept:yes})}).then(r=>r.json()).catch(()=>({}));
 if(yes)toast(r.ok?'Receiving from '+a.from+'\u2026 files appear at the top of this page':'Too late: the request expired.',!!r.ok)}
$('askyes').onclick=()=>nbAnswer(true);$('askno').onclick=()=>nbAnswer(false);
async function nbPoll(){if(!nb.on||document.hidden)return;try{
 const r=await fetch('/api/nearby?k='+encodeURIComponent(K)+'&g='+nb.gid+'&n='+encodeURIComponent(nb.name),{cache:'no-store'});
 const d=await r.json();
 if(!d.available){const b=$('nbdevs');b.dataset.sig='';b.innerHTML='<div class="empty"></div>';
  b.firstChild.textContent='Nearby is turned off in iDrop on '+NAME+'.';return}
 nbDevs(d.devices);nbJobs(d.jobs);if(d.asks.length)nbAsk(d.asks[0])}catch(e){}}
setInterval(nbPoll,2000);nbPaint();
refresh();setInterval(refresh,3000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
</script></body></html>"""


def _find_apk():
    """iDrop.apk next to idrop.py - or, in the packaged iDrop.exe / iDrop.app, next to the program itself."""
    places = [os.path.dirname(os.path.abspath(__file__))]
    if getattr(sys, "frozen", False):
        places.insert(0, os.path.dirname(os.path.abspath(sys.executable)))
    for d in places:
        if os.path.isfile(os.path.join(d, "iDrop.apk")):
            return os.path.join(d, "iDrop.apk")
    return os.path.join(places[0], "iDrop.apk")


APK_PATH = _find_apk()
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
ICONS = {"/favicon.ico": "favicon.png", "/favicon.png": "favicon.png",
         "/icon-192.png": "icon-192.png", "/icon-512.png": "icon-512.png"}


def qr_svg(text, label):
    """The QR code as a small inline SVG: always black on white so phones can scan it in dark mode too."""
    import qr
    m = qr.encode(text)
    n = len(m) + 8                                         # 4-module white border all round
    dots = "".join(f"M{x + 4} {y + 4}h1v1h-1z" for y, row in enumerate(m) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges" role="img" '
            f'aria-label="QR code for {html.escape(label, quote=True)}"><rect width="{n}" height="{n}" fill="#fff"/>'
            f'<path d="{dots}" fill="#000"/></svg>')


def render_page(handler=None, url=None):
    """The phone page, filled in for the server that serves it (its name, link code, and QR code)."""
    handler = handler or Handler
    url = url or f"http://{lan_ip()}:8765/{urllib.parse.quote(handler.token)}"
    try:
        apk = fmt(os.path.getsize(APK_PATH))
    except OSError:
        apk = ""  # no APK next to idrop.py: the page hides the app card
    return (PAGE.replace("__NAME__", html.escape(handler.name or socket.gethostname(), quote=True)).replace("__APK__", apk)
            .replace("__K__", urllib.parse.quote(handler.token))
            .replace("__QR__", qr_svg(url, url)).replace("__URL__", html.escape(url))
            .replace("__SECURE__", html.escape(url) if url.startswith("https://") else ""))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR would let a second iDrop silently share the port; elsewhere it only
    # allows a quick restart after closing.
    allow_reuse_address = not WINDOWS
    ssl_ctx = None   # once HTTPS is ready, the same port answers both https:// and http://

    def finish_request(self, request, client_address):
        wrapped = None
        ctx = self.ssl_ctx
        if ctx is not None:
            try:
                request.settimeout(10)
                if request.recv(1, socket.MSG_PEEK) == b"\x16":   # a TLS handshake: this visitor uses https
                    request = wrapped = ctx.wrap_socket(request, server_side=True)
                request.settimeout(None)
            except (OSError, ssl.SSLError):
                if wrapped is not None:
                    wrapped.close()
                return                                           # e.g. a browser that refused the certificate
        try:
            self.RequestHandlerClass(request, client_address, self)
        finally:
            if wrapped is not None:
                wrapped.close()


_TLS_LOCK = threading.Lock()


def enable_https(server, computer_name=None):
    """Create/renew this computer's certificates and switch `server` to answer https as well as http.
    Returns the authority's certificate path, or None if HTTPS couldn't be set up (http keeps working)."""
    import tlscert
    try:
        with _TLS_LOCK:   # a quick change of network can ask for this twice at once
            crt, key, ca = tlscert.ensure(os.path.join(config_dir(), "tls"), computer_name or socket.gethostname())
            server.ssl_ctx = tlscert.server_context(crt, key)
        Handler.ca_path = ca
        return ca
    except (OSError, ValueError, ssl.SSLError) as e:
        print(f"  (HTTPS not available: {e})")
        return None


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def safe_name(raw):
    try:
        raw = (raw or "").encode("latin-1").decode("utf-8")  # undo Latin-1 decoding of raw UTF-8 header bytes
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    name = urllib.parse.unquote(raw or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f<>:\"|?*]", "_", name).strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = "_" + name   # names Windows reserves for devices
    return name[:200] or f"file-{int(time.time())}"


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    path, n = os.path.join(folder, name), 1
    while os.path.exists(path):
        path = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return path


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # Windows: don't flash a console window

# Windows toast via the built-in PowerShell - no extra modules. The message comes in through an
# environment variable, so nothing in it is ever run as code.
_WIN_TOAST = (
    "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
    "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
    "$x=$t.GetElementsByTagName('text');"
    "$x.Item(0).AppendChild($t.CreateTextNode('iDrop'))|Out-Null;"
    "$x.Item(1).AppendChild($t.CreateTextNode($env:IDROP_MSG))|Out-Null;"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
    "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
    ".Show([Windows.UI.Notifications.ToastNotification]::new($t))")


def _run_quietly(cmd, env=None):
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env=env, creationflags=_NO_WINDOW)
    except OSError:
        pass


def notify(msg, error=False):
    """Desktop notification on Linux, Windows 10/11 and macOS. Silently does nothing if unavailable."""
    if WINDOWS:
        _run_quietly(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_TOAST],
                     env=dict(os.environ, IDROP_MSG=msg))
    elif MACOS:
        _run_quietly(["osascript", "-e", 'display notification (system attribute "IDROP_MSG") with title "iDrop"'],
                     env=dict(os.environ, IDROP_MSG=msg))
    elif shutil.which("notify-send"):
        cmd = ["notify-send", "-a", "iDrop", "-i", "dialog-error" if error else "emblem-ok-symbolic"]
        if error:
            cmd += ["-u", "critical"]
        _run_quietly(cmd + ["iDrop", msg])


SOUND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds")
_last_sound = {}


def play_sound(name):
    """Play sounds/<name>.wav ("received", "sent", "error") without waiting. Returns False if this
    system has no way to play it (the caller can fall back to a plain beep)."""
    path = os.path.join(SOUND_DIR, name + ".wav")
    if not os.path.exists(path):
        return False
    now = time.time()
    if now - _last_sound.get(name, 0) < 0.7:   # a batch of 20 files gives one chime, not 20 at once
        return True
    _last_sound[name] = now
    if WINDOWS:
        try:
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            return True
        except (ImportError, RuntimeError):
            return False
    if MACOS:
        _run_quietly(["afplay", path])
        return True
    for player in (["pw-play"], ["paplay"], ["aplay", "-q"]):   # PipeWire, PulseAudio, plain ALSA
        if shutil.which(player[0]):
            _run_quietly(player + [path])
            return True
    return False


def open_path(path):
    """Open a file or folder with the system's default app."""
    if WINDOWS:
        try:
            os.startfile(path)  # noqa: S606 - opening the user's own file
        except OSError:
            pass
    else:
        _run_quietly(["open" if MACOS else "xdg-open", path])


def reveal_path(path):
    """Show a file in the file manager (selected, where the system supports that)."""
    if WINDOWS:
        _run_quietly(["explorer", "/select,", os.path.normpath(path)])
    elif MACOS:
        _run_quietly(["open", "-R", path])
    else:
        _run_quietly(["xdg-open", os.path.dirname(path)])


def config_dir():
    """Where settings live: %APPDATA%\\iDrop, ~/Library/Application Support/iDrop or ~/.config/idrop."""
    if WINDOWS:
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "iDrop")
    if MACOS:
        return os.path.expanduser("~/Library/Application Support/iDrop")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "idrop")


def emit(**ev):
    """Report a transfer event to the GUI (if any). Never lets a GUI problem break a transfer."""
    cb = Handler.on_event
    if cb:
        try:
            cb(ev)
        except Exception:
            pass


def why_failed(e):
    """(short, long) human reason for a failed transfer."""
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "Timed out", "the connection stalled (phone asleep or off Wi-Fi?)"
    if isinstance(e, (ConnectionError, BrokenPipeError)):
        return "Connection lost", "the other device disconnected"
    if isinstance(e, PermissionError):
        return "No permission", "the computer can't write to the save folder"
    if isinstance(e, OSError) and e.errno == 28:
        return "Disk full", "the computer's disk is full"
    return "Error", str(e)


TX_GRACE = 8  # seconds: browsers sometimes cancel and re-request a download; don't cry wolf


def _tx_ok(sid, ip):
    with _LOCK:
        item = _SHARED.get(sid)
        if not item:
            return
        item["downloads"] += 1
        item["last_ok"] = time.time()
        label, count = item.get("name") or "text", item["downloads"]
    print(f"  ok {label}  sent to {ip}")
    notify(f"Sent {label} to {ip}" if label != "text" else f"Your text was copied on {ip}")
    emit(type="tx_done", sid=sid, name=label, count=count, ip=ip)


def _tx_maybe_failed(sid, name, ip, failed_at, short, long):
    with _LOCK:
        item = _SHARED.get(sid)
        if not item or item.get("last_ok", 0) >= failed_at:
            return  # it was retried and finished, or no longer shared
    print(f"  x  {name}: download didn't finish ({long})")
    notify(f"Sending {name} didn't finish: {long}. Tap Download on the phone to try again.", error=True)
    emit(type="tx_fail", sid=sid, name=name, reason=short, ip=ip)


def fmt(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.2f} TB"


class Handler(BaseHTTPRequestHandler):
    server_version = "iDrop/1.0"
    token = ""
    outdir = ""
    name = socket.gethostname()   # shown to phones: "Send to <name>"
    nearby_policy = "decline"     # what to do when a nearby device asks to send: "prompt" (GUI), "accept", "decline"
    device_id = ""                # this computer's Nearby id
    ca_path = None                # this computer's iDrop certificate authority (for the page's install guide)
    beacon = None                 # the running nearby.Beacon, if Nearby is on
    on_event = None  # optional callback(dict) used by the GUI - see emit()
    timeout = 60     # seconds without data before a stalled transfer is called failed

    def _send_shared_file(self, sid, head_only=False):
        with _LOCK:
            item = dict(_SHARED[sid]) if sid in _SHARED and _SHARED[sid]["kind"] == "file" else None
        if not item:
            return self._send(404, "This item is no longer shared.")
        path = item["path"]
        try:
            f = open(path, "rb")
        except OSError:
            return self._send(410, "The file was moved or deleted on the computer.")
        with f:
            size = os.fstat(f.fileno()).st_size
            start, end, code = 0, size - 1, 200
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
            if m and (m[1] or m[2]):
                if m[1]:
                    start = int(m[1])
                    end = min(int(m[2]), size - 1) if m[2] else size - 1
                else:
                    start = max(0, size - int(m[2]))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
            ctype = mimetypes.guess_type(item["name"])[0] or "application/octet-stream"
            ascii_name = item["name"].encode("ascii", "replace").decode().replace('"', "_").replace("?", "_")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; "
                                                    f"filename*=UTF-8''{urllib.parse.quote(item['name'])}")
            self.send_header("Cache-Control", "no-store")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if head_only:
                return
            f.seek(start)
            remaining, sent, last, ip = end - start + 1, start, 0.0, self.client_address[0]
            emit(type="tx_start", sid=sid, name=item["name"], size=size, ip=ip)
            try:
                while remaining > 0:
                    chunk = f.read(min(CHUNK, remaining))
                    if not chunk:
                        raise ConnectionError("file shrank while sending")
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
                    sent += len(chunk)
                    if time.time() - last > 0.25:
                        last = time.time()
                        emit(type="tx_progress", sid=sid, done=sent, size=size)
                self.wfile.flush()
            except (OSError, ValueError) as e:
                short, long = why_failed(e)
                threading.Timer(TX_GRACE, _tx_maybe_failed,
                                (sid, item["name"], ip, time.time(), short, long)).start()
                return
        if end == size - 1:  # the piece that reaches the end of the file completes the download
            _tx_ok(sid, self.client_address[0])

    def _send_ca(self):
        try:
            with open(self.ca_path, "rb") as f:
                data = f.read()
        except (OSError, TypeError):
            return self._send(404, "HTTPS isn't set up on this computer.")
        self.send_response(200)
        self.send_header("Content-Type", "application/x-x509-ca-cert")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", 'attachment; filename="iDrop-certificate.crt"')
        self.end_headers()
        self.wfile.write(data)

    def _send_icon(self, name):
        try:
            with open(os.path.join(ICON_DIR, name), "rb") as f:
                data = f.read()
        except OSError:
            return self._send(404, "")
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    def _send_apk(self):
        try:
            with open(APK_PATH, "rb") as f:
                data = f.read()
        except OSError:
            return self._send(404, "The Android app isn't available on this computer.")
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", 'attachment; filename="iDrop.apk"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            return
        ip = self.client_address[0]
        print(f"  ok Android app downloaded by {ip}")
        emit(type="app_download", ip=ip)

    def log_message(self, *a):
        pass  # quiet; we print our own events

    def _authed(self):
        """Check the link code. Wrong codes count toward a per-device lockout (anti-guessing)."""
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        k = (q.get("k") or [""])[0] or self.headers.get("X-Token", "")
        if secrets.compare_digest(k.encode(), self.token.encode()):
            return True
        _record_failure(self.client_address[0])
        return False

    def _blocked(self):
        if _is_blocked(self.client_address[0]):
            self._send(429, "Too many wrong link codes from this device. Try again in 10 minutes.")
            return True
        return False

    def _send(self, code, body, ctype="text/plain; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ICONS or path.startswith("/apple-touch-icon"):
            return self._send_icon(ICONS.get(path, "apple-touch-icon.png"))  # just the logo; no code needed
        if path == "/idrop-certificate.crt":   # public by nature: lets people trust this computer's https
            return self._send_ca()
        if self._blocked():
            return
        if path.startswith("/ask/"):
            st = nearby.status(path[5:], self.client_address[0])
            return self._send(200 if st else 404, json.dumps(st or {"state": "unknown"}), "application/json")
        short = urllib.parse.unquote(path[1:])
        if path.count("/") == 1 and short and secrets.compare_digest(short.encode(), self.token.encode()):
            # short link form: http://ip:port/<token>
            return self._send(200, render_page(self, self._page_url()), "text/html; charset=utf-8")
        if not self._authed():
            return self._send(403, "Forbidden: open the full link shown in the iDrop window on the computer.")
        if path == "/":
            return self._send(200, render_page(self, self._page_url()), "text/html; charset=utf-8")
        if path == "/manifest.webmanifest":
            return self._send(200, json.dumps({
                "name": "iDrop", "short_name": "iDrop", "start_url": "/" + self.token, "scope": "/",
                "display": "standalone", "background_color": "#f2f2f7", "theme_color": "#0a84ff",
                "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                          {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]}),
                "application/manifest+json")
        if path == "/api/nearby":
            return self._nearby_status()
        if path == "/app/iDrop.apk":
            return self._send_apk()
        if path == "/api/shared":
            g = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("g") or [""])[0]
            items = [{k: v for k, v in i.items() if k not in ("path", "for")} for i in shared_items()
                     if not i.get("for") or i["for"] == g]   # files sent to a guest: only that guest sees them
            items.sort(key=lambda i: i["time"], reverse=True)
            return self._send(200, json.dumps(items), "application/json")
        if path.startswith("/dl/"):
            return self._send_shared_file(path[4:])
        if path.startswith("/text/"):  # plain-text fetch for scripts / curl
            with _LOCK:
                item = _SHARED.get(path[6:])
                text = item["text"] if item and item["kind"] == "text" else None
            if text is None:
                return self._send(404, "Not found")
            self._send(200, text)
            return _tx_ok(path[6:], self.client_address[0])
        self._send(404, "Not found")

    def do_HEAD(self):
        path = urllib.parse.urlparse(self.path).path
        if _is_blocked(self.client_address[0]):
            self.send_response(429)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self._authed() and path.startswith("/dl/"):
            return self._send_shared_file(path[4:], head_only=True)
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---------- guest pages (iPhones): the computer stands in for them on Nearby ----------
    def _page_url(self):
        """The link other devices should use: the address this page was opened with, unless that only
        works on this computer itself (localhost) - then the Wi-Fi address."""
        host = (self.headers.get("Host") or "").strip()
        name = host.rsplit(":", 1)[0].strip("[]") if host.count(":") <= 1 or host.startswith("[") else host
        if not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]{1,100}", host) or name in ("127.0.0.1", "localhost", "::1", ""):
            host = f"{lan_ip()}:{self.server.server_address[1]}"
        scheme = "https" if getattr(self.server, "ssl_ctx", None) is not None else "http"
        return f"{scheme}://{host}/{urllib.parse.quote(self.token)}"

    def _query(self, key):
        return (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get(key) or [""])[0]

    def _json_body(self, limit=64 * 1024):
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= limit:
                return None
            d = json.loads(self.rfile.read(n).decode("utf-8"))
            return d if isinstance(d, dict) else None
        except (ValueError, UnicodeDecodeError):
            return None

    def _nearby_status(self):
        """A guest page checks in (every ~2 s): it stays visible, and gets devices, requests and job status."""
        if self.beacon is None or self.nearby_policy == "decline":
            return self._send(200, json.dumps({"available": False}), "application/json")
        guest = nearby.guest_seen(self._query("g"), self._query("n"), self.client_address[0])
        if not guest:
            return self._send(400, '{"error": "bad guest"}', "application/json")
        _relay_cleanup()
        devices = [{"id": d["id"], "name": d["name"], "kind": d["kind"]} for d in self.beacon.devices()
                   if d["id"] != guest["beacon_id"]]
        with _LOCK:
            jobs = [{"job": k, "files": [{"name": f["name"], "size": f["size"]} for f in v["files"]],
                     "targets": [{"id": tid, "to": t["name"], "state": t["state"], "reason": t["reason"], "pct": t["pct"]}
                                 for tid, t in v["targets"].items()]}
                    for k, v in _JOBS.items() if v["gid"] == guest["id"] and v["state"] != "staging"]
        self._send(200, json.dumps({"available": True, "me": guest["name"], "devices": devices,
                                    "asks": nearby.pending_for(guest["id"]), "jobs": jobs}), "application/json")

    def _guest_answer(self):
        d = self._json_body()
        gid = self._query("g")
        if not d or not gid or nearby.target_of(str(d.get("ticket"))) != gid:
            return self._send(404, '{"error": "unknown request"}', "application/json")
        ok = nearby.answer(str(d["ticket"]), bool(d.get("accept")))
        self._send(200, json.dumps({"ok": ok}), "application/json")

    def _relay_upload(self):
        """A guest stages one file it wants to send to a nearby device."""
        gid, job = self._query("g"), self._query("job")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,40}", gid or "") or not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", job or ""):
            return self._send(400, "Bad request")
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BYTES:
            return self._send(411 if length < 0 else 413, "Content-Length required" if length < 0 else "File too large")
        with _LOCK:
            j = _JOBS.setdefault(job, {"gid": gid, "files": [], "state": "staging", "created": time.time()})
            if j["gid"] != gid or j["state"] != "staging" or len(j["files"]) >= 1000:
                return self._send(409, "This send has already started")
        name = safe_name(self.headers.get("X-Filename"))
        folder = relay_dir(gid, "out-" + job)
        path = unique_path(folder, name)
        try:
            with open(path, "wb") as f:
                left = length
                while left > 0:
                    chunk = self.rfile.read(min(CHUNK, left))
                    if not chunk:
                        raise ConnectionError("disconnected")
                    f.write(chunk)
                    left -= len(chunk)
        except (OSError, ConnectionError) as e:
            try:
                os.remove(path)
            except OSError:
                pass
            return self._send(500, f"The computer couldn't keep it: {why_failed(e)[1]}")
        with _LOCK:
            j["files"].append({"name": os.path.basename(path), "size": length, "path": path})
        self._send(200, '{"ok": true}', "application/json")

    def _relay_send(self):
        """The guest has staged its files: ask each device it picked and pass them on, all at the same time."""
        d = self._json_body()
        gid = self._query("g")
        guest = next((g for g in nearby.guests() if g["id"] == gid), None)
        to = d.get("to") if d else None
        ids = [to] if isinstance(to, str) else to if isinstance(to, list) else []
        ids = list(dict.fromkeys(str(i) for i in ids))[:MAX_TARGETS]   # unique, in order
        if not guest or not ids or self.beacon is None:
            return self._send(400, '{"error": "bad request"}', "application/json")
        with _LOCK:
            job = _JOBS.get(str(d.get("job")))
            ok = job and job["gid"] == gid and job["state"] == "staging" and job["files"]
            if ok:
                job.update(state="sending", targets={}, running=0)
        if not ok:
            return self._send(404, '{"error": "unknown send"}', "application/json")
        devices = {p["id"]: p for p in self.beacon.devices()}
        starts = []
        with _LOCK:
            for tid in ids:
                peer = devices.get(tid)
                job["targets"][tid] = {"name": peer["name"] if peer else "That device", "state": "asking" if peer else "failed",
                                       "reason": "" if peer else "That device isn't nearby any more.",
                                       "pct": [0] * len(job["files"])}
                if peer:
                    job["running"] += 1
                    starts.append((tid, peer))
        if not starts:
            shutil.rmtree(relay_dir(gid, "out-" + str(d["job"])), ignore_errors=True)
        for tid, peer in starts:
            threading.Thread(target=_run_relay_target, args=(str(d["job"]), tid, peer, guest), daemon=True).start()
        self._send(200, '{"ok": true}', "application/json")

    def _handle_ask(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= 256 * 1024:
            return self._send(400, '{"error": "bad request"}', "application/json")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send(400, '{"error": "bad request"}', "application/json")
        if self.nearby_policy not in ("prompt", "accept"):
            return self._send(403, '{"error": "not accepting"}', "application/json")
        to = data.get("to") if isinstance(data, dict) else None
        if to and to != self.device_id:   # for a guest (an iPhone page) this computer stands in for
            guest = nearby.guest_by_beacon_id(to)
            if not guest:
                return self._send(403, '{"error": "not here"}', "application/json")
            code, resp, ask = nearby.create_ask(self.client_address[0], data, target=guest["id"])
            if ask:
                resp["name"] = guest["name"]
            return self._send(code, json.dumps(resp), "application/json")
        code, resp, ask = nearby.create_ask(self.client_address[0], data)
        if ask:
            resp["name"] = self.name
            if self.nearby_policy == "accept":
                nearby.answer(ask["ticket"], True)
            else:
                emit(type="ask", **{k: ask[k] for k in ("ticket", "from", "names", "count", "total", "ip")})
                notify(f"{ask['from']} wants to send you {ask['count']} file{'s' if ask['count'] != 1 else ''}")
        self._send(code, json.dumps(resp), "application/json")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if self._blocked():
            return
        if path == "/ask":
            return self._handle_ask()
        ask = None
        if path == "/upload":   # a nearby device's one-time key (after the user accepted) also works
            key = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("k") or [""])[0]
            ask = nearby.use_key(key)
        if ask is None and not self._authed():
            return self._send(403, "Forbidden: bad or missing token")
        if ask is not None:
            try:
                return self._receive(ask)
            except BaseException:
                nearby.refund(ask["key"])
                raise
        if path.startswith("/api/seen/"):
            self._send(204, "")
            return _tx_ok(path[10:], self.client_address[0])
        if path == "/api/nearby/answer":
            return self._guest_answer()
        if path == "/api/relay/upload":
            return self._relay_upload()
        if path == "/api/relay/send":
            return self._relay_send()
        if path != "/upload":
            return self._send(404, "Not found")
        self._receive(None)

    def _receive(self, ask):
        """Save one uploaded file. `ask` is the accepted nearby request it belongs to, if any."""
        def refuse(code, msg):
            if ask:
                nearby.refund(ask["key"])
            return self._send(code, msg)
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0:
            return refuse(411, "Content-Length required")
        if length > MAX_BYTES:
            return refuse(413, "File too large")

        name = safe_name(self.headers.get("X-Filename") or self.headers.get("X-File-Name"))
        if "." not in name:
            ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/heic": ".heic", "video/quicktime": ".mov",
                   "video/mp4": ".mp4", "application/pdf": ".pdf", "text/plain": ".txt"}.get(
                (self.headers.get("Content-Type") or "").split(";")[0].strip())
            name += ext or ""
        ip, rid = self.client_address[0], secrets.token_hex(4)
        sender = ask["from"] if ask else None
        guest = ask.get("target") if ask else None
        outdir = relay_dir(guest, "inbox") if guest else self.outdir
        emit(type="rx_start", id=rid, name=name, size=length, ip=ip, sender=sender, relay=bool(guest))
        part = None
        try:
            os.makedirs(outdir, exist_ok=True)
            final = unique_path(outdir, name)
            part = final + ".part"
            remaining, t0, last = length, time.time(), 0.0
            with open(part, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK, remaining))
                    if not chunk:
                        raise ConnectionError("client disconnected")
                    f.write(chunk)
                    remaining -= len(chunk)
                    if time.time() - last > 0.25:
                        last = time.time()
                        emit(type="rx_progress", id=rid, done=length - remaining, size=length)
            os.replace(part, final)
        except Exception as e:
            if part and os.path.exists(part):
                os.remove(part)
            short, long = why_failed(e)
            print(f"  x  {name}: {long}")
            if not guest:
                notify(f"Couldn't receive {name}: {long}", error=True)
            emit(type="rx_fail", id=rid, name=name, reason=short, ip=ip, relay=bool(guest))
            if ask:
                nearby.refund(ask["key"])
            try:
                self._send(507 if short == "Disk full" else 500, f"The computer couldn't save it: {long}")
            except OSError:
                pass
            return

        dt = max(time.time() - t0, 0.001)
        saved = os.path.basename(final)
        print(f"  ok {saved}  ({fmt(length)}, {fmt(length / dt)}/s)  from {ip}")
        if guest:   # passed on to the guest's page: it gets a chime and a Download button there
            share_file(final, for_guest=guest, sender=sender)
            emit(type="rx_done", id=rid, path=final, size=length, ip=ip, sender=sender, relay=True)
            return self._send(200, json.dumps({"saved": saved, "bytes": length}), "application/json")
        notify(f"Received {saved} ({fmt(length)})" + (f" from {sender}" if sender else ""))
        emit(type="rx_done", id=rid, path=final, size=length, ip=ip, sender=sender)
        self._send(200, json.dumps({"saved": saved, "bytes": length}), "application/json")


def print_qr(url):
    import qr
    m = qr.encode(url)
    blank = [False] * (len(m) + 2)
    m = [blank] + [[False] + row + [False] for row in m] + [blank, blank]
    for y in range(0, len(m) - 1, 2):   # two rows per line with half-block characters
        print("  " + "".join("\u2588" if not (a or b) else "\u2580" if not a else "\u2584" if not b else " "
                             for a, b in zip(m[y], m[y + 1])))
    print()


def main():
    ap = argparse.ArgumentParser(description="Receive files from your phone over Wi-Fi.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--dir", default=os.path.expanduser("~/Downloads/iDrop"))
    ap.add_argument("--token", default=os.environ.get("IDROP_TOKEN"),
                    help="fixed access token (default: random each run; set one for the iOS Shortcut)")
    ap.add_argument("--share", nargs="+", metavar="FILE", default=[],
                    help="files to offer for download on the phone page")
    ap.add_argument("--text", help="a piece of text/link to offer on the phone page")
    ap.add_argument("--name", help="name phones see, e.g. \"Dad's laptop\" (default: this computer's name)")
    ap.add_argument("--nearby", action="store_true",
                    help="be visible to nearby iDrop devices and ACCEPT everything they send (no prompt in the terminal)")
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True, errors="replace")  # show lines at once; never crash on odd characters

    for p in a.share:
        try:
            share_file(p)
        except FileNotFoundError:
            sys.exit(f"Not a file: {p}")
    if a.text:
        share_text(a.text)

    os.makedirs(a.dir, exist_ok=True)
    Handler.token = a.token or secrets.token_urlsafe(9)
    Handler.outdir = os.path.abspath(a.dir)
    if a.name:
        Handler.name = a.name.strip()

    ip = lan_ip()
    srv = Server(("0.0.0.0", a.port), Handler)
    scheme = "https" if enable_https(srv) else "http"
    url = f"{scheme}://{ip}:{a.port}/{Handler.token}"
    if a.nearby:
        Handler.nearby_policy = "accept"
        Handler.device_id = secrets.token_hex(8)
        Handler.beacon = nearby.Beacon(Handler.device_id,
                                       lambda: {"name": Handler.name, "kind": "computer", "port": a.port}).start()

    print(f"\n  iDrop is ready - sharing as \"{Handler.name}\"")
    print(f"  Saving to : {Handler.outdir}")
    print(f"  Open on your phone (same Wi-Fi):\n\n     {url}\n")
    print(f"  Shortcut upload URL: http://{ip}:{a.port}/upload?k={Handler.token}\n")
    for i in shared_items():
        print(f"  Sharing: {i.get('name') or repr(i['text'][:40])}")
    if shared_items():
        print()
    print_qr(url)
    print("  Waiting for files... (Ctrl+C to stop)\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")
        sys.exit(0)


if __name__ == "__main__":
    main()
