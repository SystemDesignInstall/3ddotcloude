"""Opt-in initial-depth shard transport over the existing paired TLS node.

Only a fixed patched engine configured by the node operator can run.
No remote paths, commands or engine uploads. One request per node at a time.
"""
import argparse
import io
import json
from pathlib import Path
import select
from tempfile import TemporaryDirectory
from threading import Event, Thread

from depth_checkpoint import engine_identity
from initial_depth_shards import checked_plan, run_shard, verify_shard
from lan_dense import MAX_ARCHIVE, REQUEST_TIMEOUT, archive_files, unpack
from lan_features import NodeClient, NodeError, Pairing, copy_bytes
from portable_dense import canonical, load_manifest, new_destination, publish_directory, read_job, workspace_files
from reconstruct import ReconstructionCancelled, check_cancel

SHARD_PATH = "/v1/initial-depth-shard"
SHARD_HEALTH = SHARD_PATH + "/health"


def serve_health(handler):
    if not handler.allowed(SHARD_HEALTH):
        return
    engine = handler.server.shard_engine
    data = canonical({"protocol":1,"enabled":engine is not None,
                      "threads":handler.server.threads})
    handler.begin_response(len(data))
    handler.wfile.write(data)


def capability(pairing):
    buffer = io.BytesIO()
    NodeClient(pairing).request(SHARD_HEALTH,None,buffer,max_response=4096)
    report = json.loads(buffer.getvalue())
    if not isinstance(report,dict) or report.get("protocol") != 1 or report.get("enabled") is not True:
        raise NodeError("Experimental shard processing is not enabled on the node")
    return report


def checked_index(plan,index):
    if type(index) is not int or not 0 <= index < len(plan["shards"]):
        raise ValueError("Invalid shard assignment index")
    return index


def submit_shard(job,plan_dir,destination,pairing,index,openmvs_dir,check=lambda:None):
    job,plan_dir = Path(job).resolve(),Path(plan_dir).resolve()
    dest = new_destination(Path(destination),job)
    new_destination(dest,plan_dir)
    check()
    capability(pairing)
    _,_,engines = engine_identity(openmvs_dir,check)
    client = NodeClient(pairing)
    with TemporaryDirectory(prefix=".shard-lan-",dir=dest.parent) as tmp:
        root = Path(tmp)
        plan,_ = checked_plan(job,load_manifest(plan_dir/"plan.json"),engines,root,check)
        checked_index(plan,index)
        assignment = root/"assignment.json"
        assignment.write_bytes(canonical({"index":index}))
        saved_plan = root/"plan.json"
        saved_plan.write_bytes(canonical(plan))
        request,response = root/"request.zip",root/"response.zip"
        files = [("job.json",job/"job.json"),("plan.json",saved_plan),
                 ("assignment.json",assignment)]
        files.extend(("workspace/"+name,path) for name,path in workspace_files(root/"workspace"))
        archive_files(request,files,check)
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
                client.request(SHARD_PATH,request,stream,max_response=MAX_ARCHIVE,
                               request_timeout=REQUEST_TIMEOUT,max_upload=MAX_ARCHIVE)
        finally:
            done.set()
            watcher.join()
            if cancelled:
                raise cancelled[0]
        check()
        stage = root/"result"
        unpack(response,stage,"shard-result",check)
        report = verify_shard(plan,stage,index,check)
        check()
        publish_directory(stage,dest)
    return report


def serve_shard(handler):
    if not handler.allowed(SHARD_PATH):
        return
    engine = handler.server.shard_engine
    if engine is None:
        handler.send_error(503,"Experimental shard processing disabled")
        return
    try:
        size = int(handler.headers.get("Content-Length","-1"))
        if not 0 < size <= MAX_ARCHIVE:
            raise ValueError()
    except ValueError:
        handler.send_error(413)
        return
    with TemporaryDirectory(prefix="spatial-shard-node-") as tmp:
        root = Path(tmp)
        archive,job,result = root/"request.zip",root/"job",root/"result"
        cancel_file = root/"cancel"
        done = Event()
        try:
            with archive.open("xb") as stream:
                copy_bytes(handler.rfile,stream,size)
            unpack(archive,job,"shard-request")
            archive.unlink()
            read_job(job)
            assignment = load_manifest(job/"assignment.json")
            if set(assignment) != {"index"} or type(assignment["index"]) is not int:
                raise ValueError("Invalid assignment")
            index = assignment["index"]
            plan = load_manifest(job/"plan.json")
            checked_index(plan,index)
        except Exception as exc:
            print(f"Shard upload rejected: {exc}",flush=True)
            handler.send_error(400)
            return
        def watch():
            while not done.wait(.2):
                try:
                    if select.select([handler.connection],[],[],0)[0]:
                        cancel_file.touch()
                        return
                except (OSError,ValueError):
                    cancel_file.touch()
                    return
        watcher = Thread(target=watch,daemon=True)
        watcher.start()
        try:
            # run_shard validates plan against actual workspace and local engine.
            # The plan directory may be the job itself; result is a separate sibling.
            run_shard(job,job,result,engine,index,handler.server.threads,cancel_file)
            check = lambda:check_cancel(cancel_file)
            report = verify_shard(plan,result,index,check)
            response = root/"response.zip"
            files = [("shard.json",result/"shard.json")]
            files.extend(("maps/"+name,result/"maps"/name) for name in sorted(report["maps"]))
            archive_files(response,files,check)
            check()
            handler.begin_response(response.stat().st_size)
            with response.open("rb") as stream:
                copy_bytes(stream,handler.wfile,response.stat().st_size,check)
        except Exception as exc:
            print(f"Shard calculation failed: {exc}",flush=True)
            if not cancel_file.exists():
                try:
                    handler.send_error(500)
                except OSError:
                    pass
        finally:
            done.set()
            watcher.join()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("job","plan","output","openmvs-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--index",type=int,required=True)
    parser.add_argument("--cancel-file",type=Path)
    args = parser.parse_args(argv)
    try:
        pairing = Pairing.from_environment()
        if pairing is None:
            raise ValueError("Set SPATIAL_PHOTO_NODE to the trusted pairing code")
        report = submit_shard(args.job,args.plan,args.output,pairing,args.index,args.openmvs_dir,
                              lambda:check_cancel(args.cancel_file))
        print(canonical({k:v for k,v in report.items() if k != "maps"}).decode(),flush=True)
        return 0
    except ReconstructionCancelled:
        return 130
    except Exception as exc:
        print(f"Shard transfer failed: {exc}",flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
