"""Step 8: armature and skin weights. The rest pose is the modelled pose (wings folded, tail closed).

Bones
  root (feet) > hips > chest > neck1 > neck2 > head > bill_upper / jaw;  neck2 > throat (puff, scaled)
  hips > tail > R1..R6 .L/.R;  hips > tibia > tarsus > foot > toe<I..IV><1..5> .L/.R (curl / flatten)
  chest > humerus > forearm > hand, with one bone per flight feather (P1-P9, S1-S9) .L/.R
Coverts were already grouped to the flight feather or arm bone they follow (s07).
"""
import json
import math
import os

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.kdtree import KDTree

import swlib as bt
import swshape as bs
import s04_parts as parts
import s07_feathers as sf

RIG = "SW_Rig"
MM = bt.MM
D4 = np.diag([-1.0, 1.0, 1.0, 1.0])

# Body chain pivots on the side photo (half-res px): a short neck under the big flat head, the body
# inclined ~41 deg as the bird sits upright on the perch.
BODY_PX = {
    "hips": (470, 350),
    "chest": (395, 272),
    "neck1": (366, 218),
    "neck2": (352, 186),
    "head": (343, 158),
    "head_tip": (280, 141),
    "bill_upper": (272, 150),
    "bill_tip": (229, 161),
    "throat": (305, 180),
    "throat_tip": (282, 192),
}
BODY_CHAIN = ["hips", "chest", "neck1", "neck2", "head", "tail"]


def P(name):
    y, z = bs.half_to_bl(*(bs.JAW_HINGE_PX if name == "jaw" else BODY_PX[name]))
    return np.array([0.0, float(y), float(z)])


def toe_bone(spec, k, sfx):
    """Toe segment bone name, e.g. toeIII2.L (segment 2 of the middle toe)."""
    return "toe%s%d%s" % (spec[0], k + 1, sfx)


def dorsal(y_axis):
    """Unit vector perpendicular to y_axis in the sagittal plane, pointing up (local X becomes lateral)."""
    y = np.asarray(y_axis, float)
    z = np.array([0.0, -y[2], y[1]])
    if z[2] < 0 or (abs(z[2]) < 1e-9 and z[1] > 0):
        z = -z
    return z / np.linalg.norm(z)


