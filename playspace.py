#!/usr/bin/env python3
"""playspace - save and switch boundary layouts on the Steam Frame.

A *layout* is a boundary outline (collision_bounds + play_area) saved under a
room name, e.g. home/default, home/small. Layouts of the same
room share the headset's tracking map, so applying one only swaps the outline
of the universe (room) the headset is currently in.

Usage:
  playspace list
  playspace status
  playspace save <room>/<layout> [--name "Pretty name"]
  playspace apply <room>/<layout> [--force]   (switches immediately if the headset is on)
  playspace snapshot <room>          (before drawing a new layout in Valve's setup)
  playspace capture <room>/<new> [--name ...]   (after drawing; keeps all layouts aligned)
  playspace rename <room>/<layout> <room>/<new> [--name ...]
  playspace seated on|off|toggle|status   (no camera outside the boundary; auto-off after 15 min off-head)
  playspace floor on|off|toggle|status    (always show floor bounds)
  playspace mark [--clear]          (controller on the floor at a point to cut out)
  playspace cut <room>/<base> <room>/<new> [--name ...] [--margin 0.10]
"""
import argparse
import json
import os
import shutil
import sys
import time

HOME = os.path.expanduser("~")
CHAP = os.path.join(HOME, ".config/openvr/config/chaperone_info.vrchap")
STORE = os.path.join(HOME, "playspaces")
BACKUPS = os.path.join(STORE, ".backups")
VRLOG = os.path.join(HOME, ".local/share/Steam/logs/vrserver.txt")
DUMMY_UNIVERSE = "424242"


def load_chap():
    with open(CHAP) as f:
        return json.load(f)


def current_universe():
    """Latest universe SteamVR switched to/restored, from vrserver.txt."""
    cur = None
    markers = ("Created and Switched to a chaperone universe ",
               "Restored chaperone universe ")
    try:
        with open(VRLOG, errors="replace") as f:
            for line in f:
                for m in markers:
                    i = line.find(m)
                    if i >= 0:
                        cur = line[i + len(m):].split()[0]
    except FileNotFoundError:
        pass
    return cur


def find_universe(chap, uid):
    for u in chap.get("universes", []):
        if str(u.get("universeID")) == str(uid):
            return u
    return None


def layout_dir(spec):
    if spec.count("/") != 1 or any(not p or p.startswith(".") for p in spec.split("/")):
        sys.exit("layout must look like <room>/<layout>, e.g. home/small")
    return os.path.join(STORE, spec)


def cmd_list(_):
    if not os.path.isdir(STORE):
        print("no layouts saved yet")
        return
    for room in sorted(os.listdir(STORE)):
        rdir = os.path.join(STORE, room)
        if room.startswith(".") or not os.path.isdir(rdir):
            continue
        print(room)
        for lay in sorted(os.listdir(rdir)):
            p = os.path.join(rdir, lay, "layout.json")
            if os.path.isfile(p):
                with open(p) as f:
                    d = json.load(f)
                u = d["universe"]
                print("  %-12s %-28s %2d walls  play area %.2f x %.2f m" % (
                    lay, d.get("name", ""), len(u["collision_bounds"]),
                    u["play_area"][0], u["play_area"][1]))


def cmd_status(_):
    uid = current_universe()
    chap = load_chap()
    print("current universe:", uid, "(standby/placeholder)" if uid == DUMMY_UNIVERSE else "")
    for u in chap.get("universes", []):
        print("  saved universe %s  %2d walls  play area %s  (%s)" % (
            u["universeID"], len(u.get("collision_bounds", [])), u.get("play_area"), u.get("time")))


def cmd_save(a):
    uid = current_universe()
    chap = load_chap()
    u = find_universe(chap, uid)
    if u is None:
        sys.exit("current universe %s has no saved boundary; put the headset on in the room first" % uid)
    d = layout_dir(a.layout)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "layout.json"), "w") as f:
        json.dump({"name": a.name or a.layout, "room": a.layout.split("/")[0],
                   "universeID": str(uid), "saved_from": u.get("time"), "universe": u}, f, indent=2)
    print("saved %s (%d walls) from universe %s" % (a.layout, len(u["collision_bounds"]), uid))


