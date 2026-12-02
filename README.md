# frame-playspaces

Saved boundary layouts for the Steam Frame.

- `playspace.py`: CLI, installed on the Frame as `~/.local/bin/playspace`
- `playspace-watch` + `.service`: captures layouts drawn with Valve's boundary setup and keeps all layouts of a room aligned
- `playspace-menu` + `.service`: the "Rooms" tab in the SteamVR dashboard
- `restore-v.sh`: on the Frame, `~/playspace-releases/restore.sh v1` restores a saved release (layouts untouched)

## Releases
- **v1** (2026-12-02): switching works after a Steam-button recenter (or sleep/wake).
- **v3** (2026-12-02): Rooms tab toggles for floor bounds and seated mode (no camera outside the boundary; auto-off after 15 min off-head or a SteamVR restart).
- **v2** (2026-12-02): switching is instant from the Rooms tab (seated zero-pose reset; standing origin, floor and dashboard stay put).