def bone_specs():
    """(name, head, tail, z_axis, parent) for every bone, in armature (= world) space."""
    specs = [("root", np.zeros(3), np.array([0.0, 0.0, 0.012]), np.array([0.0, -1.0, 0.0]), None)]

    def body(name, a, b, parent):
        h, t = P(a), P(b)
        specs.append((name, h, t, dorsal(t - h), parent))

    body("hips", "hips", "chest", "root")
    body("chest", "chest", "neck1", "hips")
    body("neck1", "neck1", "neck2", "chest")
    body("neck2", "neck2", "head", "neck1")
    body("head", "head", "head_tip", "neck2")
    body("bill_upper", "bill_upper", "bill_tip", "head")
    body("jaw", "jaw", "bill_tip", "head")
    body("throat", "throat", "throat_tip", "neck2")
    ms, mh = (np.array([0.0, *map(float, bs.half_to_bl(*px))]) for px in (parts.MUD_STOW_PX, parts.MUD_HELD_PX))
    specs.append(("mud", ms, mh, dorsal(mh - ms), "jaw"))  # translating along its Y by its length = held

    T = sf.tail_frame()
    specs.append(("tail", T[:3, 3], T[:3, 3] + T[:3, 1] * 8 * MM, T[:3, 2], "hips"))
    meta = json.load(open(os.path.join(sf.BUILD, "feather_atlas.json"), encoding="utf-8"))
    for side, sfx in ((1, ".L"), (-1, ".R")):
        for i in range(1, 7):
            F = sf.rectrix_frame(T, i, side)
            L = sf.rectrix_mm(meta, i) * MM
            specs.append(("R%d%s" % (i, sfx), F[:3, 3], F[:3, 3] + F[:3, 1] * L, F[:3, 2], "tail"))

    for side, sfx in ((1, ".L"), (-1, ".R")):
        heel = np.array([side * parts.HEEL[0], parts.HEEL[1], parts.HEEL[2]]) * MM
        foot = np.array([side * parts.FOOT[0], parts.FOOT[1], parts.FOOT[2]]) * MM
        hip = np.array([side * parts.HIP[0], parts.HIP[1], parts.HIP[2]]) * MM
        lat = np.array([side * 1.0, 0.0, 0.0])
        specs.append(("tibia" + sfx, hip, heel, lat, "hips"))
        specs.append(("tarsus" + sfx, heel, foot, lat, "tibia" + sfx))
        specs.append(("foot" + sfx, foot, foot + np.array([0.0, -6.0, -0.4]) * MM, np.array([0.0, 0.0, 1.0]), "tarsus" + sfx))
        for spec in parts.TOES:
            J = parts.toe_joints(side, spec)
            axes = parts.toe_curl_axes(side, spec)
            parent = "foot" + sfx
            for k in range(parts.TOE_SEGMENTS):
                y = (J[k + 1] - J[k]) / np.linalg.norm(J[k + 1] - J[k])
                name = toe_bone(spec, k, sfx)
                specs.append((name, J[k], J[k + 1], np.cross(axes[k], y), parent))  # local X = curl axis
                parent = name

    folded, _spread, lengths = sf.load_arm()
    wing = []
    for name, _a, _b in sf.ARM_BONES:
        F = folded[name]
        parent = {"humerus": "chest", "forearm": "humerus", "hand": "forearm"}[name]
        wing.append((name, F, lengths[name], parent))
    for sp in sf.feather_specs():
        if not sp["flight"]:
            continue
        F = sf.feather_frame(folded[sp["parent"]], lengths[sp["parent"]], sp, "folded")
        wing.append((sp["bone"], F, sf.feather_length_mm(meta, sp) * MM, sp["parent"]))
    for name, F, L, parent in wing:
        for sfx, M in ((".L", F), (".R", D4 @ F @ D4)):
            par = parent if parent == "chest" else parent + sfx
            specs.append((name + sfx, M[:3, 3], M[:3, 3] + M[:3, 1] * L, M[:3, 2], par))
    return specs


def build_armature():
    bt.remove_object(RIG)
    arm = bpy.data.armatures.new(RIG)
    arm.display_type = "STICK"
    ob = bpy.data.objects.new(RIG, arm)
    bt.collection(bt.COLL_BIRD).objects.link(ob)
    ob.show_in_front = True
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.edit_bones
    for name, head, tail, z, parent in bone_specs():
        b = eb.new(name)
        b.head = Vector(head)
        b.tail = Vector(tail)
        b.align_roll(Vector(z))
        if parent:
            b.parent = eb[parent]
            b.use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.bones["root"].use_deform = False
    for pb in ob.pose.bones:
        pb.rotation_mode = "QUATERNION"
    return ob


# ---------------------------------------------------------------- weights


def _seg_dist(p, a, b):
    e = b - a
    t = np.clip(((p - a) @ e) / (e @ e), 0, 1)
    return np.linalg.norm(p - (a + t[:, None] * e), axis=1)


def _set_groups(ob, weights):
    """weights: dict group -> (N,) array."""
    for vg in list(ob.vertex_groups):
        ob.vertex_groups.remove(vg)
    for g, w in weights.items():
        vg = ob.vertex_groups.new(name=g)
        idx = np.nonzero(w > 1e-4)[0]
        for i in idx:
            vg.add([int(i)], float(w[i]), "REPLACE")


