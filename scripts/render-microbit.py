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
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "MATERIAL"
scene.render.resolution_x = scene.render.resolution_y = 1200
scene.render.resolution_percentage = 100
scene.render.film_transparent = True

for side, loc, rot in (("front", (0, 0.3, 0.031), (math.pi / 2, 0, math.pi)),   # LED side faces +Y
                       ("back", (0, -0.3, 0.031), (math.pi / 2, 0, 0))):
    cam.location, cam.rotation_euler = loc, rot
    scene.render.filepath = "%s-%s.png" % (prefix, side)
    bpy.ops.render.render(write_still=True)
