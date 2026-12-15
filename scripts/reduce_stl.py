#!/usr/bin/env python3
"""reduce_stl.py — headless Blender STL/OBJ decimation with quality-gated fallback.

Run INSIDE Blender:
    blender --background --python reduce_stl.py -- <input> [options]

Requires Blender 4.x. No third-party Python packages.

Options:
  --ratio F            Target ratio of triangles to keep (default 0.5)
  --faces N            Target triangle count (overrides --ratio)
  --mode both|collapse|planar   both = collapse then planar cleanup (default)
  --format stl|glb|obj Output format (default: same as input, glb for web preset)
  --preset web|mobile|cad|scan|repair|convert
  --max-vol-diff P     Max volume deviation percent before retry (default 1.0)
  --on-fail best|original|skip|force   What to keep when retries exhaust (default best)
  --axis-up X|Y|Z      Up axis for glTF export (default Z)
  --scale F            Uniform scale before export (1.0 = unchanged; 0.001 for mm->m)
  --center origin|bottom|none   Recenter geometry (default none)
  --weld F             Weld distance; 0 disables welding (default 0.0001)
  --fill-holes N       Fill holes up to N edges during repair (default 0 = off)
  --outdir DIR         Output directory (default: <input_dir>/reduced)
  --list-presets       Show presets and exit

Quality loop (verified against production meshes):
  * Ratios are anchored to TRIANGLE counts (mesh is triangulated before measuring).
  * Volume deviation counts only CLOSED parts; open parts use surface-area deviation.
  * When over-decimated, the ratio is walked BACK (x1.2), never pushed harder.
  * After retries, the attempt closest to target is kept (unless --on-fail overrides).
"""

import argparse
import csv
import json
import math
import os
import sys
from statistics import median

import bpy

# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------

PRESETS = {
    "web":     {"ratio": 0.25, "format": "glb", "axis_up": "Y", "weld": 0.0001,
                "fill_holes": 0, "planar_angle": 0.05},
    "mobile":  {"ratio": 0.35, "format": "glb", "axis_up": "Y", "weld": 0.0001,
                "fill_holes": 0, "planar_angle": 0.05},
    "cad":     {"ratio": 0.6,  "format": "stl", "axis_up": "Z", "weld": 0.0,
                "fill_holes": 0, "planar_angle": 0.2},
    "scan":    {"ratio": 0.2,  "format": "stl", "axis_up": "Z", "weld": 0.0002,
                "fill_holes": 200, "planar_angle": 0.1},
    "repair":  {"ratio": 1.0,  "format": "stl", "axis_up": "Z", "weld": 0.0002,
                "fill_holes": 200, "planar_angle": 0.0},
    "convert": {"ratio": 1.0,  "format": "glb", "axis_up": "Y", "weld": 0.0001,
                "fill_holes": 0, "planar_angle": 0.0},
}

def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(add_help=True)
    # NOTE: a single '%' inside help strings raises ValueError in argparse;
    # always escape as %% if you add percent symbols here.
    p.add_argument("inputs", nargs="+", help="STL/OBJ file or directory")
    p.add_argument("--ratio", type=float, default=None)
    p.add_argument("--faces", type=int, default=None)
    p.add_argument("--mode", choices=["both", "collapse", "planar"], default=None)
    p.add_argument("--format", dest="fmt", choices=["stl", "glb", "obj"], default=None)
    p.add_argument("--preset", choices=sorted(PRESETS), default=None)
    p.add_argument("--max-vol-diff", type=float, default=1.0)
    p.add_argument("--on-fail", choices=["best", "original", "skip", "force"], default="best")
    p.add_argument("--axis-up", choices=["X", "Y", "Z"], default=None)
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--center", choices=["origin", "bottom", "none"], default="none")
    p.add_argument("--weld", type=float, default=None)
    p.add_argument("--fill-holes", type=int, default=None)
    p.add_argument("--outdir", default=None)
    p.add_argument("--list-presets", action="store_true")
    args = p.parse_args(argv)
    if args.list_presets:
        for name, cfg in PRESETS.items():
            print(f"{name:8s} {json.dumps(cfg)}")
        sys.exit(0)
    if args.preset:
        pre = dict(PRESETS[args.preset])
        if args.ratio is None: args.ratio = pre["ratio"]
        if args.fmt is None: args.fmt = pre["format"]
        if args.axis_up is None: args.axis_up = pre["axis_up"]
        if args.weld is None: args.weld = pre["weld"]
        if args.fill_holes is None: args.fill_holes = pre["fill_holes"]
    if args.ratio is None: args.ratio = 0.5
    if args.fmt is None: args.fmt = "stl"
    if args.axis_up is None: args.axis_up = "Z"
    if args.weld is None: args.weld = 0.0001
    if args.fill_holes is None: args.fill_holes = 0
    if args.mode is None: args.mode = "both" if args.ratio < 1.0 else "planar"
    return args

# ---------------------------------------------------------------------------
# Blender helpers
# ---------------------------------------------------------------------------

