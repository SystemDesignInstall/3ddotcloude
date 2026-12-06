"""Experimental single-project coordinator. No automatic replay of failed work."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import json
import os
import shutil
import tempfile
from threading import Event, Thread
import time

from depth_checkpoint import engine_identity
from initial_depth_shards import create_plan, run_shard, assemble, write_report, MAX_WORKERS
from initial_depth_refine import refine
from lan_features import Pairing
from lan_shards import capability, submit_shard
from portable_dense import create_job, new_destination, publish_directory, verify_result
from reconstruct import MAX_THREADS, OPENMVS_QUALITY, check_cancel, reconstruct

POOL_ENV = "SPATIAL_PHOTO_SHARD_NODES"


def parse_pool(raw):
    try:
        values = json.loads(raw)
        if not isinstance(values,list) or not 1 <= len(values) < MAX_WORKERS:
            raise ValueError
        if any(not isinstance(value,str) or len(value)>1024 for value in values):
            raise ValueError
        pairings = [Pairing.parse(value) for value in values]
    except Exception:
        raise ValueError("Expected 1–7 valid pairing codes in SPATIAL_PHOTO_SHARD_NODES JSON array") from None
    if len({(p.host,p.port) for p in pairings}) != len(pairings) or len({p.fingerprint for p in pairings}) != len(pairings):
        raise ValueError("Duplicate node endpoint or TLS identity")
    return pairings


def pool_from_environment():
    return parse_pool(os.environ.pop(POOL_ENV,""))


def probe_workers(pairings,engines,local_threads):
    if type(local_threads) is not int or not 1 <= local_threads <= MAX_THREADS:
        raise ValueError("Invalid local thread count")
    if not 1 <= len(pairings) < MAX_WORKERS:
        raise ValueError("Expected 1–7 remote nodes")
    if len({(p.host,p.port) for p in pairings}) != len(pairings) or len({p.fingerprint for p in pairings}) != len(pairings):
        raise ValueError("Duplicate remote node")
    weights = [local_threads]
    for slot,pairing in enumerate(pairings,1):
        try:
            health = capability(pairing)
        except Exception:
            raise ValueError(f"Remote worker {slot} unavailable") from None
        threads = health.get("threads")
        if (health.get("enabled") is not True or health.get("engine_binaries") != engines
                or type(threads) is not int or not 1 <= threads <= MAX_THREADS):
            raise ValueError(f"Remote worker {slot} disabled or incompatible")
        weights.append(threads)
    return weights


def dispatch(plan, execute, abort, check):
    """One sequential queue per slot, concurrent across slots; abort siblings on failure."""
    groups = {}
    for task in plan["shards"]:
        groups.setdefault(task["worker_slot"],[]).append(task)
    def worker(slot,tasks):
        results = []
        for task in tasks:
            check()
            try:
                results.append(execute(slot,task))
            except Exception:
                abort()
                raise
        return results
    completed = []
    with ThreadPoolExecutor(max_workers=len(groups)) as executor:
        futures = [executor.submit(worker,slot,tasks) for slot,tasks in groups.items()]
        try:
            for future in as_completed(futures):
                completed.extend(future.result())
        except BaseException:
            abort()
            for future in futures:
                future.cancel()
            raise
    check()
    return sorted(completed,key=lambda item:item["index"])


def coordinate(job,output,openmvs_dir,pairings,local_threads,batch_size=256,cancel_file=None):
    job = Path(job).resolve()
    dest = new_destination(Path(output),job)
    check_cancel(cancel_file)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".shard-coordinator-",dir=dest.parent) as tmp:
        root = Path(tmp)
        abort_file = root/"cancel"
        done = Event()
        def abort():
            abort_file.touch(exist_ok=True)
        def check():
            check_cancel(cancel_file)
            check_cancel(abort_file)
        def monitor():
            while not done.wait(.1):
                if cancel_file is not None and cancel_file.exists():
                    abort()
                    return
        watcher = Thread(target=monitor,daemon=True)
        watcher.start()
        try:
            _,_,engines = engine_identity(openmvs_dir,check)
            print("Этап LAN: Проверка вычислительных узлов",flush=True)
            weights = probe_workers(pairings,engines,local_threads)
            check()
            plan_dir = root/"plan"
            plan = create_plan(job,plan_dir,openmvs_dir,weights,batch_size,abort_file)
            if plan["engine_binaries"] != engines:
                raise ValueError("Local engine changed during planning")
            paths = [root/f"shard-{i:06d}" for i in range(len(plan["shards"]))]
            print(f"Этап LAN: {len(plan['shards'])} пакетов, {len(weights)} узлов",flush=True)
            def execute(slot,task):
                index = task["index"]
                out = paths[index]
                begin = time.monotonic()
                print(f"Пакет {index}: исполнитель {slot}, камер {len(task['camera_ids'])}",flush=True)
                if slot == 0:
                    report = run_shard(job,plan_dir,out,openmvs_dir,index,local_threads,abort_file)
                else:
                    report = submit_shard(job,plan_dir,index,out,pairings[slot-1],check)
                if report.get("assignment") != task:
                    raise ValueError("Worker returned wrong assignment")
                return {"index":index,"worker_slot":slot,
                        "camera_count":len(task["camera_ids"]),
                        "wall_seconds":round(time.monotonic()-begin,3),
                        "native_seconds":report["elapsed_seconds"]}
            shard_started = time.monotonic()
            completed = dispatch(plan,execute,abort,check)
            shard_seconds = round(time.monotonic()-shard_started,3)
            if [item["index"] for item in completed] != list(range(len(paths))):
                raise ValueError("Incomplete distributed result")
            check()
            barrier = root/"barrier"
            print("Этап LAN: Проверка полного набора начальных карт",flush=True)
            assembled = assemble(job,plan_dir,paths,barrier,openmvs_dir,abort_file)
            stage = root/"result"
            print("Этап LAN: Глобальное уточнение и слияние",flush=True)
            report = refine(job,plan_dir,barrier,stage,openmvs_dir,local_threads,abort_file)
            verify_result(job,stage,check)
            summary = {"schema":"spatial.photo.distributed-depth-coordinator.v1",
                       "experimental":True,"job_id":plan["job_id"],"plan_id":plan["plan_id"],
                       "worker_threads":weights,"camera_count":len(plan["camera_ids"]),
                       "shard_count":len(completed),"shards":completed,
                       "initial_map_bytes":assembled["initial_map_bytes"],
                       "parallel_shard_wall_seconds":shard_seconds,
                       "global_refinement_and_fusion_seconds":report["global_refinement_and_fusion_seconds"],
                       "point_count":report["point_count"],
                       "elapsed_seconds":round(time.monotonic()-started,3)}
            write_report(stage,"coordinator.json",summary)
            write_report(stage,"plan.json",plan)
            check()
            publish_directory(stage,dest)
            return summary
        finally:
            done.set()
            watcher.join()


def prepare_photo_job(images,output,threads,quality="fast",cancel_file=None):
    """Prepare a portable job directly from original photos, without dense stereo."""
    images = Path(images).resolve()
    dest = new_destination(Path(output),images)
    if quality not in OPENMVS_QUALITY or type(threads) is not int or not 1<=threads<=MAX_THREADS:
        raise ValueError("Invalid quality or thread count")
    check = lambda:check_cancel(cancel_file)
    check()
    with tempfile.TemporaryDirectory(prefix=".photo-job-",dir=dest.parent) as tmp:
        root = Path(tmp)
        calibration = root/"calibration"
        print("Этап LAN: Калибровка камер и подготовка фотографий",flush=True)
        report = reconstruct(images,calibration,"sparse-cpu",threads,cancel_file=cancel_file,
                             prepare_workspace=True)
        if (report.get("status")!="succeeded" or report.get("prepared_dense_workspace")!="dense_workspace"
                or report.get("dense_workspace_only") is not True):
            raise ValueError("Calibrated workspace was not published")
        stage = root/"job"
        check()
        manifest = create_job(calibration/"dense_workspace",stage,quality,check)
        shutil.copyfile(calibration/"report.json",stage/"calibration-report.json")
        shutil.copyfile(calibration/"camera_centers.csv",stage/"camera_centers.csv")
        check()
        publish_directory(stage,dest)
    return manifest


def coordinate_photos(images,output,openmvs_dir,pairings,local_threads,batch_size=256,
                      quality="fast",cancel_file=None):
    images = Path(images).resolve()
    dest = new_destination(Path(output),images)
    check = lambda:check_cancel(cancel_file)
    check()
    # Fail incompatible workers before investing in camera calibration.
    _,_,engines = engine_identity(openmvs_dir,check)
    probe_workers(pairings,engines,local_threads)
    check()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".distributed-photos-",dir=dest.parent) as tmp:
        root = Path(tmp)
        job = root/"job"
        begin = time.monotonic()
        prepare_photo_job(images,job,local_threads,quality,cancel_file)
        preparation_seconds = round(time.monotonic()-begin,3)
        stage = root/"result"
        result = coordinate(job,stage,openmvs_dir,pairings,local_threads,batch_size,cancel_file)
        verify_result(job,stage,check)
        shutil.copyfile(job/"calibration-report.json",stage/"calibration-report.json")
        shutil.copyfile(job/"camera_centers.csv",stage/"camera_centers.csv")
        result = {**result,"source":"photos","preparation_seconds":preparation_seconds,
                  "end_to_end_seconds":round(time.monotonic()-started,3)}
        write_report(stage,"coordinator.json",result)
        check()
        publish_directory(stage,dest)
    return result
