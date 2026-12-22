"""A job: one restartable run of the registered stages on one work folder, and its record.

`Job.plan()` says what a run would do without doing it; `Job.run()` does it, one stage after
another, each in its own process (memory is returned between stages). A finished stage is
skipped; a stage made from something that has changed since is redone (content.py). If
the run stops for any reason, the same call picks up where it left off (docs/ARCHITECTURE.md §7).

`JobRecord` is `job.json` in the work folder: every stage's state, times, key numbers and, for a
failure, what went wrong. It is rewritten after every change, under a temporary name first, so a
reader (the QGIS panel, a person in the morning) never sees half a file.
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import __version__, content, stages

WAITING, RUNNING, DONE, SKIPPED, FAILED = "waiting", "running", "done", "skipped", "failed"
PAUSED = "paused"
PAUSE_FILE = "PAUSE"  # put in a site folder (or a work folder) to ask for a pause
PHOTOS_GONE = "PHOTOS_TAKEN_OUT"  # in ingest/: its photos were deleted after a run (Fen 261220); taken out again


class JobRecord:
    """job.json: where a job stands, for people and for the panel."""

    def __init__(self, work: Path):
        self.path = Path(work) / "job.json"
        self.data = {"engine": __version__, "work": str(work), "state": WAITING, "stages": {}}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text())
            except (OSError, ValueError):
                pass  # an unreadable record is started again; the done markers are the truth

    @staticmethod
    def read(work) -> dict | None:
        """The record of a work folder, or None when there is none (or it can't be read)."""
        p = Path(work) / "job.json"
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return None

    def begin(self, plan: list, options: dict):
        """A run starts: what it will do."""
        self.data.update(
            engine=__version__,
            state=RUNNING,
            started=_now(),
            finished=None,
            failed=None,
            options=options,
            pid=os.getpid(),
            order=[s.name for s in plan],
        )
        for s in plan:
            old = self.data["stages"].get(s.name, {})
            self.data["stages"][s.name] = {
                "title": stages.get(s.name).title,
                "group": stages.get(s.name).group,
                "state": {"skip": SKIPPED, "done": DONE}.get(s.action, WAITING),
                "why": s.why or None,
                "minutes": old.get("minutes"),
                "numbers": old.get("numbers"),
            }
        self.save()

    def stage(self, name: str, state: str, **more):
        """A stage changed state."""
        self.data["stages"].setdefault(name, {}).update(state=state, **more)
        self.data["now"] = name if state == RUNNING else None
        self.save()

    def end(self, failed: str | None = None, paused: bool = False):
        """The run ended: failed (the plain-words reason), paused, or finished."""
        state = FAILED if failed else (PAUSED if paused else DONE)
        self.data.update(state=state, finished=_now(), failed=failed, now=None)
        self.save()

    def progress(self) -> float:
        """Share of the stages to run that are finished, 0 to 1."""
        st = [s for s in self.data["stages"].values() if s.get("state") != SKIPPED]
        return sum(s.get("state") == DONE for s in st) / len(st) if st else 1.0

    def save(self):
        self.data["progress"] = round(self.progress(), 3)
        self.data["updated"] = _now()
        tmp = self.path.with_name(self.path.name + ".part")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(self.data, indent=1, default=str))
        os.replace(tmp, self.path)


@dataclass
class Step:
    """One stage in a plan: what a run would do with it, and why."""

    name: str
    action: str  # "skip", "done", "run" or "redo"
    why: str = ""