def _weights_at(rig, co):
    """Body skinning weights at world points co (N, 3): the body chain, throat puff, jaw and bill base."""
    bones = rig.data.bones
    seg = {n: (np.array(bones[n].head_local), np.array(bones[n].tail_local)) for n in BODY_CHAIN + ["throat", "jaw"]}
    eps = (2.0 * MM) ** 2
    W = {}
    for n in BODY_CHAIN:
        d = _seg_dist(co, *seg[n])
        W[n] = 1.0 / (d * d + eps) ** 2
    tot = sum(W.values())
    for n in W:
        W[n] = W[n] / tot
    # keep the 3 strongest influences per vertex
    stack = np.stack([W[n] for n in BODY_CHAIN], 1)
    order = np.argsort(-stack, axis=1)
    keep = np.zeros_like(stack, dtype=bool)
    rows = np.arange(len(co))[:, None]
    keep[rows, order[:, :3]] = True
    stack = np.where(keep, stack, 0.0)
    stack /= stack.sum(1, keepdims=True)
    W = {n: stack[:, i] for i, n in enumerate(BODY_CHAIN)}
    # throat puff bone and chin following the lower mandible
    d_t = _seg_dist(co, *seg["throat"])
    w_t = 0.75 * bt.smoothstep(8.5 * MM, 2.5 * MM, d_t)
    jh, jt = seg["jaw"]
    jz = np.array(bones["jaw"].matrix_local)[:3, 2]
    below = ((co - jh) @ jz) < 0
    d_j = _seg_dist(co, jh, jt)
    w_j = 0.8 * bt.smoothstep(4.0 * MM, 1.0 * MM, d_j) * below
    # never above the gape line (except as the corner fold allows): the upper lip / lore stays on the head and
    # bill instead of hanging down into the open mouth as a pointed flap
    top, _seam = parts.gape_split(co)
    px, py = parts._to_half_px(co)
    g = parts._f(parts.GAPE, np.clip(px, parts.BILL_TIP_X, parts.BILL_BASE_X))
    w_j = w_j * np.where(py < g + parts.GAPE_STEP_PX, top, 1.0)
    w_j = np.maximum(w_j, chin_jaw_weight(co))
    w_j = np.maximum(w_j, parts.corner_upper_share(co))
    w_th = w_t * (1 - w_j)
    w_u = bill_base_weight(co) * (1 - w_j) * (1 - w_th)
    rest = 1.0 - np.clip(w_th + w_j + w_u, 0, 1.0)
    for n in BODY_CHAIN:
        W[n] = W[n] * rest
    W["throat"] = w_th
    W["jaw"] = w_j
    W["bill_upper"] = w_u
    return W


def body_weights(rig, ob):
    co = bt.object_verts(ob, world=True)
    W = _weights_at(rig, co)
    pocket_weights(ob, W)
    parts.attach_oral_floor(co, W)
    _set_groups(ob, W)
    parts.gape_faces(ob, parts.gape_material(), W["jaw"])
    drop_torn_faces(ob, W["jaw"])
    W = parts.rebuild_oral_cavity(ob)
    parts.plumage_corner_bridges(ob)
    parts.fair_mouth_skin(ob)  # positions only: weights, UVs and topology unchanged
    parts.seat_skin_under_horn(ob, bpy.data.objects['SW_Bill_Upper'])  # positions only: no skin ledge over the horn base
    parts.smooth_corner_weights(ob)  # corner cheek skin only: spread the jaw weight (no open-mouth crease)
    parts.fix_collar_uvs(ob)  # annulus UVs: continue forehead/chin V, no rim-snapped streaks
    parts.fair_bill_join_3d(ob, bpy.data.objects['SW_Bill_Upper'], bpy.data.objects['SW_Bill_Lower'])  # flush lip, fill gutter behind (no 2-D envelope)
    drop_wire_edges(ob)
    gi = {g.index: g.name for g in ob.vertex_groups}
    W = {k: np.zeros(len(ob.data.vertices)) for k in W}
    for v in ob.data.vertices:
        for g in v.groups:
            W.setdefault(gi[g.group], np.zeros(len(ob.data.vertices)))[v.index] = g.weight
    return W


