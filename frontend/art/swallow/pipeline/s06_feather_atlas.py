"""Step 6: feather texture atlas.

Real feathers are cut from the Featherbase scan of Wilfried Hansen's Red-rumped Swallow (Cecropis
daurica, coll. 289/1, CC BY 4.0, credit in sources/CREDITS.md): primaries H1-H9, secondaries A1-A9,
rectrices S1-S6, greater primary coverts and greater secondary coverts. It is the only openly
licensed hirundine scan; the barn swallow's feathers have the same shapes, so they are recoloured from
the scan's faded museum brown to barn swallow tones (luminance keeps every barb), the rectrices get the
white inner-web spots and the outer pair is rebuilt into a long, fine streamer.
Body contour feathers: the white 'C' cards are the scanned belly-side feathers of the same sheet (barbs,
frayed tip and downy base as on the real feather; whitened, tinted per card by vertex colour); the glossy
'CB' variants are generated.
Output: textures/feather_atlas.png (RGBA, straight alpha), _normal, _orm (roughness), _spec
(KHR_materials_specular tint + strength) + build/feather_atlas.json.
"""
import json
import math
import os
from collections import deque

import numpy as np

import swlib as bt
import feather_scan as ts

ATLAS = 2048
PAD = 6
SCAN = "hansen_8937_full_set.jpg"
PX_PER_MM = 300.0 / 25.4  # A4 sheet scanned at 300 dpi (H9 ~ 98 mm, S1 ~ 44 mm)
BUILD = bt.BUILD
BG_BOX = (1120, 1140, 1650, 1700)  # rows y0, y1, cols x0, x1 of bare card

# One box per flight feather (full-res scan px: x0, x1, y0, y1); `clear` boxes blank a touching neighbour.
FLIGHT = {
    "S1": (0, 110, 1790, 2368), "S2": (106, 234, 1765, 2368), "S3": (228, 352, 1722, 2368),
    "S4": (348, 472, 1648, 2368), "S5": (464, 592, 1568, 2368), "S6": (574, 704, 1440, 2370),
    "A9": (700, 816, 2010, 2378), "A8": (852, 1006, 1922, 2375), "A7": (986, 1130, 1838, 2372),
    "A6": (1128, 1268, 1815, 2372), "A5": (1266, 1418, 1820, 2372), "A4": (1404, 1588, 1784, 2370),
    "A3": (1594, 1768, 1767, 2366), "A2": (1760, 1925, 1760, 2378), "A1": (1922, 2062, 1742, 2380),
    "H1": (2078, 2207, 1672, 2376), "H2": (2229, 2360, 1600, 2376), "H3": (2388, 2524, 1550, 2378),
    "H4": (2530, 2688, 1452, 2380), "H5": (2686, 2840, 1384, 2378), "H6": (2858, 3010, 1304, 2378),
    "H7": (3018, 3174, 1236, 2380), "H8": (3172, 3322, 1185, 2382), "H9": (3318, 3455, 1218, 2382),
}
CLEAR = {}
TAIL_CLEAN = ("S1", "S2", "S3", "S4", "S5", "S6")
# (prefix, x0, x1, y0, y1, count) rows of loose feathers, split at the column-projection valleys
LOOSE = [
    ("HD", 2455, 3105, 858, 1195, 8),  # greater primary coverts ('Hd.'), below the 'Mtl.Ad.' label
    ("GC", 1700, 2600, 1228, 1535, 9),  # greater secondary coverts ('Gr.Ad.'), below 'Marg.Handreg.dors.'
]
CONTOUR_VARIANTS = 8

