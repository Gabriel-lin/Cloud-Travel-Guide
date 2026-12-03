"""Step 5: body plumage textures (base colour, normal, roughness, specular) generated in UV space.

Every texel maps to an exact point of the traced side photo (the mesh was built from it), so:
1. Region map: plumage regions measured on the photo (chestnut forehead and throat, black lores,
   blue-black breast band, steel-blue upperparts, white underparts) plus anatomical rules where the
   photo can't help (flank and back under the folded wing, undertail).
2. Feathers: a quincunx lattice of overlapping contour feathers laid out in surface millimetres and
   warped so feather size grows from the face (~0.6 mm) to the flanks (~3.3 mm). Each texel shows the
   most forward feather covering it (shingle order). Colour is sampled at that feather's visible
   centre, so region borders follow feather edges like on a real bird.
3. Per feather: barbs, rachis, fringe, overlap shading, tint jitter, and a relief height for the
   normal map. Only my own palette goes into the texture; the photo only decides which region is where.
4. Gloss: the steel-blue of a swallow is structural (iridescent barbules), so the blue regions get a
   strong blue-violet specular tint and low roughness (KHR_materials_specular in the glTF), while the
   white and chestnut plumage stays matt.
"""
import math
import os

import bpy
import numpy as np

import swlib as bt
import swshape as bs
import s03_body as sb
import s04_parts as parts
import feather_scan as fscan

TEX_W, TEX_H = 1024, 2048
DEBUG = bt.DEBUG

(UPPER, CROWN, FOREHEAD, LORES, CHEEK, THROAT, BAND, BELLY, FLANK, UNDERTAIL, GAPE) = range(11)
NCLS = 11

PALETTE = {  # sRGB albedo; the blue's brilliance comes from the specular map, not the albedo
    # Measured on the reference photos (median of the lit plumage): the back is a blackish steel-blue
    # (r:g:b ~ 0.6:0.68:1, far less saturated than royal blue) that only turns blue where it catches
    # the light; the chestnut is a dark brick-rufous (r:g:b ~ 1:0.5:0.27), not orange.
    UPPER: (0.034, 0.040, 0.068),
    CROWN: (0.033, 0.039, 0.066),
    FOREHEAD: (0.37, 0.150, 0.078),
    LORES: (0.020, 0.020, 0.026),
    CHEEK: (0.030, 0.035, 0.060),
    THROAT: (0.40, 0.172, 0.092),
    BAND: (0.030, 0.036, 0.064),
    BELLY: (0.90, 0.88, 0.835),
    FLANK: (0.84, 0.815, 0.765),
    UNDERTAIL: (0.91, 0.885, 0.825),
    GAPE: (0.70, 0.62, 0.40),
}
# Small-passerine body feathers read as a near-continuous surface: outlines only show as faint
# scalloping, strongest on the glossy back where each feather tip catches the light separately.
FRINGE = {UPPER: 0.03, CROWN: 0.02, CHEEK: 0.015, THROAT: 0.03, FOREHEAD: 0.02, FLANK: 0.015, BELLY: 0.012}
# Glossy steel-blue: satin rather than lacquer - every feather has its own sheen (ROUGH_JITTER) and the barbs
# break the highlight into streaks along the flow (ROUGH_STREAK). Chestnut and white plumage are matt.
ROUGH = {UPPER: 0.42, CROWN: 0.45, CHEEK: 0.50, BAND: 0.47, LORES: 0.70, FOREHEAD: 0.72, THROAT: 0.72,
         BELLY: 0.85, FLANK: 0.85, UNDERTAIL: 0.85, GAPE: 0.4}
ROUGH_JITTER = 0.18
ROUGH_STREAK = 0.08
SHAFT_DARK = {}
# Feather relief (normal map) per region. On the photos every small head and body feather shows: the
# crown and mantle are glossy but grainy (each feather tip catches its own highlight), the chestnut is
# velvety with fine scalloping, the white underparts soft with faint feather outlines.
RELIEF = {UPPER: 2.0, CROWN: 1.8, CHEEK: 1.7, BAND: 1.6, LORES: 1.3, THROAT: 1.25, FOREHEAD: 1.2,
          BELLY: 1.0, FLANK: 1.1, UNDERTAIL: 1.0}
RELIEF_GAIN = 3.0  # feather step height = RELIEF_GAIN x 0.015 x feather size (the tips tilt a few degrees)
RELIEF_STRAND = 0.018  # mm of barb-strand relief (x (0.4 + 0.2 x feather mm))
SCALE_CONTRAST = {UPPER: 0.09, CROWN: 0.06, CHEEK: 0.05, BAND: 0.06, THROAT: 0.06, FOREHEAD: 0.05, FLANK: 0.03, BELLY: 0.025,
                  UNDERTAIL: 0.02}
DEFAULT_CONTRAST = 0.015
# Silky barb strands along the feather flow (multiplicative +/-) and pale strands (feather bases /
# barb tips catching light).
STREAK = {UPPER: 0.06, CROWN: 0.05, CHEEK: 0.05, BAND: 0.05, THROAT: 0.045, FOREHEAD: 0.045, LORES: 0.03,
          BELLY: 0.025, FLANK: 0.03, UNDERTAIL: 0.025}  # weaker than the scanned barbs: silky, not hairy
