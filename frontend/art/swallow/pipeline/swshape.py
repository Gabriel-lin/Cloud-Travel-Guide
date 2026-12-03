"""Shared shape constants: how the side reference photo maps onto the model, plus key landmarks.

The side profile is traced from Tisha Mukherjee's photo (sources/photos/side_post_mukherjee.jpg,
1920x1371): an adult perched upright on a post against a plain grey sky. Scale from the folded wing
(carpal to tip ~120 mm), the exposed culmen (~7.5 mm) and the eye (~4.2 mm) all agree on 0.112 mm/px.
The bill is level in the photo, so the model keeps the photo's posture (TILT_DEG = 0).
"""
import math

import numpy as np

SIDE_PHOTO = "side_post_mukherjee.jpg"
SIDE_SIZE = (1920, 1371)
PX_MM = 0.112  # mm per full-resolution pixel
REF_PX = (874.0, 890.0)  # where the feet grip, between the two feet on the photo
REF_BL = (0.0, 0.0)  # ... lands on the top of the wire at the origin (Y, Z), metres
TILT_DEG = 0.0


def px_to_bl(px, py):
    """Full-resolution photo pixel(s) -> Blender (Y, Z) in metres. Arrays allowed."""
    px = np.asarray(px, dtype=np.float64)
    py = np.asarray(py, dtype=np.float64)
    u = (px - REF_PX[0]) * PX_MM
    w = -(py - REF_PX[1]) * PX_MM
    a = math.radians(TILT_DEG)
    ur = u * math.cos(a) - w * math.sin(a)
    wr = u * math.sin(a) + w * math.cos(a)
    return REF_BL[0] + ur * 0.001, REF_BL[1] + wr * 0.001


def half_to_bl(x, y):
    """Half-resolution trace pixel(s) -> Blender (Y, Z)."""
    return px_to_bl(np.asarray(x) * 2.0, np.asarray(y) * 2.0)


# Landmarks measured on the side photo (half-resolution px).
EYE_PX = (314.3, 141.3)
EYE_VISIBLE_DIAM_MM = 4.2
EYEBALL_R_MM = 2.6
JAW_HINGE_PX = (300.0, 157.0)  # just behind the rictus, below the front of the eye
PERCH_R = 0.003  # perch twig's stem radius where the feet grip (m; ~6 mm, like the wires on the photos); top at z = 0, axis along X at (y=0, z=-PERCH_R)
