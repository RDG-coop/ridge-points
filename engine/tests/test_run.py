"""Tests for the runner's bookkeeping: which stages are out of date, and what a run would do.

No scan data needed: each test builds a made-up work folder of done markers with set times.
Run from engine/, with the engine's own Python:
    PYTHONPATH=src python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from points_engine.scan import run as R

NAMES = [s[0] for s in R.STAGES]
T0 = 1_700_000_000


def make_work(skip=("person_masks", "splats", "splats_trimmed")):
    """A work folder where every stage (but `skip`) finished in order, 10 s apart."""
    work = Path(tempfile.mkdtemp(prefix="scan-run-test-"))
    for i, (name, _m, _x, done_file) in enumerate(R.STAGES):
        if name in skip:
            continue
        mk = R.marker(name, work, done_file)
        mk.parent.mkdir(parents=True, exist_ok=True)
        mk.write_text(json.dumps({"seconds": 1}))
        os.utime(mk, (T0 + 10 * i, T0 + 10 * i))
    return work


def touch(work, name, t):
    mk = R.marker(name, work, R.DONE_FILES[name])
    os.utime(mk, (t, t))


def dry_run(work, *extra):
    out = io.StringIO()
    argv = ["run", "--work", str(work), "--dry-run", *extra]
    # optional tools may or may not be installed here; treat them as installed so the plan
    # depends only on the markers
    with (
        mock.patch.object(sys, "argv", argv),
        contextlib.redirect_stdout(out),
        mock.patch.object(R.importlib.util, "find_spec", return_value=object()),
        mock.patch.object(R.shutil, "which", return_value="/usr/bin/true"),
    ):
        R.main()
    return out.getvalue()


def planned(output):
    return [line.split()[2].rstrip(":") for line in output.splitlines() if line.startswith("[would")]


class DepsTable(unittest.TestCase):
    def test_every_stage_listed(self):
        self.assertEqual(set(R.DEPS), set(NAMES))

    def test_inputs_come_earlier(self):
        for name, deps in R.DEPS.items():
            for d in deps:
                self.assertLess(NAMES.index(d), NAMES.index(name), f"{name} reads {d}")


class StaleInputs(unittest.TestCase):
    def test_fresh_project_is_up_to_date(self):
        work = make_work()
        self.assertEqual([n for n in NAMES if R.stale_inputs(n, work)], [])

    def test_newer_input_marks_stage_old(self):
        # Courtyard, 2026-12-03: the mesh was rebuilt after the texture
        work = make_work()
        touch(work, "mesh", T0 + 10_000)
        self.assertEqual(R.stale_inputs("textured", work), ["mesh"])

    def test_unrelated_newer_stage_does_not_count(self):
        work = make_work()
        touch(work, "ppk", T0 + 10_000)  # nothing reads ppk
        self.assertEqual([n for n in NAMES if R.stale_inputs(n, work)], [])

    def test_stage_not_run_is_not_old(self):
        work = make_work(skip=("textured", "splats", "splats_trimmed", "person_masks"))
        touch(work, "mesh", T0 + 10_000)
        self.assertEqual(R.stale_inputs("textured", work), [])


class DryRun(unittest.TestCase):
    def test_nothing_to_do(self):
        work = make_work(skip=())
        self.assertEqual(planned(dry_run(work, "--raw", "/nonexistent")), [])

    def test_change_cascades_to_users_only(self):
        work = make_work(skip=())
        touch(work, "clean", T0 + 10_000)
        plan = planned(dry_run(work, "--raw", "/nonexistent"))
        # align3dep is skipped here (no 3DEP tiles in the made-up folder)
        self.assertEqual(plan, ["export", "planes", "mesh", "textured", "feet"])

    def test_keep_old(self):
        work = make_work(skip=())
        touch(work, "clean", T0 + 10_000)
        self.assertEqual(planned(dry_run(work, "--raw", "/nonexistent", "--keep-old")), [])

    def test_redo_cascades(self):
        work = make_work(skip=())
        plan = planned(dry_run(work, "--raw", "/nonexistent", "--redo", "planes"))
        self.assertEqual(plan, ["planes", "mesh", "textured", "feet"])

    def test_dry_run_writes_nothing(self):
        work = make_work(skip=())
        before = sorted(p.relative_to(work) for p in work.rglob("*"))
        dry_run(work, "--raw", "/nonexistent")
        self.assertEqual(sorted(p.relative_to(work) for p in work.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()


class PhotosBack(unittest.TestCase):
    def test_photos_deleted_after_a_run_are_taken_out_again_before_a_stage_runs(self):
        """Fen 261220: deleted by default after a run; a scan made again later (a correction, a splat) needs them."""
        import tempfile
        from unittest import mock

        from points_engine import jobs

        with tempfile.TemporaryDirectory() as tmp:
            work, raw = Path(tmp) / "House", Path(tmp) / "raw"
            (work / "ingest").mkdir(parents=True)
            raw.mkdir()
            (raw / "IMAGE_1.bag").write_bytes(b"")
            (work / "ingest" / jobs.PHOTOS_GONE).write_text("x")
            job = jobs.Job(work, raw=raw)
            with mock.patch("points_engine.scan.ingest.ingest_images") as took:
                self.assertTrue(job._photos_back(lambda *_a: None))
            took.assert_called_once()
            self.assertEqual(took.call_args[0][:2], (raw / "IMAGE_1.bag", (work / "ingest").resolve()))
            self.assertFalse((work / "ingest" / jobs.PHOTOS_GONE).exists())
            self.assertTrue(job._photos_back(lambda *_a: None))  # (nothing to do)
