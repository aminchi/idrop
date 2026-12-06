"""iDrop Nearby: devices on the same Wi-Fi find each other and send files after the receiver accepts.

Protocol (shared with the Android app - see PROTOCOL.md):
  * Discovery: every device broadcasts a small JSON "beacon" on UDP port 8766 every 2 seconds
        {"app": "idrop", "v": 1, "id": "<device id>", "name": "Sam's Pixel", "kind": "phone", "port": 8765}
    and says {"app": "idrop", "v": 1, "id": ..., "bye": true} when it goes away.
  * Sending: POST /ask {"from": name, "fromId": id, "items": [{"name", "size"}...]} -> {"ticket": t}
             GET /ask/<t> -> {"state": "pending" | "accepted" | "declined" | "expired", "key": k (if accepted)}
             POST /upload?k=<key> for each file (body = file, X-Filename header), same as the web page uses.
    The key only works for that many files, for 30 minutes, and is only revealed to the device that asked.
  * Guests: a computer can stand in for browsers that can't do this themselves (iPhones). While a guest's page
    is open, the computer announces it as its own device ({"via": <computer id>}); asks name the device they're
    for with "to": <device id>.
"""
import re
import hashlib
import http.client
import json
import mimetypes
import os
import secrets
import socket
import threading
import time
import urllib.parse

BEACON_PORT = 8766
BEACON_EVERY = 2.0      # seconds between beacons
PEER_TIMEOUT = 7.0      # forget a device not heard from for this long
ASK_TIMEOUT = 60        # seconds the receiver has to answer
KEY_LIFETIME = 1800     # an accepted key works for 30 minutes
ASKS_PER_MINUTE = 6     # per sending device: stops prompt spam

_LOCK = threading.Lock()
_ASKS = {}              # ticket -> ask
_ASK_LOG = {}           # ip -> recent ask times
_GUESTS = {}            # guest id -> {"id", "beacon_id", "name", "ip", "seen"}
GUEST_TIMEOUT = 12      # a guest page that stops checking in is gone after this many seconds
MAX_GUESTS = 20


# ------------------------------------------------------------------ guests (browsers the computer stands in for)
def guest_seen(gid, name, ip):
    """A guest page checked in. Returns the guest, or None if the id is unusable."""
    if not isinstance(gid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,40}", gid):
        return None
    name = " ".join(str(name or "").split())[:40] or "iPhone"
    with _LOCK:
        _expire_guests()
        g = _GUESTS.get(gid)
        if g is None:
            if len(_GUESTS) >= MAX_GUESTS:
                return None
            # stable across reconnects, so other devices don't briefly list the iPhone twice
            g = _GUESTS[gid] = {"id": gid, "beacon_id": "g" + hashlib.sha256(gid.encode()).hexdigest()[:16]}
        g.update(name=name, ip=ip, seen=time.time())
        return dict(g)


def guests():
    with _LOCK:
        _expire_guests()
        return [dict(g) for g in _GUESTS.values()]


def guest_by_beacon_id(bid):
    with _LOCK:
        _expire_guests()
        for g in _GUESTS.values():
            if g["beacon_id"] == bid:
                return dict(g)
    return None


def _expire_guests():
    now = time.time()
    for gid in [k for k, g in _GUESTS.items() if now - g["seen"] > GUEST_TIMEOUT]:
        del _GUESTS[gid]


def pending_for(gid):
    """Asks waiting for this guest's answer (shown as a prompt on its page)."""
    with _LOCK:
        _expire(time.time())
        return [dict({k: a[k] for k in ("ticket", "from", "names", "count", "total")},
                     left=max(0, int(ASK_TIMEOUT - (time.time() - a["created"]))))
                for a in _ASKS.values() if a.get("target") == gid and a["state"] == "pending"]


def target_of(ticket):
    with _LOCK:
        a = _ASKS.get(ticket)
        return a.get("target") if a else None


