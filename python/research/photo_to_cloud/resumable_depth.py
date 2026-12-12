"""Persistent checkpoints for experimental distributed OpenMVS reconstruction.

Only validated plans and complete immutable shards are reused. The result is
published separately after a full barrier, refinement and verification.
One coordinator owns a checkpoint directory until it releases its lock.
"""
from pathlib import Path
import tempfile
import time

from depth_checkpoint import engine_identity
from initial_depth_shards import (create_plan, checked_plan, run_shard, assemble,
                                  write_report, safe_directory, verify_shard)
from initial_depth_refine import refine
from portable_dense import load_manifest, new_destination, publish_directory, verify_result
from reconstruct import MAX_THREADS, check_cancel
from shard_dispatcher import dispatch
from lan_shards import capability


def coordinate_resumable(job, output, openmvs_dir, pairings, local_threads,
                         batch_size, resume_dir, cancel_file=None):
    if type(local_threads) is not int or not 1 <= local_threads <= MAX_THREADS:
        raise ValueError("Invalid local thread count")
    if type(batch_size) is not int or not 1 <= batch_size <= 1024:
        raise ValueError("Invalid batch size")
    if len(pairings)>7 or len({(p.host.casefold(),p.port) for p in pairings})!=len(pairings) or len({p.fingerprint for p in pairings})!=len(pairings):
        raise ValueError("Invalid or duplicate remote nodes")
    job = Path(job).resolve(strict=True)
    dest = new_destination(Path(output),job)
    raw = Path(resume_dir).expanduser().absolute()
    if raw.is_symlink():
        raise ValueError("Linked checkpoint directory")
    root = raw.resolve()
    for source in (job,dest):
        if root.is_relative_to(source) or source.is_relative_to(root):
            raise ValueError("Checkpoint, input and final result must be separate")
    check = lambda:check_cancel(cancel_file)
    check()
    root.mkdir(parents=True,exist_ok=True)
    safe_directory(root)
    lock = root/".coordinator-lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("Checkpoint directory is locked; ensure no coordinator is running")
    started = time.monotonic()
    try:
        _,_,engines = engine_identity(openmvs_dir,check)
        plan_dir = root/"plan"
        if plan_dir.exists() or plan_dir.is_symlink():
            safe_directory(plan_dir)
            with tempfile.TemporaryDirectory(prefix=".plan-verify-",dir=root) as tmp:
                plan,_ = checked_plan(job,load_manifest(plan_dir/"plan.json"),engines,Path(tmp),check)
            if plan["batch_size"] != batch_size:
                raise ValueError("Resume requires the original batch size")
            print("Этап LAN: Возобновление проверенного плана",flush=True)
        else:
            weights = [local_threads]
            for i,node in enumerate(pairings,1):
                check()
                try:
                    health = capability(node)
                except Exception:
                    print(f"Узел {i}: недоступен",flush=True)
                    continue
                count = health.get("threads")
                if (health.get("enabled") is True and health.get("engine_binaries")==engines
                        and type(count) is int and 1<=count<=MAX_THREADS):
                    weights.append(count)
            plan = create_plan(job,plan_dir,openmvs_dir,weights,batch_size,cancel_file)
            if plan["engine_binaries"] != engines:
                raise ValueError("Local engine changed during planning")
        check()
        print(f"Этап LAN: {len(plan['shards'])} пакетов; контрольные результаты: {root}",flush=True)
        def local(index,target):
            return run_shard(job,plan_dir,target,openmvs_dir,index,local_threads,cancel_file)
        result = dispatch(job,plan_dir,root/"shards",pairings,cancel_file,local_execute=local)
        if not result["complete"]:
            raise ValueError(f"Incomplete dispatch; {len(result['missing'])} missing shards. Resume using the same checkpoint directory.")
        paths = []
        completed = []
        for row in result["shards"]:
            check()
            index = row["index"]
            path = Path(row["path"])
            report = verify_shard(plan,path,index,check)
            paths.append(path)
            completed.append({"index":index,"state":row["state"],
                              "camera_count":len(plan["shards"][index]["camera_ids"]),
                              "native_seconds":report["elapsed_seconds"]})
        if [x["index"] for x in completed] != list(range(len(plan["shards"]))):
            raise ValueError("Incomplete distributed result")
        # Barrier and final refinement are temporary; only original shards
        # survive a retry. Keep the final staging tree on its destination volume.
        with tempfile.TemporaryDirectory(prefix=".shard-coordinator-",dir=dest.parent) as tmp:
            work = Path(tmp)
            barrier,stage = work/"barrier",work/"result"
            print("Этап LAN: Проверка полного набора начальных карт",flush=True)
            assembled = assemble(job,plan_dir,paths,barrier,openmvs_dir,cancel_file)
            print("Этап LAN: Глобальное уточнение и слияние",flush=True)
            report = refine(job,plan_dir,barrier,stage,openmvs_dir,local_threads,cancel_file)
            verify_result(job,stage,check)
            summary = {"schema":"spatial.photo.distributed-depth-coordinator.v1",
                       "experimental":True,"job_id":plan["job_id"],"plan_id":plan["plan_id"],
                       "worker_threads":plan["worker_weights"],"camera_count":len(plan["camera_ids"]),
                       "shard_count":len(completed),"shards":completed,"resumable":True,
                       "reused_shards":sum(x["state"]=="reused" for x in completed),
                       "initial_map_bytes":assembled["initial_map_bytes"],
                       "parallel_shard_wall_seconds":result["elapsed_seconds"],
                       "global_refinement_and_fusion_seconds":report["global_refinement_and_fusion_seconds"],
                       "point_count":report["point_count"],
                       "elapsed_seconds":round(time.monotonic()-started,3)}
            write_report(stage,"coordinator.json",summary)
            write_report(stage,"plan.json",plan)
            check()
            publish_directory(stage,dest)
            return summary
    finally:
        lock.rmdir()
