"""Where a whole run stands: "Step 3 of 11", and about how long is left (Fen 261220).

A run is several jobs one after another: each recording built and corrected by the scan engine, the merge, any mesh or
splat, then finding the ground, buildings and trees. `Overall` lists them as steps and estimates the time from what
each took on past runs (the figures below), the size of each recording, and how fast this computer has been so far.

The figures are from 70 stage records and 6 merges on one workstation (Dec 2026): five sites, recordings of 2 to 32
minutes. Building a recording follows its length closely; whether it then needs correcting (built again, once or
twice) is only known once it is built, so that part is an average until then. An estimate, always said as "about".
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

GB_PER_K = 0.105  # a recording's lidar file, GB per 1,000 sweeps (100 seconds of walking)
STAGES = {  # minutes per 1,000 sweeps
    "ingest": 0.12,
    "trajectory": 0.25,
    "refine": 2.8,
    "cloud": 2.8,
    "asmeasured": 0.05,
    "clean": 0.45,
    "export": 0.05,
}
CORRECTING = 0.9  # checks and corrections after it, as a share of the time to build it (0 to 2)
MERGE_MIN = 17.0  # for each scan after the first (65 to 76 minutes for five)
REMERGE_MIN = 4.0
MESH, TEXTURED = 0.6, 12.0  # per 1,000 sweeps
FIND_MIN = 6.0
PHOTO, PHOTO_MIN = 0.7, 4.0  # the ground photo: per 1,000 sweeps; when the recordings' size isn't known
WRITE_MIN = 0.25  # minutes per million points to write a labelled cloud (PDAL; no progress shown while it does)
ENOUGH = 5.0  # minutes of measured work before this run's own pace is trusted over the usual one
FIXES = ("", "_path", "_height", "_cut", "_level", "_shear")  # a scan's folder, and its corrected ones
FIND = (  # (key, title, from this percent of the finding run)
    ("find:ground", "Finding the ground", 0.0),
    ("find:buildings", "Finding buildings", 58.0),
    ("find:trees", "Finding trees", 64.0),
    ("find:files", "Labelling the points and writing the files", 80.0),
)


@dataclass
class Step:
    key: str
    title: str
    minutes: float  # what it usually takes


def size_of(recording) -> float:
    """A recording's length in thousands of sweeps, from the size of its lidar file."""
    try:
        return sum(f.stat().st_size for f in Path(recording).glob("LIDAR*.bag")) / 1e9 / GB_PER_K
    except OSError:
        return 0.0


