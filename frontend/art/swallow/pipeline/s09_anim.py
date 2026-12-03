"""Step 9: Fly, Sing and CollectMud animations.

Workflow (the usual control-rig + bake pipeline, expressed in code):
- Keyframed control curves with auto-clamped cubic interpolation (like Blender's Auto Clamped Bezier)
  drive the high-level controls: root, body posture, head look target, jaw / throat, tail, wings, toes.
- Per-frame solvers sit on top: two-bone leg IK with planted feet, toe curl (round the twig, clenched in
  flight, flat on the ground), a head look-at that keeps the head stable in space and spreads each turn
  over neck1 / neck2 / head, wing kinematics with a phase lag from arm to hand (overlapping action), and
  damped springs for follow-through on the tail.
- The solved pose of every bone is baked to keys on every frame; each clip is one NLA track.

Each clip is as long as its own action needs (30 fps), no clip is padded to match another:
Fly (6.0 s): barn swallow flap-and-glide - three bursts of fast, deep wingbeats (7.5 Hz, 6 + 5 + 6 = 17
whole beats; flexed, swept-back upstroke) between glides on extended wings, a banked turn to the left and
one to the right on swept wings with the forked tail spread and twisted into the turn; head held level,
feet tucked.
Sing (7.5 s, the 5.6 s recorded strophe plus a breath before and a settle after): on the twig tip - look around, inhale with the head raised, then
the real recorded strophe (s00_song.py: twitter + terminal rattle): bill gape and throat follow its
per-frame envelope, the throat buzzes through the rattle; then settle and look around.
CollectMud (7.0 s): gathering mud for the nest at a puddle - unlike the colonial cliff swallow, a barn
swallow keeps its wings folded on the ground (photos of birds at mud: mud_bill_supradai and the Commons
series by N p holmes; Blue Jay 73, 2015: barn swallows do not flap when gathering mud). Body tipped
forward on flat feet, wingtips crossed over the tail; four pecks build the pellet, with a small balancing
flick of the folded wings on the deepest two, then it stands and looks around with the pellet and pecks
again, which closes the loop.
Every clip starts and ends in the same pose so it loops.
"""
import json
import math
import os

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

import swlib as bt
import swshape as bs
import s04_parts as parts
import s07_feathers as sf
import s08_rig as sr

FPS = 30
MM = bt.MM
D4 = np.diag([-1.0, 1.0, 1.0, 1.0])
TUCK_BACK_MM = 11.0  # flight: tucked foot this far behind the hip joint
TUCK_PITCH = 160.0  # foot turned so the toes trail backward along the belly
KAPPA_PERCH = 1.0 / (parts.TOE_REST_RHO * MM)  # toe centreline hugging the perch twig: the modelled toes
MUD_HIDDEN = 0.001


# ---------------------------------------------------------------- curves and helpers


class Curve:
    """Keyframed scalar: cubic Hermite with auto-clamped tangents (flat at extremes, no overshoot there)."""

    def __init__(self, keys):
        keys = sorted(keys)
        self.t = np.array([k[0] for k in keys], float)
        self.v = np.array([k[1] for k in keys], float)
        n = len(self.t)
        self.m = np.zeros(n)
        for i in range(1, n - 1):
            a, b = self.v[i] - self.v[i - 1], self.v[i + 1] - self.v[i]
            if a * b > 0:
                self.m[i] = (self.v[i + 1] - self.v[i - 1]) / (self.t[i + 1] - self.t[i - 1])

    def __call__(self, f):
        t, v, m = self.t, self.v, self.m
        if f <= t[0]:
            return float(v[0])
        if f >= t[-1]:
            return float(v[-1])
        i = int(np.searchsorted(t, f, side="right")) - 1
        h = t[i + 1] - t[i]
        s = (f - t[i]) / h
        s2, s3 = s * s, s * s * s
        return float((2 * s3 - 3 * s2 + 1) * v[i] + (s3 - 2 * s2 + s) * h * m[i] + (-2 * s3 + 3 * s2) * v[i + 1] + (s3 - s2) * h * m[i + 1])


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def bump(f, centre, width):
    return math.exp(-0.5 * ((f - centre) / width) ** 2)


def spring_follow(target, stiffness=0.25, damping=0.55, passes=3):
    """Damped spring chasing a target signal (unit time step = one frame). Extra passes make it loop."""
    x, v = float(target[0]), 0.0
    out = np.zeros(len(target))
    for _ in range(passes):
        for i, tgt in enumerate(target):
            v += stiffness * (tgt - x) - damping * v
            x += v
            out[i] = x
    return out


def rot3(axis, deg):
    return np.array(Matrix.Rotation(math.radians(deg), 3, Vector(np.asarray(axis, float))))


def rot4(axis, deg):
    return np.array(Matrix.Rotation(math.radians(deg), 4, Vector(np.asarray(axis, float))))


def trans(v):
    M = np.eye(4)
    M[:3, 3] = v
    return M


def rot_about(X, point, axis, deg):
    return trans(point) @ rot4(axis, deg) @ trans(-np.asarray(point)) @ X


