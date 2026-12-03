"""Step 3: head + body as one continuous mesh, inflated from the traced side silhouette.

Shape: along each slice (ventral point V -> dorsal point D on the outline) the half-width is
    hx(P) = Wt(P) * (1 - (1 - d(P)/dmax)^n)^(1/n)
where d is the distance from P to the smoothed outline curve (bill/tail cut segments excluded),
dmax the largest d on that slice, and Wt a smooth half-width field anchored at measured widths.
The side view therefore matches the photo exactly and every cross-section is rounded and smooth.

The photo silhouette behind the shoulder is mostly folded wing (the primaries reach far past the
tail base), so the rump follows BACK_LINE under the wing instead; the wings are separate cards (s07).

Topology: rings along the slices, cosine-spaced half rings. UVs mirrored left/right:
u = 0 ventral midline .. 1 dorsal midline, v = 0 bill end .. 1 tail end.
"""
import math
import os

import numpy as np

import swlib as bt
import swshape as bs
import photo_trace as tt

BUILD = bt.BUILD
DEBUG = bt.DEBUG

SEG = 32  # samples per half ring (k = 0 ventral .. SEG dorsal)

SEED = (300, 400)  # (y, x) inside the bird, half-res px
BILL_CUT = ((253.5, 147.0), (252.0, 166.0))  # keeps a ~2 mm bill stub that the bill mesh covers
TAIL_CUT = ((567.0, 403.0), (537.0, 437.0))  # uppertail / undertail coverts end (tail base)
# raised crown feathers trimmed back to the skull line, nape eased into the mantle
# (the side photo's bird has its crown raised; sleek birds, e.g. the Keats photos, show a lower, flatter crown)
CROWN_LINE = [(305, 109), (325, 103), (345, 101), (365, 104.5), (382, 115.5), (395, 130), (403, 150), (408, 172)]
# back and rump under the folded wing (the photo outline there is the wing's upper edge)
BACK_LINE = [(470, 242), (500, 273), (520, 298), (540, 331), (556, 370), (567, 403)]
# belly -> vent -> undertail coverts, bridging the legs and the post
VENT_LINE = [(384, 380), (402, 391), (420, 402), (440, 412), (460, 420), (480, 426), (500, 431), (520, 434.5), (537, 437)]

# Landmarks (half-res px). Pairs define slice orientation; first/last pairs come from the cut lines.
DORSAL = [
    None, (266, 135), (282, 121), (300, 107), (322, 100), (350, 99), (385, 118),
    (412, 181), (440, 211), (470, 242), (500, 272), (526, 312), (550, 365), None,
]
VENTRAL = [
    None, (264, 171), (281, 186), (298, 203), (312, 217), (319, 238), (321, 262),
    (330, 293), (345, 333), (372, 368), (405, 392), (450, 416), (500, 431), None,
]
RINGS_PER_GAP = [3, 4, 4, 5, 5, 5, 5, 6, 6, 6, 6, 6, 5]

# Per landmark ring: max half-width (mm), dorsal / ventral roundness exponents (lower = more tapered).
# Broad flat head with a wide gape, broad flight-muscle shoulders, slim rear. The front photos give
# ~24 mm across the breast *with* the folded wings, so the body itself is ~21 mm; slim and tapering
# behind the breast (a swallow is streamlined, not a round-bellied perching bird). From the front
# (Shah, Mukherjee) the head is as broad as the neck and breast below it, ~3.6x the bill base, with a
# flat, wide crown arch and full cheeks / ear coverts that reach out past the eyes, so the eyes sit in
# the side of the face instead of standing out of the outline; in front of the eyes the lores taper
# quickly to the bill (the eyes look a little forward past them); the chin and throat are broad and full.
RING_WIDTH = [2.4, 5.3, 7.0, 8.1, 10.7, 10.8, 10.6, 10.6, 10.6, 10.5, 9.9, 8.5, 6.6, 5.0]
RING_ND = [2.0, 2.7, 3.2, 3.3, 3.2, 2.85, 2.45, 2.3, 2.3, 2.3, 2.25, 2.2, 2.1, 2.0]  # flat, broad crown
RING_NV = [1.9, 2.0, 2.15, 2.2, 2.2, 2.15, 2.1, 2.15, 2.2, 2.2, 2.2, 2.1, 2.0, 2.0]  # full chin and throat
# The eye sits in the side of the face: the feathering round it lies a little lower than the cheeks and
# ear coverts behind it, so from the front the eyes stay inside the head outline (Shah). The side of the
# head is eased in round the eye by up to EYE_SOCKET_MM (s04 then seats the eyeball on that surface).
EYE_SOCKET_MM, EYE_SOCKET_R_MM, EYE_SOCKET_AHEAD_MM = 0.9, 3.4, 0.0
TMED_SMOOTH = 2.5  # rings: gaussian smoothing of each ring's widest-point position
DORSAL_SHRINK = 3.0  # px: scapulars / wing coverts sit on the mantle; the wing cards add them back
SHRINK_X = (410.0, 480.0)


