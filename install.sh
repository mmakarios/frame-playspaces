#!/bin/sh
# Install (or update) frame-playspaces on a Steam Frame. Run it on the headset from this folder:
#   ./install.sh            install / update
#   ./install.sh uninstall  remove the app (your saved layouts in ~/playspaces are kept)
# Nothing outside your home folder is touched (SteamOS's system files are read-only anyway).
set -e
cd "$(dirname "$0")"
BIN="$HOME/.local/bin"
UNITS="$HOME/.config/systemd/user"
SERVICES="playspace-watch.service playspace-menu.service"

if [ "$1" = "uninstall" ]; then
    systemctl --user disable --now $SERVICES 2>/dev/null || true
    rm -f "$BIN/playspace" "$BIN/playspace-watch" "$BIN/playspace-menu"
    for s in $SERVICES; do rm -f "$UNITS/$s"; done
    systemctl --user daemon-reload
    echo "uninstalled; saved layouts are still in ~/playspaces (delete that folder to remove them)"
    exit 0
fi

command -v python3 >/dev/null || { echo "python3 not found"; exit 1; }
[ -e /usr/lib/libopenvr_api.so ] || echo "warning: /usr/lib/libopenvr_api.so not found; is this a Steam Frame?"

mkdir -p "$BIN" "$UNITS" "$HOME/playspaces"
cp playspace.py "$BIN/playspace"
cp playspace-watch playspace-menu "$BIN/"
chmod +x "$BIN/playspace" "$BIN/playspace-watch" "$BIN/playspace-menu"
cp $SERVICES "$UNITS/"
systemctl --user daemon-reload
systemctl --user enable $SERVICES
if systemctl --user is-active -q steamvr.service; then
    systemctl --user restart $SERVICES
    echo "installed and started; open the SteamVR dashboard and look for the Rooms tab"
else
    echo "installed; it starts with SteamVR"
fi