class OpenVR:
    """Minimal OpenVR client (background app) via the flat function tables."""

    def __init__(self):
        import ctypes
        self.c = ctypes
        self.lib = ctypes.CDLL("/usr/lib/libopenvr_api.so")
        err = ctypes.c_int(0)
        self.lib.VR_InitInternal2.restype = ctypes.c_uint32
        self.lib.VR_InitInternal2.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_char_p]
        self.lib.VR_InitInternal2(ctypes.byref(err), 3, None)  # 3 = VRApplication_Background
        if err.value:
            raise RuntimeError("OpenVR init failed (error %d); is SteamVR running?" % err.value)
        self.lib.VR_GetGenericInterface.restype = ctypes.c_void_p
        self.lib.VR_GetGenericInterface.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]

    def _table(self, name):
        err = self.c.c_int(0)
        t = self.lib.VR_GetGenericInterface(name, self.c.byref(err))
        if not t or err.value:
            raise RuntimeError("%s unavailable (error %d)" % (name.decode(), err.value))
        return self.c.cast(t, self.c.POINTER(self.c.c_void_p))

    def export_live(self):
        """Live chaperone state, in chaperone_info.vrchap format (IVRChaperoneSetup::ExportLiveToBuffer)."""
        c = self.c
        f = self._table(b"FnTable:IVRChaperoneSetup_006")
        export = c.CFUNCTYPE(c.c_bool, c.c_char_p, c.POINTER(c.c_uint32))(f[15])
        n = c.c_uint32(0)
        export(None, c.byref(n))
        buf = c.create_string_buffer(n.value + 16)
        n = c.c_uint32(n.value + 16)
        if not export(buf, c.byref(n)):
            raise RuntimeError("ExportLiveToBuffer failed")
        return json.loads(buf.value.decode())

    def reset_seated_zero_pose(self):
        """IVRChaperone_004::ResetZeroPose(TrackingUniverseSeated).

        Makes SteamVR re-read chaperone_info.vrchap through the same path as the Steam-button
        recenter, but only resets the *seated* origin: the standing origin, floor and dashboard
        stay put. (Verified 2026-12-02: 0 mm placement shift, 0 mm floor change.)
        Never use ReloadInfo (shifts the play space) or CommitWorkingCopy (zeroes the centre
        point and floor on the Frame).
        """
        c = self.c
        err = c.c_int(0)
        obj = self.lib.VR_GetGenericInterface(b"IVRChaperone_004", c.byref(err))
        if not obj or err.value:
            raise RuntimeError("IVRChaperone_004 unavailable (error %d)" % err.value)
        # no flat FnTable for _004 in this SteamVR build: call the C++ vtable (OpenVR interfaces have no dtor)
        vtbl = c.cast(c.cast(obj, c.POINTER(c.c_void_p))[0], c.POINTER(c.c_void_p))
        c.CFUNCTYPE(None, c.c_void_p, c.c_int)(vtbl[8])(obj, 0)  # 8 = ResetZeroPose, 0 = Seated

    def _settings(self):
        c = self.c
        err = c.c_int(0)
        obj = self.lib.VR_GetGenericInterface(b"IVRSettings_003", c.byref(err))
        if not obj or err.value:
            raise RuntimeError("IVRSettings_003 unavailable (error %d)" % err.value)
        return obj, c.cast(c.cast(obj, c.POINTER(c.c_void_p))[0], c.POINTER(c.c_void_p))

    def get_bool(self, section, key, default=False):
        c = self.c
        obj, vt = self._settings()
        e = c.c_int(0)
        v = c.CFUNCTYPE(c.c_bool, c.c_void_p, c.c_char_p, c.c_char_p, c.POINTER(c.c_int))(vt[5])(
            obj, section.encode(), key.encode(), c.byref(e))
        return default if e.value else bool(v)

    def set_bool(self, section, key, value):
        c = self.c
        obj, vt = self._settings()
        e = c.c_int(0)
        c.CFUNCTYPE(None, c.c_void_p, c.c_char_p, c.c_char_p, c.c_bool, c.POINTER(c.c_int))(vt[1])(
            obj, section.encode(), key.encode(), bool(value), c.byref(e))
        if e.value:
            raise RuntimeError("could not set %s/%s (error %d)" % (section, key, e.value))

    def close(self):
        self.lib.VR_ShutdownInternal()


def live_universe(vr):
    """(universeID, live entry). The live entry carries the *current* standing/seated
    origins, which SteamVR does not write back to chaperone_info.vrchap."""
    live = vr.export_live().get("universes", [])
    if len(live) != 1:
        sys.exit("expected one live universe, got %d" % len(live))
    u = live[0]
    uid = str(u["universeID"])
    if uid == DUMMY_UNIVERSE:
        sys.exit("headset is in standby; put it on in the room first")
    return uid, u


def cmd_apply(a):
    print(apply_layout(a.layout, a.force))