class Job:
    """One restartable run on one work folder.

    options: raw (the recording), brush, skip (stage names), redo (stage names), until (a stage
    name), keep_old, only (the stages this kind of source uses: others are skipped)."""

    def __init__(self, work, raw=None, brush=None, skip=(), redo=(), until=None, keep_old=False, only=None):
        self.work = Path(work)
        self.raw = Path(raw) if raw else None
        self.brush = Path(brush) if brush else None
        self.skip, self.redo = list(skip or []), list(redo or [])
        self.until, self.keep_old = until, keep_old
        self.only = list(only) if only else None
        self.paused = False  # set when a run stopped because a pause was asked for
        for n in self.redo + self.skip + ([until] if until else []):
            stages.get(n)  # an unknown name is said at once

    def _settings(self, kind, cfg: dict | None) -> list | None:
        """What a stage is given beyond its work folder, for its record (not where the recording and Brush are)."""
        if cfg is None:
            return None
        where = {str(self.raw), str(self.brush)}
        return [str(a) for a in kind.args(self, cfg) if str(a) not in where]

    def plan(self, cfg: dict | None = None) -> list:
        """What a run would do, stage by stage, without running anything. (A stage after one that will be made again
        is counted, though it stays as it is when that one comes out the same.)"""
        from .scan import run as R

        steps, would_run = [], set()
        for kind in stages.all_stages():
            name = kind.name
            why = R.skip_reason(name, self)
            newer = (
                [] if self.keep_old else R.stale_inputs(name, self.work, None if why else self._settings(kind, cfg))
            )
            if not self.keep_old:
                newer += [d for d in kind.reads if d in would_run and d not in newer]
            exists = R.marker(name, self.work, kind.done_file).exists()
            if why:
                steps.append(Step(name, "skip", why))
            elif name in self.redo:
                steps.append(Step(name, "redo", "asked for"))
                would_run.add(name)
            elif not exists:
                steps.append(Step(name, "run"))
                would_run.add(name)
            elif newer:
                steps.append(Step(name, "redo", f"made before a change to {', '.join(newer)}"))
                would_run.add(name)
            else:
                steps.append(Step(name, "done"))
            if self.until == name:
                break
        return steps

    def run(self, cfg: dict, say=print) -> bool:
        """Run what is needed. Returns True when every stage finished; on a failure it says
        what to do, records it, and returns False."""
        from .scan import run as R
        from .scan import runlog

        plan = self.plan(cfg)
        if any(s.action in ("run", "redo") for s in plan) and not self._photos_back(say):
            record = JobRecord(self.work)
            record.begin(plan, {"raw": str(self.raw) if self.raw else None})
            record.end(
                failed="The recording's photos were deleted after the last run and couldn't be taken out again."
            )
            return False
        record = JobRecord(self.work)
        record.begin(
            plan,
            {"raw": str(self.raw) if self.raw else None, "until": self.until, "skip": self.skip, "redo": self.redo},
        )
        src = Path(__file__).resolve().parents[1]
        for kind in stages.all_stages():
            name = kind.name
            why = R.skip_reason(name, self)
            settings = None if why else self._settings(kind, cfg)
            newer = [] if self.keep_old else R.stale_inputs(name, self.work, settings)
            mk = R.marker(name, self.work, kind.done_file)
            if why:
                say(f"[skip] {name}: {why}")
                if newer:
                    say(f"       (and it is out of date: made before a change to {', '.join(newer)})")
                record.stage(name, SKIPPED, why=why)
            elif mk.exists() and name not in self.redo and not newer:
                say(f"[done] {name}")
                record.stage(name, DONE, numbers=_numbers(kind, mk))
            else:
                if pause_asked(self.work):  # between stages: the one in hand was finished first
                    say(f"[pause] before {name}: a pause was asked for. Run again to carry on.")
                    self.paused = True
                    record.end(paused=True)
                    return False
                if newer and name not in self.redo:
                    say(
                        f"[old ] {name}: made before a change to {', '.join(newer)}; redoing it "
                        f"(--keep-old to leave it)"
                    )
                cmd = [
                    sys.executable,
                    "-m",
                    f"points_engine.scan.{kind.module}",
                    "--work",
                    str(self.work),
                    *kind.args(self, cfg),
                ]
                if (name in self.redo or newer) and kind.module != "trim_splats":
                    cmd.append("--force")
                say(f"[run ] {name}: {' '.join(cmd[2:])}")
                record.stage(name, RUNNING, started=_now(), why=None)
                t0 = time.time()
                read = R.reads(name, self.work)
                rc = runlog.run_logged(cmd, cwd=src)
                mins = round((time.time() - t0) / 60, 1)
                if rc != 0:
                    hint = (
                        " Exit code -9 usually means the machine ran out of memory: run this scan alone."
                        if rc == -9
                        else ""
                    )
                    msg = (
                        f"{kind.title} failed (stage {name}, exit code {rc}).{hint} Fix the "
                        "problem and run the same thing again: finished stages are skipped."
                    )
                    say(
                        f"[FAIL] {name} (exit code {rc}).{hint} Fix the problem above and run "
                        "the same command again: finished stages are skipped."
                    )
                    record.stage(name, FAILED, minutes=mins, why=runlog.last_lines())
                    record.end(failed=msg)
                    return False
                if mk.exists():
                    content.note(mk, t0, read, settings)
                peak = runlog.peak_child_memory_gb()
                say(f"[ok  ] {name} in {mins:.1f} min (peak memory of any stage so far {peak} GB)")
                record.stage(name, DONE, minutes=mins, peak_memory_gb=peak, numbers=_numbers(kind, mk))
            if self.until == name:
                break
        record.end()
        return True

    def _photos_back(self, say) -> bool:
        """The photos taken out of the recording again when they were deleted after a run (`PHOTOS_GONE` in ingest/),
        before any stage runs: a stage made again may need them (lining the cameras up, colouring the points, a
        splat). Only what is missing is written; nothing counts as made again. False when they couldn't be."""
        ingest = (self.work / "ingest").resolve()
        mark = ingest / PHOTOS_GONE
        if not mark.exists():
            return True
        bag = next(self.raw.glob("IMAGE_*.bag"), None) if self.raw else None
        if bag is None:
            say(f"[FAIL] the photos were deleted after the last run, and the recording ({self.raw}) isn't there.")
            return False
        say("[run ] taking the photos out of the recording again (they were deleted after the last run)")
        from .scan.ingest import ingest_images

        ingest_images(bag, ingest, max(1, (os.cpu_count() or 2) // 2))
        mark.unlink()
        return True


def pause_asked(work) -> bool:
    """Has a pause been asked for? (A file named PAUSE in the work folder or the folder above it,
    which is the site's: the panel's Pause writes it, and starting again removes it.)"""
    work = Path(work)
    return (work / PAUSE_FILE).exists() or (work.parent / PAUSE_FILE).exists()


def _numbers(kind, marker: Path) -> dict:
    """The stage's numbers worth showing, from its done marker."""
    try:
        d = json.loads(marker.read_text())
    except (OSError, ValueError):
        return {}
    return {k: d[k] for k in kind.show if k in d}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
