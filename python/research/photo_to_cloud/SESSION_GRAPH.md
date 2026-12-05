# Research: multi-session graph planning

Standalone CPU/NumPy prototype. This is not GTSAM or Multi-Mapcher. Given previously proposed pairwise transforms bound to exact source/target cloud bytes, it builds a deterministic anchor-rooted spanning tree and checks every edge for consistency with the composed transforms. A disconnected graph or contradictory cycle is rejected, not optimized or silently repaired. The anchor stays fixed. Up to 100 session IDs; this is a graph size guard, not a reconstruction or memory benchmark.

Run from this directory:
```powershell
python -m unittest -v test_session_graph
python session_graph.py sessions.json proposed_graph.json
```

Example input (reports must already exist and match each pair's SHA-256):
```json
{
  "schema": "spatial.research.session-graph-input.v1",
  "clouds": {"A":"a.ply", "B":"b.ply", "C":"c.ply"},
  "anchor":"A",
  "constraints":[
    {"source":"B","target":"A","report":"b-to-a.json"},
    {"source":"C","target":"B","report":"c-to-b.json"},
    {"source":"C","target":"A","report":"c-to-a.json"}
  ],
  "tolerances":{"translation_limit":0.02,"rotation_limit_deg":0.5,"log_scale_limit":0.01}
}
```
Paths are relative to the manifest. Example tolerances are illustrative only; translation is measured in anchor units, not meters unless independently calibrated. Translation discrepancy compares local origins, not maximum point displacement. Scale discrepancy is absolute difference of log scales. A zero-cycle tree has no redundant checks; its edges cannot be considered independently validated. Cycle consistency does not prove correct geometry. Output is a new JSON with proposed session-to-anchor transforms, input/constraint hashes, cycle count and residuals. The module does not open PLY geometry, search pair candidates, repeat overlap QC, optimize poses, publish a merged PLY or modify the canonical project. No GUI or frozen worker integration yet. Existing desktop and main unchanged.

Local Linux NumPy 2.3.5: 6 unit tests passed (triangle with scales 2.5 and 0.4, inverse chain, disconnected graph, inconsistent cycles in translation/rotation/scale, duplicate/reflection rejection, provenance and overwrite refusal). Byte-only fixture for provenance; not a real PLY reconstruction test.

Next gates: verify actual pairwise overlap, identify bridge edges without redundancy, optimize explicit SE3/Sim3 constraints with an appropriate solver and uncertainty model, export transformed vertex data with attributes and immutable provenance, and test real independent scans. Do not equate this graph planner with a globally optimized solution.
