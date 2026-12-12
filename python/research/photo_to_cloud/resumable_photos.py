"""Resume distributed reconstruction directly from the same original photos.

Preserve calibrated portable job and diagnostics as one verified checkpoint.
Only completed preparation is reusable; interrupted calibration runs again.
"""
from pathlib import Path
import shutil
import stat
import tempfile
import time

from distributed_depth import prepare_photo_job
from initial_depth_shards import safe_directory, write_report
from portable_dense import (MAX_BYTES, MAX_FILES, load_manifest, new_destination,
                            publish_directory, read_job, sha_file, verify_result)
from reconstruct import image_paths, MAX_THREADS, OPENMVS_QUALITY, check_cancel
from resumable_depth import coordinate_resumable

SCHEMA = "spatial.photo.resumable-photo-input.v1"
DIAGNOSTICS = ("calibration-report.json","camera_centers.csv")


def inventory(images,check):
    paths = image_paths(images)
    if len(paths)>MAX_FILES:
        raise ValueError("Too many source photos")
    result,total = {},0
    names = set()
    for path in paths:
        check()
        name = path.relative_to(images).as_posix()
        if name.casefold() in names:
            raise ValueError("Case-insensitive photo name collision")
        names.add(name.casefold())
        for part in path.relative_to(images).parents:
            if part != Path("."):
                safe_directory(images/part)
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:
            raise ValueError("Linked or nonregular photo")
        entry = sha_file(path,check)
        total += entry["size"]
        if total>MAX_BYTES:
            raise ValueError("Photo input exceeds 1 TiB")
        result[name] = entry
    return result


def prepared_record(source,job,quality,check):
    return {"schema":SCHEMA,"photos":source,"quality":quality,
            "job_id":read_job(job)["job_id"],
            "diagnostics":{n:sha_file(job/n,check) for n in DIAGNOSTICS}}


def coordinate_resumable_photos(images,output,openmvs_dir,pairings,local_threads,
                                batch_size,quality,resume_dir,cancel_file=None):
    if (type(local_threads) is not int or not 1<=local_threads<=MAX_THREADS
            or type(batch_size) is not int or not 1<=batch_size<=1024
            or quality not in OPENMVS_QUALITY):
        raise ValueError("Invalid quality, thread count or batch size")
    images = Path(images).resolve(strict=True)
    dest = new_destination(Path(output),images)
    raw = Path(resume_dir).expanduser().absolute()
    if raw.is_symlink():
        raise ValueError("Linked checkpoint directory")
    root = raw.resolve()
    for source in (images,dest):
        if root.is_relative_to(source) or source.is_relative_to(root):
            raise ValueError("Photos, checkpoints and final result must be separate")
    check = lambda:check_cancel(cancel_file)
    check()
    root.mkdir(parents=True,exist_ok=True)
    safe_directory(root)
    lock = root/".photo-coordinator-lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("Photo checkpoint directory is locked; ensure no coordinator is running")
    started = time.monotonic()
    try:
        begin = time.monotonic()
        source = inventory(images,check)
        prepared = root/"prepared"
        reused = prepared.exists() or prepared.is_symlink()
        if reused:
            safe_directory(prepared)
            safe_directory(prepared/"job")
            recorded = load_manifest(prepared/"source.json")
            if recorded != prepared_record(source,prepared/"job",quality,check):
                raise ValueError("Source photos, quality or calibration checkpoint changed")
            print("Этап LAN: Повторное использование калибровки камер",flush=True)
        else:
            with tempfile.TemporaryDirectory(prefix=".photo-checkpoint-",dir=root) as tmp:
                stage = Path(tmp)/"prepared"
                stage.mkdir()
                prepare_photo_job(images,stage/"job",local_threads,quality,cancel_file)
                if inventory(images,check)!=source:
                    raise ValueError("Source photos changed during preparation")
                write_report(stage,"source.json",prepared_record(source,stage/"job",quality,check))
                check()
                publish_directory(stage,prepared)
        preparation_seconds = round(time.monotonic()-begin,3)
        job = prepared/"job"
        # Separate checkpoint tree for depth maps; the inner coordinator owns its
        # own lock and checks every workspace hash and camera ID before reuse.
        with tempfile.TemporaryDirectory(prefix=".photo-result-",dir=dest.parent) as tmp:
            stage = Path(tmp)/"result"
            result = coordinate_resumable(job,stage,openmvs_dir,pairings,local_threads,
                                          batch_size,root/"depth",cancel_file)
            verify_result(job,stage,check)
            for name in DIAGNOSTICS:
                shutil.copyfile(job/name,stage/name)
            if inventory(images,check)!=source:
                raise ValueError("Source photos changed during reconstruction")
            result = {**result,"source":"photos","calibration_reused":reused,
                      "preparation_seconds":preparation_seconds,
                      "end_to_end_seconds":round(time.monotonic()-started,3)}
            write_report(stage,"coordinator.json",result)
            check()
            publish_directory(stage,dest)
        return result
    finally:
        lock.rmdir()
