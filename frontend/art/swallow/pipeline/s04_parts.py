"""Step 4: bill (upper/lower mandible, mouth lining, tongue), eyes with eyelids, legs and feet.

Run after s03_body: the eyelids are shaped into the freshly built SW_Body.
Bill and eye positions come from the traced side photo (swshape), so they line up with the head.
"""
import math
import os

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import swlib as bt
import swshape as bs

MM = bt.MM

# ---------------------------------------------------------------- bill profile (half-res photo px)
# Measured on the full-resolution side photo: a short, flat, slightly hooked bill. The culmen rises
# from the tip to the forehead feathers (x ~261); the lower edge is almost straight. Behind the
# feathers the gape keeps running back under the lores to the mouth corner below the front of the
# eye (~296, 156): the very wide hirundine gape, hidden at rest and wide open when singing.
CULMEN = [(228.6, 162.0), (230, 158.6), (232, 156.7), (235, 155.0), (240, 153.2), (245, 151.8), (250, 150.7), (255, 149.8),
          (260, 149.0), (265, 148.4), (270, 148.0), (280, 147.6), (290, 147.4), (296, 147.3)]
GAPE = [(228.6, 162.4), (235, 161.9), (240, 161.5), (245, 161.0), (250, 160.5), (255, 160.0), (260, 159.5), (265, 159.0),
        (270, 158.5), (275, 158.0), (280, 157.5), (285, 157.0), (290, 156.6), (296, 156.2)]
LOWER = [(228.8, 162.8), (232, 163.1), (235, 163.2), (240, 163.3), (245, 163.4), (250, 163.5), (255, 163.6), (260, 164.0),
         (265, 164.6), (270, 165.2), (275, 165.6), (280, 165.8), (285, 165.8), (290, 165.5), (296, 164.8)]
# triangular from above (front photos): ~6.3 mm wide at the feather line, ~11.8 mm across the gape
# (Shah's front photo: the bill base is ~0.28 of the head width, the flanged gape ~0.55)
HALFW_MM = [(228.6, 0.06), (231, 0.37), (235, 0.66), (240, 1.08), (245, 1.53), (250, 2.0), (255, 2.47), (261, 3.15),
            (270, 4.15), (280, 4.95), (290, 5.55), (296, 5.9)]
BILL_TIP_X, BILL_BASE_X = 228.6, 296.0
N_OUT, N_IN = 13, 6  # outer arc / mouth-lining points per bill section

NOSTRIL_PX = (254.5, 151.8)
FACE_LINE_PX = 261.5  # forehead / chin feathers meet the bill here on the photo (nostril left bare)
BILL_BLACK = (0.008, 0.008, 0.009)
GAPE_YELLOW = (0.80, 0.44, 0.05)  # yolk-yellow fleshy rictal flange at the mouth corners
# Mouth lining (linear RGB, per face corner), sampled off the open-billed gutturalis and singing photos
# (median sRGB of the rims ~(225, 160, 80), palate ~(205, 140, 95), throat ~(135, 62, 40)): yolk-yellow
# along the cutting edges and the sides, salmon-pink down the middle of the palate, orange on the floor,
# deepening to red at the back. Paler values wash out to cream under AgX and the studio key light.
MOUTH_EDGE = (0.78, 0.38, 0.04)
MOUTH_FRONT = (0.60, 0.23, 0.10)
MOUTH_BACK = (0.50, 0.17, 0.08)
MOUTH_FLOOR = (0.62, 0.24, 0.04)  # the floor under the tongue is yellow-orange, not pink
TONGUE = (0.50, 0.22, 0.10)
TONGUE_TIP = (0.58, 0.30, 0.13)
TONGUE_PX = (240.0, 285.0)  # tip .. root (half-res px)
TOMIUM = (0.020, 0.018, 0.016)  # the horny cutting edge and the inside of the bill tip stay black
SCALE_PX = 0.35 / (2 * bs.PX_MM)  # pixel distances tuned at 0.35 mm/px (bluethroat pipeline) -> this photo
# inner mouth vault: fraction of the way from the gape line to the culmen (palate) / lower edge (floor).
# 0.28/0.32 read as a shallow box; open-billed photos show a softly arched cavity.
PALATE_IN = 0.50
FLOOR_IN = 0.50


def _f(tab, x):
    t = np.asarray(tab, float)
    return np.interp(x, t[:, 0], t[:, 1])


def _pt(x_px, y_px, lat_mm):
    y, z = bs.half_to_bl(x_px, y_px)
    return (lat_mm * MM, float(y), float(z))


# Behind the feather line the buried mandible edges (and the skin drawn onto them, seat_gape) widen
# only this fraction as fast as the traced gape: the commissure then stays tucked under the lores
# instead of flaring out past the bill's sides when it opens (front photos of singing adults show only a
# thin pale rim at the corners, not a wide flange).
GAPE_NARROW = 0.25


def _bw(x):
    """Half width (mm) of the mandible edges at x (half-res px): the traced width in front of the feather
    line, narrowed behind it (GAPE_NARROW)."""
    h = _f(HALFW_MM, x)
    hf = _f(HALFW_MM, FACE_LINE_PX)
    return np.where(np.asarray(x) > FACE_LINE_PX, hf + GAPE_NARROW * (h - hf), h)


def _upper_loop(x):
    w = float(_bw(x)) * 1.03 + 0.03
    cu, g = _f(CULMEN, x), _f(GAPE, x) + 0.12 * SCALE_PX
    # funnel the cavity toward the face line: a soft rounded opening into the throat, not a yellow bulkhead
    funnel = float(bt.smoothstep(FACE_LINE_PX - 14.0, FACE_LINE_PX + 2.0, x))
    iw = w * (1.0 - 0.70 * funnel)
    vault = PALATE_IN * (1.0 + 0.35 * funnel)
    pts = []
    for k in range(N_OUT):
        phi = math.pi * k / (N_OUT - 1)
        c, s = math.cos(phi), math.sin(phi)
        pts.append(_pt(x, g - (g - cu) * s**1.05, -w * math.copysign(abs(c) ** 0.85, c)))
    for k in range(1, N_IN + 1):
        lat = iw * (1 - 2 * k / (N_IN + 1))
        pts.append(_pt(x, g - vault * (g - cu) * (1 - (lat / max(iw, 1e-6)) ** 2), lat))
    return pts


def _lower_loop(x):
    w = float(_bw(x))
    lo, g = _f(LOWER, x), _f(GAPE, x)
    funnel = float(bt.smoothstep(FACE_LINE_PX - 14.0, FACE_LINE_PX + 2.0, x))
    iw = w * (1.0 - 0.70 * funnel)
    vault = FLOOR_IN * (1.0 + 0.35 * funnel)
    pts = []
    for k in range(N_OUT):
        psi = math.pi * k / (N_OUT - 1)
        c, s = math.cos(psi), math.sin(psi)
        pts.append(_pt(x, g + (lo - g) * s**0.9, w * math.copysign(abs(c) ** 0.8, c)))
    for k in range(1, N_IN + 1):
        lat = -iw * (1 - 2 * k / (N_IN + 1))
        pts.append(_pt(x, g + vault * (lo - g) * (1 - (lat / max(iw, 1e-6)) ** 2), lat))
    return pts


def _loft(loops, tip_pt, base_pt):
    S, L = len(loops), len(loops[0])
    verts = [p for lp in loops for p in lp]
    faces, mats, uvs = [], [], []
    mouth_from = N_OUT - 1
    for s in range(S - 1):
        for i in range(L):
            a, b = s * L + i, s * L + (i + 1) % L
            c, d = (s + 1) * L + (i + 1) % L, (s + 1) * L + i
            faces.append((a, b, c, d))
            mats.append(1 if i >= mouth_from else 0)
            u0, u1, v0, v1 = i / L, (i + 1) / L, s / (S - 1), (s + 1) / (S - 1)
            uvs += [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    ti = len(verts)
    verts += [tip_pt, base_pt]
    for i in range(L):
        faces.append((ti, (i + 1) % L, i))
        mats.append(1 if i >= mouth_from else 0)
        uvs += [(0.5, 0.0), ((i + 1) / L, 0.0), (i / L, 0.0)]
        last = (S - 1) * L
        faces.append((ti + 1, last + i, last + (i + 1) % L))
        mats.append(0)
        uvs += [(0.5, 1.0), (i / L, 1.0), ((i + 1) / L, 1.0)]
    return np.array(verts), faces, mats, uvs


def _floor_px(x):
    lo, g = _f(LOWER, x), _f(GAPE, x)
    return g + FLOOR_IN * (lo - g)


def _tongue():
    """Short, flat, arrow-shaped hirundine tongue lying low in the floor of the wide mouth: a thin blade
    from a fine point, broadest at the backward barbs, the root behind them narrower again. A thick,
    even-width tongue read as a pale peg lying on the lining."""
    xs = np.linspace(*TONGUE_PX, 18)
    loops = []
    for x in xs:
        floor = _floor_px(x)
        f = (x - xs[0]) / (xs[-1] - xs[0])
        hw = 0.08 + 1.27 * min(f / 0.84, 1.0)  # sit inside the floor; a wider tongue showed a sharp pale edge at the sides
        if f > 0.84:
            hw *= 1.0 - 0.45 * ((f - 0.84) / 0.16) ** 1.5
        top, bot = floor - (0.45 + 0.55 * f) * SCALE_PX, floor + 0.30 * SCALE_PX
        lp = []
        for k in range(12):
            a = 2 * math.pi * k / 12
            lp.append(_pt(x, (top + bot) / 2 - (bot - top) / 2 * math.sin(a), hw * math.cos(a)))
        loops.append(lp)
    tip, root = TONGUE_PX[0] - 0.6, TONGUE_PX[1] + 0.6
    v, f, m, u = _loft(loops, _pt(tip, _floor_px(tip) - 0.05 * SCALE_PX, 0), _pt(root, _floor_px(root) - 0.3 * SCALE_PX, 0))
    return v, f, [2] * len(f), u


def _mesh_with_mats(name, verts, faces, mats, uvs, materials, coll=bt.COLL_BIRD):
    ob = bt.mesh_object(name, verts, faces, coll_name=coll, uvs=np.asarray(uvs))
    for m in materials:
        ob.data.materials.append(m)
    ob.data.polygons.foreach_set("material_index", np.asarray(mats, dtype=np.int32))
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(ob.data)
    bm.free()
    ob.data.update()
    return ob


def _to_half_px(co):
    """Blender (Y, Z) -> half-resolution side-photo pixel (inverse of swshape.px_to_bl)."""
    a = math.radians(bs.TILT_DEG)
    ur = (co[:, 1] - bs.REF_BL[0]) / MM
    wr = (co[:, 2] - bs.REF_BL[1]) / MM
    u = ur * math.cos(a) + wr * math.sin(a)
    w = -ur * math.sin(a) + wr * math.cos(a)
    return (u / bs.PX_MM + bs.REF_PX[0]) / 2.0, (-w / bs.PX_MM + bs.REF_PX[1]) / 2.0


def _bill_colors(ob, lower):
    """Glossy black keratin all over (adult); only the rictal flange at the mouth corners is pale
    yellow, as on the open-billed gutturalis photo. The nostril is a dark oval near the base.

    Stored per face corner. The mouth lining and the tongue take their colour from these corners too
    (their materials multiply it in, like three.js does for every primitive that has vertex colours):
    yellow-orange edges, salmon-pink middle that turns red towards the back.
    """
    me = ob.data
    old = me.color_attributes.get("Col")
    if old:
        me.color_attributes.remove(old)
    attr = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    co = bt.object_verts(ob)
    cols = np.tile(np.array([*BILL_BLACK, 1.0]), (len(co), 1))
    px, py = _to_half_px(co)
    g = _f(GAPE, px)
    if lower:
        lo = _f(LOWER, px)
        depth = np.clip((py - g) / np.maximum(lo - g, 1e-6), 0, 1)
        amt = np.zeros(len(px))  # adult outer keratin stays black; rictus is the commissure fold
    else:
        cu = _f(CULMEN, px)
        depth = np.clip((g - py) / np.maximum(g - cu, 1e-6), 0, 1)
        amt = np.zeros(len(px))
    cols[:, :3] = cols[:, :3] * (1 - amt[:, None]) + np.array(GAPE_YELLOW) * amt[:, None]
    if not lower:
        # small oval nostril on the side of the upper mandible, near its base
        nost = (((px - NOSTRIL_PX[0]) / 2.2) ** 2 + ((py - NOSTRIL_PX[1]) / 0.9) ** 2 < 1.0) & (np.abs(co[:, 0]) > 0.7 * MM)
        cols[nost, :3] = 0.002
    loop_vert = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loop_vert)
    loop_cols = cols[loop_vert]
    mat_idx = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("material_index", mat_idx)
    starts = np.empty(len(me.polygons), dtype=np.int32)
    totals = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_start", starts)
    me.polygons.foreach_get("loop_total", totals)
    mouth = mouth_colors(co, px, lower)
    tongue = tongue_colors(px)
    for s, t, m in zip(starts, totals, mat_idx):
        if m == 1:
            loop_cols[s : s + t] = mouth[loop_vert[s : s + t]]
        elif m == 2:
            loop_cols[s : s + t] = tongue[loop_vert[s : s + t]]
    attr.data.foreach_set("color", loop_cols.astype(np.float32).ravel())
    me.color_attributes.active_color = attr


def mouth_colors(co, px, lower):
    """RGBA per vertex for the mouth lining: edge colour across the outer third of the width, salmon-pink
    middle that darkens backwards, a faint darker ridge down the palate, pale flange at the corners."""
    w = np.maximum(_f(HALFW_MM, px), 0.05) * MM
    a = np.clip(np.abs(co[:, 0]) / w, 0.0, 1.0)
    fx = np.clip((px - BILL_TIP_X) / (BILL_BASE_X - BILL_TIP_X), 0.0, 1.0)
    mid = np.array(MOUTH_FRONT)[None] * (1 - fx[:, None] ** 0.8) + np.array(MOUTH_BACK)[None] * fx[:, None] ** 0.8
    if lower:
        mid = mid * 0.35 + np.array(MOUTH_FLOOR)[None] * 0.65
    # broad yolk-yellow band along the sides (the photos' thick yellow rims), peach down the middle
    edge = bt.smoothstep(0.45, 0.85, a)[:, None]
    col = mid * (1 - edge) + np.array(MOUTH_EDGE)[None] * edge
    # the palate's median ridge, choanal slit and rugae are in the oral detail texture (lining_uvs)
    # toward the bill base the lining lies deeper in the mouth, lit only through the gape (CAVITY_OCCLUSION)
    col *= (1.0 - 0.6 * CAVITY_OCCLUSION * bt.smoothstep(240.0, 278.0, px))[:, None]
    # at the feather line the lining runs on into the cavity roof / floor: same colour there (a step showed
    # as a pale band across the palate)
    join = bt.smoothstep(FACE_LINE_PX - 12.0, FACE_LINE_PX, px)[:, None] * (1 - edge)
    col = col * (1 - join) + np.array(FLOOR_ORANGE if lower else PALATE_PEACH)[None] * join
    # the cutting edge itself and the inside of the tip are horn, not mucosa (no red dot at the closed tip)
    horn = np.maximum(bt.smoothstep(0.965, 1.0, a), 1.0 - bt.smoothstep(BILL_TIP_X + 1.5, BILL_TIP_X + 6.0, px))[:, None]
    col = col * (1 - horn) + np.array(TOMIUM)[None] * horn
    return np.concatenate([col / ORAL_DETAIL_BASE, np.ones((len(col), 1))], 1)


def tongue_colors(px):
    f = np.clip((px - TONGUE_PX[0]) / (TONGUE_PX[1] - TONGUE_PX[0]), 0.0, 1.0)[:, None]
    col = np.array(TONGUE_TIP)[None] * (1 - f) + np.array(TONGUE)[None] * f
    col *= (1.0 - 0.5 * CAVITY_OCCLUSION * bt.smoothstep(250.0, 285.0, px))[:, None]
    col *= 1.0 - 0.25 * bt.smoothstep(0.80, 1.0, f)  # the papillate barbs at the back sit in shadow
    return np.concatenate([col, np.ones((len(col), 1))], 1)


# One detail texture for every oral surface (bill linings and the cavity), mapped by rest position: lateral
# offset across (mm), half-res px along the head; roof surfaces on the left half, floor surfaces on the
# right, so the palate runs on unbroken from the upper bill's lining into the cavity roof. Its neutral value
# is ORAL_DETAIL_BASE (the oral colours are divided by it); ridges and papillae lift above it.
ORAL_UV_LAT_MM = 8.0
ORAL_UV_PX = (226.0, 302.0)
ORAL_DETAIL_BASE = 0.86


def oral_uv(co, roof):
    """UV in the oral detail texture of rest-pose points (N, 3); roof: bool or (N,) bool."""
    px, _py = _to_half_px(co)
    s = np.clip(0.5 + co[:, 0] / MM / (2 * ORAL_UV_LAT_MM), 0.002, 0.998)
    u = np.where(roof, 0.0, 0.5) + 0.5 * s
    v = np.clip((px - ORAL_UV_PX[0]) / (ORAL_UV_PX[1] - ORAL_UV_PX[0]), 0.0, 1.0)
    return np.stack([u, v], 1)


def lining_uvs(ob, lower):
    """Mouth-lining corners of a mandible take the oral detail texture's UVs (palate / floor half)."""
    me = ob.data
    mouth = next(i for i, m in enumerate(me.materials) if m.name == "SW_Mouth")
    co = bt.object_verts(ob)
    lv = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", lv)
    uv = np.empty(len(me.loops) * 2, np.float32)
    me.uv_layers[0].data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    sel = np.concatenate([np.arange(p.loop_start, p.loop_start + p.loop_total)
                          for p in me.polygons if p.material_index == mouth])
    uv[sel] = oral_uv(co[lv[sel]], roof=not lower)
    me.uv_layers[0].data.foreach_set("uv", uv.ravel())
    me.update()


def _value_noise(X, Y, cell, seed):
    """Smooth value noise (unit variance) on the grid X, Y, feature size ~cell (same units)."""
    r = np.random.default_rng(seed)
    fx, fy = (X - X.min()) / cell, (Y - Y.min()) / cell
    g = r.standard_normal((int(fy.max()) + 2, int(fx.max()) + 2))
    ix, iy = np.floor(fx).astype(int), np.floor(fy).astype(int)
    tx, ty = fx - ix, fy - iy
    tx, ty = tx * tx * (3 - 2 * tx), ty * ty * (3 - 2 * ty)
    a = g[iy, ix] * (1 - tx) + g[iy, ix + 1] * tx
    b = g[iy + 1, ix] * (1 - tx) + g[iy + 1, ix + 1] * tx
    return a * (1 - ty) + b * ty