def _side(p, a, b):
    return (p[0] - a[0]) * (b[1] - a[1]) - (p[1] - a[1]) * (b[0] - a[0])


def _line_y(line, x):
    pts = np.asarray(line, float)
    return np.interp(x, pts[:, 0], pts[:, 1])


def body_mask():
    a, m = tt.segment(bs.SIDE_PHOTO, crop=(0, 470, 0, 960), seed=SEED, grey_tol=0.06)
    h, w = m.shape
    yy, xx = np.mgrid[0:h, 0:w]
    s_tip = np.sign(_side((240.0, 158.0), *BILL_CUT))
    m &= ~((np.sign(_side((xx, yy), *BILL_CUT)) == s_tip) & (xx < 258))
    s_tail = np.sign(_side((600.0, 470.0), *TAIL_CUT))
    m &= ~((np.sign(_side((xx, yy), *TAIL_CUT)) == s_tail) & (xx > 520))
    for line, above in ((CROWN_LINE, True), (BACK_LINE, True)):
        x0, x1 = int(line[0][0]), int(line[-1][0])
        cols = np.arange(x0, x1 + 1)
        lim = _line_y(line, cols)
        for x, ly in zip(cols, lim):
            m[: int(math.ceil(ly)), x] = False
    m[:, int(BACK_LINE[-1][0]) + 1 :] = False
    vx0, vx1 = int(VENT_LINE[0][0]), int(VENT_LINE[-1][0])
    for x in range(vx0, vx1 + 1):
        ly = int(round(float(_line_y(VENT_LINE, x))))
        m[ly + 1 :, x] = False
        col = np.nonzero(m[:, x])[0]
        if len(col):
            m[col[0] : ly + 1, x] = True  # bridge the leg notch
    m[:, vx1 + 1 :] &= yy[:, vx1 + 1 :] < 437
    m = tt.largest_component(m, SEED)
    for x in range(int(SHRINK_X[0]), int(BACK_LINE[0][0]) + 1):
        col = np.nonzero(m[:, x])[0]
        if len(col) == 0:
            continue
        k = int(round(DORSAL_SHRINK * min(1.0, (x - SHRINK_X[0]) / 25.0)))
        if k > 0 and len(col) > 2 * k + 4:
            m[col[0] : col[0] + k, x] = False
    return a, m


_MOORE = [(-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1)]  # (dy, dx), clockwise


