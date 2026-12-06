# Open3D statistical cloud cleanup (research)

Upstream: https://github.com/isl-org/Open3D (MIT).
This optional adapter uses the existing cleanup pipeline, retaining original PLY vertex records rather than exporting a lossy Open3D copy. Install the pinned Open3D 0.19.0 in a separate Python 3.12 environment. Existing cleanup works without it.

From this directory, in that environment:

```powershell
python -m pip install -r requirements.txt
python -m pip install open3d==0.19.0
python clean_cloud.py "D:/scan/dense.ply" "D:/scan/cleaned-statistical" --statistical-neighbors 20 --statistical-std-ratio 2 --min-retained 0.85
```

The output is a new directory containing cleaned.ply and report.json. Processing order: optional exact deduplication, optional radius filter, optional statistical filter, optional voxel representative selection. Coordinates, colors, normals and other supported scalar vertex attributes are retained for selected original points. The report identifies the statistical backend, parameters, counts and hashes. Input must be a binary vertex-only PLY supported by merge_clouds.read_ply. Point limit and retention guard still apply. Do not equate retained percentage with measurement accuracy. Statistical filtering may remove thin or sparse valid structures. Evaluate on real scans with reference geometry before enabling by default.

The source and frozen GUI expose a separate statistical cleanup action. The portable EXE does not bundle Open3D. Set up a trusted external interpreter with Python 3.12 and Open3D 0.19.0, e.g.:

```powershell
py -3.12 -m venv D:\tools\spatial-open3d
D:\tools\spatial-open3d\Scripts\python.exe -m pip install open3d==0.19.0
```

Select that python.exe in Hardware → External engines → Open3D Python (or from the statistical cleanup action). The isolated interpreter receives a temporary numeric XYZ array, returns integer indices, and never writes the original PLY. No pickle. The main worker validates indices and retention, writes the original vertex records and report in a new staging directory, then publishes them together. Cancellation is cooperative with a child-process termination attempt and no publication before the final cancellation check. Native Windows/Linux and frozen Windows CI tests are configured; real scan validation is still required. No AMD GPU acceleration claim. Native smoke test is configured on Python 3.12 Windows/Linux; other environments exercise mocked filter contract and normal cleanup. Dependency redistribution and compatibility require acceptance before bundling.
