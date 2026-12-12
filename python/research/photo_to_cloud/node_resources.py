"""Bounded host resource snapshot, separate from the reconstruction protocol.

No GPU/temperature claims. Windows and Linux only for live counters; missing
data stays null. The synchronous LAN server cannot answer during native work.
"""
import ctypes
import io
import json
import os
from pathlib import Path
import time

from lan_features import NodeClient, NodeError
from portable_dense import canonical

RESOURCE_PATH = "/v1/resources"


def cpu_ticks():
    try:
        if os.name == "nt":
            from ctypes import wintypes
            idle,kernel,user = (wintypes.FILETIME() for _ in range(3))
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle),ctypes.byref(kernel),ctypes.byref(user)):
                return None
            value = lambda t:(t.dwHighDateTime<<32)|t.dwLowDateTime
            return value(kernel)+value(user),value(idle)
        with Path("/proc/stat").open("r",encoding="ascii") as stream:
            fields = stream.readline().split()
        if fields[0] != "cpu" or len(fields)<5:
            return None
        ticks = [int(x) for x in fields[1:9]]
        return sum(ticks),ticks[3]+(ticks[4] if len(ticks)>4 else 0)
    except (OSError,ValueError,IndexError,AttributeError):
        return None


def memory_bytes():
    try:
        if os.name == "nt":
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length",ctypes.c_ulong),("load",ctypes.c_ulong),
                            ("total",ctypes.c_ulonglong),("available",ctypes.c_ulonglong),
                            ("page_total",ctypes.c_ulonglong),("page_available",ctypes.c_ulonglong),
                            ("virtual_total",ctypes.c_ulonglong),("virtual_available",ctypes.c_ulonglong),
                            ("extended",ctypes.c_ulonglong)]
            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None,None
            return int(status.total),int(status.available)
        values = {}
        with Path("/proc/meminfo").open("r",encoding="ascii") as stream:
            for line in stream:
                key,_,rest = line.partition(":")
                if key in ("MemTotal","MemAvailable"):
                    number,unit = rest.split()
                    if unit != "kB":
                        return None,None
                    values[key] = int(number)*1024
        return values.get("MemTotal"),values.get("MemAvailable")
    except (OSError,ValueError,AttributeError):
        return None,None


def utilization(first,second):
    if first is None or second is None:
        return None
    total,idle = second[0]-first[0],second[1]-first[1]
    if total<=0 or not 0<=idle<=total:
        return None
    return round(100*(total-idle)/total,1)


def snapshot(threads):
    start = cpu_ticks()
    time.sleep(.15)
    cpu = utilization(start,cpu_ticks())
    total,available = memory_bytes()
    if type(total) is not int or type(available) is not int or not 0<=available<=total or total<=0:
        total=available=None
    return {"schema":"spatial.photo.node-resources.v1","configured_threads":threads,
            "logical_processors":os.cpu_count(),"cpu_percent":cpu,
            "memory_total_bytes":total,"memory_available_bytes":available,
            "gpu_percent":None,"temperature_c":None,
            "scope":"host snapshot; not a per-process or live busy-node measurement"}


def serve_resources(handler):
    if not handler.allowed(RESOURCE_PATH):
        return
    data = canonical(snapshot(handler.server.threads))
    handler.begin_response(len(data))
    handler.wfile.write(data)


def probe_resources(pairing):
    buffer = io.BytesIO()
    NodeClient(pairing).request(RESOURCE_PATH,None,buffer,max_response=4096,request_timeout=5)
    result = json.loads(buffer.getvalue())
    if not isinstance(result,dict) or result.get("schema")!="spatial.photo.node-resources.v1":
        raise NodeError("Incompatible resource endpoint")
    # Validate numerical bounds before any presentation or scheduling.
    cpu = result.get("cpu_percent")
    total,available = result.get("memory_total_bytes"),result.get("memory_available_bytes")
    threads,logical = result.get("configured_threads"),result.get("logical_processors")
    if (type(threads) is not int or not 1<=threads<=64
            or (logical is not None and (type(logical) is not int or logical<1))
            or (cpu is not None and (type(cpu) not in (int,float) or not 0<=cpu<=100))
            or ((total is not None or available is not None) and
                (type(total) is not int or type(available) is not int or not 0<=available<=total or total<=0))):
        raise NodeError("Invalid resource snapshot")
    return result