# Barn swallow tones (sRGB), luminance-mapped onto each scan feather: dark vane .. pale rachis.
TONES = {
    "flight": ((0.052, 0.052, 0.062), (0.60, 0.58, 0.56), 2.0),
    "tail": ((0.045, 0.047, 0.060), (0.56, 0.56, 0.56), 2.0),
    "covert": ((0.034, 0.040, 0.070), (0.17, 0.18, 0.22), 2.4),  # close to the back's navy (s05 UPPER)
}
# Specular tint (sRGB) / strength and roughness per feather kind (see s05_plumage.specular_nodes).
GLOSS = {
    "flight": ((0.44, 0.62, 0.82), 0.50, 0.44),
    "tail": ((0.40, 0.58, 0.90), 0.45, 0.46),
    "covert": ((0.50, 0.64, 0.98), 0.55, 0.42),
    "contour": ((1.0, 1.0, 1.0), 0.30, 0.70),
    "contour_blue": ((0.40, 0.56, 0.95), 0.42, 0.50),
}
# White spot on the inner web of S2-S6: centre as fraction of the feather from the base (S6: mm from
# the base, since its streamer is synthetic), length mm, share of the inner vane width.
SPOTS = {"S2": (0.63, 6.5, 0.62), "S3": (0.61, 7.0, 0.64), "S4": (0.58, 7.5, 0.66), "S5": (0.55, 8.0, 0.68), "S6": (31.0, 8.5, 0.70)}
STREAMER_MM = 90.0  # adult outer rectrix (H. r. gutturalis): broad base, then a fine streamer
STREAMER_KEEP = 0.56  # fraction of the scanned S6 (from the base) kept as is


def kind_of(name):
    if name[0] in "HA" and name[1:].isdigit():
        return "flight"
    if name[0] == "S" and name[1:].isdigit():
        return "tail"
    if name.startswith("CB"):
        return "contour_blue"
    if name.startswith("C"):
        return "contour"
    return "covert"


# ---------------------------------------------------------------- scan segmentation


def _split(proj, count, min_sep=40):
    """Cut positions (count-1) at the deepest valleys of a smoothed column projection."""
    if count <= 1:
        return []
    k = np.exp(-0.5 * (np.arange(-12, 13) / 4.0) ** 2)
    sm = np.convolve(proj, k / k.sum(), mode="same")
    minima = [i for i in range(2, len(sm) - 2) if sm[i] <= sm[i - 1] and sm[i] <= sm[i + 1]]
    minima.sort(key=lambda i: sm[i])
    cuts = []
    for i in minima:
        if all(abs(i - c) >= min_sep for c in cuts) and min_sep // 2 < i < len(sm) - min_sep // 2:
            cuts.append(i)
        if len(cuts) == count - 1:
            break
    return sorted(cuts)


def _largest(mask):
    h, w = mask.shape
    seen = np.zeros_like(mask)
    best = []
    for sy, sx in zip(*np.nonzero(mask[::5, ::5])):
        sy, sx = sy * 5, sx * 5
        if seen[sy, sx] or not mask[sy, sx]:
            continue
        comp, q = [], deque([(sy, sx)])
        seen[sy, sx] = True
        while q:
            y, x = q.popleft()
            comp.append((y, x))
            for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    q.append((ny, nx))
        if len(comp) > len(best):
            best = comp
    out = np.zeros_like(mask)
    if best:
        ys, xs = zip(*best)
        out[list(ys), list(xs)] = True
    return out


def _dilate(m, r):
    out = m.copy()
    for _ in range(r):
        out = out | np.roll(out, 1, 0) | np.roll(out, -1, 0) | np.roll(out, 1, 1) | np.roll(out, -1, 1)
    return out


def _erode(m, r):
    return ~_dilate(~m, r)


def _central_component(mask, band=0.25):
    """Connected component with the most pixels in the box's central column band: the feather the box
    was drawn around, not a neighbour's vane or a label line poking into it."""
    h, w = mask.shape
    lab = np.zeros(mask.shape, np.int32)
    centre = np.zeros(mask.shape, bool)
    centre[:, int(w * (0.5 - band)) : int(w * (0.5 + band)) + 1] = True
    best, best_score, k = 0, -1, 0
    for sy, sx in zip(*np.nonzero(mask)):
        if lab[sy, sx]:
            continue
        k += 1
        q = deque([(sy, sx)])
        lab[sy, sx] = k
        score = 0
        while q:
            y, x = q.popleft()
            score += centre[y, x]
            for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not lab[ny, nx]:
                    lab[ny, nx] = k
                    q.append((ny, nx))
        if score > best_score:
            best, best_score = k, score
    return lab == best


