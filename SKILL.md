---
name: stl-mesh-optimize
description: Decimate, lighten and repair STL/OBJ industrial meshes with headless Blender batch processing — triangle-count reduction, quality-gated automatic fallback, watertight-only volume checks, format conversion (STL/GLB/OBJ) and mesh health reports. Use when the user asks to reduce faces / decimate / simplify a mesh, fix an STL that is too large, speed up Web or cloud rendering, convert STL to glb/obj, check non-manifold geometry, or repair broken meshes. Triggers: decimate, mesh optimization, STL too big, model laggy, reduce triangles, lightweight 3D model, web viewer slow, mesh repair, non-manifold, STL to GLB.
license: MIT
version: 1.0.0
metadata:
  category: 3d-tools
---

# STL / Industrial Mesh Decimation and Lightening

Decimate and lighten STL/OBJ meshes using headless Blender (`blender --background --python`).
No third-party Python packages are required — trimesh/pymeshlab/open3d are unnecessary; the
Blender route is the fastest and most robust.

This skill ships two self-contained scripts:

| File | Purpose |
|---|---|
| `scripts/reduce_stl.py` | Core: decimation with quality-gated auto-fallback, repair, planar cleanup, multi-format export, presets |
| `scripts/verify_stl.py` | Health check: face/vertex counts, volume, bounding box, file size, before/after comparison |

## Setup: locating Blender

The scripts never hardcode a path. Resolution order:

1. `BLENDER_PATH` environment variable
2. `blender` on PATH
3. Common install locations (Windows: `C:\Program Files\Blender Foundation\Blender 4.x\blender.exe`; macOS: `/Applications/Blender.app/Contents/MacOS/Blender`; Linux: `/usr/bin/blender`, `/snap/bin/blender`)

If not found, tell the user to install Blender 4.x and set `BLENDER_PATH`.

## Command templates

```bash
# Reduce to 30% of triangles
blender --background --python scripts/reduce_stl.py -- model.stl --ratio 0.3

# Web preset: 20k faces, Y-up, GLB + Draco
blender --background --python scripts/reduce_stl.py -- model.stl --preset web --faces 20000 --axis-up Y

# Near-lossless planar cleanup (NOT a decimation method)
blender --background --python scripts/reduce_stl.py -- model.stl --mode planar --angle 1.0 --keep-boundary

# Verify result against original
blender --background --python scripts/verify_stl.py -- model.stl out/model_reduced.stl
```

## Parameter precedence

CLI flags > presets > built-in defaults. Presets: `web` / `mobile` / `cad` / `scan` / `repair` / `convert` (`--list-presets`).

## Selection rules

- **True decimation** (triangle output) → `--mode both` (default: **collapse first, then planar merge**) or `--mode collapse --ratio 0.3`.
- `--mode planar` is **near-lossless cleanup** (removes coplanar fragments / merges vertices), not decimation — triangle count typically drops only 1–5%.
- Assembly models (production lines, workbenches) → moving parts 70% / fixed 35% / internal 10% differentiated ratios (pass per-part ratios or split first).
- Castings / scan data / curved tanks → `--preset scan` or `--mode collapse --ratio 0.2` with hole filling.
- Web / cloud rendering / pixel streaming → `--preset web --faces N --axis-up Y`, GLB + Draco, another 5–10× size reduction.
- Assemblies → `--weld 0` so parts don't get welded together; consider per-part processing.
- Units in mm → `--scale 0.001`; placement → `--center origin|bottom`.
- ASCII STL (common from CATIA): import into Blender is extremely slow — convert to binary first (see Extensions).

## Quality control (automatic)

- `--max-vol-diff 1.0`: if volume deviation exceeds 1%, the script automatically relaxes decimation strength and retries (default 3 attempts, ×1.6 each).
- `--on-fail best|original|skip|force`: what to do when retries still exceed the threshold. Default `best` (keep the result with the smallest deviation).
- Report CSV includes `vol_diff_pct`, `boundary_edges`, `nonmanifold_edges`, `attempts`, `quality_failed`.
- Verdict: **deviation <1% excellent, >2% over-decimated**. `verify_stl.py` compares bounding boxes — change should be <0.1%. Non-manifold edges >0 → run `--preset repair` first.

## Hard-won pitfalls (read before modifying the scripts)

Each of these was verified against real production meshes. They will bite you again if ignored:

1. **Collapse-then-planar order is mandatory.** Planar merging produces n-gons whose face counts look artificially low; collapse ratios computed on polygon counts spring back massively after triangulation — asking for 35% retention actually outputs 60%+; planar alone removes ~1%. Correct order: **collapse first (pure triangle space, predictable ratios), then planar cleanup**. All ratio semantics must be anchored to "triangle count after triangulation".
2. **Volume metrics must only count closed (watertight) parts.** CATIA/UG assemblies mix in open surface patches; bmesh volume on them is arbitrary and produces huge false deviations (observed false alarms of 36–61%). Real quality for open parts: `area_diff_pct` (surface area works for open meshes too). Also: seam-duplicated vertices from CATIA exports often close up after welding — weld first, then judge closedness.
3. **Triangulate before any quality check.** With n-gons present, face/volume stats don't match the final export; triangulate after decimation, before the quality-fallback decision.
4. **When over-decimated, walk the ratio BACK (×1.2), don't push harder** — and after exhausting retries keep the result closest to target, or you'll fall back to the original mesh.
5. **Small parts skipped by `min_part_faces` must still get planar merging**, or thousands of small bolts kept intact will dominate overall retention (a top contributor to observed 88.6% → 40.9% improvements).
6. **argparse help strings**: a single `%` triggers `ValueError: incomplete format` — write `%%`.
7. **Blender 4.5 API names**: use `wm.stl_import` / `wm.stl_export` (old `import_mesh.stl` is deprecated; add a compatibility fallback). For glTF export try `export_selected_objects` first, fall back to `use_selection` on TypeError.
8. **Modifier names are locale-dependent**: `object.modifiers["Subdivision"]` breaks under non-English UI languages — access by index `modifiers[0]`.
9. **Multi-solid STLs import as one object**: per-part processing needs `bpy.ops.mesh.separate(type='LOOSE')`.
10. **ASCII STL import is extremely slow** (CATIA exports are often ASCII): stream-convert to binary first (753MB → 135MB in ~8s with a streaming converter).
11. **Identical overlapping copies make bad test files**: Blender deletes coincident faces on import, so face counts won't match. Build test files with non-overlapping layouts.
12. **Keep .bat/.cmd launcher files pure ASCII** — non-ASCII paths get mangled by codepage issues.
13. **The output directory and `*_reduced` files are auto-skipped** — scripts are idempotent and safe to re-run.

## Extensions

- **Draco compression**: `export_draco_mesh_compression_enable=True` + `export_draco_mesh_compression_level` (0–10).
- **LOD sets**: run the same model with different `--ratio` values, output `_lod0/_lod1/_lod2`.
- **Batch format conversion**: `--preset convert --format glb`.
