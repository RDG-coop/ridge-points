"""Build a .blend that compares several splats of one scan, headless (no window needed).

Each splat (and the cleaned point cloud) goes into its own collection; only the first splat is
visible, the rest are switched on and off with the eye icons in the Outliner. A splat trained in
another frame (an older trajectory) is placed with a 4x4 transform on the OBJECT; the file
itself is not changed. A camera at a raised, off-path viewpoint shows them all the same way
(Numpad 0). Units display in feet (Fen, 2026-12-06); the data stay in metres.

Run (Ubuntu): blender -b --factory-startup --python scan/blender/build_compare.py -- SPEC.json
SPEC.json: {"work": "...", "out": ".../x.blend", "cloud": true,
            "camera": {"location": [x, y, z], "look_at": [x, y, z]},
            "splats": [{"name": "...", "path": "...", "transform": "...npy or null"}, ...]}
"""
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_scan as S  # noqa: E402  (the scan importer's helpers)


def collection(name):
    c = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(c)
    return c


def move_to(obj, coll):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    coll.objects.link(obj)


def main():
    spec = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text())
    work = Path(spec["work"])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    report = {}
    if spec.get("cloud", True):
        cloud = work / "clean" / "cloud_clean_local.ply"
        obj = S.import_ply(cloud, "Scan points")
        mat = S.colour_material("Scan points colour", S.colour_attribute(obj))
        S.points_modifier(obj, mat, S.POINT_RADIUS)
        move_to(obj, collection("Points (cleaned cloud)"))
        report["points"] = len(obj.data.vertices)
    first = None
    for k, sp in enumerate(spec["splats"]):
        obj = S.import_ply(Path(sp["path"]), sp["name"])
        if sp.get("transform"):
            obj.matrix_world = Matrix(np.load(sp["transform"]).tolist())
        coll = collection(sp["name"])
        move_to(obj, coll)
        report[sp["name"]] = {"file": sp["path"], "type": obj.type,
                              "splats": len(obj.data.points) if obj.type == "POINTCLOUD" else None}
        first = first or coll.name
    for lc in bpy.context.view_layer.layer_collection.children:
        lc.hide_viewport = not (lc.name == first)  # the eye icon: only the first splat shows
    cam = spec.get("camera")
    if cam:
        c = bpy.data.objects.new("View raised", bpy.data.cameras.new("View raised"))
        scene.collection.objects.link(c)
        c.location = Vector(cam["location"])
        d = Vector(cam["look_at"]) - c.location
        c.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
        c.data.lens = 24
        c.data.clip_end = S.CLIP_END
        scene.camera = c
    sky = spec.get("background")
    if sky:  # world colour: the overcast sky was near-white; splats' sky haze then blends in
        w = bpy.data.worlds.new("Sky")
        w.use_nodes = True
        w.node_tree.nodes["Background"].inputs["Color"].default_value = (*sky, 1.0)
        scene.world = w
    scene.unit_settings.system = "IMPERIAL"
    scene.unit_settings.length_unit = "FEET"
    scene.view_settings.view_transform = "Standard"
    out = Path(spec["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out))
    print("build_compare:", json.dumps(report))


main()
