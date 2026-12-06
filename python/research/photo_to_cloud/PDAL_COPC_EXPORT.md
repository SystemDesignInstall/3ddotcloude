# PDAL COPC export (research)

Upstream: https://github.com/PDAL/PDAL
Writer options: https://pdal.io/en/stable/stages/writers.copc.html

Use a trusted native PDAL CLI with readers.las and writers.copc. No automatic download or bundled binary. From the photo_to_cloud directory:

```powershell
python pdal_copc_export.py --input "D:/scan/cloud.las" --output "D:/scan/cloud.copc.laz" --pdal "D:/tools/pdal.exe" --threads 16
```

Initial scope is LAS 1.4 / LAZ point formats 6, 7 and 8 only. The output is a separate indexed compressed representation. No decimation or reprojection is requested. Input is not overwritten. The pipeline requests forwarding of header fields and extra dimensions; the adapter rejects changes to point count, point format, dimension names, coordinate scales and offsets, bounding box (within very small floating-point tolerance), and projection VLR bytes. This is intentionally conservative: even semantically equivalent rewritten CRS metadata may be rejected.

The check only inspects headers and regular VLRs, not point values, EVLR contents or the COPC hierarchy. Matching metadata does not prove coordinate, RGB, extra attribute, CRS or engineering accuracy equivalence. No whole-cloud allocation by the Python header inspector; PDAL itself may require substantial memory. The JSON report on stdout contains hashes, input/output metadata and timing, not a metric certificate.

Before production adoption, pin the PDAL distribution, run native conversion and full COPC decoding, compare all point records and CRS including EVLRs, test real large clouds and memory use, review licensing, add PLY conversion with explicit precision, and connect a COPC-capable viewer. Potree uses its own format; COPC support is not implied by this adapter. Mock-runner tests exercise contracts and real LAS input headers but not native COPC output. Desktop entry point: Clouds → Export LAS/LAZ → COPC. Select external PDAL; the app saves cloud.copc.laz and report.json in a fresh directory. Frozen packaging remains subject to combined CI.
