#!/usr/bin/env bash
# Creates ~/Applications/iDrop.app so iDrop opens from Launchpad, Spotlight and the Dock.
# Run in Terminal:  bash install-mac.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

# Find a Python 3 whose Tk is 8.6 or newer. Apple's old built-in Tk 8.5 draws windows incorrectly.
PY=""
for c in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
         /opt/homebrew/bin/python3 /usr/local/bin/python3 "$(command -v python3 || true)"; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    if "$c" -c "import tkinter, sys; sys.exit(0 if tkinter.TkVersion >= 8.6 else 1)" 2>/dev/null; then
        PY="$c"; break
    fi
done
if [ -z "$PY" ]; then
    echo
    echo "  Python 3 with Tk 8.6 was not found."
    echo "  Install Python from https://www.python.org/downloads/macos/ (it includes Tk),"
    echo "  or with Homebrew:  brew install python python-tk"
    echo "  Then run this script again."
    exit 1
fi

APP="$HOME/Applications/iDrop.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$DIR/idrop.icns" "$APP/Contents/Resources/idrop.icns"

cat > "$APP/Contents/MacOS/iDrop" <<LAUNCH
#!/bin/bash
cd "$DIR"
exec "$PY" "$DIR/idrop_gui.py"
LAUNCH
chmod +x "$APP/Contents/MacOS/iDrop"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>iDrop</string>
    <key>CFBundleDisplayName</key><string>iDrop</string>
    <key>CFBundleIdentifier</key><string>com.idrop.desktop</string>
    <key>CFBundleExecutable</key><string>iDrop</string>
    <key>CFBundleIconFile</key><string>idrop</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.1</string>
    <key>LSMinimumSystemVersion</key><string>10.13</string>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
touch "$APP"   # make Finder pick up the new icon

echo
echo "  Done! iDrop is in your Applications folder (also in Launchpad and Spotlight)."
echo "  Using Python: $PY"
echo
echo "  The first time iDrop opens, macOS may ask whether Python may accept incoming network"
echo "  connections. Click \"Allow\", or phones will not be able to connect."
echo
read -r -p "  Open iDrop now? [Y/n] " answer
case "$answer" in [nN]*) ;; *) open "$APP" ;; esac