def oral_detail_textures(size=1024):
    """(colour multiplier, normal map) of the oral lining, after the open-gape photos. Palate: pale median
    ridge, the choanal slit as a soft red crease with papillate margins, paired palatal ridges diverging
    backwards, faint rugae pointing to the tip, red vessels fanning out from the throat, a transverse row of
    backward papillae before the pharynx. Floor: shallow median groove, the laryngeal mound with its slit
    glottis and papillae behind it. Heights in mm for the normal map."""
    mm_px = 2 * bs.PX_MM
    n = size // 2
    x = ((np.arange(n) + 0.5) / n - 0.5) * 2 * ORAL_UV_LAT_MM
    y = ORAL_UV_PX[0] + (np.arange(size) + 0.5) / size * (ORAL_UV_PX[1] - ORAL_UV_PX[0])
    X, Y = np.meshgrid(x, y)  # rows: v (tip .. throat), columns: lateral mm
    A = np.abs(X)
    ym = (Y - BILL_TIP_X) * mm_px
    ss = bt.smoothstep
    rng = np.random.default_rng(23)

    def band(y0, y1, y2, y3):
        return ss(y0, y1, Y) * (1.0 - ss(y2, y3, Y))

    def tint(C, w, rgb):
        return C * (1.0 - w[..., None] * np.array(rgb))

    pts = (0.5 + 0.5 * np.cos(2 * np.pi * X / 0.28)) ** 8

    def roof():
        H, C = np.zeros_like(X), np.ones(X.shape + (3,))
        w = 0.07 + 0.10 * ss(249.0, 293.0, Y)
        m_slit = band(247.0, 253.0, 291.0, 295.0)
        slit = np.exp(-(X / w) ** 2) * m_slit
        H -= 0.06 * slit
        C = tint(C, slit, (0.10, 0.26, 0.24))
        rim = np.exp(-((A - w - 0.14) / 0.07) ** 2) * m_slit
        pap = rim * (0.5 + 0.5 * np.cos(2 * np.pi * ym / 0.35)) ** 6
        H += 0.025 * rim + 0.02 * pap
        C = tint(C, 0.05 * rim + 0.05 * pap, (-1.0, -1.0, -1.0))
        r = 0.12 + 1.25 * ss(234.0, 292.0, Y)
        ridge = np.exp(-((A - r) / 0.16) ** 2) * band(233.0, 240.0, 288.0, 296.0)
        H += 0.04 * ridge
        C = tint(C, 0.07 * ridge, (-1.0, -1.0, -1.0))
        rug = np.cos(2 * np.pi * (ym + 0.55 * A) / 0.6) * band(234.0, 240.0, 278.0, 286.0) * (1 - ss(1.8, 2.8, A))
        H += 0.012 * rug
        C = tint(C, 0.03 * rug, (-1.0, -1.0, -1.0))
        f = np.clip((Y - 232.0) / 60.0, 0.0, 1.0)
        fan = band(232.0, 242.0, 286.0, 294.0)
        for k in range(14):
            sgn = 1.0 if k % 2 == 0 else -1.0
            a0, d, p = rng.uniform(0.15, 0.4), rng.uniform(0.5, 2.8), rng.uniform(0.7, 1.1)
            xc = sgn * (a0 + d * f ** p) + 0.04 * np.sin(ym * rng.uniform(1.5, 3.0) + rng.uniform(0.0, 6.0))
            vessel = np.exp(-((X - xc) / 0.045) ** 2) * fan * rng.uniform(0.35, 0.8)
            C = tint(C, vessel, (0.05, 0.22, 0.20))
        cross = 1.0 - ss(1.8, 2.6, A)
        row = np.exp(-((Y - 290.5) / 0.9) ** 2) * cross
        H += 0.03 * row * pts
        C = tint(C, 0.06 * row * pts, (-1.0, -1.0, -1.0))
        C = tint(C, 0.08 * np.exp(-((Y - 292.5) / 0.8) ** 2) * cross, (1.0, 1.0, 1.0))
        return H, C

    def floor():
        H, C = np.zeros_like(X), np.ones(X.shape + (3,))
        groove = np.exp(-(X / 0.18) ** 2) * band(236.0, 244.0, 266.0, 274.0)
        H -= 0.03 * groove
        C = tint(C, groove, (0.05, 0.10, 0.10))
        dy = (Y - 291.0) * mm_px
        mound = np.exp(-((X / 0.95) ** 2 + (dy / 1.0) ** 2))
        H += 0.08 * mound
        C = tint(C, mound, (-0.04, 0.02, 0.02))
        glottis = np.exp(-(X / 0.05) ** 2) * np.exp(-((dy / 0.6) ** 4))
        H -= 0.04 * glottis
        C = tint(C, glottis, (0.20, 0.34, 0.32))
        row = np.exp(-((dy - 1.15) / 0.18) ** 2) * (1 - ss(1.0, 1.5, A))
        H += 0.025 * row * pts
        C = tint(C, 0.05 * row * pts, (-1.0, -1.0, -1.0))
        f = np.clip((Y - 236.0) / 50.0, 0.0, 1.0)
        fan = band(236.0, 246.0, 280.0, 288.0)
        for k in range(8):
            sgn = 1.0 if k % 2 == 0 else -1.0
            xc = sgn * (rng.uniform(0.3, 0.6) + rng.uniform(0.4, 2.2) * f) + 0.04 * np.sin(ym * 2.2 + k)
            C = tint(C, np.exp(-((X - xc) / 0.04) ** 2) * fan * rng.uniform(0.2, 0.45), (0.04, 0.16, 0.14))
        return H, C

    halves = [roof(), floor()]
    H = np.concatenate([h for h, _c in halves], 1)
    C = np.concatenate([c for _h, c in halves], 1)
    XX, YY = np.meshgrid(np.arange(size) * (x[1] - x[0]), ym[:, 0])
    C *= (1.0 + 0.03 * _value_noise(XX, YY, 0.45, 5) + 0.015 * _value_noise(XX, YY, 0.15, 6))[..., None]
    color = np.clip(ORAL_DETAIL_BASE * C, 0.0, 1.0)
    dhx = np.gradient(H, x[1] - x[0], axis=1)
    dhy = np.gradient(H, (y[1] - y[0]) * mm_px, axis=0)
    nrm = np.stack([-dhx, -dhy, np.ones_like(H)], -1)
    nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)
    return (bt.np_image(color, "SW_Oral_Detail", path=os.path.join(bt.TEX, "oral_detail.png")),
            bt.np_image(0.5 * nrm + 0.5, "SW_Oral_Normal", path=os.path.join(bt.TEX, "oral_normal.png"),
                        colorspace="Non-Color"))


def mouth_lining(body, material):
    """The head skin in front of the feather line is tucked inside the bill (retract_face). When the bill
    opens that skin spans the back of the mouth, so it gets the gullet / mouth lining material instead
    of the plumage texture (second slot of SW_Body; faces touching the pocket, all inside the bill)."""
    me = body.data
    if material.name not in [m.name for m in me.materials if m]:
        me.materials.append(material)
    slot = [m.name if m else None for m in me.materials].index(material.name)
    attr = me.attributes.get(MOUTH_ATTR)
    if attr is None:
        return 0
    inside = np.zeros(len(me.vertices), dtype=bool)
    attr.data.foreach_get("value", inside)
    # the head's front cap where it lies under the closed upper bill (below the culmen, inside its width)
    co = bt.object_verts(body)
    px, py = _to_half_px(co)
    xb = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    under_bill = (py > _f(CULMEN, xb) - 0.5) & (np.abs(co[:, 0]) < 1.0 * _bw(xb) * MM)
    n = len(me.polygons)
    loop_total = np.empty(n, dtype=np.int32)
    loop_start = np.empty(n, dtype=np.int32)
    me.polygons.foreach_get("loop_total", loop_total)
    me.polygons.foreach_get("loop_start", loop_start)
    verts = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", verts)
    idx = np.empty(n, dtype=np.int32)
    me.polygons.foreach_get("material_index", idx)
    count = 0
    for i in range(n):
        # any corner in the pocket: the strip joining the head's front cap to the pocket is the palate / mouth
        # floor seen through the open bill (only the pocket and that cap touch pocket vertices, both inside the bill)
        vs = verts[loop_start[i] : loop_start[i] + loop_total[i]]
        if inside[vs].all() or (inside[vs].any() and under_bill[vs[~inside[vs]]].all()):
            idx[i] = slot
            count += 1
    me.polygons.foreach_set("material_index", idx)
    me.update()
    return count


def oral_material(name, vertex_color, roughness, specular):
    """Moist oral lining: per-corner colour x the oral detail texture, its relief in the normal map."""
    color, normal = (bpy.data.images.get(n) for n in ("SW_Oral_Detail", "SW_Oral_Normal"))
    if color is None or normal is None:
        color, normal = oral_detail_textures()
    return bt.material_textured(name, color, normal_img=normal, normal_strength=0.8, roughness=roughness,
                                vertex_color=vertex_color, specular=specular, double_sided=False)


def gullet_material():
    return oral_material("SW_Gullet", "OralCol", roughness=0.42, specular=0.10)  # moist mucosa, soft sheen (see SW_Mouth)


# The open gape behind the horny bill: skin above the gape line stays with the head, skin below rides on
# the lower mandible (s08 chin_jaw_weight), so the skin across the line stretches into the soft mouth
# corner. Those faces get the fleshy commissure colour instead of plumage.
GAPE_STEP_PX = 0.25  # the gape line itself: head above, jaw below (half-res px)
GAPE_SIDE_MM = 3.5  # how far beside the mandible's edge the lower face rides on the jaw (s08)
# The hirundine gape runs back under the lores to the rictus below the front of the eye, just in front of
# the jaw hinge (bs.JAW_HINGE_PX): open, the mouth is a wide V that closes to nothing at the hinge (singing
# photos), so no cheek has to stretch between an early corner and the hinge.
CORNER_PX = 290.0
CORNER_TAPER_PX = 10.0  # over this the opening narrows smoothly to nothing at the corner (no cut-off end)
CORNER_FOLD_PX = 10.0  # near the corner the skin under the line reaches the full jaw share over this depth (a soft fold)
# Towards the corner the two lips' jaw shares converge along the gape, not down the cheek: the lower lip's
# falls by LIP_DROP and the upper lip's rises to LIP_RISE, so the slit closes to nothing at the commissure and
# the skin round it only stretches gently (a share stepping over a few px below the line tore the cheek open).
LIP_DROP = 0.48
LIP_RISE = 0.40
CORNER_UP_PX = 7.0  # above the line the upper lip's share fades out over this height
SEAM_PX = (2.5, 8.0)  # skin this close to the gape line (full / none) is drawn in onto the mandibles' edge
SEAM_MAX_MM = 0.15  # behind the feather line the lips stay on the cheek: at most this inset (a line, not a groove)
RICTUS = (0.86, 0.60, 0.16)  # pale yellow fleshy commissure (linear), as on the open-billed photos


SEAM_ATTR = "sw_gape_seam"  # body vertices of the two rows that part along the gape (read by gape_faces; not exported)
SEAM_ROWS = 6  # ring vertices each side of the gape line that are slid along the ring to line up with it


def _row_along_gape(co, loop, seg):
    """The body is a quad grid of rings (s03: ring * loop + k, k = 0 ventral .. seg dorsal, mirrored). The
    gape line crosses the rings' rows at a slant, so a parting along it would cut every quad corner-wise into
    saw teeth. Slide the vertices along each ring near the line (the surface keeps its shape) so that one
    row k* sits on the line and the row under it just below: the parting is then one clean row of quads."""
    n = (len(co) - 2) // loop
    px, py = _to_half_px(co)
    rings = []
    for i in range(n):
        ks = np.arange(seg + 1)
        idx = i * loop + ks
        pm = px[idx].mean()
        if FACE_LINE_PX - 3.0 < pm < BILL_BASE_X + 9.0:
            rings.append(i)
    if not rings:
        return co, np.zeros(len(co), dtype=bool)
    # k* = the row the line crosses mid-mouth
    g_mid = []
    for i in rings:
        idx = i * loop + np.arange(seg + 1)
        g = _f(GAPE, np.clip(px[idx], BILL_TIP_X, BILL_BASE_X))
        g_mid.append(np.interp(0.0, -(py[idx] - g), np.arange(seg + 1)))  # py falls with k
    kstar = int(round(float(np.median(g_mid))))
    out = co.copy()
    seam = np.zeros(len(co), dtype=bool)
    lo, hi = kstar - SEAM_ROWS, kstar + SEAM_ROWS
    for i, kg in zip(rings, g_mid):
        if not (lo + 1.0 < kg < hi - 1.0):
            continue
        idx = i * loop + np.arange(seg + 1)
        pts = co[idx]
        g = _f(GAPE, np.clip(px[idx], BILL_TIP_X, BILL_BASE_X))
        d = py[idx] - g
        ks = np.arange(seg + 1, dtype=float)
        # the two rows that part lie almost on each other: shut, the gape is a closed line, not a slit
        k_below = np.interp(-(GAPE_STEP_PX + 0.06), -d, ks)
        k_above = np.interp(-(GAPE_STEP_PX - 0.06), -d, ks)
        targ = np.concatenate([np.linspace(lo, k_below, kstar - lo), np.linspace(k_above, hi, hi - kstar + 1)])
        new = np.stack([np.interp(targ, ks, pts[:, c]) for c in range(3)], 1)
        out[idx[lo : hi + 1]] = new
        # mirrored half: ring index loop - k for k = 1 .. seg - 1
        mk = np.arange(lo, hi + 1)
        m = (mk >= 1) & (mk <= seg - 1)
        mirror = new[m].copy()
        mirror[:, 0] *= -1
        out[i * loop + (loop - mk[m])] = mirror
        for k in (kstar - 1, kstar):  # the two rows that part: their quads become the fleshy commissure
            seam[i * loop + k] = True
            seam[i * loop + (loop - k)] = True
    return out, seam


def seat_gape(body):
    """Behind the feather line the traced cheek runs 1-2 mm outside the buried mandible edges, so an opening
    bill would split the cheek itself. Line one row of the skin up with the gape line (_row_along_gape) and
    draw the skin along it in onto the edges (the rictal fold, a shallow groove under the feathers when
    shut): open, the face parts exactly along the bill's cutting edges back to the mouth corner, and only
    that row of quads stretches into the fleshy commissure."""
    co, seam = _row_along_gape(bt.object_verts(body), 2 * 32, 32)
    me = body.data
    if SEAM_ATTR in me.attributes:
        me.attributes.remove(me.attributes[SEAM_ATTR])
    me.attributes.new(SEAM_ATTR, "BOOLEAN", "POINT").data.foreach_set("value", seam)
    px, py = _to_half_px(co)
    xb = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    target = _bw(xb) * MM
    w = (1.0 - bt.smoothstep(SEAM_PX[0], SEAM_PX[1], np.abs(py - _f(GAPE, xb))))
    w *= bt.smoothstep(FACE_LINE_PX - 2.0, FACE_LINE_PX + 4.0, px) * (1.0 - bt.smoothstep(CORNER_PX, CORNER_PX + 8.0, px))
    ax = np.abs(co[:, 0])
    out = ax > target
    # full seating only where the skin meets the horn; behind it a deep pull dug the mouth-corner dents
    cap = np.where(px < FACE_LINE_PX + 1.0, np.inf, SEAM_MAX_MM * MM + 3.0 * MM * (1.0 - bt.smoothstep(FACE_LINE_PX + 1.0, FACE_LINE_PX + 5.0, px)))
    new = np.where(out, ax - np.minimum((ax - target) * w, cap), ax)
    co[:, 0] = np.sign(co[:, 0]) * new
    bt.set_object_verts(body, co)
    return int((w * out > 0.5).sum())


REAR_CLEAR = 0.7  # behind the feather line the mandibles' cutting edges draw back into the bill this much
REAR_NARROW = 0.15  # upper mandible, behind the feather line
REAR_NARROW_LO = 0.15  # lower mandible (its lining would stand out past the cheek at the corner as a shelf)
REAR_CLEAR_PX = (FACE_LINE_PX - 1.0, FACE_LINE_PX + 4.0)  # (fraction of the section height) over this ramp


def clear_rear(upper, lower):
    """Behind the feather line the horny mandibles are buried under the skin; there the open mouth is the
    commissure fold (SW_Gape) and the throat (hollow_mouth). Draw the buried edges back into each mandible
    so they do not cut through the fold and the throat as the bill opens (seen from the front they showed
    as jagged teeth)."""
    for ob, lower_jaw in ((upper, False), (lower, True)):
        co = bt.object_verts(ob)
        px, py = _to_half_px(co)
        xb = np.clip(px, BILL_TIP_X, BILL_BASE_X)
        k = REAR_CLEAR * bt.smoothstep(REAR_CLEAR_PX[0], REAR_CLEAR_PX[1], px)
        if lower_jaw:
            lo = _f(LOWER, xb)
            ny = lo - (lo - py) * (1 - k)
            co[:, 0] *= 1.0 - REAR_NARROW_LO * bt.smoothstep(FACE_LINE_PX, FACE_LINE_PX + 4.0, px)
        else:
            cu = _f(CULMEN, xb)
            ny = cu + (py - cu) * (1 - k)
            # and a little narrower, so its buried flanks stay under the lore skin (no notch in the feather edge)
            co[:, 0] *= 1.0 - REAR_NARROW * bt.smoothstep(FACE_LINE_PX, FACE_LINE_PX + 3.0, px)
        y, z = bs.half_to_bl(px, ny)
        co[:, 1], co[:, 2] = y, z
        bt.set_object_verts(ob, co)


BILL_LOFT_S, BILL_LOFT_L = 64, N_OUT + N_IN  # stations x points in _loft; tongue verts on the lower bill come after this


def drop_buried_lining(ob):
    """Behind the feather line the upper horn is buried in the head and the body's oral cavity is the roof
    of the mouth; the horn's own lining there was a second roof a pixel or two above it, which the lifting
    bill and the palate's collar rows cut through as a ragged edge. Its faces go with the edges and vertices
    only they used (run after close_bill_tunnel, the last step that addresses the loft by index; left over,
    those edges draw as black wire lines across the open mouth in the viewport). The lining now ends at the
    horn's base, where the palate curves up behind it."""
    me = ob.data
    mouth = next(i for i, m in enumerate(me.materials) if m.name == "SW_Mouth")
    bm = bmesh.new()
    bm.from_mesh(me)
    buried = [f for f in bm.faces if f.material_index == mouth
              and _to_half_px(np.array([f.calc_center_median()[:]]))[0][0] > FACE_LINE_PX]
    bmesh.ops.delete(bm, geom=buried, context="FACES")
    bm.to_mesh(me)
    bm.free()
    me.update()
    return len(buried)