def loc_rot(pitch=0.0, yaw=0.0, roll=0.0):
    """Local rotation in a bone frame (X lateral, Y along the bone, Z dorsal): pitch X, yaw Z, roll Y."""
    return rot4((1, 0, 0), pitch) @ rot4((0, 0, 1), yaw) @ rot4((0, 1, 0), roll)


def swing(a, b):
    return np.array(Vector(a).rotation_difference(Vector(b)).to_matrix())


def mat_slerp(A, B, t):
    qa = Matrix(A.tolist()).to_quaternion()
    qb = Matrix(B.tolist()).to_quaternion()
    M = np.array(qa.slerp(qb, t).to_matrix().to_4x4())
    M[:3, 3] = A[:3, 3] * (1 - t) + B[:3, 3] * t
    return M


def catmull_cyclic(keys, phase):
    ts = [k[0] for k in keys]
    vs = [np.asarray(k[1], float) for k in keys]
    n = len(keys)
    phase = phase % 1.0
    i = max(j for j in range(n) if ts[j] <= phase)
    t0, t1 = ts[i], (ts[i + 1] if i + 1 < n else 1.0)
    u = (phase - t0) / max(t1 - t0, 1e-9)
    p0, p1, p2, p3 = vs[(i - 1) % n], vs[i], vs[(i + 1) % n], vs[(i + 2) % n]
    return 0.5 * ((2 * p1) + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u * u + (-p0 + 3 * p1 - 3 * p2 + p3) * u**3)


# ---------------------------------------------------------------- rig solver


