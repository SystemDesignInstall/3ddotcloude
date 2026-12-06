"""Global refinement of a verified initial-depth barrier using patched CPU OpenMVS."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from depth_checkpoint import engine_identity, inspect_dmap, stage_maps, NAME
from initial_depth_shards import BARRIER_SCHEMA, checked_plan, safe_directory, write_report, digest
from portable_dense import (MAX_BYTES, RESULT_SCHEMA, load_manifest, new_destination,
                            publish_directory, sha_file)
from reconstruct import MAX_THREADS, OPENMVS_QUALITY, check_cancel, ply_vertex_count, run_program

REUSE = re.compile(rb"Spatial cached initial depth-map: (\d+)\b")
MAX_LOG = 64 * 1024**2


def validate_barrier(report, plan):
    expected = {"schema":BARRIER_SCHEMA,"plan_id":plan["plan_id"],"job_id":plan["job_id"],
                "quality":plan["quality"],"engine_binaries":plan["engine_binaries"],
                "camera_ids":plan["camera_ids"],"shard_count":len(plan["shards"]),
                "requires_global_refinement":True}
    if any(report.get(k)!=v for k,v in expected.items()) or set(report) != set(expected)|{"maps","initial_map_bytes"}:
        raise ValueError("Initial barrier does not match plan, job or engine")
    maps = report["maps"]
    if not isinstance(maps,dict) or len(maps)!=len(plan["camera_ids"]):
        raise ValueError("Initial barrier has incomplete map inventory")
    total = 0
    for name, entry in maps.items():
        if not NAME.fullmatch(name) or not isinstance(entry,dict):
            raise ValueError("Invalid initial map manifest")
        size = entry.get("size")
        if type(size) is not int or size < 1:
            raise ValueError("Invalid map size")
        total += size
    if total > MAX_BYTES or type(report["initial_map_bytes"]) is not int or total != report["initial_map_bytes"]:
        raise ValueError("Invalid initial barrier byte count")
    return maps


def validate_reuse(log, ids):
    if log.stat().st_size > MAX_LOG:
        raise ValueError("Native log exceeded limit")
    reused = [int(x) for x in REUSE.findall(log.read_bytes())]
    if sorted(reused)!=sorted(ids):
        raise ValueError("Native engine did not report exact initial map reuse")
    return sorted(reused)


def native_reuse_log(work):
    # OpenMVS pauses its console listener while estimating maps, but its own
    # file listener stays active. The work directory is fresh per attempt.
    candidates = list(work.glob("DensifyPointCloud-*.log"))
    if len(candidates) != 1 or not candidates[0].is_file():
        raise ValueError("Expected exactly one native densifier log")
    return candidates[0]


def run_logged(args, cwd, log, cancel_file):
    check_cancel(cancel_file)
    with log.open("xb") as stream:
        process = subprocess.Popen(args,cwd=cwd,stdout=stream,stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            while process.poll() is None:
                check_cancel(cancel_file)
                if log.stat().st_size > MAX_LOG:
                    raise ValueError("Native log exceeded limit")
                time.sleep(.1)
            check_cancel(cancel_file)
            if process.returncode:
                raise RuntimeError(f"Native refinement failed: exit {process.returncode}")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    return log


def verify_refined_maps(work, ids, check):
    seen = set()
    for path in work.glob("*.dmap"):
        check()
        meta = inspect_dmap(path)
        key = meta["camera_id"]
        if key in seen or key not in ids or not set(meta["neighbor_ids"]) <= ids:
            raise ValueError("Refined map inventory mismatch")
        seen.add(key)
    if seen != ids:
        raise ValueError("Missing refined maps")


def refine(job, plan_dir, barrier, output, openmvs_dir, threads, cancel_file=None):
    job,plan_dir,barrier = [Path(p).resolve() for p in (job,plan_dir,barrier)]
    dest = new_destination(Path(output),job)
    for source in (plan_dir,barrier):
        new_destination(dest,source)
    if type(threads) is not int or not 1<=threads<=MAX_THREADS:
        raise ValueError("Invalid thread count")
    check = lambda:check_cancel(cancel_file)
    interface,densifier,engines = engine_identity(openmvs_dir,check)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".shard-refine-",dir=dest.parent) as tmp:
        root = Path(tmp)
        work = root/"work"
        work.mkdir()
        plan,workspace = checked_plan(job,load_manifest(plan_dir/"plan.json"),engines,work,check)
        safe_directory(barrier/"maps")
        saved = load_manifest(barrier/"barrier.json")
        maps = validate_barrier(saved,plan)
        ids = set(plan["camera_ids"])
        stage_maps(barrier/"maps",work,ids,check,maps)
        scene = work/"scene.mvs"
        run_program([str(interface),"-i",str(workspace),"-o",str(scene),
                     "--image-folder",str(workspace/"images"),"--max-threads",str(threads)],work,cancel_file)
        if not scene.is_file():
            raise ValueError("Missing native scene")
        level,resolution = OPENMVS_QUALITY[plan["quality"]]
        log = work/"refinement.log"
        dense_started = time.monotonic()
        try:
            run_logged([str(densifier),"-i",str(scene),"-o",str(work/"dense.mvs"),
                        "--max-threads",str(threads),"--resolution-level",str(level),
                        "--min-resolution","320","--max-resolution",str(resolution),
                        "--fusion-mode","0","--geometric-iters","2","--postprocess-dmaps","0",
                        "--remove-dmaps","0"],work,log,cancel_file)
            native_log = native_reuse_log(work)
            reused = validate_reuse(native_log,ids)
            verify_refined_maps(work,ids,check)
        except Exception:
            if log.is_file():
                with log.open("rb") as stream:
                    stream.seek(max(0,log.stat().st_size-12000))
                    print(stream.read().decode("utf-8",errors="replace"),flush=True)
            raise
        elapsed = round(time.monotonic()-dense_started,3)
        cloud = work/"dense.ply"
        points = ply_vertex_count(cloud)
        if points<1:
            raise ValueError("Empty refined cloud")
        stage = root/"result"
        stage.mkdir()
        with (stage/"dense.ply").open("xb") as stream:
            artifact = sha_file(cloud,check,stream)
        shutil.copyfile(log,stage/"refinement.log")
        shutil.copyfile(native_log,stage/"native-refinement.log")
        report = {"schema":RESULT_SCHEMA,"job_id":plan["job_id"],"quality":plan["quality"],
                  "plan_id":plan["plan_id"],"initial_barrier_sha256":digest(saved),
                  "engine_binaries":engines,"threads":threads,"point_count":points,
                  "artifact":artifact,"cached_initial_camera_ids":reused,
                  "global_geometric_iterations_requested":2,
                  "global_refinement_and_fusion_seconds":elapsed,
                  "elapsed_seconds":round(time.monotonic()-started,3),
                  "coordinate_frame":"input COLMAP model; scale unchanged",
                  "initial_map_bytes":saved["initial_map_bytes"],
                  "shard_count":saved["shard_count"],
                  "experimental":True}
        write_report(stage,"result.json",report)
        check()
        publish_directory(stage,dest)
    return report