def close_bill_tunnel(ob, lower=False):
    """Conform the inner lining to a thin horn shell, not a pinched funnel.

    The old .3-width funnel and edge collapse made ~1mm slabs and hard wedges.
    Preserve EVERY outer vertex, including rear clearance and tucked lower rami;
    derive the inner arc from that actual cleared outer section with .12mm wall.
    """
    co=bt.object_verts(ob)
    if len(co)<BILL_LOFT_S*BILL_LOFT_L:return 0
    for si in range(BILL_LOFT_S):
        b=si*BILL_LOFT_L
        px,py=_to_half_px(co[b:b+N_OUT]);x=float(px[0])
        width=abs(float(co[b,0]))/MM;g=float(py[0]);height=abs(float(py[N_OUT//2])-g)
        thickness=min(.12/(2*bs.PX_MM),height*.3)
        for k in range(1,N_IN+1):
            u=math.cos(math.pi*k/(N_IN+1))
            arc=max(0,1-abs(u)**(2/(.8 if lower else .85)))**(.45 if lower else .525)
            co[b+N_OUT+k-1]=_pt(x,g+(1 if lower else -1)*(height-thickness)*arc,(-1 if lower else 1)*width*u)
    bt.set_object_verts(ob,co)
    _bill_colors(ob,lower)
    return BILL_LOFT_S*N_IN


def seal_palate_to_pocket(palate, body):
    """Loft the last palate stations onto one resampled pocket-roof curve
    (same lateral parameterization). Nearest-neighbour snap crumpled the
    roof in b5; a regular lerp onto a single target curve keeps the grid."""
    pco = bt.object_verts(palate)
    bco = bt.object_verts(body)
    me = body.data
    if MOUTH_ATTR not in me.attributes:
        return 0
    inside = np.zeros(len(me.vertices), dtype=bool)
    me.attributes[MOUTH_ATTR].data.foreach_get("value", inside)
    if not inside.any():
        return 0
    bpx, bpy = _to_half_px(bco)
    xb = np.clip(bpx, BILL_TIP_X, BILL_BASE_X)
    g = _f(GAPE, xb)
    roof = inside & (bpy < g - 0.2)
    if int(roof.sum()) < 6:
        roof = inside
    nlat = 11
    n = len(pco)
    if n % nlat:
        return 0
    ns = n // nlat
    rco = bco[roof]
    rpx, rpy = bpx[roof], bpy[roof]
    # join band: under the lores, not the single deepest needle at the cup
    band = (rpx >= FACE_LINE_PX + 8.0) & (rpx <= 304.0)
    if int(band.sum()) < 6:
        band = np.ones(len(rco), dtype=bool)
    src = rco[band]
    spx, spy = rpx[band], rpy[band]
    slat = src[:, 0]
    half = max(float(np.percentile(np.abs(slat), 90)), 2.0 * MM)
    half_mm = min(half / MM, 5.2)
    mid_m = np.abs(slat) <= 0.35 * half
    side_m = np.abs(slat) >= 0.55 * half
    mid_py = float(np.median(spy[mid_m])) if mid_m.any() else float(np.median(spy))
    edge_py = float(np.median(spy[side_m])) if side_m.any() else mid_py
    ts = np.linspace(-1.0, 1.0, nlat)
    n_seal = 0
    n_blend = 5
    start = max(0, ns - n_blend)
    # Keep each station's px (b7 retracted the last rows from 298 to ~286, which
    # shortened the vault from the front and opened a gap behind the shelf).
    # Only blend py and lat onto the roof curve at that station.
    for si in range(start, ns):
        t = (si - start) / max(n_blend - 1, 1)
        t = t * t
        mid = pco[si * nlat + nlat // 2]
        px_i = float(_to_half_px(mid[None])[0][0])
        for j in range(nlat):
            vi = si * nlat + j
            tj = float(ts[j])
            tgt = np.asarray(_pt(px_i, edge_py + (mid_py - edge_py) * (1.0 - tj * tj), tj * half_mm), dtype=np.float64)
            pco[vi] = pco[vi] * (1.0 - t) + tgt * t
            n_seal += 1
    bt.set_object_verts(palate, pco)
    return n_seal


def tuck_rami(lower):
    """Behind the mouth corner the lower jaw's rami run on under the cheek: narrow and drop them a little so
    their edges stay under the skin there as the jaw opens."""
    co = bt.object_verts(lower)
    px, py = _to_half_px(co)
    k = bt.smoothstep(CORNER_PX - 2.0, CORNER_PX + 8.0, px)
    co[:, 0] *= 1.0 - 0.18 * k
    t = math.radians(bs.TILT_DEG)
    dw = -0.6 * MM * k  # down (photo "w"), untilted
    co[:, 1] -= dw * math.sin(t)
    co[:, 2] += dw * math.cos(t)
    bt.set_object_verts(lower, co)


def gape_split(co):
    """0 above the gape line, 1 below it (ramped across GAPE_BAND_PX); and the seam zone right at the
    mandible edges, back to the mouth corner."""
    px, py = _to_half_px(co)
    xb = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    g = _f(GAPE, xb)
    hw = _f(HALFW_MM, xb) * MM
    # a clean parting along the bill that closes to nothing at the corner, where the cutting edges meet:
    # towards the corner the lower lip follows the jaw less (corner_fold), the chin below it fully, so the
    # opening narrows into a soft fold; past the corner the cheek skin just stretches (soft ramp)
    soft = 0.02 + 1.2 * np.clip(px - (CORNER_PX + 1.5), 0.0, None)
    base = np.clip((py - g - GAPE_STEP_PX) / soft + 0.5, 0.0, 1.0)
    lip = 1.0 - LIP_DROP * corner_fold(px)
    top = base * (lip + (1.0 - lip) * bt.smoothstep(g + GAPE_STEP_PX, g + GAPE_STEP_PX + CORNER_FOLD_PX, py))
    seam = (np.abs(co[:, 0]) < hw + 0.8 * MM) & (px < CORNER_PX + 4.0) & (px > FACE_LINE_PX - 6.0)
    return top, seam


def corner_fold(px):
    """0 along the open part of the gape .. 1 at the mouth corner (where the lips' jaw shares meet)."""
    return bt.smoothstep(CORNER_PX - CORNER_TAPER_PX, CORNER_PX + 1.0, px)


def corner_upper_share(co):
    """Jaw share of the upper lip near the corner: rises to LIP_RISE at the commissure and fades out up the
    cheek and behind the corner. Only the skin beside the mandible's edge (the lips), not the pocket."""
    px, py = _to_half_px(co)
    xb = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    g = _f(GAPE, xb)
    above = py < g + GAPE_STEP_PX
    up = 1.0 - bt.smoothstep(0.0, CORNER_UP_PX, g - py)
    behind = 1.0 - bt.smoothstep(CORNER_PX + 1.5, CORNER_PX + 8.0, px)
    lips = np.abs(co[:, 0]) > _bw(xb) * MM
    return LIP_RISE * corner_fold(px) * up * behind * above * lips


def gape_material():
    mat = bt.material_flat("SW_Rictus", (0.045, 0.018, 0.011), roughness=0.60, specular=0.025, double_sided=True)
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bt.sock(bsdf, "Subsurface Weight").default_value = 0.0  # soft, fleshy (Blender look only; glTF ignores it)
    bt.sock(bsdf, "Subsurface Radius").default_value = (1.0, 0.45, 0.25)
    bt.sock(bsdf, "Subsurface Scale").default_value = 0.0006
    return mat


def gape_faces(body, material, jaw_w=None):
    """Faces stretched across the gape line (one corner above it, one below) -> the commissure material.
    Given the jaw weights (s08), every face near the gape line that the opening bill tears (one corner on
    the head, one on the jaw) is taken, so no plumage triangle stretches into the opening."""
    me = body.data
    if material.name not in [m.name for m in me.materials if m]:
        me.materials.append(material)
    slot = [m.name if m else None for m in me.materials].index(material.name)
    co = bt.object_verts(body)
    top, zone = gape_split(co)
    px, py = _to_half_px(co)
    xb = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    attr = me.attributes.get(SEAM_ATTR)
    seam_v = np.zeros(len(co), dtype=bool)
    if attr is not None:
        attr.data.foreach_get("value", seam_v)
    # the parting rows run on the cheek behind the feather line (seat_gape keeps them there)
    near = (np.abs(py - _f(GAPE, xb)) < 5.0) & (px > FACE_LINE_PX - 6.0) & (px < CORNER_PX + 1.0)
    n = len(me.polygons)
    loop_total = np.empty(n, dtype=np.int32)
    loop_start = np.empty(n, dtype=np.int32)
    me.polygons.foreach_get("loop_total", loop_total)
    me.polygons.foreach_get("loop_start", loop_start)
    verts = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", verts)
    idx = np.empty(n, dtype=np.int32)
    me.polygons.foreach_get("material_index", idx)
    count = 0
    for i in range(n):
        vs = verts[loop_start[i] : loop_start[i] + loop_total[i]]
        if jaw_w is not None:
            hit = seam_v[vs].all() and near[vs].all() and jaw_w[vs].max() - jaw_w[vs].min() > 0.04
        else:
            hit = zone[vs].all() and top[vs].min() < 0.5 < top[vs].max()
        if hit and idx[i] == 0:
            idx[i] = slot
            count += 1
    me.polygons.foreach_set("material_index", idx)
    me.update()
    return count



# ---------------------------------------------------------------- the commissure (rictal fold)
# On photos of singing adults (front and 3/4) the open mouth is one smooth cavity: yellow palate and floor,
# mauve throat, and at each side a soft, continuous pale-yellow fold of skin joining the upper and lower
# cutting edges back to the mouth corner. It is its own small sheet here (SW_Gape), not the cheek skin torn
# open: the cheek faces the opening tears are removed (s08 drop_torn_faces) and, each side, a fine grid
# spans that slot from the upper row of the parting (seat_gape; rides the head / bill base) to the lower
# row (rides the jaw), bowed in towards the mouth, with a lip tucked under the skin beyond each row so no
# crack shows. Its rows blend the two rows' skin weights (s08 gape_weights), so at any opening it spans the
# gap smoothly; shut, it is folded flat along the gape and shows only as a thin pale line.
GAPE_OBJ = "SW_Gape"
GAPE_NS, GAPE_NV = 24, 15  # stations back to the corner x rows from the upper to the lower row
# Real adult rictus (Alpsdake open gape, Sharp / Laitche singing): a small rounded fleshy fold at the
# corner where the cutting edges meet the face. There is no membrane filling the rear opening and no
# thick vertical column. Mid-height of the front edge must recede almost to the corner (a deep C);
# the lips stay on the cutting edges. A 1.7 mm inward bow read as a pink tube in side close-ups.
GAPE_FRONT_CURVE_PX = 14.0  # mid-height recedes almost to the corner (deep C, not a vertical door/column)
GAPE_CURVE_EXP = 2.0  # recede only toward mid-height; lips stay tight on the cutting edges
GAPE_SHEET_FRONT = FACE_LINE_PX  # lip strips reach the face line; mid-span faces only at the corner pad
GAPE_BACK_PX = CORNER_PX + 12.0  # small rictus pad sits under the cheek, past the corner
GAPE_TUCK_PX = (1.5, 1.0)  # thin lip strips along both cutting edges, to close the side slot without a wall
GAPE_IN = 0.90  # the sheet runs this fraction of the parting rows' width (just inside the skin)
GAPE_BOW_MM = 0.22  # a hint of rounding only; 1.7 mm made a thick pink tube in side view
GAPE_ATTR = "sw_gape_v"  # 0 upper row .. 1 lower row (read by s08 gape_weights; not exported)
GAPE_UP_ATTR, GAPE_LO_ATTR = "sw_gape_up", "sw_gape_lo"  # the two rows' points at each station (s08)
GAPE_RIM = (0.90, 0.55, 0.14)  # richer yellow-orange rictus, as on the gutturalis / singing photos
GAPE_DEEP = (0.80, 0.32, 0.20)  # salmon-pink mid-fold, blending into the mouth lining


def _smooth01(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _parting_rows(body, side):
    """The two rows of the cheek that part along the gape (seat_gape), one side: px -> (py offset from the
    gape line, half width mm) for the upper and the lower row."""
    me = body.data
    seam = np.zeros(len(me.vertices), dtype=bool)
    me.attributes[SEAM_ATTR].data.foreach_get("value", seam)
    co = bt.object_verts(body)
    px, py = _to_half_px(co)
    g = _f(GAPE, np.clip(px, BILL_TIP_X, BILL_BASE_X))
    pocket = np.zeros(len(me.vertices), dtype=bool)
    if MOUTH_ATTR in me.attributes:
        me.attributes[MOUTH_ATTR].data.foreach_get("value", pocket)
    sel = seam & ~pocket & (np.sign(co[:, 0]) == side) & (np.abs(co[:, 0]) > 1e-6) & (px < GAPE_BACK_PX + 1.0)
    rows = []
    for m in (sel & (py < g + GAPE_STEP_PX), sel & (py >= g + GAPE_STEP_PX)):
        o = np.argsort(px[m])
        x, oy, w = px[m][o], (py - g)[m][o], np.abs(co[m, 0])[o] / MM
        # a smooth fit, not the vertex zig-zag (it would crumple the sheet)
        deg = min(2, len(x) - 1)
        rows.append((x, np.polyval(np.polyfit(x, oy, deg), x), np.polyval(np.polyfit(x, w, deg), x)))
    return rows


def build_gape(body, material):
    verts, faces, vs, cols, uvv, ups, los, pxs = [], [], [], [], [], [], [], []
    vrows = [-GAPE_TUCK_PX[0]] + list(np.linspace(0.0, 1.0, GAPE_NV)) + [1.0 + GAPE_TUCK_PX[1]]
    for side in (1.0, -1.0):
        up, lo = _parting_rows(body, side)
        p0 = max(float(up[0][0]), float(lo[0][0]), GAPE_SHEET_FRONT)
        base = len(verts)
        for j, vr in enumerate(vrows):
            tuck = vr < 0 or vr > 1
            v = min(max(vr, 0.0), 1.0)
            arch = math.sin(math.pi * v)
            front = p0 + GAPE_FRONT_CURVE_PX * arch ** GAPE_CURVE_EXP
            for i in range(GAPE_NS):
                u = i / (GAPE_NS - 1)
                px = front + (GAPE_BACK_PX - front) * u
                g = float(_f(GAPE, px))
                ou, wu = np.interp(px, up[0], up[1]), np.interp(px, up[0], up[2])
                ol, wl = np.interp(px, lo[0], lo[1]), np.interp(px, lo[0], lo[2])
                if tuck:
                    py = g + (ou - vr if vr < 0 else ol + (vr - 1.0))
                    lat = GAPE_IN * 0.97 * (wu if vr < 0 else wl)
                else:
                    py = g + ou * (1 - v) + ol * v
                    lat = GAPE_IN * (wu * (1 - v) + wl * v)  # bowed in by s08 gape_weights, as far as it opens
                # cheek parting is wider than the mandible; at the visible front that stuck out as
                # yellow teeth when closed (rest gape |x| 6.1 mm vs bill ~3.2 mm). Clamp to the bill
                # at the front, ease toward the cheek only under the feathers at the back.
                bill_w = float(_bw(px))
                lat = min(lat, bill_w * (0.82 + 0.28 * u))
                # front edge tucks into the closed cutting-edge seam: a thin line, not yellow teeth
                front_t = (1.0 - u) ** 2
                lat = lat * (1.0 - 0.45 * front_t)
                if not tuck:
                    py = g + (py - g) * (1.0 - 0.80 * front_t * arch)
                verts.append(_pt(px, py, side * lat))
                pxs.append(px)
                ups.append(_pt(px, g + ou, side * wu))
                los.append(_pt(px, g + ol, side * wl))
                vs.append(v)
                uvv.append((u, v))
                deep = arch * (0.3 + 0.7 * u)
                cols.append(tuple(np.array(GAPE_RIM) * (1 - deep) + np.array(GAPE_DEEP) * deep))
        nr = len(vrows)
        for j in range(nr - 1):
            v0 = min(max(float(vrows[j]), 0.0), 1.0)
            v1 = min(max(float(vrows[j + 1]), 0.0), 1.0)
            # lip / tuck strips may run along the cutting edges from the face line;
            # mid-height faces only at the corner pad — a full-height C from the
            # face line was the pink column / pillar (b1–b6) or a side hole (b7).
            # Only the tuck-to-lip quads (one face-row along each cutting edge).
            # A 0.22 band of mid-adjacent rows became yellow triangles in the
            # open mouth and a closed tooth (b8).
            lip_strip = (
                vrows[j] < 0 or vrows[j + 1] < 0
                or vrows[j] > 1 or vrows[j + 1] > 1
            )
            for i in range(GAPE_NS - 1):
                a = base + j * GAPE_NS + i
                q = (a, a + 1, a + GAPE_NS + 1, a + GAPE_NS)
                # Test the cutting-edge station, not mid-vert px (the C already
                # recedes mid past the corner, so a min(qpx) test never drops the wall).
                u0 = i / (GAPE_NS - 1)
                u1 = (i + 1) / (GAPE_NS - 1)
                lip_px = GAPE_SHEET_FRONT + (GAPE_BACK_PX - GAPE_SHEET_FRONT) * u0
                if lip_strip or lip_px >= CORNER_PX - 1.5:
                    faces.append(q if side > 0 else q[::-1])
    uvv = np.array(uvv)
    ob = bt.mesh_object(GAPE_OBJ, np.array(verts), faces, coll_name=bt.COLL_BIRD,
                        uvs=np.concatenate([uvv[list(f)] for f in faces]))
    me = ob.data
    me.materials.append(material)
    me.attributes.new(GAPE_ATTR, "FLOAT", "POINT").data.foreach_set("value", np.array(vs, np.float32))
    me.attributes.new(GAPE_UP_ATTR, "FLOAT_VECTOR", "POINT").data.foreach_set("vector", np.array(ups, np.float32).ravel())
    me.attributes.new(GAPE_LO_ATTR, "FLOAT_VECTOR", "POINT").data.foreach_set("vector", np.array(los, np.float32).ravel())
    attr = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    lv = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    c = np.concatenate([np.array(cols), np.ones((len(cols), 1))], 1)[lv]
    attr.data.foreach_set("color", c.astype(np.float32).ravel())
    me.color_attributes.active_color = attr
    me.update()
    return ob


PALATE_OBJ = "SW_Palate"


def build_palate(material):
    """Vaulted palatal shelf inside the upper mandible. Open, it hides the forehead/lore plumage that
    would otherwise show as a dark band on the roof (Alpsdake / Sharp: the roof is continuous lining).
    Closed, it stays inside the bill — narrower than the keratin, and above the gape line."""
    # Rest-pose inspect (t14/inspect_b3): dark culmen plumage sits at px 265–291, py ~144–153,
    # |x|<=6 mm, all on the head (no pocket verts). A shelf that rides bill_upper flies up with
    # the mandible (posed palate py 106–119 vs dark py 142–146) and, worse, lat was passed in
    # metres to _pt (which expects mm) so the mesh was a ~0 mm-wide centreline and covered nothing.
    # Place a real inner roof just inside the culmen, from the bill vault to past the dark span,
    # width in mm inside the keratin, mostly skinned to the head so it stays in front of those faces.
    xs = np.linspace(FACE_LINE_PX - 4.0, 298.0, 24)
    nlat = 11
    verts, faces, cols, uvs = [], [], [], []
    for si, x in enumerate(xs):
        g, cu = float(_f(GAPE, x)), float(_f(CULMEN, x))
        # _pt wants millimetres. In front of the feather line, stay inside the mandible.
        # Behind it, widen under the lores (dark faces reach |x|~6 mm) but stay inside the head.
        back = float(bt.smoothstep(FACE_LINE_PX - 1.0, FACE_LINE_PX + 10.0, x))
        w = min(float(_bw(x)) * 0.88 + 2.2 * back, 5.4)
        # b3 sat at py 149–152, overlapping the dark faces (py 142–153), so from below the
        # camera looked at feathers through the same space. Sit clearly in front of py_max
        # 153.2, still above the gape (~158) so the closed bill hides it.
        mid_rise = 0.32 * (g - cu)
        edge_rise = 0.24 * (g - cu)
        # last stations drop smoothly toward the pocket / gape so the posterior U-notch closes
        # without snapping verts onto the coarse pocket (that crumpled the roof in b5)
        end = float(bt.smoothstep(286.0, 298.0, x))
        mid_rise *= 1.0 - 0.55 * end
        edge_rise *= 1.0 - 0.45 * end
        fx = (x - xs[0]) / (xs[-1] - xs[0])
        mid = np.array(MOUTH_FRONT) * (1.0 - fx ** 0.8) + np.array(MOUTH_BACK) * fx ** 0.8
        for j, t in enumerate(np.linspace(-1.0, 1.0, nlat)):
            lat = w * t
            rise = edge_rise + (mid_rise - edge_rise) * (1.0 - t * t)
            verts.append(_pt(x, g - rise, lat))
            ridge = 0.12 * max(1.0 - abs(t) / 0.28, 0.0)
            cols.append(tuple(mid * (1.0 - ridge)))
            uvs.append(((t + 1.0) / 2.0, si / (len(xs) - 1)))
    for si in range(len(xs) - 1):
        for j in range(nlat - 1):
            a = si * nlat + j
            b = a + 1
            c = (si + 1) * nlat + j + 1
            d = (si + 1) * nlat + j
            # winding so the normal points into the mouth (toward the gape / lower bill)
            faces.append((a, d, c, b))
    uv_faces = np.concatenate([np.array(uvs)[list(f)] for f in faces])
    ob = bt.mesh_object(PALATE_OBJ, np.array(verts), faces, coll_name=bt.COLL_BIRD, uvs=uv_faces)
    me = ob.data
    me.materials.append(material)
    attr = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    lv = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    c = np.concatenate([np.array(cols), np.ones((len(cols), 1))], 1)[lv]
    attr.data.foreach_set("color", c.astype(np.float32).ravel())
    me.color_attributes.active_color = attr
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    # normals must point toward the gape (into the mouth), not out through the culmen
    toward_gape = 0.0
    for f in bm.faces:
        c = f.calc_center_median()
        px, py = _to_half_px(np.array([[c.x, c.y, c.z]]))
        g = float(_f(GAPE, float(px[0])))
        gy, gz = bs.half_to_bl(float(px[0]), g)
        to_gape = Vector((0.0, float(gy) - c.y, float(gz) - c.z))
        if to_gape.length > 1e-9:
            toward_gape += f.normal.dot(to_gape.normalized())
    if toward_gape < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return ob


def gape_export_normals(ob):
    """Shut, the sheet is folded flat, so its rest normals point up / down; three.js skins the rest normals.
    For the export they are set to face sideways (as the open fold does): rotations of the head and jaw are
    about the lateral axis, so they stay right at every opening. (Blender itself recomputes them.)"""
    co = bt.object_verts(ob)
    n = np.zeros_like(co)
    n[:, 0] = np.sign(co[:, 0])
    ob.data.normals_split_custom_set_from_vertices([tuple(r) for r in n])


def gape_sheet_material():
    return bt.material_textured("SW_Gape", bt.white_image(), roughness=0.50, vertex_color="Col", specular=0.32, double_sided=True)


def build_bill(mats):
    # dense enough at the base too (the edges narrow and the rami tuck in there; coarse steps read as teeth)
    xs = BILL_TIP_X + (BILL_BASE_X - BILL_TIP_X) * np.linspace(0, 1, 64) ** 1.15
    g_tip = _f(GAPE, BILL_TIP_X + 0.5)
    tip_u = _pt(BILL_TIP_X + 0.1, g_tip - 0.1, 0)
    tip_l = _pt(BILL_TIP_X + 0.2, g_tip + 0.2, 0)
    xb = BILL_BASE_X
    base_u = _pt(xb + 0.6, (_f(CULMEN, xb) + _f(GAPE, xb)) / 2, 0)
    base_l = _pt(xb + 0.6, (_f(GAPE, xb) + _f(LOWER, xb)) / 2, 0)
    v, f, m, u = _loft([_upper_loop(x) for x in xs], tip_u, base_u)
    up = _mesh_with_mats("SW_Bill_Upper", v, f, m, u, [mats["bill"], mats["mouth"]])
    _bill_colors(up, lower=False)
    v, f, m, u = _loft([_lower_loop(x) for x in xs], tip_l, base_l)
    tv, tf, tm, tu = _tongue()
    V, F, U = bt.merge_parts([(v, f, u), (tv, tf, tu)])
    lo = _mesh_with_mats("SW_Bill_Lower", V, F, list(m) + tm, U, [mats["bill"], mats["mouth"], mats["tongue"]])
    _bill_colors(lo, lower=True)
    return up, lo


def retract_face(body, reach_px=5.0 * SCALE_PX):
    """The traced head silhouette runs over the bill base; pull the skin hugging the bill in front of the
    feather line onto (just inside) the bill so the exposed bill and nostril match the photo. Only skin
    within reach_px of the bill outline moves, fading with distance, so forehead and chin slope onto it."""
    co = bt.object_verts(body)
    px, py = _to_half_px(co)
    zone = (px < FACE_LINE_PX + 8.0 * SCALE_PX) & (px > BILL_TIP_X)
    if not zone.any():
        return 0
    x = np.clip(px[zone], BILL_TIP_X, BILL_BASE_X)
    cu, lo = _f(CULMEN, x), _f(LOWER, x)
    yc, h = (cu + lo) / 2.0, np.maximum((lo - cu) / 2.0, 0.05)  # half-res px
    hw = np.maximum(_f(HALFW_MM, x), 0.05) * MM
    dy, dx = py[zone] - yc, co[zone, 0]
    rho = np.sqrt((dy / h) ** 2 + (dx / hw) ** 2)
    k = np.where(rho > 0.9, 0.9 / np.maximum(rho, 1e-6), 1.0)
    off = np.maximum(np.maximum(cu - py[zone], py[zone] - lo), 0.0)  # px above the culmen / below the lower edge
    w = (1.0 - bt.smoothstep(FACE_LINE_PX - 2.0 * SCALE_PX, FACE_LINE_PX + 8.0 * SCALE_PX, px[zone])) * (1.0 - bt.smoothstep(0.0, reach_px, off))
    k = 1.0 + (k - 1.0) * w
    ny, nz = bs.half_to_bl(px[zone], yc + dy * k)
    co[zone, 0] = dx * k
    co[zone, 1], co[zone, 2] = ny, nz
    bt.set_object_verts(body, co)
    return int((w > 0.5).sum())


MOUTH_POCKET_PX = FACE_LINE_PX - 2.0 * SCALE_PX  # skin in front of this is fully inside the bill
MOUTH_DEPTH_PX = 30.0  # the tucked-in skin is turned inside out into a pocket this deep (to the rictus)
MOUTH_ATTR = "sw_mouth"  # body vertices of that pocket (read by mouth_lining in s05; not exported)


def hollow_mouth(body):
    """Turn the skin cap tucked inside the bill (retract_face) inside out: a pocket running back between
    the mouth linings towards the mouth corners, narrowing as it goes. Closed it stays inside the bill;
    open, its upper half follows the head and its lower half the jaw (s08), so the gullet shows deep in
    the mouth instead of a skin plug filling the gape."""
    co = bt.object_verts(body)
    px, py = _to_half_px(co)
    sel = px < MOUTH_POCKET_PX
    if not sel.any():
        return 0
    x0, y0 = px[sel], py[sel]
    cu, lo, g = _f(CULMEN, x0), _f(LOWER, x0), _f(GAPE, x0)
    yc, h = (cu + lo) / 2.0, np.maximum((lo - cu) / 2.0, 0.05)
    hw = np.maximum(_f(HALFW_MM, x0), 0.05) * MM
    ny, nx = (y0 - yc) / h, co[sel, 0] / hw  # position in the bill section, ~unit ellipse
    depth = np.clip((MOUTH_POCKET_PX - x0) / max(MOUTH_POCKET_PX - x0.min(), 1e-6), 0.0, 1.0)
    x1 = MOUTH_POCKET_PX + MOUTH_DEPTH_PX * depth**0.7
    # deepen the centre of the back into a rounded cup (the deepest pocket verts used to sit in a
    # 2 px-deep slab around px 291–293, which read as a flat pink pharyngeal wall)
    rho = np.sqrt(np.clip(ny, -1.0, 1.0) ** 2 + np.clip(nx, -1.0, 1.0) ** 2)
    # sides must also reach the palate's back (~298); a centre-only cup left a
    # width-0 needle at px 298–306 and a U-gap beside it
    x1 = x1 + (12.0 + 8.0 * (1.0 - np.clip(rho, 0.0, 1.0) ** 2)) * depth
    cu1, lo1, g1 = _f(CULMEN, x1), _f(LOWER, x1), _f(GAPE, x1)
    # inside the linings: palate PALATE_IN of the way up to the culmen, floor FLOOR_IN down to the lower edge
    up, down = 0.8 * PALATE_IN * (g1 - cu1), 0.8 * FLOOR_IN * (lo1 - g1)
    # The U-notch was a width gap: palate back is 5.4 mm, pocket roof was ~2.5 mm
    # because shrink grew with depth. Rim stays inside the bill; under the lores
    # the roof widens to meet the palate, then the very back cups in, sides rounded.
    join = bt.smoothstep(0.15, 0.50, depth)
    back = bt.smoothstep(0.72, 1.0, depth)
    w_bill = 0.85 * _bw(x1) * MM
    w_join = 5.15 * MM
    w_ref = w_bill * (1.0 - join) + w_join * join
    side = 0.78 + 0.22 * (1.0 - np.clip(rho, 0.0, 1.0) ** 2)
    shrink = (1.0 - 0.12 * back) * side
    rim = 1.0 - bt.smoothstep(0.0, 0.35, depth)  # the rim stays where retract_face put it
    y_in = g1 + np.where(ny < 0, up, down) * ny * shrink
    x_in = w_ref * nx * shrink
    y_new = y0 * rim + y_in * (1 - rim)
    x_new = co[sel, 0] * rim + x_in * (1 - rim)
    px_new = x0 * rim + x1 * (1 - rim)
    ny_bl, nz_bl = bs.half_to_bl(px_new, y_new)
    co[sel, 0], co[sel, 1], co[sel, 2] = x_new, ny_bl, nz_bl
    bt.set_object_verts(body, co)
    me = body.data
    if MOUTH_ATTR in me.attributes:
        me.attributes.remove(me.attributes[MOUTH_ATTR])
    me.attributes.new(MOUTH_ATTR, "BOOLEAN", "POINT").data.foreach_set("value", sel)
    return int(sel.sum())


def oral_floor_target(px, py, lat, original=True):
    """Anatomical jaw attachment below the gape, limited to the mouth-local floor."""
    off=np.asarray(py)-_f(GAPE,px)
    target=bt.smoothstep(1.,3.,off)*(1-bt.smoothstep(273.,302.,px))
    if original:
        target=bt.smoothstep(1.,3.,off)*(1-bt.smoothstep(5.,8.,off))*bt.smoothstep(257.,260.,px)*(1-bt.smoothstep(273.,286.,px))
        target=np.where(np.abs(lat)/MM<=_bw(px)+.35,target,0.)
    return target


def attach_oral_floor(co,W):
    # Correct BEFORE deciding which cheek faces are torn: a lower floor face
    # whose old jaw weights were .95/.65 is not a face to delete at all.
    px,py=_to_half_px(co);target=np.maximum(W['jaw'],oral_floor_target(px,py,co[:,0]))
    old=W['jaw'].copy();scale=np.divide(1-target,1-old,out=np.zeros_like(old),where=(1-old)>1e-8)
    for name in W:
        if name!='jaw':W[name]*=scale
    W['jaw']=target


# ---------------------------------------------------------------- the oral cavity (stitched into the body in s08)
# Open-billed photos (Alpsdake gutturalis, Sharp, Laitche): one smooth vaulted cavity behind the horny bill:
# yolk-yellow inner rims along the lips and round the rictal flanges at the corners, a peach-pink arched
# palate with a dark median choanal slit and low ridges, a yellow-orange floor, and deep in the middle the
# red pharynx. Built in the rest pose (head frame) as rows from the aperture rim into the head: the roof
# arches up under the cleared rear of the upper horn (which stays hidden above it), the floor dips over the
# lower horn's, and both narrow into the throat just in front of the jaw hinge.
CAVITY_ROWS = 18
THROAT_PX = 298.0
THROAT_LAT_MM = 1.4
# vault height above / depth below the gape line on the midline (half-res px): at the feather line it
# continues the horny palate and floor, towards the throat it closes in
ROOF_H_PX = [(256.0, 8.5), (262.0, 8.2), (266.0, 7.0), (272.0, 6.0), (280.0, 5.0), (288.0, 3.8), (294.0, 2.8), (300.0, 2.0)]
FLOOR_D_PX = [(256.0, 4.3), (262.0, 4.2), (272.0, 4.0), (282.0, 3.6), (290.0, 3.0), (300.0, 2.0)]
LIP_YELLOW = (0.78, 0.38, 0.04)  # linear RGB (see MOUTH_EDGE)
PALATE_PEACH = (0.60, 0.21, 0.10)
FLOOR_ORANGE = (0.66, 0.23, 0.04)
FLANGE_PALE = (0.80, 0.42, 0.06)
CAVITY_OCCLUSION = 0.55  # the lining deeper in is lit only through the gape (baked: real-time viewers have no AO)
PHARYNX = (0.24, 0.04, 0.02)
GULLET_DEEP = (0.05, 0.008, 0.005)  # the throat pole: the gullet's opening, in shadow
GAPE_HAIRLINE = (0.06, 0.03, 0.015)


def oral_tissue_color(t, phi, sig, lat, lips=1.0):
    """Oral lining colour at depth t (0 rim .. 1 throat), angle phi round the mouth (pi/2 roof, 0 / pi the
    corners), jaw share sig (0 roof .. 1 floor) and lateral position lat (mm). lips: 1 for rows from the lips
    (yellow inner rim), 0 for rows from the collar, which continue the horny palate / floor."""
    base = np.array(PALATE_PEACH) * (1 - sig) + np.array(FLOOR_ORANGE) * sig
    # the stretched corner walls are mucosa with only a narrow pale flange at the rictus (photos), not a
    # broad yellow band along the cheek
    side = abs(math.cos(phi)) ** 8
    base = base * (1 - 0.3 * side) + np.array(FLANGE_PALE) * 0.3 * side
    lip = (1 - float(bt.smoothstep(0.02, 0.13, t))) * lips
    col = base * (1 - lip) + np.array(LIP_YELLOW) * lip
    # the choanal slit and the palate's fine relief are in the oral detail texture (a soft red crease there;
    # darkened here as well it read as a black line down the palate)
    col = col * (1 - CAVITY_OCCLUSION * float(bt.smoothstep(0.06, 0.65, t)))
    deep = float(bt.smoothstep(0.50, 1.0, t)) ** 1.4
    col = col * (1 - deep) + np.array(PHARYNX) * deep
    pole = float(bt.smoothstep(0.86, 1.0, t)) ** 1.6
    col = col * (1 - pole) + np.array(GULLET_DEEP) * pole
    # shut, the lips' parting (and the chin's collar under the lower horn) reads as a fine dark line; the
    # upper collar has none (it showed as a dark stripe across the palate behind the horn)
    edge = (1 - float(bt.smoothstep(0.0, 0.13, t))) * max(lips, float(bt.smoothstep(0.5, 0.9, sig)))
    col = col * (1 - 0.8 * edge) + np.array(GAPE_HAIRLINE) * 0.8 * edge
    return (*(col / ORAL_DETAIL_BASE), 1.0)


def _rim_angles(q, qx, qy, qlat):
    """Angle round the mouth of each vertex of the ordered aperture rim: pi/2 at the top of the collar, 0 / pi
    at the two corners (+x / -x), -pi/2 under the chin; spread between them by arc length, so the long lips
    take most of each quadrant."""
    n = len(q)
    g = _f(GAPE, np.clip(qx, BILL_TIP_X, BILL_BASE_X))
    cen = np.abs(qlat) < 0.35
    up_c, lo_c = np.nonzero(cen & (qy < g))[0], np.nonzero(cen & (qy > g))[0]
    j_top, j_bot = int(up_c[np.argmin(qy[up_c])]), int(lo_c[np.argmax(qy[lo_c])])
    pos, neg = np.nonzero(qlat > 0)[0], np.nonzero(qlat < 0)[0]
    j_cp, j_cn = int(pos[np.argmax(qx[pos])]), int(neg[np.argmax(qx[neg])])
    order = (np.arange(n) + j_top) % n
    rank = np.empty(n, int)
    rank[order] = np.arange(n)
    s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(q[np.append(order, order[0])], axis=0), axis=1))])
    first, second = (j_cp, j_cn) if rank[j_cp] < rank[j_cn] else (j_cn, j_cp)
    sgn = -1.0 if first == j_cp else 1.0
    a_s = [0.0, s[rank[first]], s[rank[j_bot]], s[rank[second]], s[n]]
    a_phi = [90.0 + sgn * k * 90.0 for k in range(5)]
    return np.radians(np.interp(s[rank], a_s, a_phi))


def oral_relief(t, phi, lat):
    """Anatomical relief of the oral lining (open-gape photos): on the palate a pair of longitudinal
    ridges flanking the dark choanal slit, low lateral folds and a transverse row of backward papillae
    before the throat; a shallow median groove on the floor. Returns (py offset in half-res px, positive
    = down, and a colour multiplier). Zero at the lips and at the throat so rim and pole are untouched."""
    fade = float(bt.smoothstep(0.12, 0.30, t)) * (1.0 - float(bt.smoothstep(0.80, 0.97, t)))
    s = math.sin(phi)
    roof = float(bt.smoothstep(0.15, 0.6, s))
    floor = float(bt.smoothstep(0.15, 0.6, -s))
    a = abs(lat)
    ridges = math.exp(-((a - 0.85) / 0.36) ** 2)
    cleft = math.exp(-(lat / 0.20) ** 2) * float(bt.smoothstep(0.30, 0.50, t))
    folds = math.exp(-((a - 2.0) / 0.45) ** 2)
    papillae = math.exp(-((t - 0.76) / 0.05) ** 2) * (1.0 - math.exp(-(lat / 0.5) ** 2) * 0.5)
    groove = math.exp(-(lat / 0.55) ** 2)
    # the lining is sampled ~0.3 mm apart: relief finer or taller than this aliased into crumples, so the
    # geometry only carries the broad ridges and the median cleft; the shading carries the rest
    dpy = fade * (roof * (0.45 * ridges + 0.20 * papillae - 0.30 * cleft) + floor * 0.35 * groove)
    shade = 1.0 + fade * (roof * (0.10 * ridges + 0.05 * folds - 0.10 * papillae - 0.10 * cleft) - floor * 0.08 * groove)
    return dpy, shade


RIM_SMOOTH = 2.0  # Gaussian sigma (rim vertices) of the rim copy the deeper cavity rows start from
PALATE_RIDE_PX = (264.5, 276.0)  # the roof rides the upper bill whole to just behind the horn's base, none by here


def _ring_smooth(vals, sigma):
    """Gaussian smoothing of per-vertex values along a closed loop (index space)."""
    r = int(np.ceil(3.0 * sigma))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    pad = np.concatenate([vals[-r:], vals, vals[:r]])
    return np.convolve(pad, k / k.sum(), mode="valid")


def _taubin(verts, iters=10, lam=0.5, mu=-0.53):
    """Taubin (lambda | mu) smoothing of the given BMesh vertices over their edge neighbours: irons out folds
    and ripples without shrinking the surface. The other vertices stay put."""
    vs = list(verts)
    nb = [[e.other_vert(v) for e in v.link_edges] for v in vs]
    for _ in range(iters):
        for k in (lam, mu):
            new = [v.co + (sum((u.co for u in n), Vector()) / len(n) - v.co) * k for v, n in zip(vs, nb)]
            for v, c in zip(vs, new):
                v.co = c


def _cavity_width(qx, qlat):
    """Half-width (mm) of the cavity along the gape, read off the rim: the collar at the feather line, the
    lips back to the corner, then closing in to the throat."""
    collar = np.abs(qlat[qx < FACE_LINE_PX + 1.0]).max()
    lips = qx > FACE_LINE_PX + 1.0
    xs, ws = qx[lips], np.abs(qlat[lips])
    stations = np.arange(np.floor(xs.min()), np.ceil(xs.max()) + 1.0, 1.0)
    env = np.array([ws[np.abs(xs - s) < 2.5].max() if (np.abs(xs - s) < 2.5).any() else np.nan for s in stations])
    keep = ~np.isnan(env)
    wx = np.concatenate([[FACE_LINE_PX - 8.0, FACE_LINE_PX], stations[keep], [THROAT_PX]])
    wv = np.concatenate([[collar, collar], env[keep], [THROAT_LAT_MM + 0.2]])
    return wx, np.maximum.accumulate(wv[: len(wv) - 1]).tolist() + [wv[-1]]


def _vault_py(x, lat, sig, wx, wv):
    """Rest height (half-res px) of the cavity wall at station x, lateral lat (mm): the roof (sig 0) arches up
    from the lips to ROOF_H_PX on the midline, the floor (sig 1) dips FLOOR_D_PX; corner rows in between."""
    w = float(np.interp(x, wx, wv))
    u = min(abs(lat) / max(w, 1e-6), 1.0)
    prof = math.sqrt(max(1.0 - u * u, 0.0))
    g = float(_f(GAPE, x))
    roof = g - float(np.interp(x, *zip(*ROOF_H_PX))) * prof
    floor = g + float(np.interp(x, *zip(*FLOOR_D_PX))) * prof
    return roof * (1.0 - sig) + floor * sig


def rebuild_oral_cavity(body):
    """Replace the skin cap tucked inside the bill with the oral cavity, stitched to the aperture rim.

    The faces touching the pocket (hollow_mouth) are removed; what is left open is one rim: the collar round
    the bill at the feather line and the two lips of the parting back to the corners (s08 drop_torn_faces).
    Rows run from every rim vertex into the head to a throat ring at THROAT_PX: the roof rows (from the upper
    collar and upper lips) climb the palate vault, the floor rows dip, the corner rows (lips' shares
    converging) form the rictal webs. Each row keeps its rim vertex's jaw share, so open, the roof stays with
    the head (the front with the upper bill), the floor rides the jaw and the corners span between them.
    The outer forehead/chin annulus keeps plumage; only the inner cup is mucosa (OralCol).
    Called after the body weights and cheek aperture have been established in s08.
    """
    me = body.data
    inside=np.zeros(len(me.vertices),bool);me.attributes[MOUTH_ATTR].data.foreach_get('value',inside)
    bm=bmesh.new();bm.from_mesh(me);bm.verts.ensure_lookup_table()
    origids=bm.verts.layers.int.get('sw_oral_original')
    if origids is None:
     origids=bm.verts.layers.int.new('sw_oral_original')
     for v in bm.verts:v[origids]=v.index
    oldw={v:{body.vertex_groups[g.group].name:g.weight for g in me.vertices[v.index].groups} for v in bm.verts}
    bmesh.ops.delete(bm,geom=[f for f in bm.faces if any(inside[v.index] for v in f.verts)],context='FACES_ONLY')
    adj={}
    for e in bm.edges:
     if e.is_boundary:
      a,b=e.verts;adj.setdefault(a,[]).append(b);adj.setdefault(b,[]).append(a)
    assert adj and all(len(v)==2 for v in adj.values())
    first=min(adj,key=lambda v:v.index);rim=[first];prev=None;cur=first
    while True:
     nxt=next(v for v in adj[cur] if v!=prev)
     if nxt==first:break
     assert nxt not in rim
     rim.append(nxt);prev,cur=cur,nxt
    assert len(rim)==len(adj),(len(rim),len(adj))
    print('continuous oral rim:', len(rim), 'shared vertices')
    q=np.array([v.co[:] for v in rim]);qx,qy=_to_half_px(q);qlat=q[:,0]/bt.MM
    rw=[oldw[v] for v in rim]
    uvlayer=bm.loops.layers.uv.active
    ruv=[next((l[uvlayer].uv.copy() for f in v.link_faces for l in f.loops if l.vert==v),Vector((0,0))) for v in rim]
    phi = _rim_angles(q, qx, qy, qlat)
    sig = bt.smoothstep(0.15, 0.85, np.array([w.get('jaw', 0.0) for w in rw]))
    lips = bt.smoothstep(FACE_LINE_PX, FACE_LINE_PX + 3.0, qx)
    # where the collar drops down the side of the bill base into the gape, several rim vertices stand one
    # above the other: their rows met on the vault in a cluster that ran backwards and pleated the palate.
    # Deeper rows start from a copy of the rim smoothed along it (the rim itself stays exact).
    sx, sy, slat, ssig = (_ring_smooth(v, RIM_SMOOTH) for v in (qx, qy, qlat, sig))
    wx, wv = _cavity_width(qx, qlat)
    newweights={};newverts=set();newfaces=[];oralcoords={v:(0.,phi[j],sig[j],qlat[j],lips[j]) for j,v in enumerate(rim)};oralshade={};oralrelief={}
    slot=next(i for i,m in enumerate(me.materials) if m.name=='SW_Gullet')
    last=rim
    for it in range(1, CAVITY_ROWS + 1):
     t = it / CAVITY_ROWS
     a = float(bt.smoothstep(0.0, 0.22, t))  # rim height -> vault
     c = t ** 0.8  # inward a little faster than back: the lips turn in over the first rows
     b = float(bt.smoothstep(0.0, 0.3, t))  # raw rim -> smoothed rim
     row=[]
     for j,v in enumerate(rim):
      x0, y0 = qx[j] + (sx[j] - qx[j]) * b, qy[j] + (sy[j] - qy[j]) * b
      l0, s0 = qlat[j] + (slat[j] - qlat[j]) * b, sig[j] + (ssig[j] - sig[j]) * b
      x = x0 + (THROAT_PX - x0) * t
      lat_t = THROAT_LAT_MM * math.cos(phi[j])
      lat = l0 + (lat_t - l0) * c
      carry = y0 + float(_f(GAPE, x)) - float(_f(GAPE, x0))  # the rim's height, carried down the gape slope
      py = carry * (1 - a) + _vault_py(x, lat, s0, wx, wv) * a
      relief, shade = oral_relief(t, phi[j], lat)
      co=_pt(x,py,lat)
      nv=bm.verts.new(co);nv[origids]=-1;row.append(nv);newverts.add(nv);oralcoords[nv]=(t,phi[j],sig[j],lat,lips[j]);oralshade[nv]=shade;oralrelief[nv]=relief
      # keep the rim's jaw share down the row; the upper-bill share and any neck / throat-puff shares fade
      # with depth into the head. The roof right behind the horn rides the upper bill whole (prokinesis:
      # the palatines slide with it), else the lifting horn's lining parts from the roof and opens a gap
      # into the horn.
      fb = 1.0 - float(bt.smoothstep(0.0, 0.45, t))
      fo = 1.0 - float(bt.smoothstep(0.0, 0.5, t))
      pal = (1.0 - float(bt.smoothstep(PALATE_RIDE_PX[0], PALATE_RIDE_PX[1], x))) * (1.0 - s0)
      ws = {'jaw': rw[j].get('jaw', 0.0), 'bill_upper': max(rw[j].get('bill_upper', 0.0) * fb, pal)}
      for k, w in rw[j].items():
       if k not in ('head', 'jaw', 'bill_upper'):
        ws[k] = w * fo
      total = sum(ws.values())
      if total > 1.0:
       ws = {k: w / total for k, w in ws.items()}
      ws['head'] = max(0.0, 1.0 - sum(ws.values()))
      newweights[nv]=ws
     for j in range(len(rim)):
      n=(j+1)%len(rim);f=bm.faces.new((last[j],last[n],row[n],row[j]));f.material_index=slot;f.smooth=True;newfaces.append((f,t))
     last=row
    pole=bm.verts.new(_pt(THROAT_PX+1.5,float(_f(GAPE,THROAT_PX)),0));pole[origids]=-1;newverts.add(pole);newweights[pole]={'head':.5,'jaw':.5};oralcoords[pole]=(1.,0.,0.5,0.,0.)
    for j in range(len(rim)):
     f=bm.faces.new((last[j],last[(j+1)%len(rim)],pole));f.material_index=slot;f.smooth=True;newfaces.append((f,1.0))
    # Neighbouring stretches of the rim (collar, lips, corners) send their rows to different depths, which
    # folded the lining where they meet: smooth the cavity (rim fixed), then lay the relief on top.
    _taubin(newverts, iters=10)
    for v, r in oralrelief.items():
     v.co.z -= r * 2.0 * bs.PX_MM * MM
    # Remove disconnected old pocket vertices only; all original surviving vertices stay in place.
    bmesh.ops.delete(bm,geom=[v for v in bm.verts if not v.link_faces],context='VERTS')
    bm.verts.index_update();bm.faces.index_update();bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces))
    # Per-corner oral colors, independent of the plumage texture.
    col=bm.loops.layers.float_color.get('OralCol') or bm.loops.layers.float_color.new('OralCol')
    for face in bm.faces:
     for loop in face.loops:loop[col]=(1.0,1.0,1.0,1.0)
    for f,t in newfaces:
     # The annulus starts on the OUTER forehead/chin, before turning under the horn.
     # Preserve actual external skin material there; oral tissue starts inside.
     cc=np.array(f.calc_center_median()[:])[None];cx,cy=_to_half_px(cc)
     outside=(cy[0]<_f(CULMEN,cx)[0] or cy[0]>_f(LOWER,cx)[0]) and cx[0]<FACE_LINE_PX+3
     if outside:
      f.material_index=0
      for l in f.loops:
       nearest=int(np.linalg.norm(q-np.array(l.vert.co[:]),axis=1).argmin());l[uvlayer].uv=ruv[nearest]
     for l in f.loops:
      # small rounded warm perimeter; the throat darkens continuously with actual depth
      if f.material_index==slot:
       c=oral_tissue_color(*oralcoords[l.vert]);k=oralshade.get(l.vert,1.0);l[col]=(c[0]*k,c[1]*k,c[2]*k,1.0)
      else:l[col]=(1.0,1.0,1.0,1.0)
     if f.material_index==slot:
      roof=np.mean([oralcoords[l.vert][2] for l in f.loops])<0.5
      for l,uv in zip(f.loops,oral_uv(np.array([l.vert.co[:] for l in f.loops]),roof)):l[uvlayer].uv=uv
    built={f for f,_t in newfaces}
    for f in bm.faces:
     if f.material_index==slot and f not in built:
      cc=np.array([l.vert.co[:] for l in f.loops]);cx,cy=_to_half_px(cc)
      roof=cy.mean()<_f(GAPE,np.clip(cx,BILL_TIP_X,BILL_BASE_X)).mean()
      for l,uv in zip(f.loops,oral_uv(cc,roof)):l[uvlayer].uv=uv
    weights={v.index:newweights[v] if v in newweights else oldw[v] for v in bm.verts}
    # Triangulate only after the anatomical aperture/cup is complete. Doing
    # it before cap removal changes which boundary faces get classified oral.
    # No vertices are added here; the just-captured integer-index weights stay
    # valid even though BMesh invalidates Python element hashes in operators.
    ngons=[face for face in bm.faces if len(face.verts)>4]
    if ngons:
     print('triangulated final cheek-neighbor ngons:',len(ngons))
     bmesh.ops.triangulate(bm,faces=ngons,quad_method='BEAUTY',ngon_method='BEAUTY')
    assert len(bm.verts)==len(weights)
    bm.to_mesh(me);bm.free();me.update()
    for group in body.vertex_groups:group.remove(list(range(len(me.vertices))))
    for i,ws in weights.items():
     for k,w in ws.items():
      if w>1e-8:body.vertex_groups[k].add([i],w,'REPLACE')

    # Return weights in the NEW index space, so nearby feather cards retain correct attachments.
    keys={k for ws in weights.values() for k in ws}
    W={k:np.array([weights[i].get(k,0.0) for i in range(len(me.vertices))]) for k in keys}
    # s08's existing group writer drops influences <=1e-4; retain those original groups.
    assert np.allclose(sum(W.values()),1.0,atol=1e-3), 'oral weights must stay normalized'
    return W


