"""Experimental portable initial-depth shard contracts for patched OpenMVS.

Source CLI only. All workers retain the complete camera/image workspace.
An assembled initial barrier is NOT a refined depth_checkpoint and cannot be
passed to its fuse command. No network scheduling or native speedup claimed.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import tempfile
import stat
import time
import sys

from depth_checkpoint import camera_ids, engine_identity, inspect_dmap, NAME
from portable_dense import (MAX_BYTES, MAX_FILES, MAX_MANIFEST, canonical, copy_workspace,
                            load_manifest, new_destination, publish_directory, read_job, sha_file)
from reconstruct import MAX_THREADS, OPENMVS_QUALITY, ReconstructionCancelled, check_cancel, run_program

PLAN_SCHEMA = "spatial.photo.initial-depth-plan.v1"
SHARD_SCHEMA = "spatial.photo.initial-depth-shard.v1"
BARRIER_SCHEMA = "spatial.photo.initial-depth-barrier.v1"
MAX_SHARD_CAMERAS = 1024
MAX_WORKERS = 8


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def validate_ids(ids):
    if (not isinstance(ids,list) or not 1 <= len(ids) <= MAX_FILES
            or any(type(i) is not int or not 0 <= i < 4294967295 for i in ids)
            or ids != sorted(set(ids))):
        raise ValueError("Invalid sorted camera inventory")
    return ids


def partition(ids, weights, batch_size=256):
    """Weighted round-robin by declared CPU capacity, not measured speed."""
    validate_ids(ids)
    if (not isinstance(weights,list) or not 1 <= len(weights) <= MAX_WORKERS
            or any(type(w) is not int or not 1 <= w <= MAX_THREADS for w in weights)
            or type(batch_size) is not int or not 1 <= batch_size <= MAX_SHARD_CAMERAS):
        raise ValueError("Invalid worker capacities or batch size")
    groups = [[] for _ in weights]
    for cid in ids:
        i = min(range(len(weights)),key=lambda j: (len(groups[j])/weights[j],j))
        groups[i].append(cid)
    shards = []
    for worker, group in enumerate(groups):
        for start in range(0,len(group),batch_size):
            cameras = group[start:start+batch_size]
            shards.append({"index":len(shards),"worker_slot":worker,"camera_ids":cameras})
    return shards


def make_plan(job_manifest, ids, engines, weights, batch_size=256):
    validate_ids(ids)
    if len(ids) < 3:
        raise ValueError("Need at least three registered cameras")
    contract = {"schema":PLAN_SCHEMA,"job_id":job_manifest["job_id"],
                "quality":job_manifest["quality"],"engine_binaries":engines,
                "camera_ids":ids,"worker_weights":weights,"batch_size":batch_size,
                "shards":partition(ids,weights,batch_size),
                "stage":"initial-only; geometric-iters=0; postprocess-dmaps=0"}
    return {**contract,"plan_id":digest(contract)}


def validate_plan(plan, job_manifest, ids, engines):
    expected = make_plan(job_manifest,ids,engines,plan.get("worker_weights"),plan.get("batch_size"))
    if plan != expected:
        raise ValueError("Plan mismatch: job, camera inventory, engine or assignments changed")
    return plan


def write_report(folder, filename, report):
    data = canonical(report)
    if len(data) > MAX_MANIFEST:
        raise ValueError("Shard manifest too large")
    (folder/filename).write_bytes(data)


def checked_plan(job, plan, engines, work, check):
    manifest = read_job(job)
    workspace = work/"workspace"
    copy_workspace(job/"workspace",workspace,check,manifest["files"])
    ids = sorted(camera_ids(workspace))
    return validate_plan(plan,manifest,ids,engines),workspace


def create_plan(job, output, openmvs_dir, weights, batch_size=256, cancel_file=None):
    job = job.resolve()
    dest = new_destination(output,job)
    check = lambda: check_cancel(cancel_file)
    manifest = read_job(job)
    _,_,engines = engine_identity(openmvs_dir,check)
    with tempfile.TemporaryDirectory(prefix=".shard-plan-",dir=dest.parent) as tmp:
        root = Path(tmp)
        workspace = root/"workspace"
        copy_workspace(job/"workspace",workspace,check,manifest["files"])
        report = make_plan(manifest,sorted(camera_ids(workspace)),engines,weights,batch_size)
        stage = root/"plan"
        stage.mkdir()
        write_report(stage,"plan.json",report)
        check()
        publish_directory(stage,dest)
    return report


def safe_directory(path):
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or getattr(st,"st_file_attributes",0) & 0x400:
        raise ValueError("Invalid or linked shard directory")


def copy_maps(source,destination,assigned,all_ids,check,expected=None):
    safe_directory(source)
    entries, seen, total = {}, set(), 0
    destination.mkdir(parents=True,exist_ok=True)
    for path in sorted(source.glob("*.dmap")):
        check()
        if len(entries) >= MAX_SHARD_CAMERAS or not NAME.fullmatch(path.name):
            raise ValueError("Unexpected map filename or too many maps")
        if expected is not None and path.name not in expected:
            raise ValueError("Unexpected map in shard")
        inspect_dmap(path)
        target = destination/path.name
        with target.open("xb") as stream:
            checksum = sha_file(path,check,stream)
        meta = inspect_dmap(target)
        cid = meta["camera_id"]
        if cid not in assigned or cid in seen or not set(meta["neighbor_ids"]) <= all_ids:
            raise ValueError("Map camera assignment or neighbor inventory mismatch")
        seen.add(cid)
        entry = {**checksum,**meta}
        if expected is not None and entry != expected[path.name]:
            raise ValueError("Map checksum or metadata mismatch")
        entries[path.name] = entry
        total += checksum["size"]
        if total > MAX_BYTES:
            raise ValueError("Shard exceeds size limit")
    if seen != assigned or (expected is not None and entries != expected):
        raise ValueError("Incomplete assigned camera set")
    return entries


def shard_record(plan, index, entries, elapsed):
    return {"schema":SHARD_SCHEMA,"plan_id":plan["plan_id"],"job_id":plan["job_id"],
            "quality":plan["quality"],"engine_binaries":plan["engine_binaries"],
            "assignment":plan["shards"][index],"maps":entries,"elapsed_seconds":elapsed}


def run_shard(job, plan_dir, output, openmvs_dir, index, threads, cancel_file=None):
    job,plan_dir = job.resolve(),plan_dir.resolve()
    dest = new_destination(output,job)
    new_destination(dest,plan_dir)
    check = lambda: check_cancel(cancel_file)
    if type(threads) is not int or not 1 <= threads <= MAX_THREADS:
        raise ValueError("Invalid thread count")
    interface,densifier,engines = engine_identity(openmvs_dir,check)
    with tempfile.TemporaryDirectory(prefix=".shard-run-",dir=dest.parent) as tmp:
        root = Path(tmp)
        work = root/"work"
        work.mkdir()
        plan,workspace = checked_plan(job,load_manifest(plan_dir/"plan.json"),engines,work,check)
        if type(index) is not int or not 0 <= index < len(plan["shards"]):
            raise ValueError("Unknown shard index")
        ids = plan["shards"][index]["camera_ids"]
        level,resolution = OPENMVS_QUALITY[plan["quality"]]
        scene = work/"scene.mvs"
        run_program([str(interface),"-i",str(workspace),"-o",str(scene),
                     "--image-folder",str(workspace/"images"),"--max-threads",str(threads)],work,cancel_file)
        if not scene.is_file():
            raise ValueError("Missing OpenMVS scene")
        started = time.monotonic()
        # Requires the explicitly patched CPU engine; stock CLI must reject the selector.
        run_program([str(densifier),"-i",str(scene),"-o",str(work/"depth.mvs"),
                     "--max-threads",str(threads),"--resolution-level",str(level),
                     "--min-resolution","320","--max-resolution",str(resolution),
                     "--fusion-mode","1","--geometric-iters","0","--postprocess-dmaps","0",
                     "--remove-dmaps","0","--spatial-reference-ids",*map(str,ids)],work,cancel_file)
        elapsed = round(time.monotonic()-started,3)
        stage = root/"shard"
        stage.mkdir()
        entries = copy_maps(work,stage/"maps",set(ids),set(plan["camera_ids"]),check)
        report = shard_record(plan,index,entries,elapsed)
        write_report(stage,"shard.json",report)
        check()
        publish_directory(stage,dest)
    return report


def verify_shard(plan, folder, index, check=lambda:None):
    """Validate one published shard without allocating another copy of its maps."""
    if type(index) is not int or not 0 <= index < len(plan["shards"]):
        raise ValueError("Unknown shard index")
    safe_directory(folder)
    manifest = folder/"shard.json"
    st = manifest.lstat()
    if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0) & 0x400:
        raise ValueError("Invalid shard manifest file")
    report = load_manifest(manifest)
    expected = report.get("maps")
    elapsed = report.get("elapsed_seconds")
    if (not isinstance(expected,dict) or report != shard_record(plan,index,expected,elapsed)
            or type(elapsed) not in (int,float) or not 0 <= elapsed < float("inf")):
        raise ValueError("Shard belongs to another plan, assignment or engine")
    folder_maps = folder/"maps"
    safe_directory(folder_maps)
    assigned = set(plan["shards"][index]["camera_ids"])
    all_ids = set(plan["camera_ids"])
    if len(expected) != len(assigned):
        raise ValueError("Incomplete shard manifest")
    seen, names, total = set(), set(), 0
    for path in folder_maps.iterdir():
        check()
        if path.name not in expected or not NAME.fullmatch(path.name):
            raise ValueError("Unexpected shard map")
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0) & 0x400:
            raise ValueError("Invalid shard map file")
        before = inspect_dmap(path)
        checksum = sha_file(path,check)
        after = inspect_dmap(path)
        cid = before["camera_id"]
        if (before != after or cid not in assigned or cid in seen
                or not set(before["neighbor_ids"]) <= all_ids
                or {**checksum,**after} != expected[path.name]):
            raise ValueError("Shard checksum or metadata mismatch")
        seen.add(cid)
        names.add(path.name)
        total += checksum["size"]
        if total > MAX_BYTES:
            raise ValueError("Shard exceeds size limit")
    if seen != assigned or names != set(expected):
        raise ValueError("Incomplete assigned camera set")
    check()
    return report


def collect_shards(plan, sources, stage, check=lambda:None):
    """Barrier requires one verified result per assignment; never accepts a partial set."""
    if len(sources) != len(plan["shards"]):
        raise ValueError("Incomplete shard result set")
    all_ids = set(plan["camera_ids"])
    seen, entries, total = set(), {}, 0
    for folder in sources:
        check()
        safe_directory(folder)
        report = load_manifest(folder/"shard.json")
        assignment = report.get("assignment")
        index = assignment.get("index") if isinstance(assignment,dict) else None
        if type(index) is not int or not 0 <= index < len(plan["shards"]) or index in seen:
            raise ValueError("Duplicate or unknown shard index")
        expected = report.get("maps")
        if (not isinstance(expected,dict) or report != shard_record(plan,index,expected,report.get("elapsed_seconds"))):
            raise ValueError("Shard belongs to another plan, job or engine")
        if not isinstance(report["elapsed_seconds"],(int,float)) or not 0 <= report["elapsed_seconds"] < float("inf"):
            raise ValueError("Invalid shard timing")
        maps = copy_maps(folder/"maps",stage/"maps",set(assignment["camera_ids"]),all_ids,check,expected)
        if set(maps)&set(entries):
            raise ValueError("Duplicate maps across shards")
        entries.update(maps)
        seen.add(index)
        total += sum(e["size"] for e in maps.values())
        if total > MAX_BYTES:
            raise ValueError("Initial barrier exceeds size limit")
    if {e["camera_id"] for e in entries.values()} != all_ids or len(entries) != len(all_ids):
        raise ValueError("Initial depth barrier is incomplete")
    return {"schema":BARRIER_SCHEMA,"plan_id":plan["plan_id"],"job_id":plan["job_id"],
            "quality":plan["quality"],"engine_binaries":plan["engine_binaries"],
            "camera_ids":plan["camera_ids"],"maps":entries,"shard_count":len(seen),
            "initial_map_bytes":total,"requires_global_refinement":True}


def assemble(job,plan_dir,sources,output,openmvs_dir,cancel_file=None):
    job,plan_dir = job.resolve(),plan_dir.resolve()
    dest = new_destination(output,job)
    new_destination(dest,plan_dir)
    sources = [p.resolve() for p in sources]
    for source in sources:
        new_destination(dest,source)
    check = lambda:check_cancel(cancel_file)
    _,_,engines = engine_identity(openmvs_dir,check)
    with tempfile.TemporaryDirectory(prefix=".shard-barrier-",dir=dest.parent) as tmp:
        root = Path(tmp)
        work = root/"work"
        work.mkdir()
        plan,_ = checked_plan(job,load_manifest(plan_dir/"plan.json"),engines,work,check)
        stage = root/"barrier"
        stage.mkdir()
        report = collect_shards(plan,sources,stage,check)
        write_report(stage,"barrier.json",report)
        check()
        publish_directory(stage,dest)
    return report


def main(argv=None):
    for stream in (sys.stdout,sys.stderr):
        if stream is not None and hasattr(stream,"reconfigure"):
            stream.reconfigure(encoding="utf-8",errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action",required=True)
    for name in ("plan","run","assemble","refine","send","coordinate","prepare-photos"):
        action = actions.add_parser(name)
        if name == "coordinate":
            inputs = action.add_mutually_exclusive_group(required=True)
            inputs.add_argument("--job",type=Path)
            inputs.add_argument("--images",type=Path)
        elif name == "prepare-photos":
            action.add_argument("--images",type=Path,required=True)
        else:
            action.add_argument("--job",type=Path,required=True)
        action.add_argument("--output",type=Path,required=True)
        if name not in ("send","prepare-photos"):
            action.add_argument("--openmvs-dir",type=Path,required=True)
        action.add_argument("--cancel-file",type=Path)
        if name not in ("plan","coordinate","prepare-photos"):
            action.add_argument("--plan",type=Path,required=True)
        if name == "plan":
            action.add_argument("--weights",type=int,nargs="+",required=True)
            action.add_argument("--batch-size",type=int,default=256)
        elif name in ("run","send"):
            action.add_argument("--index",type=int,required=True)
            if name == "run":
                action.add_argument("--threads",type=int,required=True)
        elif name == "assemble":
            action.add_argument("--shards",type=Path,nargs="+",required=True)
        elif name in ("coordinate","prepare-photos"):
            action.add_argument("--threads",type=int,required=True)
            action.add_argument("--quality",choices=("fast","detail"),default="fast")
            if name == "coordinate":
                action.add_argument("--resume-dir",type=Path)
                action.add_argument("--batch-size",type=int,default=256)
        else:
            action.add_argument("--barrier",type=Path,required=True)
            action.add_argument("--threads",type=int,required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "plan":
            report = create_plan(args.job,args.output,args.openmvs_dir,args.weights,args.batch_size,args.cancel_file)
        elif args.action == "run":
            report = run_shard(args.job,args.plan,args.output,args.openmvs_dir,args.index,args.threads,args.cancel_file)
        elif args.action == "send":
            from lan_features import Pairing
            from lan_shards import submit_shard
            pairing = Pairing.from_environment()
            if pairing is None:
                raise ValueError("Set SPATIAL_PHOTO_NODE to the pairing code")
            report = submit_shard(args.job,args.plan,args.index,args.output,pairing,
                                  lambda:check_cancel(args.cancel_file))
        elif args.action == "assemble":
            report = assemble(args.job,args.plan,args.shards,args.output,args.openmvs_dir,args.cancel_file)
        elif args.action == "prepare-photos":
            from distributed_depth import prepare_photo_job
            report = prepare_photo_job(args.images,args.output,args.threads,args.quality,args.cancel_file)
        elif args.action == "coordinate":
            from distributed_depth import coordinate, coordinate_photos, pool_from_environment
            pool = pool_from_environment()
            if args.resume_dir is not None:
                if args.images is not None:
                    from resumable_photos import coordinate_resumable_photos
                    report = coordinate_resumable_photos(args.images,args.output,args.openmvs_dir,pool,
                        args.threads,args.batch_size,args.quality,args.resume_dir,args.cancel_file)
                else:
                    from resumable_depth import coordinate_resumable
                    report = coordinate_resumable(args.job,args.output,args.openmvs_dir,pool,
                        args.threads,args.batch_size,args.resume_dir,args.cancel_file)
            elif args.images is not None:
                report = coordinate_photos(args.images,args.output,args.openmvs_dir,pool,
                                           args.threads,args.batch_size,args.quality,args.cancel_file)
            else:
                report = coordinate(args.job,args.output,args.openmvs_dir,pool,
                                    args.threads,args.batch_size,args.cancel_file)
        else:
            from initial_depth_refine import refine
            report = refine(args.job,args.plan,args.barrier,args.output,args.openmvs_dir,args.threads,args.cancel_file)
        print(canonical({k:v for k,v in report.items() if k not in ("maps","shards","camera_ids","files")}).decode())
        return 0
    except ReconstructionCancelled:
        return 130
    except Exception as exc:
        print(f"Initial depth shard operation failed: {exc}",file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
