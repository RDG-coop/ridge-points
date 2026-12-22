"""Stages judged by content (Fen 261221, "smarter reruns"): made again only when what they were made from changed."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from points_engine import content, jobs, stages
from points_engine.scan import run as R

SRC = Path(stages.__file__).parent / "scan"


class Runs(unittest.TestCase):
    """Real runs of the job on a small chain, each stage a stand-in that writes what `makes` says."""

    CHAIN = ("cloud", "asmeasured", "clean", "align3dep", "export")

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="content-test-"))
        self.makes, self.ran, self.cfg = {n: n for n in self.CHAIN}, [], {"epsg": 6590}
        (self.work / "3dep").mkdir()
        (self.work / "3dep" / "tile.laz").write_text("airborne")

    def go(self, **job):
        self.ran = []

        def run_logged(cmd, cwd=None):
            name = next(k.name for k in stages.all_stages() if f"points_engine.scan.{k.module}" == cmd[2])
            self.ran.append(name)
            (self.work / name).mkdir(exist_ok=True)
            (self.work / name / "out.txt").write_text(self.makes[name])
            (self.work / name / "DONE.json").write_text(json.dumps({"seconds": time.time()}))
            return 0

        with (
            mock.patch("points_engine.scan.runlog.run_logged", run_logged),
            mock.patch.object(R, "skip_reason", lambda n, _a: None if n in self.CHAIN else "not in this test"),
        ):
            self.assertTrue(jobs.Job(self.work, raw=self.work / "raw", **job).run(self.cfg, say=lambda _m: None))
        return self.ran

    def test_a_stage_made_again_with_the_same_result_makes_nothing_else_run(self):
        self.assertEqual(self.go(), list(self.CHAIN))
        self.assertEqual(self.go(), [])
        self.assertEqual(self.go(redo=["cloud"]), ["cloud"])  # (by time, all five would have run)
        self.makes["cloud"] = "other points"
        self.assertEqual(self.go(redo=["cloud"]), ["cloud", "asmeasured", "clean", "export"])

    def test_another_airborne_scan_places_the_scan_again(self):
        self.go()
        (self.work / "3dep" / "tile.laz").write_text("a newer airborne scan")
        self.assertEqual(self.go(), ["align3dep"])  # (it fits the same, so the map files stay)

    def test_other_settings_make_the_stage_again(self):
        kind = stages.get("clean")
        self.go()
        job = jobs.Job(self.work)
        mk = self.work / "clean" / "DONE.json"
        now = R.reads("clean", self.work)
        self.assertEqual(content.changed(mk, now, job._settings(kind, self.cfg)), ([], []))
        self.assertEqual(content.changed(mk, now, ["--other", "2"])[0], [content.SETTINGS])

    def test_a_marker_written_by_hand_is_judged_by_time(self):
        self.go()
        mk = self.work / "clean" / "DONE.json"
        mk.write_text('{"by": "hand"}')
        os.utime(mk, (time.time() + 60,) * 2)
        self.assertIsNone(content.record(mk))
        self.assertEqual(R.stale_inputs("export", self.work), ["clean"])

    def test_pictures_times_and_another_stages_files_do_not_count(self):
        d = self.work / "x"
        d.mkdir()
        mk = d / "DONE.json"
        mk.write_text('{"seconds": 1, "points": 5}')
        (d / "old.txt").write_text("another stage's")
        os.utime(d / "old.txt", (1, 1))
        first = content.written(mk, time.time())
        (d / "old.txt").write_text("changed")
        os.utime(d / "old.txt", (1, 1))
        (d / "look.png").write_text("a picture")
        mk.write_text('{"seconds": 2, "points": 5}')
        self.assertEqual(content.written(mk, time.time()), first)
        mk.write_text('{"seconds": 2, "points": 6}')
        self.assertNotEqual(content.written(mk, time.time()), first)


class TheTable(unittest.TestCase):
    def test_each_stage_opens_only_what_its_reads_name(self):
        """What a module opens by name in the work folder is in the stage's reads or needs, or is its own."""
        import re

        folder = {k.name: (k.done_file or f"{k.name}/").split("/")[0] for k in stages.all_stages()}
        for k in stages.all_stages():
            text = re.sub(r"^\s*#.*$", "", (SRC / f"{k.module}.py").read_text(), flags=re.M)
            opened = set(re.findall(r'\b(?:work|w)\s*/\s*"([a-z0-9_]+)"', text)) & {*folder, "ties", "3dep", "reference"}
            named = {*k.reads, *(folder[r] for r in k.reads), *(n.split("/")[0] for n in k.needs), k.name, folder[k.name]}
            self.assertLessEqual(opened, named, f"{k.name} ({k.module}.py)")


class CodePrint(unittest.TestCase):
    def test_comments_and_wording_of_docstrings_do_not_count_but_code_does(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(content, "__file__", f"{tmp}/content.py"):
            a, b = Path(tmp) / "a.py", Path(tmp) / "b.py"
            a.write_text('"""One."""\nfrom . import b\nx = 1\n')
            b.write_text("y = 1\n")
            first = content.code_print("a")
            a.write_text('"""Two."""\n# said\nfrom . import b\n\nx = 1\n')
            self.assertEqual(content.code_print("a"), first)
            b.write_text("y = 2\n")  # (what it imports counts)
            self.assertNotEqual(content.code_print("a"), first)


if __name__ == "__main__":
    unittest.main()
