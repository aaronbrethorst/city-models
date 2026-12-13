"""Build a "lidar city" scene in Blender from a city's cleaned DSM.

Run headless (after the Python pipeline has produced data/heightfield_*.npy):

    blender -b -P build_city.py
    blender -b -P build_city.py -- --city chicago --res 0.5 --exaggeration 1.5 --render out/chicago.png

The heightfield becomes a real mesh (one vertex per DSM cell, no displacement
modifier) on a solid base slab with side walls and a bottom: a closed,
watertight carved block. 1 Blender unit = 1 meter, centered on the origin,
+Y = north, lowest DSM point at z = 0.

If classify.py has run, the surface classes become a "surface" color
attribute (water / road / bridge / tree / park tints, white elsewhere) that the material
multiplies into the base color. Pass --no-tint for the plain model. Roads come
from OpenStreetMap: credit "(c) OpenStreetMap contributors" with renders.
"""

import argparse
import json
import math
import os
import sys
import time

import bmesh  # noqa: F401  (kept available for interactive tweaks)
import bpy
import numpy as np
from mathutils import Vector

# ---------------------------------------------------------------- settings
RESOLUTION = 1.0              # which DSM to load: 1.0 (2.9 M verts) or 0.5 (11.6 M verts)
VERTICAL_EXAGGERATION = 1.0   # 1.0 = true vertical scale
BASE_THICKNESS = 30.0         # slab depth below the lowest point, in meters
MATERIAL_COLOR = (0.86, 0.85, 0.82, 1.0)  # matte off-white (linear RGB)
SUN_AZIMUTH_DEG = None        # light comes FROM here (deg from N); None = camera direction + 75
SUN_ELEVATION_DEG = 32.0
# Surface tints (sRGB hex, multiplied into MATERIAL_COLOR); same as the viewer.
# Codes match config.SURFACE_*: 1 water, 2 road, 3 bridge deck, 4 tree, 5 park.
SURFACE_TINTS = {1: "#7fa6d6", 2: "#8a8b90", 3: "#a7a39b", 4: "#8fae7a", 5: "#c6d9ad"}

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
OUT = os.path.join(HERE, "out")


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="blender -b -P build_city.py --")
    ap.add_argument("--city", default="seattle", help="city slug from cities.json")
    ap.add_argument("--res", type=float, default=RESOLUTION)
    ap.add_argument("--exaggeration", type=float, default=VERTICAL_EXAGGERATION)
    ap.add_argument("--base", type=float, default=BASE_THICKNESS)
    ap.add_argument("--blend", default=None, help="output .blend (default out/<city>_lidar_city_<res>.blend)")
    ap.add_argument("--render", default=None, help="also render a preview PNG to this path")
    ap.add_argument("--samples", type=int, default=64)
    ap.add_argument("--no-tint", action="store_true", help="ignore surface classes (plain matte model)")
    return ap.parse_args(argv)


def tag(res):
    return f"{res:g}m".replace(".", "p")


def load_city(slug):
    cities = json.load(open(os.path.join(HERE, "cities.json")))
    city = next((c for c in cities if c["slug"] == slug), None)
    if city is None:
        raise SystemExit(f"unknown city {slug!r}")
    extent = json.load(open(os.path.join(DATA, slug, "extent.json")))
    return city, extent


def load_heightfield(slug, res):
    z = np.load(os.path.join(DATA, slug, f"heightfield_{tag(res)}.npy")).astype(np.float64)
    meta = json.load(open(os.path.join(DATA, slug, f"heightfield_{tag(res)}.json")))
    return z, meta


def load_classes(slug, res, shape):
    path = os.path.join(DATA, slug, f"classes_{tag(res)}.npy")
    if not os.path.exists(path):
        return None
    c = np.load(path)
    return c if c.shape == shape else None


