"""Research-only pair benchmark; does not modify COLMAP, .spx or input images.

Install separately: pip install numpy opencv-python
Optional: install upstream MambaGlue and its tested torch/Mamba environment.
Run: python matcher_benchmark.py --backend sift a.jpg b.jpg
Run: python matcher_benchmark.py --backend both --device cuda a.jpg b.jpg
Run: python matcher_benchmark.py --self-test
JSON is written to stdout; errors return nonzero. No implicit GPU/CPU fallback.
"""
import argparse
import hashlib
import json
import platform
import sys
import time
from pathlib import Path

import cv2
import numpy as np


def read_image(path):
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Cannot decode {path}")
    return image


def sift_pair(a, b, limit):
    detector = cv2.SIFT_create(nfeatures=limit)
    ka, da = detector.detectAndCompute(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), None)
    kb, db = detector.detectAndCompute(cv2.cvtColor(b, cv2.COLOR_BGR2GRAY), None)
    if da is None or db is None or min(len(da), len(db)) < 2:
        return np.empty((0, 2)), np.empty((0, 2)), len(ka), len(kb)
    bf = cv2.BFMatcher(cv2.NORM_L2)
    def ratio_matches(x, y):
        return {p[0].queryIdx: p[0].trainIdx for p in bf.knnMatch(x, y, k=2)
                if len(p) == 2 and p[0].distance < 0.8 * p[1].distance}
    forward, reverse = ratio_matches(da, db), ratio_matches(db, da)
    pairs = [(i, j) for i, j in forward.items() if reverse.get(j) == i]
    return (np.asarray([ka[i].pt for i, j in pairs]).reshape(-1, 2),
            np.asarray([kb[j].pt for i, j in pairs]).reshape(-1, 2), len(ka), len(kb))


def mamba_backend(device, limit):
    import torch
    from mambaglue import MambaGlue, SuperPoint, match_pair
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("Requested GPU runtime is unavailable; no fallback")
    extractor = SuperPoint(max_num_keypoints=limit).eval().to(device)
    matcher = MambaGlue(features="superpoint").eval().to(device)
    def run(a, b):
        def tensor(image):
            rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            return torch.from_numpy(rgb).permute(2, 0, 1).float().div(255).to(device)
        with torch.inference_mode():
            fa, fb, result = match_pair(extractor, matcher, tensor(a), tensor(b))
        pa = fa["keypoints"].detach().cpu().numpy()
        pb = fb["keypoints"].detach().cpu().numpy()
        ij = result["matches"].detach().cpu().numpy()
        if (ij.ndim != 2 or ij.shape[1] != 2 or not np.issubdtype(ij.dtype, np.integer)
                or np.any(ij < 0) or np.any(ij[:, 0] >= len(pa))
                or np.any(ij[:, 1] >= len(pb))):
            raise ValueError("Invalid upstream match indices")
        return pa[ij[:, 0]], pb[ij[:, 1]], len(pa), len(pb)
    return run, {"torch": torch.__version__, "hip": torch.version.hip,
                 "cuda": torch.version.cuda, "device": device,
                 "gpu": torch.cuda.get_device_name(0) if device == "cuda" else None}


def geometric_metrics(pa, pb, threshold):
    pa, pb = np.asarray(pa, np.float64), np.asarray(pb, np.float64)
    if pa.shape != pb.shape or pa.ndim != 2 or pa.shape[1] != 2:
        raise ValueError("Malformed correspondence arrays")
    if not np.isfinite(pa).all() or not np.isfinite(pb).all():
        raise ValueError("Non-finite correspondences")
    n = len(pa)
    result = {"matches": n, "inliers": 0, "inlier_ratio": 0.0,
              "geometry_status": "insufficient_matches"}
    if n < 8:
        return result
    cv2.setRNGSeed(42)
    f, mask = cv2.findFundamentalMat(pa, pb, cv2.FM_RANSAC, threshold, 0.999, 10000)
    if f is None or f.shape != (3, 3) or mask is None or mask.size != n or not np.isfinite(f).all():
        result["geometry_status"] = "fit_failed"
        return result
    count = int(np.count_nonzero(mask))
    result.update(inliers=count, inlier_ratio=count / n,
                  geometry_status="fit_estimated" if count >= 8 else "fit_failed")
    return result


