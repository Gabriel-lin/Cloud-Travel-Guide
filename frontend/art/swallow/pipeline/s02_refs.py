"""Step 2: reference boards.

- SW_Ref_Side: the traced side photo at true scale in the model's YZ plane (only visible in side ortho views).
- SW_Ref_Front: front photo in the XZ plane (only visible in front/back ortho views).
- SW_Gallery_*: every reference photo and the feather scan on a wall behind the bird.
"""
import math
import os

import bpy
from mathutils import Euler, Matrix, Vector

import swlib as bt
import swshape as bs

GALLERY = [
    "side_post_mukherjee.jpg",
    "side_ground_keats.jpg",
    "head_ground_keats.jpg",
    "gape_gutturalis_alpsdake.jpg",
    "singing_sharp.jpg",
    "singing_osaka_laitche.jpg",
    "front_wire_shah.jpg",
    "front_wire_mukherjee.jpg",
    "tail_spots_varghese.jpg",
    "flight_glide_eichler.jpg",
    "flight_side_kasambe.jpg",
    "flight_takeoff_keats.jpg",
    "flight_skim_aljanee.jpg",
    "mud_puddle_gemmell.jpg",
    "mud_bill_supradai.jpg",
]
SCANS = ["hansen_8937_full_set.jpg"]


def _board(name, path, matrix, size, axis_only=False, alpha=1.0, depth="DEFAULT"):
    bt.remove_object(name)
    img = bt.load_image(path)
    ob = bpy.data.objects.new(name, None)
    ob.empty_display_type = "IMAGE"
    ob.data = img
    ob.empty_display_size = size
    ob.empty_image_offset = (-0.5, -0.5)
    ob.empty_image_depth = depth
    ob.empty_image_side = "DOUBLE_SIDED"
    ob.show_empty_image_orthographic = True
    ob.show_empty_image_perspective = not axis_only
    ob.show_empty_image_only_axis_aligned = axis_only
    ob.use_empty_image_alpha = alpha < 1.0
    ob.color = (1, 1, 1, alpha)
    ob.matrix_world = matrix
    ob.hide_select = True
    bt.link(ob, bt.COLL_REFS)
    return ob


def _side_board():
    w, h = bs.SIDE_SIZE
    cy, cz = bs.px_to_bl(w / 2.0, h / 2.0)
    a = math.radians(bs.TILT_DEG)
    base = Euler((math.radians(90), 0, math.radians(90)), "XYZ").to_matrix().to_4x4()
    rot = Matrix.Rotation(a, 4, "X") @ base
    m = Matrix.Translation((-0.045, cy, cz)) @ rot
    return _board("SW_Ref_Side", os.path.join(bt.PHOTOS, bs.SIDE_PHOTO), m, w * bs.PX_MM * 0.001, axis_only=True, alpha=0.85, depth="BACK")


def _front_board():
    # Shah's wire shot: head ~102 px wide at 1280 px for a ~17 mm head -> ~0.167 mm/px; eyes at (542, 342) px.
    path = os.path.join(bt.PHOTOS, "front_wire_shah.jpg")
    img = bt.load_image(path)
    w, h = img.size
    mm = 0.167
    eye_z = float(bs.half_to_bl(*bs.EYE_PX)[1])
    cx = (w / 2.0 - 542.0) * mm * 0.001
    cz = eye_z - (h / 2.0 - 342.0) * mm * 0.001
    m = Matrix.Translation((cx, 0.06, cz)) @ Euler((math.radians(90), 0, 0), "XYZ").to_matrix().to_4x4()
    return _board("SW_Ref_Front", path, m, w * mm * 0.001, axis_only=True, alpha=0.85, depth="BACK")


def _gallery():
    items = [(os.path.join(bt.PHOTOS, f), f) for f in GALLERY] + [(os.path.join(bt.FEATHER_SCANS, f), f) for f in SCANS]
    view_dir = Vector((0.57, 0.82, 0.0)).normalized()
    centre = Vector((0.0, 0.0, 0.07)) + view_dir * 0.36
    right = Vector((view_dir.y, -view_dir.x, 0.0)).normalized()
    up = Vector((0, 0, 1))
    cols, size, gap = 6, 0.088, 0.008
    rows = (len(items) + cols - 1) // cols
    face = view_dir.to_track_quat("Z", "Y").to_matrix().to_4x4()
    for i, (path, fname) in enumerate(items):
        r, c = divmod(i, cols)
        off = right * ((c - (cols - 1) / 2.0) * (size + gap)) + up * (((rows - 1) / 2.0 - r) * (size * 0.72 + gap))
        m = Matrix.Translation(centre + off) @ face @ Matrix.Rotation(math.pi, 4, "Y")
        _board("SW_Gallery_%02d" % i, path, m, size)


def run():
    bt.clear_collection(bt.COLL_REFS)
    _side_board()
    _front_board()
    _gallery()
    bt.frame_view((0.0, 0.05, 0.075), 0.66, elev_deg=6, azim_deg=-30, lens=50, shading="MATERIAL")
    return "reference boards placed"
