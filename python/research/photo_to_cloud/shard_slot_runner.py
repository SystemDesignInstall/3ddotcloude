"""Resume a single assigned OpenMVS worker slot on one computer.

Manual job/plan transport only. No remote execution or speedup claim.
A shard is skipped only after full validation; invalid existing outputs are
never replaced automatically. One operator process per worker slot is required.
"""
import argparse
from pathlib import Path
import tempfile
import time

from depth_checkpoint import engine_identity
from initial_depth_shards import checked_plan, run_shard, safe_directory, verify_shard
from portable_dense import canonical, load_manifest
from reconstruct import MAX_THREADS, ReconstructionCancelled, check_cancel


def run_slot(job, plan_dir, output, openmvs_dir, slot, threads, cancel_file=None):
    if type(threads) is not int or not 1 <= threads <= MAX_THREADS:
        raise ValueError("Invalid thread count")
    job, plan_dir = (Path(p).expanduser().resolve(strict=True) for p in (job,plan_dir))
    raw = Path(output).expanduser().absolute()
    if raw.is_symlink():
        raise ValueError("Linked output directory")
    dest = raw.resolve()
    for source in (job,plan_dir):
        if dest.is_relative_to(source) or source.is_relative_to(dest):
            raise ValueError("Choose a separate output directory")
    check = lambda:check_cancel(cancel_file)
    check()
    _,_,engines = engine_identity(openmvs_dir,check)
    # Validate the immutable job bytes, camera inventory and engine before
    # deciding whether any cached shard is reusable.
    with tempfile.TemporaryDirectory(prefix="spatial-slot-verify-") as tmp:
        plan,_ = checked_plan(job,load_manifest(plan_dir/"plan.json"),engines,Path(tmp),check)
    if type(slot) is not int or not 0 <= slot < len(plan["worker_weights"]):
        raise ValueError("Unknown worker slot")
    assignments = [s for s in plan["shards"] if s["worker_slot"] == slot]
    if not assignments:
        raise ValueError("No shards assigned to this slot")
    dest.mkdir(parents=True,exist_ok=True)
    safe_directory(dest)
    # A stable plan-specific namespace prevents accidental reuse across jobs.
    batch = dest/plan["plan_id"]/f"slot-{slot:02d}"
    for directory in (batch.parent,batch):
        directory.mkdir(exist_ok=True)
        safe_directory(directory)
    started = time.monotonic()
    completed = []
    for assignment in assignments:
        check()
        index = assignment["index"]
        folder = batch/f"shard-{index:06d}"
        if folder.exists() or folder.is_symlink():
            print(f"Shard {index}: verifying existing result",flush=True)
            report = verify_shard(plan,folder,index,check)
            state = "reused"
        else:
            print(f"Shard {index}: calculating",flush=True)
            run_shard(job,plan_dir,folder,openmvs_dir,index,threads,cancel_file)
            report = verify_shard(plan,folder,index,check)
            state = "computed"
        completed.append({"index":index,"state":state,"path":str(folder),
                          "camera_count":len(assignment["camera_ids"]),
                          "map_bytes":sum(x["size"] for x in report["maps"].values()),
                          "original_native_seconds":report["elapsed_seconds"]})
    check()
    return {"schema":"spatial.photo.shard-slot-run.v1","job_id":plan["job_id"],
            "plan_id":plan["plan_id"],"slot":slot,"threads":threads,
            "shards":completed,"elapsed_seconds":round(time.monotonic()-started,3),
            "all_slot_assignments_verified":True,"network_transfer_measured":False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("job","plan","output","openmvs-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--slot",type=int,required=True)
    parser.add_argument("--threads",type=int,required=True)
    parser.add_argument("--cancel-file",type=Path)
    args = parser.parse_args(argv)
    try:
        report = run_slot(args.job,args.plan,args.output,args.openmvs_dir,args.slot,args.threads,args.cancel_file)
        print(canonical(report).decode(),flush=True)
        return 0
    except ReconstructionCancelled:
        return 130
    except Exception as exc:
        print(f"Shard slot failed: {exc}",flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