FAIR_MAX_MM = 1.4  # outward lift limit for the mouth-corner skin (fills the sunken collar, no new bulge)
FAIR_PX = (FACE_LINE_PX + 0.3, FACE_LINE_PX + 24.5)  # stretch of skin behind the feather line that is faired
BODY_LOOP = 64  # s03 ring layout: ring * BODY_LOOP + k


def _upper_hull(s, r):
    """Concave-down envelope of the points (s ascending): r lifted onto the chords of the upper hull."""
    hull = []
    for j in range(len(s)):
        while len(hull) >= 2:
            a, b = hull[-2], hull[-1]
            if (s[b] - s[a]) * (r[j] - r[a]) - (r[b] - r[a]) * (s[j] - s[a]) >= 0:
                hull.pop()
            else:
                break
        hull.append(j)
    return np.interp(s, s[hull], r[hull])


def fair_mouth_skin(body, iters=40, rate=0.5):
    """Fill the sunken collar the closed bill left around the mouth corners and the bill base.

    seat_gape / retract_face drew a ring of lore, cheek and chin skin onto the mandibles, ~2 mm in
    from the cheek just behind it: lips and rictus read as sunk in. Along each ring row of the skin,
    lift the stretch from the feather line to past the mouth corner onto its convex envelope about
    the bill axis (outward only, capped), then fill any remaining local dents along the normal.
    Only outer plumage skin moves; topology, UVs and weights are untouched; the aperture rim, oral
    cavity, skin tucked under the exposed horn and everything away from the mouth stay fixed.
    """
    me = body.data
    bm = bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table()
    orig = np.array([v.co[:] for v in bm.verts]); cur = orig.copy(); px, py = _to_half_px(orig)
    dy = py - _f(GAPE, np.clip(px, BILL_TIP_X, BILL_BASE_X))
    plum = np.array([bool(v.link_faces) and all(f.material_index == 0 for f in v.link_faces) and not v.is_boundary
                     for v in bm.verts])
    free = plum & (px > FAIR_PX[0]) & (px < FAIR_PX[1]) & (np.abs(dy) < 22.0)
    fade = (bt.smoothstep(FAIR_PX[0], FAIR_PX[0] + 1.0, px) * (1.0 - bt.smoothstep(FAIR_PX[1] - 6.0, FAIR_PX[1], px))
            * (1.0 - bt.smoothstep(16.0, 22.0, np.abs(dy))))
    # 1) rows: convex envelope of the radial distance from the bill axis
    ids = bm.verts.layers.int.get('sw_oral_original')
    rows = {}
    for v in bm.verts:
        o = v[ids] if ids is not None else v.index
        if o >= 0 and FAIR_PX[0] - 8.0 < px[v.index] < FAIR_PX[1] + 6.0:
            rows.setdefault(o % BODY_LOOP, []).append((o // BODY_LOOP, v.index))
    xs = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    axis_py = 0.5 * (_f(CULMEN, xs) + _f(LOWER, xs))
    ax_y, ax_z = bs.half_to_bl(px, axis_py)
    axis = np.stack([np.zeros(len(px)), ax_y, ax_z], 1)
    rad = cur - axis
    r = np.linalg.norm(rad, axis=1)
    lift = np.zeros(len(cur))
    for k, members in rows.items():
        members.sort()
        idx = np.array([m[1] for m in members])
        if len(idx) < 3 or not free[idx].any():
            continue
        target = _upper_hull(px[idx], r[idx])
        lift[idx] = np.where(free[idx], np.minimum(target - r[idx], FAIR_MAX_MM * MM) * fade[idx], 0.0)
    lift = np.maximum(lift, 0.0)
    cur = cur + rad / np.maximum(r, 1e-9)[:, None] * lift[:, None]
    # 2) remaining local dents (and the subdivided corner bridges): umbrella fill along the normal
    act = np.nonzero(free)[0]
    nbrs = [[e.other_vert(bm.verts[i]).index for e in bm.verts[i].link_edges] for i in act]
    base = cur.copy()
    for _ in range(iters):
        for i in act:
            bm.verts[i].co = cur[i]
        bm.normal_update()
        for j, i in enumerate(act):
            n = np.array(bm.verts[i].normal[:])
            d = float((cur[nbrs[j]].mean(0) - cur[i]) @ n)
            if d > 0:
                cur[i] = cur[i] + rate * fade[i] * d * n
        off = cur[act] - base[act]
        k_ = np.minimum(1.0, 0.6 * MM / np.maximum(np.linalg.norm(off, axis=1), 1e-12))
        cur[act] = base[act] + off * k_[:, None]
    for i in range(len(cur)):
        bm.verts[i].co = cur[i]
    bm.to_mesh(me); bm.free(); me.update()
    moved = np.linalg.norm(cur - orig, axis=1) / MM
    print('mouth skin faired: %d verts moved, max %.2f mm (row lift max %.2f mm)' % (int((moved > 0.02).sum()), moved.max(), lift.max() / MM))
    return int((moved > 0.02).sum())


RICTAL_FLANGE = (0.11, 0.05, 0.022)  # dark flesh-chestnut fold at the commissure: shut it is a hairline between black lores and chestnut chin


def plumage_corner_bridges(body):
    """The retained cheek bridges at the mouth corners are the soft rictal flange joining the upper and
    lower cutting edges: shut, they fold to a hairline in the gape; open, they span the corner. Give them
    the oral surface (per-corner OralCol) in the flange's pale yellow-orange, a touch darker where they
    join the feathered cheek, instead of the old flat dark-brown commissure material."""
    me = body.data
    names = [m.name if m else None for m in me.materials]
    if "SW_Rictus" not in names or "SW_Gullet" not in names:
        return 0
    ri, gi = names.index("SW_Rictus"), names.index("SW_Gullet")
    bm = bmesh.new(); bm.from_mesh(me)
    col = bm.loops.layers.float_color.get("OralCol")
    n = 0
    for f in bm.faces:
        if f.material_index != ri:
            continue
        f.material_index = gi
        n += 1
        for l in f.loops:
            x = float(_to_half_px(np.array(l.vert.co[:])[None])[0][0])
            k = float(bt.smoothstep(FACE_LINE_PX + 0.5, FACE_LINE_PX + 4.5, x))  # toward the feathered cheek
            c = np.array(RICTAL_FLANGE) * (1.0 - 0.25 * k)
            l[col] = (*c, 1.0)
    bm.to_mesh(me); bm.free(); me.update()
    return n


CORNER_W_ITERS = 12  # Laplacian passes over the jaw weight of the cheek skin behind the mouth corner


def smooth_corner_weights(body, iters=CORNER_W_ITERS, rate=0.5):
    """Open, the cheek skin behind the corner creased along the rows where its jaw weight jumped
    (head above, jaw below). Spread that jaw weight smoothly over the corner skin (plumage only,
    the aperture rim and oral cavity keep theirs), keeping every vertex normalized."""
    me = body.data
    vg = {g.name: g.index for g in body.vertex_groups}
    if 'jaw' not in vg:
        return 0
    bm = bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table()
    co = np.array([v.co[:] for v in bm.verts]); px, py = _to_half_px(co)
    dy = py - _f(GAPE, np.clip(px, BILL_TIP_X, BILL_BASE_X))
    plum = np.array([bool(v.link_faces) and all(f.material_index == 0 for f in v.link_faces) and not v.is_boundary
                     for v in bm.verts])
    # only behind the corner: smoothing the lips along the open gape stretched them into torn plumage
    zone = (bt.smoothstep(CORNER_PX - 6.0, CORNER_PX - 1.0, px) * (1.0 - bt.smoothstep(CORNER_PX + 8.0, CORNER_PX + 16.0, px))
            * (1.0 - bt.smoothstep(8.0, 14.0, np.abs(dy))))
    zone = np.where(plum, zone, 0.0)
    act = np.nonzero(zone > 1e-3)[0]
    nb = [[e.other_vert(bm.verts[i]).index for e in bm.verts[i].link_edges] for i in act]
    bm.free()
    W = {}
    for v in me.vertices:
        for g in v.groups:
            W.setdefault(g.group, np.zeros(len(me.vertices)))[v.index] = g.weight
    jaw = W[vg['jaw']].copy(); old = jaw.copy()
    for _ in range(iters):
        new = jaw.copy()
        for j, i in enumerate(act):
            new[i] = jaw[i] + rate * zone[i] * (jaw[nb[j]].mean() - jaw[i])
        jaw = new
    for i in act:
        rest = 1.0 - old[i]
        scale = (1.0 - jaw[i]) / rest if rest > 1e-8 else 0.0
        for gi, ww in W.items():
            if gi == vg['jaw']:
                continue
            w0 = ww[i]
            if rest <= 1e-8 and gi == vg.get('head'):
                w0, scale = 1.0, 1.0 - jaw[i]
            if w0 * scale > 1e-6:
                body.vertex_groups[gi].add([int(i)], float(w0 * scale), 'REPLACE')
            elif w0 > 0:
                body.vertex_groups[gi].remove([int(i)])
        body.vertex_groups[vg['jaw']].add([int(i)], float(jaw[i]), 'REPLACE')
    d = np.abs(jaw - old)
    print('corner jaw weights smoothed: %d verts, max change %.3f' % (len(act), d.max()))
    return len(act)




def seat_skin_under_horn(body, horn, depth=0.00008):
    """Ring of plumage skin in front of the feather line, over the top of the upper horn, sat 0.1-0.9 mm
    OUTSIDE the horn: a thin skin ledge on the bill base whose edges read as two small points at the
    rear corners of the horn (closed and open). Pull those verts just inside the horn surface (bill_upper
    rides them, so they stay hidden at every gape)."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    me = body.data
    hw = [horn.matrix_world @ v.co for v in horn.data.vertices]
    tree = BVHTree.FromPolygons(hw, [p.vertices[:] for p in horn.data.polygons])
    def inside(p):
        n = 0
        for d in (Vector((0, 0, 1)), Vector((0, 0, -1))):
            q = p.copy(); c = 0
            for _ in range(8):
                h = tree.ray_cast(q, d, 0.01)[0]
                if h is None:
                    break
                c += 1; q = h + d * 1e-6
            n += c % 2
        return n == 2
    co = np.array([v.co[:] for v in me.vertices]); px, py = _to_half_px(co)
    dg = py - _f(GAPE, np.clip(px, BILL_TIP_X, BILL_BASE_X))
    dc = py - _f(CULMEN, np.clip(px, BILL_TIP_X, BILL_BASE_X))
    onplum = set()
    for p in me.polygons:
        if p.material_index == 0:
            onplum.update(p.vertices)
    mw = body.matrix_world; mi = mw.inverted()
    keys = me.shape_keys.key_blocks if me.shape_keys else []
    n = 0; mx = 0.0
    for i in range(len(co)):
        if not (240 < px[i] < FACE_LINE_PX - 1.0 and dg[i] < -0.5 and dc[i] < 2.0 and i in onplum):
            continue
        p = mw @ me.vertices[i].co
        if inside(p):
            continue
        c, nrm, _, d = tree.find_nearest(p)
        if d < 1e-6:
            continue
        tgt = c + (c - p).normalized() * depth
        delta = mi.to_3x3() @ (tgt - p)
        me.vertices[i].co += delta
        for kb in keys:
            kb.data[i].co += delta
        n += 1; mx = max(mx, d)
    print('skin ledge over the horn seated: %d verts, max %.2f mm' % (n, mx * 1000))
    return n



def fix_collar_uvs(body):
    """The oral-cup 'outside' annulus kept plumage but received the nearest rim UV, so V was
    constant across several millimetres of forehead/chin (dV = 0). That samples a single texture
    row and looks like tightly packed vertical streaks against the bill. Give those new verts a
    V interpolated from nearby original plumage verts at the same U, matching the surrounding
    texel density and feather direction. U is left as the rim's around-the-head parameter."""
    me = body.data
    ids = me.attributes.get("sw_oral_original")
    if ids is None or me.uv_layers.active is None:
        return 0
    orig = [ids.data[i].value for i in range(len(me.vertices))]
    uvlayer = me.uv_layers.active
    # mean UV per vertex
    acc = np.zeros((len(me.vertices), 2)); cnt = np.zeros(len(me.vertices))
    onplum = set()
    for p in me.polygons:
        if p.material_index != 0:
            continue
        onplum.update(p.vertices)
        for li, vi in zip(p.loop_indices, p.vertices):
            acc[vi] += uvlayer.data[li].uv
            cnt[vi] += 1
    mean = acc / np.maximum(cnt, 1)[:, None]
    co = np.array([v.co[:] for v in me.vertices])
    px, py = _to_half_px(co)
    # original plumage samples: (U, px) -> V
    oi = [i for i in onplum if orig[i] >= 0 and cnt[i] > 0]
    if len(oi) < 8:
        return 0
    ou = mean[oi, 0]; ov = mean[oi, 1]; opx = px[oi]
    nfix = 0
    new_uv = {}
    for i in onplum:
        if orig[i] >= 0 or cnt[i] <= 0:
            continue
        u, pxi = float(mean[i, 0]), float(px[i])
        # only the forehead (near the culmen) and the chin/throat (near the lower edge);
        # leaving the commissure/lore sides alone avoids smearing the black lore band
        dcul = float(py[i] - _f(CULMEN, np.clip(pxi, BILL_TIP_X, BILL_BASE_X)))
        dlow = float(py[i] - _f(LOWER, np.clip(pxi, BILL_TIP_X, BILL_BASE_X)))
        if not (dcul < 4.0 or dlow > -4.0):
            continue
        # nearest originals in a narrow U band, then interpolate V vs px
        w = np.exp(-((ou - u) / 0.08) ** 2 - ((opx - pxi) / 8.0) ** 2)
        if w.sum() < 1e-6:
            continue
        w = w / w.sum()
        # local dV/dpx from the same U band
        band = np.abs(ou - u) < 0.12
        if band.sum() >= 4:
            A = np.vstack([opx[band], np.ones(band.sum())]).T
            slope, intercept = np.linalg.lstsq(A, ov[band], rcond=None)[0]
            v = float(slope * pxi + intercept)
            # keep it inside the range of that band, slightly extrapolated
            vmin, vmax = float(ov[band].min()), float(ov[band].max())
            span = max(vmax - vmin, 1e-4)
            v = float(np.clip(v, vmin - 0.4 * span, vmax + 0.4 * span))
        else:
            v = float((w * ov).sum())
        v = float(np.clip(v, 0.0, 1.0))
        if abs(v - mean[i, 1]) < 1e-6:
            continue
        new_uv[i] = (u, v)
        nfix += 1
    if not new_uv:
        print("collar UVs: nothing to fix")
        return 0
    for p in me.polygons:
        if p.material_index != 0:
            continue
        for li, vi in zip(p.loop_indices, p.vertices):
            if vi in new_uv:
                uvlayer.data[li].uv = new_uv[vi]
    print("collar UVs repaired: %d new plumage verts (was rim-snapped V)" % nfix)
    return nfix


def fair_bill_profile(body, bill_upper, bill_lower, cap_mm=0.45):
    """The side-view silhouette at the bill/feather join (forehead against the upper-horn rear,
    chin/throat against the lower-horn underside) sat in a slight gutter: plumage began a fraction
    of a millimetre inside the bill's rear edge, which reads as a concave lip. Lift those visible
    collar verts onto a convex envelope of the neighbouring forehead/chin profile (outward only).
    Skin already seated under the horn is left alone."""
    from mathutils.bvhtree import BVHTree
    me = body.data
    onplum = set()
    for p in me.polygons:
        if p.material_index == 0:
            onplum.update(p.vertices)
    co = np.array([v.co[:] for v in me.vertices], dtype=float)
    px, py = _to_half_px(co)
    xs = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    dc = py - _f(CULMEN, xs)
    dl = py - _f(LOWER, xs)

    def _tree(ob):
        return BVHTree.FromPolygons(
            [ob.matrix_world @ v.co for v in ob.data.vertices],
            [p.vertices[:] for p in ob.data.polygons],
        )

    def _inside(tree, p, eps=1e-6):
        # parity along +Z and -Z; both odd => inside
        n = 0
        from mathutils import Vector as V
        for d in (V((0, 0, 1)), V((0, 0, -1))):
            q = p.copy(); c = 0
            for _ in range(8):
                h = tree.ray_cast(q, d, 0.01)[0]
                if h is None:
                    break
                c += 1
                q = h + d * 1e-6
            n += c % 2
        return n == 2

    treeU, treeL = _tree(bill_upper), _tree(bill_lower)
    mw = body.matrix_world
    nmove, mx = 0, 0.0
    # photo-y grows down the plate, so the forehead is smaller py and the chin is larger py
    for tree, dline, sign in ((treeU, dc, -1.0), (treeL, dl, +1.0)):
        idx = [i for i in onplum if 252 < px[i] < 272 and abs(dline[i]) < 8.0]
        if len(idx) < 6:
            continue
        for side in (-1, 1, 0):
            if side == 0:
                sel = [i for i in idx if abs(co[i, 0]) < 0.0006]
            else:
                sel = [i for i in idx if co[i, 0] * side > 0.0003]
            if len(sel) < 4:
                continue
            pxs = np.array([px[i] for i in sel])
            out = np.array([sign * py[i] for i in sel])
            # convex max-envelope of outward vs px: for each vert, the highest chord of any pair that spans it
            order = np.argsort(pxs)
            env = out.copy()
            for a in range(len(order)):
                ia = order[a]
                for b in range(a + 2, len(order)):
                    ib = order[b]
                    den = pxs[ib] - pxs[ia]
                    if den < 1e-6:
                        continue
                    for c in range(a + 1, b):
                        ic = order[c]
                        t = (pxs[ic] - pxs[ia]) / den
                        pred = out[ia] * (1.0 - t) + out[ib] * t
                        if pred > env[ic]:
                            env[ic] = pred
            for k, i in enumerate(sel):
                lift_out = float(env[k] - out[k])
                if lift_out <= 1e-5:
                    continue
                # do not pull skin that is already tucked inside the horn
                p = mw @ me.vertices[i].co
                if _inside(tree, p):
                    continue
                lift_out = min(lift_out, cap_mm / 0.224)  # cap in photo px (~0.224 mm)
                fade = float(
                    (1.0 - bt.smoothstep(6.0, 8.0, abs(dline[i])))
                    * bt.smoothstep(252.0, 256.0, px[i])
                    * (1.0 - bt.smoothstep(268.0, 272.0, px[i]))
                )
                lift_py = lift_out * sign * fade
                if abs(lift_py) < 1e-6:
                    continue
                lat = float(co[i, 0] / MM)
                p0 = np.array(_pt(float(px[i]), float(py[i]), lat))
                p1 = np.array(_pt(float(px[i]), float(py[i]) + lift_py, lat))
                delta = p1 - p0
                if np.linalg.norm(delta) < 1e-8:
                    continue
                me.vertices[i].co = Vector(co[i] + delta)
                nmove += 1
                mx = max(mx, float(np.linalg.norm(delta)) * 1000)
    me.update()
    print("bill-profile collar faired: %d verts, max %.2f mm" % (nmove, mx))
    return nmove


def _axis_points(px):
    xs = np.clip(np.asarray(px, float), BILL_TIP_X, BILL_BASE_X)
    axis_py = 0.5 * (_f(CULMEN, xs) + _f(LOWER, xs))
    ay, az = bs.half_to_bl(xs, axis_py)
    return np.stack([np.zeros(len(xs)), np.asarray(ay, float), np.asarray(az, float)], 1)


def _radial_frame(co, px):
    """Radial distance from the bill/head axis, and azimuth (0 = up / culmen, +pi/2 = +X)."""
    A = _axis_points(px)
    T = _axis_points(px + 0.4) - A
    Tn = T / np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-12)
    rad = co - A
    rad = rad - Tn * np.sum(rad * Tn, axis=1, keepdims=True)
    r = np.linalg.norm(rad, axis=1)
    world_up = np.array([0.0, 0.0, 1.0])
    e1 = world_up - Tn * (Tn @ world_up)[:, None]
    e1n = np.linalg.norm(e1, axis=1, keepdims=True)
    bad = e1n[:, 0] < 1e-8
    if np.any(bad):
        fb = np.array([0.0, 1.0, 0.0])
        e1[bad] = fb - Tn[bad] * np.sum(Tn[bad] * fb, axis=1, keepdims=True)
    e1 = e1 / np.maximum(np.linalg.norm(e1, axis=1, keepdims=True), 1e-12)
    e2 = np.cross(Tn, e1)
    e2 = e2 / np.maximum(np.linalg.norm(e2, axis=1, keepdims=True), 1e-12)
    phi = np.arctan2(np.sum(rad * e2, axis=1), np.sum(rad * e1, axis=1))
    return A, rad, r, phi


def _smooth_circ(y, iters=8):
    y = np.array(y, float)
    for _ in range(iters):
        y = 0.5 * y + 0.25 * np.roll(y, 1) + 0.25 * np.roll(y, -1)
    return y


def _interp_phi(phi_samples, val, phi_q, n_phi=48):
    """Max in azimuth bins, then circular smooth, then interpolate at phi_q."""
    dphi = 2 * math.pi / n_phi
    grid = np.full(n_phi, np.nan)
    b = np.floor((np.asarray(phi_samples) + math.pi) / dphi).astype(int) % n_phi
    for i, bi in enumerate(b):
        v = val[i]
        if not np.isfinite(v):
            continue
        if not np.isfinite(grid[bi]) or v > grid[bi]:
            grid[bi] = v
    if not np.isfinite(grid).any():
        return np.full(np.shape(np.atleast_1d(phi_q)), np.nan)
    ok = np.isfinite(grid)
    idx = np.nonzero(ok)[0]
    for bi in range(n_phi):
        if not np.isfinite(grid[bi]):
            j = idx[np.argmin(np.minimum((idx - bi) % n_phi, (bi - idx) % n_phi))]
            grid[bi] = grid[j]
    grid = _smooth_circ(grid, 8)
    u = (np.asarray(phi_q, float) + math.pi) / dphi
    b0 = np.floor(u).astype(int) % n_phi
    a = u - np.floor(u)
    b1 = (b0 + 1) % n_phi
    return (1 - a) * grid[b0] + a * grid[b1]


def fair_bill_join_3d(body, bill_upper, bill_lower, cap_mm=0.70, proud_mm=0.06, bow_mm=0.10):
    """Fill the sagittal gutter behind the bill/feather join without opening a gap at the lip.

    Contact verts (on the keratin, including the oral-cup annulus) are moved along the
    horn normal to sit 0.05 mm outside — flush, never proud enough to show a crack.
    Only verts *behind* the contact, in the forehead/chin bands (left and right
    meridians included, commissure/lore excluded), are lifted onto a 3-D chord from
    the flush join to the forehead/chin a few mm back. The lift is azimuth-smoothed
    so neighbouring meridians cannot form a sawtooth. Topology, UVs and weights stay.
    """
    me = body.data
    mw = body.matrix_world
    co = np.array([mw @ v.co for v in me.vertices], float)
    px, py = _to_half_px(np.array([v.co[:] for v in me.vertices], float))
    onplum = np.zeros(len(co), bool)
    ongul = np.zeros(len(co), bool)
    for p in me.polygons:
        if p.material_index == 0:
            onplum[list(p.vertices)] = True
        elif me.materials[p.material_index] and me.materials[p.material_index].name == 'SW_Gullet':
            ongul[list(p.vertices)] = True
    A, rad, r, phi = _radial_frame(co, px)
    xs = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    dc = py - _f(CULMEN, xs)
    dl = py - _f(LOWER, xs)

    def bill_frame(ob):
        c = np.array([ob.matrix_world @ v.co for v in ob.data.vertices], float)
        pxi, _ = _to_half_px(c)
        _, _, ri, phii = _radial_frame(c, pxi)
        return pxi, ri, phii

    upx, ur, uphi = bill_frame(bill_upper)
    lpx, lr, lphi = bill_frame(bill_lower)
    uex = (upx > 250.0) & (upx < FACE_LINE_PX + 0.8)
    lex = (lpx > 250.0) & (lpx < FACE_LINE_PX + 0.8)

    def _bvh(ob):
        return BVHTree.FromPolygons(
            [ob.matrix_world @ v.co for v in ob.data.vertices],
            [p.vertices[:] for p in ob.data.polygons],
        )

    treeU, treeL = _bvh(bill_upper), _bvh(bill_lower)

    fu = 1.0 - bt.smoothstep(4.0, 9.0, np.abs(dc))
    fl = 1.0 - bt.smoothstep(4.0, 9.0, np.abs(dl))
    gape_py = _f(GAPE, xs)
    lat = np.abs(co[:, 0]) / MM
    at_corner = bt.smoothstep(2.2, 3.6, lat) * (1.0 - bt.smoothstep(4.0, 8.0, np.abs(py - gape_py)))
    fade = (bt.smoothstep(255.0, 258.5, px)
            * (1.0 - bt.smoothstep(270.0, 276.0, px))
            * np.maximum(fu, fl)
            * (1.0 - at_corner))
    zone = onplum & (px > 254.0) & (px < 276.0) & (fade > 1e-4)

    ledge = np.zeros(len(co), bool)
    for i in np.nonzero(zone)[0]:
        p = Vector(co[i])
        for tree in (treeU, treeL):
            loc, nrm, _, dist = tree.find_nearest(p)
            if loc is None:
                continue
            s = (p - loc).dot(nrm)
            if s < -0.00025 and px[i] < FACE_LINE_PX - 1.5:
                ledge[i] = True
                break
    free = zone & (~ledge)

    PX_JOIN, PX_BACK = 261.5, 270.0
    r_bill_s = np.concatenate([ur[uex], lr[lex]])
    phi_bill_s = np.concatenate([uphi[uex], lphi[lex]])
    back = onplum & (px > 267.0) & (px < 276.0) & (~ledge)
    r_bill_of = _interp_phi(phi_bill_s, r_bill_s, phi)
    r_back_of = _interp_phi(phi[back], r[back], phi)
    r_join = r_bill_of + proud_mm * MM
    t = np.clip((px - PX_JOIN) / (PX_BACK - PX_JOIN), 0.0, 1.0)
    bow = 4.0 * t * (1.0 - t) * (bow_mm * MM)
    r_tgt = (1.0 - t) * r_join + t * r_back_of + bow

    hdist = np.full(len(co), 1.0)
    hsign = np.zeros(len(co))
    hnrm = np.zeros((len(co), 3))
    for i in np.nonzero(zone)[0]:
        p = Vector(co[i])
        best = None
        for tree in (treeU, treeL):
            loc, nrm, _, dist = tree.find_nearest(p)
            if loc is None:
                continue
            if best is None or dist < best[0]:
                best = (dist, loc, nrm)
        if best is None:
            continue
        dist, loc, nrm = best
        n = np.array(nrm)
        nn = np.linalg.norm(n)
        if nn < 1e-12:
            continue
        n = n / nn
        hdist[i] = float(dist)
        hsign[i] = float((p - loc).dot(Vector(n)))
        hnrm[i] = n
    contact = zone & (hdist < 0.00032)

    lift = np.zeros(len(co))
    flush = np.zeros((len(co), 3))
    act = np.nonzero(free)[0]
    behind = free & (~contact)
    nflush = 0
    mxflush = 0.0
    for i in np.nonzero(free & contact)[0]:
        want = 0.05 * MM - hsign[i]
        if abs(want) > 1e-8:
            if want < 0:
                want = max(want, -0.40 * MM)
            flush[i] = hnrm[i] * want * float(fade[i])
            nflush += 1
            mxflush = max(mxflush, abs(want) * float(fade[i]))
    for i in np.nonzero(behind)[0]:
        if not np.isfinite(r_tgt[i]):
            continue
        # Don't lift the plumage–gullet seam: that opens an orange gullet sliver
        # under the lower-bill trailing edge. Don't lift lower-band verts that
        # are still close to the horn (they seal the join); further-back
        # plumage-only chin verts may still fill the underside gutter.
        if ongul[i]:
            continue
        if fl[i] > fu[i] and hdist[i] < 0.00080:
            continue
        d = r_tgt[i] - r[i]
        if d <= 1e-7:
            continue
        lift[i] = min(d, cap_mm * MM) * float(fade[i])

    behind_idx = np.nonzero(behind)[0]
    bm = bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table()
    nbrs = {i: [e.other_vert(bm.verts[i]).index for e in bm.verts[i].link_edges] for i in behind_idx}
    bm.free()
    behind_set = set(int(i) for i in behind_idx)
    for _ in range(5):
        nxt = lift.copy()
        for i in behind_idx:
            js = [j for j in nbrs[i] if j in behind_set]
            if not js:
                continue
            nxt[i] = 0.55 * lift[i] + 0.45 * float(np.mean([lift[j] for j in js]))
        nxt = np.clip(nxt, 0.0, None)
        for i in behind_idx:
            nxt[i] = min(nxt[i], cap_mm * MM * float(fade[i]))
        lift = nxt

    dirn = rad / np.maximum(r, 1e-12)[:, None]
    act_b = behind_idx
    for x0 in np.arange(255.5, 275.0, 0.5):
        m = act_b[np.abs(px[act_b] - x0) < 0.8] if len(act_b) else act_b
        if len(m) < 3:
            continue
        order = m[np.argsort(phi[m])]
        sm = lift[order].copy()
        for k in range(1, len(order) - 1):
            if abs(phi[order[k + 1]] - phi[order[k - 1]]) < math.radians(40):
                sm[k] = 0.25 * lift[order[k - 1]] + 0.5 * lift[order[k]] + 0.25 * lift[order[k + 1]]
        lift[order] = sm
    for i in act_b:
        lift[i] = min(max(lift[i], 0.0), cap_mm * MM * float(fade[i]))

    mi = mw.inverted()
    nmove, mx = 0, 0.0
    for i in act:
        delta = flush[i] + dirn[i] * lift[i]
        mag = float(np.linalg.norm(delta))
        if mag <= 1e-8:
            continue
        me.vertices[i].co = mi @ Vector(co[i] + delta)
        nmove += 1
        mx = max(mx, mag)
    me.update()
    print("bill-join 3D faired: %d verts, max %.3f mm; flushed %d contact (max %.3f mm), behind %d"
          % (nmove, mx * 1000, nflush, mxflush * 1000, int(np.count_nonzero(lift > 1e-8))))
    advance_lip_midline(body, bill_upper, bill_lower, slide_u_mm=0.40, slide_l_mm=0.0)
    return nmove



def _posterior_dir(pxi):
    def mid_yz(pxx):
        pxx = float(np.clip(pxx, BILL_TIP_X, BILL_BASE_X))
        return bs.half_to_bl(pxx, 0.5 * (_f(CULMEN, pxx) + _f(LOWER, pxx)))
    ay, az = mid_yz(pxi)
    ay2, az2 = mid_yz(pxi + 0.4)
    T = np.array([0.0, ay2 - ay, az2 - az])
    n = np.linalg.norm(T)
    return T / n if n > 1e-12 else np.array([0.0, 1.0, 0.0])


def advance_lip_midline(body, bill_upper, bill_lower,
                        slide_u_mm=0.40, slide_l_mm=0.0, standoff_mm=0.05):
    """Slide flushed mid-line contact verts anteriorly along the horn so the
    plumage slightly overlaps the visible bill rear. Upper mid-line only by
    default: a lower slide lengthens the gullet sliver under the mandible.
    """
    me = body.data
    mw = body.matrix_world
    mi = mw.inverted()
    co = np.array([mw @ v.co for v in me.vertices], float)
    px, py = _to_half_px(np.array([v.co[:] for v in me.vertices], float))
    xs = np.clip(px, BILL_TIP_X, BILL_BASE_X)
    dc = py - _f(CULMEN, xs)
    dl = py - _f(LOWER, xs)
    gape_py = _f(GAPE, xs)
    lat = np.abs(co[:, 0]) / MM
    onplum = np.zeros(len(co), bool)
    for p in me.polygons:
        if p.material_index == 0:
            onplum[list(p.vertices)] = True

    def tree(ob):
        return BVHTree.FromPolygons(
            [ob.matrix_world @ v.co for v in ob.data.vertices],
            [p.vertices[:] for p in ob.data.polygons],
        )
    trees = {"U": tree(bill_upper), "L": tree(bill_lower)}

    def nearest(p):
        best = None
        for t in trees.values():
            loc, nrm, _, dist = t.find_nearest(p)
            if loc is None:
                continue
            if best is None or dist < best[0]:
                best = (dist, loc, nrm)
        return best

    nU = nL = 0
    mxU = mxL = 0.0
    for i in range(len(co)):
        if not onplum[i] or not (256 < px[i] < 266):
            continue
        mid_u = 1.0 - bt.smoothstep(1.6, 2.6, lat[i])
        mid_l = 1.0 - bt.smoothstep(1.2, 2.2, lat[i])
        near_gape = 1.0 - bt.smoothstep(3.0, 6.0, abs(py[i] - gape_py[i]))
        fu = 1.0 - bt.smoothstep(3.5, 7.0, abs(dc[i]))
        fl = 1.0 - bt.smoothstep(3.5, 7.0, abs(dl[i]))
        fade_u = fu * mid_u * (1.0 - 0.85 * near_gape)
        fade_l = fl * mid_l * (1.0 - 0.95 * near_gape)
        if fade_u >= fade_l:
            fade, slide, band = fade_u, slide_u_mm, "U"
        else:
            fade, slide, band = fade_l, slide_l_mm, "L"
        if fade < 0.08:
            continue
        step = slide * MM * float(fade)
        if step < 1e-7:
            continue
        h = nearest(Vector(co[i]))
        if h is None or h[0] > 0.00032:
            continue
        dist, loc, nrm = h
        n = np.array(nrm)
        nn = np.linalg.norm(n)
        if nn < 1e-12:
            continue
        n = n / nn
        s = float((Vector(co[i]) - loc).dot(Vector(n)))
        if s < -0.0002 and px[i] < FACE_LINE_PX - 1.5:
            continue
        post = _posterior_dir(px[i])
        ant = -post
        ant = ant - n * (ant @ n)
        an = np.linalg.norm(ant)
        if an < 1e-12:
            continue
        ant = ant / an
        trial = np.array(loc) + n * (standoff_mm * MM) + ant * step
        h2 = nearest(Vector(trial))
        if h2 is None:
            continue
        _, loc2, nrm2 = h2
        n2 = np.array(nrm2)
        n2 = n2 / max(np.linalg.norm(n2), 1e-12)
        tgt = np.array(loc2) + n2 * (standoff_mm * MM)
        mag = float(np.linalg.norm(tgt - co[i]))
        if mag < 1e-8:
            continue
        me.vertices[i].co = mi @ Vector(tgt)
        if band == "U":
            nU += 1
            mxU = max(mxU, mag)
        else:
            nL += 1
            mxL = max(mxL, mag)
    me.update()
    print("lip mid-line advance: upper %d max %.3f mm; lower %d max %.3f mm"
          % (nU, mxU * 1000, nL, mxL * 1000))
    return nU, nL



# ---------------------------------------------------------------- eyes



def _eye_axis(side):
    e = np.array([side * 1.0, -0.30, 0.05])  # lateral, turned a little forward (aerial insect hunter)
    return e / np.linalg.norm(e)


EYE_PROUD_MM = 1.1  # eyeball cap above the head surface: ~4.1 mm of dark eye in the feathered rim (photo: 4.2 mm)


def eye_centres(body):
    """Eyeball centres so EYE_PROUD_MM of the 2.6 mm eyeball sits proud of the head surface, measured
    along the eye's axis (lateral, turned a little forward): the cap faces forward-out as on the front
    photos, and its centre stays on the photo's eye position in the side view."""
    dg = bpy.context.evaluated_depsgraph_get()
    bvh = BVHTree.FromObject(body, dg, deform=False)
    y, z = bs.half_to_bl(*bs.EYE_PX)
    out = {}
    for side in (-1, 1):
        hit, _n, _i, _d = bvh.ray_cast(Vector((side * 0.05, float(y), float(z))), Vector((-side, 0, 0)))
        e = np.array(_eye_axis(side))
        hit2, _n, _i, _d = bvh.ray_cast(Vector((hit.x, float(y), float(z))) + Vector(e) * 0.02, Vector(-e))
        if hit2 is not None:
            hit = hit2
        h = np.array(hit)
        c = h - e * (bs.EYEBALL_R_MM - EYE_PROUD_MM) * MM
        c[1] += float(y) - (h + e * EYE_PROUD_MM * MM)[1]  # the cap's apex stays on the photo's eye
        c[2] = float(z)
        out[side] = c
    return out


def carve_eyelids(body, centres):
    """Raise a soft eyelid rim around each eye and tuck the skin under the eyeball."""
    co = bt.object_verts(body)
    R = bs.EYEBALL_R_MM * MM
    for side, c in centres.items():
        e = _eye_axis(side)
        d = co - c
        h = d @ e
        rho = np.linalg.norm(d - np.outer(h, e), axis=1)
        zone = (h > -0.4 * R) & (rho < R + 2.0 * MM)
        sphere_h = np.sqrt(np.clip(R * R - rho * rho, 0, None))
        rim = 0.18 * MM * np.exp(-(((rho - 2.4 * MM) / (0.45 * MM)) ** 2))
        new_h = h + rim
        inside = rho < 2.15 * MM
        new_h = np.where(inside, np.minimum(new_h, sphere_h - 0.15 * MM), new_h)
        co[zone] += np.outer(new_h[zone] - h[zone], e)
    bt.set_object_verts(body, co)


def _uv_sphere(radius, u_seg=48, v_seg=24):
    """UV sphere with a fixed element order, poles on local Z, v = 0 south pole .. 1 north pole.
    (bmesh.ops.create_uvsphere orders its face corners differently from run to run, which made
    otherwise identical builds export different GLB bytes.)"""
    verts = [(0.0, 0.0, -radius)]
    for j in range(1, v_seg):
        lat = math.pi * j / v_seg - math.pi / 2
        for i in range(u_seg):
            lon = 2 * math.pi * i / u_seg
            verts.append((radius * math.cos(lat) * math.cos(lon), radius * math.cos(lat) * math.sin(lon), radius * math.sin(lat)))
    north = len(verts)
    verts.append((0.0, 0.0, radius))

    def ring(j, i):
        return 1 + (j - 1) * u_seg + i % u_seg

    faces, uvs = [], []
    for i in range(u_seg):  # counter-clockwise seen from outside
        u0, u1 = i / u_seg, (i + 1) / u_seg
        faces.append((0, ring(1, i + 1), ring(1, i)))
        uvs += [((u0 + u1) / 2, 0.0), (u1, 1 / v_seg), (u0, 1 / v_seg)]
        for j in range(1, v_seg - 1):
            v0, v1 = j / v_seg, (j + 1) / v_seg
            faces.append((ring(j, i), ring(j, i + 1), ring(j + 1, i + 1), ring(j + 1, i)))
            uvs += [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        faces.append((ring(v_seg - 1, i), ring(v_seg - 1, i + 1), north))
        uvs += [(u0, 1 - 1 / v_seg), (u1, 1 - 1 / v_seg), ((u0 + u1) / 2, 1.0)]
    return np.array(verts), faces, np.array(uvs)


def build_eyes(body, mat):
    centres = eye_centres(body)
    obs = []
    iris_mat = None
    for side, c in centres.items():
        name = "SW_Eye_%s" % ("L" if side > 0 else "R")
        v, f, uv = _uv_sphere(bs.EYEBALL_R_MM * MM)
        ob = bt.mesh_object(name, v, f, coll_name=bt.COLL_BIRD, uvs=uv)
        me = ob.data
        q = Vector(_eye_axis(side)).to_track_quat("Z", "Y")
        ob.matrix_world = Matrix.Translation(Vector(c)) @ q.to_matrix().to_4x4()
        if iris_mat is None:
            # one wet corneal layer (IOR ~1.38, F0 ~2.5%): a crisp catchlight over the dark iris; a clear coat on
            # top doubled the reflection into a chrome ball
            iris_img, iris_rough = eye_texture(me)
            iris_mat = bt.material_textured("SW_Eye", iris_img, rough_img=iris_rough, specular=0.32, double_sided=False)
        bt.assign(ob, iris_mat)
        obs.append(ob)
    carve_eyelids(body, centres)
    return obs


# ---------------------------------------------------------------- legs and feet

# (name, angular direction (+1 forward / -1 back), splay deg (+ = outward), length mm, claw mm, claw sweep deg)
# Small weak swallow feet (photos: singing_sharp, front_wire_shah, side_post_mukherjee): the three front
# toes run forward almost side by side over the twig and down its front, the hallux down its back. Each toe
# is a chain of short phalanges with knuckles at the joints (it grips as a rounded polygon, not a ring) and
# ends in a short, deep, laterally flattened black claw hooked into the bark.
TOES = [
    ("III", 1, 0.0, 8.3, 2.7, 90.0),
    ("II", 1, -12.0, 6.2, 2.4, 85.0),
    ("IV", 1, 14.0, 6.6, 2.3, 85.0),
    ("I", -1, -4.0, 5.8, 3.2, 110.0),
]
# phalanx lengths as fractions of each toe (phalanx formula 2-3-4-5, the claw being the last); the hallux's
# first segment is its metatarsal and pad under the foot
PHALANGES = {"I": (0.40, 0.60), "II": (0.53, 0.47), "III": (0.38, 0.33, 0.29), "IV": (0.31, 0.24, 0.23, 0.22)}
# Very short legs: ~10 mm tarsus, the heel hidden in the belly feathers (photo: ~6 mm of tarsus shows).
HEEL = (3.4, 6.5, 9.0)
FOOT = (3.0, 0.3, 0.9)
HIP = (3.2, 2.0, 15.0)

TOE_R = (0.38, 0.29)  # toe radius at the base / at the claw (mm)
CLAW_R = 0.29  # claw depth (radius in its curl plane) at the base, mm; it tapers to a sharp tip
CLAW_FLAT = 0.58  # claw width / depth: laterally compressed
TOE_GAP_MM = 0.03  # the soles clear the bark by this much
TOE_LIFT_MM = 0.30  # the toes leave the foot pad this far above their contact circle
TOE_POLY = 0.5  # 0 = toes follow the twig as arcs, 1 = straight phalanges between raised joints
TOE_SMOOTH_MM = 0.22  # the joints are rounded over about this length (knuckles, not kinks)
CLAW_SET_MM = 0.08  # the claw tips set this far into the bark
# The modelled (bind) toes are the perched ones: they wrap the perch twig (axis along X at y = 0,
# z = -PERCH_R), so the perched pose needs no toe-bone rotation at all (s09).
TOE_REST_RHO = bs.PERCH_R / MM + TOE_R[0] + TOE_GAP_MM  # mm
TOE_SEGMENTS = 5  # bones per toe (claw included): the flat (mud) and clenched (flight) toes bend smoothly


def _toe_base(side, spec):
    """Where a toe leaves the foot pad (x, y in m) and its lateral drift sign: the front toes leave its front
    edge fanned a little, the hallux its back edge."""
    _name, direc, splay, *_ = spec
    lat_sign = side * math.copysign(1.0, splay) if splay else 0.0
    x0 = side * FOOT[0] * MM + lat_sign * 0.35 * MM * min(abs(splay) / 20.0, 1.0)
    y0 = FOOT[1] * MM - direc * 0.45 * MM
    return x0, y0, lat_sign


def _resample(P, n):
    """n points evenly spaced by arc length along the polyline P (and the arc length of each)."""
    d = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
    t = np.linspace(0.0, d[-1], n)
    return np.stack([np.interp(t, d, P[:, k]) for k in range(P.shape[1])], 1), t


def _toe_section(spec):
    """The perched toe in the twig's cross-section plane, as (u forward, w up) about the twig axis: the
    phalanges are chords between joints raised off the bark (TOE_POLY of the way from an arc to a polygon
    whose longest phalanx just touches), the joints rounded; then the claw, a hook of at least `sweep`
    degrees whose tip sets CLAW_SET_MM into the bark. Returns the toe and claw polylines (m)."""
    name, direc, splay, length, claw, sweep = spec
    R = bs.PERCH_R
    cs = math.cos(math.radians(abs(splay)))
    fr = np.asarray(PHALANGES[name], float)
    seg = fr / fr.sum() * length * MM * cs
    rho_c = R + (0.5 * (TOE_R[0] + TOE_R[1]) + TOE_GAP_MM) * MM
    rho0 = R + (TOE_R[0] + TOE_GAP_MM + TOE_LIFT_MM) * MM
    y0 = _toe_base(1, spec)[1]
    th = [math.asin(max(min(-y0 / rho0, 1.0), -1.0))]
    rho_j = math.sqrt(rho_c ** 2 + (seg.max() / 2) ** 2)
    rho = [rho0]
    for l in seg:
        c = (rho[-1] ** 2 + rho_j ** 2 - l ** 2) / (2 * rho[-1] * rho_j)
        th.append(th[-1] + direc * math.acos(max(min(c, 1.0), -1.0)))
        rho.append(rho_j)
    J = np.array([[r * math.sin(t), r * math.cos(t)] for t, r in zip(th, rho)])
    P, _d = _resample(np.vstack([np.linspace(J[k], J[k + 1], 40, endpoint=False) for k in range(len(seg))] + [J[-1:]]), 240)
    # round the joints, then ease the chords back toward the bark (the soft sole fills in under them)
    step = np.linalg.norm(P[1] - P[0])
    k = np.exp(-0.5 * (np.arange(-30, 31) * step / TOE_SMOOTH_MM) ** 2)
    k /= k.sum()
    pad = np.vstack([np.repeat(P[:1], 30, 0), P, np.repeat(P[-1:], 30, 0)])
    Ps = np.stack([np.convolve(pad[:, c], k, mode="valid") for c in range(2)], 1)
    Ps[0], Ps[-1] = P[0], P[-1]
    r_poly = np.linalg.norm(Ps, axis=1)
    phi = np.arctan2(Ps[:, 0], Ps[:, 1])
    s01 = np.linspace(0.0, 1.0, len(Ps))
    r_arc = rho0 + (rho_c - rho0) * bt.smoothstep(0.0, 0.25, s01)
    r_new = r_arc + TOE_POLY * (r_poly - r_arc)
    toe = np.stack([r_new * np.sin(phi), r_new * np.cos(phi)], 1)
    # claw: start along the toe's end direction, tilted up (away from the bark) as far as needed for a hook
    # of at least `sweep` degrees to land its tip just inside the bark
    p0, d0 = toe[-1], (toe[-1] - toe[-4]) / np.linalg.norm(toe[-1] - toe[-4])
    curl = -direc  # turning sense toward the twig (forward toes turn clockwise in (u, w))
    target = R - CLAW_SET_MM * MM
    Cl = claw * MM * cs

    def arc(kappa, tilt, n=60):
        a0 = math.atan2(d0[1], d0[0]) - curl * tilt
        a = a0 + curl * kappa * np.linspace(0.0, Cl, n)
        dd = np.stack([np.cos(a), np.sin(a)], 1)
        steps = 0.5 * (dd[1:] + dd[:-1]) * (Cl / (n - 1))
        return np.vstack([p0, p0 + np.cumsum(steps, axis=0)])

    def miss(kappa, tilt):
        return float(np.linalg.norm(arc(kappa, tilt)[-1])) - target

    kmin = math.radians(sweep) / Cl
    if miss(kmin, 0.0) > 0.0:  # a tighter hook is needed to reach the bark
        lo, hi = kmin, 3.0 * kmin
        for _ in range(40):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if miss(mid, 0.0) > 0.0 else (lo, mid)
        kappa, tilt = hi, 0.0
    else:  # tilt the claw up off the bark until the hook's tip lands on it
        lo, hi = 0.0, math.radians(75.0)
        for _ in range(40):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if miss(kmin, mid) < 0.0 else (lo, mid)
        kappa, tilt = kmin, hi
    return toe, arc(kappa, tilt)


def _toe(side, spec, n=64):
    """Toe centreline round the perch twig (see _toe_section), splayed toes drifting sideways along it.
    Returns points, tube radii, the arc parameter (m; 0 at the toe base, spec length at the claw base and
    length + claw at its tip) and the outward normals (from the twig axis) at the points."""
    name, direc, splay, length, claw, _sweep = spec
    R = bs.PERCH_R
    x0, _y0, lat_sign = _toe_base(side, spec)
    sp = math.radians(abs(splay))
    L, C = length * MM, claw * MM
    toe2, claw2 = _toe_section(spec)
    n_toe = int(round((n - 1) * length / (length + claw)))
    T, _d = _resample(toe2, n_toe + 1)
    Cw, _d = _resample(claw2, n - n_toe)
    uw = np.vstack([T, Cw[1:]])
    s = np.concatenate([np.linspace(0.0, L, n_toe + 1), np.linspace(L, L + C, n - n_toe)[1:]])
    x = x0 + lat_sign * math.sin(sp) * s
    pts = np.stack([x, -uw[:, 0], -R + uw[:, 1]], 1)
    rho = np.linalg.norm(uw, axis=1)
    nout = np.stack([np.zeros(n), -uw[:, 0] / rho, uw[:, 1] / rho], 1)
    f = np.clip(s / L, 0.0, 1.0)
    fc = np.clip((s - L) / C, 0.0, 1.0)
    r_toe = (TOE_R[0] + (TOE_R[1] - TOE_R[0]) * f) * MM
    radii = np.where(s > L, (CLAW_R * (1.0 - fc) ** 0.8 + 0.012) * MM, r_toe)
    return pts, radii, s, nout


def toe_joint_arcs(spec):
    """Arc parameter (m) of the interphalangeal joints of a toe (base .. claw, exclusive)."""
    fr = np.asarray(PHALANGES[spec[0]], float)
    return np.cumsum(fr)[:-1] / fr.sum() * spec[3] * MM


def toe_joints(side, spec):
    """Rest positions of the TOE_SEGMENTS + 1 toe-bone joints along the toe (base .. claw tip)."""
    pts, _r, arc, _n = _toe(side, spec, n=241)
    marks = np.linspace(0.0, arc[-1], TOE_SEGMENTS + 1)
    return np.stack([np.array([np.interp(m, arc, pts[:, k]) for k in range(3)]) for m in marks])


def toe_curl_axes(side, spec):
    """Per toe bone, the axis a positive rotation about curls the toe tighter round the twig."""
    _p, _r, arc, nout = _toe(side, spec, n=241)
    J = toe_joints(side, spec)
    out = []
    for k in range(TOE_SEGMENTS):
        y = (J[k + 1] - J[k]) / np.linalg.norm(J[k + 1] - J[k])
        mid = arc[-1] * (k + 0.5) / TOE_SEGMENTS
        n_in = -np.array([np.interp(mid, arc, nout[:, c]) for c in range(3)])
        a = np.cross(y, n_in)
        a -= (a @ y) * y
        out.append(a / np.linalg.norm(a))
    return out


def toe_wrap(spec):
    """Rest turning (rad) of a toe round the twig over its length without the claw: s09 flattens (mud) or
    clenches (flight) the toes by fractions of it."""
    _p, _r, arc, nout = _toe(1, spec, n=241)
    th = np.unwrap(np.arctan2(-nout[:, 1], nout[:, 2]))
    return float(abs(np.interp(spec[3] * MM, arc, th) - th[0]))


def _toe_tube(pts, radii, nout, segs, pad=None, knuckle=None, squash_b=1.0, vv=None):
    """Tube along a toe or claw: rings start on the sole (toward the twig) and go round over the top (U 0.5).
    pad (0..1 per point) swells the sole into the digital pads, knuckle the top over the joints; squash_b
    narrows the ring side to side. vv: UV V per point (default 0..1 along the tube)."""
    T = np.gradient(pts, axis=0)
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    n_in = -nout - np.sum(-nout * T, axis=1, keepdims=True) * T
    n_in /= np.linalg.norm(n_in, axis=1, keepdims=True)
    B = np.cross(T, n_in)
    ang = 2.0 * math.pi * np.arange(segs) / segs
    c, s = np.cos(ang), np.sin(ang)
    sole = np.clip(c, 0.0, None) ** 2
    top = np.clip(-c, 0.0, None) ** 2
    pad = np.zeros(len(pts)) if pad is None else pad
    knuckle = np.zeros(len(pts)) if knuckle is None else knuckle
    verts = []
    for i in range(len(pts)):
        rn = radii[i] * (1.0 + 0.32 * pad[i] * sole + 0.16 * knuckle[i] * top - 0.08 * top)
        rb = radii[i] * squash_b * (1.0 + 0.10 * pad[i] + 0.06 * knuckle[i])
        verts.append(pts[i][None] + (rn * c)[:, None] * n_in[i][None] + (rb * s)[:, None] * B[i][None])
    verts = np.vstack(verts)
    if vv is None:
        L = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
        vv = L / max(L[-1], 1e-12)
    faces, uvs = [], []
    for i in range(len(pts) - 1):
        for j in range(segs):
            a, b = i * segs + j, i * segs + (j + 1) % segs
            faces.append((a, b, (i + 1) * segs + (j + 1) % segs, (i + 1) * segs + j))
            u0, u1 = j / segs, (j + 1) / segs
            uvs += [(u0, vv[i]), (u1, vv[i]), (u1, vv[i + 1]), (u0, vv[i + 1])]
    c0 = len(verts)
    verts = np.vstack([verts, pts[0], pts[-1]])
    last = (len(pts) - 1) * segs
    v0, v1 = vv[0], vv[-1]
    for j in range(segs):
        faces.append((c0, (j + 1) % segs, j))
        uvs += [(0.5, v0), ((j + 1) / segs, v0), (j / segs, v0)]
        faces.append((c0 + 1, last + j, last + (j + 1) % segs))
        uvs += [(0.5, v1), (j / segs, v1), ((j + 1) / segs, v1)]
    return verts, faces, uvs


PART_TIBIA, PART_TARSUS, PART_FOOT = 0, 1, 2


def build_leg(side, mats):
    """Leg mesh; integer point attribute 'bt_part' marks tibia / tarsus / foot for skinning (s08), 'sw_toe'
    the toe (-1 = none) and float 'sw_toe_s' the arc length (mm) along it, for the toe bones."""
    s = side
    hip = np.array([s * HIP[0], HIP[1], HIP[2]]) * MM
    heel = np.array([s * HEEL[0], HEEL[1], HEEL[2]]) * MM
    foot = np.array([s * FOOT[0], FOOT[1], FOOT[2]]) * MM
    parts, mat_ids, labels, toe_ids, toe_s = [], [], [], [], []

    def add(vfu, mat, part, toe=-1, arc=None):
        parts.append(vfu)
        mat_ids.extend([mat] * len(vfu[1]))
        labels.extend([part] * len(vfu[0]))
        toe_ids.extend([toe] * len(vfu[0]))
        toe_s.extend(arc if arc is not None else [0.0] * len(vfu[0]))

    tib_end = heel + (hip - heel) / np.linalg.norm(hip - heel) * 1.6 * MM
    tib = bt.catmull_rom([hip, (hip + tib_end) / 2 + np.array([0, -0.6, 0]) * MM, tib_end], samples_per_seg=6)
    ft = np.linspace(0, 1, len(tib))
    tr = (1.7 - 0.6 * ft - 0.3 * ft**4) * MM
    add(bt.tube(tib, tr, segs=12), 2, PART_TIBIA)

    # slender, laterally compressed tarsus, a little thicker at the heel and at the foot joint; its front
    # (UV U 0.5, as on the toes' tops) carries the row of transverse scutes
    tar = np.linspace(0, 1, 26)
    path = heel[None] + (foot - heel)[None] * tar[:, None]
    rad = (0.56 - 0.07 * tar + 0.16 * np.exp(-((tar - 0.03) / 0.07) ** 2) + 0.07 * np.exp(-((tar - 0.96) / 0.06) ** 2)) * MM
    tv, tf, tu = bt.tube(path, rad, segs=16, squash=(1.0, 0.78), up=(0, 1, 0))
    rows = np.linalg.norm(foot - heel) / MM / (TARSUS_SCUTE_MM * LEG_RINGS)
    add((tv, tf, [(uu, vv * rows) for uu, vv in tu]), 0, PART_TARSUS)

    # small fleshy metatarsal pad under the joint, on the top of the twig, where the toes fan out
    pad_path = np.array([foot + np.array([0, 0.62, -0.18]) * MM, foot + np.array([0, 0.0, -0.36]) * MM,
                         foot + np.array([0, -0.58, -0.22]) * MM])
    pad_r = np.array([0.34, 0.48, 0.56, 0.60, 0.60, 0.57, 0.50, 0.42, 0.32]) * MM
    add(bt.tube(bt.catmull_rom(pad_path, 4), pad_r, segs=14, squash=(0.78, 1.18), up=(0, 0, 1)), 0, PART_FOOT)

    for t_i, spec in enumerate(TOES):
        pts, radii, arc, nout = _toe(side, spec)
        n_toe = int(round((len(pts) - 1) * spec[3] / (spec[3] + spec[4])))
        L = spec[3] * MM
        joints = toe_joint_arcs(spec)
        # digital pads under the joints and under the last phalanx, knuckles over the joints
        pad_at = np.concatenate([joints, [L - 0.45 * MM]])
        pad = np.exp(-(((arc[:, None] - pad_at[None, :]) / (0.45 * MM)) ** 2)).sum(1)
        pad *= bt.smoothstep(0.0, 0.8 * MM, arc)  # the base merges into the foot pad
        knuckle = np.exp(-(((arc[:, None] - joints[None, :]) / (0.30 * MM)) ** 2)).sum(1)
        sl = slice(0, n_toe + 1)
        tv, tf, tu = _toe_tube(pts[sl], radii[sl], nout[sl], 14, pad=pad[sl], knuckle=knuckle[sl],
                               vv=arc[sl] / MM / (TOE_SCUTE_MM * LEG_RINGS))
        a = list(np.concatenate([np.repeat(arc[sl], 14), [arc[0], arc[n_toe]]]) / MM)
        add((tv, tf, tu), 0, PART_FOOT, t_i, a)
        sl = slice(n_toe, len(pts))
        cv, cf, cu = _toe_tube(pts[sl], radii[sl], nout[sl], 10, squash_b=CLAW_FLAT)
        a = list(np.concatenate([np.repeat(arc[sl], 10), [arc[n_toe], arc[-1]]]) / MM)
        add((cv, cf, cu), 1, PART_FOOT, t_i, a)

    V, F, U = bt.merge_parts(parts)
    name = "SW_Leg_%s" % ("L" if side > 0 else "R")
    ob = _mesh_with_mats(name, V, F, mat_ids, U, [mats["leg"], mats["claw"], mats["tibia"]])
    attr = ob.data.attributes.new("bt_part", "INT", "POINT")
    attr.data.foreach_set("value", np.asarray(labels, dtype=np.int32))
    attr = ob.data.attributes.new("sw_toe", "INT", "POINT")
    attr.data.foreach_set("value", np.asarray(toe_ids, dtype=np.int32))
    attr = ob.data.attributes.new("sw_toe_s", "FLOAT", "POINT")
    attr.data.foreach_set("value", np.asarray(toe_s, dtype=np.float32))
    return ob


# ---------------------------------------------------------------- mud pellet (CollectMud)

MUD_STOW_PX = (282.0, 158.5)  # at rest the pellet sits inside the closed mouth (and is scaled away)
MUD_HELD_PX = (238.5, 161.6)  # CollectMud: the 'mud' bone carries it forward between the mandible tips
MUD_R_MM = 1.7
MUD_COLOR = (0.089, 0.047, 0.022)  # linear; wet dark-brown mud


def build_mud(mats):
    """Lumpy wet mud pellet (~3.5 mm, the size swallows carry to the nest)."""
    v, f, uv = _uv_sphere(MUD_R_MM * MM, 24, 12)
    d = v / np.linalg.norm(v, axis=1, keepdims=True)
    rng = np.random.default_rng(29)
    bumps = np.zeros(len(v))
    for _ in range(7):
        c = rng.normal(size=3)
        c /= np.linalg.norm(c)
        bumps += rng.uniform(0.08, 0.22) * np.exp(-(1.0 - d @ c) / 0.18)
    v = v * (0.9 + bumps)[:, None] * np.array([1.0, 1.18, 0.88])
    y, z = bs.half_to_bl(*MUD_STOW_PX)
    ob = bt.mesh_object("SW_Mud", v + np.array([0.0, float(y), float(z)]), f, uvs=uv)
    bt.assign(ob, mats["mud"])
    return ob


# ---------------------------------------------------------------- textures for legs and eyes


LEG_RINGS = 8  # scute rows per repeat of the leg texture along V
TOE_SCUTE_MM = 0.62  # transverse scutes along the top of the toes (photos: ~14 on the middle toe)
TARSUS_SCUTE_MM = 1.15  # ... and down the front of the tarsus (~9)
LEG_TEXEL_MM = 0.005  # rough size of a leg texel on the toes / tarsus (for the normal map's slopes)


def _worley(U, V, nu, nv, rng):
    """Periodic cellular noise on the unit square: distances (in cell units) to the nearest and the second
    nearest of nu x nv jittered points, and the nearest one's index."""
    jit = rng.uniform(0.2, 0.8, (nv, nu, 2))
    x, y = U * nu, V * nv
    ix, iy = np.floor(x).astype(int), np.floor(y).astype(int)
    d1 = np.full(U.shape, 9.0)
    d2 = np.full(U.shape, 9.0)
    cid = np.zeros(U.shape)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            cx, cy = ix + dx, iy + dy
            j = jit[cy % nv, cx % nu]
            d = np.hypot(x - cx - j[..., 0], y - cy - j[..., 1])
            closer = d < d1
            d2 = np.where(closer, d1, np.minimum(d2, d))
            cid = np.where(closer, (cy % nv) * nu + (cx % nu), cid)
            d1 = np.minimum(d1, d)
    return d1, d2, cid


def leg_textures(size_u=512, size_v=1024, rings=LEG_RINGS):
    """Bare swallow toes and tarsus as on the close photos (singing_sharp, front_wire_shah, Keats): blackish
    brown horn; along the top of the toes and down the front of the tarsus a row of transverse scutes, low
    uneven shingles that read by their highlights, not by painted lines; down the sides and over the sole small
    rounded reticulate scales. U runs round the limb (top / front at 0.5), V along it, `rings` scutes per
    repeat. Returns colour, normal and roughness maps (satin scutes, rougher seams)."""
    rng = np.random.default_rng(3)
    u = (np.arange(size_u) + 0.5) / size_u
    v = (np.arange(size_v) + 0.5) / size_v
    U, V = np.meshgrid(u, v)
    off = np.abs(U - 0.5)  # 0 on top .. 0.5 on the sole
    band = 1.0 - bt.smoothstep(0.13, 0.19, off)
    # scutes of uneven length whose free edges run a little oblique and wavy (no machined rings); the edges
    # bow back down the sides
    side = np.clip((U - 0.5) / 0.19, -1.0, 1.0)
    q = V * rings + 0.50 * (off / 0.19) ** 2
    q = q + side * (0.05 * np.sin(2 * np.pi * V * 3 + 1.3) + 0.03 * np.sin(2 * np.pi * V * 5 + 0.4))
    w = 1.0 + 0.36 * (rng.random(rings) - 0.5)
    e = np.concatenate([[0.0], np.cumsum(w)]) * rings / w.sum()
    qm = np.mod(q, rings)
    row = np.clip(np.searchsorted(e, qm, side="right") - 1, 0, rings - 1)
    cell = (qm - e[row]) / (e[row + 1] - e[row])  # 0 at a scute's base .. 1 at its free (distal) edge
    seam_s = np.exp(-(np.minimum(cell, 1.0 - cell) / 0.04) ** 2)
    shingle = np.clip(cell, 0.0, 1.0) ** 0.7 * (1.0 - bt.smoothstep(0.88, 1.0, cell))
    var_s = np.sin(row * 12.9898 + 4.1) * 43758.5453
    var_s -= np.floor(var_s)
    d1, d2, cid = _worley(U, V, 16, 6 * rings, rng)
    seam_r = np.exp(-((d2 - d1) / 0.10) ** 2)
    bump_r = np.clip(1.0 - d1 / 0.75, 0.0, 1.0) ** 0.6
    var_r = np.sin(cid * 7.13 + 1.7) * 43758.5453
    var_r -= np.floor(var_r)
    seam = band * seam_s + (1.0 - band) * seam_r
    seam = np.maximum(seam, 0.45 * np.exp(-((off - 0.16) / 0.012) ** 2))  # the scutes' side ends
    h = (band * 0.030 * shingle + (1.0 - band) * 0.018 * bump_r) * (1.0 - 0.7 * seam)  # mm
    # blackish-brown horn (photos: the toes read near-black with soft highlights on each scale); the
    # crevices are darker still, the soles a shade paler, a little dried mud caught in some crevices
    plate = np.array([0.125, 0.110, 0.100])  # sRGB
    crease = np.array([0.060, 0.052, 0.047])
    sole = np.array([0.165, 0.148, 0.136])
    dust_c = np.array([0.36, 0.33, 0.29])
    var = band * var_s + (1.0 - band) * var_r
    base = plate[None, None] * (1.0 - bt.smoothstep(0.30, 0.48, off)[..., None]) + sole[None, None] * bt.smoothstep(0.30, 0.48, off)[..., None]
    col = base * (0.88 + 4.0 * h[..., None] + 0.16 * (var[..., None] - 0.5))
    col = col * (1.0 - 0.40 * seam[..., None]) + crease[None, None] * 0.40 * seam[..., None]
    speck = rng.random((size_v // 4, size_u // 4))
    speck = np.kron(speck, np.ones((4, 4)))[:size_v, :size_u]
    dust = (speck > 0.93) * seam * 0.55
    col = col * (1.0 - dust[..., None]) + dust_c[None, None] * dust[..., None]
    gy, gx = np.gradient(h)
    nrm = np.stack([-gx / LEG_TEXEL_MM, -gy / LEG_TEXEL_MM, np.ones_like(gx)], -1)
    nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)
    rough = 0.52 + 0.08 * (1.0 - band) + 0.06 * (var - 0.5) + 0.22 * seam + 0.25 * dust
    orm = np.stack([rough, rough, rough], -1)  # grey roughness map (read through its G channel by glTF)
    c = bt.np_image(np.clip(col, 0, 1), "SW_Leg_Color", path=os.path.join(bt.TEX, "leg_color.png"))
    n = bt.np_image(nrm * 0.5 + 0.5, "SW_Leg_Normal", path=os.path.join(bt.TEX, "leg_normal.png"), colorspace="Non-Color")
    r = bt.np_image(orm, "SW_Leg_Rough", path=os.path.join(bt.TEX, "leg_rough.png"), colorspace="Non-Color")
    return c, n, r


def eye_texture(me, size_u=128, size_v=128):
    """Iris + pupil by polar angle from the eye axis (+Z local), mapped through the sphere's own UVs."""
    co = np.array([v.co[:] for v in me.vertices])
    r = np.linalg.norm(co, axis=1).max()
    loops_v = np.array([l.vertex_index for l in me.loops])
    uv = np.array([d.uv[:] for d in me.uv_layers.active.data])
    z = co[loops_v, 2] / r
    up_is_v1 = np.corrcoef(z, uv[:, 1])[0, 1] > 0
    rows = (np.arange(size_v) + 0.5) / size_v
    theta = np.degrees((1 - rows) * np.pi if up_is_v1 else rows * np.pi)  # 0 deg = front of the eye
    cols = (np.arange(size_u) + 0.5) / size_u
    T, A = np.meshgrid(theta, cols * 360.0, indexing="ij")
    rng = np.random.default_rng(11)
    streak = np.sin(np.radians(A) * 37 + rng.random() * 6) * 0.5 + np.sin(np.radians(A) * 91) * 0.3
    pupil = np.array([0.006, 0.006, 0.008])
    iris = np.array([0.07, 0.045, 0.03])  # very dark brown: reads black-eyed like the photos
    rim = np.array([0.03, 0.022, 0.018])
    col = np.where((T < 21)[..., None], pupil, iris * (1 + 0.18 * streak[..., None]))
    ring = bt.smoothstep(40, 47, T)[..., None]
    col = col * (1 - ring) + rim * ring
    # glassy cornea; its margin, which the lids hide on a real eye, is matte so the grazing edge doesn't
    # mirror the key light as a pale crescent ("white of the eye")
    rough = np.repeat((0.08 + 0.5 * bt.smoothstep(42, 52, T))[..., None], 3, -1)
    c = bt.np_image(np.clip(col, 0, 1), "SW_Eye_Iris", path=os.path.join(bt.TEX, "eye_iris.png"))
    r = bt.np_image(rough, "SW_Eye_Rough", path=os.path.join(bt.TEX, "eye_rough.png"), colorspace="Non-Color")
    return c, r


# ---------------------------------------------------------------- materials


def bill_keratin_rough(size=512):
    """Fine longitudinal keratin growth lines on the mandibles. Tight value range and weak coat
    to satin horn (photos: Alpsdake / Sharp / Laitche / Keats), without
    sandy noise. Bill UVs: U around the loop, V tip to base."""
    rng = np.random.default_rng(17)
    u = (np.arange(size) + 0.5) / size
    v = (np.arange(size) + 0.5) / size
    U, V = np.meshgrid(u, v)
    # ~56 faint growth lines around the mandible, slightly wavy along its length
    phase = U * 40.0 + 0.010 * np.sin(V * 16.0 * np.pi) + 0.006 * np.sin(V * 41.0 * np.pi)
    lines = 0.5 + 0.5 * np.sin(phase * 2.0 * np.pi)
    grain = rng.normal(0, 1, (size, size))
    for _ in range(8):
        grain = (grain + np.roll(grain, 1, 0) + np.roll(grain, -1, 0)) / 3.0  # blur along the bill
    grain = (grain + 0.5 * np.roll(grain, 1, 1) + 0.5 * np.roll(grain, -1, 1)) / 2.0
    grain /= max(float(np.abs(grain).max()), 1e-6)
    rough = np.clip(0.49 + 0.022 * (lines - 0.5) + 0.010 * grain, 0.43, 0.56)
    orm = np.stack([rough, rough, rough], -1)
    return bt.np_image(orm, "SW_Bill_Rough", path=os.path.join(bt.TEX, "bill_rough.png"), colorspace="Non-Color")


def bill_keratin_normal(size=512):
    """Shallow directional horn growth grain; ~two-degree tangent perturbations, no sand."""
    u = (np.arange(size) + 0.5) / size
    U, V = np.meshgrid(u, u)
    phase = 2 * np.pi * (U * 47 + 0.012 * np.sin(V * 12) + 0.007 * np.sin(V * 37))
    x = 0.035 * np.cos(phase) + 0.008 * np.cos(phase * 2.13 + V * 8)
    y = 0.002 * np.sin(V * 14 + U * 6)
    z = np.sqrt(1 - x*x - y*y)
    image = np.stack([0.5*x+0.5, 0.5*y+0.5, 0.5*z+0.5], -1)
    return bt.np_image(image, "SW_Bill_Normal", path=os.path.join(bt.TEX, "bill_normal.png"), colorspace="Non-Color")


def materials():
    mats = {}
    m = bt.material_textured("SW_Bill", bt.white_image(), rough_img=bill_keratin_rough(),
                             roughness=0.49, normal_img=bill_keratin_normal(), normal_strength=0.12,
                             vertex_color="Col", coat=0.015, specular=0.24, double_sided=False)
    bt.sock(next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), "Coat Roughness").default_value = 0.50
    mats["bill"] = m
    # moist lining, not a plastic plate (photos: continuous yellow-orange cavity). Seen at a grazing angle
    # the open floor mirrored the studio key light and bleached to cream, so the sheen is kept low and soft.
    oral_detail_textures()
    mats["mouth"] = oral_material("SW_Mouth", "Col", roughness=0.38, specular=0.15)
    mats["tongue"] = bt.material_textured("SW_Tongue", bt.white_image(), roughness=0.45, vertex_color="Col", specular=0.12, double_sided=False)
    mats["eye"] = None  # built with the iris texture in build_eyes
    leg_c, leg_n, leg_r = leg_textures()
    mats["leg"] = bt.material_textured("SW_LegSkin", leg_c, normal_img=leg_n, rough_img=leg_r, normal_strength=0.9,
                                       specular=0.30, double_sided=False)
    mats["claw"] = bt.material_flat("SW_Claw", (0.016, 0.013, 0.011), roughness=0.42, specular=0.30)  # dark horn, satin
    mats["tibia"] = bt.material_flat("SW_Tibia", (0.74, 0.70, 0.62), roughness=0.85, specular=0.3)  # white thigh feathers
    mats["mud"] = bt.material_flat("SW_Mud", MUD_COLOR, roughness=0.34, specular=0.5, coat=0.35)
    return mats


def run():
    body = bpy.data.objects["SW_Body"]
    mats = materials()
    up, lo = build_bill(mats)
    tuck_rami(lo)
    clear_rear(up, lo)
    close_bill_tunnel(up, lower=False)
    close_bill_tunnel(lo, lower=True)
    drop_buried_lining(up)
    lining_uvs(up, lower=False)
    lining_uvs(lo, lower=True)
    retract_face(body)
    hollow_mouth(body)
    seat_gape(body)
    # The old standalone gape sheet and palatal shelf are replaced by one connected
    # body interior after the cheek aperture is cut and weighted in s08.
    eyes = build_eyes(body, mats["eye"])
    legs = [build_leg(s, mats) for s in (1, -1)]
    mud = build_mud(mats)
    return "parts: %s" % ", ".join(o.name for o in [up, lo, *eyes, *legs, mud])
