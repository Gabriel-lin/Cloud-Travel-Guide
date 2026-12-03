"""Step 10: export frontend/public/models/swallow.glb (bird + its perch twig) and report what it contains."""
import json
import os
import struct

import bpy
import numpy as np

import swlib as bt
import s08_rig as sr

BIRD = [
    "SW_Body", "SW_Bill_Upper", "SW_Bill_Lower", "SW_Eye_L", "SW_Eye_R", "SW_Leg_L", "SW_Leg_R",
    "SW_Wing_L", "SW_Wing_R", "SW_Tail", "SW_Contour", "SW_Scapulars", "SW_Trousers", "SW_Down", "SW_Mud",
]
COPYRIGHT = (
    "Barn swallow model. Feather textures derived from the scientific feather collection of Wilfried Hansen "
    "(Cecropis daurica, coll. 289/1, (c) Patrick Donini), Feather Research Group (est. 1972), featherbase.info, CC BY 4.0."
)
PREVIEW_TRACK = "Sing"
# Blender preview of Fly + Sing (no extra clip): Fly leaves these bones unkeyed (s09 SONG_BONES), so Sing's
# bill and throat show through it. When neither Sing nor CollectMud is evaluated, nothing keys them, and these
# constraints (added after the export, influence driven by the track mutes) hold them at rest instead of
# leaving the last sung pose on the bill.
SONG_BONES = ("bill_upper", "jaw", "throat")
BILL_REST = "SW_BillRest"