# ------------------------------------------------------------------ receiving side: asks
def _expire(now):
    for t, a in list(_ASKS.items()):
        if a["state"] == "pending" and now - a["created"] > ASK_TIMEOUT:
            a["state"] = "expired"
        if now - a["created"] > KEY_LIFETIME + 120:
            del _ASKS[t]


def create_ask(ip, data, target=None):
    """Register a request to send (to this computer, or to guest `target`). Returns (status, response, ask)."""
    if not isinstance(data, dict):
        return 400, {"error": "bad request"}, None
    items = data.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 1000:
        return 400, {"error": "bad items"}, None
    names, total = [], 0
    for it in items:
        if not isinstance(it, dict):
            return 400, {"error": "bad items"}, None
        names.append(str(it.get("name") or "file")[:200])
        try:
            total += max(0, int(it.get("size", 0)))
        except (TypeError, ValueError):
            pass
    now = time.time()
    with _LOCK:
        _expire(now)
        recent = [t for t in _ASK_LOG.get(ip, []) if now - t < 60]
        if len(recent) >= ASKS_PER_MINUTE or any(
                a["ip"] == ip and a["state"] == "pending" for a in _ASKS.values()):
            return 429, {"error": "busy"}, None
        recent.append(now)
        _ASK_LOG[ip] = recent
        ticket = secrets.token_urlsafe(12)
        ask = {"ticket": ticket, "ip": ip, "from": " ".join(str(data.get("from") or "Someone").split())[:60],
               "fromId": str(data.get("fromId") or "")[:64], "names": names, "count": len(names),
               "total": total, "state": "pending", "created": now, "key": None, "left": 0, "target": target}
        _ASKS[ticket] = ask
        return 200, {"ticket": ticket}, dict(ask)


def answer(ticket, accept):
    """The user (or an automatic rule) said yes or no. Returns False if it was too late."""
    with _LOCK:
        _expire(time.time())
        a = _ASKS.get(ticket)
        if not a or a["state"] != "pending":
            return False
        a["state"] = "accepted" if accept else "declined"
        if accept:
            a["key"] = secrets.token_urlsafe(18)
            a["left"] = a["count"]
            a["accepted"] = time.time()
        return True


def status(ticket, ip):
    """What the sender sees when it polls. Only the device that asked can see the key."""
    with _LOCK:
        _expire(time.time())
        a = _ASKS.get(ticket)
        if not a or a["ip"] != ip:
            return None
        out = {"state": a["state"]}
        if a["state"] == "accepted":
            out["key"] = a["key"]
        return out


def use_key(key):
    """Spend one upload from an accepted ask. Returns a copy of the ask, or None if the key isn't valid."""
    if not key:
        return None
    with _LOCK:
        for a in _ASKS.values():
            if (a["state"] == "accepted" and a["left"] > 0 and secrets.compare_digest(a["key"], key)
                    and time.time() - a["accepted"] < KEY_LIFETIME):
                a["left"] -= 1
                return dict(a)
    return None


def refund(key):
    """An upload that used the key failed: let the sender retry it."""
    with _LOCK:
        for a in _ASKS.values():
            if a["state"] == "accepted" and a["key"] == key:
                a["left"] = min(a["count"], a["left"] + 1)


# ------------------------------------------------------------------ discovery
def _local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


