# Spatial Photo Cloud — combined research preview

Integrates PR #23 (SIFT/MambaGlue evaluation source), #24 (video keyframes), #25 (control/automatic registration, PLY merge and cleanup) on a separate branch. Main and previous Windows packages remain unchanged. No new engineering-grade spatial truth is claimed.

## Desktop workflow

1. **Импорт видео…**: select ordinary perspective MP4/MOV/AVI/MKV and parent output directory. The worker extracts selected sharp frames into a new directory, then populates the photo input field. Inspect the photos, choose reconstruction settings and build the cloud manually. No stitched spherical Insta360/INSV support; no true timestamps for VFR; no AIM-SLAM runtime.
2. **Объединить PLY…**: choose source A and reference B. Select automatic registration (known relative scale) or a previously generated transform JSON for A → B. Provide target-unit distance threshold and minimum bidirectional overlap. Automatic mode requires sufficiently similar sampling density and overlap. The new directory includes transform.json (automatic mode) and merge/merged.ply + report.json. Open the result in the existing viewer; verify independently. Imported control reports require operator-confirmed frame identities; auto reports are bound to input hashes.
3. **Очистить PLY…**: choose cloud, optional voxel size and radius filter. Exact XYZ duplicates are removed, retained vertex attributes copied; no voxel averaging. Set both fields to zero for exact deduplication only. Output cleaned.ply and report.json in a new directory.
4. The Stop button terminates the isolated research worker; incomplete files can remain. Do not treat files without the appropriate completion manifest/report as finished results. Source files are not overwritten.
5. Existing photo, CPU/OpenCL/HIP reconstruction, Poisson mesh and OpenMVS texturing paths remain. Merged cloud does not carry updated camera poses or texture workspace; photo texturing of a merged mesh is not supported as a validated workflow.

All these new operations are CPU-based. MambaGlue remains an optional source-only experiment (see MATCHER_BENCHMARK.md); no Torch, Mamba, model weights, CUDA or upstream KAIST code are bundled. Automatic unknown-scale estimation, PLY ASCII, multi-session pose graph, semantic filtering and distributed computation are not added.

## Build and verification

On Windows run build-windows.ps1 from python/research/photo_to_cloud (standard CPython x64 3.12 recommended for first preview). It installs pinned SciPy and headless OpenCV; uses PyInstaller; runs source tests, existing GUI and viewer smoke checks and frozen research worker tests. CI workflow Photo Cloud Windows test package also exercises original reconstruction, external OpenMVS, cancellation, CR2 import and packaged research operations before publishing the archive. Do not distribute as a stable release before successful Windows checks. Additional libraries' bundled notices and licenses require review before commercial distribution.

Local Linux verification: 41/41 tests passed for copied, previously verified research modules plus new worker and headless UI tests; new source worker, worker test, UI helper and UI test blob hashes checked against the locally tested files. This is not a full app/GUI/Windows run. Windows packaging and real-scene accuracy remain unverified. MambaGlue was not run and is not included in the 41 tests.

Acceptance requires actual Windows EXE build and all CI tests, interactive GUI checks, real perspective video, two overlapping independently reconstructed PLY clouds with known scale, independent distance checks, preservation of original inputs, and a license/dependency inventory. Check output with thin features before using cleanup. Do not use the example settings as an engineering tolerance.
