# Curation lessons

## Previs/precombine patches (Necessity 2.0.2, 2026-10-13)
- A previs patch that ships its own `Plugin.cdx` and `Plugin - Geometry.csg` is tied to its exact master list and order. A list must not use a re-saved or master-pruned copy of it; ship the patch exactly as built.
- Symptom in crash logs: `BSPackedCombinedSharedGeomDataExtra` / `BGSCombinedCellGeometryDB::LoadTask` with a precombined node name like `0000DCFB_0A82376A_OC`. Check which loaded plugin last overrides that cell's XCRI and whether its CDX/CSG pair belongs to it.
- Load a mod's PRP patch directly after `prp.esp` and before anything else that overrides the same cells' precombine data.

## Plugin structure checks worth adding to `inspect-game`
- Reject plugins with top-level `DIAL`, `INFO` or `SCEN` groups (flattened quest children). Wrye Bash reports these as "Bad Top GRUP type".