def self_test():
    rng = np.random.default_rng(42)
    xyz = rng.uniform([-2, -1, 3], [2, 1, 8], (100, 3))
    def project(p):
        return p[:, :2] / p[:, 2:] * 500 + [320, 240]
    a, b = project(xyz), project(xyz + [0.5, 0.1, 0.0])
    assert geometric_metrics(a, b, 1.0)["inliers"] >= 95
    assert geometric_metrics(a[:4], b[:4], 1.0)["geometry_status"] == "insufficient_matches"
    try:
        geometric_metrics(a * np.nan, b, 1.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Nonfinite input accepted")
    blank = np.zeros((128, 128, 3), np.uint8)
    p, q, _, _ = sift_pair(blank, blank, 128)
    assert p.shape == q.shape == (0, 2)
    noise = rng.integers(0, 256, (384, 384, 3), dtype=np.uint8)
    p, q, _, _ = sift_pair(noise, noise, 512)
    assert len(p) > 10 and np.allclose(p, q)
    return {"self_test": "passed", "checks": 5, "mambaglue_tested": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="*", type=Path, help="Consecutive pairs: a b c d ...")
    parser.add_argument("--backend", choices=["sift", "mambaglue", "both"], default="sift")
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--max-keypoints", type=int, default=2048)
    parser.add_argument("--ransac-px", type=float, default=1.5)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test()))
        return 0
    if not args.images or len(args.images) % 2:
        parser.error("Supply one or more complete image pairs")
    if args.max_keypoints < 8 or not np.isfinite(args.ransac_px) or args.ransac_px <= 0:
        parser.error("Invalid keypoint limit or RANSAC threshold")
    report = {"schema": "spatial.research.matcher-benchmark.v1",
              "platform": platform.platform(), "opencv": cv2.__version__,
              "numpy": np.__version__, "settings": {"max_keypoints": args.max_keypoints,
              "ransac_px": args.ransac_px, "seed": 42}, "backends": {}, "pairs": []}
    backends = ["sift", "mambaglue"] if args.backend == "both" else [args.backend]
    runners = {}
    failed = False
    for name in backends:
        start = time.perf_counter()
        try:
            if name == "sift":
                runner, meta = lambda a, b: sift_pair(a, b, args.max_keypoints), {"device": "cpu"}
            else:
                runner, meta = mamba_backend(args.device, args.max_keypoints)
            runners[name] = runner
            report["backends"][name] = dict(meta, status="ready", setup_seconds=time.perf_counter()-start)
        except Exception as exc:
            failed = True
            report["backends"][name] = {"status": "unavailable", "error": str(exc)}
    for left, right in zip(args.images[::2], args.images[1::2]):
        pair = {"paths": [str(left), str(right)], "results": {}}
        report["pairs"].append(pair)
        try:
            a, b = read_image(left), read_image(right)
            pair["sha256"] = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (left, right)]
            pair["dimensions_wh"] = [[a.shape[1], a.shape[0]], [b.shape[1], b.shape[0]]]
        except Exception as exc:
            pair["input_error"] = str(exc)
            failed = True
            continue
        for name, run in runners.items():
            try:
                start = time.perf_counter()
                pa, pb, na, nb = run(a, b)
                elapsed = time.perf_counter() - start
                pair["results"][name] = dict(geometric_metrics(pa, pb, args.ransac_px),
                    status="completed", extraction_matching_seconds=elapsed, keypoints=[na, nb])
            except Exception as exc:
                pair["results"][name] = {"status": "error", "error": str(exc)}
                failed = True
    print(json.dumps(report, indent=2, allow_nan=False))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