class Rig:
    def __init__(self):
        self.ob = bpy.data.objects[sr.RIG]
        bones = self.ob.data.bones
        self.rest = {b.name: np.array(b.matrix_local) for b in bones}
        self.irest = {k: np.linalg.inv(v) for k, v in self.rest.items()}
        self.parent = {b.name: (b.parent.name if b.parent else None) for b in bones}
        self.order = [b.name for b in bones]
        self.folded, self.spread, self.lengths = sf.load_arm()
        self.specs = [s for s in sf.feather_specs() if s["flight"]]
        self.chest_axis = self.rest["chest"][:3, 1].copy()
        self.S = self.folded["humerus"][:3, 3].copy()
        self.fold_local = self._arm_local(self.folded)
        self.T_rest = self.rest["tail"].copy()
        self.mud_len = float(np.linalg.norm(np.array(bones["mud"].tail_local) - np.array(bones["mud"].head_local)))
        self.toe_turn = {spec[0]: parts.toe_wrap(spec) / parts.TOE_SEGMENTS for spec in parts.TOES}
        self.legs, self.tuck = {}, {}
        body = bpy.data.objects["SW_Body"]
        belly = BVHTree.FromPolygons([Vector(c) for c in bt.object_verts(body)], [tuple(p.vertices) for p in body.data.polygons])
        for side, sfx in ((1, ".L"), (-1, ".R")):
            K = self.rest["tibia" + sfx][:3, 3]
            H = self.rest["tarsus" + sfx][:3, 3]
            F = self.rest["foot" + sfx][:3, 3]
            u = (F - K) / np.linalg.norm(F - K)
            pole = (H - K) - ((H - K) @ u) * u
            pole /= np.linalg.norm(pole)
            tuck_pole = np.array([0.0, -0.3, 0.95])
            self.legs[sfx] = dict(L1=float(np.linalg.norm(H - K)), L2=float(np.linalg.norm(F - H)), pole=pole, tuck_pole=tuck_pole / np.linalg.norm(tuck_pole))
            # In flight the legs fold back: heel up inside the body, foot just under the belly feathers behind
            # the hip, toes trailing backward (soles toward the body).
            y_t = K[1] + TUCK_BACK_MM * MM
            hit = belly.ray_cast(Vector((K[0], y_t, 0.0)), Vector((0.0, 0.0, 1.0)))[0]
            z_t = (hit.z if hit is not None else K[2] - 4.0 * MM) + 0.4 * MM  # toes just inside the belly feathers
            tuck = self.rest["foot" + sfx] @ loc_rot(pitch=TUCK_PITCH)
            tuck[:3, 3] = (K[0], y_t, z_t)
            self.tuck[sfx] = tuck

    # -- wings
    def spread_pose(self, elev, sweep, twist, elbow, wrist, pitch=0.0):
        H, F, M = (self.spread[n].copy() for n in ("humerus", "forearm", "hand"))
        n = H[:3, 2].copy()
        S, E, W = H[:3, 3].copy(), F[:3, 3].copy(), M[:3, 3].copy()
        M = rot_about(M, W, F[:3, 0], -HAND_DIP_DEG)  # hand angled down at the wrist (arched, not a flat plate)
        M = rot_about(M, W, n, wrist)
        F = rot_about(F, E, n, elbow)
        M = rot_about(M, E, n, elbow)
        axis_h = H[:3, 1].copy()
        out = []
        for X in (H, F, M):
            X = rot_about(X, S, axis_h, twist)
            X = rot_about(X, S, (0, 0, 1), sweep)
            X = rot_about(X, S, (1, 0, 0), pitch)
            X = rot_about(X, S, self.chest_axis, elev)
            out.append(X)
        return dict(zip(("humerus", "forearm", "hand"), out))

    def _arm_local(self, arm):
        C = self.rest["chest"]
        return {
            "humerus": np.linalg.inv(C) @ arm["humerus"],
            "forearm": np.linalg.inv(arm["humerus"]) @ arm["forearm"],
            "hand": np.linalg.inv(arm["forearm"]) @ arm["hand"],
        }

    def _arm_fk(self, local):
        H = self.rest["chest"] @ local["humerus"]
        F = H @ local["forearm"]
        return {"humerus": H, "forearm": F, "hand": F @ local["hand"]}

    def blend_arm(self, A, B, t):
        la, lb = self._arm_local(A), self._arm_local(B)
        return self._arm_fk({k: mat_slerp(la[k], lb[k], t) for k in la})

    def drooped(self, deg, out_deg=0.0):
        return {k: rot_about(rot_about(v, self.S, self.chest_axis, -deg), self.S, (0, 0, 1), out_deg) for k, v in self.folded.items()}

    def wing_frames(self, arm, fan):
        out = {k + ".L": v for k, v in arm.items()}
        for sp in self.specs:
            out[sp["bone"] + ".L"] = sf.feather_frame_fan(arm[sp["parent"]], self.lengths[sp["parent"]], sp, fan)
        for k in list(out):
            out[k[:-2] + ".R"] = D4 @ out[k] @ D4
        return out

    # -- solvers
    def _look(self, P, root_m, look):
        yaw, pitch, roll = look
        R = self.rest
        Rh = R["head"][:3, :3]
        target = root_m[:3, :3] @ rot3((0, 0, 1), yaw) @ Rh @ rot3((1, 0, 0), pitch) @ rot3((0, 1, 0), roll)
        chest_rot = P["chest"][:3, :3] @ R["chest"][:3, :3].T
        q = Matrix((target @ (chest_rot @ Rh).T).tolist()).to_quaternion()
        prev_name, prev = "chest", P["chest"]
        for name, frac in (("neck1", 0.25), ("neck2", 0.6), ("head", 1.0)):
            M = prev @ self.irest[prev_name] @ R[name]
            M[:3, :3] = np.array(Quaternion().slerp(q, frac).to_matrix()) @ chest_rot @ R[name][:3, :3]
            P[name] = M
            prev_name, prev = name, M

    def _leg(self, P, sfx, target):
        R = self.rest
        hips_delta = P["hips"] @ self.irest["hips"]
        leg = self.legs[sfx]
        pole = hips_delta[:3, :3] @ (leg["pole"] if target is not None else leg["tuck_pole"])
        if target is None:
            target = hips_delta @ self.tuck[sfx]
        tib = hips_delta @ R["tibia" + sfx]
        K = tib[:3, 3]
        Fp = target[:3, 3]
        dv = Fp - K
        u = dv / np.linalg.norm(dv)
        L1, L2 = leg["L1"], leg["L2"]
        d = min(max(np.linalg.norm(dv), abs(L1 - L2) + 1e-6), L1 + L2 - 1e-6)
        w = pole - (pole @ u) * u
        w /= np.linalg.norm(w)
        a = (L1 * L1 - L2 * L2 + d * d) / (2 * d)
        Hp = K + u * a + w * math.sqrt(max(L1 * L1 - a * a, 0.0))
        tib[:3, :3] = swing(tib[:3, 1], (Hp - K) / np.linalg.norm(Hp - K)) @ tib[:3, :3]
        P["tibia" + sfx] = tib
        tar = tib @ self.irest["tibia" + sfx] @ R["tarsus" + sfx]
        tar[:3, 3] = Hp
        y2 = (Fp - Hp) / np.linalg.norm(Fp - Hp)
        tar[:3, :3] = swing(tar[:3, 1], y2) @ tar[:3, :3]
        P["tarsus" + sfx] = tar
        foot = target.copy()
        foot[:3, 3] = Hp + y2 * L2
        P["foot" + sfx] = foot

    def _toes(self, P, sfx, kappa):
        """Bend every toe segment so the toe takes curvature kappa (1/m): the modelled toes already wrap the
        perch (KAPPA_PERCH), 0 lays them flat; the claws keep their extra curl."""
        for spec in parts.TOES:
            dphi = math.degrees((kappa / KAPPA_PERCH - 1.0) * self.toe_turn[spec[0]])
            parent = "foot" + sfx
            for k in range(parts.TOE_SEGMENTS):
                name = sr.toe_bone(spec, k, sfx)
                P[name] = P[parent] @ self.irest[parent] @ self.rest[name] @ loc_rot(pitch=dphi)
                parent = name

    def pose(self, st):
        R, P = self.rest, {}
        root_m = trans(st["root_pos"]) @ rot4((0, 0, 1), st.get("root_yaw", 0.0))
        P["root"] = root_m @ R["root"]
        P["hips"] = root_m @ trans(st["hips_off"]) @ R["hips"] @ loc_rot(*st["hips_rot"])
        P["chest"] = P["hips"] @ self.irest["hips"] @ R["chest"] @ loc_rot(*st["chest_rot"])
        self._look(P, root_m, st["look"])
        P["bill_upper"] = P["head"] @ self.irest["head"] @ R["bill_upper"] @ loc_rot(pitch=st["bill"])
        P["jaw"] = P["head"] @ self.irest["head"] @ R["jaw"] @ loc_rot(pitch=-st["jaw"])
        m = st["mud"]
        P["mud"] = P["jaw"] @ self.irest["jaw"] @ R["mud"] @ trans((0.0, self.mud_len * st["mud_out"], 0.0)) @ np.diag([m, m, m, 1.0])
        s = st["throat"]
        P["throat"] = P["neck2"] @ self.irest["neck2"] @ R["throat"] @ np.diag([s, s, s, 1.0])
        P["tail"] = P["hips"] @ self.irest["hips"] @ R["tail"] @ loc_rot(*st["tail_rot"])
        tail_delta = P["tail"] @ self.irest["tail"]
        for side, sfx in ((1, ".L"), (-1, ".R")):
            for i in range(1, 7):
                P["R%d%s" % (i, sfx)] = tail_delta @ sf.rectrix_frame(self.T_rest, i, side, fan_deg_per=1.3 + st["tail_fan"])
        chest_delta = P["chest"] @ self.irest["chest"]
        for k, F in self.wing_frames(st["arm"], st["fan"]).items():
            P[k] = chest_delta @ F
        for sfx in (".L", ".R"):
            self._leg(P, sfx, st["feet"][sfx] if st["feet"] else None)
            self._toes(P, sfx, st["toe_curl"])
        return P

    def basis(self, P):
        out = {}
        for name in self.order:
            p = self.parent[name]
            if p is None:
                out[name] = self.irest[name] @ P[name]
            else:
                rel_rest = self.irest[p] @ self.rest[name]
                out[name] = np.linalg.inv(rel_rest) @ np.linalg.inv(P[p]) @ P[name]
        return out