DEFAULT_STREAK = 0.05
PALE_STRANDS = {THROAT: 0.02, FOREHEAD: 0.025, BELLY: 0.01}
FRAY_MM = 0.13  # how far (x feather size) region borders fray along the flow
# Fine flecks from barb tips, scattered on a jittered grid in surface mm: (probability per cell,
# sRGB colour, cell mm, stretch along the feather flow). Blue glints on the crown and back, faint
# pale-chestnut feather tips on the throat.
SPECKLE = {
    CROWN: (0.05, (0.07, 0.10, 0.20), 0.40, 2.0),
    UPPER: (0.04, (0.08, 0.11, 0.22), 0.55, 3.0),
    THROAT: (0.07, (0.52, 0.28, 0.17), 0.35, 1.5),
}
SPECKLE_R_MM = (0.05, 0.10)  # fleck edge (soft) radius
# Real barbs: every feather shows the barb pattern of a scanned swallow body feather (Hansen's Red-rumped
# Swallow sheet, feather_scan.body_stamps; pale belly-side feathers for the white and chestnut plumage, mantle
# feathers for the blue), resampled into the feather's own frame. STAMP_DETAIL: barb contrast; STAMP_GAP:
# where the scanned vane is open (frayed tip, gaps between barbs) the grey downy base of the feather below
# shows through, so edges come out soft and slightly parted instead of a clean scale outline.
PALE_STAMP = (THROAT, FOREHEAD, BELLY, FLANK, UNDERTAIL, GAPE)
STAMP_DETAIL = {UPPER: 0.20, CROWN: 0.17, CHEEK: 0.16, BAND: 0.18, LORES: 0.10, THROAT: 0.11, FOREHEAD: 0.10,
                BELLY: 0.06, FLANK: 0.065, UNDERTAIL: 0.06}
STAMP_GAP = {UPPER: 0.14, CROWN: 0.10, CHEEK: 0.10, BAND: 0.12, THROAT: 0.14, FOREHEAD: 0.10,
             BELLY: 0.16, FLANK: 0.18, UNDERTAIL: 0.16}
GAP_TONE = {BELLY: 0.74, FLANK: 0.72, UNDERTAIL: 0.76, THROAT: 0.66, FOREHEAD: 0.66}  # downy base below (x colour)
DEFAULT_GAP_TONE = 0.72
STAMP_RELIEF = 0.010  # mm of barb relief (x (0.5 + 0.25 x feather mm))
SOFT_CLASSES = (FLANK, BELLY, UNDERTAIL)
SOFT_MM = 2.4  # blur radius of the soft colour transitions
# Specular (tint sRGB, strength 0..1; strength 1 ~ F0 0.076 x tint): blue-violet structural gloss on
# the blue plumage, weak dielectric sheen elsewhere. IRIDESCENT tints vary per feather between these.
SPEC = {UPPER: 0.52, CROWN: 0.46, CHEEK: 0.42, BAND: 0.46, LORES: 0.25, FOREHEAD: 0.22, THROAT: 0.22,
        BELLY: 0.2, FLANK: 0.2, UNDERTAIL: 0.2, GAPE: 0.5}
SPEC_JITTER = 0.55  # per-feather gloss strength varies by this share (patchy highlights, not one lacquer sheet)
IRIDESCENT = (UPPER, CROWN, CHEEK, BAND)
IRID_TINTS = ((0.52, 0.64, 1.0), (0.60, 0.60, 0.98), (0.48, 0.70, 0.94))  # steel-blue, blue-violet, teal-blue
SPEC_MULT = 0.95  # Specular IOR Level = strength x SPEC_MULT (keeps three.js and Blender at the same F0)

# Plumage geometry measured on the side photo (half-res px). y(x) polylines; points outside the
# silhouette make sure the midline texels (which sit on the outline) fall on the right side.
THROAT_TOP = [(250, 158.6), (270, 158.2), (282, 157.6), (296, 157.0), (310, 160.5), (325, 166.5), (338, 175.5), (347, 187), (352, 199), (358, 206)]
THROAT_BOT = [(290, 266), (316, 251), (321, 247), (324, 238), (328, 228), (334, 219), (342, 212), (350, 206), (362, 200)]
BAND_BOT = [(290, 284), (314, 274), (322, 268), (332, 262), (342, 254), (352, 243), (364, 228), (382, 210), (402, 196), (430, 190)]
# Chestnut forehead: a narrow band across the bill base, measured on the head-on photos
# (front_wire_shah, front_wire_mukherjee) in eye units and placed in 3-D, since the side projection
# alone wraps it round the face into a cap. Seen from the front it spans the bill base to just inside
# the eyes, its top edge arched a little above eye level, and it narrows to a point toward each eye
# above the black lores; from the side it is a short patch in front of the eye (head_ground_keats).
FOREHEAD_POLY = [(255, 152), (258, 144), (263, 136.5), (268.5, 130.5), (274, 126.5), (277.5, 125), (278, 128), (273.5, 132),
                 (269, 137), (265, 142.5), (261.5, 148), (259.5, 152.5)]  # side-view envelope