def apply_layout(spec, force=False):
    """Swap only the outline of the room in chaperone_info.vrchap, then (if the headset is
    awake in that room) make SteamVR load it right away via a seated zero-pose reset.

    Never touches standing/seated in the file (Valve's values must stay as written).
    Returns a one-line message; raises SystemExit on refusal.
    """
    with open(os.path.join(layout_dir(spec), "layout.json")) as f:
        lay = json.load(f)
    chap = load_chap()
    uid = current_universe()
    awake = uid not in (None, DUMMY_UNIVERSE)
    if not awake:
        uid = str(lay.get("universeID"))  # headset asleep: target the layout's own room
    u = find_universe(chap, uid)
    if u is None:
        sys.exit("room %s has no saved boundary; put the headset on in the room first" % uid)
    if str(lay.get("universeID")) != str(uid) and not force:
        sys.exit("%s was drawn in room %s but the headset is in room %s; outlines from another "
                 "room ID do not line up (use --force to apply anyway)" % (spec, lay.get("universeID"), uid))
    os.makedirs(BACKUPS, exist_ok=True)
    bk = os.path.join(BACKUPS, "chaperone_info.%s.vrchap" % time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(CHAP, bk)
    u["collision_bounds"] = lay["universe"]["collision_bounds"]
    u["play_area"] = lay["universe"]["play_area"]
    tmp = CHAP + ".tmp"
    with open(tmp, "w") as f:
        json.dump(chap, f, indent=3)
    os.replace(tmp, CHAP)
    prune_backups()
    name = lay.get("name") or spec
    if not awake:
        return "%s saved; it loads when the headset wakes" % name
    try:
        vr = OpenVR()
        try:
            vr.reset_seated_zero_pose()
            target = outline(lay["universe"]["collision_bounds"])
            for _ in range(10):  # confirm SteamVR now shows the new outline
                time.sleep(0.2)
                live = live_bounds_raw(vr)[1]
                if len(live) == len(target) and rigid_fit(live, target)[1] < 0.005:
                    return "switched to %s" % name
        finally:
            vr.close()
    except (RuntimeError, OSError) as e:
        return "%s saved; hold the Steam button to load it (%s)" % (name, e)
    return "%s saved; hold the Steam button to load it" % name


def prune_backups(keep=50):
    files = sorted(f for f in os.listdir(BACKUPS) if f.startswith("chaperone_info.2"))
    for f in files[:-keep]:
        os.remove(os.path.join(BACKUPS, f))


# ---------------------------------------------------------------- geometry

MARKS = os.path.join(STORE, ".marks.json")
WALL_HEIGHT = 2.43


def outline(bounds):
    """Floor outline [(x, z), ...] from collision_bounds quads (a_floor, a_top, b_top, b_floor)."""
    return [(q[0][0], q[0][2]) for q in bounds]


def quads(poly):
    return [[[a[0], 0.0, a[1]], [a[0], WALL_HEIGHT, a[1]], [b[0], WALL_HEIGHT, b[1]], [b[0], 0.0, b[1]]]
            for a, b in zip(poly, poly[1:] + poly[:1])]


def area(poly):
    return 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))


def inside(p, poly):
    c = False
    for (x1, z1), (x2, z2) in zip(poly, poly[1:] + poly[:1]):
        if (z1 > p[1]) != (z2 > p[1]) and p[0] < (x2 - x1) * (p[1] - z1) / (z2 - z1) + x1:
            c = not c
    return c


def seg_nearest(p, a, b):
    dx, dz = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dz * dz or 1e-12
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L2))
    q = (a[0] + t * dx, a[1] + t * dz)
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5, q


def dist_to_poly(p, poly):
    return min(seg_nearest(p, a, b)[0] for a, b in zip(poly, poly[1:] + poly[:1]))


def hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, hi = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    return lo[:-1] + hi[:-1]


def rigid_fit(src, dst):
    """2D rotation+translation mapping src points onto dst (same order). Returns (fn, max residual)."""
    import math
    n = len(src)
    ax = sum(p[0] for p in src) / n; az = sum(p[1] for p in src) / n
    bx = sum(p[0] for p in dst) / n; bz = sum(p[1] for p in dst) / n
    sxx = sum((a[0] - ax) * (b[0] - bx) + (a[1] - az) * (b[1] - bz) for a, b in zip(src, dst))
    sxy = sum((a[0] - ax) * (b[1] - bz) - (a[1] - az) * (b[0] - bx) for a, b in zip(src, dst))
    th = math.atan2(sxy, sxx)
    c, s = math.cos(th), math.sin(th)
    tx, tz = bx - (c * ax - s * az), bz - (s * ax + c * az)
    fn = lambda p: (c * p[0] - s * p[1] + tx, s * p[0] + c * p[1] + tz)
    res = max(((fn(a)[0] - b[0]) ** 2 + (fn(a)[1] - b[1]) ** 2) ** 0.5 for a, b in zip(src, dst))
    return fn, res


