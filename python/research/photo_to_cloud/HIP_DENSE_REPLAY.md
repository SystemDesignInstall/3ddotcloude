# Native COLMAP dense replay (AMD HIP research)

This is a research CLI for an existing COLMAP undistorted workspace. It does not repeat feature extraction, matching, or camera alignment. It uses the official COLMAP PatchMatch and fusion implementation, not a new stereo algorithm.

Use a trusted native executable with working HIP support for the target AMD GPU. COLMAP 4.2 release notes document HIP PatchMatch. See https://colmap.github.io/install.html for build requirements and GPU architecture selection (gfx1100 for RDNA3). A working Windows binary is not provided here; actual runtime and driver compatibility remain to be verified.

Example from the photo_to_cloud directory:

```powershell
python hip_dense_replay.py --workspace "D:/scan/dense_workspace" --output "D:/scan-hip-test" --colmap "D:/tools/colmap.exe" --gpu-index 0 --max-image-size 1600 --threads 16 --iterations 5
```

The input workspace must contain images, sparse, stereo/patch-match.cfg and stereo/fusion.cfg. A private copy is made, excluding previous depth maps and normals. The separate output contains dense.ply and report.json. The report identifies input bytes, executable hash, requested settings, preparation, PatchMatch and fusion time separately, point count and output hash. Geometric consistency is enabled by default; --photometric explicitly selects the other route. The input frame is retained; scale is not certified. A successful process and non-empty PLY are not proof that HIP ran. Record real device/runtime logs and utilization independently.

Compare against the existing portable_dense.py OpenMVS CPU route using the same camera solution. These are different dense algorithms: compare quality, coverage and geometric error as well as time; matching image size alone does not ensure equivalent quality. For repeatability use the same input snapshot and settings for repeated runs. No automatic GPU selection, Windows package integration, native binary redistribution or new dependencies. Mock-runner tests cover isolation, input identity, cancellation and failure; native runtime, real capture and performance remain open.

Before production adoption: verify exact COLMAP build/version, RX 7900 XTX runtime and driver, independent scene accuracy, texture workflow, cancellation and recovery on Windows. Do not declare a speedup or mark the GPU verified without evidence.
