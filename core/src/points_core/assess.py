"""Look before touching: what the inputs are, said in plain words, before anything is run.

`recording` reads a Raven recording's folder without building it: whether it has GPS, how good
(plain, float or RTK "fixed"), how long the walk was, and so how it can be placed, and whether it
will need a person's transform points. `airborne` reads an airborne scan's header: its coordinate
system and units, and whether they match the project's. `summary` puts them together and says, up
front, what the run will need from a person (Fen 2026-12-12: "if transform points are needed it can
ask then up front"). Nothing here needs the scan engine or QGIS, and nothing is written.
"""

from __future__ import annotations

from pathlib import Path

from .lasheader import read_header
from .units import NoCrs, degrees_outside

FIX = {"4": "RTK fixed", "5": "RTK float", "2": "differential", "1": "plain GPS"}
MIN_FIXED = 0.5  # this share of RTK fixed positions counts as a recording placed by RTK


def same_path(path) -> str:
    """A path in one form (no slash at its end, none doubled), so one given by a folder picker matches one saved."""
    return str(Path(str(path))) if path else ""


def scan_name(path) -> str:
    """The name the engine gives a recording (its folder's name, letters and digits only)."""
    p = Path(path)
    stem = p.stem if p.is_file() else p.name
    return "".join(ch for ch in stem if ch.isalnum() or ch in "-_") or "scan"


def recording(path) -> dict:
    """What a recording's folder says about itself: {"name", "ok", "gps": "none" | "plain" | "float" |
    "fixed", "fix_share": {kind: share}, "minutes", "size_gb", "lines": [...], "needs_points": bool}."""
    p = Path(path)
    out = {"name": scan_name(p), "path": str(p), "ok": True, "gps": "none", "fix_share": {}, "minutes": None}
    out.update(size_gb=0.0, lines=[], needs_points=False)
    if not p.is_dir() or not (p / "calibration" / "calib.json").is_file():
        out.update(ok=False, lines=[f"{p.name} isn't a Raven recording (no calibration folder in it)."])
        return out
    bags = list(p.glob("*.bag"))
    out["size_gb"] = round(sum(b.stat().st_size for b in bags) / 1e9, 1)
    if not any(b.name.upper().startswith("LIDAR") for b in bags):
        out.update(ok=False, lines=[f"{p.name} has no lidar recording (LIDAR_….bag) in it."])
        return out
    counts, times = {}, []
    gga = p / "gga.txt"
    if gga.is_file():
        for line in gga.read_text(errors="replace").splitlines():
            f = line.split(",")
            if f[0].endswith("GGA") and len(f) > 7 and f[6] in FIX and f[7] not in ("", "0", "00"):
                counts[f[6]] = counts.get(f[6], 0) + 1
                if len(f[1]) >= 6 and f[1][:6].isdigit():
                    times.append(int(f[1][:2]) * 3600 + int(f[1][2:4]) * 60 + int(f[1][4:6]))
    total = sum(counts.values())
    if total >= 10:
        out["fix_share"] = {FIX[k]: round(v / total, 2) for k, v in sorted(counts.items(), reverse=True)}
        fixed, floating = counts.get("4", 0) / total, counts.get("5", 0) / total
        out["gps"] = "fixed" if fixed >= MIN_FIXED else ("float" if fixed + floating >= MIN_FIXED else "plain")
        if times:
            span = (max(times) - min(times)) % 86400
            out["minutes"] = round(span / 60, 1)
    L = out["lines"]
    walk = f", about {out['minutes']:.0f} minutes" if out["minutes"] else ""
    L.append(f"{out['name']}: a Raven recording ({out['size_gb']} GB{walk}).")
    if out["gps"] == "none":
        out["needs_points"] = True
        L.append(
            "No GPS in it. It can be placed by matching a scan that is placed (they must overlap well), "
            "or by your transform points."
        )
    elif out["gps"] == "fixed":
        share = out["fix_share"].get("RTK fixed", 0)
        L.append(f"GPS with RTK fixed for {100 * share:.0f} % of the walk: placed to about an inch or two.")
    elif out["gps"] == "float":
        L.append("GPS with RTK, but mostly float, not fixed: placed to about a foot or two.")
    else:
        L.append(
            "Plain GPS, no RTK: placed to about 5 to 10 ft in plan. Its height comes from the reference "
            "ground. An airborne scan with buildings in it would place it better."
        )
    if out["minutes"] and out["minutes"] > 15:
        L.append(f"A long walk ({out['minutes']:.0f} min): expect height drift; it is checked and corrected.")
    return out


