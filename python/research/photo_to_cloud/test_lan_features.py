"""Checks for the same project running locally or on two LAN processes."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest

from lan_features import (PAIRING_ENV, BATCH_SIZE, NodeError, import_features,
                          initial_batch_sizes, next_remote_batch_size)


def wait_for_node_line(lines: Queue, match):
    deadline = time.monotonic() + 30
    while True:
        try:
            line = lines.get(timeout=max(0, deadline - time.monotonic()))
        except Empty as exc:
            raise AssertionError("Timed out waiting for the LAN node") from exc
        if line is None:
            raise AssertionError("LAN node stopped before the expected message")
        result = match(line.strip())
        if result:
            return result


def terminate(process: subprocess.Popen, force: bool = False) -> None:
    if process.poll() is None:
        process.kill() if force else process.terminate()
    process.wait(timeout=15)


def run_project(command: list[str], images: Path, root: Path, label: str) -> tuple[dict, Path]:
    return collect_project(start_project(command, images, root, label), root, label)


def start_project(command: list[str], images: Path, root: Path, label: str, code: str = "", *,
                  reuse_features: bool = False, matching_strategy: str = "exhaustive") -> subprocess.Popen:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment.pop(PAIRING_ENV, None)
    if code:
        environment[PAIRING_ENV] = code
    with (root / f"{label}.log").open("wb") as log:
        return subprocess.Popen(
            command + ["--worker", "--images", str(images), "--output", str(root / label), "--threads", "2"]
            + (["--reuse-features"] if reuse_features else []) + ["--matching-strategy", matching_strategy],
            env=environment, stdout=log, stderr=subprocess.STDOUT,
        )


def collect_project(process: subprocess.Popen, root: Path, label: str) -> tuple[dict, Path]:
    try:
        if process.wait(timeout=90) != 0:
            raise AssertionError((root / f"{label}.log").read_text(encoding="utf-8", errors="replace"))
    finally:
        terminate(process)
    output = root / label
    return json.loads((output / "report.json").read_text(encoding="utf-8")), output / "database.db"


def feature_rows(database: Path) -> list:
    with closing(sqlite3.connect(database)) as db:
        return db.execute(
            """SELECT name, model, width, height, params, prior_focal_length, k.rows, k.data, d.type, d.data
               FROM images JOIN cameras USING (camera_id) JOIN keypoints k USING (image_id)
               JOIN descriptors d USING (image_id) ORDER BY name"""
        ).fetchall()


@contextmanager
def running_node(command: list[str], root: Path, label: str, *, dense_engine=None):
    with (root / f"{label}-node.log").open("wb") as log, subprocess.Popen(
        command + ["--lan-node", "--host", "127.0.0.1", "--port", "0", "--threads", "2"]
        + (["--dense-openmvs-dir", str(dense_engine)] if dense_engine is not None else []),
        stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8", errors="replace",
    ) as node:
        lines: Queue = Queue()

        def read_lines() -> None:
            try:
                for line in node.stdout:
                    lines.put(line)
            finally:
                lines.put(None)

        reader = Thread(target=read_lines, daemon=True)
        reader.start()
        try:
            code = wait_for_node_line(lines, lambda line: re.fullmatch(
                r"127\.0\.0\.1:\d+/[0-9a-f]{64}\.[0-9a-f]{32}", line
            )).group()
            yield node, lines, code
        finally:
            terminate(node)
            reader.join(timeout=3)


def run_with_node(command: list[str], images: Path, root: Path, label: str, scenario: str) -> tuple[dict, Path]:
    with running_node(command, root, label) as (node, lines, code):
        if scenario == "wrong_certificate":
            host, credentials = code.split("/")
            replacement = "1" if credentials.startswith("0") else "0"
            code = f"{host}/{replacement}{credentials[1:]}"
        project = start_project(command, images, root, label, code)
        try:
            if scenario == "disconnect":
                wait_for_node_line(lines, lambda line: line.startswith("Получен пакет:"))
                terminate(node, force=True)
            return collect_project(project, root, label)
        finally:
            terminate(project)


def verify_lan_reconstruction(command: list[str], images: Path, root: Path) -> None:
    baseline, baseline_db = run_project(command, images, root, "local")
    # Compare by original name, including camera calibration and raw SIFT matrices.
    expected_rows = feature_rows(baseline_db)
    if len(expected_rows) != 7 or baseline["registered_images"] < 3:
        raise AssertionError(
            f"Invalid reference: SIFT for {[row[0] for row in expected_rows]}, "
            f"{baseline['registered_images']} registered cameras"
        )
    for scenario in ("distributed", "disconnect", "wrong_certificate"):
        report, database = run_with_node(command, images, root, scenario, scenario)
        stats = report["lan_feature_extraction"]
        if scenario == "distributed":
            assert stats["remote_upload_bytes"] > 0 and stats["remote_result_bytes"] > 0, stats
            assert sum(stats["remote_batch_sizes"]) == stats["remote_images"], stats
            assert stats["remote_threads"] == 2 and stats["local_threads"] == 2, stats
            assert all(1 <= size <= BATCH_SIZE for size in stats["remote_batch_sizes"]), stats
            assert stats["local_extract_seconds"] >= 0 and stats["remote_tail_wait_seconds"] >= 0, stats
            assert stats["status"] == "distributed" and stats["remote_images"] > 0 and stats["local_images"] > 0, stats
        elif scenario == "disconnect":
            assert stats["fallback_batches"] == 1 and stats["local_images"] == 7 and stats["remote_images"] == 0, stats
        else:
            assert stats["status"] == "local_fallback" and stats["local_images"] == 7, stats
            assert "Отпечаток сертификата" in (root / f"{scenario}.log").read_text(encoding="utf-8"), stats
        assert feature_rows(database) == expected_rows, scenario
        assert report["registered_images"] == baseline["registered_images"], report
        assert report["verified_matches"]["verified_image_pairs"] == baseline["verified_matches"]["verified_image_pairs"]
        assert report["point_count"] > 0 and (database.parent / "sparse.ply").is_file(), report
        print(f"LAN {scenario}: {stats}, {report['registered_images']} cameras, {report['point_count']} points")


    # Run in source mode and in the frozen package.
    first, first_db = collect_project(start_project(command, images, root, "cache-first", reuse_features=True), root, "cache-first")
    second, second_db = collect_project(start_project(command, images, root, "cache-second", reuse_features=True), root, "cache-second")
    assert first["feature_cache"]["status"] == "miss" and first["feature_cache"]["published"], first
    assert second["feature_cache"]["status"] == "hit", second
    assert first["matching_cache"]["status"] == "miss" and first["matching_cache"]["published"], first
    assert second["matching_cache"]["status"] == "hit", second
    assert feature_rows(first_db) == feature_rows(second_db) == expected_rows
    assert second["registered_images"] == first["registered_images"] == baseline["registered_images"]
    assert second["verified_matches"] == first["verified_matches"]
    sequential, sequential_db = collect_project(start_project(command, images, root, "sequence", reuse_features=True,
                                                matching_strategy="sequential"), root, "sequence")
    assert sequential["matching_strategy"]["requested"] == "sequential", sequential
    assert sequential["matching_strategy"]["effective"] in ("sequential", "exhaustive"), sequential
    assert sequential["matching_strategy"]["initial_verified_pairs"] > 0, sequential
    assert not str(sequential["matching_strategy"]["fallback_reason"]).startswith("sequential_matcher_error"), sequential
    assert sequential["feature_matching_seconds"] >= 0 and sequential["camera_mapping_seconds"] >= 0, sequential
    assert sequential["matching_cache"]["status"] == "unsupported_strategy", sequential
    assert sequential["registered_images"] >= 3 and sequential["point_count"] > 0, sequential
    assert feature_rows(sequential_db) == expected_rows


class LanFeaturesTests(unittest.TestCase):
    def test_batch_planning_reserves_both_pcs(self):
        self.assertEqual(initial_batch_sizes(7, 2, 2), (3, 3))
        self.assertEqual(initial_batch_sizes(100, 16, 4), (16, 4))
        self.assertEqual(initial_batch_sizes(100, 4, 16), (16, 16))
        for count in (2, 3, 7, 16, 32, 100):
            for local_threads, remote_threads in ((1, 64), (64, 1), (16, 16)):
                local, remote = initial_batch_sizes(count, local_threads, remote_threads)
                self.assertTrue(1 <= local <= BATCH_SIZE and 1 <= remote <= BATCH_SIZE)
                self.assertLessEqual(local + remote, count)

    def test_remote_batch_adapts_within_protocol_limits(self):
        self.assertEqual(next_remote_batch_size(4, 2.0), 8)
        self.assertEqual(next_remote_batch_size(8, 80.0), 4)
        self.assertEqual(next_remote_batch_size(16, 0.1), 16)
        self.assertEqual(next_remote_batch_size(1, 100.0), 1)
        self.assertEqual(next_remote_batch_size(8, 20.0), 8)

    def test_network_flows_and_local_reference(self):
        from generate_test_images import generate

        with TemporaryDirectory() as directory:
            root = Path(directory)
            images = root / "images"
            generate(images)
            # Ensure that wire filenames never change relative paths in the project.
            nested = images / "nested photos"
            nested.mkdir()
            (images / "004.png").rename(nested / "004.png")
            verify_lan_reconstruction([sys.executable, str(Path(__file__).with_name("app.py"))], images, root)

    def test_invalid_packet_rolls_back_import(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "database.db"
            packet = root / "truncated.sift"
            packet.write_bytes(bytes(4))
            with closing(sqlite3.connect(database)) as db, db:
                db.executescript(
                    """CREATE TABLE images (image_id INTEGER, name TEXT);
                       INSERT INTO images VALUES (1, 'x.png'), (2, 'y.png');
                       CREATE TABLE keypoints (image_id, rows, cols, data);
                       CREATE TABLE descriptors (image_id, type, rows, cols, data);"""
                )
            with self.assertRaises(NodeError):
                import_features(database, ["x.png", "y.png"], packet, lambda: None)
            with closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM keypoints").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM descriptors").fetchone()[0], 0)
