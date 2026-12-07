"""Native acceptance experiment: two isolated reference queues, one global refinement.

Both workers run on the SAME CI machine. This proves native sharding and
geometric consistency, not a physical LAN throughput or speedup result.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from dense_comparison import compare_points, read_dense_xyz
from initial_depth_refine import MAX_LOG, native_reuse_log, validate_reuse
from depth_checkpoint import camera_ids, inspect_dmap
from generate_test_images import generate
from portable_dense import canonical, sha_file
from reconstruct import executable, reconstruct


def execute(command, cwd, log, *, expect_success=True):
    started = time.monotonic()
    with log.open("xb") as stream:
        process = subprocess.run([str(x) for x in command], cwd=cwd,
                                 stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    text = log.read_text(encoding="utf-8", errors="replace")
    if expect_success != (process.returncode == 0):
        print(text[-12000:], flush=True)
        raise RuntimeError(f"Unexpected native exit code {process.returncode}: {log.name}")
    return round(time.monotonic()-started,3), text


def native_densifier_text(work):
    # Native Windows builds can leave redirected stdout empty. OpenMVS keeps
    # a separate file log in this fresh working directory.
    log = native_reuse_log(work)
    if log.stat().st_size > MAX_LOG:
        raise ValueError("Native log exceeded limit")
    return log.read_text(encoding="utf-8", errors="replace")


def validate_shard_log(work, captured, group):
    native = native_densifier_text(work)
    queue = re.findall(r"Spatial reference queue: (\d+) images\b", native)
    if queue != [str(len(group))]:
        raise ValueError(f"{work.name}: native queue sizes {queue}; expected {len(group)}")
    if any("Spatial cached initial depth-map:" in text for text in (native, captured)):
        raise ValueError(f"{work.name}: a fresh shard unexpectedly reused an existing map")


def collect_maps(folder, assigned, all_ids):
    result = {}
    for path in folder.glob("*.dmap"):
        metadata = inspect_dmap(path)
        key = metadata["camera_id"]
        if key in result or key not in assigned or not set(metadata["neighbor_ids"]) <= all_ids:
            raise ValueError("Unexpected or duplicate reference map")
        result[key] = (path, metadata, sha_file(path,lambda:None))
    if set(result) != set(assigned):
        raise ValueError(f"Incomplete assigned camera set: {sorted(result)} vs {sorted(assigned)}")
    return result


def acceptance(engine, root):
    root = root.resolve()
    root.mkdir(parents=True,exist_ok=False)
    densifier = executable(engine, "DensifyPointCloud")
    interface = executable(engine, "InterfaceCOLMAP")
    images = root/"images"
    generate(images)
    baseline_dir = root/"monolithic"
    # This first reconstruction supplies the shared calibrated workspace only.
    # Its densifier defaults are not the timed comparison baseline.
    seed_started = time.monotonic()
    reconstruct(images,baseline_dir,"dense-cpu",4,engine)
    seed_seconds = round(time.monotonic()-seed_started,3)
    workspace = baseline_dir/"dense_workspace"
    ids = camera_ids(workspace)
    ordered = sorted(ids)
    if len(ordered) < 4:
        raise ValueError("Need at least four registered cameras")
    groups = [ordered[::2],ordered[1::2]]
    common = ["--resolution-level","2","--min-resolution","320","--max-resolution","1280",
              "--postprocess-dmaps","0","--remove-dmaps","0"]

    def prepare(name):
        work = root/name
        work.mkdir()
        # Copy entire calibrated workspace to exercise independent worker paths.
        own = work/"workspace"
        shutil.copytree(workspace,own)
        scene = work/"scene.mvs"
        execute([interface,"-i",own,"-o",scene,"--image-folder",own/"images","--max-threads","2"],
                work,work/"interface.log")
        if not scene.is_file():
            raise ValueError("Missing native scene")
        return work,scene

    # Fresh monolithic reference with the same workspace, native build,
    # profile, postprocessing, geometric iterations and total CPU threads.
    mono_started = time.monotonic()
    mono_dir, mono_scene = prepare("reference")
    mono_prepare_seconds = round(time.monotonic()-mono_started,3)
    mono_seconds, mono_log = execute([densifier,"-i",mono_scene,"-o",mono_dir/"dense.mvs",
        "--max-threads","4",*common,"--fusion-mode","0","--geometric-iters","2"],
        mono_dir,mono_dir/"dense.log")
    if any("Spatial cached initial depth-map:" in text
           for text in (native_densifier_text(mono_dir), mono_log)):
        raise ValueError("Fresh monolithic baseline reused an initial depth map")
    mono_wall_seconds = round(time.monotonic()-mono_started,3)

    def shard(index):
        group = groups[index]
        work,scene = prepare(f"shard-{index}")
        elapsed,log = execute([densifier,"-i",scene,"-o",work/"depth.mvs","--max-threads","2",*common,
                    "--fusion-mode","1","--geometric-iters","0","--spatial-reference-ids",*group],
                    work,work/"depth.log")
        validate_shard_log(work,log,group)
        return collect_maps(work,set(group),ids),elapsed

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        shards = list(pool.map(shard,range(2)))
    parallel_seconds = round(time.monotonic()-started,3)
    coordinator_started = time.monotonic()
    fused_dir,scene = prepare("coordinator")
    coordinator_prepare_seconds = round(time.monotonic()-coordinator_started,3)
    copy_started = time.monotonic()
    maps = {}
    for entries,_ in shards:
        for key,(path,metadata,digest) in entries.items():
            if key in maps:
                raise ValueError("Duplicate reference map across workers")
            target = fused_dir/path.name
            with target.open("xb") as stream:
                copied = sha_file(path,lambda:None,stream)
            if copied != digest or inspect_dmap(target) != metadata:
                raise ValueError("Reference map changed during collection")
            maps[key] = {"size":digest["size"],"sha256":digest["sha256"]}
    if set(maps) != ids:
        raise ValueError("Global initial depth barrier not satisfied")
    copy_seconds = round(time.monotonic()-copy_started,3)
    elapsed,log = execute([densifier,"-i",scene,"-o",fused_dir/"dense.mvs","--max-threads","4",*common,
                         "--fusion-mode","0","--geometric-iters","2"],fused_dir,fused_dir/"fusion.log")
    reused = validate_reuse(native_reuse_log(fused_dir),ids)
    collect_maps(fused_dir,ids,ids)
    distributed_wall_seconds = round(time.monotonic()-started,3)
    qc = compare_points(read_dense_xyz(mono_dir/"dense.ply"),read_dense_xyz(fused_dir/"dense.ply"))

    # Wrong camera IDs and unsupported geometric sharding must fail natively.
    invalid_dir,invalid_scene = prepare("negative")
    execute([densifier,"-i",invalid_scene,"-o",invalid_dir/"invalid.mvs","--max-threads","2",*common,
             "--fusion-mode","1","--geometric-iters","0","--spatial-reference-ids",4294967294],
            invalid_dir,invalid_dir/"unknown-id.log",expect_success=False)
    execute([densifier,"-i",invalid_scene,"-o",invalid_dir/"invalid.mvs","--max-threads","2",*common,
             "--fusion-mode","1","--geometric-iters","1","--spatial-reference-ids",ordered[0]],
            invalid_dir,invalid_dir/"geometric-shard.log",expect_success=False)
    report = {"schema":"spatial.photo.native-shard-acceptance.v1",
              "environment":"two isolated processes on one machine; not LAN",
              "camera_groups":groups,"cached_initial_camera_ids":sorted(reused),
              "initial_map_bytes":sum(entry["size"] for entry in maps.values()),
              "shared_workspace_generation_seconds_excluded":seed_seconds,
              "baseline_dense_seconds":mono_seconds,
              "baseline_preparation_seconds":mono_prepare_seconds,
              "baseline_wall_seconds":mono_wall_seconds,
              "coordinator_preparation_seconds":coordinator_prepare_seconds,
              "local_map_copy_and_validation_seconds":copy_seconds,
              "distributed_wall_seconds_before_qc":distributed_wall_seconds,
              "comparison_settings":{"total_worker_threads":4,"reference_threads":4,
                                     "coordinator_threads":4,"geometric_iterations":2,
                                     "postprocess_dmaps":0,"max_resolution":1280},
              "local_wall_speed_ratio":(round(mono_wall_seconds/distributed_wall_seconds,6)
                                        if distributed_wall_seconds>0 else None),
              "speed_ratio_scope":"same runner, local storage, includes preparation and map collection, excludes QC and shared workspace generation; not LAN speedup",
              "shard_native_seconds":[seconds for _,seconds in shards],
              "parallel_wall_seconds_including_preparation":parallel_seconds,
              "global_refinement_and_fusion_seconds":elapsed,
              "geometry":qc,"negative_tests":"passed"}
    (root/"acceptance.json").write_bytes(canonical(report))
    print(json.dumps(report,indent=2),flush=True)
    if not qc["passed"]:
        raise RuntimeError("Sharded geometry failed same-frame quality gate")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    acceptance(args.engine.resolve(),args.output)