def _clean_vane(alpha, rach, base_frac=0.14, win=31, slack_px=2.0):
    """Clip stray barbs outside the (running-median) vane outline and fade the downy base to the bare
    shaft - on the bird that base sits under the tail coverts. alpha: top-down, tip at row 0."""
    h, w = alpha.shape
    rx = np.interp(np.arange(h), np.linspace(0.08, 0.92, 9) * (h - 1), np.asarray(rach) * (w - 1))
    left, right = np.zeros(h), np.zeros(h)
    for r in range(h):
        on = alpha[r] > 0.35
        c = int(np.clip(round(rx[r]), 0, w - 1))
        if not on.any():
            continue
        if not on[c]:
            idx = np.nonzero(on)[0]
            c = int(idx[np.argmin(np.abs(idx - c))])
        a_, b_ = c, c
        while a_ > 0 and on[a_ - 1]:
            a_ -= 1
        while b_ < w - 1 and on[b_ + 1]:
            b_ += 1
        left[r], right[r] = rx[r] - a_, b_ - rx[r]
    pad = win // 2
    lp, rp = np.pad(left, pad, mode="edge"), np.pad(right, pad, mode="edge")
    lim_l = np.array([np.median(lp[r : r + win]) for r in range(h)]) * 1.08 + slack_px
    lim_r = np.array([np.median(rp[r : r + win]) for r in range(h)]) * 1.08 + slack_px
    cols = np.arange(w)[None, :]
    dx = cols - rx[:, None]
    lim = np.where(dx < 0, lim_l[:, None], lim_r[:, None])
    keep = 1.0 - bt.smoothstep(0.0, 1.5, np.abs(dx) - lim)
    t = (np.arange(h) / max(h - 1, 1))[:, None]
    shaft = 1.0 - bt.smoothstep(1.5, 3.0, np.abs(dx))
    base = bt.smoothstep(1.0 - base_frac, 1.0 - base_frac + 0.06, t)
    return alpha * keep * (1.0 - base * (1.0 - shaft))


