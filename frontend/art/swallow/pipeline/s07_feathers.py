"""Step 7: wings, tail and body contour feathers, built from the feather atlas.

Wing kinematics (left wing; the right wing mirrors it):
  shoulder S -> humerus -> elbow E -> forearm -> wrist W -> hand -> hand tip T.
Folded joints come from the photo (side view) with depth from the body surface; spread joints are a
horizontal extended wing. Each feather sits at a fixed point on its bone (same offset in every pose) and
only its fan angle phi changes (folded vs spread), so every card stays rigidly attached to one bone.
phi is measured from the bone axis towards the trailing edge, in the wing plane (bone X/Y, Z = dorsal).

Stacking (body outwards when folded, dorsal when spread): primaries P9..P1, secondaries S1..S6,
tertials S7..S9, primary/greater/median/lesser coverts, alula.

Swallow wing: nine long primaries on a long hand, short secondaries; folded, the primaries cross over
the tail and reach the inner tail tip; spread, the hand sweeps back into a long pointed blade.
The atlas is already in barn swallow colours, so scan feathers are untinted (WHITE).
"""
import json
import math
import os

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree
from mathutils import Matrix, Vector

import swlib as bt
import swshape as bs

MM = bt.MM
D4 = np.diag([-1.0, 1.0, 1.0, 1.0])  # mirror across the bird's midplane (applied as D @ F @ D)
BUILD = bt.BUILD
WING_JSON = os.path.join(BUILD, "wing_rest.json")

# Folded wing joints on the side photo (half-res px) and how far they sit inside the body surface (mm):
# shoulder on the upper back, elbow tucked back under the tertials, wrist at the side of the breast,
# hand tip aimed along the folded primaries at the wing tip (~805, 530 on the photo).
FOLD_PX = {"S": (402, 205), "E": (430, 270), "W": (342, 246), "T": (437, 305)}
INSET = {"S": 4.0, "E": 2.6, "W": 1.4, "T": 1.2}
CLEAR = 0.7  # mm between body surface and the innermost feather
# Folded secondaries / primaries turned down a little (deg, in the fold plane): the closed wing's upper
# edge then follows the side photo's back line instead of standing proud of the mantle and rump
# (checked with tools/photomatch.py); the spread angles are unchanged.
FOLD_SEC_DPHI = -10.0
FOLD_PRI_DPHI = -2.0
LAYER_FOLD, LAYER_SPREAD = 0.12, 0.06  # mm per stacking layer
ARM_BONES = (("humerus", "S", "E"), ("forearm", "E", "W"), ("hand", "W", "T"))
SPREAD_DIR = {"humerus": 12.0, "forearm": -14.0, "hand": 22.0}  # deg from lateral towards the tail (swept hand)
N_PRIMARIES = 9  # hirundines: nine functional primaries (the tenth is a vestige hidden under the coverts)
# Folded, the long primaries run back over the flank and rump and the wing tips meet above the tail:
# each folded feather is turned in at its root (tuck) and curved (bend) to lie on the body; past the
# body the points stop at the midline gap.
FOLD_TIP_X_MM = 0.6  # left / right tips meet over the tail without passing through each other
TUCK_SAMPLES = (0.15, 0.3, 0.45, 0.6, 0.75, 0.9, 1.0)  # points along a folded feather kept on the body / tail
TUCK_LIMITS = (-12.0, 30.0)  # deg
ROOT_CLEAR_SAMPLES = (0.15, 0.3, 0.45)  # inner points a folded feather is lifted clear at (see conform_fit)
BEND_MAX = {"flight": 0.08, "covert": 0.08}  # card curvature (x length at the tip); spread wings keep it

# Spread wing depth (photos of gliding / flapping barn swallows): the flight feathers' tips are turned a
# little ventral (deg, more on the secondaries), so the trailing edge sits below the leading edge (camber),
# and the coverts step up in rows to a thick rounded leading edge (extra height when spread, mm).
SPREAD_DROOP = {"P": 2.5, "S": 6.0, "T": 4.0}
COVERT_ZS = {"PC": 0.5, "GC": 0.6, "MC": 1.1, "LC": (1.6, 2.1, 2.5), "AL": 1.6}
COVERT_CAMBER = 0.07  # coverts dome over the feathers under them
# Coverts on the forearm / hand ride on the nearest flight feather's bone, so they fan with the wing (on
# the arm bone they would keep their folded angle and stand off the spread wing); their rest card is
# placed so that the spread pose is exact (COVERT_SPREAD_FIT = 1) or between folded and spread.
COVERT_SPREAD_FIT = 0.5

WHITE = (1.0, 1.0, 1.0)


def _rgb_lin(c):
    return tuple(float(v) for v in bt.srgb_to_linear(np.asarray(c)))


BELLY_LIN = _rgb_lin((0.92, 0.90, 0.86))


def load_fits():
    if not os.path.exists(WING_JSON):
        return {}
    with open(WING_JSON, encoding="utf-8") as f:
        return json.load(f).get("fold_fit", {})


def feather_specs(fits=None):
    """Flight feathers and coverts of the left wing. fits: name -> (tuck deg, bend) that lay each folded
    feather on the body (build_wings measures them; s08 / s09 read them back from wing_rest.json)."""
    specs = _feather_specs()
    fits = load_fits() if fits is None else fits
    for sp in specs:
        tuck, bend, lift = fits.get(sp["name"], (0.0, 0.02 if sp["flight"] else 0.0, 0.0))
        sp["tuck"], sp["bend"], sp["lift0"] = float(tuck), float(bend), float(lift)
    return specs


