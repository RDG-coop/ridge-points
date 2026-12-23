"""A site: several scans of one place, built, checked, merged and written as map files.

`Site.build()` is the whole chain for ground-based scans (docs/ARCHITECTURE.md §5):

1. each scan is built in its own work folder (a restartable job; one failing does not stop the
   others, and is said);
2. each is checked against itself (doubled areas);
3. the anchor is chosen and the others are merged onto it, tier by tier, refusing when unsure;
4. the map files are written: the merged cloud **as measured** (strays out, nothing moved,
   every point carrying its scan), each scan on its own, the walking paths.

Everything is recorded in `site.json` in the site folder, rewritten after every step, so a run
that stops can be started again with the same command and picks up where it left off.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from statistics import median

from . import __version__, content, sources
from .jobs import PAUSE_FILE, JobRecord

SRC = Path(__file__).resolve().parents[1]


def _link(src: Path, dst: Path):
    """dst becomes src's content without a second copy on disk where that is possible (a hard link),
    a copy otherwise. An older dst is replaced."""
    import shutil

    try:
        if dst.exists() and os.path.samefile(src, dst):
            return
    except OSError:
        pass
    tmp = dst.with_name(dst.name + ".part")
    tmp.unlink(missing_ok=True)
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copy2(src, tmp)
    for left in range(20, -1, -1):  # (Windows: a file open in QGIS can't be replaced, and is let go a moment late)
        try:
            os.replace(tmp, dst)
            return
        except PermissionError as e:
            if not left:
                raise OSError(
                    f"{dst.name} can't be replaced: it is open in QGIS or another program, or still being copied to "
                    "a shared drive. Close it there (in QGIS, remove the layer) and Run again: finished parts stay"
                ) from e
            time.sleep(0.25)


MERGE_CODE = ("scan/merge_scans", "scan/merge_walls")  # what decides how scans are merged (a merge's record)
SAME_MERGE = ("0.8.8",)  # versions before the code was recorded that merge exactly as this one does
PLACE_IT = "give it transform points under Step 6 › A, Preview, then Remerge"
DOUBLED_M = 0.3  # a walk whose passes disagree by more than this (1 ft) where it returns gets its path corrected
SEEN_KEEP = 0.95  # a correction is kept only if at least this share of the points seen twice still agree (seen_twice)
NOT_PLACED = "not placed"  # (in the scans' folder) each scan the merge left out, in its own local feet


class Site:
    """Several scans of one place, and where their results go.

    out: the site folder (one work folder per scan inside it, `merged/` for the merge).
    epsg: the project CRS (a projected system; the scans are written in it)."""

    def __init__(
        self,
        out,
        scans,
        epsg: int,
        lever_arm=None,
        dem=None,
        anchor=None,
        max_median_cm: float = 8.0,
        say=print,
        airborne=(),
        shear_spacing_ft: float = 100.0,
        ties=None,
        s_frame: str = "raystudio",
        ties_local=(),
        tie_floors=None,
        survey_points=(),
        tight_shear: bool = False,
        products=(),
        product_settings=None,
        brush=None,
        cut_doubled: bool = False,
        cut_ft: float = 1.5,
        path_correct: bool = False,
        deliver=None,
        backend=None,
        name: str = "",
    ):
        self.out = Path(out)
        # where the finished files go, apart from the working files (Fen 261212): the folder a person
        # browses holds only what is to be used; None leaves everything where it is made
        self.deliver = Path(deliver) if deliver else None
        # (contract 6.0, Fen 261220): what a person doesn't open, apart; walking paths, README, mesh, splat on top
        self.backend = Path(backend) if backend else self.deliver
        self.name = "".join(ch for ch in (name or "") if ch.isalnum() or ch in "-_ ").strip() or "site"
        self.sources = [s if isinstance(s, sources.Source) else sources.detect(s) for s in scans]
        self.epsg, self.lever_arm, self.dem = int(epsg), lever_arm, dem
        self.anchor_wanted = anchor
        # the airborne scan(s): the site's position reference (ARCHITECTURE principle 7). Each
        # scan with GPS is fitted to them (walls to building outlines, ground to ground).
        self.airborne = [Path(a) for a in (airborne or ()) if a]
        self._corrected = {}  # scan name -> its height-corrected work folder
        self.shear_spacing_ft = shear_spacing_ft
        # Fen's transform points, given up front for scans without GPS: {scan name: point layer}
        self.ties, self.s_frame = dict(ties or {}), s_frame
        # the scans whose S points were picked on our own local-feet file, whatever s_frame says for the others (Fen
        # 261219, Woodland: House's on RayStudio's export, Barn's on ours)
        self.ties_local = set(ties_local or ())
        # {scan name: the elevation of its floor, in the project's units}: where no airborne ground gives a height
        # (Fen 261220: rooms upstairs)
        self.tie_floors = {k: float(v) for k, v in (tie_floors or {}).items()}
        self._ties_refused = {}  # {scan: why its transform points couldn't be used}
        self._last = ""  # the last line the tool run last printed: why it stopped, when it did
        # surveyed GPS points (Emlid RTK FIX): the best claim to reality given, so they correct the
        # airborne ground wherever they are (ARCHITECTURE §2.2)
        self.survey_points = [Path(p) for p in (survey_points or ()) if p]
        self.tight_shear = tight_shear  # a person's decision: press the ground onto the reference
        self.products = [p for p in (products or ()) if p in ("mesh", "splat")]  # add-ons asked for
        self.product_settings = dict(product_settings or {})  # {"mesh": {...}, "splats": {...}, "textured": bool ...}
        self.brush = brush
        self.path_correct = path_correct  # a person's choice (Farmhouse, 261216: it fixed the doubled ground but
        # moved the walk sideways near the house: walls 5.8 -> 8.8 in thick); off by default
        self.cut_ft = float(cut_ft)  # the doubling a pass is left out over (Fen 261221: chosen in Post Processing)
        self.cut_doubled = cut_doubled  # a person's decision: leave out the later pass where the walk doubles
        self.max_median_cm = max_median_cm
        self.say = say
        self.record = {
            "engine": __version__,
            "site": str(self.out),
            "epsg": self.epsg,
            "state": "waiting",
            "scan_count": len(self.sources),  # known from the start, so progress can say "scan 2 of 5"
            "scans": {},
            "steps": [],
            "outputs": {},
        }
        names = [s.name for s in self.sources]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise ValueError(f"Two scans would share a folder name ({', '.join(dup)}). Rename one.")

    # ------------------------------------------------------------------ helpers

    def _from_base(self, src, fixed: Path, base: Path, rule: str = ""):
        """A correction folder is kept only while it was made from the same version of the scan (Fen 261215:
        with Leave out doubled passes turned on, the height correction made before from the uncut scan was
        used again, so the doubled pass stayed in the merged cloud). Made from another version: removed, so it
        is made again (and the merge after it)."""
        import shutil

        def stamp(b: Path) -> dict:
            for st in ("clean", "export"):
                f = b / st / "DONE.json"
                if f.exists():
                    return {
                        "base": str(b),
                        "done": (content.record(f) or {}).get("print") or f.stat().st_mtime_ns,
                        **({"rule": rule} if rule else {}),
                    }
            return {"base": str(b), "done": None, **({"rule": rule} if rule else {})}

        mark = fixed / "made_from.json"
        want = stamp(base)
        if fixed.exists():
            try:
                have = json.loads(mark.read_text())
            except (OSError, ValueError):
                have = (
                    want if base == self.out / src.name and not rule else None
                )  # (made before this record: trust it only
                # when it was made from the scan as first built)
            if have != want:
                self._step(f"{src.name}: {fixed.name} was made from another version of the scan; making it again.")
                shutil.rmtree(fixed, ignore_errors=True)
        return lambda: (fixed.mkdir(parents=True, exist_ok=True), mark.write_text(json.dumps(want)))

    def work(self, src) -> Path:
        """A scan's work folder (the height-corrected one, once that was made and accepted)."""
        return self._corrected.get(src.name, self.out / src.name)

    def _save(self, **more):
        self.record.update(more, updated=time.strftime("%Y-%m-%d %H:%M:%S"))
        self.out.mkdir(parents=True, exist_ok=True)
        tmp = self.out / "site.json.part"
        tmp.write_text(json.dumps(self.record, indent=1, default=str))
        os.replace(tmp, self.out / "site.json")

    def _phase(self, key: str, **more):
        """Which part of the run is in hand, and since when (the panel's "Step 3 of 11" and its time left)."""
        self._save(phase={"key": key, "at": time.time(), **more})

    def _step(self, text: str):
        self.say(text)
        self.record["steps"].append({"at": time.strftime("%H:%M:%S"), "text": text})
        self._save(now=text)

    def _run(self, module: str, *args) -> int:
        cmd = [sys.executable, "-m", f"points_engine.scan.{module}", *map(str, args)]
        p = subprocess.Popen(cmd, cwd=SRC, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self._last = ""
        for line in p.stdout:
            self.say("    " + line.rstrip())
            self._last = line.strip() or self._last
        return p.wait()

    # ------------------------------------------------------------------ the chain

    def build(self) -> dict:
        """Run the chain. Returns the record (also in site.json)."""
        if self._add_products():
            return self.record
        self._save(state="running", started=time.strftime("%Y-%m-%d %H:%M:%S"))
        built = []
        for i, src in enumerate(self.sources, start=1):
            entry = self.record["scans"].setdefault(src.name, {"source": src.facts()})
            bad = src.problems()
            if not isinstance(src, sources.RavenRecording):
                bad = bad or [
                    f"{src.path.name} is a {src.label}; a site is built from Raven "
                    "recordings for now. Add an existing cloud in Ridge Points directly."
                ]
            if bad:
                entry.update(state="left out", why=" ".join(bad))
                self._step(f"Scan {src.name} left out: {' '.join(bad)}")
                continue
            self._phase(f"scan:{src.name}")
            self._give_airborne(src)
            self._give_survey(src)
            self._step(f"Building scan {i} of {len(self.sources)}: {src.name}")
            args = [
                "--raw",
                src.path,
                "--work",
                self.work(src),
                "--epsg",
                self.epsg,
                "--until",
                "export",
                "--skip",
                "person_masks",
            ]
            if self.lever_arm:
                args += ["--lever-arm", *self.lever_arm]
            if self.dem:
                args += ["--dem", self.dem]
            if (self.out / PAUSE_FILE).exists():
                return self._paused()
            rc = self._run("run", *args)
            job = JobRecord.read(self.work(src)) or {}
            if rc == 3:  # paused on request, between stages
                entry.update(state="paused")
                return self._paused()
            if rc != 0:
                entry.update(state="failed", why=job.get("failed") or f"exit code {rc}")
                self._step(f"Scan {src.name} failed and is left out: {entry['why']}")
                continue
            if not self.placed_on_map(src) and src.name in self.ties:
                # no GPS: placed by the transform points a person gave (the last tier, asked for up front)
                self._step(f"{src.name} has no GPS: placing it from your transform points")
                if self._by_points(src, self.work(src), [*args, "--keep-old"]) != 0 or not self.placed_on_map(src):
                    self._step(
                        f"{src.name}: the transform points did not place it (see the log); it has no "
                        "place on the map."
                    )
            exp = self._done(src, "export")
            entry.update(
                state="built",
                placed=self.placed_on_map(src),
                placement=exp.get("placement"),
                placement_why=exp.get("why"),
            )
            fit = self._done(src, "align3dep")
            if fit:
                entry["airborne_fit"] = {
                    "accepted": fit.get("accepted"),
                    "height_only_accepted": (fit.get("height_only") or {}).get("accepted"),
                    "shift_from_gnss_m": fit.get("shift_from_gnss_m"),
                }
            if exp.get("placement"):
                self._step(f"{src.name} is placed by: {exp.get('placement')} ({exp.get('why')}).")
            self._save(phase={**self.record["phase"], "correcting": time.time()})
            self._path_fix(src, entry, args)  # a walk that doubles itself: bend its path so the passes agree
            self._height_drift(src, entry, args)
            self._cut(src, entry, args)  # after the height correction, which changes the doubling (Farmhouse, 261216)
            self._level(src, entry, args)
            self._shear(src, entry, args)
            self._more_shear(src, entry, args)
            built.append(src)
            self._check(src, entry)
        if not built:
            self._step("No scan could be built, so there is nothing to merge.")
            self._save(state="failed", now=None)
            return self.record
        if (self.out / PAUSE_FILE).exists():
            return self._paused()
        self._phase("merge")
        self._merge(built)
        self._quality(built)
        for src in built:  # (an add-on ticked later is made from here, without building or merging again)
            self.record["scans"][src.name]["work_final"] = str(self.work(src))
        if self.products:
            self._phase("products")
            self._products(built)
        self._deliver(built)
        self._save(state="done", now=None, finished=time.strftime("%Y-%m-%d %H:%M:%S"))
        return self.record

    def _paused(self) -> dict:
        self._step("Paused, as asked. Finished stages are kept; run again to carry on.")
        self._save(state="paused", now=None)
        return self.record

    def _cut(self, src, entry, run_args):
        """Only when a person asked for it: leave out the later pass where the walk doubles itself
        (ARCHITECTURE §5.3), and build the points again without it, in <scan>_cut. Decided on the scan after its
        height correction (its corrected path is carried over). Unticking the option makes the scan whole again
        at the next run (each correction after it notices it was made from another version, _from_base)."""
        if not self.cut_doubled:
            return
        original = self.out / src.name
        # decided on the scan as it is now: after its height correction (Farmhouse, 261216: decided before it, the cut
        # took out the doubling the correction then removed, and missed the 2 ft doubling it left)
        base = self.work(src)
        if not (base / "revisits" / "DONE.json").exists() or (base / "revisits").is_symlink():
            if (base / "revisits").is_symlink():
                (base / "revisits").unlink()  # (linked from the scan before the correction: not this one's)
            self._step(f"Checking {src.name} against itself (places the walk returns to)")
            if self._run("revisit_check", "--work", base) != 0:
                self._step(f"{src.name}: the doubled-area check failed, so nothing is cut.")
                return
        fixed = self.out / f"{src.name}_cut"
        made = self._from_base(src, fixed, base, rule="" if self.cut_ft == 1.5 else f"over {self.cut_ft:g} ft")
        if not (fixed / "cut" / "DONE.json").exists():
            if self._run("cut_drift", "--work", base, "--out", fixed, "--cut-ft", f"{self.cut_ft:g}") != 0:
                entry["cut"] = {"state": "could not be run"}
                self._step(f"{src.name}: the doubled passes could not be cut; the scan is used whole.")
                return
        rep = json.loads((fixed / "cut" / "DONE.json").read_text())
        made()  # (its record of which version of the scan it was made from)
        entry["cut"] = {
            k: rep.get(k)
            for k in (
                "accepted",
                "returns_doubled",
                "worst_ft",
                "stretches",
                "minutes_left_out",
                "walk_minutes",
                "share_left_out_pct",
                "note",
            )
        }
        entry["cut"]["limit_ft"] = self.cut_ft
        if not rep.get("accepted"):
            self._step(f"{src.name}: {rep.get('note')}.")
            return
        self._step(
            f"{src.name}: {rep.get('returns_doubled')} returns are doubled (up to {rep.get('worst_ft')} ft). "
            f"Leaving out {rep.get('minutes_left_out')} of {rep.get('walk_minutes')} minutes (the later "
            "passes) and building its points again"
        )
        args = [a if a != original else fixed for a in run_args] + ["--keep-old"]
        if self._run("run", *args) != 0 or not self._written(fixed, base):
            self._step(f"{src.name}: the rebuild without the doubled passes failed; the whole scan is kept.")
            entry["cut"]["used"] = False
            return
        entry["cut"]["used"] = True
        self._corrected[src.name] = fixed

    def _returns(self, work: Path) -> list:
        """The walk check's measured returns for a work folder (offsets in metres), run if missing."""
        if not (work / "revisits" / "DONE.json").exists() or (work / "revisits").is_symlink():
            if (work / "revisits").is_symlink():
                (work / "revisits").unlink()
            if self._run("revisit_check", "--work", work) != 0:
                return []
        try:
            rows = json.loads((work / "revisits" / "rows.json").read_text())
        except (OSError, ValueError):
            return []
        return [float(r["offset_m"]) for r in rows if r.get("measurable") and r.get("offset_m") is not None]

    def _seen_twice(self, base: Path, fixed: Path) -> tuple:
        """Do walls and ground that the walk saw twice still come out in one place on the corrected path? ([before,
        after], why it is worse or ""). The return check can't tell: it only compares passes where the path itself
        comes back within 4 m (Fen 261222, Farmhouse: every return agreed to 0.3 ft and the house's walls were a
        foot apart). Not measured is said, and never counts as a pass or a failure."""
        got = []
        for work in (base, fixed):
            done = work / "seen_twice" / "DONE.json"
            if not done.exists():
                self._run("seen_twice", "--work", work, "--frame", base)
            if not done.exists():
                self._step(f"{base.name}: whether surfaces seen twice agree could not be measured.")
                return None, ""
            got.append(json.loads(done.read_text()))
        n = [sum(g[k]["agree"] for k in ("walls", "ground")) for g in got]
        if n[1] >= SEEN_KEEP * n[0]:
            return got, ""
        return got, (
            f"walls and ground seen twice agreed less after it ({n[1]:,} points within 3 in of their other "
            f"sighting, {n[0]:,} before)"
        )

    @staticmethod
    def _seen_words(seen) -> str:
        w = [(g.get("walls") or {}).get("apart_in_p90") for g in seen or []]
        if len(w) != 2 or None in w:
            return ""
        return f"; walls it saw twice are within {w[1]:g} in of each other, 9 in 10 of their points (was {w[0]:g} in)"

    def _height_unit(self) -> float:
        """Metres in one of the project's height units."""
        from pyproj import CRS

        return CRS.from_epsg(self.epsg).axis_info[0].unit_conversion_factor

    def _by_points(self, src, work, run_args) -> int:
        """A built scan without GPS placed by its transform points, and its map files written (0: done)."""
        rc = self._run(
            "place_ties",
            "--work",
            work,
            "--raw",
            src.path,
            "--points",
            self.ties[src.name],
            "--s-frame",
            "local" if src.name in self.ties_local else self.s_frame,
            "--out-epsg",
            self.epsg,
        )
        self._ties_refused.pop(src.name, None)
        if rc:
            self._ties_refused[src.name] = self._last.rstrip(".") or "see the log"
        elif src.name in self.tie_floors:
            floor_m = self.tie_floors[src.name] * self._height_unit()
            self._run("ties_height", "--work", work, "--force", "--floor-m", floor_m)
        return rc or self._run("run", *run_args)

    def _path_fix(self, src, entry, run_args):
        """The path correction as a checked fallback (D39; Fen 261210: only for a scan failing its checks; Fen
        261216: Farmhouse's walk doubled its ground by 2 ft). Where the walk returns and its two passes disagree by
        more than DOUBLED_M, the path is bent so they agree (a pose graph: returns, GPS, gravity) and the scan built
        again from it; the walk is checked again on the rebuilt points, and the corrected scan is kept only if its
        returns agree better. Every return is used in the fit (Fen 261221: holding every fourth out, to check on,
        left Farmhouse's held-out return uncorrected, its wall doubled 0.77 ft; with it, 0.29 ft at worst); the
        check is the walk measured again, not the fit's own numbers."""
        if not self.path_correct:
            return
        base = self.work(src)  # (with or without GPS: what is judged is the walk against itself, where it returns)
        before = self._returns(base)
        if not before or max(before) <= DOUBLED_M:
            return
        fixed = self.out / f"{src.name}_path"
        made = self._from_base(
            src,
            fixed,
            base,
            rule="levelled first, returns measured afresh each round, surfaces seen twice must agree (261222)",
        )
        self._step(
            f"{src.name}: its walk doubles itself by up to {max(before) / 0.3048:.1f} ft where it returns; bending "
            "its path so the passes agree, and building it again"
        )
        if not (fixed / "path_correct" / "DONE.json").exists():
            every = ["--rounds", "5", "--hold-out", "0"]  # (every return in the fit: 261221)
            if self._run("path_correct", "--work", base, "--out", fixed, "--raw", src.path, *every) != 0:
                entry["path_correct"] = {"state": "could not be run"}
                self._step(f"{src.name}: the path correction could not be run; the scan is used as it was.")
                return
        made()
        seen, worse = self._seen_twice(base, fixed)
        if worse:  # (judged on the path alone, before anything is built from it)
            entry["path_correct"] = {"accepted": False, "seen_twice_before_after": seen}
            self._step(f"{src.name}: the path correction was not kept: {worse}. The scan is used as it was.")
            return
        if not self._written(fixed, base):
            args = [fixed if str(a) in (str(self.out / src.name), str(base)) else a for a in run_args] + [
                "--keep-old"
            ]
            rc = self._run("run", *args)
            if rc == 0 and not self._written(fixed, base) and src.name in self.ties:
                # no GPS: a bent path has its own local frame, so its points are placed again (Fen's Woodland house,
                # 261219: built in 35 minutes, then left out because it had no map files)
                rc = self._by_points(src, fixed, args)
            if rc != 0 or not self._written(fixed, base):
                entry["path_correct"] = {"state": "the rebuild failed"}
                self._step(f"{src.name}: building it again on the corrected path failed; the scan is used as it was.")
                return
        after = self._returns(fixed)
        rep = json.loads((fixed / "path_correct" / "DONE.json").read_text())
        last = (rep.get("rounds") or [{}])[-1]
        ho_before = ((rep.get("before") or {}).get("held_out") or {}).get("tie_mismatch_m", {}).get("median")
        ho_after = (last.get("held_out") or {}).get("tie_mismatch_m", {}).get("median")
        better = bool(after) and median(after) < median(before) and max(after) < max(before)
        # (Farmhouse, 261216: the returns went from 6.1 ft to 0.8 ft at worst, and the one held-out return from
        # 0.3 to 0.8 ft; compared with itself it "got worse", but nothing is left doubled: kept. A correction that
        # leaves a return, held out or not, doubled by more than DOUBLED_M is still refused)
        held_ok = ho_after is None or ho_after <= DOUBLED_M
        entry["path_correct"] = {
            "accepted": bool(better and held_ok),
            "returns_ft_before": [round(v / 0.3048, 2) for v in before],
            "returns_ft_after": [round(v / 0.3048, 2) for v in after],
            "held_out_tie_m_before_after": [ho_before, ho_after],
            "seen_twice_before_after": seen,
        }
        ft = lambda v: f"{max(v) / 0.3048:.1f} ft" if v else "?"  # noqa: E731
        if better and held_ok:
            self._corrected[src.name] = fixed
            self._step(
                f"{src.name}: path corrected: where the walk returns, its passes now disagree by up to {ft(after)} "
                f"(was {ft(before)}){self._seen_words(seen)}."
            )
        else:
            why = (
                "the returns didn't agree better"
                if not better
                else "a return held out of the fit was left doubled by more than 1 ft"
            )
            self._step(
                f"{src.name}: the path correction was not kept ({why}; up to {ft(after)} after, {ft(before)} before)."
            )

    def _height_drift(self, src, entry, run_args):
        """The tier for height drift along the walk (ARCHITECTURE §5.3): a scan that has a place on
        the map and an airborne scan under it is checked against the airborne ground along its
        walk. Only when its height wanders is the path corrected (straight up and down, nothing
        turned) and the points built again from it, in <scan>_height; the walls must stay as
        plumb as they were, or the uncorrected scan is kept."""
        from .scan.plumb import wall_tilt

        original = self.out / src.name
        base = self.work(src)
        if not (base / "3dep").exists() or not self.placed_on_map(src):
            return
        fixed = self.out / f"{src.name}_height"
        made = self._from_base(
            src,
            fixed,
            self.work(src),
            rule="returns within 12 m kept together; surfaces seen twice must still agree (261222)",
        )
        if not (fixed / "pathheight" / "DONE.json").exists():
            self._step(f"Checking {src.name}'s height along the walk against the airborne ground")
            if self._run("path_height", "--work", base, "--out", fixed) != 0:
                entry["height_drift"] = {"state": "could not be checked"}
                self._step(f"{src.name}: its height along the walk could not be checked against the airborne ground.")
                return
        rep = json.loads((fixed / "pathheight" / "DONE.json").read_text())
        made()  # (its record of which version of the scan it was made from)
        keep = (
            "accepted",
            "error_spread_ft_before",
            "error_spread_ft_after",
            "correction_ft_min_max",
            "held_out_spread_ft_before_after",
            "returns_kept_together",
            "note",
        )
        entry["height_drift"] = {k: rep.get(k) for k in keep}
        if not rep.get("accepted"):
            self._step(
                f"{src.name}: height along the walk spreads {rep.get('error_spread_ft_before')} ft "
                f"against the airborne ground; no correction ({rep.get('note')})."
            )
            return
        seen, worse = self._seen_twice(base, fixed)
        entry["height_drift"]["seen_twice_before_after"] = seen
        if worse:
            entry["height_drift"]["used"] = False
            self._step(f"{src.name}: the height correction along the walk was not kept: {worse}.")
            return
        self._step(
            f"{src.name}: its height wanders {rep.get('error_spread_ft_before')} ft along the walk. "
            "Correcting the path (straight up and down) and building its points again"
        )
        args = [a if a != original else fixed for a in run_args] + ["--keep-old"]
        if self._run("run", *args) != 0 or not self._written(fixed, base):
            self._step(f"{src.name}: the rebuild from the corrected path failed; the uncorrected scan is kept.")
            entry["height_drift"]["used"] = False
            return
        before, after = self._plumb(base, wall_tilt), self._plumb(fixed, wall_tilt)
        entry["height_drift"].update(walls_tilt_deg_before_after=[before, after])
        if before is not None and after is not None and after > before + 0.15:
            self._step(
                f"{src.name}: the correction leaned the walls ({before} to {after} deg), so the "
                "uncorrected scan is kept."
            )
            entry["height_drift"]["used"] = False
            return
        entry["height_drift"]["used"] = True
        self._corrected[src.name] = fixed
        self._step(
            f"{src.name}: height corrected along the walk (spread {rep.get('error_spread_ft_before')} "
            f"to {rep.get('error_spread_ft_after')} ft); walls {before} to {after} deg off plumb."
        )

    def _written(self, fixed: Path, base: Path) -> bool:
        """Was a corrected scan built to the end? To its map files where the scan it was made from has them; a scan
        with no place on the map has none, and is done once its cleaned points are there. (Fen's Woodland, 261219:
        without GPS, every correction was said to have failed and was left out.)"""
        stage = "export" if (base / "export" / "DONE.json").exists() else "clean"
        return (fixed / stage / "DONE.json").exists() and not (fixed / stage).is_symlink()

    def _level(self, src, entry, run_args):
        """A fix from the scan's own evidence (ARCHITECTURE §5): when its walls agree with each
        other that the whole scan leans, it is turned as one body so they stand plumb. Nothing is
        bent. It refuses when the walls disagree from place to place, or when the scan's ground
        would then fit the surveyed points (or, without them, the reference ground) worse."""
        original = self.out / src.name
        base = self.work(src)
        if not (base / "clean" / "DONE.json").exists():
            return
        fixed = self.out / f"{src.name}_level"
        made = self._from_base(src, fixed, self.work(src), rule="the walls must then stand straighter (261219)")
        if not (fixed / "level" / "DONE.json").exists():
            self._step(f"Checking whether {src.name}'s walls stand plumb")
            if self._run("level", "--work", base, "--out", fixed) != 0:
                entry["level"] = {"state": "could not be checked"}
                self._step(f"{src.name}: its walls could not be checked; the scan is used as it is.")
                return
        rep = json.loads((fixed / "level" / "DONE.json").read_text())
        made()  # (its record of which version of the scan it was made from)
        keep = (
            "accepted",
            "tilt_deg",
            "walls_after_deg",
            "judged_by",
            "ground_misfit_ft_before_after",
            "halves_lean_along_and_across_deg",
            "checks",
            "note",
        )
        entry["level"] = {k: rep.get(k) for k in keep}
        if not rep.get("accepted"):
            tilt = rep.get("tilt_deg")
            said = "it has too few walls to say" if tilt is None else f"its walls lean {tilt} deg"
            self._step(f"{src.name}: {said}; {rep.get('note')}.")
            return
        args = [a if a != original else fixed for a in run_args] + ["--keep-old"]
        if self._run("run", *args) != 0 or not self._written(fixed, base):
            self._step(f"{src.name}: writing the levelled scan failed; the scan is used as it was.")
            entry["level"]["used"] = False
            return
        entry["level"]["used"] = True
        self._corrected[src.name] = fixed
        self._step(
            f"{src.name}: the whole scan leaned {rep.get('tilt_deg')} deg by its walls; turned as one body "
            f"so they stand plumb (now {rep.get('walls_after_deg')} deg; judged by {rep.get('judged_by')})."
        )

    def _shear(self, src, entry, run_args):
        """The last height tier (ARCHITECTURE §5.3): what still disagrees with the airborne ground
        after the offset and the path's height, taken out as a smooth surface (every point straight
        up or down; gentle around walls). Runs only when the ground still disagrees and is kept
        only when ground it never saw improves; the sheared scan is in <scan>_shear."""
        original = self.out / src.name
        base = self.work(src)
        if not (base / "3dep").exists() or not self.placed_on_map(src):
            return
        fixed = self.out / f"{src.name}_shear"
        made = self._from_base(src, fixed, self.work(src))
        if not (fixed / "shear" / "DONE.json").exists():
            self._step(f"Checking what is left of {src.name}'s ground against the airborne ground")
            if self._run("shear", "--work", base, "--out", fixed, "--spacing-ft", self.shear_spacing_ft) != 0:
                entry["shear"] = {"state": "could not be checked"}
                self._step(f"{src.name}: the last ground check could not be run; the scan is used as it is.")
                return
        rep = json.loads((fixed / "shear" / "DONE.json").read_text())
        made()  # (its record of which version of the scan it was made from)
        keep = (
            "accepted",
            "within_1ft_before_after",
            "held_out_within_1ft_before_after",
            "correction_ft_min_max",
            "steepest_at_walls_deg",
            "note",
        )
        entry["shear"] = {k: rep.get(k) for k in keep}
        b, a = (round(100 * v) for v in rep.get("within_1ft_before_after", [0, 0]))
        if not rep.get("accepted"):
            self._step(
                f"{src.name}: {b} % of its ground is within 1 ft of the airborne ground; no loose shear "
                f"({rep.get('note')})."
            )
            return
        args = [x if x != original else fixed for x in run_args] + ["--keep-old"]
        if self._run("run", *args) != 0 or not self._written(fixed, base):
            self._step(f"{src.name}: writing the sheared scan failed; the scan is used without the shear.")
            entry["shear"]["used"] = False
            return
        entry["shear"]["used"] = True
        self._corrected[src.name] = fixed
        lo, hi = rep.get("correction_ft_min_max", [0, 0])
        self._step(
            f"{src.name}: a loose shear of {lo} to {hi} ft was applied (ground within 1 ft: {b} % to "
            f"{a} %); no wall leaned by more than {rep.get('steepest_at_walls_deg')} deg."
        )

    @staticmethod
    def _plumb(work, wall_tilt):
        from .scan.colorize import read_ply

        try:
            r = read_ply(work / "clean" / "cloud_clean_local.ply")
        except OSError:
            return None
        import numpy as np

        return wall_tilt(np.c_[r["x"], r["y"], r["z"]], np.c_[r["nx"], r["ny"], r["nz"]])["tilt_deg"]

    def _give_survey(self, src):
        """Put the surveyed points where the height steps look for them (<work>/reference), with
        their side files (a shapefile is several files)."""
        import shutil

        folder = self.work(src) / "reference"
        for p in self.survey_points:
            if not p.is_file():
                self._step(f"The surveyed points {p.name} aren't there, so heights are held to the airborne scan.")
                continue
            folder.mkdir(parents=True, exist_ok=True)
            for part in p.parent.glob(p.stem + ".*"):
                if not (folder / part.name).exists():
                    shutil.copy2(part, folder / part.name)

    def _more_shear(self, src, entry, run_args):
        """After the loose shear: the points shear when surveyed points were given (RDG's Emlid
        process: the scan's ground onto the points, its own shape kept between them), then the
        tight shear when a person asked for it. Each is in its own folder and used only if accepted."""
        original = self.out / src.name
        for key, flag, suffix, wanted in (
            ("points_shear", "--to-points", "_points", bool(self.survey_points)),
            ("tight_shear", "--tight", "_tight", self.tight_shear),
        ):
            base = self.work(src)
            if not wanted or not self.placed_on_map(src) or not (base / "3dep").exists():
                continue
            if key == "points_shear" and not (base / "reference").exists():
                continue
            fixed = self.out / f"{src.name}{suffix}"
            made = self._from_base(src, fixed, base)
            if not (fixed / "shear" / "DONE.json").exists():
                what = (
                    "your surveyed points"
                    if key == "points_shear"
                    else "the reference ground, tightly (as you asked)"
                )
                self._step(f"Shearing {src.name}'s ground to {what}")
                if self._run("shear", "--work", base, "--out", fixed, flag) != 0:
                    entry[key] = {"state": "could not be run"}
                    self._step(f"{src.name}: that shear could not be run; the scan is used without it.")
                    continue
            rep = json.loads((fixed / "shear" / "DONE.json").read_text())
            made()  # (its record of which version of the scan it was made from)
            entry[key] = {
                k: rep.get(k)
                for k in (
                    "accepted",
                    "checks",
                    "correction_ft_min_max",
                    "left_out_rms_ft_before_after",
                    "within_1ft_before_after",
                    "steepest_at_walls_deg",
                    "note",
                )
            }
            if not rep.get("accepted"):
                failed = [k.replace("_", " ") for k, v in (rep.get("checks") or {}).items() if not v]
                why = f"it did not pass these checks: {'; '.join(failed)}" if failed else rep.get("note")
                self._step(f"{src.name}: that shear was not applied ({why}).")
                continue
            args = [x if x != original else fixed for x in run_args] + ["--keep-old"]
            if self._run("run", *args) != 0 or not self._written(fixed, base):
                self._step(f"{src.name}: writing the sheared scan failed; the scan is used without that shear.")
                continue
            entry[key]["used"] = True
            self._corrected[src.name] = fixed
            lo, hi = rep.get("correction_ft_min_max", [0, 0])
            self._step(
                f"{src.name}: sheared by {lo} to {hi} ft; no wall leaned by more than "
                f"{rep.get('steepest_at_walls_deg')} deg."
            )

    def _quality(self, built: list):
        """The quality map of the finished site (ARCHITECTURE §7): point density, the scans' ground
        against the reference ground, and where scans disagree with each other. It changes nothing."""
        cloud = (self.record.get("outputs") or {}).get("classify")
        if not cloud or not Path(cloud).exists():
            return
        anchor = next((s for s in built if s.name == (self.record.get("anchor") or {}).get("scan")), built[0])
        folder = Path(cloud).parent / "quality"
        self._step("Drawing the quality map")
        if self._run("quality", "--cloud", cloud, "--work", self.work(anchor), "--out", folder) != 0:
            why = self._last.rstrip(".") or "see the log"
            self._step(f"The quality map could not be drawn ({why}); everything else is as it was.")
            return
        rep = json.loads((folder / "quality.json").read_text())
        self.record["outputs"]["quality"] = rep.get("files", {})
        self.record["quality"] = {k: rep.get(k) for k in ("ground_vs_reference", "scans_disagree", "note")}
        said = []
        g, d = rep.get("ground_vs_reference"), rep.get("scans_disagree")
        if g:
            said.append(
                f"{g['within_1_ft_pct']} % of the scans' ground is within 1 ft of the reference ground "
                f"({g['more_than_2_ft_pct']} % is more than 2 ft off)"
            )
        if d:
            said.append(
                f"where scans overlap, their grounds are typically {d['median_ft']} ft apart "
                f"({d['more_than_1_ft_pct']} % more than 1 ft)"
            )
        self._step("Quality map: " + ("; ".join(said) if said else rep.get("note") or "density only") + ".")
        self._save()

    def _add_products(self) -> bool:
        """When this site is finished and only an add-on (a mesh, a splat) is new or has new settings, make it from
        the finished scans and stop there: nothing is built or merged again. False when there is more to do."""
        try:
            old = json.loads((self.out / "site.json").read_text())
        except (OSError, ValueError):
            return False
        scans = old.get("scans") or {}
        built = [s for s in self.sources if (scans.get(s.name) or {}).get("state") == "built"]
        works = {s.name: Path(scans[s.name].get("work_final") or "") for s in built}
        same = {s.name for s in self.sources} == set(scans) and old.get("epsg") == self.epsg
        if not (self.products and old.get("state") == "done" and built and same):
            return False
        if not all(str(w) != "." and (w / "clean" / "DONE.json").exists() for w in works.values()):
            return False  # (built by an earlier version, or its working files were cleared)
        self.record = old
        self.record.pop("remerge", None)  # (said once, after the merge it was about)
        self._corrected.update(works)
        self._save(state="running", now="Making the add-ons from the finished scans")
        self._phase("products")
        self._products(built)
        self._deliver_products(built)
        self._save(state="done", now=None, finished=time.strftime("%Y-%m-%d %H:%M:%S"))
        return True

    def _set_up_products(self, w: Path) -> list:
        """The add-ons' settings into the scan's config.json; the stages to make again because theirs changed."""
        path = w / "config.json"
        cfg = json.loads(path.read_text()) if path.exists() else {}
        redo = []
        for stage, section in (
            ("mesh", "mesh"),
            ("splat_dataset", "splat_dataset"),
            ("textured", "texture"),
            ("splats", "splats"),
        ):
            want = self.product_settings.get(section)
            if want is None:
                continue
            have = {k: v for k, v in (cfg.get(section) or {}).items() if k != "dataset"}
            if have != want and (w / stage / "DONE.json").exists():
                redo.append(stage)
            cfg[section] = dict(want)
        path.write_text(json.dumps(cfg, indent=1))
        return redo

    def _refined(self, src, w: Path, made_again: bool) -> bool:
        """The cameras lined up with each other by COLMAP before training (decision D27), in a photo set of its own.
        False when COLMAP isn't here or it failed: said, and the splat is trained without."""
        import shutil

        if not shutil.which("colmap"):
            self._step(
                "Refining the cameras was asked for, but COLMAP isn't on this computer (on a Mac: brew install "
                "colmap), so the splat is made without it."
            )
            return False
        self._step(f"Lining up the photos of {src.name} with COLMAP (slow)")
        args = ["--work", w, "--dataset", "splat_dataset", "--out-name", "splat_refined"]
        if made_again:
            shutil.rmtree(w / "colmap", ignore_errors=True)
            shutil.rmtree(w / "splat_refined", ignore_errors=True)
        ok = (
            self._run("refine_cameras", *args) == 0 and (w / "splat_refined" / "sparse" / "0" / "images.txt").exists()
        )
        if not ok:
            self._step(f"COLMAP couldn't line up the photos of {src.name}, so its splat is made without it.")
        return ok

    def _products(self, built: list):
        """The add-ons asked for (a mesh, a splat), made from each built scan. Nothing else waits
        on them, and one failing is said, not fatal."""
        given = self.product_settings
        for src in built:
            w = self.work(src)
            redo = self._set_up_products(w)
            made = self.record["scans"][src.name].setdefault("products", {})
            base = ["--raw", src.path, "--work", w, "--epsg", self.epsg, "--skip", "person_masks", "--keep-old"]

            def run(until, again=(), extra=(), base=base):
                more = ["--redo", *again] if again else []
                return self._run("run", *base, "--until", until, *more, *extra) == 0

            for product in self.products:
                if product == "mesh":
                    self._step(f"Building a mesh of {src.name}")
                    ok = run("mesh", [r for r in redo if r == "mesh"]) and (w / "mesh" / "DONE.json").exists()
                    if ok and given.get("textured"):
                        self._step(f"Laying the photos of {src.name} on its mesh")
                        again = [r for r in redo if r in ("splat_dataset", "textured")]
                        if "mesh" in redo and (w / "textured" / "DONE.json").exists() and "textured" not in again:
                            again.append("textured")
                        if not (run("textured", again) and (w / "textured" / "DONE.json").exists()):
                            self._step(f"The photos couldn't be laid on {src.name}'s mesh; the plain one is kept.")
                        redo = [r for r in redo if r != "splat_dataset"]  # (made again just now)
                else:
                    if not self.brush or not Path(self.brush).exists():
                        made[product] = "failed"
                        self._step(
                            f"A Gaussian splat of {src.name} was asked for, but the Brush program wasn't "
                            "given (or isn't there), so no splat was made. Splats also need a graphics card."
                        )
                        self._save()
                        continue
                    ok = run("splat_dataset", [r for r in redo if r == "splat_dataset"])
                    if ok and given.get("refine") and self._refined(src, w, "splat_dataset" in redo):
                        cfg = json.loads((w / "config.json").read_text())
                        cfg.setdefault("splats", {})["dataset"] = str(w / "splat_refined")
                        (w / "config.json").write_text(json.dumps(cfg, indent=1))
                        if (w / "splats" / "DONE.json").exists() and "splats" not in redo:
                            redo.append("splats")
                    self._step(f"Training a Gaussian splat of {src.name} (slow; needs a graphics card)")
                    again = ["splats"] if "splats" in redo else []
                    if again and (w / "splats" / "trim_report.json").exists():
                        (w / "splats" / "trim_report.json").unlink()
                    ok = (
                        ok
                        and run("splats_trimmed", again, ["--brush", self.brush])
                        and (w / "splats" / "DONE.json").exists()
                    )
                if ok:  # in feet, as everything a person sees
                    only = ["mesh", "textured"] if product == "mesh" else ["splat"]
                    ok = self._run("to_feet", "--work", w, "--only", *only) == 0
                made[product] = str(w / "feet") if ok else "failed"
                if not ok:
                    self._step(f"The {product} of {src.name} could not be made (see the log).")
                self._save()
        self._save(product_settings=given, products=self.products)

    def _deliver_products(self, built: list):
        """The finished meshes and splats, in feet, beside the other finished files: mesh/<scan>/, splat/<scan>/."""
        if not self.deliver:
            return
        for src in built:
            for product, where in (self.record["scans"].get(src.name, {}).get("products") or {}).items():
                names = ["mesh_ft.ply", "textured"] if product == "mesh" else ["splat_ft.ply"]
                for n in names if where != "failed" else ():
                    p = Path(where) / n
                    for f in sorted(p.iterdir()) if p.is_dir() else [p] if p.is_file() else []:
                        dst = self.deliver / product / src.name / f.name
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        _link(f, dst)
                        self.record["outputs"].setdefault("products", {}).setdefault(product, {})[src.name] = str(
                            dst.parent
                        )

    def _deliver(self, built: list):
        """Put the finished files where a person looks for them (Fen 261212): the merged cloud, its
        smoothed copy and the walking paths in the delivery folder itself; each scan on its own in
        scans/; the quality map in quality/; a mesh or splat in its own folder; a README saying
        what each is. They are links to the working files where the disk allows (no second copy on
        disk), copies otherwise. Clearing the working files later leaves these whole."""
        if not self.deliver:
            return
        outs = self.record.get("outputs") or {}
        d, b, n = self.deliver, self.backend, self.name
        made, lines = {}, []

        def put(src, dst, what):
            src, dst = Path(src), Path(dst)
            if not str(src) or not src.is_file():
                return None
            dst.parent.mkdir(parents=True, exist_ok=True)
            _link(src, dst)
            lines.append(f"{dst.relative_to(d) if dst.is_relative_to(d) else dst}: {what}")
            return str(dst)

        made["classify"] = put(
            outs.get("classify") or "",
            b / f"{n}_scan_unclassified.laz",
            "the ground scans as measured, placed and merged (strays removed, nothing smoothed), not "
            "classified yet: the run classifies this one.",
        )
        made["smoothed"] = put(
            outs.get("smoothed") or "",
            b / f"{n}_scan_smoothed_unclassified.laz",
            "the same, smoothed and with one scan kept per 3 cm spot (what the mesh and splat are made from): "
            "for looking at, not measuring, and not classified.",
        )
        made["paths"] = put(outs.get("paths") or "", d / f"{n}_scan_paths.gpkg", "where each scan was walked.")
        if not made["classify"] and not outs.get("not_placed"):
            return
        if len(built) > 1 and outs.get("classify"):
            mine = sorted(Path(outs["classify"]).parent.glob("scan_*.laz"))
            self._take_away(b / "scans", "scan_*.laz", {f.name for f in mine})
            for f in mine:
                put(f, b / "scans" / f.name, "one scan on its own (smoothed), placed as in the merged cloud.")
        # what the merge left out, to pick transform points on (Fen 261220); apart from scans/, whose files are moved
        # when the merged scan is adjusted
        out_of_it = {n: Path(f) for n, f in (outs.get("not_placed") or {}).items()}
        self._take_away(b / NOT_PLACED, "*_local_ft.laz", {f"{n}_local_ft.laz" for n in out_of_it})
        left = {
            n: put(
                f,
                b / NOT_PLACED / f"{n}_local_ft.laz",
                "NOT in the merged cloud: this scan in its own local feet, to pick transform points on."
                if outs.get("on_map")
                else "not on the map yet, in local feet: what to pick transform points on.",
            )
            for n, f in out_of_it.items()
        }
        quality = {}
        for key, tif in (outs.get("quality") or {}).items():
            got = put(tif, b / "quality" / Path(tif).name, "quality map: " + key.replace("_", " ") + ".")
            if got:
                quality[key] = got
        self.record["working_outputs"] = dict(outs)
        outs.update({k: v for k, v in made.items() if v})
        outs["not_placed"] = {n: f for n, f in left.items() if f}
        self._deliver_products(built)
        if quality:
            outs["quality"] = quality
        text = [
            f"{d.name}: the ground scans of {n}, built by Ridge Points {__version__}",
            "",
            "What to use:",
            *["  " + x for x in lines],
            "",
            "After the ground, buildings and trees are found, the labelled cloud is written here too",
            "(class, TreeID, BuildingID and height above ground on every point), with style files (.qml):",
            f"  {n}_ground_scan_FINAL.copc.laz: THE FINAL ONE. The smoothed scans (thinner walls, fewer points),",
            "    each point labelled from the nearest point of the every-point cloud.",
            "",
            "backend/: Ridge Points' own (Fen 261220: only what a person opens on top). The merged scans before",
            "they were classified and smoothed, every point labelled, each scan on its own, the scans not placed,",
            "the quality maps, and working/: everything made on the way (each scan's stages, the merge, logs), which",
            "lets a run carry on where it stopped and lets scans be located and merged again. Nothing above",
            "needs it.",
        ]
        (d / "README.txt").write_text("\n".join(text) + "\n")
        outs["readme"] = str(d / "README.txt")
        self._step(f"The finished files are in {d}.")

    def _take_away(self, folder: Path, pattern: str, keep: set):
        """Finished files of an earlier merge that this one doesn't have (it numbers its scans anew), with the index
        QGIS wrote beside each."""
        for f in folder.glob(pattern) if folder.is_dir() else []:
            if f.name in keep or f.name.endswith(".copc.laz"):
                continue
            try:
                f.unlink()
                f.with_name(f.stem + ".copc.laz").unlink(missing_ok=True)
            except OSError as e:
                self._step(f"{f.name} is from an earlier merge and couldn't be removed ({e}).")

    def _give_airborne(self, src):
        """Put the airborne scan where the placing stages look for it (<work>/3dep): a link, or a
        copy where links aren't allowed. The airborne file itself is only read. A scan with GPS is
        then fitted to it (align3dep); one placed by transform points takes its height from it
        (tiesheight)."""
        import shutil

        folder = self.work(src) / "3dep"
        for a in self.airborne:
            if not a.is_file():
                self._step(f"The airborne scan {a.name} isn't there, so scans are placed without it.")
                continue
            if a.suffix.lower() not in (".laz", ".las"):
                self._step(f"The airborne scan {a.name} isn't a LAZ or LAS file, so it can't be used to place scans.")
                continue
            folder.mkdir(parents=True, exist_ok=True)
            link = folder / a.name
            if link.exists():
                continue
            try:
                os.symlink(a.resolve(), link)
            except OSError:
                shutil.copy2(a, link)

    def _done(self, src, stage: str) -> dict:
        try:
            return json.loads((self.work(src) / stage / "DONE.json").read_text())
        except (OSError, ValueError):
            return {}

    def placed_on_map(self, src) -> bool:
        """True when the scan's map files were written (it has a place on the map), or a person located it."""
        if (self.work(src) / "export" / "DONE.json").exists():
            return True
        try:
            return bool(json.loads((self.work(src) / "ties" / "placement.json").read_text()).get("located"))
        except (OSError, ValueError):
            return False

    def _check(self, src, entry):
        """Doubled areas: the scan checked against itself."""
        w = self.work(src)
        if not (w / "revisits" / "DONE.json").exists():
            self._step(f"Checking {src.name} against itself (places the walk returns to)")
            if self._run("revisit_check", "--work", w) != 0:
                entry["doubled_areas"] = "the check could not be run"
                self._step(
                    f"The doubled-area check failed on {src.name}; it is not known whether "
                    "this scan agrees with itself."
                )
                return
        r = self._done(src, "revisits")
        entry["doubled_areas"] = {
            k: r.get(k)
            for k in ("returns_found", "measurable", "flagged_over_10cm", "offset_m_median", "offset_m_max")
        }
        n = r.get("flagged_over_10cm") or 0
        if n:
            ft = (r.get("offset_m_max") or 0) / 0.3048
            self._step(
                f"{src.name}: {n} of {r.get('measurable')} places the walk returns to are "
                f"doubled by more than 4 in (up to {ft:.1f} ft). Path correction may help; "
                "trees traced from this scan are less reliable."
            )
        elif not r.get("measurable"):
            self._step(f"{src.name}: the walk never returns to a place it scanned, so drift could not be checked.")

    def choose_anchor(self, built: list):
        """(the anchor, why). The scan asked for, else the best-placed one: a scan fitted to
        airborne lidar before one placed by GPS; among GPS-placed scans the one whose GPS agrees
        best with its path; then the largest. (How much scans overlap is not yet measured: §5.2.)"""
        if self.anchor_wanted:
            for s in built:
                if s.name == self.anchor_wanted:
                    return s, "chosen by you"
            self.say(f"The anchor you asked for ({self.anchor_wanted}) was not built; choosing one.")

        def score(s):
            fitted = bool(self._done(s, "align3dep").get("accepted"))
            res = (self._done(s, "georeference").get("residual_used_horizontal_m") or {}).get("median")
            pts = self._done(s, "asmeasured").get("points_out") or 0
            return (self.placed_on_map(s), fitted, -(res if res is not None else 1e9), pts)

        best = max(built, key=score)
        placed, fitted, res, _pts = score(best)
        if not placed:
            return best, "no scan has a place on the map (no GPS); the largest scan is the anchor"
        if fitted:
            return best, "it fitted the airborne lidar"
        if res <= -1e9:  # (no GPS: Fen's log said it agreed with it to 1000000000.0 m)
            return best, "it is placed by your transform points, and is the largest scan with a place on the map"
        return best, f"its GPS agrees best with its walking path (median {-res:.1f} m off)"

    def _merge_from(self, anchor, built) -> dict:
        """What a merge is made from, beyond the scans' points: which scans, where each was placed (by transform
        points or GPS), its cleaned points (their fingerprint) and the code that merges. (Fen's
        Woodland, 261219: points given after a first merge changed nothing, because that merge was used again.)"""
        import hashlib

        def read(p: Path) -> str:
            return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.is_file() else ""

        place = ("ties/placement.json", "georeference/transform.json")
        return {
            "code": content.code_print(*MERGE_CODE),
            "anchor": anchor.name,
            "max_median_cm": self.max_median_cm,
            "scans": {
                s.name: [
                    str(self.work(s)),
                    *(read(self.work(s) / p) for p in place),
                    (content.record(self.work(s) / "clean" / "DONE.json") or {}).get("print") or "",
                ]
                for s in built
            },
        }

    def _merge_stands(self, merged: Path, now: dict, built: list) -> str:
        """ "" when the last merge was made from what is here now, else why it has to be made again."""
        try:
            had = json.loads((merged / "made_from.json").read_text())
        except (OSError, ValueError):
            return "It isn't known what the last merge was made from"
        at = (merged / "DONE.json").stat().st_mtime
        for s in built:
            mine, was = now["scans"][s.name], (had.get("scans") or {}).get(s.name) or []
            if len(was) > 3 and was[3] and mine[3]:
                again = was[3] != mine[3]
            else:  # (built or merged before 0.8.9: by time)
                again = (self.work(s) / "clean" / "DONE.json").stat().st_mtime > at
            if again and was:
                return f"{s.name} was built again since the last merge, and came out different"
        if had.get("engine") in SAME_MERGE:  # (its record names the version, not the code: the same code)
            had = {**{k: v for k, v in had.items() if k != "engine"}, "code": now["code"]}
        plain = lambda d: {**d, "scans": {k: v[:3] for k, v in (d.get("scans") or {}).items()}}  # noqa: E731
        if plain(had) != plain(now):
            return "What the last merge was made from has changed (scans, transform points or how scans are merged)"
        return ""

    def _why_left_out(self, src) -> str:
        """Why the merge left a scan out, in plain words. (Fen 261219: four of five scans were missing from the
        results, and nothing but a line in the log said so.)"""
        walls = "its walls couldn't be matched to the other scans' (a doubtful fit is refused, not guessed)"
        try:
            ties = json.loads((self.work(src) / "ties" / "placement.json").read_text()).get("source") == "ties"
        except (OSError, ValueError):
            ties = False
        if not ties and src.name in self._ties_refused:
            why = f"{walls}, and the transform points given for it couldn't be used: {self._ties_refused[src.name]}"
        elif not ties:
            why = f"{walls}, and it has no transform points of its own to place it by"
        elif not self._done(src, "tiesheight").get("accepted"):
            why = (
                f"{walls}, and its transform points give no height (its ground couldn't be matched to an airborne "
                "scan's)"
            )
        else:
            why = f"{walls}, and its transform points couldn't be used with the scan the others are placed on"
        r = self._done(src, "revisits")
        ft = (r.get("offset_m_max") or 0) / 0.3048
        if r.get("flagged_over_10cm") and ft >= 1:
            why += f"; its walk also doubles itself by up to {ft:.1f} ft"
        return why

    def _merge(self, built: list):
        anchor, why = self.choose_anchor(built)
        self.record["anchor"] = {"scan": anchor.name, "why": why}
        if len(built) == 1:
            self._step(f"One scan ({anchor.name}): nothing to merge.")
            e = self.work(anchor) / "export"
            if self.placed_on_map(anchor):
                self.record["outputs"] = {
                    "classify": str(e / "cloud_asmeasured.laz"),
                    "smoothed": str(e / "cloud_clean.laz"),
                    "paths": str(e / "path.gpkg"),
                    "on_map": True,
                }
            else:
                self._step(f"{anchor.name} is built, but has no GPS, so it has no place on the map yet: {PLACE_IT}.")
                alone = self.out / "unplaced" / f"unplaced_{self.work(anchor).name}_local_ft.laz"
                rc = self._run("gis_export", "--alone", self.work(anchor), "--out", alone)
                self.record["outputs"] = {
                    "on_map": False,
                    "not_placed": {anchor.name: str(alone)} if rc == 0 and alone.is_file() else {},
                }
            return
        self._step(f"Merging {len(built)} scans onto {anchor.name} (the anchor: {why})")
        merged = self.out / "merged"
        others = [self.work(s) for s in built if s is not anchor]
        mk, made_from = merged / "DONE.json", merged / "made_from.json"
        now = self._merge_from(anchor, built)
        if mk.exists():
            why_again = self._merge_stands(merged, now, built)
            if why_again:
                self._step(f"{why_again}: merging again.")
                mk.unlink()
            else:
                self._step("The last merge is used as it is: nothing it was made from has changed.")
        if not mk.exists():
            rc = self._run(
                "merge_scans",
                "--anchor",
                self.work(anchor),
                "--scans",
                *others,
                "--out",
                merged,
                "--max-median-cm",
                self.max_median_cm,
            )
            if rc != 0:
                self._step("The merge failed; each scan's own files are still in its folder.")
                self.record["outputs"] = {"on_map": False}
                return
            made_from.write_text(json.dumps(now))
        self._merged(anchor, built)

    def remerge(self, located: list) -> dict:
        """The finished site merged again with these scans where a person located them (Fen 261220; tried first by
        scan/locate.py). Nothing is built again; the scans already in the merge keep their place, and those still left
        out aren't tried again (matching every scan's walls took 77 minutes on Woodland's five)."""
        from .scan.locate import take_up

        try:
            old = json.loads((self.out / "site.json").read_text())
            one = sum(s.get("state") == "built" for s in (old.get("scans") or {}).values()) == 1
            merge = {} if one else json.loads((self.out / "merged" / "DONE.json").read_text())
        except (OSError, ValueError):
            self._step("There is no finished merge here to add to: press Run.")
            self._save(state="failed", now=None)
            return self.record
        self.record = old
        scans = old.get("scans") or {}
        self.record.pop("remerge", None)
        built = [s for s in self.sources if (scans.get(s.name) or {}).get("state") == "built"]
        self._corrected.update({s.name: Path(scans[s.name].get("work_final") or self.out / s.name) for s in built})
        self._save(state="running", now="Merging again with the scans you located")
        self._phase("merge")
        by_name = {s.name: s for s in built}
        anchor = by_name.get((old.get("anchor") or {}).get("scan"))

        def stop(why):
            self._step(f"The scans weren't merged again: {why}. The last merge stands.")
            self.record["remerge"] = {"failed": why}
            self._save(state="done", now=None)
            return self.record

        for n in located:
            report = self.out / "locate" / n / "report.json"
            if n not in by_name or not report.exists() or not json.loads(report.read_text()).get("ok"):
                return stop(f"{n} hasn't been previewed with a place and a height")
        gone = [s.name for s in built if not (self.work(s) / "clean" / "cloud_clean_local.ply").exists()]
        if anchor is None or gone:
            return stop("the working files were cleared, so Run New is needed")
        if not self.placed_on_map(anchor) and anchor.name not in located:
            return stop(f"locate {anchor.name} too: the others are merged onto it, and it has no place on the map")
        for n in located:
            take_up(self.out, n, self.work(by_name[n]))
            self._step(f"{n} goes where you located it.")
        if len(built) == 1:  # nothing to merge: its map files, where it was located
            args = ["--raw", anchor.path, "--work", self.work(anchor), "--epsg", self.epsg, "--until", "export"]
            if self._run("run", *args, "--skip", "person_masks", "--redo", "export", "--keep-old") != 0:
                return stop(f"its map files couldn't be written ({self._last or 'see the log'})")
            self._merge(built)
            self._quality(built)
            self._deliver(built)
            self.record["remerge"] = {"located": list(located)}
            self._save(state="done", now=None, finished=time.strftime("%Y-%m-%d %H:%M:%S"))
            return self.record
        called = {self.work(s).name: s.name for s in built}
        before = merge.get("scans") or {}
        in_it = [n for n in (merge.get("merge") or {}).get("scans_in_order", []) if called.get(n) != anchor.name]
        again = [
            n for n in in_it if called.get(n) in located or str(before.get(n, {}).get("method", "")).startswith("4")
        ]
        new = [self.work(by_name[n]).name for n in located if n != anchor.name]
        others = [self.work(s) for s in built if s is not anchor]
        merged = self.out / "merged"
        rc = self._run(
            "merge_scans",
            "--anchor",
            self.work(anchor),
            "--scans",
            *others,
            "--out",
            merged,
            "--max-median-cm",
            self.max_median_cm,
            "--keep",
            *[n for n in in_it if n not in again],
            "--by-points",
            *dict.fromkeys([*again, *new]),
        )
        if rc != 0:
            return stop(f"the merge failed ({self._last or 'see the log'})")
        (merged / "made_from.json").write_text(json.dumps(self._merge_from(anchor, built)))
        self._merged(anchor, built)
        self._quality(built)
        self._deliver(built)
        self.record["remerge"] = {"located": list(located)}
        self._save(state="done", now=None, finished=time.strftime("%Y-%m-%d %H:%M:%S"))
        return self.record

    def _merged(self, anchor, built: list):
        """After a merge: its map files, what it holds and what it left out, and why."""
        merged = self.out / "merged"
        others = [self.work(s) for s in built if s is not anchor]
        rc = self._run(
            "gis_export", "--merge", merged, "--works", self.work(anchor), *others, "--anchor-raw", anchor.path
        )
        rep = json.loads((merged / "DONE.json").read_text())
        # the merge names a scan by its folder (Fields_path once corrected); the results go by the recording's name
        # (Woodland, 261220: two corrected scans left out would have gone unsaid)
        called = {self.work(s).name: s.name for s in built}
        left = [called.get(n, n) for n in rep.get("merge", {}).get("not_placed", [])]
        why = {s.name: self._why_left_out(s) for s in built if s.name in left}
        self.record["merge"] = {
            "placed": [called.get(n, n) for n in rep.get("merge", {}).get("scans_in_order", [])],
            "not_placed": left,
            "why": why,
        }
        for n in left:
            self._step(f"{n} is NOT in the merged scan: {why.get(n, 'its fit was refused')}.")
        for n, r in (rep.get("scans") or {}).items():
            if str(r.get("method", "")).startswith("4"):
                off = r.get("wall_tile_median_cm_all")
                self._step(
                    f"{called.get(n, n)} is where its own transform points put it"
                    + (f" (where both saw a wall they are {off:.0f} cm apart in the middle)" if off else "")
                    + ". Check where the scans overlap: walls and ground can show twice there."
                )
        gis = merged / "gis"
        on_map = self.placed_on_map(anchor)
        if rc != 0 or not (gis / "merged_asmeasured.laz").exists():
            self._step("The merged map files could not all be written; see the log above.")
        self.record["outputs"] = {
            "classify": str(gis / "merged_asmeasured.laz"),
            "smoothed": str(gis / "merged.laz"),
            "paths": str(gis / "paths.gpkg"),
            "readme": str(gis / "README.txt"),
            "on_map": on_map,
            "not_placed": {
                s.name: str(f)
                for s in built
                if s.name in left and (f := gis / f"unplaced_{self.work(s).name}_local_ft.laz").is_file()
            },
        }
        if not on_map:  # (Fen 261220: a new site; what places the anchor places every scan merged onto it)
            self._step(
                f"No scan has a place on the map yet, so the merged scans are in {anchor.name}'s local feet: "
                f"{PLACE_IT}."
            )
            if (gis / "merged.laz").is_file():
                self.record["outputs"]["not_placed"][anchor.name] = str(gis / "merged.laz")