def airborne(path, project_epsg: int | None = None, assigned: str | None = None) -> dict:
    """What an airborne scan's file says about itself (its header only): {"ok", "points", "epsg",
    "feet", "matches_project", "lines"}. assigned: the coordinate system set on its layer in QGIS, used when
    the file declares none."""
    from .convert import source_units

    p = Path(path)
    out = {"path": str(p), "ok": True, "points": 0, "epsg": None, "feet": None, "matches_project": None, "lines": []}
    try:
        h = read_header(p)
        u, from_layer = source_units(p, assigned)
    except (OSError, ValueError, NoCrs) as e:
        out.update(ok=False, lines=[str(e)])
        return out
    out.update(points=h.point_count, epsg=u.epsg, feet=u.horizontal.is_feet)
    L = out["lines"]
    L.append(f"{p.name}: {h.point_count:,} points, {u.describe()}.")
    off = degrees_outside(h, u)
    if off is not None and off > 3:
        wrong = (
            f"{p.name} names the wrong coordinate system: in {u.name} its points would lie far outside the area that "
            "system is for. Find the right one where you downloaded the file."
        )
        out.update(ok=False, lines=[wrong])
        return out
    if u.unmeasurable():
        L.append(f"{u.unmeasurable()}: Run converts a copy into the target coordinate system first.")
    if from_layer:
        L.append(LAYER_CRS.format(name=p.name))
    if project_epsg and u.epsg:
        out["matches_project"] = u.epsg == project_epsg
        if not out["matches_project"]:
            L.append(
                f"It is in EPSG:{u.epsg}, not the project's EPSG:{project_epsg}: Run converts a copy of it "
                "(positions and heights) first. The original is unchanged."
            )
    if not u.horizontal.is_feet and not u.degrees:
        L.append("Its positions and heights are in metres.")
    return out


LAYER_CRS = (
    "{name} has no coordinate system in the file; the one set on its layer in QGIS is used (a copy is written "
    "with it; the original is unchanged)."
)


def cloud(path, assigned: str | None = None, tie=None) -> dict:
    """A point cloud a person already has: {"ok", "lines"}; not ok when nothing says where it belongs (no coordinate
    system is known for it, and no transform points place it)."""
    from . import checks
    from .convert import source_units

    p = Path(path)
    try:
        h = read_header(p)
        if not h.wkt and not assigned:
            if tie:
                return {
                    "ok": True,
                    "lines": [f"{p.name}: {h.point_count:,} points, in the scanner's own coordinates."],
                }
            if checks.own_coordinates(h):
                why = (
                    f"{p.name} is still in the scanner's own coordinates and nothing says where it belongs: select "
                    "it under Inputs › Ground Scan(s) and give it Transform points…, or remove it."
                )
                return {"ok": False, "lines": [why]}
        _u, from_layer = source_units(p, assigned)
    except (OSError, ValueError, NoCrs) as e:
        return {"ok": False, "lines": [str(e)]}
    if from_layer:
        return {"ok": True, "lines": [LAYER_CRS.format(name=p.name)]}
    return {"ok": True, "lines": [f"{p.name}: a point cloud you already have; used as it is."]}


def off_site(clouds, tiles, ties=None, assigned=None) -> list:
    """What to say about each point cloud that isn't on the airborne scan at all and has no transform points (from
    the headers; one in another coordinate system is left to the run, which converts it first)."""
    from . import checks
    from .convert import source_units

    ties, assigned = {same_path(k): v for k, v in (ties or {}).items() if v}, assigned or {}

    def look(p):
        try:
            return read_header(p), source_units(p, assigned.get(str(p)))[0]
        except (OSError, ValueError, NoCrs):
            return None  # (said where the file itself is looked at)

    airs = [got for got in map(look, tiles) if got]
    out = []
    for c in clouds:
        got = None if ties.get(same_path(c)) else look(c)
        if got and airs and len(airs) == len(tiles) and all(got[1].same_crs(a[1]) for a in airs):
            out.append(checks.off_site(got[0], [a[0] for a in airs]))
    return [m for m in out if m]


