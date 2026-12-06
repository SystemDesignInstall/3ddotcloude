"""Explicitly enabled LAN transport for experimental initial depth shards."""
import io
import json
from pathlib import Path
import select
from tempfile import TemporaryDirectory
from threading import Event, Thread

from lan_features import NodeClient, NodeError, copy_bytes
from lan_dense import archive_files, unpack, MAX_ARCHIVE, REQUEST_TIMEOUT
from initial_depth_shards import (validate_plan, shard_record, copy_maps, run_shard,
                                  safe_directory)
from portable_dense import (canonical, read_job, load_manifest, workspace_files,
                            new_destination, publish_directory)

SHARD_PATH = "/v1/initial-depth-shard"
SHARD_HEALTH = SHARD_PATH + "/health"
SHARD_CACHED = SHARD_PATH + "/cached"


def capability(pairing):
    buffer = io.BytesIO()
    NodeClient(pairing).request(SHARD_HEALTH,None,buffer,max_response=4096)
    report = json.loads(buffer.getvalue())
    if not isinstance(report,dict) or report.get("protocol") != 1:
        raise NodeError("Incompatible shard node")
    return report


def serve_health(handler):
    if handler.allowed(SHARD_HEALTH):
        cache = handler.server.shard_cache
        cached = None
        if cache is not None and cache.current is not None:
            try:
                cached = read_job(cache.current)["job_id"]
            except (OSError,ValueError):
                cached = None
        data = canonical({"protocol":1,"enabled":handler.server.shard_engine is not None,
                          "engine_binaries":handler.server.shard_identity,"threads":handler.server.threads,
                          "cached_job_id":cached,"cache_limit_bytes":cache.limit if cache else 0})
        handler.begin_response(len(data))
        handler.wfile.write(data)


def submit_shard(job, plan_dir, index, output, pairing, check=lambda:None):
    job,plan_dir = job.resolve(),plan_dir.resolve()
    dest = new_destination(output,job)
    new_destination(dest,plan_dir)
    plan = load_manifest(plan_dir/"plan.json")
    manifest = read_job(job)
    validate_plan(plan,manifest,plan["camera_ids"],plan["engine_binaries"])
    if type(index) is not int or not 0 <= index < len(plan["shards"]):
        raise ValueError("Unknown shard index")
    check()
    health = capability(pairing)
    if health.get("enabled") is not True or health.get("engine_binaries") != plan["engine_binaries"]:
        raise NodeError("Shard engine disabled or incompatible")
    client = NodeClient(pairing)
    with TemporaryDirectory(prefix=".shard-lan-",dir=dest.parent) as temp:
        root = Path(temp)
        request,response = root/"request.zip",root/"response.zip"
        assignment = root/"assignment.json"
        assignment.write_bytes(canonical({"index":index}))
        entries = [("job.json",job/"job.json"),("plan.json",plan_dir/"plan.json"),
                   ("assignment.json",assignment)]
        cached = health.get("cached_job_id") == manifest["job_id"]
        if not cached:
            entries.extend(("workspace/"+name,path) for name,path in workspace_files(job/"workspace"))
        archive_files(request,entries,check)
        print(f"Shard upload: {request.stat().st_size} bytes; cached workspace={cached}",flush=True)
        done,cancelled = Event(),[]
        def watch():
            while not done.wait(.2):
                try:
                    check()
                except Exception as exc:
                    cancelled.append(exc)
                    client.stop()
                    return
        watcher = Thread(target=watch,daemon=True)
        watcher.start()
        try:
            with response.open("xb") as stream:
                client.request(SHARD_CACHED if cached else SHARD_PATH,request,stream,max_response=MAX_ARCHIVE,
                               request_timeout=REQUEST_TIMEOUT,max_upload=MAX_ARCHIVE)
        finally:
            done.set()
            watcher.join()
            if cancelled:
                raise cancelled[0]
        check()
        received = root/"received"
        unpack(response,received,"shard-result",check)
        report = load_manifest(received/"shard.json")
        maps,elapsed = report.get("maps"),report.get("elapsed_seconds")
        if (not isinstance(maps,dict) or type(elapsed) not in (int,float)
                or not 0 <= elapsed < float("inf") or report != shard_record(plan,index,maps,elapsed)):
            raise ValueError("Remote shard does not match assignment")
        stage = root/"verified"
        stage.mkdir()
        copy_maps(received/"maps",stage/"maps",set(plan["shards"][index]["camera_ids"]),
                  set(plan["camera_ids"]),check,maps)
        (stage/"shard.json").write_bytes(canonical(report))
        check()
        publish_directory(stage,dest)
    return report