def drop_wire_edges(ob):
    """Edges left without faces by the aperture cut and the cavity rebuild (FACES_ONLY deletes) draw as black
    wire lines through the open mouth in the viewport. Vertices stay: the weights are indexed by them."""
    me = ob.data
    bm = bmesh.new()
    bm.from_mesh(me)
    wire = [e for e in bm.edges if not e.link_faces]
    bmesh.ops.delete(bm, geom=wire, context="EDGES_FACES")
    bm.to_mesh(me)
    bm.free()
    me.update()
    return len(wire)


TEAR_SPAN = 0.2  # a face whose corners' jaw weights differ by more than this tears open with the gape


def drop_torn_faces(ob, w_jaw):
    """Cut the oral aperture: the parting strip along the gape (s04 gape_faces) back to the rictus, and any
    other skin face right at the gape that the opening jaw would tear. The aperture's rim becomes the lips;
    the oral cup is stitched to it in s04 (rebuild_oral_cavity), its corners forming the rictal flange."""
    me = ob.data
    names = [m.name if m else None for m in me.materials]
    drop_slots = {names.index(n) for n in ("SW_Rictus",) if n in names}
    keep_slots = {names.index(n) for n in ("SW_Gullet",) if n in names}
    co = bt.object_verts(ob)
    px, py = parts._to_half_px(co)
    xb = np.clip(px, parts.BILL_TIP_X, parts.BILL_BASE_X)
    # towards the corner the lips' shares converge (s04 corner_fold): only the parting strip opens there, the
    # skin round it stretches; tearing faces by weight span there cut a box-shaped hole out of the cheek
    near = ((px > parts.FACE_LINE_PX - 8.0) & (px < parts.CORNER_PX - parts.CORNER_TAPER_PX)
            & (np.abs(py - parts._f(parts.GAPE, xb)) < 6.0) & (np.abs(co[:, 0]) < 9.0 * MM))
    bm = bmesh.new();bm.from_mesh(me);bm.verts.ensure_lookup_table()
    original=bm.verts.layers.int.new('sw_oral_original')
    for v in bm.verts:v[original]=v.index
    torn=[]
    for face in bm.faces:
        vs=[v.index for v in face.verts]
        if face.material_index in drop_slots or (face.material_index not in keep_slots and near[vs].all() and np.ptp(w_jaw[vs])>TEAR_SPAN):
            torn.append(face)
    bmesh.ops.delete(bm,geom=torn,context='FACES_ONLY')
    bm.to_mesh(me);bm.free();me.update()
    print('gape aperture: %d faces cut' % len(torn))
    return len(torn)


