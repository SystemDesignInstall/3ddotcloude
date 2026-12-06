"""Experimental resumable LAN dispatcher: one active shard per compatible node.

A shared queue feeds available workers; slot weights remain plan metadata.
No persistent pairing codes, automatic native engine installation or GPU claims.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from collections import deque
from threading import Condition
import time

from initial_depth_shards import validate_plan, verify_shard, safe_directory
from lan_features import Pairing
from lan_shards import capability, submit_shard
from portable_dense import canonical, load_manifest, read_job
from reconstruct import ReconstructionCancelled, check_cancel

MAX_NODES = 8


def dispatch(job, plan_dir, output, nodes, cancel_file=None, *, local_execute=None):
    if not 1 <= len(nodes) + int(local_execute is not None) <= MAX_NODES:
        raise ValueError("Provide 1–8 trusted nodes")
    endpoints = {(n.host.casefold(),n.port) for n in nodes}
    if len(endpoints) != len(nodes) or len({n.fingerprint for n in nodes}) != len(nodes):
        raise ValueError("Duplicate node endpoint")
    job,plan_dir = (Path(p).resolve(strict=True) for p in (job,plan_dir))
    raw = Path(output).expanduser().absolute()
    if raw.is_symlink():
        raise ValueError("Linked output directory")
    dest = raw.resolve()
    for source in (job,plan_dir):
        if dest.is_relative_to(source) or source.is_relative_to(dest):
            raise ValueError("Choose a separate results directory")
    check = lambda:check_cancel(cancel_file)
    check()
    manifest = read_job(job)
    plan = load_manifest(plan_dir/"plan.json")
    validate_plan(plan,manifest,plan["camera_ids"],plan["engine_binaries"])
    dest.mkdir(parents=True,exist_ok=True)
    safe_directory(dest)
    folder = dest/plan["plan_id"]
    folder.mkdir(exist_ok=True)
    safe_directory(folder)
    pending = deque()
    condition = Condition()
    in_flight = 0
    results = {}
    started = time.monotonic()
    for assignment in plan["shards"]:
        check()
        index = assignment["index"]
        target = folder/f"shard-{index:06d}"
        if target.exists() or target.is_symlink():
            verify_shard(plan,target,index,check)
            results[index] = {"index":index,"state":"reused","path":str(target)}
        else:
            pending.append(index)

    def worker(number,node):
        nonlocal in_flight
        check()
        if node is not None:
            try:
                health = capability(node)
            except ReconstructionCancelled:
                raise
            except Exception:
                return {"node":number,"state":"unavailable","shards":[]}
            if (health.get("enabled") is not True
                    or health.get("engine_binaries") != plan["engine_binaries"]):
                return {"node":number,"state":"incompatible","shards":[]}
        completed = []
        while True:
            check()
            with condition:
                while not pending and in_flight:
                    condition.wait(timeout=.2)
                    check()
                if not pending:
                    return {"node":number,"state":"finished","shards":completed}
                index = pending.popleft()
                in_flight += 1
            target = folder/f"shard-{index:06d}"
            try:
                if node is None:
                    local_execute(index,target)
                else:
                    submit_shard(job,plan_dir,index,target,node,check)
                verify_shard(plan,target,index,check)
            except ReconstructionCancelled:
                raise
            except Exception:
                # A failed node is retired for this invocation. Another healthy
                # node may take the unfinished assignment. Never overwrite output.
                with condition:
                    if not target.exists() and not target.is_symlink():
                        pending.append(index)
                return {"node":number,"state":"failed","shards":completed,
                        "failed_index":index}
            finally:
                with condition:
                    in_flight -= 1
                    condition.notify_all()
            completed.append({"index":index,"state":"computed","path":str(target),"node":number})

    node_reports = []
    if pending:
        workers = ([None] if local_execute is not None else []) + list(nodes)
        with ThreadPoolExecutor(max_workers=len(workers)) as pool:
            futures = [pool.submit(worker,i,node) for i,node in enumerate(workers)]
            for future in futures:
                node_reports.append(future.result())
        for report in node_reports:
            for row in report["shards"]:
                results[row["index"]] = row
    check()
    missing = [s["index"] for s in plan["shards"] if s["index"] not in results]
    return {"schema":"spatial.photo.shard-dispatch.v1","job_id":plan["job_id"],
            "plan_id":plan["plan_id"],"complete":not missing,"missing":missing,
            "shards":[results[i] for i in sorted(results)],"nodes":node_reports,
            "elapsed_seconds":round(time.monotonic()-started,3),
            "native_speedup_verified":False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("job","plan","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--cancel-file",type=Path)
    args = parser.parse_args(argv)
    try:
        # Never put bearer tokens in command-line arguments or reports.
        codes = os.environ.pop("SPATIAL_PHOTO_NODES","").splitlines()
        nodes = [Pairing.parse(code) for code in codes if code.strip()]
        report = dispatch(args.job,args.plan,args.output,nodes,args.cancel_file)
        print(canonical(report).decode(),flush=True)
        return 0 if report["complete"] else 2
    except ReconstructionCancelled:
        return 130
    except Exception as exc:
        print(f"Shard dispatch failed: {type(exc).__name__}",flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
