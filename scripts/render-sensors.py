# Top-down render of the robot for the IR sensor diagram, from site/board/models/robot.glb.
#
#   /Applications/Blender.app/Contents/MacOS/Blender -b -P scripts/render-sensors.py -- <robot.glb> <out.png> [size_mm] [px]
#
# Orthographic camera straight down, centred on the board origin, rotated so the robot's
# front (KiCad +y, ball sensor 5) is at the top of the image. The image covers size_mm x size_mm,
# so board point (x, y_kicad) lands at SVG (-x, -y_kicad) in a viewBox of
# (-size/2, -size/2, size, size). Lid and top frame are hidden so the sensors show.
import math
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
glb, out = argv[0], argv[1]
size_mm = float(argv[2]) if len(argv) > 2 else 140.0
px = int(argv[3]) if len(argv) > 3 else 1400

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)


def hide_tree(name):
    o = bpy.data.objects.get(name)
    if not o:
        return
    stack = [o]
    while stack:
        n = stack.pop()
        n.hide_render = True
        stack.extend(n.children)


for name in ("case-lid", "case-frame", "frame-battery-frame", "frame-mount", "microbit", "case-body", "screws-body"):
    hide_tree(name)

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
scene.render.engine = "BLENDER_WORKBENCH"
shading = scene.display.shading
shading.light = "STUDIO"
shading.color_type = "MATERIAL"
shading.show_shadows = True
shading.shadow_intensity = 0.25
shading.show_cavity = False
scene.display.shadow_focus = 0.6
scene.render.film_transparent = False
world = bpy.data.worlds.new("white")
world.color = (1.0, 1.0, 1.0)
scene.world = world
scene.view_settings.view_transform = "Standard"
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = out
bpy.ops.render.render(write_still=True)
print("render-sensors: wrote", out)