def simplify(poly, tol):
    """Douglas-Peucker on a closed polygon."""
    def dp(pts):
        if len(pts) < 3:
            return pts
        a, b = pts[0], pts[-1]
        i, d = max(((i, seg_nearest(p, a, b)[0]) for i, p in enumerate(pts[1:-1], 1)), key=lambda x: x[1])
        if d <= tol:
            return [a, b]
        return dp(pts[:i + 1])[:-1] + dp(pts[i:])
    # split at the two mutually farthest-ish points so both halves are open chains
    k = max(range(len(poly)), key=lambda i: (poly[i][0] - poly[0][0]) ** 2 + (poly[i][1] - poly[0][1]) ** 2)
    return dp(poly[:k + 1])[:-1] + dp(poly[k:] + poly[:1])[:-1]


def subtract(base, cut, margin, res=0.015):
    """base polygon minus (cut polygon grown by margin), as one outer polygon. Raster + marching squares."""
    xs = [p[0] for p in base]; zs = [p[1] for p in base]
    x0, z0 = min(xs) - 2 * res, min(zs) - 2 * res
    nx = int((max(xs) - x0) / res) + 3
    nz = int((max(zs) - z0) / res) + 3

    def solid(i, j):
        p = (x0 + i * res, z0 + j * res)
        if not inside(p, base):
            return False
        return not (inside(p, cut) or dist_to_poly(p, cut) <= margin)
    g = [[solid(i, j) for j in range(nz)] for i in range(nx)]
    # marching squares: emit directed edges with the solid region on the left
    pt = lambda i, j: (x0 + i * res, z0 + j * res)
    mid = lambda a, b: ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    nxt = {}
    for i in range(nx - 1):
        for j in range(nz - 1):
            c = [g[i][j], g[i + 1][j], g[i + 1][j + 1], g[i][j + 1]]  # counter-clockwise corners
            if all(c) or not any(c):
                continue
            P = [pt(i, j), pt(i + 1, j), pt(i + 1, j + 1), pt(i, j + 1)]
            E = [mid(P[k], P[(k + 1) % 4]) for k in range(4)]  # edge k between corner k and k+1
            for k in range(4):
                # edge k: entering solid between corner k (empty) -> corner k+1 (solid)
                if not c[k] and c[(k + 1) % 4]:
                    # walk counter-clockwise from edge k to the next edge where solid -> empty
                    m = (k + 1) % 4
                    while c[(m + 1) % 4]:
                        m = (m + 1) % 4
                    a = (round(E[k][0], 6), round(E[k][1], 6))
                    b = (round(E[m][0], 6), round(E[m][1], 6))
                    nxt[b] = a  # boundary runs with solid on the left: from E[m] to E[k]
    loops, seen = [], set()
    for s in list(nxt):
        if s in seen:
            continue
        loop, p = [], s
        while p not in seen and p in nxt:
            seen.add(p); loop.append(p); p = nxt[p]
        if len(loop) > 3:
            loops.append(loop)
    if not loops:
        return None, 0
    outer = max(loops, key=lambda l: abs(area(l)))
    holes = sum(1 for l in loops if l is not outer and abs(area(l)) > 0.01)
    return outer, holes


def live_alignment(vr, uid):
    """Map from live (standing) coords to file coords for the current universe, exact from the two copies."""
    import ctypes as c
    class V3(c.Structure): _fields_ = [("v", c.c_float * 3)]
    class Quad(c.Structure): _fields_ = [("p", V3 * 4)]
    f = vr._table(b"FnTable:IVRChaperoneSetup_006")
    getlive = c.CFUNCTYPE(c.c_bool, c.POINTER(Quad), c.POINTER(c.c_uint32))(f[5])
    n = c.c_uint32(0)
    getlive(None, c.byref(n))
    Q = (Quad * n.value)()
    getlive(Q, c.byref(n))
    live = [(Q[i].p[0].v[0], Q[i].p[0].v[2]) for i in range(n.value)]
    u = find_universe(load_chap(), uid)
    if u is None:
        sys.exit("room %s not in %s" % (uid, CHAP))
    filepts = outline(u["collision_bounds"])
    if len(live) != len(filepts):
        sys.exit("the boundary SteamVR shows differs from the file; let the headset sleep and wake, then retry")
    fn, res = rigid_fit(live, filepts)
    if res > 0.005:
        sys.exit("the boundary SteamVR shows differs from the file (%.3f m); let the headset sleep and wake, then retry" % res)
    return fn


