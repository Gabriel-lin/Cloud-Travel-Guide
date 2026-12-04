"""Segment feathers on the Featherbase scans (grey card background); used by s06_feather_atlas."""
import os

import numpy as np

import swlib as bt


def load_scan(name):
    img = bt.load_image(os.path.join(bt.FEATHER_SCANS, name))
    return bt.image_np(img)[::-1, :, :3].astype(np.float64)  # top-down


def bg_color(a, y0, y1, x0, x1):
    c = a[y0:y1, x0:x1].reshape(-1, 3)
    return np.median(c, axis=0)


def blur(a, passes=2):
    for _ in range(passes):
        a = (a + np.roll(a, 1, 0) + np.roll(a, -1, 0)) / 3.0
        a = (a + np.roll(a, 1, 1) + np.roll(a, -1, 1)) / 3.0
    return a


def feather_alpha(a, bg, lo=0.10, hi=0.18, passes=2):
    """Soft alpha from distance to the card colour (plus a saturation boost for rufous feathers)."""
    a = blur(a, passes)
    d = np.linalg.norm(a - bg[None, None, :], axis=-1)
    mx, mn = a.max(-1), a.min(-1)
    sat = (mx - mn) / (mx + 1e-6)
    bg_sat = (bg.max() - bg.min()) / (bg.max() + 1e-6)
    d = d + 0.6 * np.clip(sat - bg_sat - 0.04, 0, None)
    return bt.smoothstep(lo, hi, d)


def column_runs(alpha, y0, y1, x0, x1, thr=0.5, min_gap=4, min_width=12):
    """Feather column ranges in a strip by projecting the alpha mask onto x."""
    proj = (alpha[y0:y1, x0:x1] > thr).sum(0)
    on = proj > max(3, 0.02 * (y1 - y0))
    runs = []
    start = None
    gap = 0
    for i, v in enumerate(on):
        if v:
            if start is None:
                start = i
            gap = 0
            end = i
        elif start is not None:
            gap += 1
            if gap >= min_gap:
                if end - start + 1 >= min_width:
                    runs.append((x0 + start, x0 + end + 1))
                start = None
    if start is not None and end - start + 1 >= min_width:
        runs.append((x0 + start, x0 + end + 1))
    return runs


# ---------------------------------------------------------------- body contour feathers (s05 / s07)

# Body feathers on Hansen's Red-rumped Swallow sheet (full-res px: x0, x1, y0, y1), mounted tip up with the
# downy base at the bottom. Pale: "Bauchseite" (side of the belly); dark: "Vorderruecken" (mantle).
BODY_SCAN = "hansen_8937_full_set.jpg"
BODY_BOXES = {
    "pale": [(1890, 2000, 385, 625), (2005, 2140, 355, 632), (2145, 2250, 395, 632), (2255, 2352, 400, 632)],
    "dark": [(1205, 1305, 395, 660), (1655, 1760, 400, 660), (1765, 1880, 400, 660)],
}


def _lum(rgb):
    return rgb @ np.array([0.2126, 0.7152, 0.0722])


def body_feather_crops(kind, downy=False):
    """(rgb, alpha) per scanned body feather of `kind`, top-down, tip at row 0. downy: the alpha also takes
    the feather's dark downy base (darker than the card) on a pale feather."""
    a = load_scan(BODY_SCAN)
    if a.max() > 1.5:
        a = a / 255.0
    out = []
    for x0, x1, y0, y1 in BODY_BOXES[kind]:
        rgb = a[y0:y1, x0:x1]
        ring = np.concatenate([a[y0:y1, x0 - 24 : x0], a[y0:y1, x1 : x1 + 24]], 1)
        bg = np.median(ring.reshape(-1, 3), axis=0)
        L, Lbg = _lum(blur(rgb, 1)), float(_lum(bg))
        sat = (rgb.max(-1) - rgb.min(-1)) / (rgb.max(-1) + 1e-6)
        d = (L - Lbg) if kind == "pale" else (Lbg - L)
        d = d + 0.5 * np.clip(sat - 0.12, 0, None)  # rufous / buff tips
        if downy:
            L2 = _lum(blur(rgb, 2))
            out.append((rgb, np.maximum(bt.smoothstep(0.02, 0.09, d), bt.smoothstep(0.04, 0.11, Lbg - L2))))
        else:
            out.append((rgb, bt.smoothstep(0.02, 0.09, d)))
    return out


def body_stamps(kind, rows=128, cols=64, vane=(0.04, 0.80), span=1.25):
    """Barb detail of the scanned body feathers resampled into the plumage lattice's feather frame:
    row 0 = root .. last row = tip over the vane part of the feather (`vane`: fractions of its height from
    the tip), columns across b = -span .. span (b = +-1 is the half width). Returns (detail, alpha), each
    (n, rows, cols): detail is the zero-mean, unit-scaled luminance relief of the barbs (0 off the feather),
    alpha the feather's own frayed coverage."""
    D, A = [], []
    for rgb, al in body_feather_crops(kind):
        h, w = al.shape
        L = _lum(rgb)
        hp = L - blur(L[..., None], 4)[..., 0]
        hp = hp / (np.std(hp[al > 0.5]) + 1e-6)
        ys = h * (vane[0] + (vane[1] - vane[0]) * (1 - np.linspace(0, 1, rows)))  # root .. tip
        xc = (al * np.arange(w)[None, :]).sum() / max(al.sum(), 1e-6)
        half = 0.5 * np.percentile((al > 0.5).sum(1), 85)
        xs = xc + np.linspace(-span, span, cols) * half
        yi = np.clip(np.round(ys).astype(int), 0, h - 1)[:, None]
        xi = np.clip(np.round(xs).astype(int), 0, w - 1)[None, :]
        a_s = al[yi, xi]
        D.append(np.clip(hp[yi, xi], -2.5, 2.5) * a_s)
        A.append(a_s)
    return np.array(D, np.float32), np.array(A, np.float32)
