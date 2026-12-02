# Research cloud cleanup

Standalone NumPy/SciPy CPU tool, compatible with binary vertex-only PLY from merge_clouds.py. Not Patchwork++ or ERASOR2. No upstream source copied.

From this directory (isolated Python environment, NumPy 2.3.5 and SciPy 1.17.0):
```powershell
python -m pip install numpy==2.3.5 scipy==1.17.0
python -m unittest -v test_clean_cloud test_auto_registration test_control_registration test_merge_clouds
python clean_cloud.py result/merged.ply cleaned --merge-report result/report.json --deduplicate --voxel 0.01
```
All operations are opt-in. First remove exact XYZ duplicates (keep first input record, including its attributes); then optional radius filter counts other points within radius, after exact deduplication if enabled; then optional fixed-origin voxel sampling chooses the original measured point closest to the voxel centroid, preserving all of that point's scalar attributes. No artificial centroid point, no normal or color averaging. A voxel can contain unrelated surfaces; conflicting attributes from discarded points are lost. Radius filtering can delete valid sparse features, so it is off by default. Thresholds are in input units, not meters unless independently calibrated; 0.01 above is an example, not a recommended engineering resolution.

New output directory contains cleaned.ply and report.json. The latter is the completion marker. Partial results may remain if I/O fails. No overwriting; source hash checked again after writing, optional parent merge report hash binding verified against source. Retained fraction must be >= --min-retained (default 0.1); this is a guardrail, not an accuracy guarantee. Existing PLY scalar property names/types and selected records retained, byte order normalized to little endian. SpatialPhotoCloud metric/axis comments retained as hints; other metadata not preserved. No semantic classification, change detection, dynamic-object removal, independent accuracy validation or canonical artifact integration. Default input limit 10 million points, not a memory guarantee; sorting and KD-tree require RAM. No Windows GUI integration.

## Test evidence

Linux: 29/29 unit tests passed (8 new). Exact duplicates, fixed-origin voxel sampling including negative positions, radius outliers, invalid thresholds, minimum retention, big-endian attributes, hash binding, no overwrite and full auto-registration -> merge -> cleanup tested. Synthetic registration of two 800-point sets sharing 600 points yielded 1600 merged records and 1000 retained records after voxel sampling. Separate in-memory selection test (not full CLI): 170100 points, 70000 exact duplicate XYZ removed, 7 further records removed by 0.01-unit voxels, 100093 remaining, about 0.40 seconds locally. This is not a real-scan performance or accuracy benchmark. Published source/test blob hashes matched local tested files.

Next: Windows acceptance, GUI integration, real scans and independent checks of thin features; compare robust global registration alternatives and address unknown relative scale before claiming fully automatic merging.