FH_HALF_W = 6.0  # mm from the midline (eye centres 7.3 mm out; the eyeball shows from ~8 mm)
FH_TOP = 2.7  # mm above the eye centre on the midline
FH_TOP_SIDE = 0.9  # ... and at the lateral tips (arched top edge)
FH_LORE_Z0, FH_LORE_SLOPE, FH_BILL_HW = -2.1, 0.42, 1.8  # loral line: bill-base corners up to the eye
FH_AHEAD = 2.0  # mm the band stays in front of the eye centres
LORES_POLY = [(256, 158), (261, 151.5), (265, 147), (271, 142), (278, 137), (285, 131), (291, 125), (297, 126), (303, 131), (306, 138),
              (305, 146), (300, 153), (296, 156.6), (282, 157.4), (270, 157.9), (258, 158.4)]
EYELID_R = 10.5  # dark bare eyelid rim out to this radius (visible eye ~9.4 px)
HEAD_X = 360.0  # head / neck vs. mantle (photo x) for the crown / cheek split
CROWN_U = 0.70
UNDERTAIL_X = 468.0
BELLY_U, FLANK_U, UNDERTAIL_U = 0.36, 0.55, 0.42

# Feather size (mm) at the body landmark rings (bill .. tail base).
FEATHER_MM = [0.6, 0.75, 0.9, 1.1, 1.3, 1.6, 2.0, 2.4, 2.8, 3.1, 3.3, 3.2, 2.9, 2.5]
F_LEN, F_HALFW = 1.75, 0.70  # feather length (lattice rows) / half width (lattice columns)


# ---------------------------------------------------------------- geometry of the UV grid


def body_grid():
    ob = bpy.data.objects["SW_Body"]
    data = np.load(os.path.join(sb.BUILD, "body_field.npz"))
    seg, n = int(data["seg"]), int(data["rings"])
    loop = 2 * seg
    co = bt.object_verts(ob) / bt.MM  # mm
    P3 = np.stack([co[i * loop : i * loop + seg + 1] for i in range(n)])  # (n, seg+1, 3) right half
    sl = data["slices"]
    t = (1 - np.cos(np.pi * np.arange(seg + 1) / seg)) / 2
    Ppx = sl[:, 0][:, None, :] + (sl[:, 1] - sl[:, 0])[:, None, :] * t[None, :, None]
    return P3, Ppx, data["vcoord"], seg, n


def lattice(P3, n, seg, feather_mm=None):
    d_ring = sb.ring_values(FEATHER_MM if feather_mm is None else feather_mm)
    k = np.arange(seg + 1)
    d = d_ring[:, None] * (1 + 0.15 * np.sin(np.pi * k / seg)[None, :] ** 2)
    dv = np.linalg.norm(np.diff(P3, axis=0), axis=2)
    du = np.linalg.norm(np.diff(P3, axis=1), axis=2)
    dmid_v = (d[1:] + d[:-1]) / 2
    dmid_u = (d[:, 1:] + d[:, :-1]) / 2
    qv = np.vstack([np.zeros((1, seg + 1)), np.cumsum(dv / dmid_v, axis=0)])
    qu = np.hstack([np.zeros((n, 1)), np.cumsum(du / dmid_u, axis=1)])
    sv = np.vstack([np.zeros((1, seg + 1)), np.cumsum(dv, axis=0)])
    su = np.hstack([np.zeros((n, 1)), np.cumsum(du, axis=1)])
    return qu, qv, su, sv, d


def texel_coords(vcoord, n, seg):
    v = (np.arange(TEX_H) + 0.5) / TEX_H
    u = (np.arange(TEX_W) + 0.5) / TEX_W
    i_f = np.interp(v, vcoord, np.arange(n, dtype=float))
    k_f = u * seg
    return np.meshgrid(k_f, i_f)  # (H, W) each: k_f, i_f


def sample_grid(G, i_f, k_f):
    n, m = G.shape[:2]
    i0 = np.clip(np.floor(i_f).astype(int), 0, n - 2)
    k0 = np.clip(np.floor(k_f).astype(int), 0, m - 2)
    fi = np.clip(i_f - i0, 0, 1)
    fk = np.clip(k_f - k0, 0, 1)
    if G.ndim == 3:
        fi, fk = fi[..., None], fk[..., None]
    return (
        G[i0, k0] * (1 - fi) * (1 - fk)
        + G[i0 + 1, k0] * fi * (1 - fk)
        + G[i0, k0 + 1] * (1 - fi) * fk
        + G[i0 + 1, k0 + 1] * fi * fk
    )


# ---------------------------------------------------------------- region map


def _in_poly(x, y, poly):
    poly = np.asarray(poly, float)
    inside = np.zeros(x.shape, dtype=bool)
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        cross = ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi)
        inside ^= cross
        j = i
    return inside


