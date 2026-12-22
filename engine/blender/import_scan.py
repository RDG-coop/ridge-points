"""Import a scan pipeline result into Blender 5.3 and make it visible.

How to use (Windows or Ubuntu Blender):
  1. Open Blender, go to the Scripting tab, open this file, press Run Script.
  2. A folder picker opens: choose the pipeline's work folder (the one holding cloud/, mesh/,
     splats/). From Windows, the Courtyard folder is
         \\\\wsl.localhost\\Ubuntu\\home\\<you>\\data\\courtyard\\derived
     (paste it into the picker's path field).
  Or set SCAN_DIR below to skip the picker, or run headless:
     blender --background --python import_scan.py -- <work folder> [splat file | none]
  Problems are reported as a message in Blender; the script never exits Python (SystemExit
  inside Blender 5.3's text editor crashed Blender on Windows/Vulkan, 2026-12-02).

What it does:
  - clean/cloud_clean_local.ply (else cloud/cloud_local.ply, the raw one) -> object "Scan
    points": shown as real points (Geometry Nodes 'Mesh to Points'), coloured from the scan; a
    bare vertex cloud is invisible in Blender.
  - mesh/mesh_local.ply    -> object "Scan mesh", vertex colours as its material.
  - textured/mesh_textured.obj -> object "Scan mesh textured" (photo texture, unlit); the
    vertex-coloured mesh is then hidden (still in the file).
  - splats: ONE file (each is hundreds of MB), chosen in this order (Blender 5.3 imports 3DGS
    PLYs natively):
      1. SPLAT_FILE below (or the second argument after -- when headless); "none" = no splat;
      2. the file named in <work>/splat_choice.txt (one line: path relative to the work
         folder, optionally followed by a 4x4 .npy that moves a splat trained on an older
         path onto the current one), the pipeline's pick of the best run;
      3. the newest finished splat stage (a splats*/ folder whose DONE.json names its PLY),
         its trimmed version if there is one.
    The message after the import says which file was loaded.
  - Units display in feet (Fen, 2026-12-06); the data stay in metres, so nothing moves.
  - Sets the colour view transform to Standard (shows the scan's colours as captured).
  - Sets the viewport and camera clipping to 2 km (Blender's default draws nothing past
    100 m, which once made a 2 km scene render blank) and frames the scan.
Coordinates are local metres (X east, Y north, Z up) from the origin in
georeference/transform.json; nothing is moved or scaled.
"""
import json
import sys
from pathlib import Path

import bpy

SCAN_DIR = r""  # optional; empty = ask with a folder picker
SPLAT_FILE = r""  # optional; a splat PLY (absolute, or relative to the work folder), or "none"
POINT_RADIUS = 0.01  # metres; points are ~2 cm apart (0.015 overlapped and looked coarse)
CLIP_END = 2000.0


def after_dashes():
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def given_dir():
    """The folder from the command line (after --) or SCAN_DIR, else None."""
    if after_dashes():
        return Path(after_dashes()[0])
    if SCAN_DIR:
        return Path(SCAN_DIR)
    return None


def tell(message, level="INFO"):
    """Show a message: a popup in the Blender window, a printed line when headless."""
    print(f"import_scan {level}: {message}")
    wm = bpy.context.window_manager
    if not bpy.app.background and wm is not None and wm.windows:
        def draw(menu, _context):
            for line in message.split("\n"):
                menu.layout.label(text=line)
        wm.popup_menu(draw, title="Import scan", icon="ERROR" if level == "ERROR" else "INFO")


def import_ply(path, name):
    before = set(bpy.data.objects)
    bpy.ops.wm.ply_import(filepath=str(path))
    new = [o for o in bpy.data.objects if o not in before]
    if not new:
        raise RuntimeError(f"PLY import produced nothing: {path}")
    obj = new[0]
    obj.name = name
    return obj


