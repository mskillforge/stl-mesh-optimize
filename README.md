# stl-mesh-optimize

An [Agent Skill](https://github.com/anthropics/skills) for reducing, repairing and converting industrial STL/OBJ meshes with headless Blender — with quality gates that stop silent geometry corruption.

## What it does

- **Decimate** triangle counts by ratio or to a target face budget, with automatic fallback (collapse → planar → restricted) when a pass fails quality gates
- **Verify** mesh health: triangle count, bounding box, watertight/manifold status, degenerate faces, UV and material preservation
- **Convert** between STL / GLB / OBJ for web viewers, cloud rendering and 3D printing pipelines
- **Quality-gated**: every pass is re-measured against the original — volume deviation, bounding-box drift, non-manifold counts — and rolled back if it corrupts the part

## Why

Naive `bpy.ops.object.modifier_apply` decimation silently breaks industrial parts: flipped normals on closed solids, exploded bounding boxes on thin-wall castings, non-manifold edges that kill slicers and web viewers. This skill encodes the fight-tested ordering (triangulate before measuring, collapse-then-planar, per-pass gates) so the AI does it right the first time.

## Install

Copy the `stl-mesh-optimize/` folder into your agent's skills directory:

- Claude Code / OpenCode: `~/.claude/skills/` (project: `.claude/skills/`)
- Codex CLI and other agents: your agent's skills folder

Requires [Blender](https://www.blender.org/download/) 3.x+ on PATH (or set `BLENDER_BIN`).

## Usage

Just ask your agent:

> "Reduce this STL to under 50k triangles for the web viewer"
> "Convert pump_housing.stl to GLB and check it's watertight"
> "This mesh is 400MB, make it usable"

The skill runs `scripts/reduce_stl.py` and `scripts/verify_stl.py` headlessly via `blender --background --python`.

## License

MIT — see [LICENSE](LICENSE).
