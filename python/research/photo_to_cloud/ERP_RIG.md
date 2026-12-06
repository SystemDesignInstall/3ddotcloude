# Virtual rig export for COLMAP (research preview)

From **Видео 360°…**, select No to export an existing ERP extraction manifest. Or run:

```powershell
python research_worker.py erp-rig prepared/manifest.json rig_result --window 3
```

This is dataset preparation, not feature extraction, database configuration or reconstruction. Uses the documented COLMAP rig layout: https://colmap.github.io/rigs.html and https://colmap.github.io/database.html. Output images/<direction>/frame_000000000.jpg etc., rig_config.json, pairs.txt, rig_report.json. Six virtual PINHOLE cameras with known rotations; front defines rig frame. Invert ERP-from-camera rotation for cam_from_rig, write quaternion in wxyz, zero translations. Convert OpenCV zero-based pixel-center coordinates to COLMAP half-pixel convention. All views in a group share one center. At least 2 groups, at most 1000; no absolute scale. Rig config can be loaded by read_rig_config. Downstream must configure one camera per folder and apply rig to database before matching, hold virtual intrinsics and extrinsics fixed, avoid same-frame triangulation; not automatically executed yet. Pair list proposes all 36 cross-view combinations for each group pair within 1–10 subsequent groups; no within-group pair, no loop discovery, no proof of overlap. Window default 3.

Requires validated extraction manifest and six views per group; checks known calibration, group order, relative names, SHA-256 and decoded dimensions. Copies exact JPEG bytes to new sibling/other directory, not inside input extraction. Report binds manifest, config, pairs and copied images. No report if failure; partial new directory may remain. No automatic import into ordinary photo pipeline. No raw INSV or real capture validation.

Local Linux: 6 new exporter tests and 5 extraction tests passed (11/11), including 5 groups, 30 images, 144 unique cross-group pairs at window=1, correct inverse rotations and pixel center, invalid calibration, missing views, changed bytes, unexpected paths and output isolation. Local pycolmap unavailable. Added worker integration test that checks config parsing with pinned pycolmap in source/frozen Windows CI; results pending. Actual database application and SfM remain subsequent work.
