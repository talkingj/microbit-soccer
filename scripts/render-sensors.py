# Top-down render of the IR sensor for the ball sensor diagram, from site/board/models/robot.glb.
#
#   /Applications/Blender.app/Contents/MacOS/Blender -b -P scripts/render-sensors.py -- <robot.glb> <out.png> [size_mm] [px]
#
# Orthographic camera straight down, centred on the board origin, rotated so the robot's
# front (KiCad +y, ball sensor 5) is at the top of the image. The image covers size_mm x size_mm,
# so board point (x, y_kicad) lands at SVG (-x, -y_kicad) in a viewBox of
# (-size/2, -size/2, size, size). Drawn in its black case with the lid on, as it looks from above.
import math
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
glb, out = argv[0], argv[1]
size_mm = float(argv[2]) if len(argv) > 2 else 140.0
px = int(argv[3]) if len(argv) > 3 else 1400

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)


def drop_tree(name):
    """Delete a node and its children, so they neither render nor block anything."""
    o = bpy.data.objects.get(name)
    stack = [o] if o else []
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        bpy.data.objects.remove(n, do_unlink=True)


# Draw the IR sensor as it looks from above in its black case: keep the case, lid and screws,
# leave out the battery frame and mount. "nomb" as the 5th argument also leaves out the micro:bit.
hide = ["case-frame", "frame-battery-frame", "frame-mount"]
if len(argv) > 4 and argv[4] == "nomb":
    hide.append("microbit")
for name in hide:
    drop_tree(name)

scene = bpy.context.scene
cam_data = bpy.data.cameras.new("top")
cam_data.type = "ORTHO"
cam_data.ortho_scale = size_mm / 1000.0          # model units are metres
cam = bpy.data.objects.new("top", cam_data)
cam.location = (0.0, 0.0, 1.0)
cam.rotation_euler = (0.0, 0.0, math.pi)          # front (Blender -Y) at the top of the image
scene.collection.objects.link(cam)
scene.camera = cam

scene.render.resolution_x = px
scene.render.resolution_y = px
scene.render.resolution_percentage = 100
scene.render.engine = "CYCLES"
scene.cycles.samples = 64
scene.cycles.use_denoising = True
scene.cycles.device = "CPU"
scene.render.film_transparent = True

# Soft studio light from above, slightly to one side, so the black case shows its edges.
from mathutils import Vector


def area(name, loc, power, sz):
    d = bpy.data.lights.new(name, "AREA")
    d.energy = power
    d.size = sz
    o = bpy.data.objects.new(name, d)
    o.location = Vector(loc)
    c = o.constraints.new("TRACK_TO")
    c.target = cam_target
    c.track_axis = "TRACK_NEGATIVE_Z"
    c.up_axis = "UP_Y"
    scene.collection.objects.link(o)


cam_target = bpy.data.objects.new("target", None)
scene.collection.objects.link(cam_target)
area("key", (0.12, 0.18, 0.35), 3.0, 0.35)
area("fill", (-0.25, -0.1, 0.3), 1.2, 0.4)
world = bpy.data.worlds.new("white")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (1, 1, 1, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.25
scene.world = world
scene.view_settings.view_transform = "Standard"
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.render.filepath = out
bpy.ops.render.render(write_still=True)
print("render-sensors: wrote", out)