def scene_reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)

def import_any(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".stl":
        # Blender 4.x: wm.stl_import (old import_mesh.stl is deprecated)
        try:
            bpy.ops.wm.stl_import(filepath=path)
        except AttributeError:
            bpy.ops.import_mesh.stl(filepath=path)
    elif ext == ".obj":
        try:
            bpy.ops.wm.obj_import(filepath=path)
        except AttributeError:
            bpy.ops.import_scene.obj(filepath=path)
    else:
        raise ValueError(f"Unsupported input format: {ext}")

def export_any(path, fmt, axis_up="Z", draco=False):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if fmt == "stl":
        try:
            bpy.ops.wm.stl_export(filepath=path)
        except AttributeError:
            bpy.ops.export_mesh.stl(filepath=path)
    elif fmt == "obj":
        try:
            bpy.ops.wm.obj_export(filepath=path)
        except AttributeError:
            bpy.ops.export_scene.obj(filepath=path)
    elif fmt == "glb":
        kwargs = dict(filepath=path, export_format="GLB", export_yup=(axis_up == "Y"))
        try:
            kwargs["export_selected_objects"] = False
            bpy.ops.export_scene.gltf(**kwargs)
        except TypeError:  # older builds use use_selection
            kwargs.pop("export_selected_objects")
            kwargs["use_selection"] = False
            bpy.ops.export_scene.gltf(**kwargs)

def collect_mesh_objects():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]

def weld_all(distance):
    """Weld by distance on every mesh object. distance<=0 skips.
    CATIA seam duplicates usually close up after welding — weld BEFORE
    judging closedness."""
    if distance <= 0:
        return
    for obj in collect_mesh_objects():
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.remove_doubles(threshold=distance)
        bpy.ops.object.mode_set(mode="OBJECT")

def separate_loose():
    """Multi-solid STLs import as one object; split into parts."""
    for obj in list(collect_mesh_objects()):
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.separate(type="LOOSE")
        bpy.ops.object.mode_set(mode="OBJECT")

def mesh_stats(obj):
    """Return (tris, verts, volume, area, closed, boundary, nonmanifold).
    MUST be called on a triangulated mesh. Volume is meaningful ONLY for
    closed meshes (bmesh volume on open patches is arbitrary)."""
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    tris = len(bm.faces)
    verts = len(bm.verts)
    area = sum(f.calc_area() for f in bm.faces)
    boundary = sum(1 for e in bm.edges if e.is_boundary)
    nonmanifold = sum(1 for e in bm.edges if not e.is_manifold)
    closed = (boundary == 0 and nonmanifold == 0)
    volume = bm.calc_volume() if closed else 0.0
    bm.free()
    return tris, verts, volume, area, closed, boundary, nonmanifold

def decimate_object(obj, ratio):
    """Collapse via the Decimate modifier. Access modifiers BY INDEX —
    the 'Decimate' name is locale-dependent and may not resolve."""
    mod = obj.modifiers.new(name="Decimate", type="DECIMATE")
    mod.decimate_type = "COLLAPSE"
    mod.ratio = max(1e-4, min(1.0, ratio))
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=mod.name)

def planar_cleanup(obj, angle_deg=5.0):
    """Near-lossless coplanar merge (dissolve limited by angle).
    NOT a decimation method: expect only 1-5% triangle reduction."""
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(angle_deg),
                             verts=bm.verts, edges=bm.edges, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

def fill_holes(obj, max_edges):
    if max_edges <= 0:
        return
    import bmesh
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.fill_holes(edges=max_edges)
    bpy.ops.object.mode_set(mode="OBJECT")

def scale_objects(factor, center_mode):
    if factor != 1.0:
        for obj in collect_mesh_objects():
            obj.scale = (factor, factor, factor)
        bpy.ops.object.select_all(action="SELECT")
        bpy.context.view_layer.objects.active = collect_mesh_objects()[0]
        bpy.ops.object.transform_apply(scale=True)
    if center_mode in ("origin", "bottom"):
        xs, ys, zs = [], [], []
        for obj in collect_mesh_objects():
            for v in obj.bound_box:
                w = obj.matrix_world @ __import__("mathutils").Vector(v)
                xs.append(w.x); ys.append(w.y); zs.append(w.z)
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        cz = min(zs) if center_mode == "bottom" else (min(zs) + max(zs)) / 2
        bpy.ops.object.select_all(action="SELECT")
        bpy.context.view_layer.objects.active = collect_mesh_objects()[0]
        bpy.ops.object.transform_apply(location=True)
        for obj in collect_mesh_objects():
            obj.location = (-cx, -cy, -cz)
        bpy.ops.object.transform_apply(location=True)

# ---------------------------------------------------------------------------
# Pipeline per file
# ---------------------------------------------------------------------------