def controller_positions(vr):
    import ctypes as c
    class M34(c.Structure): _fields_ = [("m", c.c_float * 12)]
    class Pose(c.Structure): _fields_ = [("m", M34), ("v", c.c_float * 3), ("w", c.c_float * 3),
                                         ("res", c.c_int), ("valid", c.c_bool), ("conn", c.c_bool)]
    f = vr._table(b"FnTable:IVRSystem_019")
    getpose = c.CFUNCTYPE(None, c.c_int, c.c_float, c.POINTER(Pose), c.c_uint32)(f[11])
    devclass = c.CFUNCTYPE(c.c_int, c.c_uint32)(f[20])
    P = (Pose * 16)()
    getpose(1, 0.0, P, 16)  # 1 = TrackingUniverseStanding
    return [(i, P[i].m.m[3], P[i].m.m[7], P[i].m.m[11]) for i in range(16)
            if P[i].valid and devclass(i) == 2]


def cmd_mark(a):
    marks = [] if a.clear or not os.path.exists(MARKS) else json.load(open(MARKS))["points"]
    if a.clear:
        json.dump({"points": []}, open(MARKS, "w"))
        print("marks cleared")
        return
    vr = OpenVR()
    try:
        uid, _ = live_universe(vr)
        to_file = live_alignment(vr, uid)
        ctrls = controller_positions(vr)
    finally:
        vr.close()
    if not ctrls:
        sys.exit("no tracked controller; keep it in view of the headset")
    i, x, y, z = min(ctrls, key=lambda t: t[2])  # the one nearest the floor
    if y > 0.25:
        print("note: controller is %.2f m above the floor" % y)
    p = to_file((x, z))
    if marks and json.load(open(MARKS)).get("universeID") != uid:
        sys.exit("existing marks belong to another room; run `playspace mark --clear` first")
    marks.append(list(p))
    json.dump({"universeID": uid, "points": marks}, open(MARKS, "w"))
    print("mark %d at (%.3f, %.3f) in room %s" % (len(marks), p[0], p[1], uid))


def cmd_cut(a):
    with open(os.path.join(layout_dir(a.base), "layout.json")) as f:
        base = json.load(f)
    m = json.load(open(MARKS)) if os.path.exists(MARKS) else {"points": []}
    pts = [tuple(p) for p in m["points"]]
    if not pts:
        sys.exit("no marks; use `playspace mark` first")
    if str(m.get("universeID")) != str(base["universeID"]):
        sys.exit("marks were taken in room %s but %s belongs to room %s" % (m.get("universeID"), a.base, base["universeID"]))
    poly = outline(base["universe"]["collision_bounds"])
    # extend the marked area back to the boundary line so it cuts a notch, not a hole
    ext = list(pts)
    for p in pts:
        d, q = min((seg_nearest(p, s, e) for s, e in zip(poly, poly[1:] + poly[:1])), key=lambda t: t[0])
        if d > 1e-6:
            ext.append((q[0] + (q[0] - p[0]) / d * 0.05, q[1] + (q[1] - p[1]) / d * 0.05))
    cut = hull(ext)
    if len(cut) < 3:
        sys.exit("need at least two marks that are not on the boundary line")
    out, holes = subtract(poly, cut, a.margin)
    if out is None:
        sys.exit("nothing left after the cut")
    out = simplify(out, 0.02)
    if (area(out) > 0) != (area(poly) > 0):
        out.reverse()
    if holes:
        print("warning: %d separate piece(s) dropped" % holes)
    u = dict(base["universe"])
    u["collision_bounds"] = quads(out)
    d = layout_dir(a.new)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "layout.json"), "w") as f:
        json.dump({"name": a.name or a.new, "room": a.new.split("/")[0], "universeID": base["universeID"],
                   "derived_from": a.base, "cut": [list(p) for p in cut], "margin": a.margin,
                   "saved_from": time.strftime("%c"), "universe": u}, f, indent=2)
    print("saved %s: %d walls, floor area %.2f m2 (base %.2f m2)" % (
        a.new, len(out), abs(area(out)), abs(area(poly))))


# ------------------------------------------- draw-on-top (Valve room setup)

SNAPSHOT = os.path.join(STORE, ".snapshot.json")