def base_state(rig):
    return dict(
        root_pos=np.zeros(3), root_yaw=0.0, hips_off=np.zeros(3), hips_rot=(0.0, 0.0, 0.0), chest_rot=(0.0, 0.0, 0.0),
        look=(0.0, 0.0, 0.0), bill=0.0, jaw=0.0, throat=1.0, tail_rot=(0.0, 0.0, 0.0), tail_fan=0.0,
        arm=rig.folded, fan=0.0, feet={sfx: rig.rest["foot" + sfx].copy() for sfx in (".L", ".R")},
        toe_curl=KAPPA_PERCH, mud=MUD_HIDDEN, mud_out=0.0,
    )


# ---------------------------------------------------------------- Sing

# 7.5 s loop (keys 1 .. SING_FRAMES + 1, the last one = the first): 1.0 s look-around and inhale, the 5.6 s
# strophe, then 0.93 s to settle and glance aside. The recording itself runs out at 6.91 s (its last
# rattle notes fade by 6.67 s), so the loop never cuts it, and the next strophe follows after a ~1.4 s
# pause, as a perched swallow repeats its song.
SING_FRAMES = 225
SONG_START = 30  # frame of the first sung note
TAIL_FRAMES = None  # settle + look-around after the last note: fills Sing up to SING_FRAMES
JAW_MAX = 32.0  # bill gape (deg) at the loudest notes: swallows sing with the bill wide open
RATTLE = (4.52, 5.45)  # s into the phrase: the terminal rattle (16.9-17.8 s of XC1029134)
SONG_CUES = os.path.join(bt.BUILD, "song_cues.json")
CLIP_CUES = os.path.join(bt.BUILD, "clip_cues.json")
SONG_WAV = bt.SONG_WAV


def load_song():
    """Per-frame bill / throat envelopes of the recorded phrase (s00_song.py) and the Sing timeline."""
    with open(SONG_CUES, encoding="utf-8") as f:
        song = json.load(f)
    n_song = len(song["jaw"])
    sing_end = SONG_START + n_song  # first frame after the last note
    tail = SING_FRAMES + 1 - sing_end if TAIL_FRAMES is None else TAIL_FRAMES
    assert tail >= 28, "recorded phrase too long for the Sing clip"  # the settle and glance need ~0.9 s
    song["timeline"] = dict(start=SONG_START, end=sing_end, frames=sing_end + tail)
    file_end = SONG_START - int(round(song["onset"] * FPS)) + song["duration"] * FPS
    assert file_end <= sing_end + tail, "the recording would be cut by the Sing loop"
    return song


