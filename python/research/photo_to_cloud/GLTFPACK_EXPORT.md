# Optional visual GLB optimization (research)

Upstream: https://github.com/zeux/meshoptimizer (MIT).
Use a trusted native gltfpack executable obtained separately. This adapter does not download, ship or install it.

From the photo_to_cloud directory:

```powershell
python gltfpack_export.py --input "D:/scan/model.glb" --output "D:/scan/model-view.glb" --gltfpack "D:/tools/gltfpack.exe"
```

Optional: `--ratio 0.5` requests simplification. Default ratio 1 disables explicit simplification and rejects changed triangle counts. The adapter disables quantization and does not request compression extensions. It preserves the input, refuses existing outputs, checks embedded textures and triangle counts, rejects new required extensions, and prints hashes, size, triangle counts and elapsed time. The output is a **visual derivative**, not a source for engineering measurements. Counts are per mesh definition, not per instance. The existing texture validation is structural, not a full glTF conformance validator.

Desktop entry point: Clouds → Optimize GLB. Select a trusted external executable; the app saves visual.glb and report.json in a fresh result directory. Frozen EXE integration is pending combined CI verification. Mock-based tests cover the adapter contract, not native gltfpack behavior. Before adoption: pin native version and binary provenance, test actual native export on real photo models, compare rendered textures, world-space bounds, geometry error and viewer compatibility, verify cancellation and size/load-time improvement on Windows, review redistribution. Do not promise file size reductions before measurement.