def photo_hsv(Px, Py):
    img = bt.load_image(os.path.join(bt.PHOTOS, bs.SIDE_PHOTO))
    a = bt.image_np(img)[::-1, :, :3].astype(np.float64)
    # light blur (feather noise) by 3x3 box twice
    for _ in range(2):
        a = (a + np.roll(a, 1, 0) + np.roll(a, -1, 0)) / 3
        a = (a + np.roll(a, 1, 1) + np.roll(a, -1, 1)) / 3
    x, y = Px * 2.0, Py * 2.0
    h, w = a.shape[:2]
    x = np.clip(x, 0, w - 1.001)
    y = np.clip(y, 0, h - 1.001)
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    rgb = (a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x0 + 1] * fx * (1 - fy) + a[y0 + 1, x0] * (1 - fx) * fy + a[y0 + 1, x0 + 1] * fx * fy)
    mx, mn = rgb.max(-1), rgb.min(-1)
    dd = mx - mn + 1e-9
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    hue = np.where(mx == r, ((g - b) / dd) % 6, np.where(mx == g, (b - r) / dd + 2, (r - g) / dd + 4)) * 60.0
    sat = np.where(mx > 0, dd / (mx + 1e-9), 0)
    return hue, sat, mx, rgb


def _curve(x, pts):
    p = np.asarray(pts, float)
    return np.interp(x, p[:, 0], p[:, 1])


def _in_stripe(Px, Py, pts):
    """Inside a variable-width stripe given as (x, y, half-width) polyline."""
    p = np.asarray(pts, float)
    best = np.full(Px.shape, np.inf)
    hw = np.zeros(Px.shape)
    for (x0, y0, w0), (x1, y1, w1) in zip(p[:-1], p[1:]):
        ex, ey = x1 - x0, y1 - y0
        t = np.clip(((Px - x0) * ex + (Py - y0) * ey) / (ex * ex + ey * ey), 0, 1)
        dist = np.hypot(Px - (x0 + t * ex), Py - (y0 + t * ey))
        closer = dist < best
        best = np.where(closer, dist, best)
        hw = np.where(closer, w0 + (w1 - w0) * t, hw)
    return best < hw


def forehead_band(X, Y, Z):
    """Chestnut frontal band from body-space mm (see FH_*)."""
    ey, ez = (v / bt.MM for v in bs.half_to_bl(*bs.EYE_PX))
    ax, z = np.abs(X), Z - ez
    t = np.clip(ax / FH_HALF_W, 0, 1)
    top = FH_TOP - (FH_TOP - FH_TOP_SIDE) * t**2
    lore = FH_LORE_Z0 + FH_LORE_SLOPE * np.maximum(ax - FH_BILL_HW, 0)
    return (ax < FH_HALF_W) & (z < top) & (z > lore) & (Y < ey - FH_AHEAD)


def region_map(Px, Py, U, P=None):
    """Plumage regions from the measured photo geometry (no photo pixels are used).

    The diagonal throat / band / breast boundaries are y(x) lines across the upright body; on the
    breast midline the chestnut throat reaches lower than on the sides, so the narrow blue-black band
    thins toward the centre as on East Asian birds (gutturalis)."""
    cls = np.full(Px.shape, UPPER, dtype=np.int32)
    behind_band = (Px > BAND_BOT[-1][0]) | (Py > _curve(Px, BAND_BOT))
    in_band = ~behind_band & (Py > _curve(Px, THROAT_BOT))
    head = ~behind_band & ~in_band & (Px < HEAD_X)

    cls[behind_band & (U < FLANK_U)] = FLANK
    cls[behind_band & (U < BELLY_U)] = BELLY
    cls[behind_band & (Px > UNDERTAIL_X) & (U < UNDERTAIL_U)] = UNDERTAIL
    cls[in_band & (U < 0.62)] = BAND

    cls[head] = CHEEK
    cls[head & (U > CROWN_U)] = CROWN
    cls[head & (Py > _curve(Px, THROAT_TOP)) & (U < 0.8)] = THROAT
    cls[head & _in_poly(Px, Py, LORES_POLY)] = LORES
    fh = _in_poly(Px, Py, FOREHEAD_POLY) & (Px < 300)
    if P is not None:
        fh = (fh | (head & (Px < 300))) & forehead_band(*P) & (Py < _curve(Px, THROAT_TOP))
    cls[fh] = FOREHEAD
    ex, ey = bs.EYE_PX
    cls[head & (np.hypot(Px - ex, Py - ey) < EYELID_R)] = LORES
    return cls, photo_hsv(Px, Py)[3]


def _box(a, r, axis):
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r + 1, r)
    cs = np.cumsum(np.pad(a, pad, mode="reflect"), axis=axis)
    n = a.shape[axis]
    return (np.take(cs, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis) - np.take(cs, np.arange(n), axis=axis)) / (2 * r + 1)


def blur(a, r_rows, r_cols, passes=3):
    """Near-Gaussian blur (sigma ~ r); reflect padding is right at both midlines of the mirrored UVs."""
    for _ in range(passes):
        a = _box(_box(a, r_rows, 0), r_cols, 1)
    return a