def live_bounds_raw(vr):
    """Live collision outline in raw (session) tracking coordinates, which stay continuous
    through a Valve room setup as long as tracking isn't lost."""
    import ctypes as c
    import math
    class V3(c.Structure): _fields_ = [("v", c.c_float * 3)]
    class Quad(c.Structure): _fields_ = [("p", V3 * 4)]
    class M34(c.Structure): _fields_ = [("m", c.c_float * 12)]
    f = vr._table(b"FnTable:IVRChaperoneSetup_006")
    getlive = c.CFUNCTYPE(c.c_bool, c.POINTER(Quad), c.POINTER(c.c_uint32))(f[5])
    n = c.c_uint32(0)
    getlive(None, c.byref(n))
    Q = (Quad * n.value)()
    getlive(Q, c.byref(n))
    standing = [(Q[i].p[0].v[0], Q[i].p[0].v[2]) for i in range(n.value)]
    s = vr._table(b"FnTable:IVRSystem_019")
    m = c.CFUNCTYPE(M34)(s[14])().m  # raw -> standing: p_s = R p_r + t
    r00, r02, r20, r22, tx, tz = m[0], m[2], m[8], m[10], m[3], m[11]
    # inverse of a rotation about y: p_r = R^T (p_s - t)
    raw = [(r00 * (x - tx) + r20 * (z - tz), r02 * (x - tx) + r22 * (z - tz)) for x, z in standing]
    return standing, raw


def room_of(uid):
    """Name of the saved room whose layouts belong to universe uid, if any."""
    if os.path.isdir(STORE):
        for room in sorted(os.listdir(STORE)):
            rdir = os.path.join(STORE, room)
            if room.startswith(".") or not os.path.isdir(rdir):
                continue
            for lay in os.listdir(rdir):
                p = os.path.join(rdir, lay, "layout.json")
                if os.path.isfile(p) and str(json.load(open(p)).get("universeID")) == str(uid):
                    return room
    return None


def take_snapshot(room=None):
    """Remember where the current room's outline is in this tracking session."""
    vr = OpenVR()
    try:
        uid, _ = live_universe(vr)
        live_alignment(vr, uid)  # checks live == file
        _, raw = live_bounds_raw(vr)
    finally:
        vr.close()
    u = find_universe(load_chap(), uid)
    room = room or room_of(uid) or "unsorted"
    json.dump({"room": room, "universeID": uid, "time": time.time(),
               "file": outline(u["collision_bounds"]), "raw": raw}, open(SNAPSHOT, "w"))
    return "snapshot of %s (room %s)" % (room, uid)


def cmd_snapshot(a):
    print(take_snapshot(a.room))
    print("keep the headset on, draw the new boundary in Valve's setup, then run `playspace capture`")


def session_breaks_since(t0):
    """vrserver.txt events after unix time t0 that mean the tracking session restarted."""
    import datetime
    bad = ("Switch to the dummy chaperone universe", "Tracking world changed", "fallback world")
    hits = []
    with open(VRLOG, errors="replace") as f:
        for line in f:
            if not any(b in line for b in bad):
                continue
            try:
                ts = datetime.datetime.strptime(line[:31], "%a %b %d %Y %H:%M:%S.%f").timestamp()
            except ValueError:
                continue
            if ts > t0:
                hits.append(line.strip()[:120])
    return hits


def same_outline(p, q, tol=0.01):
    import math
    return len(p) == len(q) and max(math.dist(x, y) for x, y in zip(p, q)) <= tol