def _islands(me):
    """Connected face sets (one per feather card) via shared vertices."""
    parent = list(range(len(me.vertices)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for e in me.edges:
        a, b = find(e.vertices[0]), find(e.vertices[1])
        if a != b:
            parent[a] = b
    groups = {}
    for poly in me.polygons:
        groups.setdefault(find(poly.vertices[0]), []).append(poly.index)
    return list(groups.values())


PERCH = "SW_Perch"  # the twig under the feet (s01): exported with the bird as a static, unskinned prop
PERCH_RES = 2048
PERCH_MAT = "SW_Perch_Baked"
PERCH_IMG = {"color": os.path.join(bt.BUILD, "perch_color.png"), "normal": os.path.join(bt.BUILD, "perch_normal.png")}
PERCH_CHUNK = 0.04  # m: the long tubes are cut into UV islands of at most this size so they pack densely


def _perch_bake_uv(ob):
    """'bake' UV for the twig, at true scale in one square atlas: each tube's own unwrap (u round, v along) is
    cut into ~4 cm pieces (by face centre) so the long stem packs densely; the end caps (triangle fans, no UV
    area in the tube unwrap) get a planar projection of their own; pieces are shelf-packed with padding."""
    me = ob.data
    src = me.uv_layers[0]
    dst = me.uv_layers.get("bake") or me.uv_layers.new(name="bake")
    isl = {}
    for k, faces in enumerate(_islands(me)):
        for fi in faces:
            isl[fi] = k
    co = np.array([v.co[:] for v in me.vertices])
    groups = {}
    for poly in me.polygons:
        c = poly.center
        cell = tuple(int(np.floor(x / PERCH_CHUNK)) for x in c)
        groups.setdefault((isl[poly.index], cell, len(poly.vertices) == 3), []).append(poly)
    pieces = []
    for (_i, _c, cap), polys in groups.items():
        loops = [li for p in polys for li in p.loop_indices]
        vidx = np.array([me.loops[li].vertex_index for li in loops])
        if cap:
            n = np.array(polys[0].normal[:])
            a = np.cross(n, [0.0, 0.0, 1.0] if abs(n[2]) < 0.9 else [1.0, 0.0, 0.0])
            a /= np.linalg.norm(a)
            bb = np.cross(n, a)
            q = np.stack([co[vidx] @ a, co[vidx] @ bb], 1)
        else:
            q = np.array([src.data[li].uv[:] for li in loops], float)
            a3 = sum(p.area for p in polys)
            auv = 0.0
            for p in polys:
                t = np.array([src.data[li].uv[:] for li in p.loop_indices])
                x, y = t[:, 0], t[:, 1]
                auv += 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
            q = q * np.sqrt(a3 / max(auv, 1e-12))
        q -= q.min(0)
        pieces.append((loops, q, q.max(0) + 1e-6))
    total = sum(w * h for _l, _q, (w, h) in pieces)
    pad = np.sqrt(total) * 0.006
    order = sorted(range(len(pieces)), key=lambda k: -pieces[k][2][1])
    for width in np.sqrt(total) * np.linspace(1.05, 2.0, 40):  # shelf packing; first row width that stays square
        x = y = row_h = 0.0
        place = {}
        for k in order:
            w, h = pieces[k][2]
            if x + w + pad > width and x > 0:
                x, y, row_h = 0.0, y + row_h + pad, 0.0
            place[k] = (x + pad, y + pad)
            x += w + pad
            row_h = max(row_h, h)
        side = max(width, y + row_h + 2 * pad)
        if y + row_h + 2 * pad <= width:
            break
    for k, (loops, q, _wh) in enumerate(pieces):
        uv = (q + np.array(place[k])) / side
        for li, t in zip(loops, uv):
            dst.data[li].uv = t
    me.uv_layers.active = dst
    return len(pieces)


def bake_perch():
    """The twig's bark / bud / wood materials are procedural (noise, voronoi lenticels, lichen) - glTF can't carry
    them. Bake colour (as emission, no lighting) and the tangent-space normal (bark relief) into one atlas and
    give the twig a plain textured material. Skipped when the twig is already baked."""
    ob = bpy.data.objects.get(PERCH)
    if ob is None or any(m and m.name == PERCH_MAT for m in ob.data.materials):
        return 0
    pieces = _perch_bake_uv(ob)
    mats = [m for m in ob.data.materials if m]
    sc = bpy.context.scene
    old_engine = sc.render.engine
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 4
    sc.render.bake.margin = 6
    sc.render.bake.use_clear = True
    imgs = {}
    for chan in ("color", "normal"):
        tgt = bpy.data.images.new("perch_" + chan, PERCH_RES, PERCH_RES, alpha=False, float_buffer=False)
        if chan == "normal":
            tgt.colorspace_settings.name = "Non-Color"
        for m in mats:
            nt = m.node_tree
            if chan == "color":
                out = next(nd for nd in nt.nodes if nd.type == "OUTPUT_MATERIAL" and nd.is_active_output)
                bsdf = out.inputs["Surface"].links[0].from_node
                emi = nt.nodes.new("ShaderNodeEmission")
                emi.name = "_bake_emit"
                inp = bsdf.inputs["Base Color"]
                if inp.links:
                    nt.links.new(inp.links[0].from_socket, emi.inputs["Color"])
                else:
                    emi.inputs["Color"].default_value = tuple(inp.default_value)
                m["_surf"] = bsdf.name
                nt.links.new(emi.outputs[0], out.inputs["Surface"])
            tn = nt.nodes.new("ShaderNodeTexImage")
            tn.name = "_bake_tgt"
            tn.image = tgt
            tn.select = True
            nt.nodes.active = tn
        for o in bpy.context.view_layer.objects:
            o.select_set(False)
        ob.hide_render = False
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
        if chan == "color":
            bpy.ops.object.bake(type="EMIT")
        else:
            bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT")
        for m in mats:
            nt = m.node_tree
            if chan == "color":
                out = next(nd for nd in nt.nodes if nd.type == "OUTPUT_MATERIAL" and nd.is_active_output)
                nt.links.new(nt.nodes[m["_surf"]].outputs[0], out.inputs["Surface"])
                nt.nodes.remove(nt.nodes["_bake_emit"])
            nt.nodes.remove(nt.nodes["_bake_tgt"])
        tgt.filepath_raw = PERCH_IMG[chan]
        tgt.file_format = "PNG"
        tgt.save()
        imgs[chan] = tgt
    sc.render.engine = old_engine
    old = bpy.data.materials.get(PERCH_MAT)
    if old:
        bpy.data.materials.remove(old)
    mat = bt.material_textured(PERCH_MAT, imgs["color"], normal_img=imgs["normal"], roughness=0.82, specular=0.35)
    for nd in mat.node_tree.nodes:
        if nd.type == "TEX_IMAGE":
            uvn = mat.node_tree.nodes.new("ShaderNodeUVMap")
            uvn.uv_map = "bake"
            mat.node_tree.links.new(uvn.outputs[0], nd.inputs["Vector"])
    me = ob.data
    me.materials.clear()
    me.materials.append(mat)
    for nm in [u.name for u in me.uv_layers if u.name != "bake"]:
        me.uv_layers.remove(me.uv_layers[nm])
    me.uv_layers["bake"].active_render = True
    me.update()
    return pieces




def export(path=bt.GLB_PATH):
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    rig = bpy.data.objects[sr.RIG]
    ad = rig.animation_data
    ad.action = None
    clear_bill_rest(rig)
    for tr in ad.nla_tracks:
        tr.mute = False
        for st in tr.strips:
            st.repeat = 1.0  # each clip exports at its own length (preview_loops() repeats them afterwards)
    for pb in rig.pose.bones:
        pb.location = (0, 0, 0)
        pb.rotation_quaternion = (1, 0, 0, 0)
        pb.scale = (1, 1, 1)
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for n in BIRD + [sr.RIG] + ([PERCH] if PERCH in bpy.data.objects else []):
        ob = bpy.data.objects[n]
        ob.hide_viewport = False
        ob.hide_set(False)  # hidden objects can't be selected, and use_selection would drop them
        ob.select_set(True)
    bpy.context.view_layer.objects.active = rig
    os.makedirs(os.path.dirname(path), exist_ok=True)
    import s04_parts as parts
    gape = bpy.data.objects.get(parts.GAPE_OBJ)
    if gape:
        parts.gape_export_normals(gape)
    bpy.ops.export_scene.gltf(
        filepath=path,
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_apply=False,
        export_animations=True,
        export_animation_mode="NLA_TRACKS",
        export_nla_strips=True,
        export_force_sampling=True,
        export_frame_step=1,
        export_anim_slide_to_zero=True,
        export_skins=True,
        export_def_bones=False,
        export_rest_position_armature=True,
        export_reset_pose_bones=True,
        export_optimize_animation_size=True,
        export_image_format="WEBP",
        export_image_quality=88,
        export_vertex_color="MATERIAL",
        export_tangents=True,
        export_cameras=False,
        export_lights=False,
        export_extras=False,
        export_copyright=COPYRIGHT,
    )
    if gape and "custom_normal" in gape.data.attributes:
        gape.data.attributes.remove(gape.data.attributes["custom_normal"])  # Blender recomputes them deformed
    # leave the file previewing Sing (its song strip follows that track); the other clips are one click away
    for tr in ad.nla_tracks:
        tr.mute = tr.name != PREVIEW_TRACK
    rig.hide_set(True)
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    bpy.context.scene.frame_set(1)
    return path


CLIP_CUES = os.path.join(bt.BUILD, "clip_cues.json")


def _read_glb(path):
    with open(path, "rb") as f:
        data = f.read()
    magic, version, _total = struct.unpack_from("<III", data, 0)
    clen, ctype = struct.unpack_from("<II", data, 12)
    doc = json.loads(data[20 : 20 + clen])
    rest = data[20 + clen :]  # BIN chunk (header included), untouched
    return version, doc, rest


def _write_glb(path, version, doc, rest):
    js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + len(rest)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, version, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A))
        f.write(js)
        f.write(rest)


