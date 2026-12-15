#!/usr/bin/env python3
"""verify_stl.py — mesh health check and before/after comparison (headless Blender).

    blender --background --python verify_stl.py -- original.stl reduced.stl
    blender --background --python verify_stl.py -- model.stl          # single file

Prints: triangles, vertices, volume (closed meshes only), surface area,
bounding box + dimensions, boundary/non-manifold edge counts, file size.
With two files: adds delta table and verdicts (<1% volume deviation excellent,
>2% over-decimated; bounding-box change should stay <0.1%).
"""
import os
import sys

import bpy


def stats(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        bpy.ops.wm.stl_import(filepath=path)
    except AttributeError:
        bpy.ops.import_mesh.stl(filepath=path)
    import bmesh
    tris = verts = boundary = nonmanifold = 0
    vol = area = 0.0
    bb_min = [1e30] * 3
    bb_max = [-1e30] * 3
    import mathutils
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        tris += len(bm.faces)
        verts += len(bm.verts)
        area += sum(f.calc_area() for f in bm.faces)
        b = sum(1 for e in bm.edges if e.is_boundary)
        nm = sum(1 for e in bm.edges if not e.is_manifold)
        boundary += b
        nonmanifold += nm
        if b == 0 and nm == 0:
            vol += bm.calc_volume()
        bm.free()
        for corner in obj.bound_box:
            w = obj.matrix_world @ mathutils.Vector(corner)
            for i in range(3):
                bb_min[i] = min(bb_min[i], w[i])
                bb_max[i] = max(bb_max[i], w[i])
    dims = [bb_max[i] - bb_min[i] for i in range(3)]
    size_mb = os.path.getsize(path) / 1e6
    return dict(path=path, tris=tris, verts=verts, volume=vol, area=area,
                boundary=boundary, nonmanifold=nonmanifold,
                bbox_min=[round(v, 4) for v in bb_min],
                bbox_max=[round(v, 4) for v in bb_max],
                dims=[round(v, 4) for v in dims], size_mb=round(size_mb, 2))


def show(s, title):
    print(f"\n--- {title}: {os.path.basename(s['path'])} ---")
    print(f"triangles={s['tris']}  vertices={s['verts']}  size={s['size_mb']}MB")
    print(f"volume={s['volume']:.6f} (closed parts only)  area={s['area']:.6f}")
    print(f"boundary_edges={s['boundary']}  nonmanifold_edges={s['nonmanifold']}")
    print(f"dims(XYZ)={s['dims']}  min={s['bbox_min']}  max={s['bbox_max']}")
    if s["nonmanifold"] > 0:
        print(">> WARNING: non-manifold edges present — run a repair preset first.")


def compare(a, b):
    print("\n================ VERDICT ================")
    tr = b["tris"] / a["tris"] if a["tris"] else 0
    print(f"triangle retention: {tr*100:.1f}%  ({a['tris']} -> {b['tris']})")
    if a["volume"] > 0 and b["volume"] > 0:
        vd = abs(b["volume"] - a["volume"]) / a["volume"] * 100
        print(f"volume deviation: {vd:.2f}%  -> "
              f"{'EXCELLENT (<1%)' if vd < 1 else 'OK (1-2%)' if vd < 2 else 'OVER-DECIMATED (>2%)'}")
    ad = abs(b["area"] - a["area"]) / a["area"] * 100 if a["area"] else 0
    print(f"surface-area deviation: {ad:.2f}%  (use this for open meshes)")
    worst_bb = max(abs(b["bbox_min"][i] - a["bbox_min"][i]) /
                   max(1e-9, a["dims"][i]) if a["dims"][i] else 0 for i in range(3))
    worst_bb = max(worst_bb, max(abs(b["bbox_max"][i] - a["bbox_max"][i]) /
                   max(1e-9, a["dims"][i]) if a["dims"][i] else 0 for i in range(3)))
    print(f"bounding-box max relative shift: {worst_bb*100:.3f}%  -> "
          f"{'OK (<0.1%)' if worst_bb < 0.001 else 'CHECK PLACEMENT'}")


argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if not argv:
    print("usage: verify_stl.py -- <original> [reduced]")
    sys.exit(2)
s1 = stats(argv[0])
show(s1, "ORIGINAL")
if len(argv) > 1:
    s2 = stats(argv[1])
    show(s2, "REDUCED")
    compare(s1, s2)
