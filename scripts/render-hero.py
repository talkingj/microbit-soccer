# Three-quarter product render of the assembled robot for the docs home page,
# from site/board/models/robot.glb.
#
#   /Applications/Blender.app/Contents/MacOS/Blender -b -P scripts/render-hero.py -- <robot.glb> <out.png> [width_px]
#
# Cycles, soft studio light, transparent background with a shadow catcher so the
# robot sits on the white page. The battery frame and mount (hidden on the site
# by default) are left out.
import math
import sys

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
glb, out = argv[0], argv[1]
width = int(argv[2]) if len(argv) > 2 else 1600

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)


def hide_tree(name):
    o = bpy.data.objects.get(name)
    stack = [o] if o else []
    while stack:
        n = stack.pop()
        n.hide_render = True
        stack.extend(n.children)


for name in ("case-frame", "frame-battery-frame", "frame-mount"):
    hide_tree(name)

# Bounds of everything that renders.
lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
for o in bpy.context.scene.objects:
    if o.type != "MESH" or o.hide_render:
        continue
    for c in o.bound_box:
        p = o.matrix_world @ Vector(c)
        lo = Vector(map(min, lo, p))
        hi = Vector(map(max, hi, p))
centre = (lo + hi) / 2
size = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)

scene = bpy.context.scene

# Shadow catcher on the ground under the robot.
bpy.ops.mesh.primitive_plane_add(size=size * 8, location=(centre.x, centre.y, lo.z))
bpy.context.active_object.is_shadow_catcher = True

# Camera: from the micro:bit's LED side (+Y), front left, looking slightly down.
target = bpy.data.objects.new("target", None)
target.location = (centre.x, centre.y, lo.z + (hi.z - lo.z) * 0.38)
scene.collection.objects.link(target)
cam_data = bpy.data.cameras.new("cam")
cam_data.lens = 70
cam = bpy.data.objects.new("cam", cam_data)
dist = size * 3.3
az, el = math.radians(62), math.radians(24)
cam.location = target.location + Vector((math.cos(az) * math.cos(el), math.sin(az) * math.cos(el), math.sin(el))) * dist
track = cam.constraints.new("TRACK_TO")
track.target = target
track.track_axis = "TRACK_NEGATIVE_Z"
track.up_axis = "UP_Y"
scene.collection.objects.link(cam)
scene.camera = cam

# Lights: big soft key, fill, rim.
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

area("key", (1.6, 2.4, 3.2), 2.2, size * 2.5)
area("fill", (-3.0, 1.0, 1.5), 0.7, size * 3)
area("rim", (-1.0, -3.0, 2.5), 1.2, size * 2)

world = bpy.data.worlds.new("studio")
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (1, 1, 1, 1)
bg.inputs[1].default_value = 0.25
scene.world = world

scene.render.engine = "CYCLES"
scene.cycles.samples = 96
scene.cycles.use_denoising = True
scene.cycles.device = "CPU"
scene.render.film_transparent = True
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x = width
scene.render.resolution_y = int(width * 0.62)
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.render.filepath = out
bpy.ops.render.render(write_still=True)