def trace_contour(mask, sigma=2.5):
    """Ordered outer boundary (x, y) of the mask by Moore-neighbour tracing, resampled at 1 px and
    gaussian-smoothed as a closed curve. Unlike rays from one centre this follows the concave throat."""
    ys, xs = np.nonzero(mask)
    k0 = np.lexsort((xs, ys))[0]
    start = (int(ys[k0]), int(xs[k0]))
    h, w = mask.shape

    def inside(p):
        return 0 <= p[0] < h and 0 <= p[1] < w and mask[p]

    pts = [start]
    cur, back_dir = start, 6  # the top-left pixel: west of it is background
    first_move = None
    for _ in range(40 * (h + w)):
        nxt = None
        for i in range(8):
            d = (back_dir + 1 + i) % 8
            cand = (cur[0] + _MOORE[d][0], cur[1] + _MOORE[d][1])
            if inside(cand):
                nxt = cand
                break
        if nxt is None:
            break
        if cur == start:  # Jacob's criterion: stop when the first move would repeat
            if first_move is None:
                first_move = nxt
            elif nxt == first_move:
                break
        back_dir = (d + 4) % 8
        cur = nxt
        pts.append(cur)
    if len(pts) > 1 and pts[-1] == pts[0]:
        pts.pop()
    poly = np.array([(p[1], p[0]) for p in pts], float)
    closed = np.vstack([poly, poly[:1]])
    n = max(int(bt.arclength(closed)[-1]), 16)
    r = bt.resample(closed, n + 1)[:-1]
    rad = int(3 * sigma)
    ks = np.arange(-rad, rad + 1)
    ker = np.exp(-0.5 * (ks / sigma) ** 2)
    ker /= ker.sum()
    sm = np.zeros_like(r)
    for o, kw in zip(ks, ker):
        sm += np.roll(r, o, axis=0) * kw
    return sm


def _closest_index(poly, p):
    return int(np.argmin(np.linalg.norm(poly - np.asarray(p, float), axis=1)))


