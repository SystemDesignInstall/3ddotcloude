# CPU performance baseline — RC1

Use the existing photo-to-GLB CPU worker, with the same input directory, installed OpenMVS, quality and exhaustive matching. No feature or matching caches and no LAN pairing. The default 16/24/32 thread sweep runs twice per count, reversing the second round. Keep enough free disk for six full models. Run from a terminal on the target workstation, with no other heavy work.

```bat
SpatialPhotoCloud.exe --benchmark-cpu --images "D:\Photos" --openmvs-dir "D:\OpenMVS\bin" --output "D:\Benchmark-RC1" --threads 16 24 32 --repeats 2 --quality fast
```

Source equivalent: `python benchmark_cpu.py` with the same arguments (from the photo_to_cloud folder, dependencies installed). Supply the directory containing the four OpenMVS executables, not necessarily a bin subfolder. Output directory must not exist; optional `--cancel-file` passes the existing worker cancellation flag. Creating that file requests cancellation. There is no automatic timeout; a hung worker may require operator intervention. Never delete original photos.

Each run retains logs and original worker reports. `sweep.json` exists only after all runs pass the input, engine and settings checks. It reports per-stage medians, registered cameras, reprojection residuals in individual rows, dense points, mesh faces and GLB size; `comparison/benchmark.csv` is the existing comparison format. Missing timings remain null. File hashing before and after runs helps detect changed inputs but does not freeze them, and warms the OS cache; it is not included in the worker timing. No absolute accuracy or automatic speed winner is inferred. Examine quality and repeat variability before selecting defaults. The sweep cannot exercise HIP/OpenCL: the existing full textured model worker is CPU-only. GPU dense replay requires a separate same-workspace experiment with coverage and geometry comparison.

This is an experimental tool, not a measured speedup or a Stable release.