def _feather_specs():
    specs = []
    P_S = [0.10, 0.21, 0.32, 0.43, 0.54, 0.65, 0.76, 0.88, 1.0]
    # spread: inner primaries fan towards the trailing edge, outer ones lie along the swept hand; the
    # steps stay small so the long narrow primaries overlap into a closed, pointed blade (no slots)
    P_PHI_S = [50, 42, 35, 28, 21, 15, 10, 6, 3]
    P_PHI_F = [7.5, 6.8, 6.1, 5.4, 4.7, 4.0, 3.2, 2.4, 1.2]
    for i in range(N_PRIMARIES):
        specs.append(dict(name="P%d" % (i + 1), sprite="H%d" % (i + 1), parent="hand", s=P_S[i],
                          phi_f=P_PHI_F[i] + FOLD_PRI_DPHI, phi_s=P_PHI_S[i], layer=N_PRIMARIES - 1 - i, lead=0.0,
                          bone="P%d" % (i + 1), tint=WHITE, flight=True, droop=SPREAD_DROOP["P"]))
    S_S = [0.94, 0.79, 0.64, 0.49, 0.34, 0.19]
    for i in range(6):
        specs.append(dict(name="S%d" % (i + 1), sprite="A%d" % (i + 1), parent="forearm", s=S_S[i],
                          phi_f=170.5 + i + FOLD_SEC_DPHI, phi_s=96.0 - 0.5 * i, layer=9 + i, lead=0.0,
                          bone="S%d" % (i + 1), tint=WHITE, flight=True, droop=SPREAD_DROOP["S"]))
    for name, sprite, parent, s, pf, ps, layer in (
        ("S7", "A7", "forearm", 0.06, 176.0 + FOLD_SEC_DPHI, 99.0, 15),
        ("S8", "A8", "humerus", 0.93, 30.0, 110.0, 16),
        ("S9", "A9", "humerus", 0.82, 34.0, 118.0, 17),
    ):
        specs.append(dict(name=name, sprite=sprite, parent=parent, s=s, phi_f=pf, phi_s=ps, layer=layer,
                          lead=0.0, bone=name, tint=WHITE, flight=True, droop=SPREAD_DROOP["T"]))
    flights = {sp["name"]: sp for sp in specs}
    # primary coverts: one per primary, exactly following it
    for i in range(N_PRIMARIES):
        p = flights["P%d" % (i + 1)]
        specs.append(dict(name="PC%d" % (i + 1), sprite="HD%d" % (1 + i % 8), parent="hand", s=p["s"],
                          phi_f=p["phi_f"] - 0.5, phi_s=p["phi_s"] - 0.5, layer=18 + (8 - i) * 0.12, lead=0.6,
                          bone=p["bone"], tint=WHITE, length=17.0 - 0.5 * abs(i - 4), flight=False, zs=COVERT_ZS["PC"]))
    # greater coverts: one per secondary / tertial, aligned with it, ~40% of its length
    for j, key in enumerate(["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9"]):
        f = flights[key]
        specs.append(dict(name="GC%d" % (j + 1), sprite="GC%d" % (1 + j % 9), parent=f["parent"], s=f["s"],
                          phi_f=f["phi_f"] - 1.0, phi_s=f["phi_s"] - 1.0, layer=19.5 + j * 0.12, lead=0.45,
                          bone=f["bone"], tint=WHITE, length=16.5 if j < 6 else (15.0, 13.5, 12.0)[j - 6], flight=False,
                          zs=COVERT_ZS["GC"]))

    def sec_phi(s):
        f = np.clip((0.94 - s) / 0.75, 0.0, 1.0)
        return 170.5 + 5.0 * f + FOLD_SEC_DPHI, 96.0 - 2.5 * f

    # median coverts: a tidy row of real covert feathers above the greater coverts
    for k in range(8):
        s = 0.17 + 0.74 * k / 7
        pf, ps = sec_phi(s)
        specs.append(dict(name="MC%d" % (k + 1), sprite="GC%d" % (9 - k), parent="forearm", s=s,
                          phi_f=pf - 4.0, phi_s=ps - 6.0, layer=21.0 + k * 0.1, lead=2.9, bone="forearm",
                          tint=WHITE, length=10.0, flight=False, zs=COVERT_ZS["MC"]))
    # lesser coverts: two rows of small scanned coverts along the forearm, then a row of small marginal
    # coverts on the leading edge (no patagium is modelled: spread, the rows step up from the greater
    # coverts to the rounded leading edge, as on photos of spread swallow wings)
    for row, (lead, ln, pf0, ps0) in enumerate(((1.4, 7.5, 150.0, 82.0), (2.4, 6.5, 142.0, 74.0), (3.3, 5.0, 136.0, 64.0))):
        for k in range(14):
            s = 0.05 + 0.9 * (k + 0.5 * row) / 14
            specs.append(dict(name="LCf%d_%d" % (row, k), sprite="HD%d" % (1 + (k + 3 * row) % 8), parent="forearm", s=s,
                              phi_f=pf0, phi_s=ps0, layer=22.2 + row * 0.5 + k * 0.03, lead=lead, bone="forearm",
                              tint=WHITE, length=ln, width=ln * 0.42, flight=False, zs=COVERT_ZS["LC"][row]))
    # alula: three small feathers at the wrist along the leading edge
    for k, ln in enumerate((7.0, 8.5, 10.0)):
        specs.append(dict(name="AL%d" % (k + 1), sprite="HD%d" % (6 + k), parent="hand", s=0.02 + 0.03 * k,
                          phi_f=-4.0 + k, phi_s=-8.0 + 2 * k, layer=23.4 + k * 0.1, lead=0.6,
                          bone="hand", tint=WHITE, length=ln, flight=False, zs=COVERT_ZS["AL"]))
    return specs


# ---------------------------------------------------------------- geometry helpers


