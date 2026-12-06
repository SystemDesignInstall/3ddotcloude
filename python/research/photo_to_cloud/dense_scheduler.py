"""Conservative FIFO scheduling policy for an explicitly paired dense worker.

Only never-started queued jobs qualify. Failed, cancelled and interrupted jobs
require explicit operator action. No network activity occurs in this module
unless probe_node is called.
"""
from concurrent.futures import ThreadPoolExecutor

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


MAX_NODES = 8


def node_label(code):
    node = Pairing.parse(code)
    return f"{node.host}:{node.port}"


def node_codes(primary, additional):
    """Deduplicate by endpoint, prefer the latest explicitly added credentials."""
    nodes = {}
    for code in (primary, *additional):
        if code:
            label = node_label(code)
            nodes[label] = code
    return tuple(nodes.values())[:MAX_NODES]


def probe_pool(codes):
    """Check up to eight configured nodes, without leaking pairing secrets in errors."""
    def inspect(code):
        try:
            return (code, probe_node(code))
        except Exception:
            return (code, None)

    if not codes:
        return ()
    with ThreadPoolExecutor(max_workers=min(4, len(codes))) as executor:
        return tuple(executor.map(inspect, codes))


def select_node(results, current_codes):
    """Prefer highest advertised CPU thread count, not a measured throughput score."""
    available = [(code, threads) for code, threads in results
                 if code in current_codes and type(threads) is int and 1 <= threads <= 64]
    if not available:
        return None
    return max(available, key=lambda item: item[1])


def eligible_pool_dispatch(rows, key, *, enabled, busy, current_codes, probed_codes, results):
    if not enabled or busy or tuple(current_codes) != tuple(probed_codes):
        return None
    row = next_queued(rows)
    selected = select_node(results, current_codes)
    if row is None or row["id"] != key or selected is None:
        return None
    return row, selected