def sing_states(rig, song):
    tl = song["timeline"]
    n, s0, s1 = tl["frames"], tl["start"], tl["end"]
    mid = (s0 + s1) // 2
    r0, r1 = s0 + RATTLE[0] * FPS, s0 + RATTLE[1] * FPS
    chest_pitch = Curve([(1, 0), (14, 0), (20, -1.5), (s0 - 2, 6.0), (s1 - 2, 6.0), (s1 + 10, 0), (n, 0)])
    hips_dz = Curve([(1, 0), (14, 0), (20, -0.3), (s0 - 2, 0.4), (s1 - 2, 0.4), (s1 + 10, 0), (n, 0)])
    look_yaw = Curve([(1, 0), (4, 0), (9, 28), (15, 28), (20, 0), (s0 + 20, 0), (mid - 10, 12), (mid + 25, -10),
                      (s1 - 6, -4), (s1 + 8, 0), (s1 + 14, -30), (n - 8, -30), (n - 2, 0), (n, 0)])
    look_pitch = Curve([(1, 0), (14, 0), (s0 - 3, 20), (s1 - 2, 20), (s1 + 9, 0), (n, 0)])
    look_roll = Curve([(1, 0), (9, 0), (12, 9), (16, 9), (19, 0), (s1 + 14, 0), (s1 + 17, -8), (n - 9, -8), (n - 3, 0), (n, 0)])
    tail_pitch = Curve([(1, 0), (16, 0), (s0 - 2, -6), (s1 - 2, -6), (s1 + 10, 0), (n, 0)])
    tail_fan = Curve([(1, 0), (s0 - 4, 0), (s0 + 4, 1.0), (s1 - 2, 1.0), (s1 + 8, 0), (n, 0)])
    throat = Curve([(1, 1.0), (16, 1.0), (s0 - 1, 1.10), (s1 - 2, 1.10), (s1 + 8, 1.0), (n, 1.0)])
    droop = Curve([(1, 0), (16, 0), (s0 - 1, 3.5), (s1 - 2, 3.5), (s1 + 8, 0), (n, 0)])
    jaw_env, throat_env = song["jaw"], song["throat"]
    raw = []
    for f in range(1, n + 1):
        st = base_state(rig)
        breath = math.sin(2 * math.pi * (f - 1) / ((n - 1) / 4.0))  # four breaths per loop
        st["hips_off"] = np.array([0.0, 0.0, (hips_dz(f) + 0.12 * breath) * MM])
        st["chest_rot"] = (chest_pitch(f) + 0.4 * breath, 0.0, 0.0)
        k = f - s0
        singing = 0 <= k < len(jaw_env)
        jaw = JAW_MAX * jaw_env[k] if singing else 0.0
        rattle = singing and r0 <= f <= r1
        if rattle:
            jaw = max(jaw, 0.35 * JAW_MAX)  # held half open while the throat rattles
        st["jaw"] = jaw
        st["bill"] = 0.18 * jaw
        buzz = 0.035 * (1 if f % 2 else -1) if rattle else 0.0
        st["throat"] = throat(f) + (0.10 * throat_env[k] if singing else 0.0) + buzz
        st["look"] = (look_yaw(f), look_pitch(f) + 0.15 * jaw, look_roll(f))
        st["tail_fan"] = tail_fan(f)
        d = droop(f)
        st["arm"] = rig.drooped(d, out_deg=0.3 * d) if d > 1e-3 else rig.folded
        st["fan"] = 0.02 * d / 3.5
        raw.append((st, tail_pitch(f), f, jaw, rattle))
    # follow-through: the tail answers the bill's beats and the breathing with a lagging spring
    drive = np.array([0.08 * j for _s, _tp, _f, j, _r in raw])
    tail_flick = spring_follow(drive, 0.3, 0.55)
    states = []
    for (st, tp, f, _j, rattle), tfl in zip(raw, tail_flick):
        quiver = 2.0 * math.sin(f * 2 * math.pi / 5.0) if rattle else 0.0
        st["tail_rot"] = (tp + tfl, 0.0, quiver)
        states.append(st)
    return states


# ---------------------------------------------------------------- Fly

# 6.0 s loop at 7.5 wingbeats / s: barn swallows in the Lund wind tunnel beat at ~7-9 Hz (minimum ~7 Hz at
# their cruising speed, Park, Rosen & Hedenstrom 2001, J. Exp. Biol. 204: 2741). One flap-and-glide cycle
# with both turns: 17 whole beats (4 frames each) in three bursts of 5-6, a straight glide of 0.9 s and the
# glides through a left (1.7 s) and a right (1.0 s) banked turn between them.
FLY_FRAMES, BEAT = 180, 4
FLAPS = [(0, 24), (52, 72), (124, 148)]  # flapping bursts (frames, whole beats); glides in between
TURNS = [(76, 118, 1.0), (150, 176, -1.0)]  # banked turns (frames, side: +1 left, -1 right)
TURN = TURNS[0][:2]
GLANCES = [(28, 46)]  # a look down while gliding straight
BODY_PITCH = -44.0  # upright perching posture -> level body
WING_PITCH = -48.0  # cancels the body pitch for the spread wings, leaving ~4 deg angle of attack
FLY_KEYS = [  # phase -> (elevation, sweep, twist, elbow, wrist, fan)
    (0.0, (62.0, 20.0, -8.0, -28.0, 22.0, 0.70)),
    (0.25, (8.0, -6.0, 8.0, -3.0, 2.0, 1.00)),
    (0.5, (-42.0, -10.0, 12.0, -8.0, 6.0, 0.95)),
    (0.76, (-2.0, 34.0, -24.0, -58.0, 52.0, 0.40)),
]
GLIDE = (6.0, 14.0, 3.0, -10.0, 12.0, 0.95)  # extended glide, slightly swept
SWEPT = (3.0, 30.0, 2.0, -26.0, 30.0, 0.80)  # fast swept glide through the turn
HAND_DIP_DEG = 8.0  # spread wings: the hand bends down at the wrist (gliding swallows hold an arched wing)
HAND_LAG = 0.08  # outer wing trails the inner wing by 8 % of a beat
BLEND = 4  # frames to blend between flapping and gliding


