# Three-quarter render(s) of the IR sensor in its black case, for the labelled ports diagram,
# from site/board/models/robot.glb.
#
#   /Applications/Blender.app/Contents/MacOS/Blender -b -P scripts/render-ports.py -- <robot.glb> <out-prefix> [width_px]
#
# Writes <out-prefix>-<view>.png for each view and <out-prefix>.json:
#   {"<view>": {"size": [w, h], "box": [x0, y0, x1, y1], "ports": {"<ref>": [x, y], ...}}, ...}
# Port positions come from the board parts in the model (named by KiCad ref): the point
# where each connector is reached from outside (its outer edge, or its top for parts used
# from above), projected to image pixels with the same camera. A port is listed for a view
# only when a ray from the camera reaches it without hitting anything else.
import json
import math
import os
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
glb, prefix = argv[0], argv[1]
width = int(argv[2]) if len(argv) > 2 else 1400
height = int(width * 0.72)

# ref: how it is reached. "edge" = plugged in from the side, "top" = used from above.
PORTS = {"J2": "top", "J3": "edge", "J4": "edge", "J5": "edge", "J6": "edge",
         "J1": "edge", "SW1": "top", "LED1": "top"}
VIEWS = {"front-left": 235}   # camera azimuth, degrees (front = -Y); this view shows every port

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)


def drop_tree(name):
    o = bpy.data.objects.get(name)
    stack = [o] if o else []
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        bpy.data.objects.remove(n, do_unlink=True)


for name in ("case-frame", "frame-battery-frame", "frame-mount"):
    drop_tree(name)

scene = bpy.context.scene


def bounds(objs):
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    for o in objs:
        for c in o.bound_box:
            p = o.matrix_world @ Vector(c)
            lo = Vector(map(min, lo, p))
            hi = Vector(map(max, hi, p))
    return lo, hi


lo, hi = bounds([o for o in scene.objects if o.type == "MESH"])
centre = (lo + hi) / 2
size = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)


lid = bpy.data.objects.get("case-lid")
lid_meshes = [o for o in (lid.children_recursive if lid else []) if o.type == "MESH"]
lid_top = bounds(lid_meshes)[1].z if lid_meshes else hi.z


def candidates(ref, how):
    """Points on or just outside the port, most preferred first. The first one the camera
    can see is used, so a port that shows through a hole in the case still gets a label."""
    o = bpy.data.objects.get(ref)
    if not o:
        return []
    a, b = bounds([o])
    c = (a + b) / 2
    if how == "top":
        out = []
        for z in (b.z + 0.0005, (b.z + lid_top) / 2, lid_top + 0.0005):
            for fx, fy in ((0, 0), (-0.3, 0), (0.3, 0), (0, -0.3), (0, 0.3)):
                out.append(Vector((c.x + fx * (b.x - a.x), c.y + fy * (b.y - a.y), z)))
        return out
    r = Vector((c.x, c.y)).normalized()           # outward from the board centre
    x = b.x if r.x > 0.35 else a.x if r.x < -0.35 else c.x
    y = b.y if r.y > 0.35 else a.y if r.y < -0.35 else c.y
    out = []
    for push in (0.0, 0.001, 0.002, 0.004, 0.006):
        for dz in (0.0, 0.002, -0.002):
            out.append(Vector((x + r.x * push, y + r.y * push, c.z + dz)))
    return out


anchors = {ref: candidates(ref, how) for ref, how in PORTS.items()}

# Camera, lights and world as in render-hero.py.
target = bpy.data.objects.new("target", None)
target.location = (centre.x, centre.y, lo.z + (hi.z - lo.z) * 0.38)
scene.collection.objects.link(target)
cam_data = bpy.data.cameras.new("cam")
cam_data.lens = 70
cam = bpy.data.objects.new("cam", cam_data)
track = cam.constraints.new("TRACK_TO")
track.target = target
track.track_axis = "TRACK_NEGATIVE_Z"
track.up_axis = "UP_Y"
scene.collection.objects.link(cam)
scene.camera = cam


def area(name, loc, power, sz):
    d = bpy.data.lights.new(name, "AREA")
    d.energy = power
    d.size = sz
    o = bpy.data.objects.new(name, d)
    o.location = target.location + Vector(loc) * size
    c = o.constraints.new("TRACK_TO")
    c.target = target
    c.track_axis = "TRACK_NEGATIVE_Z"
    c.up_axis = "UP_Y"
    scene.collection.objects.link(o)


area("key", (1.6, -2.4, 3.2), 2.2, size * 2.5)
area("fill", (-3.0, -1.0, 1.5), 0.9, size * 3)
area("rim", (-1.0, 3.0, 2.5), 1.2, size * 2)
world = bpy.data.worlds.new("studio")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (1, 1, 1, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.25
scene.world = world

scene.render.engine = "CYCLES"
scene.cycles.samples = 96
scene.cycles.use_denoising = True
scene.cycles.device = "CPU"
scene.render.film_transparent = True
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x = width
scene.render.resolution_y = height
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"

result = {}
catcher = None
for view, az_deg in VIEWS.items():
    az, el = math.radians(az_deg), math.radians(28)
    cam.location = target.location + Vector((math.cos(az) * math.cos(el), math.sin(az) * math.cos(el),
                                             math.sin(el))) * size * 3.3
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    ports = {}
    for ref, pts in anchors.items():
        origin = cam.matrix_world.translation
        for p in pts:
            d = p - origin
            # Stop just short of the point: any hit means something is in the way.
            hit, _, _, _, obj, _ = scene.ray_cast(deps, origin, d.normalized(), distance=d.length - 0.0015)
            if hit and obj.name != ref:
                continue
            co = world_to_camera_view(scene, cam, p)
            ports[ref] = [round(co.x * width, 1), round((1 - co.y) * height, 1)]
            break
    if catcher is None:
        # Shadow catcher on the ground, added after the ray casts so it can't block them.
        bpy.ops.mesh.primitive_plane_add(size=size * 8, location=(centre.x, centre.y, lo.z))
        catcher = bpy.context.active_object
        catcher.is_shadow_catcher = True
    scene.render.filepath = "%s-%s.png" % (prefix, view)
    if not os.environ.get("PORTS_NO_RENDER"):          # set to check port positions quickly
        bpy.ops.render.render(write_still=True)
    # Image-space box around the case as drawn (opaque pixels; the soft shadow is left out),
    # so labels can sit beside it.
    box = None
    if os.path.exists(scene.render.filepath):
        import numpy as np
        img = bpy.data.images.load(scene.render.filepath)
        a = np.array(img.pixels[:], dtype=np.float32).reshape(img.size[1], img.size[0], 4)[::-1, :, 3]
        rows, cols = np.where(a > 0.6)
        if len(rows):
            box = [int(cols.min()), int(rows.min()), int(cols.max()), int(rows.max())]
    if box is None:
        xs, ys = [], []
        for o in scene.objects:
            if o.type != "MESH" or o is catcher:
                continue
            for c in o.bound_box:
                co = world_to_camera_view(scene, cam, o.matrix_world @ Vector(c))
                xs.append(co.x * width)
                ys.append((1 - co.y) * height)
        box = [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]
    result[view] = {"size": [width, height], "box": box, "ports": ports}
    print("render-ports:", view, sorted(ports))

with open(prefix + ".json", "w") as f:
    json.dump(result, f, indent=1)
print("render-ports: wrote", prefix + ".json")