class Beacon:
    """Announces this device and keeps the list of nearby iDrop devices up to date."""

    def __init__(self, device_id, info, on_change=None, port=BEACON_PORT, targets=None, to_port=None):
        self.id = device_id
        self.info = info                  # function -> {"name", "kind", "port"} or None when hidden
        self.on_change = on_change        # called with the device list whenever it changes
        self.port = port                  # where we listen
        self.to_port = to_port or port    # where others listen (only differs in tests)
        self.targets = targets            # None = broadcast on the local network (tests pass 127.0.0.1)
        self.peers = {}
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.rx = self.tx = None

    def start(self):
        self.rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):   # lets several iDrops on one computer all hear beacons
            try:
                self.rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        self.rx.bind(("", self.port))
        self.rx.settimeout(0.5)
        self.tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.tx.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._announce, daemon=True).start()
        return self

    def stop(self):
        if self._stop.is_set():
            return
        self._stop.set()
        self._send({"app": "idrop", "v": 1, "id": self.id, "bye": True})
        for s in (self.rx, self.tx):
            try:
                s.close()
            except (OSError, AttributeError):
                pass

    def devices(self):
        """Nearby devices, including the guests this computer stands in for (reached through itself)."""
        with self._lock:
            out = list(self.peers.values())
        info = self.info()
        if info:
            out += [{"id": g["beacon_id"], "name": g["name"], "kind": "phone", "port": int(info["port"]),
                     "ip": "127.0.0.1", "guest": g["id"], "seen": g["seen"]} for g in guests()]
        return sorted(out, key=lambda p: p["name"].lower())

    def _message(self):
        info = self.info()
        if not info:
            return None
        return {"app": "idrop", "v": 1, "id": self.id, "name": info["name"], "kind": info.get("kind", "computer"),
                "port": int(info["port"])}

    def _guest_messages(self):
        info = self.info()
        if not info:
            return []
        return [{"app": "idrop", "v": 1, "id": g["beacon_id"], "name": g["name"], "kind": "phone",
                 "port": int(info["port"]), "via": self.id} for g in guests()]

    def _targets(self):
        if self.targets:
            return self.targets
        out = ["255.255.255.255"]
        ip = _local_ip()
        if ip and ip.count(".") == 3:
            out.append(ip.rsplit(".", 1)[0] + ".255")   # most home networks are /24
        return out

    def _send(self, msg, to=None):
        if msg is None:
            return
        data = json.dumps(msg).encode()
        for host in ([to] if to else self._targets()):
            try:
                self.tx.sendto(data, (host, self.to_port))
            except OSError:
                pass

    def _announce(self):
        last_guests = None
        while not self._stop.is_set():
            self._send(self._message())
            for m in self._guest_messages():
                self._send(m)
            now_guests = sorted((g["beacon_id"], g["name"]) for g in guests())
            if now_guests != last_guests:
                if last_guests is not None:
                    self._changed()   # a guest page opened, closed or was renamed
                last_guests = now_guests
            self._forget_old()
            self._stop.wait(BEACON_EVERY)

    def _forget_old(self):
        now, changed = time.time(), False
        with self._lock:
            for pid, p in list(self.peers.items()):
                if now - p["seen"] > PEER_TIMEOUT:
                    del self.peers[pid]
                    changed = True
        if changed:
            self._changed()

    def _listen(self):
        while not self._stop.is_set():
            try:
                data, (ip, _) = self.rx.recvfrom(2048)
                msg = json.loads(data.decode("utf-8"))
            except socket.timeout:
                continue
            except (OSError, ValueError):
                if self._stop.is_set():
                    return
                continue
            if not isinstance(msg, dict) or msg.get("app") != "idrop" or msg.get("id") == self.id \
                    or msg.get("via") == self.id:   # our own guests, echoed back
                continue
            pid = str(msg.get("id"))[:64]
            if msg.get("bye"):
                with self._lock:
                    gone = self.peers.pop(pid, None)
                if gone:
                    self._changed()
                continue
            try:
                peer = {"id": pid, "name": " ".join(str(msg.get("name") or "iDrop").split())[:40],
                        "kind": "phone" if msg.get("kind") == "phone" else "computer",
                        "port": int(msg["port"]), "ip": ip, "seen": time.time()}
            except (KeyError, TypeError, ValueError):
                continue
            with self._lock:
                old = self.peers.get(pid)
                self.peers[pid] = peer
                new = old is None or (old["name"], old["port"], old["ip"]) != (peer["name"], peer["port"], peer["ip"])
            if new:
                if old is None:
                    self._send(self._message(), to=ip)   # answer straight away so it finds us quickly too
                    for m in self._guest_messages():
                        self._send(m, to=ip)
                self._changed()

    def _changed(self):
        if self.on_change:
            try:
                self.on_change(self.devices())
            except Exception:
                pass