def gape_weights(rig, ob):
    """Each row of the commissure sheet blends the skin weights of the cheek's upper parting row (head /
    bill base) and lower row (jaw) at its station, by its height in the fold (0 upper, 1 lower)."""
    me = ob.data
    n = len(me.vertices)
    v = np.empty(n, dtype=np.float32)
    me.attributes[parts.GAPE_ATTR].data.foreach_get("value", v)
    up = np.empty(n * 3, dtype=np.float32)
    lo = np.empty(n * 3, dtype=np.float32)
    me.attributes[parts.GAPE_UP_ATTR].data.foreach_get("vector", up)
    me.attributes[parts.GAPE_LO_ATTR].data.foreach_get("vector", lo)
    W_up = _weights_at(rig, up.reshape(-1, 3).astype(np.float64))
    W_lo = _weights_at(rig, lo.reshape(-1, 3).astype(np.float64))
    ns = parts.GAPE_NS
    # in front of the face line the rows ride the bills themselves (the cheek's rows there are part-jaw, part
    # head and would leave the fold hanging below the upper bill): upper row on bill_upper, lower on the jaw
    px, _py = parts._to_half_px(bt.object_verts(ob))
    r = bt.smoothstep(parts.FACE_LINE_PX - 1.0, parts.FACE_LINE_PX + 4.0, px)
    for Wr, bone in ((W_up, "bill_upper"), (W_lo, "jaw")):
        for k in Wr:
            Wr[k] = Wr[k] * r + (1.0 - r) * (1.0 if k == bone else 0.0)
    for Wr in (W_up, W_lo):  # smooth along each row (stations), so neighbouring stations move alike
        for k in Wr:
            a = Wr[k].reshape(-1, ns).copy()
            for _ in range(4):
                a[:, 1:-1] = 0.25 * a[:, :-2] + 0.5 * a[:, 1:-1] + 0.25 * a[:, 2:]
            Wr[k] = a.ravel()
    W = {k: W_up[k] * (1 - v) + W_lo[k] * v for k in W_up}
    _set_groups(ob, W)
    # bow the fold in towards the mouth where it opens (the two rows ride the jaw unequally); where the rows
    # move together (towards the corner) it stays flat, so it never pleats
    opens = np.clip(np.abs(W_lo["jaw"] - W_up["jaw"]) / 0.5, 0.0, 1.0)
    co = bt.object_verts(ob)
    # float64 and clipped: sin(float32 pi) < 0, and a negative ** 0.9 is NaN (the exporter writes it as 0)
    bow = parts.GAPE_BOW_MM * MM * opens * np.clip(np.sin(np.pi * v.astype(np.float64)), 0.0, 1.0) ** 0.9
    co[:, 0] -= np.sign(co[:, 0]) * bow
    bt.set_object_verts(ob, co)
    return W


def palate_weights(ob):
    """Only a short front lip, where the shelf meets the horny-bill vault, rides bill_upper.
    Over the dark culmen-straddling body faces (px 265–291) the shelf is 100% head, so it stays
    in front of those faces instead of swinging up with the mandible (b2 posed: palate py 106
    vs dark py 144)."""
    co = bt.object_verts(ob)
    px, _py = parts._to_half_px(co)
    t = 1.0 - bt.smoothstep(parts.FACE_LINE_PX - 6.0, parts.FACE_LINE_PX + 1.0, px)
    _set_groups(ob, {"bill_upper": t, "head": 1.0 - t})


def pocket_weights(ob, W):
    """The mouth pocket (s04 hollow_mouth) opens as a rounded throat: deeper than its rim, its weight on the
    jaw runs smoothly from its roof (head) to its floor (jaw) instead of splitting at the sides."""
    me = ob.data
    if parts.MOUTH_ATTR not in me.attributes:
        return
    inside = np.zeros(len(me.vertices), dtype=bool)
    me.attributes[parts.MOUTH_ATTR].data.foreach_get("value", inside)
    co = bt.object_verts(ob)
    px, py = parts._to_half_px(co)
    xb = np.clip(px, parts.BILL_TIP_X, parts.BILL_BASE_X)
    g, cu, lw = parts._f(parts.GAPE, xb), parts._f(parts.CULMEN, xb), parts._f(parts.LOWER, xb)
    half = np.where(py < g, 0.8 * parts.PALATE_IN * (g - cu), 0.8 * parts.FLOOR_IN * (lw - g))
    t = (py - g) / np.maximum(half, 1e-3)
    smooth = bt.smoothstep(-0.9, 0.9, t)
    d = inside * bt.smoothstep(parts.MOUTH_POCKET_PX, parts.MOUTH_POCKET_PX + 6.0, px)
    jaw = W["jaw"] * (1 - d) + smooth * d
    others = [k for k in W if k != "jaw"]
    tot = sum(W[k] for k in others)
    scale = np.where(tot > 1e-6, (1 - jaw) / np.maximum(tot, 1e-6), 0.0)
    for k in others:
        W[k] = W[k] * scale
    W["head"] = W["head"] + np.where(tot > 1e-6, 0.0, 1 - jaw)
    W["jaw"] = jaw


