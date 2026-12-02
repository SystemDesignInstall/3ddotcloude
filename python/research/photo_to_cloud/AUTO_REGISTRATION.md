# Experimental automatic registration

This is an original NumPy/SciPy CPU prototype, not FPFH, Open3D, Quatro, TEASER++ or Multi-Mapcher. Local distance signatures use distances to the 12 nearest neighbors; reciprocal descriptor matching with a ratio test proposes pairs. Four-point RANSAC and a proper rigid SVD fit estimate a transform, followed by point-to-point ICP. Refinement is reverted if either direction's overlap decreases. The report remains a proposal, not accepted spatial truth.

Python 3.11+ with numpy and scipy (tested on Linux: 2.3.5 and 1.17.0, respectively).
```powershell
python -m pip install numpy==2.3.5 scipy==1.17.0
python -m unittest -v test_auto_registration test_control_registration test_merge_clouds
python auto_registration.py source.ply target.ply transform.json --source-frame A --target-frame B --distance 0.02 --min-overlap 0.3
python merge_clouds.py source.ply target.ply transform.json result --source-frame A --target-frame B --distance 0.02 --min-overlap 0.3
```
Thresholds are examples in target units, not engineering acceptance criteria. Use --source-scale only if independently known; default 1.0 assumes common scale. This algorithm does not estimate unknown relative scale. The output transform is bound to the exact input file hashes; merge rejects mismatched inputs and repeats geometry QC. Both input clouds remain unchanged.

Limits: binary PLY only, similar sampling density required, sparse/randomly sampled descriptor keypoints may miss correspondences, repeated/planar surfaces can be ambiguous or rejected. No guarantee of global optimum, no independent pose check, no real scan validation. ICP may get trapped in a local minimum. Overlap is sampled nearest-neighbor geometry, not an engineering accuracy certificate. Default point limit five million per input; large clouds not benchmarked. No deduplication, GUI, GICP, Open3D/TEASER++ adapter, or canonical artifact integration yet. Open3D unavailable in local test runtime.

Local evidence: 21/21 unittest cases passed including six new auto-registration tests; two synthetic 800-point clouds with 600 exact shared points recovered rotation and translation, overlap 75% both ways; full registration-to-merge test produced 1600 vertices. A small Gaussian-noise test, known 2.5 scale test, unrelated-cloud rejection, invalid inputs, and hash-binding rejection passed. These synthetic tests do not establish robustness on independently sampled photo/LiDAR clouds. Verify real scans with independent measurements and compare FPFH/TEASER++/GICP before production use.
