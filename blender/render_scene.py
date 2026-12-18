"""Render a mapkit 3D scene (.npz from `python -m mapkit render3d`) with Blender Cycles.

Runs under the Python that has the `bpy` module (official Blender build from PyPI):

    /opt/bpy-venv/bin/python blender/render_scene.py scene.npz out.png --tilt 35

Lighting follows the cartographic convention (light from the north-west), lands are
bevelled so coastlines and borders catch the light, and colours are kept true to the
palette ("Standard" view transform; ambient tuned so a lit top face shows its exact
palette colour and shadows fall to ~65%).
"""
import argparse
import json
import math
import sys

import bpy  # must come first: makes bmesh / mathutils importable
import bmesh
import numpy as np
from mathutils import Euler, Vector


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_rgba(h):
    h = h.lstrip("#")
    return tuple(srgb_to_linear(int(h[i:i + 2], 16) / 255) for i in (0, 2, 4)) + (1.0,)


def make_mesh(name, v, f, m, materials):
    me = bpy.data.meshes.new(name)
    nv, nf = len(v), len(f)
    me.vertices.add(nv)
    me.vertices.foreach_set("co", v.ravel())
    me.loops.add(nf * 3)
    me.loops.foreach_set("vertex_index", f.astype(np.int32).ravel())
    me.polygons.add(nf)
    me.polygons.foreach_set("loop_start", np.arange(0, nf * 3, 3, dtype=np.int32))
    me.polygons.foreach_set("material_index", m.astype(np.int32))
    me.update()
    me.validate()
    for mat in materials:
        me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def material(name, color, roughness=0.65):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = hex_rgba(color)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Specular IOR Level"].default_value = 0.25
    return mat


def world(background, ambient=0.65):
    """Camera sees the exact page colour; everything else is lit by a soft white sky."""
    w = bpy.data.worlds.new("World")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    mix = nt.nodes.new("ShaderNodeMixShader")
    lp = nt.nodes.new("ShaderNodeLightPath")
    sky = nt.nodes.new("ShaderNodeBackground")
    sky.inputs["Color"].default_value = (1, 1, 1, 1)
    sky.inputs["Strength"].default_value = ambient
    page = nt.nodes.new("ShaderNodeBackground")
    page.inputs["Color"].default_value = hex_rgba(background)
    page.inputs["Strength"].default_value = 1.0
    nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
    nt.links.new(sky.outputs["Background"], mix.inputs[1])
    nt.links.new(page.outputs["Background"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])


def recalc_normals(ob):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(ob.data)
    bm.free()


def fit_camera(cam, points, width_px, margin=0.04):
    """Orthographic camera: centre on the points and size the frame to them."""
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    inv = cam.matrix_world.inverted()
    pc = np.array([(inv @ Vector(p))[:2] for p in points])
    (x0, y0), (x1, y1) = pc.min(0), pc.max(0)
    w, h = (x1 - x0) * (1 + 2 * margin), (y1 - y0) * (1 + 2 * margin)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    cam.location = cam.matrix_world @ Vector((cx, cy, 0))
    cam.data.ortho_scale = max(w, h)
    scene.render.resolution_x = width_px
    scene.render.resolution_y = int(round(width_px * h / w))


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("scene")
    ap.add_argument("out")
    ap.add_argument("--tilt", type=float, default=0, help="degrees from straight down (0 = flat map)")
    ap.add_argument("--azimuth", type=float, default=0, help="camera direction, degrees (0 = looking north)")
    ap.add_argument("--samples", type=int, default=64)
    ap.add_argument("--width", type=int, default=2400)
    ap.add_argument("--sun-azimuth", type=float, default=-45, help="degrees from north; -45 = NW")
    ap.add_argument("--sun-elevation", type=float, default=50)
    ap.add_argument("--blend", help="also save the .blend file here")
    a = ap.parse_args(argv)

    d = np.load(a.scene)
    meta = json.loads(str(d["meta"]))
    fx = meta.get("effects", {})
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    mats = [material(f"m{i}", c, roughness=fx.get("roughness", 0.65)) for i, c in enumerate(meta["materials"])]
    water = make_mesh("water", d["water_v"], d["water_f"], d["water_m"], mats)
    land = make_mesh("land", d["land_v"], d["land_f"], d["land_m"], mats)
    recalc_normals(land)
    bev = land.modifiers.new("bevel", "BEVEL")
    bev.width = fx.get("bevel", 0.012)
    bev.segments = 2
    bev.limit_method = "ANGLE"
    bev.angle_limit = math.radians(40)
    bev.harden_normals = False
    for p in land.data.polygons:
        p.use_smooth = False

    if meta["is_world"]:
        # page under the globe so the globe edge casts a little shadow
        w, h = meta["extent"]
        bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, -0.02))
        page = bpy.context.active_object
        page.scale = (w * 3, h * 3, 1)
        page.data.materials.append(material("page", meta["background"], 0.9))
        water.location.z = 0.02

    world(meta["background"], ambient=fx.get("ambient", 0.65))

    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.angle = math.radians(fx.get("sun_softness", 4))
    elev = math.radians(a.sun_elevation)
    # irradiance so that ambient + sun on a flat top face ~= 1 (true palette colour)
    sun_data.energy = (1 - fx.get("ambient", 0.65)) * math.pi / math.sin(elev)
    sun = bpy.data.objects.new("sun", sun_data)
    scene.collection.objects.link(sun)
    # sun shines *from* azimuth (0 = north, clockwise, x = east, y = north); a sun light points along -Z
    az = math.radians(a.sun_azimuth)
    from_dir = Vector((math.sin(az) * math.cos(elev), math.cos(az) * math.cos(elev), math.sin(elev)))
    sun.rotation_mode = "QUATERNION"
    sun.rotation_quaternion = (-from_dir).to_track_quat("-Z", "Y")

    cam_data = bpy.data.cameras.new("cam")
    cam_data.type = "ORTHO"
    cam_data.clip_start, cam_data.clip_end = 0.01, 1000
    cam = bpy.data.objects.new("cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    tilt, az_c = math.radians(a.tilt), math.radians(a.azimuth)
    # camera sits "behind" the view direction (south of the map when azimuth = 0)
    pos = Vector((-math.sin(az_c) * math.sin(tilt), -math.cos(az_c) * math.sin(tilt), math.cos(tilt))) * 50
    cam.location = pos
    cam.rotation_mode = "QUATERNION"
    if a.tilt < 0.01:
        cam.rotation_quaternion = Euler((0, 0, -az_c)).to_quaternion()
    else:
        cam.rotation_quaternion = (-pos).to_track_quat("-Z", "Y")

    w, h = meta["extent"]
    zmax = float(d["land_v"][:, 2].max()) if len(d["land_v"]) else 0.0
    pts = [(x, y, z) for x in (-w / 2, w / 2) for y in (-h / 2, h / 2) for z in (0, zmax)]
    fit_camera(cam, pts, a.width)

    r = scene.render
    r.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = a.samples
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 4
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    r.image_settings.file_format = "PNG"
    r.filepath = a.out
    if a.blend:
        bpy.ops.wm.save_as_mainfile(filepath=a.blend)
    bpy.ops.render.render(write_still=True)
    print("rendered", a.out)


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    main(argv)
