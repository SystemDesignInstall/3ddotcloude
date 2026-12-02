# Research: robust registration of independently reconstructed sessions

This is an original NumPy control-point estimator, not a Quatro or Multi-Mapcher implementation. Upstream Quatro README recommends the ROS-free TEASER++ integration and declares CC BY-NC-SA 4.0 for the original code. Multi-Mapcher is GPL-3.0-only and requires per-session LiDAR data, trajectories and intra-session constraints (rejects odometry-only graphs); it is not an arbitrary PLY merger. See https://github.com/url-kaist/Quatro and https://github.com/url-kaist/multi-mapcher. Do not copy upstream source or bundle until licensing and applicability are resolved.

## Run (Python 3.11+, NumPy)

From this directory:
```powershell
python -m pip install numpy==2.3.5
python -m unittest -v test_control_registration
python control_registration.py controls.json transform.json --threshold 0.02 --estimate-scale
```

Example controls.json (source and target are independently named local coordinate systems; array rows are corresponding physical points):
```json
{
  "source_frame": "room_A",
  "target_frame": "room_B",
  "source_xyz": [[0,0,0],[1,0,0],[0,1,0],[0,0,1]],
  "target_xyz": [[5,0,0],[7,0,0],[5,2,0],[5,0,2]]
}
```

Use at least four distinct noncoplanar points, preferably 8–20 distributed over the overlap, with extra independent validation points. Threshold is in target coordinates (0.02 means 2 cm only if target coordinates are meters). Use rigid SE3 by default for calibrated metric clouds; opt in to positive uniform scale Sim3 for independent SfM models. No reflection is allowed. Deterministic seeded RANSAC and SVD refit require at least 75% inliers by default. Output is a proposed source-to-target transform and residual report, not accepted spatial truth. Report includes control file SHA-256, frame IDs, matrix convention, scale, rotation, translation, inlier indices and RMSE. Existing output is not overwritten.

## Test evidence

Linux NumPy 2.3.5: six unittest cases passed; CLI produced report and refused overwrite. Synthetic 20 controls with four outliers recovered 2.5 scale and 16 inliers, RMSE approximately 4.69e-15 target units. This is floating-point synthetic evidence, not survey accuracy. Coplanar controls are deliberately rejected in this research implementation; no covariance estimate or independent validation is computed. Extreme units and noisy or nearly degenerate geometry need further testing. No actual PLY loading, transformation, automatic matching, ICP, merging, GTSAM or Windows GUI integration is implemented here.

## Next engineering gates

1. Add immutable cloud input/output adapter: validate PLY schemas, preserve colors and rotate normals, never overwrite original cloud, track source hashes and coordinate frames.
2. Add independent bidirectional overlap / distance QC and optional ICP refinement after initial alignment; reject low overlap and repetitive structure ambiguity.
3. Evaluate full 6-DoF TEASER++ versus gravity-aligned Quatro mode on suitable metric LiDAR datasets. Never assume a shared vertical axis or metric scale for unaligned photogrammetry.
4. Multi-session: keep Sim3 or SE3 model explicit, use GTSAM with verified compatible constraints, not arbitrary conversion from Sim3 to SE3. Retain separate local maps and immutable map revisions; require independent constraints and graph quality gates.
