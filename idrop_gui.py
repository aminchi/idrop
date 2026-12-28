#!/usr/bin/env python3
"""iDrop - simple window for swapping files between phones and this computer over Wi-Fi.

Runs on Linux, Windows and macOS with plain Python 3 (Tk is included with the python.org installers)."""
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import socket
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import idrop  # noqa: E402
import nearby  # noqa: E402
import qr     # noqa: E402
import winfirewall  # noqa: E402

CONF_DIR = idrop.config_dir()
CONF = os.path.join(CONF_DIR, "config.json")

# Two colour sets. Within one set, a value may only repeat for keys that also repeat in the other set
# (hover/sel, link/busy) - apply_theme() swaps colours by value.
DARK = dict(bg="#1c1c1e", card="#2c2c2e", fg="#f2f2f7", mut="#98989f", acc="#0a84ff", acc2="#409cff",
            ok="#30d158", bad="#ff453a", hover="#3a3a3c", sel="#3a3a3c", link="#64d2ff", busy="#64d2ff")
LIGHT = dict(bg="#f2f2f7", card="#ffffff", fg="#111111", mut="#6b6b70", acc="#0a84ff", acc2="#409cff",
             ok="#248a3d", bad="#d70015", hover="#e5e5ea", sel="#e5e5ea", link="#0060df", busy="#0060df")
C = dict(DARK)  # current colours; every widget reads from here
FONT, MONO = "TkDefaultFont", "TkFixedFont"   # replaced by the system's real font families at start-up
COLOR_OPTS = ("bg", "fg", "readonlybackground", "insertbackground", "activebackground", "activeforeground",
              "selectbackground", "highlightbackground", "disabledforeground")


