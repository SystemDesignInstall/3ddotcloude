# URL-KAIST evaluation — phase 1

This research harness is deliberately independent of the production COLMAP adapter and the Windows Photo Cloud executable. It does not import neural types into Core and never writes to the original images or COLMAP database.

## Run

In an isolated Python environment:
```powershell
python -m pip install numpy opencv-python
python matcher_benchmark.py --self-test
python matcher_benchmark.py --backend sift "a.jpg" "b.jpg" "c.jpg" "d.jpg" > sift-report.json
```

For MambaGlue, follow https://github.com/url-kaist/MambaGlue in a separate supported Linux/CUDA environment. Install and audit the upstream model weights independently. No automatic dependency or checkpoint installation is added to Photo Cloud.
```bash
python matcher_benchmark.py --backend both --device cuda a.jpg b.jpg c.jpg d.jpg > comparison.json
```

The SIFT baseline uses OpenCV bidirectional ratio matching, not the exact COLMAP matcher. MambaGlue uses SuperPoint, so this compares complete feature+matcher pipelines, not just matchers. The reported time includes extraction and matching but excludes image decoding, setup and geometric verification; the first pair may include runtime warm-up. CPU and CUDA timings are not directly comparable hardware results. A fundamental-matrix fit is a diagnostic only, not evidence of valid camera pose, metric accuracy or reconstruction completeness; planar/low-parallax/repeated structures can yield misleading fits. No silent fallback when an optional backend fails.

## Release gate

- Run identical real image pairs on Windows AMD and a supported reference machine; include indoor low-texture, repetitive structure and wide-baseline cases.
- Record exact upstream Git revisions, model weight hashes, licenses, driver versions, peak VRAM/RAM and repeated warm/cold timing outside the harness.
- Compare to actual COLMAP with identical image sets: registered images, connected components, tracks, reprojection errors, known-distance checks and wall-clock reconstruction time. Verify geometric matches before triangulation.
- Do not use MambaGlue in production until hardware, correctness and licensing are verified. The published README notes that the SfM integration and final published checkpoint are not yet available; CUDA/ROCm parity is unproven.
- The current phase adds only the evaluation harness, not a reconstruction backend or new Windows release.

## Subsequent isolated evaluation tracks

1. AIM-SLAM: image sequence to poses/depth/points; evaluate scale, drift, memory and usable frame selection against existing COLMAP.
2. Quatro and Multi-Mapcher: evaluate metric SE(3) registration, overlap and pose graph constraints; compare TEASER++/Open3D and retain independent session artifacts.
3. Patchwork++ and ERASOR2: evaluate LiDAR ground segmentation and dynamic object removal; do not assume indoor RGB-only clouds carry scan history or sensor viewpoints.
4. Only after these gates, consider experimental adapters with immutable output artifacts and provenance. Review code and model/data licenses separately; process isolation alone does not remove license obligations.