def srgb_to_linear(hex_color):
    c = np.array([int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def add_surface_colors(me, classes):
    """'surface' color per face corner: the class tint on the top grid's quads,
    white on the walls and bottom (per-vertex colors would bleed the top edge's
    tint down the walls). Top quads come first in the loop order (build_mesh)."""
    lut = np.ones((256, 4), np.float32)
    for code, hex_color in SURFACE_TINTS.items():
        lut[code, :3] = srgb_to_linear(hex_color)
    h, w = classes.shape
    n_top_loops = (h - 1) * (w - 1) * 4
    vidx = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", vidx)
    cols = np.ones((len(me.loops), 4), np.float32)
    cols[:n_top_loops] = lut[classes.ravel()[vidx[:n_top_loops]]]
    attr = me.color_attributes.new("surface", "BYTE_COLOR", "CORNER")
    attr.data.foreach_set("color", cols.ravel())
    me.color_attributes.active_color = attr
    me.color_attributes.render_color_index = me.color_attributes.active_color_index


def perimeter_indices(h, w):
    """Top-grid vertex indices around the border, counter-clockwise seen from
    above, starting at the south-west corner. Row 0 is north."""
    idx = lambda r, c: r * w + c  # noqa: E731
    south = [idx(h - 1, c) for c in range(0, w - 1)]
    east = [idx(r, w - 1) for r in range(h - 1, 0, -1)]
    north = [idx(0, c) for c in range(w - 1, 0, -1)]
    west = [idx(r, 0) for r in range(0, h - 1)]
    return np.array(south + east + north + west, dtype=np.int64)


def build_mesh(z, res, exaggeration, base_thickness, name="LidarCity"):
    h, w = z.shape
    zmin = float(z.min())
    top_z = (z - zmin) * exaggeration
    base_z = -base_thickness

    # --- vertices: top grid, then a bottom ring under the perimeter
    xs = (np.arange(w) - (w - 1) / 2.0) * res
    ys = ((h - 1) / 2.0 - np.arange(h)) * res
    gx, gy = np.meshgrid(xs, ys)
    top = np.column_stack([gx.ravel(), gy.ravel(), top_z.ravel()])

    perim = perimeter_indices(h, w)
    n_top, n_per = h * w, len(perim)
    bottom = top[perim].copy()
    bottom[:, 2] = base_z
    verts = np.vstack([top, bottom]).astype(np.float32)

    # --- top quads, CCW from above: SW, SE, NE, NW
    r, c = np.meshgrid(np.arange(h - 1), np.arange(w - 1), indexing="ij")
    nw = (r * w + c).ravel()
    top_quads = np.column_stack([nw + w, nw + w + 1, nw + 1, nw])

    # --- wall quads: perimeter edge a->b (CCW) => a_bot, b_bot, b_top, a_top
    a = np.arange(n_per)
    b = (a + 1) % n_per
    wall_quads = np.column_stack([n_top + a, n_top + b, perim[b], perim[a]])

    quads = np.vstack([top_quads, wall_quads])
    bottom_ngon = (n_top + a[::-1])  # reversed => normal points down

    loops = np.concatenate([quads.ravel(), bottom_ngon]).astype(np.int32)
    n_quads = len(quads)
    loop_start = np.concatenate([np.arange(n_quads) * 4, [n_quads * 4]]).astype(np.int32)

    me = bpy.data.meshes.new(name)
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.ravel())
    me.loops.add(len(loops))
    me.loops.foreach_set("vertex_index", loops)
    me.polygons.add(len(loop_start))
    me.polygons.foreach_set("loop_start", loop_start)
    me.update(calc_edges=True)
    me.validate(verbose=False)

    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj, zmin, float(top_z.max())


def make_material(tinted=False):
    mat = bpy.data.materials.new("MatteOffWhite")
    if mat.node_tree is None:  # node trees are always on in Blender 5+
        mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = MATERIAL_COLOR
    if tinted:
        # Base color x "surface" color attribute (white = untinted).
        attr = nodes.new("ShaderNodeVertexColor")
        attr.layer_name = "surface"
        attr.location = (-600, 300)
        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.location = (-300, 300)
        mix.inputs["Factor"].default_value = 1.0
        mix.inputs[6].default_value = MATERIAL_COLOR  # A
        links.new(attr.outputs["Color"], mix.inputs[7])  # B
        links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.9
    for key in ("Specular IOR Level", "Specular"):
        if key in bsdf.inputs:
            bsdf.inputs[key].default_value = 0.1
            break
    mat.diffuse_color = MATERIAL_COLOR
    return mat


def look_at(obj, target):
    direction = Vector(target) - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def add_lighting_and_camera(width_m, depth_m, height_m, view_from=215.0):
    scene = bpy.context.scene

    # Sun: soft shadows that rake across the street grid.
    sun_data = bpy.data.lights.new("Sun", "SUN")
    sun_data.energy = 3.5
    sun_data.angle = math.radians(3.0)
    sun = bpy.data.objects.new("Sun", sun_data)
    scene.collection.objects.link(sun)
    sun_az = SUN_AZIMUTH_DEG if SUN_AZIMUTH_DEG is not None else (view_from + 75.0) % 360
    az, el = math.radians(sun_az), math.radians(SUN_ELEVATION_DEG)
    toward_sun = Vector((math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)))
    sun.location = toward_sun * 2000
    look_at(sun, (0, 0, 0))

    # Soft neutral sky fill.
    world = scene.world or bpy.data.worlds.new("World")
    scene.world = world
    if world.node_tree is None:
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.80, 0.82, 0.85, 1.0)
    bg.inputs["Strength"].default_value = 0.35

    # Oblique hero camera from over Elliott Bay (south-west), looking north-east.
    span = max(width_m, depth_m)
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = 40
    cam_data.clip_end = span * 10
    cam = bpy.data.objects.new("Camera", cam_data)
    scene.collection.objects.link(cam)
    # view_from: compass direction (deg from north) the camera looks FROM.
    vf = math.radians(view_from)
    cam.location = (math.sin(vf) * 1.375 * span, math.cos(vf) * 1.375 * span, 0.70 * span)
    look_at(cam, (-math.sin(vf) * 0.058 * span, -math.cos(vf) * 0.058 * span, 0))
    scene.camera = cam

    # Straight-down orthographic camera for plan views (switch with Ctrl+Numpad0).
    top_data = bpy.data.cameras.new("CameraTop")
    top_data.type = "ORTHO"
    top_data.ortho_scale = span * 1.05
    top_data.clip_end = span * 10
    top_cam = bpy.data.objects.new("CameraTop", top_data)
    scene.collection.objects.link(top_cam)
    top_cam.location = (0, 0, height_m + 1000)


