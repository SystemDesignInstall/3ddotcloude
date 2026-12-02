# Research: PLY merge using a proposed control-point transform

Python 3.11+; tested locally in Linux with NumPy 2.3.5 and SciPy 1.17.0. Separate from packaged Photo Cloud dependencies.
```powershell
python -m pip install numpy==2.3.5 scipy==1.17.0
python -m unittest -v test_control_registration test_merge_clouds
python control_registration.py controls.json transform.json --threshold 0.02 --estimate-scale
python merge_clouds.py source.ply target.ply transform.json result --source-frame A --target-frame B --distance 0.02 --min-overlap 0.3
```
Frame names must match the transform report. Controls and thresholds must be in the actual respective coordinate systems; 0.02 means 2 cm only when the target units are meters. Values shown are examples, not engineering acceptance criteria. The operator must establish which input corresponds to each frame and choose suitable thresholds.

Result is a new directory containing merged.ply and report.json. The latter is the completion marker; on failure after writing starts, a partial directory can remain without the final report. Never treat it as a valid result. No input overwrite. Hashes of both clouds and transform are recorded and rechecked. The output uses the target frame, double precision XYZ, target points first, transformed source points second; RGB and matching scalar vertex attributes are retained and source normals are rotated. Target SpatialPhotoCloud metric/axis comments are copied as hints, not independently verified. Other metadata is not copied. Custom directional or tensor attributes are not transformed; do not use with such schemas.

Binary little/big endian PLY only, vertex-only scalar fields with matching names and types. ASCII, faces and mismatched vertex schemas are rejected. Default point limit: five million per input; adjustable with --point-limit, not a memory guarantee. Both clouds and nearest-neighbor trees are loaded in RAM. Query samples up to 100000 per direction; full opposite cloud searched. Minimum overlap must be satisfied in BOTH directions, which can reject legitimate strongly unequal scan coverage. No point deduplication, ICP, automatic matching, camera pose updates, texture fusion, or canonical artifact commit. Nearest-neighbor overlap can be high on incorrect repetitive surfaces: human inspection and independent control measurements remain required.

## Evidence
- 9/9 merge unit tests passed locally, including correct coordinates, colors, normals, source immutability, endian support, schema mismatch, truncated file, reflection, frame mismatch, no overwrite and low overlap.
- End-to-end CLI test on two synthetic 100000-point clouds with 70000 shared positions, float32 XYZ, known 2.5 scale and rotation: control_registration.py report consumed successfully; overlap 0.7 both directions, 200000 output vertices, inlier nearest-neighbor RMSE approximately 2.07e-7 target units. Observed Linux wall times including process startup: registration 1.25s, merge 3.662s. Not a real-scan performance or survey accuracy claim.
- Published code/test blob hashes matched local test files.

Next: automatic correspondence generation and robust global registration (Open3D/TEASER++ evaluation), then optional ICP refinement with independent QC; integrate UI only after Windows tests, full-size real datasets and attribute/coordinate contract verification. No upstream Quatro/Multi-Mapcher source incorporated.
