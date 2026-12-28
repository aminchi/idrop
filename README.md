# iDrop

**Share photos, videos and files between phones and computers over your own Wi‑Fi, like AirDrop, but for everyone.**

[![Test and build](../../actions/workflows/build.yml/badge.svg)](../../actions/workflows/build.yml)

AirDrop only works between Apple devices. iDrop works between **Windows, Mac and Linux computers, Android phones, iPhones and iPads** on the same Wi‑Fi:

- No accounts or cloud.
- Files go straight from one device to the other, at full Wi‑Fi speed and in their original quality.
- The internet isn't used at all.

| Device | What you use |
|---|---|
| 💻 **Windows** | `iDrop.exe`. Download, double-click, done. |
| 💻 **Mac / Linux** | The iDrop app (needs Python 3, which most Macs and Linux systems have) |
| 🤖 **Android** | The **iDrop app** (`iDrop.apk`), or just the web page |
| 📱 **iPhone / iPad** | The **web page** in Safari. Add it to your Home Screen for an app icon. |
| 🌐 **Anything with a browser** | The web page |

---

## Contents

1. [What you can do](#what-you-can-do)
2. [Download](#download)
3. [Set up the computer](#set-up-the-computer)
4. [Connect a phone](#connect-a-phone)
5. [Sending and receiving](#sending-and-receiving)
6. [Nearby: AirDrop-style sharing between all devices](#nearby-airdrop-style-sharing-between-all-devices)
7. [Which networks does it work on?](#which-networks-does-it-work-on)
8. [The "not private" warning](#the-not-private-warning)
9. [The Android app](#the-android-app)
10. [iPhone and iPad](#iphone-and-ipad)
11. [Settings](#settings)
12. [Privacy and security](#privacy-and-security)
13. [Troubleshooting](#troubleshooting)
14. [Questions and answers](#questions-and-answers)
15. [For developers](#for-developers)

---

## What you can do

- 📲 **Phone → computer.** Scan a QR code, pick photos or files, done. On a laptop, drag files onto the page.
- 💻 **Computer → phone.** Send files, text or links. They appear on the phone with a **Download** or **Copy** button.
- 📡 **Nearby, like AirDrop.**
  - Phones and computers with iDrop find each other on the Wi‑Fi automatically. Tap a device, pick files, and the other device gets **Accept / Decline**.
  - Works phone ↔ phone, phone ↔ computer and computer ↔ computer, including iPhones.
- 👥 **Send to one device or several at once.** Tick several devices: each one is asked, and they all receive at the same time.
- ✅ **Always know what happened.** Live progress, then a clear ✓ or ✗ with the reason, and **Retry** for anything that failed.
- 🔔 **Gentle sounds and notifications** when something arrives, is sent, or fails. You can switch them off.
- 🌗 **Light and dark mode**, both in the computer app and on the phone.
- 🔒 **Encrypted and private.** The page opens over **https** with iDrop's own certificate. Pages need a link code, and Nearby always asks before receiving.

## Download

Go to the [**latest release**](../../releases/latest):

| File | For |
|---|---|
| **`iDrop.exe`** | Windows 10 / 11. A single file; no installing needed. |
| **`iDrop.apk`** | Android 10 or newer: the iDrop app |
| **Source code (zip)** | Mac and Linux (and Windows, if you prefer Python) |

> **Windows "protected your PC" warning:** iDrop.exe isn't signed with a paid certificate, so SmartScreen may warn the first time. Click **More info → Run anyway**. The code is all here to read, and GitHub builds the .exe from it automatically (see [For developers](#for-developers)).

## Set up the computer

The computer is the "home base": it shows a QR code for phones, receives files, and helps iPhones join Nearby.

### Windows

1. Download **`iDrop.exe`** and put it somewhere handy, e.g. your Desktop or Documents.
2. Double-click it.
3. Windows asks whether iDrop may use the network. Tick **Private networks** and click **Allow**. Without this, phones can't connect. Missed it? iDrop shows a warning with a **Fix** button.
4. Optional: right-click `iDrop.exe` → **Pin to Start** or **Pin to taskbar**.

To offer the Android app to people who visit your page, put **`iDrop.apk` in the same folder** as `iDrop.exe`.

<details><summary>Prefer running from source on Windows?</summary>

Install Python from [python.org](https://www.python.org/downloads/windows/), ticking **"Add python.exe to PATH"**. Then download the source zip, unzip it, and double-click **`install-windows.bat`**. It adds iDrop to the Start Menu and Desktop.
</details>

### macOS

1. Install Python 3 from [python.org](https://www.python.org/downloads/macos/) (it includes everything iDrop needs), or with Homebrew: `brew install python python-tk`.
2. Download the source zip and unzip it.
3. Open **Terminal** in that folder and run `bash install-mac.sh`. This creates **iDrop.app** in your Applications folder, so it shows up in Launchpad and Spotlight.
4. The first time, macOS may ask whether Python may accept incoming connections. Click **Allow**.

### Linux (Ubuntu, Debian, Mint, Kali, Fedora…)

1. **Download the source.** On the GitHub page, click the green **Code** button → **Download ZIP**.
2. **Unzip it.** Right-click the downloaded zip → **Extract Here**. You get a folder called `idrop-main`.
3. **Open a terminal in that folder.** Right-click inside the `idrop-main` folder → **Open in Terminal**. Or open a terminal and type:
   ```bash
   cd ~/Downloads/idrop-main
   ```
4. **Install Python's window toolkit (Tk).** Type your password when asked:
   ```bash
   sudo apt update
   sudo apt install python3 python3-tk
   ```
   On Fedora, use `sudo dnf install python3-tkinter` instead.
5. **Add iDrop to your application menu:**
   ```bash
   bash install.sh
   ```
   It prints *"iDrop added to your application menu"*.
6. **Open iDrop** from your application menu (search for "iDrop"). Or start it from the same terminal:
   ```bash
   python3 idrop_gui.py
   ```
7. **If phones can't connect** and your computer uses the `ufw` firewall, allow iDrop through it:
   ```bash
   sudo ufw allow 8765/tcp && sudo ufw allow 8766/udp
   ```

> **Tip:** keep the `idrop-main` folder where it is after installing. The menu entry starts iDrop from that folder, so if you move or delete it, run `bash install.sh` again from the new location.

<details><summary>Problems installing on Linux?</summary>

| What you see | What to do |
|---|---|
| `Permission denied` | Run `bash install.sh`, not `./install.sh`. Unzipping can drop the file's "allowed to run" setting. |
| `No such file or directory` | The terminal isn't in the iDrop folder. `cd` into the folder that contains `install.sh` (step 3). |
| `Please install Tk for Python` or `No module named 'tkinter'` | Do step 4, then try again. |
| `Unable to locate package python3-tk` | Run `sudo apt update` first. On Ubuntu, if it still fails: `sudo add-apt-repository universe`, then `sudo apt update` again. |
| iDrop doesn't appear in the menu | Log out and back in, or start it with `python3 idrop_gui.py`. |
| Something else | Run `python3 idrop_gui.py` in the terminal and [open an issue](../../issues) with everything it printed. |
</details>

## Connect a phone

1. Make sure the phone is on the **same Wi‑Fi** as the computer, not mobile data and not a guest network.
2. **Scan the QR code** in the iDrop window with the phone's camera, and open the link.
   - **No camera?** Type the short link shown under the QR code into the browser, e.g. `https://192.168.1.50:8765/abcd`.
   - **The first time, the browser warns that the connection "is not private".** That's expected. The connection *is* encrypted, but with iDrop's own certificate rather than a bought one. Tap **Show details → visit this website** (iPhone) or **Advanced → Proceed** (Android/Chrome) to continue. To remove the warning for good, see [The "not private" warning](#the-not-private-warning).
   - **Already on the page on one device?** It shows the same QR code and link for the next device.
3. That's it. Bookmark the page, or add it to your Home Screen, to come back with one tap.

## Sending and receiving

### From a phone (or another computer's browser) to the computer
- Tap **Choose photos & files**, pick as many as you like, and watch the progress bars.
- On a laptop, you can also **drag files anywhere onto the page**. Folders need zipping first.
- To send text or a link, paste it in the box and tap **Send text**.
- When everything has arrived you'll see **"✓ All 3 files sent to Dad's laptop"** and hear a soft "pop". Anything that failed gets a **Retry** button.
- Files land in **Downloads › iDrop** on the computer. Click **Open received files** in the iDrop window.

### From the computer to phones
- Click **Send files to phone…** or **Send text or a link…** in the iDrop window.
- On the phone, the items appear under **From *computer name*** within a few seconds. Tap **Download** or **Copy**.
- The **Activity** list on the computer shows "Waiting for phone" → "Sending 60%" → **✓ Sent**.

### The computer window at a glance

| Part | What it does |
|---|---|
| **Status line** | Green **Ready**, or the latest result (✓ green, ✗ red with a beep) |
| **QR code + link** | For connecting phones and laptops. **Copy link** copies it. |
| **Nearby (N)** | Every iDrop device found on the Wi‑Fi. See [Nearby](#nearby-airdrop-style-sharing-between-all-devices). |
| **Activity** | Every transfer, with live progress. Double-click a received file to open it; right-click for **Show in folder** or **Stop sending**. |
| **☀ Light / ☾ Dark** | Switches the theme (remembered) |
| **Settings** | Your name, save folder, sounds, Nearby visibility, new link, port |

## Nearby: AirDrop-style sharing between all devices

Every iDrop computer, every Android phone with the iDrop app, and every iPhone with the iDrop page's Nearby switched on finds the others on the same Wi‑Fi **automatically**. No links or codes are needed.

**Sending:**
1. Under **Nearby**, either:
   - press a device's **Send** to send to **just that one**, or
   - **tick several devices** (or **Select all**) and press **Send to N selected** to send to **all of them at once**.
2. Pick your files.
3. Each device shows **"Sam's Pixel wants to send you 3 files (12 MB) — Accept / Decline"**. Unanswered requests close themselves after 60 seconds.
4. You see each device's progress and result: **✓ Sent to all 3 devices**, or which one didn't get it, with **Try again**.

**Receiving:**
- Requests pop up with the sender's name, the file names and sizes, and a chime.
- After **Accept**, files arrive with live progress:
  - **Computer:** your iDrop folder
  - **Android:** Downloads › iDrop
  - **iPhone:** at the top of the page, with a **Download** button

**Good to know:**
- Phones are visible only while iDrop is **open on screen**, the same rule as AirDrop. Computers are visible while the iDrop window is open.
- Your name on Nearby is set in **Settings** (computer), by tapping your name (Android app), or in the Nearby card (web page).
- Don't want to be found? Turn off **Visible to nearby devices**.

## The Android app

**Install:**
1. Open your iDrop page on the phone and tap **Download** in the **Android app** card, or download `iDrop.apk` from the [release](../../releases/latest).
2. Open the file and allow installing from your browser when Android asks.
3. Play Protect may say it doesn't recognise the app (true for any app not from the Play Store): tap **More details → Install anyway**.

**What's in it:**
- **Nearby:** every iDrop device around you. Tick one or more, or tap a device's **Send**.
- **Share menu:** in Photos, Files or any app, tap **Share → Send with iDrop**, then choose one or more devices.
- **Activity:** everything sent and received, with ✓ / ✗.
- **Computer page:** optionally connect with a computer's link to use its page (for files it shares there).
- **Your name, visibility and sounds:** tap the line under the iDrop title.

Received files go to **Downloads › iDrop**. Updates install over the old version.

## iPhone and iPad

Apple only allows AirDrop-style networking in App Store apps, so iPhones use iDrop's web page, with the computer's help.

1. **Open the page** in Safari (scan the QR code).
2. **Make it an app (optional):** tap **Share → Add to Home Screen**. iDrop gets its own icon and opens full-screen.
3. **Join Nearby:** in the **Nearby** card, type a name (e.g. *Sam's iPhone*) and tap **Turn on Nearby**.
   - Your iPhone now shows up on every nearby device. You can **tick devices** (including the computer) and send to one or many.
   - When someone sends to you, an **Accept / Decline** popup appears. Accepted files show at the top of the page with **Download**; on iPhone they go to **Files › Downloads**.
   - This works through any iDrop computer on the same Wi‑Fi. Keep the page open, because iOS pauses pages in the background.
4. **Optional "Send with iDrop" in the Share menu:** the **iPhone app** card on the page walks you through a 5-step Shortcut.

## Settings

| Setting | Where | What it does |
|---|---|---|
| **Name others see** | Computer: Settings · Android: tap your name · iPhone: Nearby card | Shown on Nearby and on the page ("Send to *Dad's laptop*") |
| **Save received files to** | Computer | Default: `Downloads/iDrop` |
| **Visible to nearby devices** | Computer and Android | Turn off to hide from Nearby (you can still send) |
| **Sounds** | Computer, Android, and 🔔 on the page | Chime when files arrive, "pop" when sent, low tone on failure |
| **Make a new link** | Computer | New QR code and link code; old links and bookmarks stop working |
| **Port** (advanced) | Computer | Default 8765 |
| **☀ / ☾** | Computer and page | Light or dark mode |

## Which networks does it work on?

**Short answer: any network where the devices can reach each other directly. It doesn't work across the internet.** iDrop sends files straight from one device to the other inside the same network; there's no server or cloud in between.

### ✅ Works
| Network | Notes |
|---|---|
| **Home Wi‑Fi** | The usual case. |
| **A phone's hotspot** | No Wi‑Fi around? Turn on the hotspot on one phone and connect the other devices to it. Everything works, and the files **don't use mobile data**: they travel directly between the devices, not over the internet. |
| **Cable + Wi‑Fi on the same router** | A computer plugged in with Ethernet and phones on that router's Wi‑Fi can share normally. |
| **Office, school or hotel Wi‑Fi** | Only if the network lets devices see each other. Many don't (see below). |

### ⚠️ Works partly
| Network | Notes |
|---|---|
| **Some office and school networks** | They block the small "I'm here" signals Nearby uses, so devices don't appear under **Nearby**. The **QR code / link page still works.** |

### ❌ Doesn't work
| Situation | Why |
|---|---|
| **Devices on different networks** | For example, one on mobile data and one at home, or in different houses. iDrop doesn't go over the internet. |
| **Guest Wi‑Fi and most public Wi‑Fi** (cafés, airports, hotels) | These usually use **"client isolation"**, which deliberately stops devices from seeing each other. Public Wi‑Fi isn't a good place to share files anyway. |
| **While a VPN is on** | A VPN can send traffic away from your local network. Pause it while using iDrop. |

### Quick test on any network
**If a phone can open the link under the QR code, iDrop works there.** If it can't, use a phone hotspot instead.

## The "not private" warning

iDrop's page opens over **https**, so everything between your phone and the computer is encrypted. Browsers only fully trust certificates bought for internet domain names, and a home-network address can't have one. So each computer makes **its own** certificate, and the first visit shows a warning.

**Install the certificate once per device** and the warning is gone for good. The page has a guide, **"🔒 Seeing a 'not private' warning?"**, with a **Download certificate** button and the steps for your device:

| Device | Steps |
|---|---|
| **iPhone / iPad** | Download → **Allow** → Settings → **Profile Downloaded** → **Install** → Settings → General → About → **Certificate Trust Settings** → turn on **iDrop on *computer*** |
| **Android** | Download → Settings → Security → Encryption & credentials → **Install a certificate → CA certificate** → pick `iDrop-certificate.crt` |
| **Windows** | Double-click `iDrop-certificate.crt` → **Install Certificate** → Current User → **Trusted Root Certification Authorities** |
| **Mac** | Double-click `iDrop-certificate.crt` → in Keychain Access, open **iDrop on *computer*** → Trust → **Always Trust** |

**Is installing it safe?** Yes. Each iDrop computer's certificate is **technically restricted to home-network addresses**, such as `192.168.x.x`, `10.x.x.x` and `*.local`. Even if someone stole it, it could never be used to impersonate a real website like your bank. The private part never leaves the computer.

**Plain http still works** on the same address for older links and the Android app (which talks to the computer directly), and the http page offers a one-tap switch to https.

## Privacy and security

iDrop is designed for **home and other trusted Wi‑Fi networks**.

- **Local only.** Files go directly between devices on your network. Nothing is uploaded to the internet, and there are no accounts, ads or tracking.
- **Nothing arrives without your OK.**
  - **Nearby** always shows Accept / Decline. An accept creates a one-time key that only works for the files asked about, only for 30 minutes, and only the device that asked can see it.
  - **The web page** needs the link code. A device that guesses wrong 10 times is blocked for 10 minutes. Spam requests are limited.
- **Only what you choose is shared.** Phones can only download items you explicitly share. Your folders can't be browsed.
- **Files are kept safe:**
  - names are cleaned so files can't escape the save folder;
  - existing files are never overwritten (`photo (1).jpg`);
  - files passed on for an iPhone are kept in a temporary folder for 2 hours, visible only to that iPhone.
- **Encrypted page.** The web page uses **https** with the computer's own certificate (see [above](#the-not-private-warning)). Device-to-device Nearby transfers and the Android app use plain http on your Wi‑Fi. Avoid public Wi‑Fi, and **don't port-forward iDrop to the internet**.

## Troubleshooting

**The phone can't open the page, or devices don't appear under Nearby**
- Check that both are on the **same Wi‑Fi**: not mobile data, not a guest network, not a VPN. See [Which networks does it work on?](#which-networks-does-it-work-on). On networks that don't allow it, use a **phone hotspot**.
- **Allow iDrop through the firewall:**
  - **Windows:** if iDrop shows **“Windows Firewall is blocking iDrop”**, press **Fix** and choose **Yes**. On version 2.3 or older, open iDrop and double-click [`fix-windows-firewall.bat`](fix-windows-firewall.bat). By hand: *Windows Security → Firewall & network protection → Allow an app* → allow iDrop / Python for **Private** networks. Also make sure your Wi‑Fi is set to **Private**, not Public (Settings → Network → your Wi‑Fi → Network profile).
  - **macOS:** *System Settings → Network → Firewall → Options* → allow incoming connections for Python / iDrop.
  - **Linux (ufw):** `sudo ufw allow 8765/tcp && sudo ufw allow 8766/udp`
- Some routers stop devices from seeing each other ("AP/client isolation"). Turn it off in the router, or use another network.
- iDrop must be **open**, and on phones the app or page must be on screen.

**"This link no longer works"**
- The computer made a new link, or its Wi‑Fi address changed. Scan the QR code again.
- A "DHCP reservation" in your router keeps the computer's address fixed.

**"Blocked for 10 minutes"**
- That device entered a wrong link code 10 times. Wait, or restart iDrop on the computer.

**"Not running" in the computer window**
- Another iDrop is already open, or something else uses port 8765. Close it, or change the port in *Settings → Advanced*.

**"Your connection is not private" / "This Connection Is Not Private"**
- Expected on the first visit. See [The "not private" warning](#the-not-private-warning) to continue or to remove it for good.
- If it appears again after installing the certificate, the computer's Wi‑Fi address probably changed. iDrop renews its certificate automatically, so just reload.

**No sound on the phone**
- Phones only allow sound after you tap the page once. On iPhone, the ring/silent switch also mutes it. Check the 🔔 button.

**Windows SmartScreen warning** — see [Download](#download).

## Questions and answers

**Why does my browser say the connection is not private?** Because iDrop makes its own certificate; nobody can buy one for a home-network address. The connection is still encrypted. Install the certificate once to remove the warning ([how](#the-not-private-warning)).

**Is it free?** Yes. It's open source under the MIT license.

**Does it use the internet or a cloud?** No. Everything stays on your Wi‑Fi.

**Does it work on any network?** On any network where devices can reach each other: home Wi‑Fi, a phone hotspot (without using mobile data), and many office networks. It doesn't work between different networks, on most guest or public Wi‑Fi, or through a VPN. [Details](#which-networks-does-it-work-on)

**Can I use it with no Wi‑Fi at all?** Yes. Turn on a phone's hotspot and connect the other devices to it.

**Is there a size limit?** No practical one; up to 20 GB per file. Big videos are fine.

**Can I send to several people at once?** Yes. Tick several devices under Nearby.

**Does the other person need to install anything?**
- **iPhones and laptops:** no; a browser is enough.
- **Android:** a browser works too, but the app adds Nearby and the Share menu.

**Why does an iPhone need a computer for Nearby?** Apple only lets App Store apps announce themselves on the network and receive connections. A web page can't, so the iDrop computer does it on the iPhone's behalf.

**Where do received files go?**
- **Computer:** `Downloads/iDrop` (change it in Settings)
- **Android:** `Downloads › iDrop`
- **iPhone:** Files › Downloads (to save a photo into Photos, open it and tap Share → **Save Image**)

## For developers

```
idrop_gui.py     the computer app (Tk window)          idrop.py   web server, phone page, link-code API
nearby.py        Nearby: discovery, ask/accept, send   qr.py      built-in QR code generator
tlscert.py       iDrop's own HTTPS certificates (pure Python, name-constrained to home networks)
android/         the Android app (plain Java, no Gradle)
tests/           57 automated tests                    PROTOCOL.md   how devices talk to each other
```

- **Requirements:** Python 3.8+ standard library only (plus Tk for the window). There are no third-party packages, and even the HTTPS certificates are made in plain Python and checked against OpenSSL in the tests.
- **Tests:** `python3 -m unittest discover -s tests -v`. GitHub runs them on Windows, macOS and Linux for every change (Python 3.8 and 3.12). Several tests run the Android app's networking code against the computer version. One loads the real page in headless Chrome.
- **Windows .exe:** built by [GitHub Actions](.github/workflows/build.yml) with PyInstaller. Each build is started on Windows to check that it really runs, before it's kept.
- **Android app:** `android/build.sh` builds `iDrop.apk` with the plain Android SDK tools (build-tools 36, platform 36, JDK 11+). The first build creates **your own** signing key (`android/idrop-release.keystore` + `keystore.properties`). Back them up and never publish them.
- **Terminal version:** `python3 idrop.py --help`. For example, `python3 idrop.py --share report.pdf --name "Office PC"`.
- **Sounds:** generated from scratch by `tools/make_sounds.py`.
- **Protocol:** [PROTOCOL.md](PROTOCOL.md). Any app that speaks it can join Nearby.

## License

[MIT](LICENSE): free to use, change and share. iDrop is an independent project and is not affiliated with Apple. AirDrop is a trademark of Apple Inc.