def configure_render(samples):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for backend in ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI"):
            try:
                prefs.compute_device_type = backend
                prefs.get_devices()
                if any(d.type == backend for d in prefs.devices):
                    for d in prefs.devices:
                        d.use = True
                    scene.cycles.device = "GPU"
                    break
            except TypeError:
                continue
    except Exception as exc:  # GPU is optional
        print(f"GPU setup skipped: {exc}")
    scene.render.resolution_x = 1920
    scene.render.resolution_y = 1280
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"


def main():
    args = parse_args()
    t0 = time.time()

    bpy.ops.wm.read_factory_settings(use_empty=True)
    city, extent = load_city(args.city)
    z, meta = load_heightfield(args.city, args.res)
    h, w = z.shape
    print(f"heightfield {w}x{h} @ {args.res} m, z {z.min():.1f}..{z.max():.1f} m "
          f"(water {meta['water_level_m']:.2f} m)")

    name = city["name"].replace(" ", "") + "LidarCity"
    obj, zmin, ztop = build_mesh(z, args.res, args.exaggeration, args.base, name=name)
    classes = None if args.no_tint else load_classes(args.city, args.res, z.shape)
    if classes is not None:
        add_surface_colors(obj.data, classes)
        print("surface tints: " + ", ".join(f"{k} {(classes == c).mean():.1%}" for c, k in
                                            ((1, "water"), (2, "road"), (3, "bridge"), (4, "tree"), (5, "park"))))
    obj.data.materials.append(make_material(tinted=classes is not None))
    obj["source"] = (f"USGS 3DEP {extent.get('survey', {}).get('project', city['ept'])} "
                     f"(EPT {city['ept']}), {meta['srs']}")
    obj["utm_origin_nw"] = meta["origin_utm"]
    obj["z_offset_m"] = zmin
    obj["vertical_exaggeration"] = args.exaggeration
    if classes is not None:
        obj["surface_credit"] = "Water, trees: lidar. Roads, parks: (c) OpenStreetMap contributors (ODbL)."
    print(f"mesh: {len(obj.data.vertices):,} verts, {len(obj.data.polygons):,} faces "
          f"({time.time() - t0:.1f}s)")

    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    add_lighting_and_camera(w * args.res, h * args.res, ztop, city.get("view_from", 215.0))
    configure_render(args.samples)

    os.makedirs(OUT, exist_ok=True)
    blend = args.blend or os.path.join(OUT, f"{args.city}_lidar_city_{tag(args.res)}.blend")
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(blend), compress=True)
    print(f"saved {blend} ({time.time() - t0:.1f}s)")

    if args.render:
        scene.render.filepath = os.path.abspath(args.render)
        bpy.ops.render.render(write_still=True)
        print(f"rendered {args.render} ({time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