def flow_noise(shape, along, across, seed):
    """Unit-variance noise smeared `along` texels down the rows (the feather flow): barb strands."""
    rng = np.random.default_rng(seed)
    n = blur(rng.random(shape), along, across, passes=2)
    return (n - n.mean()) / (n.std() + 1e-9)


def majority(cls, radius):
    """Box-window mode filter over class ids."""
    best = np.zeros(cls.shape, dtype=np.float32)
    out = cls.copy()
    k = 2 * radius + 1
    for c in range(NCLS):
        m = (cls == c).astype(np.float32)
        cs = np.cumsum(np.cumsum(np.pad(m, ((radius + 1, radius), (radius + 1, radius)), mode="edge"), 0), 1)
        cnt = cs[k:, k:] - cs[:-k, k:] - cs[k:, :-k] + cs[:-k, :-k]
        better = cnt > best
        out[better] = c
        best = np.maximum(best, cnt)
    return out


# ---------------------------------------------------------------- feathers


def _hash(r, c, seed):
    x = np.sin(r * 127.1 + c * 311.7 + seed * 74.7) * 43758.5453123
    return x - np.floor(x)


def _profile(a):
    a = np.clip(a, 0, 1)
    rise = 0.45 + 0.55 * np.sin(np.minimum(a / 0.55, 1.0) * np.pi / 2)
    tip = np.sqrt(np.clip(1 - ((a - 0.55) / 0.45) ** 2, 0, 1))
    return np.where(a <= 0.55, rise, tip)


def visible_feather(qu, qv):
    """Most forward feather covering each texel: returns root (ru, rv), local a, b, ids, size."""
    H, W = qu.shape
    found = np.zeros((H, W), dtype=bool)
    out = {k: np.zeros((H, W), np.float64) for k in ("ru", "rv", "a", "b", "s", "r", "c")}
    base_r = np.floor(qv)
    for dr in (-2, -1, 0):
        r = base_r + dr
        off = 0.5 * np.mod(r, 2)
        for dc in (0, 1):
            c = np.floor(qu - off) + dc
            ju = (_hash(r, c, 1) - 0.5) * 0.36
            jv = (_hash(r, c, 2) - 0.5) * 0.30
            s = 0.9 + 0.2 * _hash(r, c, 3)
            ru, rv = c + off + ju, r + jv
            a = (qv - rv) / (F_LEN * s)
            b = (qu - ru) / (F_HALFW * s)
            cov = (a >= 0) & (a <= 1) & (np.abs(b) <= _profile(a)) & ~found
            for k, val in (("ru", ru), ("rv", rv), ("a", a), ("b", b), ("s", s), ("r", r), ("c", c)):
                out[k][cov] = val[cov]
            found |= cov
    # rare gaps: treat as the base of the current row's feather
    gap = ~found
    if gap.any():
        r = base_r[gap]
        off = 0.5 * np.mod(r, 2)
        c = np.round(qu[gap] - off)
        out["ru"][gap], out["rv"][gap] = c + off, r
        out["a"][gap] = np.clip(qv[gap] - r, 0, 1) * 0.3
        out["b"][gap] = 0.0
        out["s"][gap] = 1.0
        out["r"][gap], out["c"][gap] = r, c
    return out, float(gap.mean())


def scan_barbs(fv, cls, dmm):
    """Barb relief (zero-mean) and open-vane share (0..1) per texel from the scanned body feathers: each
    lattice feather gets one scan (by its id, mirrored for half of them) laid over its root-to-tip frame."""
    a, b = np.clip(fv["a"], 0, 1), fv["b"]
    fr, fc = fv["r"], fv["c"]
    flip = np.where(_hash(fr, fc, 14) < 0.5, -1.0, 1.0)
    det = np.zeros(a.shape)
    opn = np.zeros(a.shape)
    pale = np.isin(cls, PALE_STAMP)
    for kind, sel in (("pale", pale), ("dark", ~pale)):
        D, A = fscan.body_stamps(kind)
        n, rows, cols = D.shape
        k = np.minimum((_hash(fr, fc, 13) * n).astype(int), n - 1)
        ri = np.clip(np.round(a * (rows - 1)).astype(int), 0, rows - 1)
        ci = np.clip(np.round((flip * b / 1.25 + 1) / 2 * (cols - 1)).astype(int), 0, cols - 1)
        det = np.where(sel, D[k, ri, ci], det)
        opn = np.where(sel, 1 - A[k, ri, ci], opn)
    fine = 0.5 + 0.5 * bt.smoothstep(0.6, 1.6, dmm)  # head feathers span a few texels: less barb detail
    tipward = bt.smoothstep(0.55, 0.95, a)  # only the exposed part of the vane shows what lies below
    k_gap = np.array([STAMP_GAP.get(c, 0.0) for c in range(NCLS)])[cls]
    return np.clip(det, -2.5, 2.5) * fine, opn * tipward * k_gap