def colour_material(name, attribute, emission=True):
    """A material that shows a colour attribute. Emission = the scan's own colours, unlit."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_type = "GEOMETRY"
    attr.attribute_name = attribute
    outp = nt.nodes.new("ShaderNodeOutputMaterial")
    if emission:
        sh = nt.nodes.new("ShaderNodeEmission")
        nt.links.new(attr.outputs["Color"], sh.inputs["Color"])
    else:
        sh = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(attr.outputs["Color"], sh.inputs["Base Color"])
    nt.links.new(sh.outputs[0], outp.inputs["Surface"])
    return mat


def colour_attribute(obj):
    attrs = obj.data.color_attributes
    if not len(attrs):
        raise RuntimeError(f"{obj.name}: no colour attribute after import")
    return attrs[0].name


def points_modifier(obj, mat, radius):
    ng = bpy.data.node_groups.new("Scan points display", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gin, gout = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    m2p = ng.nodes.new("GeometryNodeMeshToPoints")
    m2p.inputs["Radius"].default_value = radius
    setm = ng.nodes.new("GeometryNodeSetMaterial")
    setm.inputs["Material"].default_value = mat
    ng.links.new(gin.outputs[0], m2p.inputs["Mesh"])
    ng.links.new(m2p.outputs["Points"], setm.inputs["Geometry"])
    ng.links.new(setm.outputs["Geometry"], gout.inputs[0])
    mod = obj.modifiers.new("Scan points display", "NODES")
    mod.node_group = ng


def set_clipping():
    for cam in bpy.data.cameras:
        cam.clip_end = CLIP_END
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                for space in area.spaces:
                    if space.type == "VIEW_3D":
                        space.clip_end = CLIP_END


def import_scan(work: Path):
    """Import everything found in a pipeline work folder. Returns a small report."""
    report = {}
    # the cleaned cloud (outliers removed, flat surfaces de-noised) if the clean stage ran;
    # the raw coloured cloud was shown until 2026-12-03 and looked far noisier than RayStudio's
    cloud = next((p for p in (work / "clean" / "cloud_clean_local.ply",
                              work / "cloud" / "cloud_local.ply") if p.exists()), None)
    if cloud is not None:
        obj = import_ply(cloud, "Scan points")
        report["points_file"] = f"{cloud.parent.name}/{cloud.name}"
        mat = colour_material("Scan points colour", colour_attribute(obj))
        points_modifier(obj, mat, POINT_RADIUS)
        report["points"] = len(obj.data.vertices)
    mesh = work / "mesh" / "mesh_local.ply"
    if mesh.exists():
        obj = import_ply(mesh, "Scan mesh")
        # Photo colours already contain the light, so they are shown unlit. A scan without
        # photos (grey laser intensity) needs real lighting, or its shape is invisible.
        lit = not photo_coloured(work)
        obj.data.materials.append(colour_material("Scan mesh colour", colour_attribute(obj),
                                                  emission=not lit))
        if lit and not any(o.type == "LIGHT" for o in bpy.data.objects):
            sun = bpy.data.objects.new("Scan sun", bpy.data.lights.new("Scan sun", "SUN"))
            sun.data.energy = 3.0
            sun.rotation_euler = (0.9, 0.2, 0.6)
            bpy.context.scene.collection.objects.link(sun)
        report["mesh_faces"] = len(obj.data.polygons)
    textured = work / "textured" / "mesh_textured.obj"
    if textured.exists():
        before = set(bpy.data.objects)
        bpy.ops.wm.obj_import(filepath=str(textured), forward_axis="Y", up_axis="Z")
        new = [o for o in bpy.data.objects if o not in before]
        if new:
            tobj = new[0]
            tobj.name = "Scan mesh textured"
            for slot in tobj.material_slots:  # photo colours: show unlit, like the cloud
                unlit_image_material(slot.material)
            report["textured_faces"] = len(tobj.data.polygons)
            plain = bpy.data.objects.get("Scan mesh")
            if plain is not None:  # keep it, but hidden, so the two do not overlap
                plain.hide_set(True)
                plain.hide_render = True
    splat = choose_splat(work)
    if splat is not None:
        obj = import_ply(splat, f"Scan splats {splat.parent.name}/{splat.stem}")
        move = splat_transform(work, splat)
        if move is not None:
            from mathutils import Matrix
            obj.matrix_world = Matrix(move)
            report["splat_moved_by"] = move_name(work)
        report["splats"] = f"{splat.parent.name}/{splat.name} ({obj.type})"
    # where the local metres sit in the world: export/placement.json (3DEP or GNSS, whichever
    # the pipeline chose), else georeference/ (GNSS); stored on the scene for reference
    for src in (work / "export" / "placement.json", work / "georeference" / "transform.json"):
        if src.exists():
            t = json.loads(src.read_text())
            scene = bpy.context.scene
            scene["scan_local_origin_utm"] = t["local_origin_utm"]
            scene["scan_utm_epsg"] = t["utm_epsg"] or 0
            scene["scan_placement"] = t.get("source", "gnss")
            if "correction_utm" in t:
                scene["scan_correction_utm"] = [v for row in t["correction_utm"] for v in row]
            break
    set_clipping()
    # The scan's colours are already what the camera saw; Blender's default view transform
    # (AgX) would dim them. Standard shows them as captured.
    bpy.context.scene.view_settings.view_transform = "Standard"
    bpy.context.scene.unit_settings.system = "IMPERIAL"  # display in feet; data stay metres
    bpy.context.scene.unit_settings.length_unit = "FEET"
    print("import_scan:", json.dumps(report))
    return report


def choose_splat(work: Path):
    """The one splat file to import (see the module notes), or None."""
    asked = after_dashes()[1] if len(after_dashes()) > 1 else SPLAT_FILE
    if asked:
        if asked.lower() == "none":
            return None
        p = Path(asked) if Path(asked).is_absolute() else work / asked
        if not p.exists():
            raise RuntimeError(f"SPLAT_FILE not found: {p}")
        return p
    choice = work / "splat_choice.txt"
    if choice.exists():
        parts = choice.read_text().split()
        if parts and (work / parts[0]).exists():
            return work / parts[0]
    done = []
    for d in work.glob("splats*"):
        try:
            done.append(d / json.loads((d / "DONE.json").read_text())["ply"])
        except Exception:
            continue
    done = [p for p in done if p.exists()]
    if not done:
        return None
    best = max(done, key=lambda p: (p.parent / "DONE.json").stat().st_mtime)
    trimmed = best.with_name(best.stem + "_trimmed.ply")
    return trimmed if trimmed.exists() else best


def move_name(work: Path):
    choice = work / "splat_choice.txt"
    parts = choice.read_text().split() if choice.exists() else []
    return parts[1] if len(parts) > 1 else None


def splat_transform(work: Path, splat: Path):
    """The 4x4 from splat_choice.txt, if the chosen splat is the one it names."""
    choice = work / "splat_choice.txt"
    parts = choice.read_text().split() if choice.exists() else []
    if len(parts) < 2 or (work / parts[0]).resolve() != splat.resolve():
        return None
    import numpy as np
    return np.load(work / parts[1]).tolist()


def unlit_image_material(mat):
    """Rewire an imported OBJ material so its image texture drives an Emission shader."""
    if mat is None or not mat.use_nodes:
        return
    nt = mat.node_tree
    img = next((n for n in nt.nodes if n.type == "TEX_IMAGE"), None)
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if img is None or out is None:
        return
    em = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(img.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs[0], out.inputs["Surface"])


def photo_coloured(work: Path) -> bool:
    """True if the cloud was coloured from photos (the RayStudio path), False if it came in as
    an existing point cloud with intensity only (ingest_pointcloud writes 'input')."""
    done = work / "cloud" / "DONE.json"
    try:
        return "input" not in json.loads(done.read_text())
    except Exception:
        return True


def run(work: Path):
    """Check the folder, import, and report the outcome as a message (never raises)."""
    work = Path(str(work).rstrip("\\/"))
    found = [p for p in ("clean/cloud_clean_local.ply", "cloud/cloud_local.ply",
                         "mesh/mesh_local.ply") if (work / p).exists()]
    try:
        has_splats = choose_splat(work) is not None
    except RuntimeError as exc:
        tell(str(exc), "ERROR")
        return None
    if not found and not has_splats:
        tell(f"Nothing to import in:\n{work}\nChoose the folder that holds cloud/ and mesh/ "
             "(for Courtyard: ...\\data\\courtyard\\derived).", "ERROR")
        return None
    try:
        report = import_scan(work)
    except Exception as exc:  # report, don't crash Blender
        tell(f"Import failed: {exc}", "ERROR")
        return None
    tell("Imported: " + ", ".join(f"{k} {v}" for k, v in report.items()))
    return report


class SCAN_OT_import_folder(bpy.types.Operator):
    """Import a scan pipeline work folder (cloud, mesh, splats)"""
    bl_idname = "scan.import_folder"
    bl_label = "Import scan folder"

    directory: bpy.props.StringProperty(subtype="DIR_PATH")

    def execute(self, context):
        run(Path(self.directory))
        return {"FINISHED"}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}


def main():
    folder = given_dir()
    if folder is not None:
        return run(folder)
    if not hasattr(bpy.types, "SCAN_OT_import_folder"):
        bpy.utils.register_class(SCAN_OT_import_folder)
    if bpy.app.background:
        tell("No folder given. Headless use: blender -b --python import_scan.py -- <folder>",
             "ERROR")
        return None
    bpy.ops.scan.import_folder("INVOKE_DEFAULT")
    return None


if __name__ == "__main__":
    main()