def serve_shard(handler, *, cached=False):
    if not handler.allowed(SHARD_CACHED if cached else SHARD_PATH):
        return
    if handler.server.shard_engine is None:
        handler.send_error(503)
        return
    try:
        length = int(handler.headers.get("Content-Length","-1"))
        if not 0 < length <= MAX_ARCHIVE:
            raise ValueError
    except ValueError:
        handler.send_error(413)
        return
    with TemporaryDirectory(prefix="spatial-shard-node-") as temp:
        root = Path(temp)
        archive,job,result = root/"request.zip",root/"job",root/"result"
        cancel_file,done = root/"cancel",Event()
        try:
            with archive.open("xb") as stream:
                copy_bytes(handler.rfile,stream,length)
        except Exception:
            return

        def watch():
            while not done.wait(.2):
                try:
                    readable,_,_ = select.select([handler.connection],[],[],0)
                    if readable:
                        cancel_file.touch()
                        return
                except (OSError,ValueError):
                    cancel_file.touch()
                    return
        def check():
            if cancel_file.exists():
                raise NodeError("Shard client disconnected")

        watcher = Thread(target=watch,daemon=True)
        watcher.start()
        started_response = False
        try:
            try:
                unpack(archive,job,"shard-cached-job" if cached else "shard-job",check)
                archive.unlink()
                manifest = read_job(job)
                plan = load_manifest(job/"plan.json")
                request = load_manifest(job/"assignment.json")
                index = request.get("index")
                if (set(request) != {"index"} or type(index) is not int
                        or plan.get("engine_binaries") != handler.server.shard_identity):
                    raise ValueError("Invalid shard request")
                validate_plan(plan,manifest,plan["camera_ids"],handler.server.shard_identity)
                if not 0 <= index < len(plan["shards"]):
                    raise ValueError("Unknown shard")
            except Exception:
                if not cancel_file.exists():
                    handler.send_error(400)
                return
            check()
            cache = handler.server.shard_cache
            if cached:
                inputs = cache.lookup(manifest) if cache else None
                if inputs is None:
                    handler.send_error(409,"Workspace cache miss; send again")
                    return
            else:
                inputs = cache.remember(job,manifest,check) if cache else job
            try:
                run_shard(inputs,job,result,handler.server.shard_engine,index,handler.server.threads,cancel_file)
            except Exception:
                # A failed cached computation may indicate damaged local bytes.
                # Invalidate rather than repeatedly advertising a bad entry.
                if cache is not None and inputs == cache.current:
                    cache.clear()
                raise
            response = root/"response.zip"
            report = load_manifest(result/"shard.json")
            paths = [("shard.json",result/"shard.json")]
            paths.extend(("maps/"+name,result/"maps"/name) for name in report["maps"])
            archive_files(response,paths,check)
            check()
            started_response = True
            handler.begin_response(response.stat().st_size)
            with response.open("rb") as stream:
                copy_bytes(stream,handler.wfile,response.stat().st_size,check)
        except Exception as exc:
            print(f"Shard job failed: {type(exc).__name__}",flush=True)
            if not started_response and not cancel_file.exists():
                try:
                    handler.send_error(500)
                except OSError:
                    pass
        finally:
            done.set()
            watcher.join()