# The skin and feathers under and beside the lower mandible ride on it, back to the hinge: the chin
# (interramal) feathers and the malar feathers over the rami, as on photos of singing swallows, where the
# chestnut chin feathers border the black lower mandible all the way to the mouth corners. Only the gape
# line itself stretches (it becomes the fleshy commissure, s05 GAPE material).
CHIN_DEPTH_PX = (7.0, 18.0)  # below the mandible's lower edge: full / none (half-res px, 0.224 mm)
CHIN_SIDE_MM = (4.5, 6.5)  # beside the (buried) mandible's edge: full / none -- the whole lower face out to the cheek lip


def chin_jaw_weight(co):
    px, py = parts._to_half_px(co)
    xb = np.clip(px, parts.BILL_TIP_X, parts.BILL_BASE_X)
    lo = parts._f(parts.LOWER, xb)
    hw = parts._bw(xb) * MM
    top, _seam = parts.gape_split(co)
    deep = bt.smoothstep(lo + CHIN_DEPTH_PX[1], lo + CHIN_DEPTH_PX[0], py)
    side = bt.smoothstep(hw + CHIN_SIDE_MM[1] * MM, hw + CHIN_SIDE_MM[0] * MM, np.abs(co[:, 0]))
    back = bt.smoothstep(bs.JAW_HINGE_PX[0] + 2.0, bs.JAW_HINGE_PX[0] - 12.0, px)
    return top * deep * side * back


# The upper mandible lifts a little when the bill opens (cranial kinesis, s09). The skin and the short
# forehead / loral feathers seated on its base go with it, fading back to the head over a few px, so the
# culmen base slides under the feathers instead of shoving a creased bump up into the forehead.
BILL_BASE_REACH_PX = (1.0, 7.0)  # behind the feather line: full / none
BILL_BASE_ABOVE_PX = (2.0, 9.0)  # above the culmen: full / none
BILL_BASE_W = 0.85


def bill_base_weight(co):
    px, py = parts._to_half_px(co)
    xb = np.clip(px, parts.BILL_TIP_X, parts.BILL_BASE_X)
    cu = parts._f(parts.CULMEN, xb)
    hw = parts._f(parts.HALFW_MM, xb) * MM
    top, _seam = parts.gape_split(co)
    f = parts.FACE_LINE_PX
    back = bt.smoothstep(f + BILL_BASE_REACH_PX[1], f + BILL_BASE_REACH_PX[0], px)
    above = bt.smoothstep(BILL_BASE_ABOVE_PX[1], BILL_BASE_ABOVE_PX[0], cu - py)
    side = bt.smoothstep(hw + 2.5 * MM, hw + 0.8 * MM, np.abs(co[:, 0]))
    return BILL_BASE_W * (1.0 - top) * back * above * side


def rigid(ob, group):
    _set_groups(ob, {group: np.ones(len(ob.data.vertices))})