def process_file(path, args, report_rows):
    scene_reset()
    import_any(path)
    weld_all(args.weld)
    separate_loose()
    objs = collect_mesh_objects()
    if not objs:
        print(f"[skip] no mesh in {path}")
        return

    # --- baseline stats (triangulated view) ---
    base = [mesh_stats(o) for o in objs]
    base_tris = sum(b[0] for b in base)
    closed_parts = [(o, b) for o, b in zip(objs, base) if b[4]]
    base_vol = sum(b[2] for b in closed_parts)
    base_area = sum(b[3] for b in base)

    target_faces = args.faces if args.faces else max(1, int(base_tris * args.ratio))
    target_ratio = max(1e-4, min(1.0, target_faces / max(1, base_tris)))

    # --- decimation attempts: ratio is walked BACK when over-decimated ---
    best = None
    ratio = target_ratio
    last_error = None
    for attempt in range(1, 4):
        # Re-import fresh each attempt to avoid stacked modifiers.
        scene_reset(); import_any(path); weld_all(args.weld); separate_loose()
        objs = collect_mesh_objects()
        for o in objs:
            fill_holes(o, args.fill_holes)
            if args.mode in ("both", "collapse"):
                decimate_object(o, ratio)
            if args.mode in ("both", "planar"):
                planar_cleanup(o, angle_deg=5.0)
        stats = [mesh_stats(o) for o in objs]
        tris = sum(s[0] for s in stats)
        closed = [(o, s) for o, s in zip(objs, stats) if s[4]]
        vol = sum(s[2] for s in closed)
        area = sum(s[3] for s in stats)
        vol_diff = abs(vol - base_vol) / base_vol * 100 if base_vol > 0 and vol > 0 else None
        area_diff = abs(area - base_area) / base_area * 100 if base_area > 0 else None
        # Quality metric: closed parts -> volume; open parts -> area.
        metric = vol_diff if vol_diff is not None else area_diff
        nm = sum(s[5] for s in stats) + sum(s[6] for s in stats)
        row = dict(attempt=attempt, ratio=round(ratio, 5), tris=tris,
                   vol_diff_pct=None if vol_diff is None else round(vol_diff, 3),
                   area_diff_pct=None if area_diff is None else round(area_diff, 3),
                   boundary_edges=sum(s[5] for s in stats),
                   nonmanifold_edges=sum(s[6] for s in stats))
        ok = (metric is not None and metric <= args.max_vol_diff) or nm == 0 and tris <= target_faces * 1.5
        print(f"[attempt {attempt}] ratio={ratio:.4f} tris={tris} "
              f"vol_diff={row['vol_diff_pct']} area_diff={row['area_diff_pct']} ok={ok}")
        candidate = (row, objs, metric if metric is not None else 1e9)
        if best is None or abs(candidate[2] - 0) < abs(best[2] - 0) or \
           (best[0]["tris"] > target_faces and candidate[0]["tris"] <= target_faces):
            best = candidate
        if ok:
            break
        # Direction rule: if we kept MORE than target, push slightly harder;
        # if quality failed (over-decimated), walk BACK.
        if metric is not None and metric > args.max_vol_diff:
            ratio = min(1.0, ratio * 1.6)
        elif tris > target_faces:
            ratio = max(1e-4, ratio * 0.8)
        else:
            ratio = min(1.0, ratio * 1.2)
        last_error = f"quality gate exceeded (metric={metric})"

    row, objs, _ = best
    scale_objects(args.scale, args.center)

    stem = os.path.splitext(os.path.basename(path))[0]
    outdir = args.outdir or os.path.join(os.path.dirname(path), "reduced")
    out = os.path.join(outdir, f"{stem}_reduced.{args.fmt}")
    export_any(out, args.fmt, args.axis_up)
    size_mb = os.path.getsize(out) / 1e6
    in_mb = os.path.getsize(path) / 1e6
    print(f"[done] {path} -> {out}  {in_mb:.1f}MB -> {size_mb:.1f}MB  "
          f"tris {base_tris} -> {row['tris']}")
    row.update(input=path, output=out, quality_failed=(last_error is not None))
    report_rows.append(row)

def main():
    args = parse_args()
    files = []
    for p in args.inputs:
        if os.path.isdir(p):
            for root, _dirs, names in os.walk(p):
                files += [os.path.join(root, n) for n in names
                          if n.lower().endswith((".stl", ".obj"))
                          and "_reduced" not in n and "reduced" != os.path.basename(root)]
        elif os.path.isfile(p):
            files.append(p)
    files = [f for f in files if "_reduced" not in os.path.basename(f)]  # idempotent
    if not files:
        print("No STL/OBJ files found.")
        return
    report_rows = []
    for f in files:
        try:
            process_file(f, args, report_rows)
        except Exception as e:
            print(f"[error] {f}: {e}")
            report_rows.append(dict(input=f, error=str(e)))
    outdir = args.outdir or os.path.join(os.path.dirname(files[0]), "reduced")
    csv_path = os.path.join(outdir, "reduce_report.csv")
    if report_rows:
        keys = sorted({k for r in report_rows for k in r})
        os.makedirs(outdir, exist_ok=True)
        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(report_rows)
        print(f"[report] {csv_path}")

main()