def beat_params(phase):
    p0 = catmull_cyclic(FLY_KEYS, phase)
    p1 = catmull_cyclic(FLY_KEYS, phase - HAND_LAG * 0.5)
    p2 = catmull_cyclic(FLY_KEYS, phase - HAND_LAG)
    return np.array([p0[0], p0[1], p0[2], p1[3], p2[4], p2[5]])


def fly_params(f):
    """Wing parameters (elev, sweep, twist, elbow, wrist, fan) at frame f: beats inside the bursts,
    glide pose outside, swept through the turn, eased transitions at both ends of every burst."""
    turn = max(ease((f - a) / 6.0) * (1 - ease((f - (b - 6)) / 6.0)) for a, b, _s in TURNS)
    glide = np.array(GLIDE) * (1 - turn) + np.array(SWEPT) * turn
    for a, b in FLAPS:
        if a - BLEND < f < b + BLEND:
            beat = beat_params((f - a) / BEAT)
            w = ease((f - (a - BLEND)) / BLEND) * (1 - ease((f - b) / BLEND))
            return beat * w + glide * (1 - w), w
    if f > FLY_FRAMES - BLEND:  # wrap into the first burst
        beat = beat_params((f - FLY_FRAMES) / BEAT)
        w = ease((f - (FLY_FRAMES - BLEND)) / BLEND)
        return beat * w + glide * (1 - w), w
    return glide, 0.0


def fly_states(rig):
    n = FLY_FRAMES
    bk, yk, pk = [(0, 0)], [(0, 0)], [(0, 0)]
    for a, b, side in TURNS:
        bk += [(a, 0), (a + 7, 30 * side), (b - 9, 34 * side), (b, 0)]
        yk += [(a, 0), (a + 6, 22 * side), (b - 6, 26 * side), (b + 2, 0)]
    for a, b in GLANCES:  # a glance down while gliding
        pk += [(a - 2, 0), (a + 2, -10), (b - 4, -10), (b, 0)]
    bank, look_yaw, look_pitch = (Curve(k + [(n, 0)]) for k in (bk, yk, pk))
    raw = []
    for f in range(n + 1):  # last key = first key: a seamless loop
        st = base_state(rig)
        p, flap = fly_params(f)
        st["arm"] = rig.spread_pose(p[0], p[1], p[2], p[3], p[4], pitch=WING_PITCH)
        st["fan"] = float(p[5])
        stroke = math.sin(2 * math.pi * (f / BEAT - 0.1)) * flap
        climb = 1.4 * math.sin(2 * math.pi * f / n - 0.4)
        st["root_pos"] = np.array([0.0, 0.0, 25.0 * MM])
        st["hips_off"] = np.array([0.0, 0.0, (0.9 * stroke + climb) * MM])
        b = bank(f)
        st["hips_rot"] = (BODY_PITCH + 1.5 * stroke + 2.0 * (1 - flap), 0.0, b)
        st["chest_rot"] = (0.8 * stroke, 0.0, 0.0)
        st["look"] = (look_yaw(f), look_pitch(f), 0.0)  # head stays level through the bank
        st["tail_fan"] = 1.5 * flap + 3.0 * (1 - flap) + 7.0 * abs(b) / 34.0
        st["feet"] = None  # tucked
        st["toe_curl"] = 1.25 * KAPPA_PERCH  # clenched
        raw.append((st, stroke, b))
    vert = np.array([0.9 * s for _st, s, _b in raw])
    accel = np.gradient(np.gradient(vert))
    tail_pitch = spring_follow(-accel * 30.0 + 3.0, 0.25, 0.5)
    tail_roll = spring_follow(np.array([0.5 * b for *_x, b in raw]), 0.2, 0.55)
    fan_s = spring_follow(np.array([st["tail_fan"] for st, *_ in raw]), 0.2, 0.6)
    states = []
    for (st, _s, _b), tp, tr, fs in zip(raw, tail_pitch, tail_roll, fan_s):
        st["tail_rot"] = (tp, 0.0, tr)
        st["tail_fan"] = float(fs)
        states.append(st)
    return states


# ---------------------------------------------------------------- CollectMud

# 7.0 s loop (keys 1 .. MUD_FRAMES + 1): four pecks 1.3-1.9 s apart build the pellet, then 1.5 s standing
# with it (a look to each side) before the next dip, which is the first peck of the loop.
MUD_FRAMES = 210
SCOOPS = [(1, 0.40), (44, 0.65), (82, 0.85), (140, 1.0)]  # frame the bill closes on the mud, pellet size after it
DOWN = [(-14, 1), (30, 44), (68, 82), (124, 140), (196, 211)]  # (start of the dip, bill in the mud) per peck
PELLET_RESET = (192, 202)  # frames: the pellet is pressed back into the mud for the next loop
# Wings: folded along the back with the tips crossed over the tail, as on every photo of a barn swallow
# standing at mud. On the two deepest pecks the bird steadies itself with a quick flick of the folded
# wings (wrists lifted off the back and straight down again, ~0.3 s, the feathers kept closed), the only wing movement on the ground.
FLICKS = [(84, 1.0), (142, 0.8)]  # (centre frame, strength)
FLICK_WIDTH = 3.0  # frames (Gaussian sigma)
FLICK_LIFT_DEG, FLICK_OUT_DEG, FLICK_FAN = 10.0, 3.0, 0.0
# Body near level on the ground (photos); pecking bends the neck and tips the body only a little more,
# so the folded wings and tail stay low over the back instead of rearing up behind.
MUD_BODY_PITCH, MUD_TIP_DEG, MUD_CHEST_DEG = -26.0, 12.0, 12.0
MUD_REACH_MM = (2.0, 2.4)  # hips forward / down at the bottom of a peck
WING_SETTLE_DEG = 4.0  # folded wings sag this much lower on the sides when the body tips forward