def capture(layout=None, name=None):
    """After Valve's room setup: save the new boundary as a layout and move every layout of
    the room (plus the previous outline, if it was never saved) into the new room ID."""
    import math
    if not os.path.exists(SNAPSHOT):
        sys.exit("no snapshot; run `playspace snapshot <room>` before drawing")
    snap = json.load(open(SNAPSHOT))
    room = layout.split("/")[0] if layout else snap["room"]
    if room != snap["room"]:
        sys.exit("snapshot is for room %s" % snap["room"])
    vr = OpenVR()
    try:
        uid, _ = live_universe(vr)
        live_alignment(vr, uid)
        _, raw_new = live_bounds_raw(vr)
    finally:
        vr.close()
    if uid == snap["universeID"]:
        sys.exit("still the same room ID; finish Valve's boundary setup first")
    breaks = session_breaks_since(snap["time"])
    if breaks:
        sys.exit("tracking restarted after the snapshot (headset slept or lost tracking), so the new "
                 "boundary can't be lined up with the old layouts:\n  " + breaks[0])
    # old file coords -> raw (exact, from snapshot) -> new file coords
    old_to_raw, res = rigid_fit([tuple(p) for p in snap["file"]], [tuple(p) for p in snap["raw"]])
    if res > 0.005:
        sys.exit("snapshot inconsistent (%.3f m)" % res)
    new_raw_to_file, res = rigid_fit([tuple(p) for p in raw_new],
                                     outline(find_universe(load_chap(), uid)["collision_bounds"]))
    if res > 0.005:
        sys.exit("new boundary inconsistent (%.3f m)" % res)
    migrate = lambda p: new_raw_to_file(old_to_raw(p))
    log = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rdir = os.path.join(STORE, room)
    os.makedirs(rdir, exist_ok=True)
    old_outline = [tuple(p) for p in snap["file"]]
    previous_saved = False
    for lay in sorted(os.listdir(rdir)):
        p = os.path.join(rdir, lay, "layout.json")
        if not os.path.isfile(p):
            continue
        d = json.load(open(p))
        if str(d.get("universeID")) != str(snap["universeID"]):
            continue
        if same_outline(outline(d["universe"]["collision_bounds"]), old_outline):
            previous_saved = True
        shutil.copy2(p, p + ".%s.bak" % stamp)
        d["universe"]["collision_bounds"] = quads([migrate(pt) for pt in outline(d["universe"]["collision_bounds"])])
        d["universeID"] = uid
        json.dump(d, open(p, "w"), indent=2)
        log.append("moved %s" % lay)
    u_new = find_universe(load_chap(), uid)
    if not previous_saved:
        prev = dict(u_new)
        prev["collision_bounds"] = quads([migrate(pt) for pt in old_outline])
        d = os.path.join(rdir, "previous-" + stamp)
        os.makedirs(d, exist_ok=True)
        json.dump({"name": "Previous boundary (%s)" % time.strftime("%H:%M"), "room": room, "universeID": uid,
                   "universe": prev}, open(os.path.join(d, "layout.json"), "w"), indent=2)
        log.append("kept previous boundary as previous-" + stamp)
    layout = layout or "%s/new-%s" % (room, stamp)
    d = layout_dir(layout)
    os.makedirs(d, exist_ok=True)
    json.dump({"name": name or "New layout (%s)" % time.strftime("%H:%M"), "room": room, "universeID": uid,
               "saved_from": u_new.get("time"), "universe": u_new},
              open(os.path.join(d, "layout.json"), "w"), indent=2)
    log.append("saved %s (%d walls)" % (layout, len(u_new["collision_bounds"])))
    return "; ".join(log)


def cmd_capture(a):
    print(capture(a.layout, a.name))


def cmd_rename(a):
    src, dst = layout_dir(a.layout), layout_dir(a.new)
    if a.layout.split("/")[0] != a.new.split("/")[0]:
        sys.exit("rename within the same room")
    if os.path.exists(dst):
        sys.exit("%s already exists" % a.new)
    os.rename(src, dst)
    p = os.path.join(dst, "layout.json")
    d = json.load(open(p))
    d["name"] = a.name or a.new
    json.dump(d, open(p, "w"), indent=2)
    print("renamed to %s (%s)" % (a.new, d["name"]))


# ----------------------------------------------------- floor bounds / seated mode

FLOOR = ("collisionBounds", "CollisionBoundsGroundPerimeterOn")  # "Always show floor bounds"
NO_CHAPERONE = ("steamvr", "disableChaperone")  # stops the camera kicking in outside the boundary
SEATED = os.path.join(STORE, ".seated.json")
SEATED_AUTO_OFF = 15 * 60  # headset off this long (or SteamVR restart) ends seated mode


def seated_state():
    try:
        return json.load(open(SEATED))
    except (OSError, ValueError):
        return {"on": False}


def set_seated(on, vr=None):
    """Seated mode on: no camera outside the boundary, always-on floor lines hidden.
    Off: both back to how they were."""
    own = vr is None
    vr = vr or OpenVR()
    try:
        st = seated_state()
        if on and not st.get("on"):
            prev_floor = vr.get_bool(*FLOOR)
            vr.set_bool(*NO_CHAPERONE, True)
            vr.set_bool(*FLOOR, False)
            st = {"on": True, "prev_floor": prev_floor, "since": time.time()}
        elif not on and st.get("on"):
            vr.set_bool(*NO_CHAPERONE, False)
            vr.set_bool(*FLOOR, st.get("prev_floor", True))
            st = {"on": False}
        elif not on and vr.get_bool(*NO_CHAPERONE):  # e.g. left on by hand: make sure it's off
            vr.set_bool(*NO_CHAPERONE, False)
        json.dump(st, open(SEATED, "w"))
        return "seated mode %s" % ("on: no camera outside the boundary" if st["on"] else "off: boundary back to normal")
    finally:
        if own:
            vr.close()