def _seg_dist(points, a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    e = b - a
    t = np.clip(((points - a) @ e) / (e @ e), 0, 1)
    return np.linalg.norm(points - (a + t[:, None] * e), axis=1)


def outline_parts(contour):
    """Split the closed contour into dorsal rail, ventral rail and the 'real' outline (no cut parts)."""
    near_bill = _seg_dist(contour, *BILL_CUT) < 1.6
    near_tail = _seg_dist(contour, *TAIL_CUT) < 1.6
    real = contour[~(near_bill | near_tail)]
    n = len(contour)
    # cut corners: contour points nearest to each cut line end
    b_top, b_bot = _closest_index(contour, BILL_CUT[0]), _closest_index(contour, BILL_CUT[1])
    t_top, t_bot = _closest_index(contour, TAIL_CUT[0]), _closest_index(contour, TAIL_CUT[1])
    crown = _closest_index(contour, (340, 99))
    belly = _closest_index(contour, (372, 368))

    def path(i0, i1, via):
        fwd = [(i0 + k) % n for k in range(((i1 - i0) % n) + 1)]
        if via in fwd:
            return fwd
        return [(i0 - k) % n for k in range(((i0 - i1) % n) + 1)]

    dors = smooth_rail(contour[path(b_top, t_top, crown)])
    vent = smooth_rail(contour[path(b_bot, t_bot, belly)])
    return dors, vent, np.vstack([dors, vent])


RAIL_SIGMA_PX = 6.0  # ~1.3 mm: removes segmentation steps at feather tips and colour bands


def smooth_rail(rail, sigma=RAIL_SIGMA_PX):
    """Gaussian-smooth an open polyline at 1 px spacing, keeping both end points fixed."""
    r = bt.resample(rail, max(int(bt.arclength(rail)[-1]), 8))
    rad = int(3 * sigma)
    pad = np.vstack([2 * r[0] - r[rad:0:-1], r, 2 * r[-1] - r[-2 : -rad - 2 : -1]])
    ks = np.arange(-rad, rad + 1)
    ker = np.exp(-0.5 * (ks / sigma) ** 2)
    ker /= ker.sum()
    out = np.stack([np.convolve(pad[:, k], ker, mode="valid") for k in range(2)], 1)
    out[0], out[-1] = r[0], r[-1]
    return out


def _rail_params(rail, landmarks):
    """Arc-length fraction of each landmark projected onto the rail (None -> rail end)."""
    s = bt.arclength(rail)
    out = []
    for i, p in enumerate(landmarks):
        if p is None:
            out.append(0.0 if i == 0 else 1.0)
        else:
            out.append(s[_closest_index(rail, p)] / s[-1])
    return np.array(out)


def slices(dors, vent):
    """Ring end points: landmark rail positions interpolated smoothly (C1) over the ring index."""
    pd = _rail_params(dors, DORSAL)
    pv = _rail_params(vent, VENTRAL)
    D = bt.sample_at(dors, np.clip(ring_values(pd), 0, 1))
    V = bt.sample_at(vent, np.clip(ring_values(pv), 0, 1))
    return np.stack([V, D], 1)


def ring_values(values):
    """Landmark values -> one value per ring, Catmull-Rom over the landmark index (no flat spots)."""
    lm = np.concatenate([[0], np.cumsum(RINGS_PER_GAP)]).astype(float)
    pts = np.stack([lm, np.asarray(values, float)], 1)
    curve = bt.catmull_rom(pts, samples_per_seg=200)
    ring_idx = np.arange(int(lm[-1]) + 1, dtype=float)
    return np.interp(ring_idx, curve[:, 0], curve[:, 1])


def dist_to_outline(P, real):
    out = np.empty(len(P))
    for s in range(0, len(P), 2000):
        q = P[s : s + 2000]
        out[s : s + 2000] = np.sqrt(((q[:, None, :] - real[None, :, :]) ** 2).sum(-1)).min(1)
    return out


def medial_positions(sl, real):
    """Per slice: fraction along V->D of the point farthest from the outline (centroid of the top band)."""
    dense_t = np.linspace(0, 1, 241)
    out = []
    for V, D in sl:
        Pd = V[None] + (D - V)[None] * dense_t[:, None]
        dd = dist_to_outline(Pd, real)
        wgt = np.clip(dd - 0.9 * dd.max(), 0, None)
        out.append(float((dense_t * wgt).sum() / max(wgt.sum(), 1e-9)))
    out = np.array(out)
    ks = np.arange(-8, 9)
    ker = np.exp(-0.5 * (ks / TMED_SMOOTH) ** 2)
    pad = np.concatenate([np.full(8, out[0]), out, np.full(8, out[-1])])
    return np.convolve(pad, ker / ker.sum(), mode="valid")


def ring_halfwidths(t, t_med, width, nd, nv):
    """Piecewise superellipse across the slice: ventral side (t < t_med) and dorsal side."""
    lo = np.clip((t_med - t) / max(t_med, 1e-6), 0, 1)
    hi = np.clip((t - t_med) / max(1 - t_med, 1e-6), 0, 1)
    pv = (1.0 - lo**nv) ** (1.0 / nv)
    pd = (1.0 - hi**nd) ** (1.0 / nd)
    return width * np.where(t < t_med, pv, pd)


def debug_plot(photo, mask, contour, sl, name="body_slices.png"):
    img = photo.copy()
    img[~mask] *= 0.45

    def dot(x, y, col):
        xi, yi = int(round(x)), int(round(y))
        if 0 <= yi < img.shape[0] and 0 <= xi < img.shape[1]:
            img[yi, xi] = col

    for p in contour:
        dot(p[0], p[1], (0.1, 1.0, 0.2))
    for V, D in sl:
        for f in np.linspace(0, 1, 160):
            q = V + (D - V) * f
            dot(q[0], q[1], (1.0, 0.15, 0.1))
    big = np.repeat(np.repeat(img, 2, 0), 2, 1)
    bt.np_image(big[::-1], "dbg_body_slices", path=os.path.join(DEBUG, name))


def eye_socket(verts, loop, n):
    """Ease the lateral head surface in round the eye (gaussian in the side view, strongest where the
    surface faces sideways) so the cheeks behind and below the eye stand out past it."""
    ey, ez = bs.half_to_bl(*bs.EYE_PX)
    ey = float(ey) - EYE_SOCKET_AHEAD_MM * bt.MM
    v = verts.reshape(n, loop, 3).copy()
    ring_max = np.abs(v[:, :, 0]).max(1, keepdims=True)
    lat = np.clip(np.abs(v[:, :, 0]) / np.maximum(ring_max, 1e-9), 0, 1) ** 3
    d2 = ((v[:, :, 1] - ey) ** 2 + (v[:, :, 2] - float(ez)) ** 2) / (EYE_SOCKET_R_MM * bt.MM) ** 2
    off = EYE_SOCKET_MM * bt.MM * np.exp(-d2) * lat
    v[:, :, 0] -= np.sign(v[:, :, 0]) * np.minimum(off, np.abs(v[:, :, 0]))
    return v.reshape(-1, 3)


def build():
    photo, mask = body_mask()
    contour = trace_contour(mask)
    dors, vent, real = outline_parts(contour)
    sl = slices(dors, vent)
    debug_plot(photo, mask, contour, sl)
    n = len(sl)
    t = (1 - np.cos(np.pi * np.arange(SEG + 1) / SEG)) / 2
    widths, nds, nvs = ring_values(RING_WIDTH), ring_values(RING_ND), ring_values(RING_NV)
    tmed = medial_positions(sl, real)
    rings = []
    for i in range(n):
        V, D = sl[i]
        P = V[None] + (D - V)[None] * t[:, None]
        w_mm = ring_halfwidths(t, tmed[i], widths[i], nds[i], nvs[i])
        w_mm[0] = w_mm[-1] = 0.0
        y, z = bs.half_to_bl(P[:, 0], P[:, 1])
        rings.append(np.stack([-w_mm * bt.MM, y, z], 1))

    loop = 2 * SEG
    verts, uv_u = [], []
    for r in rings:
        left = r[1:SEG][::-1].copy()
        left[:, 0] *= -1
        verts.append(np.vstack([r, left]))
        uv_u.append(np.concatenate([np.arange(SEG + 1) / SEG, np.arange(SEG - 1, 0, -1) / SEG]))
    verts = np.vstack(verts)
    verts = eye_socket(verts, loop, n)
    centres = np.array([(r[0] + r[SEG]) / 2 for r in rings])
    sv = bt.arclength(centres)
    vcoord = 0.004 + 0.992 * sv / sv[-1]

    faces, uvs = [], []
    for i in range(n - 1):
        for k in range(loop):
            a = i * loop + k
            b = i * loop + (k + 1) % loop
            c = (i + 1) * loop + (k + 1) % loop
            dd = (i + 1) * loop + k
            faces.append((a, b, c, dd))
            ua, ub = uv_u[i][k], uv_u[i][(k + 1) % loop]
            uvs += [(ua, vcoord[i]), (ub, vcoord[i]), (ub, vcoord[i + 1]), (ua, vcoord[i + 1])]

    cap_verts = []

    def cap(ring_idx, outward, dome_mm, flip):
        base = ring_idx * loop
        c = verts[base : base + loop].mean(0) + outward * dome_mm * bt.MM
        ci = len(verts) + len(cap_verts)
        cap_verts.append(c)
        vc = 0.0 if ring_idx == 0 else 1.0
        vr = vcoord[ring_idx]
        for k in range(loop):
            a, b = base + k, base + (k + 1) % loop
            ua, ub = uv_u[ring_idx][k], uv_u[ring_idx][(k + 1) % loop]
            if flip:
                faces.append((ci, b, a))
                uvs.extend([(0.5, vc), (ub, vr), (ua, vr)])
            else:
                faces.append((ci, a, b))
                uvs.extend([(0.5, vc), (ua, vr), (ub, vr)])

    fwd = centres[0] - centres[1]
    fwd /= np.linalg.norm(fwd)
    back = centres[-1] - centres[-2]
    back /= np.linalg.norm(back)
    cap(0, fwd, 0.4, True)
    cap(n - 1, back, 0.8, False)
    verts = np.vstack([verts, np.array(cap_verts)])

    ob = bt.mesh_object("SW_Body", verts, faces, uvs=np.array(uvs))
    np.savez(os.path.join(BUILD, "body_field.npz"), mask=mask, contour=contour, slices=sl, vcoord=vcoord, seg=SEG, rings=n)
    return ob


def run():
    ob = build()
    bt.assign(ob, bt.material_flat("SW_Body_Clay", (0.48, 0.40, 0.33), roughness=0.75))
    me = ob.data
    return "SW_Body: %d verts, %d faces, size (mm) %s" % (
        len(me.vertices), len(me.polygons), tuple(round(v * 1000, 1) for v in ob.dimensions)
    )