def inject_clip_extras(path=bt.GLB_PATH, cues_path=CLIP_CUES):
    """Per-clip metadata (audio cues, markers, loop flag) as glTF animation extras, read by the TS controller."""
    with open(cues_path, encoding="utf-8") as f:
        cues = json.load(f)
    version, doc, rest = _read_glb(path)
    hit = []
    for anim in doc.get("animations", []):
        extra = cues.get(anim.get("name"))
        if extra is not None:
            anim["extras"] = extra
            hit.append(anim["name"])
    _write_glb(path, version, doc, rest)
    return hit


def inspect(path=bt.GLB_PATH):
    with open(path, "rb") as f:
        magic, version, total = struct.unpack("<III", f.read(12))
        clen, ctype = struct.unpack("<II", f.read(8))
        doc = json.loads(f.read(clen))
    views = doc.get("bufferViews", [])
    imgs = []
    for im in doc.get("images", []):
        bv = views[im["bufferView"]] if "bufferView" in im else {}
        imgs.append("%s %s %.0fKB" % (im.get("name"), im.get("mimeType"), bv.get("byteLength", 0) / 1024))
    anims = ["%s (%d channels, extras: %s)" % (a.get("name"), len(a["channels"]), ",".join(sorted(a.get("extras", {}))) or "-")
             for a in doc.get("animations", [])]
    mats = []
    for m in doc.get("materials", []):
        mats.append("%s[%s%s]" % (m.get("name"), m.get("alphaMode", "OPAQUE"), ",double" if m.get("doubleSided") else ""))
    prims = sum(len(m["primitives"]) for m in doc.get("meshes", []))
    return {
        "size_mb": round(total / 1048576, 2),
        "animations": anims,
        "skins": [len(s["joints"]) for s in doc.get("skins", [])],
        "meshes": len(doc.get("meshes", [])),
        "primitives": prims,
        "materials": mats,
        "images": imgs,
        "extensions": doc.get("extensionsUsed", []),
        "copyright": doc.get("asset", {}).get("copyright", "")[:60],
    }