def cmd_seated(a):
    if a.state == "status":
        print("seated mode", "on" if seated_state().get("on") else "off")
        return
    on = (not seated_state().get("on")) if a.state == "toggle" else a.state == "on"
    print(set_seated(on))


def cmd_floor(a):
    vr = OpenVR()
    try:
        cur = vr.get_bool(*FLOOR)
        if a.state != "status":
            new = (not cur) if a.state == "toggle" else a.state == "on"
            if seated_state().get("on"):
                # remember it for when seated mode ends instead of fighting it now
                st = seated_state(); st["prev_floor"] = new; json.dump(st, open(SEATED, "w"))
                print("floor bounds will be %s after seated mode" % ("always on" if new else "near only"))
                return
            vr.set_bool(*FLOOR, new)
            cur = new
        print("floor bounds", "always on" if cur else "near only")
    finally:
        vr.close()


WATCHLOG = os.path.join(STORE, ".watch.log")
SLEEP_MARK = os.path.join(STORE, ".asleep-since")


def cmd_auto(a):
    """Called by playspace-watch on SteamVR log events. Never raises; logs to .watch.log."""
    def note(msg):
        with open(WATCHLOG, "a") as f:
            f.write("%s %s: %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), a.event, msg))
    try:
        if a.event == "sleep":
            if not os.path.exists(SLEEP_MARK):
                open(SLEEP_MARK, "w").write(str(time.time()))
            return
        if a.event == "boot":
            for _ in range(12):  # SteamVR may still be starting
                try:
                    if seated_state().get("on"):
                        note("SteamVR started: " + set_seated(False))
                    break
                except (RuntimeError, SystemExit, OSError):
                    time.sleep(5)
            return
        if a.event == "session":
            if os.path.exists(SLEEP_MARK):
                slept = time.time() - float(open(SLEEP_MARK).read() or 0)
                os.remove(SLEEP_MARK)
                if slept >= SEATED_AUTO_OFF and seated_state().get("on"):
                    note("headset was off %d min: %s" % (slept // 60, set_seated(False)))
            time.sleep(3)  # let relocalization settle
            note(take_snapshot())
        elif a.event == "start":
            try:
                note(take_snapshot())
            except SystemExit as e:  # Valve may already have cleared the live outline
                note("kept earlier snapshot (%s)" % e)
        elif a.event == "accept":
            for attempt in range(4):
                time.sleep(2)
                try:
                    note(capture())
                    break
                except SystemExit as e:
                    err = str(e)
                    if "tracking restarted" in err or "no snapshot" in err:
                        note("NOT saved: " + err)
                        break
            else:
                note("NOT saved: " + err)
            try:
                note(take_snapshot())
            except SystemExit as e:
                note("post-capture snapshot failed (%s)" % e)
    except SystemExit as e:
        note("failed: %s" % e)
    except Exception as e:  # never crash the watcher
        note("error: %r" % (e,))


def main():
    p = argparse.ArgumentParser(prog="playspace")
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("list").set_defaults(fn=cmd_list)
    s.add_parser("status").set_defaults(fn=cmd_status)
    sp = s.add_parser("save"); sp.add_argument("layout"); sp.add_argument("--name"); sp.set_defaults(fn=cmd_save)
    ap = s.add_parser("apply"); ap.add_argument("layout"); ap.add_argument("--force", action="store_true"); ap.set_defaults(fn=cmd_apply)
    mk = s.add_parser("mark"); mk.add_argument("--clear", action="store_true"); mk.set_defaults(fn=cmd_mark)
    ct = s.add_parser("cut"); ct.add_argument("base"); ct.add_argument("new"); ct.add_argument("--name")
    ct.add_argument("--margin", type=float, default=0.10); ct.set_defaults(fn=cmd_cut)
    sn = s.add_parser("snapshot"); sn.add_argument("room", nargs="?"); sn.set_defaults(fn=cmd_snapshot)
    cp = s.add_parser("capture"); cp.add_argument("layout", nargs="?"); cp.add_argument("--name"); cp.set_defaults(fn=cmd_capture)
    rn = s.add_parser("rename"); rn.add_argument("layout"); rn.add_argument("new"); rn.add_argument("--name"); rn.set_defaults(fn=cmd_rename)
    au = s.add_parser("auto"); au.add_argument("event", choices=["session", "start", "accept", "sleep", "boot"]); au.set_defaults(fn=cmd_auto)
    se = s.add_parser("seated"); se.add_argument("state", choices=["on", "off", "toggle", "status"]); se.set_defaults(fn=cmd_seated)
    fl = s.add_parser("floor"); fl.add_argument("state", choices=["on", "off", "toggle", "status"]); fl.set_defaults(fn=cmd_floor)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
