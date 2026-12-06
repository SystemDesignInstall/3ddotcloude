"""Conservative FIFO scheduling policy for an explicitly paired dense worker.

Only never-started queued jobs qualify. Failed, cancelled and interrupted jobs
require explicit operator action. No network activity occurs in this module
unless probe_node is called.
"""
from lan_features import Pairing
from lan_dense import capability


def next_queued(rows):
    if any(row["status"] == "running" for row in rows):
        return None
    return next((row for row in rows if row["status"] == "queued"), None)


def probe_node(code):
    report = capability(Pairing.parse(code))
    threads = report.get("threads")
    if report.get("enabled") is not True:
        raise ValueError("На узле не разрешён плотный расчёт OpenMVS.")
    if type(threads) is not int or not 1 <= threads <= 64:
        raise ValueError("Некорректное число потоков узла.")
    return threads


def eligible_after_probe(rows, key, *, enabled, busy, current_code, probed_code):
    if not enabled or busy or not current_code or current_code != probed_code:
        return None
    row = next_queued(rows)
    return row if row and row["id"] == key else None
