"""Generate the experimental OpenMVS v2.4.0 initial-reference sharding patch.

Original OpenMVS code: cdcseacave/openMVS, AGPL-3.0-or-later with attribution terms.
This module supplies only the changes; preserve upstream license and notices.
No OpenMVS binaries are built, downloaded or modified by this command.
"""
import argparse
import difflib
import hashlib
from pathlib import Path

UPSTREAM_COMMIT = "58117204c86bbb11a0b25b26a8987676cf11274d"
SPECS = [
  {
    "path": "libs/MVS/Scene.h",
    "blob": "dbdf655bc50c3268cf259ea8454fd1b5995be610",
    "edits": [
      [
        "#include \"Mesh.h\"",
        "#include \"Mesh.h\"\n#include <vector>"
      ],
      [
        "\tbool DenseReconstruction(int nFusionMode=0, bool bCrop2ROI=true, float fBorderROI=0, float fSampleMeshNeighbors=0);",
        "\tbool DenseReconstruction(int nFusionMode=0, bool bCrop2ROI=true, float fBorderROI=0, float fSampleMeshNeighbors=0, const std::vector<uint32_t>& spatialReferenceIDs = {});"
      ],
      [
        "\tbool ComputeDepthMaps(DenseDepthMapData& data);",
        "\tbool ComputeDepthMaps(DenseDepthMapData& data, const std::vector<uint32_t>& spatialReferenceIDs);"
      ]
    ]
  },
  {
    "path": "libs/MVS/SceneDensify.cpp",
    "blob": "4e4bcb461a3b772e5128c27cf37380fe263c4a2b",
    "edits": [
      [
        "#include \"DMapCache.h\"",
        "#include \"DMapCache.h\"\n#include <set>"
      ],
      [
        "bool Scene::DenseReconstruction(int nFusionMode, bool bCrop2ROI, float fBorderROI, float fSampleMeshNeighbors)\n{",
        "bool Scene::DenseReconstruction(int nFusionMode, bool bCrop2ROI, float fBorderROI, float fSampleMeshNeighbors, const std::vector<uint32_t>& spatialReferenceIDs)\n{\n\t// Spatial Platform experimental CPU-only initial depth-map sharding.\n\tif (!spatialReferenceIDs.empty()) {\n\t\tif (nFusionMode != 1 || OPTDENSE::nEstimationGeometricIters != 0 || OPTDENSE::nOptimize != 0 || spatialReferenceIDs.size() > 1024) {\n\t\t\tVERBOSE(\"error: spatial reference selection requires depth-only mode, zero geometric iterations and zero postprocessing\");\n\t\t\treturn false;\n\t\t}\n\t\t#ifdef _USE_CUDA\n\t\tVERBOSE(\"error: spatial reference selection requires a CPU-only OpenMVS build\");\n\t\treturn false;\n\t\t#endif\n\t}"
      ],
      [
        "if (!ComputeDepthMaps(data))",
        "if (!ComputeDepthMaps(data, spatialReferenceIDs))"
      ],
      [
        "bool Scene::ComputeDepthMaps(DenseDepthMapData& data)",
        "bool Scene::ComputeDepthMaps(DenseDepthMapData& data, const std::vector<uint32_t>& spatialReferenceIDs)"
      ],
      [
        "\t#ifdef _USE_CUDA\n\t// initialize CUDA\n\tif (SEACAVE::CUDA::desiredDeviceID >= -1 && data.nFusionMode >= 0) {",
        "\t// All cameras have already been loaded and their neighbors selected.\n\t// Filter ONLY the reference-image event queue, using global image IDs.\n\t// The complete scene and neighbor camera indices remain unchanged.\n\tif (!spatialReferenceIDs.empty()) {\n\t\tstd::set<uint32_t> requested(spatialReferenceIDs.begin(), spatialReferenceIDs.end());\n\t\tif (requested.size() != spatialReferenceIDs.size() || !data.neighborsMap.IsEmpty()) {\n\t\t\tVERBOSE(\"error: invalid spatial reference selection\");\n\t\t\treturn false;\n\t\t}\n\t\tIIndexArr selected;\n\t\tfor (IIndex idx: data.images) {\n\t\t\tif (requested.erase(images[idx].ID))\n\t\t\t\tselected.Insert(idx);\n\t\t}\n\t\tif (!requested.empty() || selected.IsEmpty()) {\n\t\t\tVERBOSE(\"error: spatial reference IDs missing or have no usable neighbors\");\n\t\t\treturn false;\n\t\t}\n\t\tdata.images.CopyOf(selected);\n\t\tVERBOSE(\"Spatial reference queue: %u images\", (unsigned)data.images.GetSize());\n\t}\n\n\t#ifdef _USE_CUDA\n\t// initialize CUDA\n\tif (SEACAVE::CUDA::desiredDeviceID >= -1 && data.nFusionMode >= 0) {"
      ],
      [
        "// try to load already compute depth-map for this image\n\t\t\tif (depthmapComputed && data.nFusionMode >= 0) {",
        "// try to load already compute depth-map for this image\n\t\t\tif (depthmapComputed && data.nFusionMode >= 0) {\n\t\t\t\tVERBOSE(\"Spatial cached initial depth-map: %u\", (unsigned)data.scene.images[idx].ID);"
      ]
    ]
  },
  {
    "path": "apps/DensifyPointCloud/DensifyPointCloud.cpp",
    "blob": "033d5d23d74c57eab9532f947b1a680814f26c34",
    "edits": [
      [
        "int nFusionMode;\nunsigned nNormalizeCoordinates;",
        "int nFusionMode;\nstd::vector<uint32_t> spatialReferenceIDs;\nunsigned nNormalizeCoordinates;"
      ],
      [
        "\t\t(\"help,h\", \"produce this help message\")",
        "\t\t(\"help,h\", \"produce this help message\")\n\t\t(\"spatial-reference-ids\", boost::program_options::value<std::vector<uint32_t>>(&OPT::spatialReferenceIDs)->multitoken(), \"experimental CPU-only global reference image IDs for initial depth maps (max 1024)\")"
      ],
      [
        "\tScene scene(OPT::nMaxThreads);",
        "\tif (!OPT::spatialReferenceIDs.empty() &&\n\t\t(OPT::nFusionMode != 1 || OPTDENSE::nEstimationGeometricIters != 0 || OPTDENSE::nOptimize != 0 ||\n\t\t OPT::nNormalizeCoordinates != 0 || OPT::fMaxSubsceneArea != 0)) {\n\t\tVERBOSE(\"error: spatial reference selection requires an unchanged full scene and initial depth-only mode\");\n\t\treturn EXIT_FAILURE;\n\t}\n\n\tScene scene(OPT::nMaxThreads);"
      ],
      [
        "\t\tif (!scene.DenseReconstruction(OPT::nFusionMode, OPT::bCrop2ROI, OPT::fBorderROI, OPT::fSampleMeshNeighbors)) {\n\t\t\tif (ABS(OPT::nFusionMode) != 1)",
        "\t\tif (!scene.DenseReconstruction(OPT::nFusionMode, OPT::bCrop2ROI, OPT::fBorderROI, OPT::fSampleMeshNeighbors, OPT::spatialReferenceIDs)) {\n\t\t\tif (!OPT::spatialReferenceIDs.empty() || ABS(OPT::nFusionMode) != 1)"
      ]
    ]
  }
]


def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data,
                        usedforsecurity=False).hexdigest()


def apply_edits(text, edits):
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError("Upstream source anchor missing or ambiguous")
        text = text.replace(old, new, 1)
    return text


def build_patch(source):
    lines = []
    for spec in SPECS:
        path = source / spec["path"]
        data = path.read_bytes()
        # Git on Windows can use CRLF working trees. The pinned blobs are LF.
        data = data.replace(b"\r\n", b"\n")
        if git_blob(data) != spec["blob"]:
            raise ValueError(f"Unrecognized upstream source: {spec['path']}")
        original = data.decode("utf-8")
        modified = apply_edits(original, spec["edits"])
        lines.extend(difflib.unified_diff(original.splitlines(keepends=True),
                                         modified.splitlines(keepends=True),
                                         fromfile="a/" + spec["path"], tofile="b/" + spec["path"]))
    return "".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        patch = build_patch(args.source)
        with args.output.open("xb") as stream:
            stream.write(patch.encode("utf-8"))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Patch generation failed: {exc}\n")
    print(f"Generated {args.output}. Inspect it and run git apply --check before applying.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
