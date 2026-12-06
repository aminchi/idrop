#!/usr/bin/env bash
# Adds iDrop to your desktop's application menu (Linux, any desktop that follows the freedesktop standard).
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
command -v python3 >/dev/null || { echo "Please install python3 first."; exit 1; }
python3 -c "import tkinter" 2>/dev/null || { echo "Please install Tk for Python:  sudo apt install python3-tk   (Fedora: sudo dnf install python3-tkinter)"; exit 1; }
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/idrop.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=iDrop
GenericName=Share files with your phone
Comment=AirDrop-style file sharing between your phone (iPhone or Android) and this computer over Wi-Fi
Exec=python3 "$DIR/idrop_gui.py"
Path=$DIR
Icon=$DIR/idrop.svg
Terminal=false
Categories=Network;FileTransfer;
Keywords=airdrop;iphone;android;transfer;share;
StartupNotify=true
DESKTOP
chmod +x "$HOME/.local/share/applications/idrop.desktop"
echo "iDrop added to your application menu. Open it from there, or run:  python3 \"$DIR/idrop_gui.py\""
