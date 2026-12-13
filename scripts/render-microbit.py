# Front and back views of the micro:bit for the docs, from site/board/models/robot.glb.
#
#   /Applications/Blender.app/Contents/MacOS/Blender -b -P scripts/render-microbit.py -- <robot.glb> <out-prefix>
#
# Writes <out-prefix>-front.png and <out-prefix>-back.png, 1200 x 1200, orthographic, transparent
# background. The camera is fixed (60 mm square, centred on the micro:bit), so the label points in
# scripts/build-docs.py (MICROBIT_LABELS, in image pixels) stay put.
import math
import sys

import bpy

glb, prefix = sys.argv[sys.argv.index("--") + 1:][:2]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
for o in bpy.data.objects:
    o.hide_render = True
stack = [bpy.data.objects["microbit"]]
while stack:
    n = stack.pop()
    n.hide_render = False
    stack.extend(n.children)

scene = bpy.context.scene
cam_data = bpy.data.cameras.new("cam")
cam_data.type = "ORTHO"
cam_data.ortho_scale = 0.060
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
scene.render.engine = "CYCLES"
scene.cycles.samples = 64
scene.cycles.use_denoising = True
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x = scene.render.resolution_y = 1200
scene.render.resolution_percentage = 100
scene.render.film_transparent = True

world = bpy.data.worlds.new("studio")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (1, 1, 1, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.12
scene.world = world

# Soft lights on both faces, slightly above, so gold and metal catch a highlight.
for name, y in (("front", 0.25), ("back", -0.25)):
    d = bpy.data.lights.new(name, "AREA")
    d.energy, d.size = 0.5, 0.25
    o = bpy.data.objects.new(name, d)
    o.location = (0.06, y, 0.09)
    c = o.constraints.new("TRACK_TO")
    t = bpy.data.objects.new(name + "-t", None)
    t.location = (0, 0, 0.031)
    scene.collection.objects.link(t)
    c.target, c.track_axis, c.up_axis = t, "TRACK_NEGATIVE_Z", "UP_Y"
    scene.collection.objects.link(o)

for side, loc, rot in (("front", (0, 0.3, 0.031), (math.pi / 2, 0, math.pi)),   # LED side faces +Y
                       ("back", (0, -0.3, 0.031), (math.pi / 2, 0, 0))):
    cam.location, cam.rotation_euler = loc, rot
    scene.render.filepath = "%s-%s.png" % (prefix, side)
    bpy.ops.render.render(write_still=True)
