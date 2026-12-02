#!/bin/sh
# Usage on the Frame: ~/playspace-releases/restore.sh v1
# Puts back the tool, watcher and menu (and their services) from a saved release.
# Saved layouts in ~/playspaces are NOT touched.
set -e
R="$HOME/playspace-releases/$1"
[ -d "$R" ] || { echo "no release $1"; exit 1; }
cp "$R/playspace" "$R/playspace-watch" "$R/playspace-menu" "$HOME/.local/bin/"
chmod +x "$HOME/.local/bin/playspace" "$HOME/.local/bin/playspace-watch" "$HOME/.local/bin/playspace-menu"
cp "$R/playspace-watch.service" "$R/playspace-menu.service" "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user restart playspace-watch.service playspace-menu.service
echo "restored $1"