def _read(path) -> dict:
    try:
        got = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _at(text) -> float | None:
    """The engine's written time as seconds since 1970."""
    try:
        return time.mktime(time.strptime(str(text), "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None


class Overall:
    """The steps of one run and the time left. scans: [(name, thousands of sweeps)]; products: of "mesh", "textured",
    "splat"; find: is finding the ground, buildings and trees part of it; pace: this computer against the figures
    above, from its last run (1.0: the same; None: not known yet); find_minutes: what finding took here last time."""

    def __init__(
        self,
        scans=(),
        products=(),
        find=True,
        buildings=True,
        trees=True,
        remerge=False,
        pace=None,
        find_minutes=None,
        write_rate=None,
        photo=False,
        photo_minutes=None,
    ):
        self.scans, self.products = dict(scans), tuple(products)
        self.known, self.pace = pace is not None, float(pace or 1.0)
        self.remerge = remerge
        self.find_minutes = find_minutes
        self.measured = 0.0  # minutes of usual work measured in this run
        # writing a labelled cloud (PDAL tells nothing until it ends: Fen 261220, "stuck at 95%"): minutes per million
        # points on this computer, from its last run; the one being written and since when
        self.write_rate, self.write_known = float(write_rate or WRITE_MIN), write_rate is not None
        self._writing, self.write_said = None, None
        self.best = 0.0  # the bar never goes back
        n, steps = len(self.scans), []
        build = sum(STAGES.values())
        if not remerge:
            for i, (name, k) in enumerate(self.scans.items(), start=1):
                which = f" ({i} of {n})" if n > 1 else ""
                steps.append(
                    Step(f"scan:{name}", f"Building the ground scan {name}{which}", k * build * (1 + CORRECTING))
                )
        if n:
            title = "Merging the ground scans" if n > 1 else "Checking the finished scan"
            steps.append(Step("merge", title, REMERGE_MIN if remerge else 1.0 + MERGE_MIN * (n - 1)))
        if n and self.products:
            each = ("mesh" in self.products) * MESH + ("textured" in self.products) * TEXTURED
            what = {"mesh": "mesh", "splat": "Gaussian splat"}
            named = " and ".join(what[p] for p in self.products if p in what)
            steps.append(Step("products", f"Making the {named}", sum(self.scans.values()) * each))
        if find:
            kept = [f for f in FIND if (buildings or f[0] != "find:buildings") and (trees or f[0] != "find:trees")]
            total = find_minutes or FIND_MIN
            for (key, title, start), end in zip(kept, [*(f[2] for f in kept[1:]), 100.0], strict=True):
                steps.append(Step(key, title, total * (end - start) / 100))
        if photo:
            usual = PHOTO * sum(self.scans.values()) or PHOTO_MIN
            steps.append(Step("photo", "Making the ground photo", photo_minutes or usual))
        self.steps = steps

    # ---------------------------------------------------------------- the scan engine's part

    def building(self, out, now: float | None = None) -> dict | None:
        """Where a run stands while the scan engine works in out: {"step", "of", "title", "fraction", "minutes"}."""
        out, now = Path(out), time.time() if now is None else now
        rec = _read(out / "site.json")
        phase = rec.get("phase") or {}
        where = [s.key for s in self.steps]
        if phase.get("key") not in where:
            return None
        i = where.index(phase["key"])
        jobs = {name: {f: _read(out / f"{name}{f}" / "job.json") for f in FIXES} for name in self.scans}
        self._measure(jobs, _at(rec.get("started")))
        spent = max(now - float(phase.get("at") or now), 0.0) / 60
        step = self.steps[i]
        if step.key.startswith("scan:"):
            name = step.key[5:]
            left = self._scan_left(name, jobs[name], phase, now)
        else:
            usual = step.minutes * self.pace
            left = max(usual - spent, 0.15 * spent, 0.5)
        return self._say(i, spent, left)

    def _measure(self, jobs, since):
        """This computer's pace, from the stages that were run (not found finished) since the run began."""
        usual = took = 0.0
        for name, folders in jobs.items():
            for job in folders.values():
                for stage, s in (job.get("stages") or {}).items():
                    began = _at(s.get("started")) if s.get("started") else None
                    if stage not in STAGES or s.get("state") != "done" or began is None or since is None:
                        continue
                    if began < since or not s.get("minutes"):
                        continue
                    want = STAGES[stage] * self.scans[name]
                    if want > 0.5 and s["minutes"] < 8 * want:  # (more than that: the computer slept)
                        usual, took = usual + want, took + float(s["minutes"])
        self.measured = usual
        if usual:
            before = getattr(self, "_usual_pace", None)
            if before is None:
                before = self._usual_pace = self.pace
            self.pace = (before * ENOUGH + took) / (ENOUGH + usual)

    def _stage_min(self, name, stage, folders) -> float:
        """What a stage of this scan should take: as it took in another of its folders, else the usual."""
        took = [(j.get("stages") or {}).get(stage, {}).get("minutes") for j in folders.values()]
        return max([float(t) for t in took if t] or [STAGES[stage] * self.scans[name] * self.pace])

    def _job_left(self, name, job, folders, now) -> float:
        left = 0.0
        for stage in STAGES:
            s = (job.get("stages") or {}).get(stage) or {}
            if s.get("state") in ("done", "skipped"):
                continue
            want = self._stage_min(name, stage, folders)
            if s.get("state") == "running":
                spent = max(now - (_at(s.get("started")) or now), 0.0) / 60
                want = max(want - spent, 0.1 * want, 0.1 * spent)
            left += want
        return left

    def _scan_left(self, name, folders, phase, now) -> float:
        build = sum(self._stage_min(name, s, folders) for s in ("refine", "cloud", "clean"))
        fixing = phase.get("correcting")
        if not fixing:
            return self._job_left(name, folders[""], folders, now) + CORRECTING * build
        spent = max(now - float(fixing), 0.0) / 60
        again = [
            self._job_left(name, j, folders, now) for f, j in folders.items() if f and j.get("state") == "running"
        ]
        return max([*again, CORRECTING * build - spent, 0.05 * build])

    # ---------------------------------------------------------------- finding the ground, buildings and trees

    def finding(self, percent: float, spent: float, text: str = "", now: float | None = None) -> dict | None:
        """The same while the ground, buildings and trees are found: percent of that done, after `spent` minutes.
        text: what the run says it is doing; while it writes a labelled cloud ("… (12.3 million points) …"), which
        PDAL does without a word, the time left in that step is estimated from the points and this computer's rate."""
        at = self._found(percent, spent, text, now)
        if at and at["minutes"] is not None:
            at["minutes"] += sum(s.minutes for s in self.steps if s.key == "photo")
        return at

    def photo(self, percent: float, spent: float) -> dict | None:
        """The same while the ground photo is made, the last step: percent of it done, after `spent` minutes of it."""
        if not self.steps or self.steps[-1].key != "photo":
            return None
        part = min(max(percent / 100, 0.0), 1.0)
        left = max(self.steps[-1].minutes - spent, 0.0)
        if part >= 0.1:
            left = (1 - part) * left + part * spent * (1 - part) / part
        all_ = sum(s.minutes for s in self.steps) or 1.0
        return self._out(len(self.steps) - 1, 1 - self.steps[-1].minutes * (1 - part) / all_, left)

    def _found(self, percent, spent, text, now) -> dict | None:
        at = self._finding(percent, spent)
        now = time.time() if now is None else now
        m = re.search(r"\(([\d.,]+) million points\)", text or "") if at else None
        if self._writing and (not m or self._writing[0] != text):  # one ended: this computer's rate, kept
            _what, began, mpts = self._writing
            took = (now - began) / 60
            if mpts > 0.5 and took > 0.2:
                self.write_rate, self.write_known = took / mpts, True
            self._writing = None
        if not m:
            self.write_said = None
            return at
        mpts = float(m.group(1).replace(",", ""))
        if self._writing is None:
            self._writing = (text, now, mpts)
        gone = (now - self._writing[1]) / 60
        want = mpts * self.write_rate
        left = max(want - gone, 0.5)
        at["minutes"] = left + (at["minutes"] or 0.0) * 0.1  # (what follows the writing is short)
        self.best = max(self.best, min(at["fraction"] + 0.15 * min(gone / max(want, 1e-6), 0.95), 0.99))
        at["fraction"] = self.best
        self.write_said = (
            "taking longer than expected, still writing (PDAL shows no progress while it writes)"
            if gone > want
            else "an estimate: PDAL shows no progress while it writes" + ("" if self.write_known else ", first try")
        )
        at["note"] = self.write_said
        return at

    def _finding(self, percent: float, spent: float) -> dict | None:
        kept = [(i, s) for i, s in enumerate(self.steps) if s.key.startswith("find:")]
        if not kept:
            return None
        starts = {f[0]: f[2] for f in FIND}
        i = max([i for i, s in kept if starts[s.key] <= percent] or [kept[0][0]])
        part = min(max(percent / 100, 0.0), 1.0)
        usual = self.find_minutes or FIND_MIN * self.pace
        left = max(usual * (1 - part), usual - spent)
        if part >= 0.1:
            left = (1 - part) * left + part * spent * (1 - part) / part
        elif not self.find_minutes:
            left = None if len(kept) == sum(s.key != "photo" for s in self.steps) else left  # (nothing to go by yet)
        all_ = sum(s.minutes for s in self.steps) or 1.0
        find = sum(s.minutes for _i, s in kept)
        before = sum(s.minutes for s in self.steps[: kept[0][0]])
        return self._out(i, (before + part * find) / all_, left)

    # ---------------------------------------------------------------- both

    def _say(self, i, spent, left) -> dict:
        all_ = sum(s.minutes for s in self.steps) or 1.0
        done = sum(s.minutes for s in self.steps[:i]) + self.steps[i].minutes * spent / max(spent + left, 1e-6)
        after = 0.0
        for s in self.steps[i + 1 :]:
            after += s.minutes if s.key.startswith("find:") and self.find_minutes else s.minutes * self.pace
        return self._out(i, done / all_, left + after)

    def _out(self, i, fraction, minutes) -> dict:
        self.best = max(self.best, min(fraction, 0.99))
        return {
            "step": i + 1,
            "of": len(self.steps),
            "title": self.steps[i].title,
            "fraction": self.best,
            "minutes": minutes,
            # not timed on any run yet, so not in the minutes
            "untimed": "splat" in self.products and any(s.key == "products" for s in self.steps[i:]),
            "first": not self.known and self.measured < ENOUGH and self.steps[i].key.startswith("scan:"),
        }


def lasting(minutes: float) -> str:
    """Minutes in plain words, no finer than an estimate deserves: "about 25 minutes", "about 2½ hours"."""
    if minutes < 2:
        return "a minute or two"
    if minutes < 8:
        return f"about {round(minutes)} minutes"
    if minutes < 52:
        return f"about {5 * round(minutes / 5)} minutes"
    half = round(minutes / 30)
    if half >= 20:
        return f"about {round(minutes / 60)} hours"
    whole = f"{half // 2}{'½' if half % 2 else ''}"
    return f"about {whole} hour{'' if half == 2 else 's'}"


def clock(minutes: float, now: float | None = None) -> str:
    """The time of day that many minutes from now, rounded: "4:30 PM", "1:00 AM tomorrow", "9:00 AM Tuesday"."""
    now = time.time() if now is None else now
    to = 60 * (5 if minutes < 52 else 30)
    end = time.localtime(to * round((now + 60 * minutes) / to))
    here, nxt = time.localtime(now), time.localtime(now + 86400)
    text = f"{end.tm_hour % 12 or 12}:{end.tm_min:02d} {'AM' if end.tm_hour < 12 else 'PM'}"
    if end.tm_yday == here.tm_yday:
        return text
    return f"{text} {'tomorrow' if end.tm_yday == nxt.tm_yday else time.strftime('%A', end)}"


def lines(at: dict | None, now: float | None = None) -> tuple:
    """("Step 3 of 11: …", "About 2½ hours left (done around 4:30 PM)"), or ("", "")."""
    if not at:
        return "", ""
    head = f"Step {at['step']} of {at['of']}: {at['title']}"
    m = at.get("minutes")
    if m is None:
        return head, "Working out the time left…"
    if m < 2:
        left = "A minute or two left"
    else:
        left = f"{lasting(m)} left (done around {clock(m, now)})"
        left = f"First estimate: {left}" if at.get("first") else left[0].upper() + left[1:]
    left += ", and the splat's own time on top" if at.get("untimed") else ""
    return head, left + (f" ({at['note']})" if at.get("note") else "")