def _norm(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def frame(origin, y_axis, z_hint):
    y = _norm(y_axis)
    z = np.asarray(z_hint, float) - np.dot(z_hint, y) * y
    z = _norm(z)
    x = np.cross(y, z)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = x, y, z, origin
    return M


def _body_bvh():
    body = bpy.data.objects["SW_Body"]
    dg = bpy.context.evaluated_depsgraph_get()
    return BVHTree.FromObject(body, dg, deform=False)  # rest shape: the body is skinned once s08 has run


def fold_joints():
    """Folded left-wing joint positions (m) and fold-plane normal from the body surface."""
    bvh = _body_bvh()
    pts, nrms = {}, []
    for key, (px, py) in FOLD_PX.items():
        y, z = bs.half_to_bl(px, py)
        hit, nrm, _i, _d = bvh.ray_cast(Vector((0.08, float(y), float(z))), Vector((-1, 0, 0)))
        if hit is None:
            raise RuntimeError("no body surface at wing joint %s" % key)
        pts[key] = np.array([hit.x - INSET[key] * MM, y, z])
        nrms.append(np.array(nrm))
    n_f = _norm(np.mean(nrms, axis=0))
    return pts, n_f


def arm_frames(pts, n_f):
    """Folded and spread 4x4 frames for humerus / forearm / hand (left wing)."""
    folded, spread = {}, {}
    lengths = {}
    for name, a, b in ARM_BONES:
        folded[name] = frame(pts[a], pts[b] - pts[a], n_f)
        lengths[name] = float(np.linalg.norm(pts[b] - pts[a]))
    start = pts["S"].copy()
    for name, _a, _b in ARM_BONES:
        ang = math.radians(SPREAD_DIR[name])
        d = np.array([math.cos(ang), math.sin(ang), 0.0])
        spread[name] = frame(start, d, (0, 0, 1))
        start = start + d * lengths[name]
    return folded, spread, lengths


def load_arm():
    """Folded / spread arm frames and bone lengths saved by build_wings (no raycasts)."""
    with open(WING_JSON, encoding="utf-8") as f:
        data = json.load(f)
    pts = {k: np.array(v) for k, v in data["joints"].items()}
    return arm_frames(pts, np.array(data["fold_normal"]))


def feather_length_mm(meta, spec):
    return spec.get("length") or meta["feathers"][spec["sprite"]]["h_mm"]


def _inset_along(spec, s):
    a, b = {"humerus": ("S", "E"), "forearm": ("E", "W"), "hand": ("W", "T")}[spec]
    return INSET[a] + (INSET[b] - INSET[a]) * s


def feather_frame(bone_frame, length, spec, state):
    """World frame of a feather (Y along the feather, Z dorsal) for a given parent bone frame."""
    return feather_frame_fan(bone_frame, length, spec, 0.0 if state == "folded" else 1.0)


def feather_frame_fan(bone_frame, length, spec, fan, extra_phi=0.0):
    """Feather frame for a fan factor between 0 (folded) and 1 (spread). The fold fit lifts the root out
    of the body and turns the feather towards it (about its own cross axis); both fade as the wing opens."""
    phi = math.radians(spec["phi_f"] + (spec["phi_s"] - spec["phi_f"]) * fan + extra_phi)
    layer_mm = LAYER_FOLD + (LAYER_SPREAD - LAYER_FOLD) * fan
    z_fold = _inset_along(spec["parent"], spec["s"]) + CLEAR + spec.get("lift0", 0.0)
    z0 = z_fold + (0.35 + spec.get("zs", 0.0) - z_fold) * fan
    off = np.array([spec["lead"] * MM, spec["s"] * length, (z0 + spec["layer"] * layer_mm) * MM, 1.0])
    R = bone_frame[:3, :3]
    origin = (bone_frame @ off)[:3]
    y = R @ np.array([-math.sin(phi), math.cos(phi), 0.0])
    z = R[:, 2]
    tau = math.radians(spec.get("tuck", 0.0)) * (1.0 - fan)
    tau += math.radians(spec.get("droop", 0.0)) * fan
    if tau:
        y, z = y * math.cos(tau) - z * math.sin(tau), z * math.cos(tau) + y * math.sin(tau)
    return frame(origin, y, z)


def _surface_x(bvh, p):
    hit, _n, _i, _d = bvh.ray_cast(Vector((0.08, float(p[1]), float(p[2]))), Vector((-1, 0, 0)))
    return None if hit is None else hit.x


def conform_fit(F, L, spec, bvh):
    """(tuck deg, bend, root lift mm) laying a folded feather on the body. A root inside the body (the
    straight arm bones run under the curved shoulder) is first lifted out to its clearance. Then a point
    at fraction t moves in by about L (t sin(tuck) + t^2 bend); take the pair that brings the tip in
    furthest while no sampled point sinks below the body surface (+ its layer clearance). Past the
    body (over the tail) the points stop at the midline gap."""
    o, y, z = F[:3, 3].copy(), F[:3, 1], F[:3, 2]
    clear = (CLEAR + spec["layer"] * LAYER_FOLD) * MM
    xs = _surface_x(bvh, o)
    lift = max(0.0, (xs + clear - o[0]) / max(z[0], 0.3)) if xs is not None else 0.0
    # the inner part of the feather lies over the widest part of the flank: lift the whole feather clear of
    # it (parallel) rather than angling it outward, which would splay the tips away from the narrow rump
    for t in ROOT_CLEAR_SAMPLES:
        xt = _surface_x(bvh, o + t * L * y)
        if xt is not None:
            lift = max(lift, (xt + clear - (o + t * L * y)[0]) / max(z[0], 0.3))
    o = o + z * lift
    ts = np.array(TUCK_SAMPLES)
    g = np.empty(len(ts))
    for k, t in enumerate(ts):
        p = o + t * L * y
        hit, _n, _i, _d = bvh.ray_cast(Vector((0.08, float(p[1]), float(p[2]))), Vector((-1, 0, 0)))
        x_des = (hit.x + clear) if hit is not None else (FOLD_TIP_X_MM + spec["layer"] * LAYER_FOLD) * MM
        g[k] = (p[0] - x_des) / L  # room to move in, in feather lengths
    lo, hi = (math.sin(math.radians(d)) for d in TUCK_LIMITS)
    best = None
    for b in np.linspace(0.0, BEND_MAX["flight" if spec["flight"] else "covert"], 13):
        s = float(np.clip(np.min((g - ts * ts * b) / ts), lo, hi))
        margin = float(np.min(g - ts * s - ts * ts * b))
        score = (s + b) if margin >= -1e-4 else margin - 1.0
        if best is None or score > best[0] + 1e-9:
            best = (score, s, b)
    _score, s, b = best
    return round(math.degrees(math.asin(s)), 3), round(float(b), 4), round(lift / MM, 3)


# ---------------------------------------------------------------- cards


def card_mesh(F, L, W, uv, mirror_u, segs_l=6, segs_w=2, camber=0.05, bend=0.025, lift=0.0):
    """Feather card in frame F: root at origin, along +Y, across X, normal +Z."""
    u0, v0, u1, v1 = uv
    verts, uvs = [], []
    for i in range(segs_l + 1):
        t = i / segs_l
        y = t * L
        zl = -bend * L * t * t + lift * L * t * (1 - 0.55 * t)
        for j in range(segs_w + 1):
            s = j / segs_w
            x = (s - 0.5) * W
            z = zl + camber * W * (1 - (2 * s - 1) ** 2)
            verts.append((F @ np.array([x, y, z, 1.0]))[:3])
            uu = u1 - (u1 - u0) * s if mirror_u else u0 + (u1 - u0) * s
            uvs.append((uu, v0 + (v1 - v0) * t))
    faces = []
    for i in range(segs_l):
        for j in range(segs_w):
            a = i * (segs_w + 1) + j
            faces.append((a, a + 1, a + segs_w + 2, a + segs_w + 1))
    return np.array(verts), faces, uvs


class CardBuilder:
    def __init__(self, meta):
        self.meta = meta
        self.V, self.F, self.UV, self.COL, self.GROUP = [], [], [], [], []
        self.n = 0

    def add(self, F, sprite, tint, bone, length=None, width=None, **kw):
        info = self.meta["feathers"][sprite]
        L = (length if length else info["h_mm"]) * MM
        if width:
            W = width * MM
        else:
            W = info["w_mm"] * MM * (L / (info["h_mm"] * MM) if length else 1.0)
        v, f, uv = card_mesh(F, L, W, info["uv"], mirror_u=(info["narrow"] == "L"), **kw)
        self.V.append(v)
        self.F.extend(tuple(i + self.n for i in face) for face in f)
        loops = [uv[i] for face in f for i in face]
        self.UV.extend(loops)
        self.COL.append(np.tile(np.array([*tint, 1.0]), (len(v), 1)))
        self.GROUP.extend([bone] * len(v))
        self.n += len(v)

    def build(self, name, material, mirror_x=False, rename=None):
        V = np.vstack(self.V)
        F = list(self.F)
        UV = list(self.UV)
        groups = list(self.GROUP)
        if mirror_x:
            V = V * np.array([-1.0, 1.0, 1.0])
            F = [tuple(reversed(face)) for face in F]
            # reversed faces need their loop UVs reversed too
            UV2, k = [], 0
            for face in self.F:
                loops = UV[k : k + len(face)]
                UV2.extend(reversed(loops))
                k += len(face)
            UV = UV2
        if rename:
            groups = [rename(g) for g in groups]
        ob = bt.mesh_object(name, V, F, uvs=np.array(UV))
        me = ob.data
        attr = me.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
        attr.data.foreach_set("color", np.vstack(self.COL).astype(np.float32).ravel())
        me.color_attributes.active_color = attr
        for g in sorted(set(groups)):
            vg = ob.vertex_groups.new(name=g)
            idx = [i for i, gg in enumerate(groups) if gg == g]
            vg.add(idx, 1.0, "REPLACE")
        bt.assign(ob, material)
        return ob


# ---------------------------------------------------------------- wings


def build_wings(meta, material):
    pts, n_f = fold_joints()
    folded, spread, lengths = arm_frames(pts, n_f)
    specs = feather_specs(fits={})
    bvh = _body_bvh()
    fits = {}
    for sp in specs:
        sp["tuck"], sp["lift0"] = 0.0, 0.0
        F0 = feather_frame(folded[sp["parent"]], lengths[sp["parent"]], sp, "folded")
        fits[sp["name"]] = conform_fit(F0, feather_length_mm(meta, sp) * MM, sp, bvh)
        sp["tuck"], sp["bend"], sp["lift0"] = fits[sp["name"]]
    cb = CardBuilder(meta)
    for sp in specs:
        F = feather_frame(folded[sp["parent"]], lengths[sp["parent"]], sp, "folded")
        bone = sp["bone"]
        if not sp["flight"] and bone in ("forearm", "hand"):
            F, bone = _covert_on_flight_bone(sp, specs, folded, spread, lengths, F)
        kw = dict(camber=0.05, bend=sp["bend"]) if sp["flight"] else dict(camber=COVERT_CAMBER, bend=sp["bend"], lift=0.0)
        cb.add(F, sp["sprite"], sp["tint"], bone + ".L", length=sp.get("length"), width=sp.get("width"), **kw)
    left = cb.build("SW_Wing_L", material)
    right = cb.build("SW_Wing_R", material, mirror_x=True, rename=lambda g: g[:-2] + ".R")
    with open(WING_JSON, "w", encoding="utf-8") as f:
        json.dump({"joints": {k: v.tolist() for k, v in pts.items()}, "fold_normal": n_f.tolist(),
                   "lengths": lengths, "fold_fit": {k: list(v) for k, v in sorted(fits.items())}}, f, indent=1)
    return left, right


def _mat_blend(A, B, t):
    qa = Matrix(A[:3, :3].tolist()).to_quaternion()
    qb = Matrix(B[:3, :3].tolist()).to_quaternion()
    M = np.eye(4)
    M[:3, :3] = np.array(qa.slerp(qb, t).to_matrix())
    M[:3, 3] = A[:3, 3] * (1 - t) + B[:3, 3] * t
    return M


def _covert_on_flight_bone(sp, specs, folded, spread, lengths, F_fold):
    """Rest card and bone for a covert on the forearm / hand: the flight feather of the same bone rooted
    nearest to it carries it, and the rest card is placed so that, carried by that feather, the covert
    lands on its own spread frame (blended with its folded frame by COVERT_SPREAD_FIT)."""
    par = sp["parent"]
    cand = [f for f in specs if f["flight"] and f["parent"] == par]
    B = min(cand, key=lambda f: abs(f["s"] - sp["s"]))
    L = lengths[par]
    B_fold = feather_frame(folded[par], L, B, "folded")
    B_spread = feather_frame(spread[par], L, B, "spread")
    F_spread = feather_frame(spread[par], L, sp, "spread")
    F_fit = B_fold @ np.linalg.inv(B_spread) @ F_spread
    return _mat_blend(F_fold, F_fit, COVERT_SPREAD_FIT), B["bone"]


# ---------------------------------------------------------------- tail

TAIL_BASE_PX = (553.0, 418.0)  # middle of the tail-base cut (s03_body.TAIL_CUT)
TAIL_TIP_PX = (785.0, 580.0)  # closed tail tip on the photo (under the crossed wing tips)
TAIL_RAISE_DEG = 4.0  # carry the tail a touch higher than the photo, in line with the body
# barn swallow rectrices (mm), central pair S1 .. outer streamers S6 (scan sprites are rescaled to these)
TAIL_MM = [42.0, 44.0, 46.0, 49.0, 55.0, 90.0]


def tail_frame():
    """Tail base frame: Y along the tail, Z dorsal, X to the bird's left."""
    y0, z0 = bs.half_to_bl(*TAIL_BASE_PX)
    y1, z1 = bs.half_to_bl(*TAIL_TIP_PX)
    dy, dz = y1 - y0, z1 - z0
    a = math.radians(TAIL_RAISE_DEG)
    d = np.array([0.0, dy * math.cos(a) - dz * math.sin(a), dy * math.sin(a) + dz * math.cos(a)])
    up = np.array([0.0, -d[2], d[1]])
    return frame(np.array([0.0, y0, z0]), d, up)


def rectrix_frame(T, i, side, fan_deg_per=1.3, roll_deg_per=3.0):
    """Rectrix i (1 = central) on side (+1 left / -1 right) in tail frame T.

    Outer feathers sit lower and roll outward-down, giving the closed tail a shallow roof profile; the
    outer pair angles out a little more so the streamers separate into the deep fork.
    """
    off = np.array([side * (0.35 + (i - 1) * 0.75) * MM, -1.5 * MM, -(i - 1) * 0.24 * MM, 1.0])
    ang = math.radians(side * ((i - 1) * fan_deg_per + (2.2 if i == 6 else 0.0)))
    R = T[:3, :3]
    y = R @ np.array([math.sin(ang), math.cos(ang), 0.0])
    F = frame((T @ off)[:3], y, R[:, 2])
    rho = math.radians(side * (i - 1) * roll_deg_per)
    c, s = math.cos(rho), math.sin(rho)
    roll = np.array([[c, 0, s, 0], [0, 1, 0, 0], [-s, 0, c, 0], [0, 0, 0, 1]])
    return F @ roll


UNDERTAIL_CARDS = True


def rectrix_mm(meta, i):
    return TAIL_MM[i - 1] if TAIL_MM else meta["feathers"]["S%d" % i]["h_mm"]


STREAMER_DROOP = 0.03  # the long outer streamers trail a little below the tail plane (they rose as spikes edge-on)


def build_tail(meta, material):
    T = tail_frame()
    cb = CardBuilder(meta)
    for side, sfx in ((1, ".L"), (-1, ".R")):
        for i in range(1, 7):
            F = rectrix_frame(T, i, side)
            if side < 0:
                F = F @ np.diag([-1.0, 1.0, 1.0, 1.0])  # mirror the card so the outer vane faces outwards
            cb.add(F, "S%d" % i, WHITE, "R%d%s" % (i, sfx), length=rectrix_mm(meta, i), camber=0.03,
                   bend=STREAMER_DROOP if i == 6 else -0.01, segs_l=10 if i == 6 else 6)
    # coverts over and under the tail base: glossy blue-black uppertail coverts (scanned greater
    # coverts), white undertail coverts reaching well down the closed tail
    R = T[:3, :3]
    for k in range(7):
        x = (k - 3) * 1.7 * MM
        up = R[:, 2]
        F = frame((T @ np.array([x, -5.5 * MM, 1.1 * MM, 1.0]))[:3], R[:, 1] + up * 0.10 + R[:, 0] * x * 12, up)
        cb.add(F, "GC%d" % (1 + k), WHITE, "tail", length=13.0 - abs(k - 3) * 0.8, width=6.2, camber=0.10, lift=0.03)
        if not UNDERTAIL_CARDS:
            continue
        xu = (k - 3) * 1.1 * MM
        F = frame((T @ np.array([xu, -6.5 * MM, -1.8 * MM, 1.0]))[:3], R[:, 1] - up * 0.18 + R[:, 0] * xu * 6, -up)
        cb.add(F, "C%d" % ((k + 4) % 8), BELLY_LIN, "tail", length=12.0 - abs(k - 3) * 0.7, width=6.0, camber=0.10, lift=0.05)
    return cb.build("SW_Tail", material), T


# ---------------------------------------------------------------- body contour feathers

CONTOUR_COUNT = 3600  # candidates; only those in the flank-over-wing and vent zones are kept
WING_NEAR_MM = 4.0
FACE_RINGS, HEAD_RINGS = 20, 30
CONTOUR_MM = [1.1, 1.3, 1.5, 1.6, 1.8, 2.2, 2.8, 3.8, 4.8, 5.6, 6.2, 6.4, 5.8, 5.2]  # length by landmark ring


def transfer_normals(ob, source, k=4, only=None):
    """Give cards the smooth normals of the surface they lie on, so they shade as plumage, not plates."""
    from mathutils.kdtree import KDTree

    src = bt.object_verts(source)
    sn = np.empty(len(source.data.vertices) * 3, np.float32)
    source.data.vertices.foreach_get("normal", sn)
    sn = sn.reshape(-1, 3).astype(np.float64)
    idx_ok = np.arange(len(src)) if only is None else np.nonzero(only)[0]
    kd = KDTree(len(idx_ok))
    for j, i in enumerate(idx_ok):
        kd.insert(src[i], j)
    kd.balance()
    co = bt.object_verts(ob)
    out = np.zeros_like(co)
    for vi, p in enumerate(co):
        acc = np.zeros(3)
        for _c, j, dist in kd.find_n(p, k):
            acc += sn[idx_ok[j]] / (dist + 1e-5)
        out[vi] = acc / np.linalg.norm(acc)
    ob.data.normals_split_custom_set_from_vertices([tuple(n) for n in out])


SCAP_PX = [(392, 192), (404, 204), (416, 216), (429, 229), (442, 242), (455, 255)]  # mantle edge over the wing
SCAP_BACK_DEG = 42.0  # the mantle slopes down the upright body
SCAP_TINT = 0.85  # a touch darker than the wing's scans, like the mantle around them
SCAP_GLOSS = 0.3  # of the feathers' blue gloss


def build_scapulars(meta, material):
    """Glossy blue-black scapulars (scanned coverts, already in swallow colours) on both shoulders, lying
    over the top edge of the folded wing."""
    bvh = _body_bvh()
    cb = CardBuilder(meta)
    back = np.array([0.0, math.cos(math.radians(SCAP_BACK_DEG)), -math.sin(math.radians(SCAP_BACK_DEG))])
    rng = np.random.default_rng(5)
    for k, (px, py) in enumerate(SCAP_PX):
        y, z = bs.half_to_bl(px, py)
        hit, nrm, _i, _d = bvh.ray_cast(Vector((0.08, float(y), float(z))), Vector((-1, 0, 0)))
        if hit is None:
            continue
        p, n = np.array(hit), np.array(nrm)
        d = back - n * (back @ n)
        L = (10.0, 11.5, 12.5, 12.5, 11.5, 10.0)[k]
        F = frame(p + n * 0.3 * MM, d, n)
        tint = tuple(float(c) for c in np.ones(3) * SCAP_TINT * (0.92 + 0.08 * rng.random()))  # vertex colours stay <= 1
        for M in (F, D4 @ F @ D4):
            cb.add(M, "GC%d" % (1 + (k * 2) % 9), tint, "chest", length=L, width=L * 0.5, segs_l=3, segs_w=2,
                   camber=0.04, bend=0.0, lift=0.0)
    ob = cb.build("SW_Scapulars", _scapular_material(material))
    transfer_normals(ob, bpy.data.objects["SW_Body"])
    return ob


def _scapular_material(feathers):
    """The feather material with less blue gloss: the scapulars' cards lie flat along the mantle, and with the
    wings spread their full gloss reads as one bare, pale-blue sheet among the back's small matt feathers."""
    mat = feathers.copy()
    mat.name = "SW_Scapular_Feathers"
    for n in mat.node_tree.nodes:
        if n.type == "MATH" and n.operation == "MULTIPLY":
            n.inputs[1].default_value *= SCAP_GLOSS
    return mat


def build_trousers(meta, material, per_leg=26):
    """Belly-coloured feathers clothing each feathered tibia."""
    import s04_parts as parts

    belly = np.array(_rgb_lin((0.90, 0.88, 0.84)))
    rng = np.random.default_rng(9)
    cb = CardBuilder(meta)
    for side, sfx in ((1, ".L"), (-1, ".R")):
        leg = bpy.data.objects["SW_Leg" + ("_L" if side > 0 else "_R")]
        co = bt.object_verts(leg)
        part = np.empty(len(co), dtype=np.int32)
        leg.data.attributes["bt_part"].data.foreach_get("value", part)
        tib = np.nonzero(part == parts.PART_TIBIA)[0]
        hip = np.array([side * parts.HIP[0], parts.HIP[1], parts.HIP[2]]) * MM
        heel = np.array([side * parts.HEEL[0], parts.HEEL[1], parts.HEEL[2]]) * MM
        axis = _norm(heel - hip)
        for vi in rng.choice(tib, size=per_leg, replace=False):
            p = co[vi]
            t = (p - hip) @ axis
            radial = p - (hip + axis * t)
            if np.linalg.norm(radial) < 1e-9:
                continue
            n = _norm(radial)
            F = frame(p + n * 0.08 * MM, axis + n * 0.05, n)
            L = 2.8 + 1.1 * rng.random()
            tint = tuple(float(c) for c in belly * (0.95 + 0.08 * rng.random()))
            cb.add(F, "C%d" % rng.integers(0, 8), tint, "tibia" + sfx, length=L, width=L * 0.8, segs_l=3, segs_w=2,
                   camber=0.10, bend=0.0, lift=0.0)
    return cb.build("SW_Trousers", material)


def build_contours(meta, material, rng_seed=7):
    """Loose contour feathers only where real ones break the surface: flank feathers tucked over the
    folded wing's lower edge and the fluffy undertail / vent. Everywhere else the texture reads better."""
    import s03_body as sb
    import s05_plumage as spl
    from mathutils.kdtree import KDTree

    body = bpy.data.objects["SW_Body"]
    cls_map = np.load(os.path.join(sb.BUILD, "plumage_cls.npy"))
    Hc, Wc = cls_map.shape
    wing_pts = np.vstack([bt.object_verts(bpy.data.objects[n]) for n in ("SW_Wing_L", "SW_Wing_R")])
    kd = KDTree(len(wing_pts))
    for j, q in enumerate(wing_pts):
        kd.insert(Vector(q), j)
    kd.balance()
    data = np.load(os.path.join(sb.BUILD, "body_field.npz"))
    seg, n = int(data["seg"]), int(data["rings"])
    loop = 2 * seg
    co = bt.object_verts(body)
    grid = np.stack([co[i * loop : (i + 1) * loop] for i in range(n)])  # (n, loop, 3) full rings
    sizes = sb.ring_values(CONTOUR_MM)
    col_img = bt.image_np(bpy.data.images["SW_Body_Color"])[..., :3]  # row 0 = v 0
    H, W = col_img.shape[:2]
    vcoord = data["vcoord"]
    eye_y, eye_z = bs.half_to_bl(*bs.EYE_PX)
    rng = np.random.default_rng(rng_seed)
    # area weights per quad
    a = grid[:-1, :]
    b = np.roll(grid[:-1, :], -1, axis=1)
    c = np.roll(grid[1:, :], -1, axis=1)
    area = np.linalg.norm(np.cross(b - a, c - a), axis=2)
    ring_mid = np.arange(n - 1) + 0.5
    dens = 1.0 / np.maximum(np.interp(ring_mid, np.arange(n), sizes), 1.0) ** 1.6
    wgt = area * dens[:, None]
    wgt[: 3] = 0.0  # no cards on the bill stub
    flat = wgt.ravel() / wgt.sum()
    picks = rng.choice(len(flat), size=CONTOUR_COUNT, p=flat, replace=True)
    cb = CardBuilder(meta)
    placed = 0
    for idx in picks:
        i, k = divmod(int(idx), loop)
        if i < FACE_RINGS or (i < HEAD_RINGS and rng.random() < 0.5):
            continue  # head, face and throat stay texture-only (finest feathers); the neck gets few cards
        fi, fk = rng.random(), rng.random()
        k2 = (k + 1) % loop
        p = (grid[i, k] * (1 - fi) * (1 - fk) + grid[i + 1, k] * fi * (1 - fk) + grid[i, k2] * (1 - fi) * fk + grid[i + 1, k2] * fi * fk)
        if np.hypot(p[1] - eye_y, p[2] - eye_z) < 3.6 * MM and abs(abs(p[0]) - 0.008) < 0.006:
            continue
        v_root = float(np.interp(i + fi, np.arange(n), vcoord))
        u_root = min(max((k + fk) / seg if k < seg else (loop - (k + fk)) / seg, 0.0), 1.0)
        c = cls_map[min(int(v_root * Hc), Hc - 1), min(int(u_root * Wc), Wc - 1)]
        near_wing = kd.find(Vector(p))[2] < WING_NEAR_MM * MM
        if not (c == spl.UNDERTAIL or (c in (spl.FLANK, spl.BELLY) and near_wing)):
            continue
        along = (grid[i + 1, k] + grid[i + 1, k2]) / 2 - (grid[i, k] + grid[i, k2]) / 2
        around = (grid[i, k2] + grid[i + 1, k2]) / 2 - (grid[i, k] + grid[i + 1, k]) / 2
        nrm = np.cross(around, along)
        if np.linalg.norm(nrm) < 1e-12:
            continue
        nrm = _norm(nrm)
        if np.dot(nrm, p - np.array([0.0, p[1], p[2]])) < 0 and abs(p[0]) > 0.002:
            nrm = -nrm
        ring_f = i + fi
        L = float(np.interp(ring_f, np.arange(n), sizes)) * (0.85 + 0.3 * rng.random())
        jitter = math.radians(rng.normal(0, 7))
        t_axis = _norm(along)
        side_axis = np.cross(nrm, t_axis)
        d = t_axis * math.cos(jitter) + side_axis * math.sin(jitter)
        F = frame(p + nrm * (0.10 + 0.08 * rng.random()) * MM, d, nrm)
        # colour from the plumage texture a little behind the root (where the visible tip lies)
        v = float(np.interp(ring_f + 0.55 * L * MM / max(np.linalg.norm(along), 1e-9), np.arange(n), vcoord))
        u = (k + fk) / seg if k < seg else (loop - (k + fk)) / seg
        u = min(max(u, 0.0), 1.0)
        px = bt.srgb_to_linear(col_img[min(int(v * H), H - 1), min(int(u * W), W - 1)])
        tint = tuple(float(x) for x in np.clip(px * (0.98 + 0.04 * rng.random()), 0, 1))
        sprite = "C%d" % rng.integers(0, 8)
        u0, v0, u1, v1 = meta["feathers"][sprite]["uv"]
        cb.add(F, sprite, tint, "body", length=L, width=L * min((u1 - u0) / (v1 - v0) * 1.15, 0.85),
               segs_l=3, segs_w=2, camber=0.08, bend=0.0, lift=0.02 + 0.04 * rng.random())
        placed += 1
    ob = cb.build("SW_Contour", material)
    transfer_normals(ob, body)
    return ob, placed


# ---------------------------------------------------------------- down

DOWN_TUFTS = 8  # D0-3: downy feather bases, D4-7: whole loose belly-side feathers (scan, feather_scan.py)
DOWN_MM = [0.9, 1.1, 1.25, 1.45, 1.8, 2.3, 2.75, 3.1, 3.45, 3.7, 3.9, 4.0, 3.8, 3.3]  # tuft length by landmark ring
DOWN_COUNT = 15000  # area-weighted candidates; those on the eyes, bill or under the wings are dropped
# A swallow's back is sleek, hard and glossy: there the down only breaks through on the nape where the head
# turns. The head feathers are small and soft: short, fine and close-lying, a little fluffed on the nape, round
# the eye (ear coverts) and where the chestnut throat meets the blue-black (the photos show a soft, slightly
# broken edge there, not a painted line). The white underparts are soft: between the feather tips the
# plumulaceous bases show, in two layers - short dense downy bases close to the skin and longer loose
# semi-plumulaceous feathers over them standing a little off, most where the flank meets the wing, under the
# tail and round the legs, which gives the belly its soft, slightly fuzzy outline in the photos.
# DOWN_KEEP: share of the candidates that get a tuft, DOWN_LIFT: how far it stands off (fraction of the tuft
# length, base + random), DOWN_OUTER: share in the loose outer layer, DOWN_SCALE: length factor by region.
DOWN_KEEP = {"BELLY": 0.85, "FLANK": 0.90, "UNDERTAIL": 0.95, "THROAT": 0.55, "BAND": 0.50, "UPPER": 0.55,
             "CROWN": 0.45, "CHEEK": 0.50, "LORES": 0.18}
DOWN_CLASSES = tuple(DOWN_KEEP)
DOWN_LIFT = {"BELLY": (0.22, 0.30), "FLANK": (0.25, 0.32), "UNDERTAIL": (0.30, 0.35), "THROAT": (0.16, 0.16), "BAND": (0.16, 0.16),
             "UPPER": (0.18, 0.18), "CROWN": (0.12, 0.14), "CHEEK": (0.16, 0.16), "LORES": (0.05, 0.06)}
DOWN_OUTER = {"BELLY": 0.40, "FLANK": 0.50, "UNDERTAIL": 0.55}
DOWN_SCALE = {"UPPER": 0.85, "CROWN": 0.75, "CHEEK": 0.80, "LORES": 0.55, "THROAT": 1.0, "BAND": 1.0}
HEAD_TINT_VAR = 0.30  # head tufts: +-15 % brightness, the fine light / dark flecking of small soft feathers
NAPE_PX = (330.0, 372.0)  # photo x: the nape, where the dark down may show (UPPER only here)
EYE_RING_MM = (2.9, 4.8)  # the soft ring of tiny feathers round the eye: every candidate gets a short tuft
# colour edges (chestnut throat / forehead against the blue-black, the band against the white breast): the
# boundary feathers fluff a little - more and slightly longer tufts within EDGE_PX texels of the edge
EDGE_PX = 14
EDGE_KEEP, EDGE_SCALE, EDGE_LIFT = 0.90, 1.35, 1.35
EDGE_PAIRS = ("THROAT", "FOREHEAD", "BAND", "BELLY", "CHEEK", "CROWN")
LEG_DOWN_MM = 5.0  # round the trousers every candidate gets a tuft
LEG_DOWN_SCALE = 1.25


def _down_tuft(rgb, al, rows, size, flip):
    """One atlas cell from a scanned feather part (rows: top-down fractions, tip first): root at v = 0."""
    h = rgb.shape[0]
    r0, r1 = int(rows[0] * h), int(rows[1] * h)
    rgb, al = rgb[r0:r1][::-1], al[r0:r1][::-1]  # root first
    if flip:
        rgb, al = rgb[:, ::-1], al[:, ::-1]
    cols = np.nonzero((al > 0.3).sum(0) > 1)[0]
    rgb, al = rgb[:, cols.min() : cols.max() + 1], al[:, cols.min() : cols.max() + 1]
    L = rgb @ np.array([0.2126, 0.7152, 0.0722])
    on = al > 0.4
    lo, hi = np.percentile(L[on], 5), np.percentile(L[on], 99)
    t = np.clip((L - lo) / max(hi - lo, 1e-6), 0, 1)
    hh, ww = al.shape
    k = min(size / hh, size / ww)
    nh, nw = max(int(hh * k), 2), max(int(ww * k), 2)
    ys = np.clip((np.arange(nh) / k).astype(int), 0, hh - 1)
    xs = np.clip((np.arange(nw) / k).astype(int), 0, ww - 1)
    cell = np.zeros((size, size, 4), np.float32)
    x0 = (size - nw) // 2
    lum = 0.93 + 0.07 * t[ys][:, xs]
    cell[:nh, x0 : x0 + nw, :3] = lum[..., None]
    cell[:nh, x0 : x0 + nw, 3] = al[ys][:, xs]
    return cell


def down_atlas(size=256):
    """Down tufts cut from the scanned belly-side feathers: their plumulaceous bases (D0-3) and the whole
    loose feathers (D4-7), luminance kept (filaments, rachis) and whitened for the vertex tint."""
    import feather_scan as fscan

    crops = fscan.body_feather_crops("pale", downy=True)
    cells = []
    for k in range(8):
        rgb, al = crops[k % len(crops)]
        rows = (0.68, 0.90) if k < 4 else (0.55, 0.90)  # the downy base; with the open lower vane above it
        c = _down_tuft(rgb, al, rows, size, flip=(k // 4 + k) % 2 == 1)
        v = np.arange(size, dtype=np.float32) / size
        top = np.nonzero(c[..., 3].max(1) > 0.05)[0]
        h_t = (top.max() + 1) / size if len(top) else 1.0
        c[..., 3] *= (1 - bt.smoothstep(0.30 * h_t, 0.95 * h_t, v))[:, None] * (0.88 if k < 4 else 0.76)  # filaments, see-through
        cells.append(c)
    rgba = np.concatenate(cells, axis=1)
    rgba[..., :3] *= (0.84 + 0.16 * np.arange(size) / size)[:, None, None]  # greyer toward the base (plumulaceous bases are grey-white)
    img = bt.np_image(rgba, "SW_Down_Atlas", path=os.path.join(bt.TEX, "down_atlas.png"))
    meta = {"feathers": {"D%d" % k: {"uv": (k / DOWN_TUFTS, 0.0, (k + 1) / DOWN_TUFTS, 1.0),
                                     "h_mm": 3.0, "w_mm": 2.4, "narrow": None} for k in range(DOWN_TUFTS)}}
    return img, meta


def down_material(img):
    return bt.material_textured(
        "SW_Down", img, roughness=0.8, vertex_color="Col", sheen=0.14, sheen_tint=(0.72, 0.69, 0.65),
        specular=0.2, double_sided=False, alpha_blend=True,  # front faces only: the cards face out of the body, and seen
        # from behind their flipped normals would shade them dark (grey blotches)
    )


def _class_edges(cls_map, classes, r):
    """Texels of the given classes lying within r texels (both texture axes) of a different one of them."""
    sel = np.isin(cls_map, classes)
    edge = np.zeros(cls_map.shape, bool)
    for dy, dx in ((r, 0), (-r, 0), (0, r), (0, -r), (r // 2, r // 2), (-r // 2, r // 2), (r // 2, -r // 2), (-r // 2, -r // 2)):
        sh = np.roll(np.roll(cls_map, dy, 0), dx, 1)
        edge |= sel & np.isin(sh, classes) & (sh != cls_map)
    return edge


def build_down(meta, material, rng_seed=17):
    """Down and loose barbs breaking the plumage surface: wispy tufts that soften the silhouette of the white
    underparts (belly, flanks, vent, legs), short close-lying fluff on the head (nape, round the eye, the
    chestnut / blue-black edges) and the breast band edges. The back stays sleek (texture only) bar the nape."""
    import s03_body as sb
    import s04_parts as parts
    import s05_plumage as spl
    from mathutils.kdtree import KDTree

    body = bpy.data.objects["SW_Body"]
    data = np.load(os.path.join(sb.BUILD, "body_field.npz"))
    seg, n = int(data["seg"]), int(data["rings"])
    loop = 2 * seg
    co = bt.object_verts(body)
    grid = np.stack([co[i * loop : (i + 1) * loop] for i in range(n)])
    sizes = sb.ring_values(DOWN_MM)
    col_img = bt.image_np(bpy.data.images["SW_Body_Color"])[..., :3]
    H, W = col_img.shape[:2]
    vcoord = data["vcoord"]
    cls_map = np.load(os.path.join(sb.BUILD, "plumage_cls.npy"))
    Hc, Wc = cls_map.shape
    keep = {getattr(spl, c): DOWN_KEEP[c] for c in DOWN_CLASSES}
    lift = {getattr(spl, c): DOWN_LIFT[c] for c in DOWN_CLASSES}
    outer = {getattr(spl, c): DOWN_OUTER[c] for c in DOWN_OUTER}
    nape_only = {spl.UPPER}
    scale = {getattr(spl, c): DOWN_SCALE[c] for c in DOWN_SCALE}
    edge = _class_edges(cls_map, [getattr(spl, c) for c in EDGE_PAIRS], EDGE_PX)
    no_edge = {spl.UNDERTAIL, spl.FLANK}
    eyes = [np.array(bpy.data.objects[e].matrix_world.translation) for e in ("SW_Eye_L", "SW_Eye_R")]
    legs = bt.object_verts(bpy.data.objects["SW_Trousers"]) if "SW_Trousers" in bpy.data.objects else np.zeros((0, 3))
    kd_leg = KDTree(max(len(legs), 1))
    for j, q in enumerate(legs):
        kd_leg.insert(Vector(q), j)
    kd_leg.balance()
    cover = np.vstack([bt.object_verts(bpy.data.objects[nm]) for nm in ("SW_Wing_L", "SW_Wing_R", "SW_Scapulars")])
    kd = KDTree(len(cover))
    for j, q in enumerate(cover):
        kd.insert(Vector(q), j)
    kd.balance()
    rng = np.random.default_rng(rng_seed)
    a = grid[:-1, :]
    b = np.roll(grid[:-1, :], -1, axis=1)
    c = np.roll(grid[1:, :], -1, axis=1)
    area = np.linalg.norm(np.cross(b - a, c - a), axis=2)
    area[:2] = 0.0
    picks = rng.choice(area.size, size=DOWN_COUNT, p=(area / area.sum()).ravel(), replace=True)
    cb = CardBuilder(meta)
    placed = 0
    for idx in picks:
        i, k = divmod(int(idx), loop)
        fi, fk = rng.random(), rng.random()
        k2 = (k + 1) % loop
        p = (grid[i, k] * (1 - fi) * (1 - fk) + grid[i + 1, k] * fi * (1 - fk) + grid[i, k2] * (1 - fi) * fk + grid[i + 1, k2] * fi * fk)
        if min(np.linalg.norm(p - e) for e in eyes) < 2.9 * MM:
            continue
        px_p, py_p = (float(c[0]) for c in parts._to_half_px(p[None, :]))
        if px_p < parts.FACE_LINE_PX + 1.0:
            continue  # on / in front of the bill base
        if px_p < parts.CORNER_PX + 8.0 and abs(py_p - float(parts._f(parts.GAPE, min(px_p, parts.BILL_BASE_X)))) < 8.0:
            continue  # on the lips along the gape: the face there is close-feathered, and tufts tear open with the mouth
        if kd.find(Vector(p))[2] < 2.2 * MM:
            continue  # under the folded wing or scapulars
        along = (grid[i + 1, k] + grid[i + 1, k2]) / 2 - (grid[i, k] + grid[i, k2]) / 2
        around = (grid[i, k2] + grid[i + 1, k2]) / 2 - (grid[i, k] + grid[i + 1, k]) / 2
        nrm = np.cross(around, along)
        if np.linalg.norm(nrm) < 1e-12:
            continue
        nrm = _norm(nrm)
        if np.dot(nrm, p - np.array([0.0, p[1], p[2]])) < 0 and abs(p[0]) > 0.002:
            nrm = -nrm
        u = (k + fk) / seg if k < seg else (loop - (k + fk)) / seg
        u = min(max(u, 0.0), 1.0)
        v_root = float(np.interp(i + fi, np.arange(n), vcoord))
        c_root = int(cls_map[min(int(v_root * Hc), Hc - 1), min(int(u * Wc), Wc - 1)])
        near_leg = len(legs) and kd_leg.find(Vector(p))[2] < LEG_DOWN_MM * MM
        if c_root not in keep:
            continue
        if c_root in nape_only and not (NAPE_PX[0] < px_p < NAPE_PX[1]):
            continue
        eye_d = min(np.linalg.norm(p - e) for e in eyes)
        eye_ring = EYE_RING_MM[0] * MM <= eye_d < EYE_RING_MM[1] * MM
        on_edge = c_root not in no_edge and bool(edge[min(int(v_root * Hc), Hc - 1), min(int(u * Wc), Wc - 1)])
        k_keep = max(keep[c_root], EDGE_KEEP if on_edge else 0.0, 0.9 if eye_ring else 0.0)
        if not near_leg and rng.random() > k_keep:
            continue
        L = float(np.interp(i + fi, np.arange(n), sizes)) * (0.7 + 0.6 * rng.random()) * (1.15 - 0.45 * u)
        is_outer = rng.random() < outer.get(c_root, 0.0)
        L *= scale.get(c_root, 1.0) * (EDGE_SCALE if on_edge else 1.0) * (0.8 if eye_ring else 1.0)
        if near_leg:
            L *= LEG_DOWN_SCALE
        if is_outer:
            L *= 1.35
        jitter = math.radians(rng.normal(0, 22))
        t_axis = _norm(along)
        d = t_axis * math.cos(jitter) + np.cross(nrm, t_axis) * math.sin(jitter)
        F = frame(p - nrm * 0.12 * MM, d, nrm)
        v = float(np.interp(i + fi + 0.5 * L * MM / max(np.linalg.norm(along), 1e-9), np.arange(n), vcoord))
        px = bt.srgb_to_linear(col_img[min(int(v * H), H - 1), min(int(u * W), W - 1)])
        var = HEAD_TINT_VAR if c_root in scale else 0.08
        tint = tuple(float(x) for x in np.clip(px * (1.0 - var / 2 + var * rng.random()), 0, 1))
        sprite = "D%d" % (rng.integers(4, 8) if is_outer else rng.integers(0, 4))
        lf = (lift[c_root][0] + lift[c_root][1] * rng.random()) * (EDGE_LIFT if on_edge else 1.0)
        cb.add(F, sprite, tint, "body", length=L, width=L * (0.7 if is_outer else 0.85),
               segs_l=2, segs_w=1, camber=0.0, bend=0.0, lift=lf * (1.4 if is_outer else 1.0))
        placed += 1
    ob = cb.build("SW_Down", material)
    transfer_normals(ob, body)
    return ob, placed


# ---------------------------------------------------------------- material and run


def feather_material(atlas_img, normal_img, orm_img, spec_img):
    """Atlas x vertex colour, alpha-clipped; roughness from the atlas ORM, blue structural gloss from the
    atlas specular map (coverts, tertials and rectrices shine like the back, contour cards stay matt)."""
    import s05_plumage as spl

    mat = bt.material_textured(
        "SW_Feathers", atlas_img, normal_img=normal_img, normal_strength=0.6, roughness=0.5, alpha_clip=0.5,
        vertex_color="Col", sheen=0.04, sheen_tint=(0.6, 0.6, 0.62), specular=0.35, double_sided=True,
    )
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    o = bt.tex_node(nt, orm_img, (-700, -100), non_color=True)
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.location = (-400, -100)
    nt.links.new(o.outputs["Color"], sep.inputs[0])
    nt.links.new(sep.outputs[1], bt.sock(bsdf, "Roughness"))
    spl.specular_nodes(nt, bsdf, spec_img, loc=(-700, -750))
    return mat


def _image(name, file, non_color=False):
    img = bpy.data.images.get(name) or bt.load_image(os.path.join(bt.TEX, file), name)
    if non_color:
        img.colorspace_settings.name = "Non-Color"
    return img


def run():
    meta = json.load(open(os.path.join(BUILD, "feather_atlas.json"), encoding="utf-8"))
    atlas = _image("SW_Feather_Atlas", "feather_atlas.png")
    atlas_n = _image("SW_Feather_Atlas_Normal", "feather_atlas_normal.png", non_color=True)
    atlas_orm = _image("SW_Feather_Atlas_ORM", "feather_atlas_orm.png", non_color=True)
    atlas_spec = _image("SW_Feather_Atlas_Spec", "feather_atlas_spec.png")
    mat = feather_material(atlas, atlas_n, atlas_orm, atlas_spec)
    left, right = build_wings(meta, mat)
    tail, _T = build_tail(meta, mat)
    scap = build_scapulars(meta, mat)
    contour, placed = build_contours(meta, mat)
    trousers = build_trousers(meta, mat)
    down_img, down_meta = down_atlas()
    _down, n_down = build_down(down_meta, down_material(down_img))
    return "feathers: wings %d+%d verts, tail %d, scapulars %d, contour cards %d, trousers %d, down tufts %d" % (
        len(left.data.vertices), len(right.data.vertices), len(tail.data.vertices), len(scap.data.vertices) // 12,
        placed, len(trousers.data.vertices) // 12, n_down)