def build_textures():
    P3, Ppx, vcoord, seg, n = body_grid()
    qu_g, qv_g, su_g, sv_g, d_g = lattice(P3, n, seg)
    # d17: coarser bill-end scale on FOREHEAD/THROAT only. Ring 2 is a blend so
    # the scale does not dip from 1.40 mm back to official 0.9. Lores stay official.
    _rufous_mm = list(FEATHER_MM)
    _rufous_mm[0], _rufous_mm[1], _rufous_mm[2] = 1.35, 1.40, 1.20
    qu_gc, qv_gc, su_gc, sv_gc, d_gc = lattice(P3, n, seg, _rufous_mm)
    k_f, i_f = texel_coords(vcoord, n, seg)
    U = k_f / seg
    Px = sample_grid(Ppx[..., 0], i_f, k_f)
    Py = sample_grid(Ppx[..., 1], i_f, k_f)
    qu = sample_grid(qu_g, i_f, k_f)
    qv = sample_grid(qv_g, i_f, k_f)
    su = sample_grid(su_g, i_f, k_f)
    sv = sample_grid(sv_g, i_f, k_f)
    dmm = sample_grid(d_g, i_f, k_f)
    qu_c = sample_grid(qu_gc, i_f, k_f)
    qv_c = sample_grid(qv_gc, i_f, k_f)
    su_c = sample_grid(su_gc, i_f, k_f)
    sv_c = sample_grid(sv_gc, i_f, k_f)
    dmm_c = sample_grid(d_gc, i_f, k_f)

    P = [sample_grid(P3[..., j], i_f, k_f) for j in range(3)]
    cls_px, photo_rgb = region_map(Px, Py, U, P)

    fv, gap = visible_feather(qu, qv)
    a, b, s = fv["a"], fv["b"], fv["s"]
    # Barb strands: noise drawn out along the feather flow (texture rows), short on the face, long on
    # the body. Region borders fray the same way: each texel looks its class up a strand-dependent
    # distance up/down the flow, so edges come out fibrous like real plumage (no per-feather steps).
    mm_row = np.abs(np.gradient(sv, axis=0)) + 1e-6
    mm_col = np.abs(np.gradient(su, axis=1)) + 1e-6
    wc = bt.smoothstep(0.9, 2.8, dmm)
    strand = flow_noise((TEX_H, TEX_W), 9, 0, 31) * (1 - wc) + flow_noise((TEX_H, TEX_W), 26, 1, 32) * wc
    fray = FRAY_MM * dmm
    rows = np.clip(np.arange(TEX_H)[:, None] + np.tanh(flow_noise((TEX_H, TEX_W), 20, 1, 33)) * fray / mm_row, 0, TEX_H - 1)
    cols = np.clip(np.arange(TEX_W)[None, :] + np.tanh(flow_noise((TEX_H, TEX_W), 14, 2, 34)) * 0.35 * fray / mm_col, 0, TEX_W - 1)
    ri, ci = np.round(rows).astype(int), np.round(cols).astype(int)
    cls = cls_px[ri, ci]

    # Apply the coarser rufous lattice and a longer/weaker streak only after
    # class/fray, so lore/crown borders stay on the official 0.6 mm lattice.
    use = np.isin(cls, (FOREHEAD, THROAT))
    fv_c, _gap_c = visible_feather(qu_c, qv_c)
    fv = {k: np.where(use, fv_c[k], fv[k]) for k in fv}
    a, b, s = fv["a"], fv["b"], fv["s"]
    dmm = np.where(use, dmm_c, dmm)
    su = np.where(use, su_c, su)
    sv = np.where(use, sv_c, sv)
    strand_soft = flow_noise((TEX_H, TEX_W), 20, 1, 31) * 0.45 + flow_noise((TEX_H, TEX_W), 28, 1, 32) * 0.55
    strand = np.where(use, strand_soft, strand)
    print("d17 rufous scale: %d texels (%.2f%%)" % (int(use.sum()), 100 * float(use.mean())), flush=True)

    pal = np.array([PALETTE[c] for c in range(NCLS)])
    # belly -> flank -> upperparts grade into each other; the throat bands and head marks stay crisp
    soft_cls = np.isin(np.arange(NCLS), SOFT_CLASSES)
    m = soft_cls[cls_px].astype(np.float64)
    r_rows, r_cols = int(SOFT_MM / 0.065), int(SOFT_MM / 0.045)
    soft = blur(pal[cls_px] * m[..., None], r_rows, r_cols) / np.maximum(blur(m, r_rows, r_cols), 1e-6)[..., None]
    base = np.where(soft_cls[cls][..., None], soft[ri, ci], pal[cls])
    fid_r, fid_c = fv["r"], fv["c"]
    tint = 1.0 + 0.05 * (_hash(fid_r, fid_c, 7) - 0.5)
    warm = 0.02 * (_hash(fid_r, fid_c, 8) - 0.5)
    col = base * tint[..., None]
    col[..., 0] += warm
    col[..., 2] -= warm

    # local feather frame in mm
    x_b = b * F_HALFW * s * dmm  # lateral, from rachis
    prof = _profile(a)
    margin = (prof - np.abs(b)) * F_HALFW * s * dmm  # mm to the side edge
    tipd = (1 - a) * F_LEN * s * dmm  # mm to the tip
    edge = np.minimum(margin, tipd * 0.6)

    vis = bt.smoothstep(0.22, 0.8, a)
    contrast = np.array([SCALE_CONTRAST.get(c, DEFAULT_CONTRAST) for c in range(NCLS)])[cls]
    shade = 1.0 - contrast * (1.0 - vis)
    fr = np.array([FRINGE.get(c, 0.0) for c in range(NCLS)])[cls]
    fringe = (1 - bt.smoothstep(0.02, 0.22 + 0.05 * dmm, edge)) * fr
    col = col * shade[..., None] + fringe[..., None] * (1 - col) * 0.9

    # scanned barbs (see STAMP_*)
    det, gapv = scan_barbs(fv, cls, dmm)
    k_det = np.array([STAMP_DETAIL.get(c, 0.0) for c in range(NCLS)])[cls]
    k_det = k_det * np.where(use, 0.45, 1.0)
    col *= (1 + k_det * det)[..., None]
    tone = np.array([GAP_TONE.get(c, DEFAULT_GAP_TONE) for c in range(NCLS)])[cls]
    col *= (1 - gapv * (1 - tone))[..., None]

    st = np.tanh(strand)
    k_st = np.array([STREAK.get(c, DEFAULT_STREAK) for c in range(NCLS)])[cls]
    k_st = k_st * np.where(use, 0.55, 1.0)
    col *= (1 + k_st * st)[..., None]
    k_pale = np.array([PALE_STRANDS.get(c, 0.0) for c in range(NCLS)])[cls]
    col += (k_pale * bt.smoothstep(0.9, 2.1, strand))[..., None] * (1 - col)
    spec = [SPECKLE.get(c, (0.0, (0.0, 0.0, 0.0), 1.0, 1.0)) for c in range(NCLS)]
    sp_p = np.array([s_[0] for s_ in spec])[cls]
    sp_c = np.array([s_[1] for s_ in spec])[cls]
    cell = np.array([s_[2] for s_ in spec])[cls]
    stretch = np.array([s_[3] for s_ in spec])[cls]
    cu, cv = su / cell, sv / (cell * stretch)
    iu, iv = np.floor(cu), np.floor(cv)
    du = cu - iu - (0.2 + 0.6 * _hash(iu, iv, 21))
    dv = cv - iv - (0.2 + 0.6 * _hash(iu, iv, 22))
    d_mm = np.hypot(du * cell, dv * cell)
    spot = (1 - bt.smoothstep(*SPECKLE_R_MM, d_mm)) * (_hash(iu, iv, 23) < sp_p)
    col = col * (1 - spot[..., None]) + sp_c * spot[..., None]
    shaft_w = 0.03 + 0.015 * dmm
    sd = np.array([SHAFT_DARK.get(c, 0.0) for c in range(NCLS)])[cls]
    shaft = (1 - bt.smoothstep(shaft_w * 0.5, shaft_w * 2.2, np.abs(x_b))) * vis
    shaft = shaft * np.where(use, 0.50, 1.0)
    col *= (1 - shaft * (0.06 + sd))[..., None]
    col = np.clip(col, 0, 1)

    # height (mm) and normals
    dome = np.sqrt(np.clip(1 - (b / np.maximum(prof, 1e-3)) ** 2, 0, 1))
    tip_roll = 1.0 - 0.6 * bt.smoothstep(0.72, 1.0, a)  # tips lie down onto the feather below
    relief = blur(np.array([RELIEF.get(c, 1.0) for c in range(NCLS)])[cls], 8, 8, passes=2)  # no seams at region borders
    Hmm = relief * RELIEF_GAIN * 0.015 * dmm * bt.smoothstep(0.15, 1.0, a) * tip_roll * (0.55 + 0.45 * dome) + RELIEF_STRAND * st * (0.4 + 0.2 * dmm)
    Hmm = Hmm + STAMP_RELIEF * det * (0.5 + 0.25 * dmm) * np.where(use, 0.45, 1.0) - 0.02 * dmm * gapv
    dsu = np.gradient(su, axis=1)
    dsv = np.gradient(sv, axis=0)
    dHu = np.gradient(Hmm, axis=1) / np.where(np.abs(dsu) < 1e-6, 1e-6, dsu)
    dHv = np.gradient(Hmm, axis=0) / np.where(np.abs(dsv) < 1e-6, 1e-6, dsv)
    nrm = np.stack([-dHu, -dHv, np.ones_like(dHu)], -1)
    nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)

    rough = np.array([ROUGH.get(c, 0.66) for c in range(NCLS)])[cls]
    rough = np.clip(rough + 0.08 * fringe + ROUGH_JITTER * (_hash(fid_r, fid_c, 9) - 0.5) + ROUGH_STREAK * st
                    + 0.12 * (1 - vis) + 0.10 * gapv, 0.26, 0.92)

    # structural gloss: each blue feather reflects its own hue between blue, violet and teal
    spec_a = np.array([SPEC.get(c, 0.3) for c in range(NCLS)])[cls]
    spec_a = np.clip(spec_a * (1.0 + SPEC_JITTER * (_hash(fid_r, fid_c, 11) - 0.5)) * (0.55 + 0.45 * vis)
                     * (1 - 0.6 * gapv) * (1 + 0.12 * det), 0, 1)
    tints = np.array(IRID_TINTS)
    p = _hash(fid_r, fid_c, 12) * (len(tints) - 1)
    i0 = np.clip(np.floor(p).astype(int), 0, len(tints) - 2)
    f = (p - i0)[..., None]
    irid_tint = tints[i0] * (1 - f) + tints[i0 + 1] * f
    irid = np.isin(cls, IRIDESCENT)[..., None]
    spec_rgb = np.where(irid, irid_tint, 1.0)
    spec = np.concatenate([spec_rgb, spec_a[..., None]], -1)

    return {
        "color": col.astype(np.float32),
        "normal": (nrm * 0.5 + 0.5).astype(np.float32),
        "rough": rough.astype(np.float32),
        "spec": spec.astype(np.float32),
        "cls_px": cls_px,
        "cls": cls,
        "photo": photo_rgb.astype(np.float32),
        "gap": gap,
    }


