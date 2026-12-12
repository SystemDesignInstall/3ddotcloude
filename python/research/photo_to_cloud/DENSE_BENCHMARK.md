# RC1 dense-only backend comparison

Run from the existing frozen executable or source `python benchmark_dense.py`:

```bat
SpatialPhotoCloud.exe --benchmark-dense --workspace "D:\Project\dense_workspace" --output "D:\Dense-Compare" --openmvs-dir "D:\OpenMVS\bin" --hip "D:\COLMAP-HIP\bin\colmap.exe" --opencl "D:\COLMAP-CL\bin\colmap.exe" --threads 16 --quality fast
```

HIP and OpenCL are optional individually, but at least one is required. The source must have valid images, sparse model and stereo configs. Only trusted, externally installed native engines; no download or GPU claims. Both GPU replays use photometric stereo and identical requested size/iterations, with the selected COLMAP-CL device validated by its native log. HIP remains unverified. CPU uses existing OpenMVS profile, not identical stereo parameters. No old depth maps copied. CPU and GPU artifacts are retained; comparison.json records per-stage timings and bidirectional overlap, p95, RMSE and point counts without ICP or scaling. Geometry failure is recorded rather than hidden. No metric accuracy or automatic speed winner. Existing binary PLY QC limit is 5 million points per cloud. Use small initial dataset; full geometry may exceed RAM. Repeat the command with a new output directory to assess variability. Cancellation marker is optional; no automatic timeout. The source is not modified. No native AMD testing has been performed for this increment.