# ------------------------------------------------------------------ sending side
class SendError(Exception):
    pass


def _request(peer, method, path, body=None, timeout=10):
    c = http.client.HTTPConnection(peer["ip"], peer["port"], timeout=timeout)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers)
        r = c.getresponse()
        data = r.read()
        try:
            return r.status, json.loads(data.decode() or "{}")
        except ValueError:
            return r.status, {}
    finally:
        c.close()


def send_files(peer, paths, my_name, my_id, on_event, cancelled=lambda: False):
    """Ask `peer` to accept `paths`, then upload them. Blocking: run it in a thread.
    on_event(dict) gets: waiting, accepted, progress(index, done, size), file_done(index, saved),
    finished, failed(reason)."""
    who = peer["name"]
    try:
        items = [{"name": os.path.basename(p), "size": os.path.getsize(p)} for p in paths]
        ask = {"from": my_name, "fromId": my_id, "items": items}
        if peer.get("id"):
            ask["to"] = peer["id"]   # needed when the device is a guest of a computer
        st, r = _request(peer, "POST", "/ask", ask)
        if st == 429:
            raise SendError(f"{who} is busy with another request. Try again in a moment.")
        if st == 403:
            raise SendError(f"{who} isn't accepting files right now.")
        if st != 200 or "ticket" not in r:
            raise SendError(f"{who} didn't understand the request (is its iDrop up to date?).")
        ticket = r["ticket"]
        on_event({"type": "waiting"})
        deadline = time.time() + ASK_TIMEOUT + 5
        while True:
            if cancelled():
                raise SendError("Cancelled.")
            time.sleep(0.8)
            st, r = _request(peer, "GET", "/ask/" + urllib.parse.quote(ticket))
            state = r.get("state")
            if state == "accepted":
                break
            if state == "declined":
                raise SendError(f"{who} declined.")
            if state == "expired" or time.time() > deadline or st != 200:
                raise SendError(f"{who} didn't answer.")
        key = r["key"]
        on_event({"type": "accepted"})
        for i, p in enumerate(paths):
            if cancelled():
                raise SendError("Cancelled.")
            saved = _upload(peer, key, p, lambda d, s, i=i: on_event({"type": "progress", "index": i, "done": d, "size": s}))
            on_event({"type": "file_done", "index": i, "saved": saved})
        on_event({"type": "finished"})
    except SendError as e:
        on_event({"type": "failed", "reason": str(e)})
    except socket.timeout:
        on_event({"type": "failed", "reason": f"{who} stopped responding."})
    except OSError:
        on_event({"type": "failed", "reason": f"Can't reach {who}. Is it still on the same Wi-Fi?"})


def _upload(peer, key, path, progress):
    size = os.path.getsize(path)
    name = os.path.basename(path)
    c = http.client.HTTPConnection(peer["ip"], peer["port"], timeout=60)
    try:
        c.putrequest("POST", "/upload?k=" + urllib.parse.quote(key))
        c.putheader("Content-Length", str(size))
        c.putheader("X-Filename", urllib.parse.quote(name))
        c.putheader("Content-Type", mimetypes.guess_type(name)[0] or "application/octet-stream")
        c.endheaders()
        done, last = 0, 0.0
        with open(path, "rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                c.send(chunk)
                done += len(chunk)
                if time.time() - last > 0.25:
                    last = time.time()
                    progress(done, size)
        progress(done, size)
        r = c.getresponse()
        body = r.read().decode("utf-8", "replace")
        if r.status != 200:
            raise SendError(f"{peer['name']} couldn't save {name}: {body[:120] or r.status}")
        try:
            return json.loads(body).get("saved", name)
        except ValueError:
            return name
    finally:
        c.close()