def head_down(f):
    """0 = head up, 1 = bill in the mud."""
    v = 0.0
    for a, b in DOWN:
        if a <= f <= b + 10:
            down = ease((f - a) / max(b - a, 1))
            up = ease((f - (b + 2)) / 8.0)
            v = max(v, down * (1 - up))
    return v


def cbump(f, centre, width, n):
    """bump() on a loop of n frames (the clip's ends join)."""
    return bump(f, centre, width) + bump(f + n, centre, width) + bump(f - n, centre, width)


def pellet(f, n):
    """Mud pellet scale: grows over 3 frames after each peck, pressed back into the mud at the loop end."""
    size, prev = 0.0, 0.0
    for fs, sz in SCOOPS:
        size += (sz - prev) * ease((f - fs) / 3.0)
        prev = sz
    a, b = PELLET_RESET
    return size * (1.0 - ease((f - a) / (b - a)))


def mud_states(rig):
    n = MUD_FRAMES
    look_yaw = Curve([(1, 0), (14, 0), (18, 22), (25, 22), (29, 0), (100, 0), (106, 8), (118, 8), (122, 0),
                      (152, 0), (159, -28), (171, -28), (178, 12), (187, 12), (194, 0), (n + 1, 0)])
    look_roll = Curve([(1, 0), (155, 0), (160, -10), (171, -10), (176, 0), (n + 1, 0)])
    body_yaw = Curve([(1, 0), (146, 0), (162, 7), (180, 7), (194, 0), (n + 1, 0)])
    raw = []
    for f in range(1, n + 2):
        st = base_state(rig)
        d = head_down(f) if f > 1 else 1.0
        d = max(d, head_down(f - n), head_down(f + n))  # the last dip wraps into frame 1
        st["root_yaw"] = body_yaw(f)
        st["hips_rot"] = (MUD_BODY_PITCH - MUD_TIP_DEG * d, 0.0, 0.0)
        st["hips_off"] = np.array([0.0, -MUD_REACH_MM[0] * MM * d, (-2.5 - MUD_REACH_MM[1] * d) * MM])
        st["chest_rot"] = (-MUD_CHEST_DEG * d, 0.0, 0.0)
        st["look"] = (look_yaw(f) * (1 - d), 10.0 - 88.0 * d, look_roll(f) * (1 - d))
        # bill: opens just before it reaches the mud, shuts on it (the peck), works the mud after lifting
        jaw = sum(16.0 * cbump(f, b - 3, 1.8, n) for _a, b in DOWN[1:])
        for fs, _size in SCOOPS:
            jaw += 5.0 * cbump(f, fs + 12, 1.6, n) + 4.0 * cbump(f, fs + 16, 1.4, n)
        st["jaw"], st["bill"] = jaw, 0.2 * jaw
        size = pellet(f, n)
        st["mud"], st["mud_out"] = max(size, MUD_HIDDEN), 1.0 if size > 0.01 else 0.0
        flick = min(sum(k * cbump(f, c, FLICK_WIDTH, n) for c, k in FLICKS), 1.0)
        lift = -FLICK_LIFT_DEG * flick + WING_SETTLE_DEG * d
        st["arm"] = rig.drooped(lift, out_deg=FLICK_OUT_DEG * flick) if abs(lift) > 1e-3 else rig.folded
        st["fan"] = float(FLICK_FAN * flick)
        st["toe_curl"] = 0.0  # flat on the mud
        st["throat"] = 1.0 + 0.04 * d
        raw.append((st, d, flick, f))
    # tail: cocked up as the bill goes down (balance), a small answering flick after each wing flick
    tail_lift = spring_follow(np.array([5.0 + 9.0 * dd + 4.0 * fl for _st, dd, fl, _f in raw[:-1]]), 0.2, 0.6)
    tail_lift = np.append(tail_lift, tail_lift[0])
    states = []
    for (st, dd, fl, f), tl in zip(raw, tail_lift):
        st["tail_rot"] = (tl, 0.0, 0.0)
        st["tail_fan"] = 1.5 + 1.5 * dd + 2.0 * fl
        states.append(st)
    return states


# ---------------------------------------------------------------- baking