GUIDE = {  # what the field guide says about GPS (docs/SCANNING-TECHNIQUE.md), known without the scan engine
    "none": ("differs", "No GPS.", "Keep GPS on in every scan: one with GPS can be placed on its own."),
    "plain": (
        "differs",
        "GPS without RTK.",
        "Switch RTK on, pick a correction network that covers the site, and wait for fixed before walking.",
    ),
    "float": ("differs", "RTK never settled (float, not fixed).", "Wait for RTK fixed before walking."),
    "fixed": ("good", "RTK fixed.", ""),
}


def technique(rec: dict, walked: dict | None) -> list:
    """Lines on how a recording was walked, against the field guide. walked: what the scan engine's `technique`
    found ({"path_from", "checks"}), {"error": why}, {"busy": True}, or None when it wasn't asked."""
    if not rec["ok"]:
        return []
    verdict, text, advice = GUIDE[rec["gps"]]
    checks = [{"key": "gps", "verdict": verdict, "text": text, "advice": advice}]
    walked = walked or {}
    checks += walked.get("checks") or []
    out = []
    if walked.get("busy"):
        out.append(("note", "Technique: reading how it was walked…"))
    elif not walked.get("checks"):
        why = walked.get("error") or "the scan engine isn't installed (Advanced › Dependencies)"
        out.append(("note", f"Technique: the walk itself couldn't be looked at: {why}."))
    else:
        good = sum(c["verdict"] == "good" for c in checks)
        unknown = sum(c["verdict"] == "can't tell" for c in checks)
        where = f", the path from {walked['path_from']}" if walked.get("path_from") else ""
        rest = f"; {unknown} can't be told" if unknown else ""
        out.append(
            (
                "note",
                f"Technique, against the field guide: {good} of {len(checks) - unknown} as it asks{rest}{where}.",
            )
        )
    out += [("advice", f"{c['text']} Next time: {c['advice']}") for c in checks if c["verdict"] == "differs"]
    unknown = {}
    for c in checks:
        if c["verdict"] == "can't tell":
            unknown.setdefault(c["text"], []).append(CHECKED.get(c["key"], c["key"]))
    out += [("note", f"Can't tell about {', '.join(keys)}: {why}") for why, keys in unknown.items()]
    return out


NO_PLACE = (
    "None of the scans has GPS or transform points. Give transform points (Step 1 › Ground Scan(s)), or if there are "
    "none yet, Run builds the scans first; give them afterwards in Step 6 › A."
)
ALONE = (
    "Without an airborne scan the run uses the ground scans alone: the ground is good near where you walked and less "
    "sure further out, only buildings whose walls were seen are found, hidden treetops read too low, and nothing "
    "checks the scans' place or height (by GPS alone they can be off by many feet). The USGS download under Airborne "
    "Scan(s) is free."
)
CHECKED = {
    "spin": "spinning on the spot",
    "end": "ending where you started",
    "returns": "coming back past scanned places",
    "pace": "the pace",
}


def _without(name: str, text: str) -> str:
    """A line about a scan, under its name: the name isn't said again at its start."""
    for lead in (f"{name}: ", f"{name} "):
        if text.startswith(lead):
            rest = text[len(lead) :]
            return rest[:1].upper() + rest[1:]
    return text


def as_html(res: dict) -> str:
    """The sections, each scan's name in bold with what was found under it (Fen 261219). Colours only as signs."""
    import html

    def escape(text):
        return html.escape(text, quote=False)

    sign = {"need": "\u26a0\ufe0f ", "advice": "\u27a4 ", "note": ""}
    out = []
    for title, scans in res["sections"]:
        out.append(f"<h3>{escape(title)}</h3>")
        for name, lines in scans:
            out.append(f"<p><b>{escape(name)}</b><br>")
            lines = [(kind, _without(name, text)) for kind, text in lines]
            out.append("<br>".join(sign[kind] + escape(text) for kind, text in lines) + "</p>")
        if not scans:
            out.append(f"<p>{escape('None added. ' + ALONE if title == 'Airborne scans' else 'None added.')}</p>")
    return "".join(out)