def clear_bill_rest(rig):
    for b in SONG_BONES:
        pb = rig.pose.bones.get(b)
        if not pb:
            continue
        for c in list(pb.constraints):
            if c.name.startswith(BILL_REST):
                rig.driver_remove(c.path_from_id("influence"))
                pb.constraints.remove(c)


def bill_rest_when_silent():
    """Bill and throat at rest while neither Sing nor CollectMud plays (Fly alone, or Fly soloed)."""
    rig = bpy.data.objects[sr.RIG]
    clear_bill_rest(rig)
    for b in SONG_BONES:
        pb = rig.pose.bones[b]
        for kind, lo, hi in (("LIMIT_LOCATION", 0.0, 0.0), ("LIMIT_ROTATION", 0.0, 0.0), ("LIMIT_SCALE", 1.0, 1.0)):
            c = pb.constraints.new(kind)
            c.name = "%s %s" % (BILL_REST, kind.split("_")[1].lower())
            c.owner_space = "LOCAL"
            for ax in "xyz":
                if kind == "LIMIT_ROTATION":
                    setattr(c, "use_limit_" + ax, True)
                else:
                    setattr(c, "use_min_" + ax, True)
                    setattr(c, "use_max_" + ax, True)
                setattr(c, "min_" + ax, lo)
                setattr(c, "max_" + ax, hi)
            drv = rig.driver_add(c.path_from_id("influence")).driver
            drv.type = "SCRIPTED"
            for name, prop in (("sing_off", 'animation_data.nla_tracks["Sing"].mute'),
                               ("mud_off", 'animation_data.nla_tracks["CollectMud"].mute'),
                               ("fly_solo", 'animation_data.nla_tracks["Fly"].is_solo')):
                var = drv.variables.new()
                var.name, var.type = name, "SINGLE_PROP"
                var.targets[0].id_type = "OBJECT"
                var.targets[0].id = rig
                var.targets[0].data_path = prop
            drv.expression = "1 if fly_solo or (sing_off and mud_off) else 0"


def preview_loops():
    """In Blender every clip track repeats over the scene range (Sing's length), so a shorter clip keeps looping
    under a longer one instead of freezing on its last frame. Done after the export: the GLB clips keep their
    own lengths."""
    sc = bpy.context.scene
    ad = bpy.data.objects[sr.RIG].animation_data
    for tr in ad.nla_tracks:
        for st in tr.strips:
            length = st.action_frame_end - st.action_frame_start
            if length > 0:
                st.repeat = max(1.0, (sc.frame_end - st.frame_start) / length)


def song_off_under_mud():
    """The song strip (s09 mutes it unless Sing plays) stays silent whenever CollectMud plays: that clip is
    always on its own."""
    rig = bpy.data.objects[sr.RIG]
    sc = bpy.context.scene
    se = sc.sequence_editor
    strips = (se.strips if hasattr(se, "strips") else se.sequences) if se else None
    if not strips or not strips.get("SW_Song"):
        return False
    fcu = sc.animation_data.drivers.find(strips["SW_Song"].path_from_id("mute")) if sc.animation_data else None
    if fcu is None:
        return False
    drv = fcu.driver
    for v in list(drv.variables):
        if v.name == "mud_off":
            drv.variables.remove(v)
    var = drv.variables.new()
    var.name, var.type = "mud_off", "SINGLE_PROP"
    var.targets[0].id_type = "OBJECT"
    var.targets[0].id = rig
    var.targets[0].data_path = 'animation_data.nla_tracks["CollectMud"].mute'
    base = "max(%s)" % ", ".join(v.name for v in drv.variables if v.name != "mud_off")
    drv.expression = "1 if not mud_off else %s" % base
    return True


def run():
    perch_pieces = bake_perch()
    path = export()
    inject_clip_extras(path)
    song_off_under_mud()
    bill_rest_when_silent()
    preview_loops()
    info = inspect(path)
    info["perch_uv_pieces"] = perch_pieces
    return json.dumps(info, ensure_ascii=False, indent=1)