def _ask(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip().lower()
    except (OSError, subprocess.SubprocessError):
        return ""


def desktop_is_dark():
    """Follow the system's light/dark setting the first time iDrop opens."""
    if idrop.WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False
    if idrop.MACOS:
        return _ask(["defaults", "read", "-g", "AppleInterfaceStyle"]) == "dark"
    for cmd in (["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],   # GNOME, Ubuntu
                ["xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName"],           # Xfce (Kali)
                ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"]):     # Cinnamon, MATE, ...
        out = _ask(cmd)
        if out and out not in ("'default'", "''"):
            return "dark" in out
    return False


def easy_token():
    """4 lowercase letters, no look-alikes (i, l, o) - easy to type. Guessing is blocked by the server."""
    return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz") for _ in range(4))


def load_conf():
    c = {"port": 8765, "dir": os.path.join(os.path.expanduser("~"), "Downloads", "iDrop"), "token": easy_token(),
         "name": socket.gethostname(), "device_id": secrets.token_hex(8), "nearby": True}
    try:
        with open(CONF) as f:
            c.update(json.load(f))
    except (OSError, ValueError):
        pass
    save_conf(c)
    return c


def save_conf(c):
    os.makedirs(CONF_DIR, exist_ok=True)
    with open(CONF, "w") as f:
        json.dump(c, f, indent=2)
    os.chmod(CONF, 0o600)


class App:
    def __init__(self, root):
        self.root, self.conf = root, load_conf()
        if self.conf.get("theme") not in ("dark", "light"):
            self.conf["theme"] = "dark" if desktop_is_dark() else "light"
            save_conf(self.conf)
        C.update(DARK if self.conf["theme"] == "dark" else LIGHT)
        self.srv = None
        self.beacon = None
        self.jobs = 0
        self.events = queue.Queue()
        self.paths = {}   # activity row id -> received file path
        self.kind = {}    # activity row id -> "rx" (received) or "tx" (sent)
        self._flash_job = None

        global FONT, MONO
        FONT = tkfont.nametofont("TkDefaultFont").actual("family")
        MONO = tkfont.nametofont("TkFixedFont").actual("family")
        self.k = max(1.0, root.winfo_fpixels("1i") / 96)   # screen scaling (e.g. 1.5 at 150% on Windows)
        idrop.Handler.name = self.conf.get("name") or socket.gethostname()

        root.title("iDrop")
        root.configure(bg=C["bg"])
        height = min(self.px(1080), root.winfo_screenheight() - self.px(90))   # shrink only on short screens
        root.geometry(f"{self.px(470)}x{height}")
        root.minsize(self.px(420), min(self.px(600), height))
        self.compact = root.winfo_screenheight() < self.px(900)   # e.g. 1366x768 laptops: tighter layout
        self.qrsize = self.px(120 if self.compact else 180)
        g = self.gap
        icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "idrop.png")
        if os.path.exists(icon):
            root.iconphoto(True, tk.PhotoImage(file=icon))

        self.style_widgets()

        px = dict(padx=18)

        # Header + status
        top = tk.Frame(root, bg=C["bg"])
        top.pack(fill="x", pady=(g(16), 0), **px)
        tk.Label(top, text="iDrop", bg=C["bg"], fg=C["fg"], font=(FONT, 22, "bold")).pack(side="left")
        self.theme_btn = ttk.Button(top, style="Theme.TButton", command=self.toggle_theme, cursor="hand2")
        self.theme_btn.pack(side="right")
        self.paint_theme_btn()
        srow = tk.Frame(root, bg=C["bg"])
        srow.pack(fill="x", **px)
        self.dot = tk.Label(srow, text="●", bg=C["bg"], fg=C["mut"], font=(FONT, 12))
        self.dot.pack(side="left")
        self.status = tk.Label(srow, text="Starting...", bg=C["bg"], fg=C["mut"], font=(FONT, 10), anchor="w",
                               justify="left", width=1, wraplength=self.px(390))  # width=1: long messages wrap, never widen the window
        self.status.pack(side="left", padx=6, fill="x", expand=True)

        # Windows only: shown while Windows Firewall keeps other devices out
        self.fw_row = tk.Frame(root, bg=C["card"])
        self.fw_btn = ttk.Button(self.fw_row, text="Fix", style="Big.TButton", width=5, command=self.fix_firewall)
        self.fw_btn.pack(side="right", padx=(8, 12), pady=10)
        self.fw_text = tk.Label(self.fw_row, text="", bg=C["card"], fg=C["fg"], font=(FONT, 10), anchor="w",
                                justify="left", width=1, wraplength=self.px(300))
        self.fw_text.pack(side="left", padx=(12, 0), pady=10, fill="x", expand=True)
        self.fw_state, self.fw_busy, self._fw_job, self.srow = None, False, None, srow

        # Step 1: connect
        card = tk.Frame(root, bg=C["card"])
        card.pack(fill="x", pady=g(14), **px)
        tk.Label(card, text="Scan this with your phone's camera", bg=C["card"], fg=C["fg"],
                 font=(FONT, 12, "bold")).pack(pady=(g(14), 2))
        self.seen_as = tk.Label(card, text="", bg=C["card"], fg=C["mut"], font=(FONT, 9))
        self.seen_as.pack()
        self.qr = tk.Canvas(card, width=self.qrsize, height=self.qrsize, bg="white", highlightthickness=0)
        self.qr.pack(pady=(g(10), g(8)))
        tk.Label(card, text="On a laptop, open this link in a browser:", bg=C["card"], fg=C["fg"],
                 font=(FONT, 10, "bold")).pack()
        self.link = tk.StringVar()
        ent = tk.Entry(card, textvariable=self.link, state="readonly", readonlybackground=C["bg"], fg=C["link"],
                       relief="flat", font=(MONO, 11, "bold"), justify="center", highlightthickness=0)
        ent.pack(fill="x", padx=14, pady=(g(6), g(6)), ipady=g(8))
        ent.bind("<FocusIn>", lambda e: ent.select_range(0, "end"))
        ttk.Button(card, text="Copy link",
                   command=lambda: self.copy(self.page_url(), "Link copied - paste it on the other laptop")
                   ).pack(pady=(0, g(14)))

        # Step 2: send
        ttk.Button(root, text="Send files to phone...", style="Big.TButton",
                   command=self.share_files).pack(fill="x", **px)
        ttk.Button(root, text="Send text or a link...", command=self.share_text_dialog).pack(fill="x", pady=(8, 0), **px)

        # Nearby: other iDrop phones and computers on this Wi-Fi - click one to send it files directly
        nb = tk.Frame(root, bg=C["bg"])
        nb.pack(fill="x", pady=(self.gap(14), 0), **px)
        self.nb_title = tk.Label(nb, text="Nearby", bg=C["bg"], fg=C["fg"], font=(FONT, 12, "bold"))
        self.nb_title.pack(side="left")
        tk.Label(nb, text="  tick one or more, or press Send", bg=C["bg"], fg=C["mut"], font=(FONT, 9)).pack(side="left")
        self.nb_all = ttk.Button(nb, text="Select all", style="Link.TButton", command=self.toggle_all_peers)
        self.nb_all.pack(side="right")
        # every device found, in a list that scrolls when there are many
        self.peer_wrap = tk.Frame(root, bg=C["bg"])
        self.peer_wrap.pack(fill="x", pady=(4, 0), **px)
        self.peer_canvas = tk.Canvas(self.peer_wrap, bg=C["bg"], highlightthickness=0, height=1)
        self.peer_canvas.pack(side="left", fill="x", expand=True)
        self.peer_scroll = ttk.Scrollbar(self.peer_wrap, orient="vertical", command=self.peer_canvas.yview)
        self.peer_canvas.configure(yscrollcommand=self.peer_scroll.set)
        self.peer_box = tk.Frame(self.peer_canvas, bg=C["bg"])
        self.peer_win = self.peer_canvas.create_window(0, 0, window=self.peer_box, anchor="nw")
        self.peer_canvas.bind("<Configure>", lambda e: self.peer_canvas.itemconfigure(self.peer_win, width=e.width))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.peer_canvas.bind_all(seq, self._wheel, add="+")
        self.send_sel = ttk.Button(root, text="Send to selected", command=self.send_to_selected)
        self.selected, self.peer_vars, self.devices = set(), {}, []
        self.show_peers([])

        # Activity
        head = tk.Frame(root, bg=C["bg"])
        head.pack(fill="x", pady=(g(16), 4), **px)
        tk.Label(head, text="Activity", bg=C["bg"], fg=C["fg"], font=(FONT, 12, "bold")).pack(side="left")
        ttk.Button(head, text="Clear", style="Link.TButton", command=self.clear).pack(side="right")

        box = tk.Frame(root, bg=C["card"])
        box.pack(fill="both", expand=True, **px)
        self.tree = ttk.Treeview(box, columns=("size", "status"), show="tree", selectmode="browse")
        self.tree.column("#0", width=self.px(200), stretch=True)
        self.tree.column("size", width=self.px(66), anchor="e", stretch=False)
        self.tree.column("status", width=self.px(150), anchor="e", stretch=False)
        self.tree.tag_configure("wait", foreground=C["mut"])
        self.tree.tag_configure("busy", foreground=C["busy"])
        self.tree.tag_configure("ok", foreground=C["ok"])
        self.tree.tag_configure("bad", foreground=C["bad"])
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.activate())
        self.tree.bind("<Return>", lambda e: self.activate())
        for click in (("<Button-2>", "<Control-Button-1>") if idrop.MACOS else ("<Button-3>",)):
            self.tree.bind(click, self.context_menu)   # right-click (on a Mac: two-finger or Control-click)
        self.empty = tk.Label(box, text="Files you send or receive will show up here.",
                              bg=C["card"], fg=C["mut"], font=(FONT, 10))
        self.empty.place(relx=0.5, rely=0.45, anchor="center")

        # Footer
        foot = tk.Frame(root, bg=C["bg"])
        foot.pack(side="bottom", fill="x", pady=(10, 14), before=head, **px)   # always visible; the list shrinks instead
        ttk.Button(foot, text="Open received files", command=self.open_folder).pack(side="left")
        ttk.Button(foot, text="Settings", command=self.settings).pack(side="right")

        idrop.Handler.on_event = self.events.put  # server threads -> queue -> Tk thread
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.after(200, self.poll)
        self.root.after(3000, self.watch_network)
        self.start()

    # ---------- theme ----------
    def style_widgets(self):
        st = ttk.Style()
        if st.theme_use() != "clam":
            st.theme_use("clam")
        st.configure("TButton", background=C["card"], foreground=C["fg"], borderwidth=0, padding=(12, 8), font=(FONT, 10))
        st.map("TButton", background=[("active", C["hover"])])
        st.configure("Big.TButton", background=C["acc"], foreground="white", font=(FONT, 12, "bold"), padding=(12, 12))
        st.map("Big.TButton", background=[("active", C["acc2"])])
        st.configure("Link.TButton", background=C["bg"], foreground=C["mut"], padding=(4, 2), font=(FONT, 9, "underline"))
        st.map("Link.TButton", background=[("active", C["bg"])], foreground=[("active", C["fg"])])
        st.configure("CardLink.TButton", background=C["card"], foreground=C["mut"], padding=(4, 2), font=(FONT, 9, "underline"))
        st.map("CardLink.TButton", background=[("active", C["card"])], foreground=[("active", C["fg"])])
        st.configure("Treeview", background=C["card"], fieldbackground=C["card"], foreground=C["fg"], borderwidth=0,
                     rowheight=self.px(30), font=(FONT, 10))
        st.configure("Treeview.Heading", background=C["bg"], foreground=C["mut"], borderwidth=0, font=(FONT, 9))
        st.map("Treeview", background=[("selected", C["hover"])])

        st.configure("TCheckbutton", background=C["bg"], foreground=C["fg"], font=(FONT, 10))
        st.map("TCheckbutton", background=[("active", C["bg"])], indicatorcolor=[("selected", C["acc"]), ("!selected", C["card"])])
        st.configure("Card.TCheckbutton", background=C["card"], foreground=C["fg"], font=(FONT, 10))
        st.map("Card.TCheckbutton", background=[("active", C["card"])],
               indicatorcolor=[("selected", C["acc"]), ("!selected", C["bg"])])
        st.configure("Small.TButton", background=C["bg"], foreground=C["fg"], borderwidth=0, padding=(10, 3), font=(FONT, 9))
        st.map("Small.TButton", background=[("active", C["hover"])])
        st.configure("Theme.TButton", background=C["card"], foreground=C["fg"], borderwidth=0, padding=(10, 5),
                     font=(FONT, 10))
        st.map("Theme.TButton", background=[("active", C["hover"])])

    def toggle_theme(self):
        new = "light" if self.conf["theme"] == "dark" else "dark"
        old_palette = dict(C)
        C.update(LIGHT if new == "light" else DARK)
        self.conf["theme"] = new
        save_conf(self.conf)
        swap = {v.lower(): C[k] for k, v in old_palette.items()}

        def walk(w):  # recolour every classic Tk widget, including open dialogs
            for opt in COLOR_OPTS:
                try:
                    v = str(w.cget(opt)).lower()
                except tk.TclError:
                    continue
                if v in swap:
                    w.configure(**{opt: swap[v]})
            for child in w.winfo_children():
                walk(child)
        walk(self.root)
        self.style_widgets()              # ttk buttons and the activity list
        for tag in ("wait", "busy", "ok", "bad"):
            self.tree.tag_configure(tag, foreground=C[{"wait": "mut"}.get(tag, tag)])
        self.paint_theme_btn()

    def paint_theme_btn(self):
        dark = self.conf["theme"] == "dark"
        self.theme_btn.config(text="☀  Light" if dark else "☾  Dark")

    # ---------- helpers ----------
    def base(self, scheme=None):
        if scheme is None:
            scheme = "https" if self.srv is not None and self.srv.ssl_ctx is not None else "http"
        return f"{scheme}://{idrop.lan_ip()}:{self.conf['port']}"

    def page_url(self):
        return f"{self.base()}/{self.conf['token']}"

    def upload_url(self):
        return f"{self.base('http')}/upload?k={self.conf['token']}"   # iOS Shortcuts and curl: plain http is simplest

    def draw_qr(self, data):
        self.qr.delete("all")
        try:
            m = qr.encode(data)
        except ValueError:
            self.qr.create_text(self.qrsize // 2, self.qrsize // 2, text="Link too long\nfor a QR code", justify="center")
            return
        quiet = [False] * (len(m) + 4)                       # 2-module white border all round
        m = [quiet, quiet] + [[False, False] + row + [False, False] for row in m] + [quiet, quiet]
        cell = self.qrsize / len(m)
        for y, line in enumerate(m):
            for x, on in enumerate(line):
                if on:
                    self.qr.create_rectangle(x * cell, y * cell, (x + 1) * cell, (y + 1) * cell, fill="black", width=0)

    def sound(self, name):
        """Play an iDrop sound if sounds are on; failures fall back to the system beep."""
        if not self.conf.get("sounds", True):
            return
        if not idrop.play_sound(name) and name == "error":
            self.root.bell()

    def px(self, n):
        return int(round(n * self.k))

    def gap(self, n):
        """Spacing in pixels: halved in the compact layout for short screens."""
        return self.px(n / 2 if self.compact else n)

    def open_folder(self):
        os.makedirs(self.conf["dir"], exist_ok=True)
        idrop.open_path(self.conf["dir"])

    def copy(self, text, msg):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.flash(msg)

    def flash(self, msg, ok=True):
        """Show a result in the status line: green for success (3 s), red for failure (10 s)."""
        if self._flash_job:
            self.root.after_cancel(self._flash_job)
        self.dot.config(fg=C["ok"] if ok else C["bad"])
        self.status.config(text=msg, fg=C["ok"] if ok else C["bad"])
        if not ok:
            self.sound("error")
        self._flash_job = self.root.after(3000 if ok else 10000, self.set_status)

    def set_status(self):
        if self.srv and self.fw_state in ("blocked", "public"):
            self.dot.config(fg=C["bad"])
            self.status.config(text="Other devices can't connect yet", fg=C["bad"])
        elif self.srv:
            self.dot.config(fg=C["ok"])
            self.status.config(text="Ready", fg=C["fg"])
        else:
            self.dot.config(fg=C["bad"])
            self.status.config(text="Not running - another iDrop window may be open. See Settings.", fg=C["bad"])

    def add_row(self, iid, kind, label, size, status, state):
        self.tree.insert("", 0, iid=iid, text=label, values=(size, status), tags=(state,))
        self.kind[iid] = kind
        self.empty.place_forget()

    def set_row(self, iid, status, state, label=None):
        if not self.tree.exists(iid):
            return
        self.tree.set(iid, "status", status)
        self.tree.item(iid, tags=(state,))
        if label:
            self.tree.item(iid, text=label)

    # ---------- server ----------
    def start(self):
        os.makedirs(self.conf["dir"], exist_ok=True)
        idrop.Handler.token = self.conf["token"]
        idrop.Handler.outdir = os.path.abspath(self.conf["dir"])
        idrop.Handler.nearby_policy = "prompt" if self.conf.get("nearby", True) else "decline"
        idrop.Handler.device_id = self.conf["device_id"]
        try:
            self.srv = idrop.Server(("0.0.0.0", int(self.conf["port"])), idrop.Handler)
            threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        except OSError:
            self.srv = None
        if self.srv and self.conf.get("nearby", True):
            try:
                self.beacon = nearby.Beacon(
                    self.conf["device_id"],
                    lambda: {"name": idrop.Handler.name, "kind": "computer", "port": int(self.conf["port"])},
                    on_change=lambda devs: self.events.put({"type": "peers", "devices": devs})).start()
            except OSError:
                self.beacon = None   # e.g. the network blocks broadcasts: links still work
        idrop.Handler.beacon = self.beacon
        self.shown_ip = idrop.lan_ip()
        self.prepare_https()
        self.check_firewall()
        self.show_peers([])
        self.draw_qr(self.page_url())
        self.link.set(self.page_url())
        self.seen_as.config(text=f"Same Wi-Fi needed \u00b7 phones see this computer as \u201c{idrop.Handler.name}\u201d")
        self.set_status()

    def prepare_https(self):
        """Make (first run, ~1 s) or check the certificates in the background; a "tls" event says when it's done."""
        srv = self.srv
        if srv is not None:
            threading.Thread(target=lambda: self.events.put({"type": "tls", "ok": bool(idrop.enable_https(srv)),
                                                             "srv": srv}), daemon=True).start()

    def watch_network(self):
        """The computer joined another Wi-Fi (or got a new address): show a QR code and link that work there."""
        ip = idrop.lan_ip()
        if ip != self.shown_ip:
            self.shown_ip = ip
            self.draw_qr(self.page_url())
            self.link.set(self.page_url())
            self.prepare_https()   # the certificate has to name the new address
            self.check_firewall()  # another network can have other rules
        self.root.after(3000, self.watch_network)

    # ---------- Windows Firewall ----------
    def check_firewall(self):
        """Look in the background (it takes a second or two); a "firewall" event brings the answer."""
        if not idrop.WINDOWS or self.srv is None or self.fw_busy:
            return
        self.fw_busy = True
        port = int(self.conf["port"])
        threading.Thread(target=lambda: self.events.put({"type": "firewall", "port": port,
                                                         "state": winfirewall.check(port)}),
                         daemon=True).start()

    def show_firewall(self, state, port):
        self.fw_busy = False
        if self._fw_job:
            self.root.after_cancel(self._fw_job)
            self._fw_job = None
        if port != int(self.conf["port"]):   # changed in Settings meanwhile
            return self.check_firewall()
        self.fw_state = state
        if state in ("blocked", "public"):
            self.fw_text.config(text="Windows Firewall is blocking iDrop: phones can't connect and Nearby stays empty."
                                if state == "blocked" else
                                "Windows treats this Wi-Fi as a public network, so other devices can't reach iDrop.")
            self.fw_row.pack(fill="x", padx=18, pady=(self.gap(10), 0), after=self.srow)
            self._fw_job = self.root.after(10000, self.check_firewall)   # it may be fixed here or in Windows' own settings
        else:
            self.fw_row.pack_forget()
        self.set_status()

    def fix_firewall(self):
        self.fw_btn.state(["disabled"])
        port = int(self.conf["port"])
        threading.Thread(target=lambda: self.events.put({"type": "firewall_fix", "started": winfirewall.fix(port)}),
                         daemon=True).start()   # waits for the user's answer to Windows' question

    def stop(self):
        if self.beacon:
            self.beacon.stop()
            self.beacon = None
            idrop.Handler.beacon = None
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None

    def poll(self):
        while not self.events.empty():
            self.handle(self.events.get())
        self.root.after(150, self.poll)

    def handle(self, ev):
        t = ev["type"]
        if ev.get("relay"):
            return   # files passing through for an iPhone page: not this computer's own
        if t == "tls":
            if ev["ok"] and ev["srv"] is self.srv:   # now the QR code and link use https
                self.draw_qr(self.page_url())
                self.link.set(self.page_url())
            return
        if t == "firewall":
            return self.show_firewall(ev["state"], ev["port"])
        if t == "firewall_fix":
            self.fw_btn.state(["!disabled"])
            if not ev["started"]:
                self.flash("Nothing was changed. Press Fix and choose Yes when Windows asks.", ok=False)
            return
        if t == "peers":
            return self.show_peers(ev["devices"])
        if t == "ask":
            return self.ask_dialog(ev)
        if t == "peer_job":
            return self.peer_event(ev)
        pct = lambda: f"{int(ev['done'] * 100 / ev['size'])}%" if ev.get("size") else ""
        if t == "rx_start":
            who = f"  \u00b7 from {ev['sender']}" if ev.get("sender") else ""
            self.add_row("rx-" + ev["id"], "rx", "↓  " + ev["name"] + who, idrop.fmt(ev["size"]), "Receiving...", "busy")
        elif t == "rx_progress":
            self.set_row("rx-" + ev["id"], f"Receiving {pct()}", "busy")
        elif t == "rx_done":
            iid, name = "rx-" + ev["id"], os.path.basename(ev["path"])
            self.paths[iid] = ev["path"]
            who = f"  \u00b7 from {ev['sender']}" if ev.get("sender") else ""
            self.set_row(iid, "✓ Received " + time.strftime("%H:%M"), "ok", label="↓  " + name + who)
            self.flash(f"✓ Received {name}")
            self.sound("received")
        elif t == "rx_fail":
            self.set_row("rx-" + ev["id"], "✗ " + ev["reason"], "bad")
            self.flash(f"✗ Couldn't receive {ev['name']}: {ev['reason'].lower()}. Send it again from the phone.", ok=False)
        elif t == "tx_start":
            self.set_row(ev["sid"], "Sending...", "busy")
        elif t == "tx_progress":
            self.set_row(ev["sid"], f"Sending {pct()}", "busy")
        elif t == "tx_done":
            n = ev["count"]
            self.set_row(ev["sid"], "✓ Sent" + (f" {n}×" if n > 1 else "") + " " + time.strftime("%H:%M"), "ok")
            self.flash(f"✓ Phone got {ev['name']}" if ev["name"] != "text" else "✓ Your text was copied on the phone")
            self.sound("sent")
        elif t == "tx_fail":
            self.set_row(ev["sid"], "✗ " + ev["reason"], "bad")
            self.flash(f"✗ {ev['name']} didn't finish sending. Tap Download on the phone to try again.", ok=False)
        elif t == "app_download":
            self.flash(f"✓ {ev['ip']} downloaded the Android app")
        elif t == "blocked":
            self.flash(f"⚠ Blocked {ev['ip']} for 10 min after too many wrong link codes", ok=False)

    # ---------- nearby devices ----------
    def show_peers(self, devices):
        """Every nearby device: tick several and use "Send to selected", or press one device's Send."""
        self.devices = devices
        ids = {d["id"] for d in devices}
        self.selected &= ids                     # forget devices that left
        for w in self.peer_box.winfo_children():
            w.destroy()
        self.peer_vars = {}
        self.nb_title.config(text=f"Nearby ({len(devices)})" if devices else "Nearby")
        if not devices:
            if not self.conf.get("nearby", True):
                msg = "Off - turn on \u201cVisible to nearby devices\u201d in Settings."
            elif self.beacon:
                msg = "Looking for other iDrop phones and computers on this Wi-Fi..."
            else:
                msg = "Not available right now."
            tk.Label(self.peer_box, text=msg, bg=C["bg"], fg=C["mut"], font=(FONT, 9), anchor="w").pack(fill="x")
            self.nb_all.pack_forget()
        else:
            self.nb_all.pack(side="right")
            for d in devices:
                row = tk.Frame(self.peer_box, bg=C["card"])
                row.pack(fill="x", pady=(0, 4))
                v = tk.BooleanVar(value=d["id"] in self.selected)
                self.peer_vars[d["id"]] = v
                kind = "phone" if d["kind"] == "phone" else "computer"
                via = "  (via this computer)" if d.get("guest") else ""
                ttk.Checkbutton(row, text=f"{d['name']}  \u00b7  {kind}{via}", variable=v, style="Card.TCheckbutton",
                                command=lambda d=d, v=v: self._tick(d["id"], v.get())).pack(side="left", padx=8, pady=6)
                ttk.Button(row, text="Send...", style="Small.TButton",
                           command=lambda d=d: self.send_to_peer(d)).pack(side="right", padx=4, pady=3)
        self.peer_box.update_idletasks()
        rows = min(len(devices), 2 if self.compact else 3) or 1   # longer lists scroll (with a scrollbar)
        row_h = self.peer_box.winfo_children()[0].winfo_reqheight() + 4 if self.peer_box.winfo_children() else self.px(20)
        self.peer_canvas.config(height=rows * row_h, scrollregion=(0, 0, 0, self.peer_box.winfo_reqheight()))
        if len(devices) > rows:
            self.peer_scroll.pack(side="right", fill="y", padx=(4, 0))
        else:
            self.peer_scroll.pack_forget()
            self.peer_canvas.yview_moveto(0)
        self._paint_selection()

    def _tick(self, pid, on):
        (self.selected.add if on else self.selected.discard)(pid)
        self._paint_selection()

    def _paint_selection(self):
        n = len(self.selected)
        self.nb_all.config(text="Clear" if self.devices and n == len(self.devices) else "Select all")
        if n:
            self.send_sel.config(text=f"Send to {n} selected device{'s' if n != 1 else ''}...")
            self.send_sel.pack(fill="x", pady=(4, 0), padx=18, after=self.peer_wrap)
        else:
            self.send_sel.pack_forget()

    def toggle_all_peers(self):
        everyone = {d["id"] for d in self.devices}
        self.selected = set() if self.selected == everyone else everyone
        for pid, v in self.peer_vars.items():
            v.set(pid in self.selected)
        self._paint_selection()

    def _wheel(self, e):
        w = self.root.winfo_containing(e.x_root, e.y_root)
        while w is not None and w is not self.peer_canvas:
            w = w.master
        if w is self.peer_canvas and self.peer_box.winfo_reqheight() > self.peer_canvas.winfo_height():
            step = -1 if getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0 else 1
            self.peer_canvas.yview_scroll(step, "units")

    def send_to_selected(self):
        """Pick the files once; every ticked device gets its own Accept prompt, all at the same time."""
        peers = [d for d in self.devices if d["id"] in self.selected]
        if not peers:
            return
        names = ", ".join(d["name"] for d in peers)
        paths = filedialog.askopenfilenames(title=f"Pick files to send to {names}", initialdir=os.path.expanduser("~"))
        if not paths:
            return
        for d in peers:
            self.send_to_peer(d, paths=paths)
        if len(peers) > 1:
            self.flash(f"Asking {len(peers)} devices to accept...")

    def send_to_peer(self, peer, paths=None):
        if paths is None:
            paths = filedialog.askopenfilenames(title=f"Pick files to send to {peer['name']}",
                                                initialdir=os.path.expanduser("~"))
        if not paths:
            return
        self.jobs += 1
        job = f"job{self.jobs}"
        for i, p in enumerate(paths):
            self.add_row(f"{job}-{i}", "out", f"\u2197  {os.path.basename(p)}  \u00b7 to {peer['name']}",
                         idrop.fmt(os.path.getsize(p)), "Asking...", "wait")
        state = {"peer": peer, "count": len(paths)}
        self.flash(f"Asking {peer['name']} to accept...")
        threading.Thread(target=nearby.send_files, daemon=True, args=(
            peer, list(paths), idrop.Handler.name, self.conf["device_id"],
            lambda e: self.events.put(dict(e, type="peer_job", job=job, kind=e["type"], state=state)))).start()

    def peer_event(self, ev):
        job, k, st = ev["job"], ev["kind"], ev["state"]
        name, rows = st["peer"]["name"], [f"{job}-{i}" for i in range(st["count"])]
        if k == "waiting":
            for r in rows:
                self.set_row(r, f"Waiting for {name}", "wait")
            self.flash(f"Waiting for {name} to accept...")
        elif k == "accepted":
            for r in rows:
                self.set_row(r, "Accepted", "busy")
        elif k == "progress":
            pct = int(ev["done"] * 100 / ev["size"]) if ev["size"] else 100
            self.set_row(f"{job}-{ev['index']}", f"Sending {pct}%", "busy")
        elif k == "file_done":
            self.set_row(f"{job}-{ev['index']}", "\u2713 Sent " + time.strftime("%H:%M"), "ok")
        elif k == "finished":
            n = st["count"]
            self.flash(f"\u2713 Sent {n} file{'s' if n != 1 else ''} to {name}")
            self.sound("sent")
        elif k == "failed":
            short = "Declined" if "declined" in ev["reason"] else "Not sent"
            for r in rows:
                if self.tree.exists(r) and not self.tree.set(r, "status").startswith("\u2713"):
                    self.set_row(r, "\u2717 " + short, "bad")
            self.flash("\u2717 " + ev["reason"], ok=False)

    def ask_dialog(self, ev):
        """Someone nearby wants to send files: Accept / Decline (like AirDrop)."""
        w = tk.Toplevel(self.root, bg=C["bg"])
        w.title("iDrop - accept files?")
        w.transient(self.root)
        w.resizable(False, False)
        n = ev["count"]
        tk.Label(w, text=f"{ev['from']} wants to send you", bg=C["bg"], fg=C["fg"],
                 font=(FONT, 12, "bold")).pack(anchor="w", padx=18, pady=(16, 2))
        size = f" ({idrop.fmt(ev['total'])})" if ev.get("total") else ""
        tk.Label(w, text=f"{n} file{'s' if n != 1 else ''}{size}", bg=C["bg"], fg=C["fg"],
                 font=(FONT, 11)).pack(anchor="w", padx=18)
        names = ev["names"][:5] + ([f"... and {n - 5} more"] if n > 5 else [])
        tk.Label(w, text="\n".join("\u2022 " + x for x in names), bg=C["bg"], fg=C["mut"], font=(FONT, 10),
                 justify="left", wraplength=self.px(380)).pack(anchor="w", padx=18, pady=(8, 0))
        timer = tk.Label(w, text="", bg=C["bg"], fg=C["mut"], font=(FONT, 9))
        timer.pack(anchor="w", padx=18, pady=(10, 0))

        def done(accept):
            if not w.winfo_exists():
                return
            w.destroy()
            if nearby.answer(ev["ticket"], accept):
                self.flash(f"Accepted - receiving from {ev['from']}..." if accept else f"Declined {ev['from']}")
            elif accept:
                self.flash("Too late - the request expired. Ask them to send again.", ok=False)

        def tick(left=nearby.ASK_TIMEOUT):
            if not w.winfo_exists():
                return
            if left <= 0:
                return done(False)
            timer.config(text=f"Closes in {left} s")
            w.after(1000, tick, left - 1)

        b = tk.Frame(w, bg=C["bg"])
        b.pack(fill="x", padx=18, pady=16)
        ttk.Button(b, text="Accept", style="Big.TButton", command=lambda: done(True)).pack(side="right")
        ttk.Button(b, text="Decline", command=lambda: done(False)).pack(side="right", padx=8)
        w.protocol("WM_DELETE_WINDOW", lambda: done(False))
        w.bind("<Escape>", lambda e: done(False))
        w.lift()
        w.attributes("-topmost", True)
        w.after(1500, lambda: w.winfo_exists() and w.attributes("-topmost", False))
        self.sound("received")
        tick()

    # ---------- sending ----------
    def share_files(self):
        paths = filedialog.askopenfilenames(title="Pick files to send to your phone",
                                            initialdir=os.path.expanduser("~"))
        for p in paths:
            try:
                sid = idrop.share_file(p)
            except OSError as e:
                messagebox.showerror("iDrop", f"Couldn't send {os.path.basename(p)}:\n{e}")
                continue
            self.add_row(sid, "tx", "↑  " + os.path.basename(p), idrop.fmt(os.path.getsize(p)),
                         "Waiting for phone", "wait")
        if paths:
            self.flash("On your phone, open the iDrop page and tap Download")

    def share_text_dialog(self):
        w = tk.Toplevel(self.root, bg=C["bg"])
        w.title("Send text")
        w.transient(self.root)
        tk.Label(w, text="Type or paste text to send to your phone", bg=C["bg"], fg=C["fg"],
                 font=(FONT, 10)).pack(anchor="w", padx=16, pady=(14, 6))
        txt = tk.Text(w, width=46, height=7, bg=C["card"], fg=C["fg"], insertbackground=C["fg"], relief="flat",
                      wrap="word", font=(FONT, 10), padx=8, pady=8)
        txt.pack(padx=16)
        try:
            clip = self.root.clipboard_get()
            if clip.strip() and len(clip) < 5000:
                txt.insert("1.0", clip)
                txt.tag_add("sel", "1.0", "end-1c")  # typing replaces it
        except tk.TclError:
            pass
        txt.focus_set()

        def send():
            v = txt.get("1.0", "end").rstrip("\n")
            if v.strip():
                sid = idrop.share_text(v)
                first = v.strip().splitlines()[0]
                self.add_row(sid, "tx", "↑  " + (first[:30] + "..." if len(first) > 30 else first), "text",
                             "Waiting for phone", "wait")
                self.flash("On your phone, open the iDrop page and tap Copy")
            w.destroy()

        b = tk.Frame(w, bg=C["bg"])
        b.pack(fill="x", padx=16, pady=14)
        ttk.Button(b, text="Send", style="Big.TButton", command=send).pack(side="right")
        ttk.Button(b, text="Cancel", command=w.destroy).pack(side="right", padx=8)
        w.bind("<Control-Return>", lambda e: send())
        w.bind("<Escape>", lambda e: w.destroy())

    # ---------- activity list ----------
    def selected(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def activate(self):
        path = self.paths.get(self.selected())
        if path and os.path.exists(path):
            idrop.open_path(path)

    def context_menu(self, e):
        row = self.tree.identify_row(e.y)
        if not row:
            return
        self.tree.selection_set(row)
        m = tk.Menu(self.root, tearoff=0)
        path = self.paths.get(row)
        if path:
            m.add_command(label="Open", command=self.activate)
            m.add_command(label="Show in folder", command=lambda: idrop.reveal_path(path))
        if self.kind.get(row) == "tx":
            m.add_command(label="Stop sending", command=lambda: self.remove(row))
        m.add_command(label="Remove from list", command=lambda: self.remove(row))
        m.tk_popup(e.x_root, e.y_root)

    def remove(self, iid):
        idrop.unshare(iid)  # no-op for received rows
        if self.tree.exists(iid):
            self.tree.delete(iid)
        if not self.tree.get_children():
            self.empty.place(relx=0.5, rely=0.45, anchor="center")

    def clear(self):
        idrop.clear_shared()
        self.tree.delete(*self.tree.get_children())
        self.empty.place(relx=0.5, rely=0.45, anchor="center")

    # ---------- settings ----------
    def settings(self):
        w = tk.Toplevel(self.root, bg=C["bg"])
        w.title("iDrop settings")
        w.transient(self.root)
        w.resizable(False, False)

        def label(t, sub=None):
            tk.Label(w, text=t, bg=C["bg"], fg=C["fg"], font=(FONT, 10, "bold")).pack(anchor="w", padx=16, pady=(14, 0))
            if sub:
                tk.Label(w, text=sub, bg=C["bg"], fg=C["mut"], font=(FONT, 9), justify="left").pack(anchor="w", padx=16)

        label("Name others see", "Shown on phones, e.g. \u201cSend to Dad's laptop\u201d.")
        nv = tk.StringVar(value=self.conf.get("name") or socket.gethostname())
        tk.Entry(w, textvariable=nv, width=36, bg=C["card"], fg=C["fg"], insertbackground=C["fg"],
                 relief="flat").pack(anchor="w", padx=16, pady=(4, 0), ipady=5)

        label("Nearby devices")
        vv = tk.BooleanVar(value=self.conf.get("nearby", True))
        ttk.Checkbutton(w, text="Visible to nearby iDrop devices (you're always asked first)",
                        variable=vv).pack(anchor="w", padx=16, pady=(4, 0))

        label("Sounds")
        sv = tk.BooleanVar(value=self.conf.get("sounds", True))
        srow = tk.Frame(w, bg=C["bg"])
        srow.pack(fill="x", padx=16, pady=(4, 0))
        ttk.Checkbutton(srow, text="Play sounds when files arrive, are sent, or fail", variable=sv).pack(side="left")

        def test_sounds():
            for i, n in enumerate(("received", "sent", "error")):
                self.root.after(i * 1100, lambda n=n: idrop.play_sound(n) or (n == "error" and self.root.bell()))
        ttk.Button(srow, text="\u25b6 Test", command=test_sounds).pack(side="right")

        label("Save received files to")
        dv = tk.StringVar(value=self.conf["dir"])
        r = tk.Frame(w, bg=C["bg"])
        r.pack(fill="x", padx=16, pady=(4, 0))
        tk.Label(r, textvariable=dv, bg=C["card"], fg=C["fg"], anchor="w", width=34, padx=8, pady=6).pack(side="left")
        ttk.Button(r, text="Change...",
                   command=lambda: dv.set(filedialog.askdirectory(initialdir=dv.get(), parent=w) or dv.get())
                   ).pack(side="left", padx=6)

        label("New link", "Makes a new QR code. Old links and bookmarks\non your phone will stop working.")
        new_token = {"v": None}

        def regen():
            new_token["v"] = easy_token()
            regen_btn.config(text="New link will be made when you save")
        regen_btn = ttk.Button(w, text="Make a new link", command=regen)
        regen_btn.pack(anchor="w", padx=16, pady=(4, 0))

        # Advanced, hidden by default
        adv = tk.Frame(w, bg=C["bg"])
        pv = tk.StringVar(value=str(self.conf["port"]))

        def toggle_adv():
            if adv.winfo_ismapped():
                adv.pack_forget()
                adv_btn.config(text="Show advanced ▸")
            else:
                adv.pack(fill="x", padx=16, before=btns)
                adv_btn.config(text="Hide advanced ▾")
        adv_btn = ttk.Button(w, text="Show advanced ▸", style="Link.TButton", command=toggle_adv)
        adv_btn.pack(anchor="w", padx=12, pady=(14, 0))

        tk.Label(adv, text="Port", bg=C["bg"], fg=C["mut"], font=(FONT, 9)).pack(anchor="w", pady=(6, 0))
        tk.Entry(adv, textvariable=pv, width=8, bg=C["card"], fg=C["fg"], insertbackground=C["fg"], relief="flat").pack(anchor="w", ipady=4)
        tk.Label(adv, text="iOS Shortcut / curl upload address", bg=C["bg"], fg=C["mut"], font=(FONT, 9)).pack(anchor="w", pady=(10, 0))
        ttk.Button(adv, text="Copy upload address",
                   command=lambda: self.copy(self.upload_url(), "Upload address copied")).pack(anchor="w")

        def save():
            try:
                port = int(pv.get())
                assert 1024 <= port <= 65535
            except (ValueError, AssertionError):
                return messagebox.showerror("iDrop", "Port must be a number from 1024 to 65535.", parent=w)
            name = " ".join(nv.get().split())[:40] or socket.gethostname()
            self.conf.update(dir=os.path.expanduser(dv.get()), port=port, name=name, sounds=bool(sv.get()), nearby=bool(vv.get()))
            idrop.Handler.name = name
            if new_token["v"]:
                self.conf["token"] = new_token["v"]
            save_conf(self.conf)
            self.stop()
            self.start()
            w.destroy()
            self.flash("Settings saved")

        btns = tk.Frame(w, bg=C["bg"])
        btns.pack(fill="x", padx=16, pady=16)
        ttk.Button(btns, text="Save", style="Big.TButton", command=save).pack(side="right")
        ttk.Button(btns, text="Cancel", command=w.destroy).pack(side="right", padx=8)

    def quit(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    if idrop.WINDOWS:
        try:   # sharp text on high-resolution Windows screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()
