# Research video import (not AIM-SLAM)

Upstream https://github.com/url-kaist/aim-slam currently contains a code-release announcement, not a runnable implementation. This standalone OpenCV heuristic is our own interim tool; it does not estimate poses, depth or parallax, and is not an implementation of the AIM-SLAM paper.

## Windows / Linux (Python 3.11+)

In an isolated environment, install numpy and opencv-python (tested locally on Linux with OpenCV 4.13.0 and numpy 2.3.5).
```powershell
python -m pip install numpy opencv-python
python -m unittest -v test_video_keyframes
python video_keyframes.py "D:\capture\walk.mp4" "D:\capture\walk_frames"
```
Select walk_frames/images as the image folder in the existing Photo Cloud workflow. Output must be a new directory. No change to source video, existing COLMAP database, C++ Core or Windows EXE.

Selection: sample nominally every 0.25 s; reject low Laplacian variance; skip visually similar frames; after a nominal 2 s gap select the next sharp sampled frame regardless of similarity. Thresholds are adjustable; no guarantee of overlap, minimum frame count or reconstruction success. The saved JPEGs have the decoded resolution. JSON records source SHA-256, frame indices, estimated timestamps, selection reasons, settings, counts and output hashes.

Limitations: nominal FPS timestamps are not true PTS for variable-frame-rate recordings; OpenCV read failure may be indistinguishable from normal EOF, so the manifest does not certify complete decoding. Failed extraction may leave partial output without a final manifest. Frame difference can be affected by exposure, moving objects or pure camera rotation. The blur score is a heuristic, not a calibrated measure of image quality. Ordinary perspective video only; stitched equirectangular panoramas and proprietary INSV need a dedicated spherical camera/media pipeline. No audio, IMU, camera calibration or metric scale inferred. No actual reconstruction is run.

## Acceptance

Synthetic fixture tests: duplicate/blank-frame filtering, image hash integrity, source immutability, no overwrite, invalid parameter/source handling, failure without final manifest. Real footage and Windows codec compatibility still need verification. Compare full reconstruction with uniform frame sampling on the same videos (registered cameras, connected components, inlier tracks, reprojection residuals, wall time, geometric completeness and independently measured scale). Never replace baseline with a heuristic based on frame reduction alone.

AIM-SLAM adapter remains blocked until source, model checkpoints, license and input/output conventions are available. When available, evaluate separately and preserve canonical artifacts and provenance per platform architecture.