def save_textures(tx):
    col = bt.np_image(tx["color"], "SW_Body_Color", path=os.path.join(bt.TEX, "body_color.png"))
    nrm = bt.np_image(tx["normal"], "SW_Body_Normal", path=os.path.join(bt.TEX, "body_normal.png"), colorspace="Non-Color")
    r = tx["rough"]
    orm = np.stack([np.ones_like(r), r, np.zeros_like(r)], -1)
    rgh = bt.np_image(orm, "SW_Body_ORM", path=os.path.join(bt.TEX, "body_orm.png"), colorspace="Non-Color")
    spc = bt.np_image(tx["spec"], "SW_Body_Spec", path=os.path.join(bt.TEX, "body_spec.png"))
    # debug: class map + photo sample side by side (half size)
    pal = np.array([PALETTE[c] for c in range(NCLS)])
    dbg = np.concatenate([pal[tx["cls_px"]][::2, ::2], tx["photo"][::2, ::2], tx["color"][::2, ::2]], axis=1)
    bt.np_image(dbg, "dbg_body_regions", path=os.path.join(DEBUG, "body_regions.png"))
    return col, nrm, rgh, spc


def specular_nodes(nt, bsdf, spec_img, loc=(-700, -650)):
    """RGBA specular map: RGB -> Specular Tint (sRGB), A x SPEC_MULT -> Specular IOR Level. The glTF
    exporter turns the multiply into specularColorFactor, so three.js gets the same F0 as Blender."""
    s = bt.tex_node(nt, spec_img, loc)
    nt.links.new(s.outputs["Color"], bt.sock(bsdf, "Specular Tint"))
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = SPEC_MULT
    mul.location = (loc[0] + 300, loc[1])
    nt.links.new(s.outputs["Alpha"], mul.inputs[0])
    nt.links.new(mul.outputs[0], bt.sock(bsdf, "Specular IOR Level"))
    return s


