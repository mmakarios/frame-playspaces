# frame-playspaces

Multiple saved boundaries ("playspaces") for the **Steam Frame**, switchable from a **Rooms** tab in the SteamVR dashboard.

SteamOS keeps only one boundary per room. If your room changes a bit (a recliner footrest out, a chair you don't want to move) you normally redraw the whole boundary. With this app you draw each variant once with Valve's normal boundary setup, and then switch between them with one tap.

Unofficial; not made by or affiliated with Valve.

## Features

- **Saved layouts per room.** Draw a variant with Valve's own boundary setup. It is captured automatically, and every saved layout of the room stays aligned, even though Valve's setup creates a new room ID each time.
- **Instant switching** from the Rooms tab. The boundary changes on the spot. No recenter, and the dashboard doesn't move.
- **Floor bounds** toggle: Valve's "Always show floor bounds" setting, one tap away.
- **Seated mode** toggle: for seated games outside the boundary (on a sofa, say). The camera no longer switches on when you leave the boundary, and the always-on floor lines are hidden. The walls still fade in if your head crosses the boundary. It **turns itself off** if the headset stays off for 15 minutes or more, or when SteamVR restarts. Short breaks don't affect it.
- **Rename / Delete** layouts from the tab. Deleted layouts are moved to `~/playspaces/.deleted`, not erased.
- **Battery-light.** The watcher sleeps until SteamVR logs a boundary event, and the tab checks once a second while it is closed. In measurements this was well under 1% of SteamVR's own CPU use.

## Install

Tested on SteamOS 0.5.11 (Steam Frame, aarch64). Needs SSH or a terminal on the headset.

```sh
# on the Frame (Desktop mode > Konsole, or over SSH)
git clone https://github.com/<you>/frame-playspaces.git
cd frame-playspaces
./install.sh
```

The installer copies three scripts to `~/.local/bin` and two systemd *user* services to `~/.config/systemd/user`, enabled to run alongside SteamVR. It touches nothing outside your home folder, and it survives SteamOS updates.

- **Update:** `git pull && ./install.sh`
- **Install an older version:** `git checkout v4 && ./install.sh`. Versions before v4 have the boot bug described below; don't use them.
- **Uninstall:** `./install.sh uninstall` (your layouts in `~/playspaces` are kept)

If the Rooms tab icon shows a "?" after the first install, restart SteamVR once.

## Using it

1. **First layout:** put the headset on in your room and save the current boundary with a name. Use `<room>/<layout>`, e.g.:
   ```sh
   playspace save home/default --name "Home – default"
   ```
2. **More variants:** keep the headset on, run Valve's boundary setup, and draw the variant on top of where the old boundary was. When you accept it, the app saves it as `new-<time>` and moves every saved layout of the room into Valve's new room ID. Rename it in the Rooms tab.
   - Keep the headset on while drawing. If it sleeps mid-draw, tracking restarts and the capture is refused rather than saved misaligned.
3. **Switch:** open the dashboard, select **Rooms**, and tap a layout. The active one is marked with ●.

### Command line

```
playspace list | status
playspace save <room>/<layout> [--name "..."]
playspace apply <room>/<layout>            switch now (or on next wake if the headset is asleep)
playspace rename <room>/<layout> <room>/<new> [--name "..."]
playspace floor  on|off|toggle|status      always show floor bounds
playspace seated on|off|toggle|status      seated mode
playspace snapshot / capture               manual version of what the watcher does automatically
playspace mark / cut                       make a variant by cutting an area out with a controller
```

Data lives in `~/playspaces/<room>/<layout>/layout.json`. Before every write, the app saves a backup of the boundary file in `~/playspaces/.backups` (it keeps the last 50). The watcher logs to `~/playspaces/.watch.log`.

## Files

| File | Installed as | What it does |
|---|---|---|
| `playspace.py` | `~/.local/bin/playspace` | CLI and all the logic |
| `playspace-watch` + `.service` | user service | `tail \| grep` on SteamVR's log. Runs the CLI only on boundary-setup, sleep and wake events |
| `playspace-menu` + `.service` | user service | The Rooms dashboard tab (Python + OpenVR via ctypes) |
| `install.sh` | | Install, update or uninstall |
| `restore-v.sh` | | Optional helper for keeping release copies on the headset itself |

## How it works

These notes were verified on the device; they're useful if something breaks after a SteamOS update.

- The boundary lives in `~/.config/openvr/config/chaperone_info.vrchap`. Each room ("universe") has `collision_bounds`, `play_area` and a `standing` pose. The app only ever rewrites **`collision_bounds` and `play_area`** of the current universe. Never write `standing`/`seated`: the Frame's tracking driver keeps its own anchor, and changing these values misplaces the boundary on the next wake.
- **Switching:** write the outline, then call `IVRChaperone::ResetZeroPose(TrackingUniverseSeated)`. That makes SteamVR re-read the file through the same path as a Steam-button recenter, but only the seated origin is reset, so the standing origin, the floor and the dashboard stay put.
- **Don't use** `IVRChaperone::ReloadInfo` (it shifts the play space) or `IVRChaperoneSetup` import + `CommitWorkingCopy`. The commit zeroes the standing pose, and the driver saves it, which gives a wrong floor height (fix it with Valve's floor-height adjustment).
- **Alignment across Valve's room setup:** each setup creates a new universe ID with its own coordinates. The watcher records the boundary in raw tracking coordinates (`GetRawZeroPoseToStandingAbsoluteTrackingPose`) when setup starts. After you accept, it fits the rigid transform between the old and new coordinates and moves every saved layout over. That only works within one tracking session, which is why the headset must stay on while you draw.
- **Settings** go through `IVRSettings`: `collisionBounds/CollisionBoundsGroundPerimeterOn` (floor bounds) and `steamvr/disableChaperone` (seated mode). Both apply live.
- **Never let a resident process start SteamVR.** An OpenVR app that connects as an *Overlay* makes `libopenvr` launch `vrserver` if it isn't running. At boot that races the headset's own session, gamescope crash-loops, and the screen stays blank (fixed in v4). The menu waits for `steamvr.service`'s own `vrserver` and connects as a *Background* app, which never launches SteamVR. Both services use `BindsTo=steamvr.service`. If a headset ever boots to a blank screen with this installed, SSH in and run `./install.sh uninstall` or `systemctl --user disable --now playspace-menu playspace-watch`.
- **Dashboard tab:** an OpenVR dashboard overlay. It can't go into Valve's built-in button group, which is hard-coded.

## License

MIT