def summary(
    recordings: list,
    tiles: list,
    clouds: list = (),
    project_epsg: int | None = None,
    ties=None,
    assigned=None,
    walked=None,
) -> dict:
    """Everything assessed, and what the run will need from a person: {"lines": [...], "ask": [needed
    before running], "notes": [may be needed after it], "headline": the one line that says which,
    "recordings": [...], "airborne": [...], "sections": [(title, [(scan's name, [(kind, line)])])]: the same, scan
    by scan; kind: "need" (asked for before running), "advice" (technique), "note"}. walked: {recording's path: how
    it was walked, from the scan engine}. ties: {recording path: transform points file} already given.
    assigned: {file path: the coordinate system set on its layer in QGIS}, for files that declare none."""
    ties, assigned = {same_path(k): v for k, v in (ties or {}).items() if v}, assigned or {}
    recs = [recording(r) for r in recordings]
    airs = [airborne(t, project_epsg, assigned.get(str(t))) for t in tiles]
    lines, ask = [], []
    about = {}  # path: its own lines
    for r in recs:
        tie = ties.get(r["path"]) if r["ok"] and r["gps"] == "none" else None
        # (Fen's Mac, 261219: points given, and still asked for)
        if tie:
            own = [f"{r['lines'][0]} No GPS in it: placed by its transform points ({Path(tie).name})."]
        else:
            own = r["lines"]
        lines += own
        # (how one without GPS will be placed is said for this very scan further down)
        about[r["path"]] = (
            [("note", x) for x in (own if tie or not r["needs_points"] else own[:1])] if r["ok"] else []
        )
    for a in airs:
        lines += a["lines"]
        about[a["path"]] = [("note", x) for x in a["lines"]] if a["ok"] else []
    for c in clouds:
        tie = ties.get(same_path(c))
        got = cloud(c, assigned.get(str(c)), tie)
        own = list(got["lines"])
        if got["ok"] and tie:
            own.append(f"{Path(c).name}: moved by its transform points ({Path(tie).name}) before the run, in a copy.")
        lines += own
        about[str(c)] = [("note", x) for x in own] if got["ok"] else []
        need = got["lines"][:1] if not got["ok"] else off_site([c], tiles, ties, assigned)
        ask += need
        about[str(c)] += [("need", x) for x in need]
    if not airs:
        lines.append(ALONE)
    placed = [r for r in recs if r["ok"] and (r["gps"] != "none" or r["path"] in ties)]
    notes = []  # not needed before running, but may be asked for after it (Fen 261212)
    for r in recs:
        if not r["ok"]:
            ask.append(r["lines"][0])
            about[r["path"]].append(("need", r["lines"][0]))
        elif r["needs_points"] and r["path"] not in ties:
            if placed:  # a placed scan is there to match it to: try that first, ask only if it is refused
                how = "GPS" if placed[0]["gps"] != "none" else "transform points"
                notes.append(
                    f"{r['name']} has no GPS. It will be matched to {placed[0]['name']}, which has {how}; that needs "
                    "them to overlap well. If the match is refused the run says so, and transform points for "
                    f"{r['name']} are needed then."
                )
                about[r["path"]].append(("note", notes[-1]))
            else:
                if NO_PLACE not in notes:  # (Fen 261220: they can't be picked before the scans are built)
                    notes.insert(0, NO_PLACE)
                about[r["path"]].append(("note", f"{r['name']} has no GPS, and no other scan can give it a place."))
        elif r["gps"] == "plain" and not airs and r["path"] not in ties:
            notes.append(
                f"{r['name']} has only plain GPS and there is no airborne scan to fit it to, so expect it 5 to "
                "10 ft off in plan. An airborne scan, or transform points, would place it better."
            )
            about[r["path"]].append(("note", notes[-1]))
    for a in airs:
        if not a["ok"]:
            ask.append(a["lines"][0])
            about[a["path"]].append(("need", a["lines"][0]))
    if ask:
        more = f" (and {len(ask) - 1} more: see below)" if len(ask) > 1 else ""
        headline = "Needed before running: " + ask[0] + more
    elif NO_PLACE in notes:
        headline = NO_PLACE
    elif notes:
        headline = "Nothing else is needed to run. May be needed afterwards: " + notes[0]
    elif recs or airs or clouds:
        headline = "Nothing else is needed: ready to run."
    else:
        headline = "Nothing to assess yet: add the scans under Inputs."
    lines += notes
    if not ask:
        lines.append("Nothing is needed from you before running.")
    for r in recs:
        about[r["path"]] += technique(r, (walked or {}).get(r["path"]))
    ground = [(r["name"], about[r["path"]]) for r in recs] + [(Path(c).name, about[str(c)]) for c in clouds]
    sections = [
        ("Ground scans", ground),
        ("Airborne scans", [(Path(a["path"]).name, about[a["path"]]) for a in airs]),
    ]
    out = {"lines": lines, "ask": ask, "notes": notes, "headline": headline}
    return {**out, "recordings": recs, "airborne": airs, "sections": sections}