def body_material(col, nrm, orm, spec):
    """u = 0 / 1 are the ventral / dorsal midlines (white belly vs blue back), so every map clamps
    (EXTEND -> CLAMP_TO_EDGE in glTF) instead of wrapping one midline's colour onto the other."""
    mat, nt, bsdf = bt.new_material("SW_Body_Plumage")
    c = bt.tex_node(nt, col, (-700, 250))
    nt.links.new(c.outputs["Color"], bt.sock(bsdf, "Base Color"))
    o = bt.tex_node(nt, orm, (-700, -50), non_color=True)
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.location = (-400, -50)
    nt.links.new(o.outputs["Color"], sep.inputs[0])
    nt.links.new(sep.outputs[1], bt.sock(bsdf, "Roughness"))
    n = bt.tex_node(nt, nrm, (-700, -350), non_color=True)
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nm.location = (-400, -350)
    nm.inputs["Strength"].default_value = 1.0
    nt.links.new(n.outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], bt.sock(bsdf, "Normal"))
    specular_nodes(nt, bsdf, spec)
    for node in nt.nodes:
        if node.type == "TEX_IMAGE":
            node.extension = "EXTEND"
    bt.sock(bsdf, "Sheen Weight").default_value = 0.06
    bt.sock(bsdf, "Sheen Roughness").default_value = 0.5
    bt.sock(bsdf, "Sheen Tint").default_value = (0.62, 0.60, 0.58, 1)
    mat.use_backface_culling = True
    return mat


def run():
    tx = build_textures()
    col, nrm, orm, spec = save_textures(tx)
    mat = body_material(col, nrm, orm, spec)
    body = bpy.data.objects["SW_Body"]
    bt.assign(body, mat)
    lining = parts.mouth_lining(body, parts.gullet_material())
    np.save(os.path.join(sb.BUILD, "plumage_cls.npy"), tx["cls"].astype(np.uint8))  # row 0 = v 0
    return "plumage textures %dx%d written, lattice gaps %.4f, %d faces of mouth lining" % (TEX_W, TEX_H, tx["gap"], lining)