def _sprite(a, al, bg, x0, x1, y0, y1, clean_vane=False, central=False, erode=0):
    """Cut one feather: returns rgba (top-down), plus base/tip info.

    central: keep the component that fills the middle of the box (the feather it was drawn around)
    instead of the largest one; erode first breaks barb-tip contacts with neighbouring feathers."""
    crop = a[y0:y1, x0:x1]
    alpha = al[y0:y1, x0:x1].copy()
    # white mounting blob (wax) at the base: a wide run of bright, bluish-white pixels
    v = crop.max(-1)
    s = (crop.max(-1) - crop.min(-1)) / (v + 1e-6)
    tab = (v > 0.72) & (s < 0.18) & (crop[..., 2] > crop[..., 0] + 0.01)
    rows_tab = np.nonzero(tab.sum(1) > 18)[0]
    rows_tab = rows_tab[rows_tab > 0.55 * (y1 - y0)]  # other rows' blobs can sit higher in the box
    if len(rows_tab):
        alpha[rows_tab.min() - 2 :] = 0.0
    m = alpha > 0.5
    if erode:
        m = _erode(m, erode)
    core = _central_component(m) if central else _largest(m)
    alpha *= _dilate(core, 3 + erode)
    rows = np.nonzero((alpha > 0.5).sum(1) > 1)[0]
    cols = np.nonzero((alpha > 0.5).sum(0) > 1)[0]
    if len(rows) == 0:
        return None
    r0, r1 = max(rows.min() - 3, 0), min(rows.max() + 3, alpha.shape[0])
    c0, c1 = max(cols.min() - 3, 0), min(cols.max() + 3, alpha.shape[1])
    crop, alpha = crop[r0:r1, c0:c1], alpha[r0:r1, c0:c1]
    # remove grey card fringe from semi-transparent edge pixels
    aa = np.clip(alpha, 0.2, 1.0)[..., None]
    col = np.clip((crop - (1 - aa) * bg[None, None, :]) / aa, 0, 1)
    rgba = np.concatenate([col, alpha[..., None]], -1)
    # rachis line: brightest pixels of the middle third of each row
    rach = []
    for yy in np.linspace(0.08, 0.92, 9):
        r = int(yy * (rgba.shape[0] - 1))
        row_a = alpha[r] > 0.5
        idx = np.nonzero(row_a)[0]
        if len(idx) < 3:
            rach.append(0.5)
            continue
        lo, hi = idx.min(), idx.max()
        mid = slice(lo + (hi - lo) // 4, hi - (hi - lo) // 4 + 1)
        lum = crop[r, mid].mean(-1)
        rach.append((mid.start + int(np.argmax(lum))) / max(rgba.shape[1] - 1, 1))
    left = (alpha[:, : int(np.median(rach) * alpha.shape[1])] > 0.5).sum()
    right = (alpha[:, int(np.median(rach) * alpha.shape[1]) :] > 0.5).sum()
    if clean_vane:
        rgba[..., 3] = _clean_vane(alpha, rach)
    return dict(rgba=rgba, rachis=rach, narrow="L" if left < right else "R",
                h_mm=rgba.shape[0] / PX_PER_MM, w_mm=rgba.shape[1] / PX_PER_MM)


def _scan(cache):
    if "a" not in cache:
        a = ts.load_scan(SCAN)
        bg = ts.bg_color(a, *BG_BOX)
        cache.update(a=a, bg=bg, al=ts.feather_alpha(a, bg))
    return cache["a"], cache["al"], cache["bg"]


def _flight_feathers(cache):
    a, al, bg = _scan(cache)
    out = {}
    for name, (x0, x1, y0, y1) in FLIGHT.items():
        al_f = al
        if name in CLEAR:
            al_f = al.copy()
            for cx0, cx1, cy0, cy1 in CLEAR[name]:
                al_f[cy0:cy1, cx0:cx1] = 0.0
        sp = _sprite(a, al_f, bg, x0, x1, y0, y1, clean_vane=name in TAIL_CLEAN, central=True, erode=2)
        if sp:
            out[name] = sp
    return out


def _loose_feathers(cache):
    a, al, bg = _scan(cache)
    out = {}
    for prefix, x0, x1, y0, y1, cnt in LOOSE:
        proj = (al[y0:y1, x0:x1] > 0.5).sum(0).astype(float)
        cuts = [x0] + [x0 + c for c in _split(proj, cnt, min_sep=30)] + [x1]
        for i, (cx0, cx1) in enumerate(zip(cuts[:-1], cuts[1:])):
            sp = _sprite(a, al, bg, cx0, cx1, y0, y1, central=True, erode=2)
            if sp:
                out["%s%d" % (prefix, i + 1)] = sp
    return out


# ---------------------------------------------------------------- barn swallow look


def _lum(rgb):
    return rgb @ np.array([0.30, 0.59, 0.11])


def recolor(sp, kind):
    """Map the scan's luminance onto barn swallow tones; keeps barbs, rachis and wear, drops the hue."""
    dark, light, gamma = TONES[kind]
    rgba = sp["rgba"]
    L = _lum(rgba[..., :3])
    on = rgba[..., 3] > 0.5
    lo, hi = np.percentile(L[on], 3), np.percentile(L[on], 99.5)
    t = np.clip((L - lo) / max(hi - lo, 1e-6), 0, 1) ** gamma
    sp["t"] = t
    rgba[..., :3] = np.asarray(dark)[None, None, :] + (np.asarray(light) - np.asarray(dark))[None, None, :] * t[..., None]
    return sp


def _rachis_x(sp):
    h, w = sp["rgba"].shape[:2]
    return np.interp(np.arange(h), np.linspace(0.08, 0.92, 9) * (h - 1), np.asarray(sp["rachis"]) * (w - 1))


def add_spot(sp, centre, length_mm, share):
    """White oval spot on the broad inner web, close to the shaft (rows: tip at 0, base at h-1)."""
    rgba = sp["rgba"]
    h, w = rgba.shape[:2]
    rx = _rachis_x(sp)
    c_mm = centre if centre > 1.0 else centre * sp["h_mm"]
    row_c = (h - 1) - c_mm * PX_PER_MM
    inner = 1.0 if sp["narrow"] == "L" else -1.0  # broad vane = inner web
    r = int(np.clip(round(row_c), 0, h - 1))
    on = np.nonzero(rgba[r, :, 3] > 0.5)[0]
    vane = (on.max() - rx[r]) if inner > 0 else (rx[r] - on.min())
    half_w = 0.5 * share * vane
    cx = rx[r] + inner * (0.10 * vane + half_w)
    half_l = 0.5 * length_mm * PX_PER_MM
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    wobble = 1.0 + 0.06 * np.sin(yy * 0.31) + 0.04 * np.sin(yy * 0.77 + 1.3)
    d = np.sqrt(((xx - cx) / (half_w * wobble)) ** 2 + ((yy - row_c) / half_l) ** 2)
    m = (1 - bt.smoothstep(0.86, 1.0, d)) * (rgba[..., 3] > 0.3)
    white = np.array([0.93, 0.93, 0.91])
    rgba[..., :3] = rgba[..., :3] * (1 - m[..., None]) + white * (0.92 + 0.08 * sp["t"][..., None]) * m[..., None]
    sp["spot"] = m
    return sp


def make_streamer(sp, total_mm=STREAMER_MM, keep=STREAMER_KEEP):
    """Keep the broad basal part of the scanned outer rectrix and redraw the distal part longer and
    narrower, tapering to a hair-fine tip: the barn swallow's tail streamer."""
    rgba = sp["rgba"]
    h, w = rgba.shape[:2]
    rx = _rachis_x(sp)
    base_rows = int(round(keep * h))
    dist_src = h - base_rows  # source rows of the distal part (rows 0 .. dist_src-1, tip first)
    total_px = int(round(total_mm * PX_PER_MM))
    dist_dst = total_px - base_rows
    out = np.zeros((total_px, w, 4), np.float32)
    out[dist_dst:] = rgba[dist_src:]
    t_out = np.zeros((total_px, w))
    t_out[dist_dst:] = sp["t"][dist_src:]
    cols = np.arange(w, dtype=float)
    for r in range(dist_dst):
        f = 1.0 - r / max(dist_dst - 1, 1)  # 0 at the junction, 1 at the tip
        src_r = (r / max(dist_dst - 1, 1)) * (dist_src - 1)
        k = 1.0 - 0.80 * bt.smoothstep(0.0, 0.55, f) - 0.08 * bt.smoothstep(0.7, 1.0, f)
        r0 = int(np.floor(src_r))
        r1 = min(r0 + 1, h - 1)
        fr = src_r - r0
        c = rx[r0] * (1 - fr) + rx[r1] * fr
        src_c = np.clip(c + (cols - c) / k, 0, w - 1)
        c0 = np.floor(src_c).astype(int)
        c1 = np.minimum(c0 + 1, w - 1)
        fc = (src_c - c0)[:, None]
        row = (rgba[r0, c0] * (1 - fc) + rgba[r0, c1] * fc) * (1 - fr) + (rgba[r1, c0] * (1 - fc) + rgba[r1, c1] * fc) * fr
        outside = np.abs(cols - c) / k > w
        row[outside, 3] = 0.0
        out[r] = row
        tr = (sp["t"][r0, c0] * (1 - fc[:, 0]) + sp["t"][r0, c1] * fc[:, 0])
        t_out[r] = tr
    rach_new = []
    for yy in np.linspace(0.08, 0.92, 9):
        r = int(yy * (total_px - 1))
        if r >= dist_dst:
            rach_new.append(float(rx[r - dist_dst + dist_src]) / max(w - 1, 1))
        else:
            src_r = (r / max(dist_dst - 1, 1)) * (dist_src - 1)
            rach_new.append(float(np.interp(src_r, np.arange(h), rx)) / max(w - 1, 1))
    sp.update(rgba=out, t=t_out, rachis=rach_new, h_mm=total_px / PX_PER_MM)
    return sp


# ---------------------------------------------------------------- generated contour feathers


def _contour_sprite(seed, w=112, h=144):
    """White body contour feather (tip at the top), built barb by barb.

    Barbs leave the rachis at ~40 deg towards the tip and end at individually varying lengths, so the
    outline is made of barb tips; a few barb clumps split apart; the proximal third is downy and
    fades out so cards blend into the plumage underneath.
    """
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    v = 1.0 - yy / (h - 1)  # 1 at the tip, 0 at the base
    u = (xx / (w - 1)) * 2 - 1
    lean = 0.08 * (rng.random() - 0.5)
    uu = u - lean * v * v  # slightly curved rachis
    au = np.abs(uu)
    side = np.sign(uu)
    vane = 0.78 + 0.14 * rng.random()
    asym = 1.0 + 0.10 * (rng.random() - 0.5) * side
    tip_v = 0.96
    # vane outline before barb raggedness: broad, with a rounded tip
    outline = vane * asym * np.where(
        v > 0.55, np.sqrt(np.clip(1 - ((v - 0.55) / (tip_v - 0.55)) ** 2, 0, 1)), 1.0 - 0.45 * (np.clip(0.55 - v, 0, None) / 0.55) ** 1.6
    )
    ang = math.radians(38 + 8 * rng.random())
    spacing = 2.2 + 0.6 * rng.random()  # px between barbs along the rachis
    barb_pos = (v * (h - 1) - au * (w / 2) / math.tan(ang)) / spacing  # barb index along the rachis
    bi = np.floor(barb_pos)
    frac = barb_pos - bi
    hsh = np.sin(bi * 12.9898 + side * 78.233 + seed) * 43758.5453
    rnd = hsh - np.floor(hsh)
    clump = np.sin(bi * 0.55 + rng.random() * 6) > 0.86  # barbs that separate into a notch
    reach = outline * (0.86 + 0.22 * rnd) - 0.12 * clump
    inside = au < reach
    barb_line = 0.5 + 0.5 * np.cos(2 * np.pi * frac)
    fringe = bt.smoothstep(0.0, 0.10, reach - au)  # 0 at the barb tips
    alpha = np.where(inside, 0.55 + 0.45 * np.maximum(fringe, barb_line), 0.0)
    down = 1 - bt.smoothstep(0.08, 0.40, v)  # downy base: fluffy, fading
    fluff = 0.5 + 0.5 * np.sin(barb_pos * 2.7 + au * 9.0)
    alpha = alpha * (1 - down * (0.75 + 0.25 * fluff))
    alpha *= bt.smoothstep(0.02, 0.10, v)
    rach = 1 - bt.smoothstep(0.010, 0.035, au)
    # nearly uniform brightness: on a live bird single body feathers barely read, only their edges do
    lum = 0.95 + 0.035 * v + 0.012 * (barb_line - 0.5) - 0.03 * down + 0.01 * rach
    lum *= 0.985 + 0.015 * fringe
    rgba = np.stack([lum, lum, lum, np.clip(alpha, 0, 1)], -1)
    return dict(rgba=rgba, rachis=[0.5] * 9, narrow="L", h_mm=0.0, w_mm=0.0, t=np.zeros((h, w)))


def _scan_contour_sprite(i, h_out=150, keep=0.88):
    """White body contour feather from the scan (tip at the top): luminance keeps the barbs, the bottom of
    the box (mounting wax) is cut off and the downy base fades so the card melts into the plumage."""
    crops = ts.body_feather_crops("pale")
    rgb, al = crops[i % len(crops)]
    h = int(keep * rgb.shape[0])
    rgb, al = rgb[:h], al[:h].copy()
    if i >= len(crops):
        rgb, al = rgb[:, ::-1], al[:, ::-1]
    cols = np.nonzero((al > 0.5).sum(0) > 2)[0]
    c0, c1 = max(cols.min() - 3, 0), min(cols.max() + 4, al.shape[1])
    rgb, al = rgb[:, c0:c1], al[:, c0:c1]
    L = _lum(rgb)
    on = al > 0.5
    lo, hi = np.percentile(L[on], 3), np.percentile(L[on], 99.5)
    t = np.clip((L - lo) / max(hi - lo, 1e-6), 0, 1)
    v = 1.0 - np.arange(h) / (h - 1)  # 1 at the tip
    down = (1 - bt.smoothstep(0.10, 0.42, v))[:, None]
    lum = (0.89 + 0.11 * t) * (1 - 0.04 * down)
    alpha = al * (1 - 0.55 * down) * bt.smoothstep(0.0, 0.06, v)[:, None]
    rgba = np.stack([lum, lum, lum, np.clip(alpha, 0, 1)], -1)
    w_out = max(int(round(rgba.shape[1] * h_out / h)), 8)
    rgba = _resize(rgba, h_out, w_out)
    return dict(rgba=rgba, rachis=[0.5] * 9, narrow="L", h_mm=0.0, w_mm=0.0, t=np.zeros((h_out, w_out)))


def atlas_normals(atlas_bottom_up, strength=2.2):
    """Tangent-space normal map from feather luminance (rachis and barbs read as relief)."""
    rgb, a = atlas_bottom_up[..., :3], atlas_bottom_up[..., 3]
    hgt = (rgb @ np.array([0.30, 0.59, 0.11])) * (a > 0.05)
    for _ in range(1):
        hgt = (hgt + np.roll(hgt, 1, 0) + np.roll(hgt, -1, 0) + np.roll(hgt, 1, 1) + np.roll(hgt, -1, 1)) / 5.0
    gy, gx = np.gradient(hgt)
    n = np.stack([-gx * strength * 8, -gy * strength * 8, np.ones_like(gx)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    return n * 0.5 + 0.5


# ---------------------------------------------------------------- packing


def pack(sprites):
    """Shelf packing at native scan scale (falls back to a uniform downscale if it overflows)."""
    order = sorted(sprites.items(), key=lambda kv: (-kv[1]["rgba"].shape[0], kv[0]))
    for scale in (1.0, 0.9, 0.8, 0.75, 0.7, 0.65, 0.6):
        x = y = shelf = 0
        rects = {}
        ok = True
        for name, sp in order:
            h, w = (int(math.ceil(d * scale)) for d in sp["rgba"].shape[:2])
            if x + w + PAD > ATLAS:
                x, y, shelf = 0, y + shelf + PAD, 0
            if y + h + PAD > ATLAS:
                ok = False
                break
            rects[name] = (x, y, w, h)
            x += w + PAD
            shelf = max(shelf, h)
        if ok:
            return rects, scale
    raise RuntimeError("feathers do not fit the atlas")


def _resize(img, h, w):
    ys = np.linspace(0, img.shape[0] - 1, h)
    xs = np.linspace(0, img.shape[1] - 1, w)
    y0 = np.floor(ys).astype(int)
    x0 = np.floor(xs).astype(int)
    y1 = np.minimum(y0 + 1, img.shape[0] - 1)
    x1 = np.minimum(x0 + 1, img.shape[1] - 1)
    fy = (ys - y0)[:, None, None]
    fx = (xs - x0)[None, :, None]
    return (img[y0][:, x0] * (1 - fy) * (1 - fx) + img[y1][:, x0] * fy * (1 - fx) + img[y0][:, x1] * (1 - fy) * fx + img[y1][:, x1] * fy * fx)


def gloss_maps(sp, kind):
    """Per-sprite specular (RGB tint + A strength) and roughness; pale rachis / spots less glossy."""
    tint, strength, rough = GLOSS[kind]
    h, w = sp["rgba"].shape[:2]
    t = sp.get("t", np.zeros((h, w)))
    pale = np.clip(t, 0, 1)
    if "spot" in sp:
        pale = np.maximum(pale, sp["spot"])
    spec = np.empty((h, w, 4), np.float32)
    spec[..., :3] = np.asarray(tint)[None, None, :] * (1 - pale[..., None]) + pale[..., None]
    spec[..., 3] = strength * (1 - 0.6 * pale)
    rgh = rough + (0.72 - rough) * pale
    return spec, rgh


def build():
    cache = {}
    sprites = {}
    sprites.update(_flight_feathers(cache))
    sprites.update(_loose_feathers(cache))
    for name, sp in sprites.items():
        recolor(sp, kind_of(name))
    make_streamer(sprites["S6"])
    for name, (c, ln, share) in SPOTS.items():
        add_spot(sprites[name], c, ln, share)
    for i in range(CONTOUR_VARIANTS):
        sprites["C%d" % i] = _scan_contour_sprite(i)
    for i in range(4):
        sprites["CB%d" % i] = _contour_sprite(200 + i)
    rects, scale = pack(sprites)
    atlas = np.zeros((ATLAS, ATLAS, 4), np.float32)
    spec = np.zeros((ATLAS, ATLAS, 4), np.float32)
    spec[..., :3] = 1.0
    rough = np.full((ATLAS, ATLAS), 0.7, np.float32)
    meta = {"atlas": ATLAS, "scale": scale, "px_per_mm": PX_PER_MM * scale, "feathers": {}}
    for name, (x, y, w, h) in sorted(rects.items()):
        sp = sprites[name]
        img = _resize(sp["rgba"], h, w)
        # premultiply-free bleed: copy edge colours outwards so mip levels don't darken edges
        a = img[..., 3:4]
        col = img[..., :3]
        mean_col = (col * a).sum((0, 1)) / max(a.sum(), 1e-6)
        img[..., :3] = np.where(a > 0.02, col, mean_col)
        atlas[y : y + h, x : x + w] = img
        s_map, r_map = gloss_maps(sp, kind_of(name))
        spec[y : y + h, x : x + w] = _resize(s_map, h, w)
        rough[y : y + h, x : x + w] = _resize(r_map[..., None], h, w)[..., 0]
        u0, u1 = x / ATLAS, (x + w) / ATLAS
        v_top, v_bot = 1 - y / ATLAS, 1 - (y + h) / ATLAS  # Blender UV (v up); sprite tip at top
        meta["feathers"][name] = {
            "uv": [u0, v_bot, u1, v_top],
            "h_mm": sp["h_mm"], "w_mm": sp["w_mm"],
            "rachis": sp["rachis"], "narrow": sp["narrow"],
        }
    # Blender images are bottom-up
    img = bt.np_image(atlas[::-1], "SW_Feather_Atlas", path=os.path.join(bt.TEX, "feather_atlas.png"))
    nrm = atlas_normals(atlas[::-1])
    bt.np_image(nrm, "SW_Feather_Atlas_Normal", path=os.path.join(bt.TEX, "feather_atlas_normal.png"), colorspace="Non-Color")
    # gloss only varies per feather and along the shaft: half resolution is plenty (and a quarter the bytes)
    orm = np.stack([np.ones_like(rough), rough, np.zeros_like(rough)], -1)
    half = lambda a: a.reshape(ATLAS // 2, 2, ATLAS // 2, 2, a.shape[-1]).mean((1, 3))  # noqa: E731
    bt.np_image(half(orm)[::-1], "SW_Feather_Atlas_ORM", path=os.path.join(bt.TEX, "feather_atlas_orm.png"), colorspace="Non-Color")
    bt.np_image(half(spec)[::-1], "SW_Feather_Atlas_Spec", path=os.path.join(bt.TEX, "feather_atlas_spec.png"))
    preview = np.concatenate([atlas[::2, ::2, :3] * atlas[::2, ::2, 3:4] + 0.35 * (1 - atlas[::2, ::2, 3:4])], axis=1)
    bt.np_image(preview[::-1], "dbg_feather_atlas", path=os.path.join(bt.DEBUG, "feather_atlas_preview.png"))
    with open(os.path.join(BUILD, "feather_atlas.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return img, meta


def run():
    img, meta = build()
    names = sorted(meta["feathers"])
    lens = " ".join("%s=%.0f" % (n, meta["feathers"][n]["h_mm"]) for n in names if n[0] in "SAH" and n[1:].isdigit())
    return "atlas %dpx scale %.2f: %d feathers (%s)" % (ATLAS, meta["scale"], len(names), lens)
