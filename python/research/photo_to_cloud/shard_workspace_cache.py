"""One verified workspace per node session. No persistent credentials or eviction races.

The current HTTPServer executes one request at a time; this cache is not thread safe.
All cached inputs are rehashed by the worker's existing checked_plan path before use.
"""
from pathlib import Path
import shutil
import tempfile

from portable_dense import copy_workspace, read_job, canonical, publish_directory


class WorkspaceCache:
    def __init__(self,root,limit):
        self.root = Path(root)
        self.limit = limit
        self.current = None

    def lookup(self,manifest):
        if self.current is None:
            return None
        try:
            if read_job(self.current) == manifest:
                return self.current
        except (OSError,ValueError):
            pass
        return None

    def remember(self,job,manifest,check):
        files = manifest["files"]
        sizes = [entry.get("size") for entry in files.values() if isinstance(entry,dict)]
        if len(sizes)!=len(files) or any(type(n) is not int or n<0 for n in sizes):
            raise ValueError("Invalid workspace file sizes")
        size = sum(sizes)+len(canonical(manifest))
        if size > self.limit:
            return job
        existing = self.lookup(manifest)
        if existing is not None:
            # Replace on full upload, rather than silently retain damaged bytes.
            self.clear()
        else:
            self.clear()
        with tempfile.TemporaryDirectory(prefix=".prepare-",dir=self.root) as tmp:
            stage = Path(tmp)/"job"
            stage.mkdir()
            copy_workspace(job/"workspace",stage/"workspace",check,files)
            (stage/"job.json").write_bytes(canonical(manifest))
            check()
            dest = self.root/"current"
            publish_directory(stage,dest)
            self.current = dest
        return self.current

    def clear(self):
        if self.current is not None:
            shutil.rmtree(self.current)
            self.current = None