def leg_weights(rig, ob, sfx):
    """Tibia / tarsus / foot from the 'bt_part' labels, blended across the heel and the foot joint."""
    co = bt.object_verts(ob, world=True)
    part = np.empty(len(co), dtype=np.int32)
    ob.data.attributes["bt_part"].data.foreach_get("value", part)
    bones = rig.data.bones
    heel = np.array(bones["tarsus" + sfx].head_local)
    foot = np.array(bones["foot" + sfx].head_local)
    w_tib = (part == parts.PART_TIBIA).astype(float)
    w_tar = (part == parts.PART_TARSUS).astype(float)
    w_foot = (part == parts.PART_FOOT).astype(float)
    near_heel = (part == parts.PART_TARSUS) * bt.smoothstep(2.6 * MM, 0.4 * MM, np.linalg.norm(co - heel, axis=1)) * 0.5
    w_tib += near_heel
    w_tar -= near_heel
    near_foot = (part == parts.PART_TARSUS) * bt.smoothstep(1.6 * MM, 0.2 * MM, np.linalg.norm(co - foot, axis=1)) * 0.5
    w_foot += near_foot
    w_tar -= near_foot
    groups = {"tibia" + sfx: w_tib, "tarsus" + sfx: w_tar, "foot" + sfx: w_foot}
    # toes: linear blend between neighbouring segment centres along the arc (foot pad = segment 0)
    toe = np.empty(len(co), dtype=np.int32)
    ob.data.attributes["sw_toe"].data.foreach_get("value", toe)
    arc = np.empty(len(co), dtype=np.float32)
    ob.data.attributes["sw_toe_s"].data.foreach_get("value", arc)
    n_seg = parts.TOE_SEGMENTS
    for t_i, spec in enumerate(parts.TOES):
        sel = toe == t_i
        q = arc[sel] / ((spec[3] + spec[4]) / n_seg)  # position in segments, 0 .. n_seg
        centres = np.arange(-0.5, n_seg)  # foot pad, then segment 1 .. n_seg
        W = np.clip(1.0 - np.abs(q[:, None] - centres[None, :]), 0.0, None)
        W[q >= centres[-1], -1] = 1.0
        W /= W.sum(1, keepdims=True)
        groups["foot" + sfx][sel] = W[:, 0]
        for k in range(n_seg):
            name = toe_bone(spec, k, sfx)
            groups.setdefault(name, np.zeros(len(co)))[sel] = W[:, k + 1]
    _set_groups(ob, groups)


def contour_weights(ob, body, body_w, per_card=12):
    """Each card (per_card vertices, root row first) copies the body weights at its root."""
    bco = bt.object_verts(body, world=True)
    kd = KDTree(len(bco))
    for i, c in enumerate(bco):
        kd.insert(c, i)
    kd.balance()
    co = bt.object_verts(ob, world=True)
    names = list(body_w.keys())
    W = {n: np.zeros(len(co)) for n in names}
    for c0 in range(0, len(co), per_card):
        _p, idx, _d = kd.find(co[c0 + 1])
        for n in names:
            W[n][c0 : c0 + per_card] = body_w[n][idx]
    _set_groups(ob, W)


def bind(rig, ob):
    for m in list(ob.modifiers):
        if m.type == "ARMATURE":
            ob.modifiers.remove(m)
    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = rig
    ob.parent = None  # skinned meshes as glTF scene roots (validator-clean); the modifier does the binding


def run():
    rig = build_armature()
    body = bpy.data.objects["SW_Body"]
    body_w = body_weights(rig, body)
    rigid(bpy.data.objects["SW_Bill_Upper"], "bill_upper")
    rigid(bpy.data.objects["SW_Bill_Lower"], "jaw")
    for e in ("SW_Eye_L", "SW_Eye_R"):
        rigid(bpy.data.objects[e], "head")
    rigid(bpy.data.objects["SW_Mud"], "mud")
    leg_weights(rig, bpy.data.objects["SW_Leg_L"], ".L")
    leg_weights(rig, bpy.data.objects["SW_Leg_R"], ".R")
    contour_weights(bpy.data.objects["SW_Contour"], body, body_w)
    contour_weights(bpy.data.objects["SW_Down"], body, body_w, per_card=6)
    names = ["SW_Body", "SW_Bill_Upper", "SW_Bill_Lower", "SW_Eye_L", "SW_Eye_R", "SW_Leg_L", "SW_Leg_R",
             "SW_Wing_L", "SW_Wing_R", "SW_Tail", "SW_Contour", "SW_Scapulars", "SW_Trousers", "SW_Down", "SW_Mud"]
    for n in names:
        bind(rig, bpy.data.objects[n])
    missing = []
    for n in names:
        ob = bpy.data.objects[n]
        for vg in ob.vertex_groups:
            if vg.name not in rig.data.bones:
                missing.append("%s:%s" % (n, vg.name))
    return "rig: %d bones; groups without bone: %s" % (len(rig.data.bones), missing or "none")