def bake(rig, name, states, frame_offset=1, skip=()):
    """Keys every bone on every frame, except the bones in skip (left to the clips under it in the NLA)."""
    ob = rig.ob
    ob.animation_data_create()
    old = bpy.data.actions.get(name)
    if old:
        bpy.data.actions.remove(old)
    act = bpy.data.actions.new(name)
    act.use_fake_user = True
    ob.animation_data.action = act
    prev_q = {}
    for i, st in enumerate(states):
        f = i + frame_offset
        B = rig.basis(rig.pose(st))
        for bone in rig.order:
            if bone in skip:
                continue
            pb = ob.pose.bones[bone]
            loc, q, sc = Matrix(B[bone].tolist()).decompose()
            if bone in prev_q and prev_q[bone].dot(q) < 0:
                q = Quaternion((-q.w, -q.x, -q.y, -q.z))
            prev_q[bone] = q
            pb.location = loc
            pb.rotation_quaternion = q
            pb.scale = sc
            pb.keyframe_insert("location", frame=f, group=bone)
            pb.keyframe_insert("rotation_quaternion", frame=f, group=bone)
            pb.keyframe_insert("scale", frame=f, group=bone)
    ad = ob.animation_data
    for tr in list(ad.nla_tracks):
        if tr.name == name:
            ad.nla_tracks.remove(tr)
    track = ad.nla_tracks.new()
    track.name = name
    track.strips.new(name, frame_offset, act)
    ad.action = None
    return act


def reset_pose(ob):
    for pb in ob.pose.bones:
        pb.location = (0, 0, 0)
        pb.rotation_quaternion = (1, 0, 0, 0)
        pb.scale = (1, 1, 1)


CLIPS = ("Sing", "Fly", "CollectMud")
# Fly holds the bill shut and the throat at rest, so it leaves these bones unkeyed: with the Fly and Sing
# tracks both unmuted, Fly (above) drives the body and Sing's bill and throat sing through it, in time with
# the song strip. The viewer layers the same bones of Sing over Fly (src/lib/viewer/swallow.ts, songBones).
SONG_BONES = ("bill_upper", "jaw", "throat")


def add_song_strip(rig_ob, song):
    """The recorded phrase on the scene's sound track, first note on SONG_START, playing only while the
    Sing track is the one being evaluated (driver on the strip's mute)."""
    sc = bpy.context.scene
    se = sc.sequence_editor or sc.sequence_editor_create()
    strips = se.strips if hasattr(se, "strips") else se.sequences
    old = strips.get("SW_Song")
    if old:
        strips.remove(old)
    start = SONG_START - int(round(song["onset"] * FPS))
    strip = strips.new_sound("SW_Song", SONG_WAV, 1, start)
    path = strip.path_from_id("mute")
    sc.driver_remove(path)
    drv = sc.driver_add(path).driver
    drv.type = "SCRIPTED"
    props = [("sing_off", 'animation_data.nla_tracks["Sing"].mute')]
    props += [("solo%d" % i, 'animation_data.nla_tracks["%s"].is_solo' % c) for i, c in enumerate(CLIPS[1:])]
    for name, prop in props:
        var = drv.variables.new()
        var.name, var.type = name, "SINGLE_PROP"
        var.targets[0].id_type = "OBJECT"
        var.targets[0].id = rig_ob
        var.targets[0].data_path = prop
    drv.expression = "max(%s)" % ", ".join(n for n, _p in props)
    sc.sync_mode = "AUDIO_SYNC"
    return start


def write_clip_cues(song):
    """Clip metadata for the GLB (s10 injects it as animation extras) and the TypeScript controller."""
    tl = song["timeline"]
    at = (tl["start"] - 1) / FPS - song["onset"]
    cues = {
        "Sing": {
            "loop": True,
            "cues": [{"type": "audio", "id": "song", "src": song["src"], "at": round(at, 4), "duration": song["duration"]}],
            "markers": {"songStart": round((tl["start"] - 1) / FPS, 4), "songEnd": round((tl["end"] - 1) / FPS, 4),
                        "rattle": round((tl["start"] - 1) / FPS + RATTLE[0], 4)},
            "audio": {"recordist": song["recordist"], "license": song["license"], "sourceUrl": song["sourceUrl"], "xcId": song["xcId"]},
        },
        "Fly": {"loop": True, "cues": [], "markers": {"glide": round(FLAPS[0][1] / FPS, 4), "flap": round(FLAPS[1][0] / FPS, 4),
                                                      "turn": round(TURN[0] / FPS, 4)}},
        "CollectMud": {"loop": True, "cues": [], "markers": {"scoop%d" % (i + 1): round((fs - 1) / FPS, 4) for i, (fs, _s) in enumerate(SCOOPS)}},
    }
    with open(CLIP_CUES, "w", encoding="utf-8") as f:
        json.dump(cues, f, ensure_ascii=False, indent=1)
    return cues


def run():
    rig = Rig()
    song = load_song()
    ad = rig.ob.animation_data
    if ad:
        for tr in list(ad.nla_tracks):
            ad.nla_tracks.remove(tr)
    for old in CLIPS:
        if bpy.data.actions.get(old):
            bpy.data.actions.remove(bpy.data.actions[old])
    bake(rig, "Sing", sing_states(rig, song))
    bake(rig, "Fly", fly_states(rig), skip=SONG_BONES)
    bake(rig, "CollectMud", mud_states(rig))
    reset_pose(rig.ob)
    n = song["timeline"]["frames"]
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end = 1, n
    strip_at = add_song_strip(rig.ob, song)
    write_clip_cues(song)
    return "actions: Sing %d frames (song frames %d-%d, strip at %d), Fly %d, CollectMud %d frames" % (
        n, song["timeline"]["start"], song["timeline"]["end"] - 1, strip_at, FLY_FRAMES, MUD_FRAMES)
