"""The ground photo: a map picture of the ground from the scanner's own photos (Fen 261223).

The scan engine projects the photos (points_engine.scan.ground_photo); this gives it the ground to lay them on and
makes the GeoTIFF from what it draws. The ground is the last run's (<site>_combined_ground.tif), without the buildings
it found. Where the merged scans were adjusted since they were built (Post Processing, B), the ground is taken back
through the adjustments, so that the photos land where the adjusted scans are.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

from . import engine
from .grids import Grid
from .units import crs_units

PIXEL_M = 0.0125  # about half an inch
TILE_M = 10.0
EAVES_M = 0.45  # a roof stands out over the ground: this much of its edge is still ground seen by the photos
MADE_FROM = "RIDGE_POINTS_MADE_FROM"
LAID_ON = "RIDGE_POINTS_LAID_ON"
DRAWN = 1  # raised when the drawing changes, so that a run makes the photo again
FOLDER = "ground_photo"  # in the scans' working folder


class PhotoFailed(RuntimeError):
    """Said in plain words: the ground photo couldn't be made."""


def path(scans_dir, site: str) -> Path:
    """Where the ground photo goes: beside the final ground scan."""
    return Path(scans_dir) / f"{site}_ground_photo.tif"


def made_from(work) -> str:
    """What the merged scans are, as they stand: which merge, and the adjustments made since. Kept in the picture, so
    one made before the scans changed can be told ("" when the merge isn't there to ask)."""
    work, h = Path(work), hashlib.sha256()
    try:
        h.update((work / "merged" / "DONE.json").read_bytes())
    except OSError:
        return ""
    try:
        h.update(json.dumps(json.loads((work / "adjust.json").read_text()).get("adjustments") or []).encode())
    except (OSError, ValueError):
        h.update(b"[]")
    return h.hexdigest()[:16]


def out_of_date(tif, work) -> bool:
    """Was this ground photo made before the scans were last merged or adjusted? (False when it can't be told.)"""
    from osgeo import gdal

    from .grids import gdal_errors

    now = made_from(work)
    try:
        with gdal_errors():
            was = gdal.Open(str(tif)).GetMetadataItem(MADE_FROM)
    except (RuntimeError, AttributeError):
        return False
    return bool(now and was and now != was)


def laid_on(plan_npz, made: str) -> str:
    """Everything a ground photo depends on: the merged scans, the ground it is laid on and what is left out."""
    h = hashlib.sha256(f"{DRAWN} {made}".encode())
    with np.load(plan_npz) as z:
        for k in sorted(z.files):
            h.update(np.ascontiguousarray(z[k]).tobytes())
    return h.hexdigest()[:16]


def _same(tif, key: str) -> bool:
    """Is there a ground photo already, made from just this?"""
    from osgeo import gdal

    from .grids import gdal_errors

    if not os.path.isfile(tif):
        return False
    try:
        with gdal_errors():
            return gdal.Open(str(tif)).GetMetadataItem(LAID_ON) == key
    except (RuntimeError, AttributeError):
        return False


def before_adjusting(x, y, z, steps: list) -> tuple:
    """Where points of the finished scans were before the adjustments (adjust.json's, in the order made)."""
    x, y, z = (np.array(a, float) for a in (x, y, z))
    for a in reversed(steps):
        if a.get("matrix"):
            m = np.linalg.inv(np.array(a["matrix"], float))
            x, y, z = (m[i, 0] * x + m[i, 1] * y + m[i, 2] * z + m[i, 3] for i in range(3))
        elif a.get("heights"):
            g = Grid.read(a["heights"])
            r, c = g.spec.index(x.ravel(), y.ravel())
            up = np.zeros(r.shape)
            ok = r >= 0
            up[ok] = np.nan_to_num(g.values[r[ok], c[ok]])
            z = z - up.reshape(z.shape)
    return x, y, z


def plan(ground_tif, gpkg, work, dst) -> dict:
    """The ground to lay the photos on, written for the engine. Returns what the GeoTIFF needs: its grid."""
    from .grids import fill_gaps

    g = Grid.read(ground_tif)
    spec, units = g.spec, crs_units(g.spec.wkt)
    use = np.isfinite(g.values)
    if not use.any():
        raise PhotoFailed("The last run's ground is empty: Run again first.")
    z = fill_gaps(g, units.to_crs(10.0)).values
    z = np.where(np.isfinite(z), z, np.nanmedian(g.values))
    roofs = _buildings(gpkg, spec, units.to_crs(EAVES_M)) if gpkg and os.path.isfile(gpkg) else None
    if roofs is not None:
        use &= ~roofs
    xs = spec.xmin + (np.arange(spec.width) + 0.5) * spec.cell
    ys = spec.ymax - (np.arange(spec.height) + 0.5) * spec.cell
    x, y = np.meshgrid(xs, ys)
    steps = []
    rec = Path(work) / "adjust.json"
    if rec.is_file():
        steps = json.loads(rec.read_text()).get("adjustments") or []
        for a in steps:
            if a.get("heights") and not os.path.isfile(a["heights"]):  # (the project folder was moved)
                a["heights"] = str(Path(work) / Path(a["heights"]).name)
    x, y, z = before_adjusting(x, y, z, steps)
    per = max(1, int(round(spec.cell * units.horizontal.metres / PIXEL_M)))
    tile = max(1, int(round(units.to_crs(TILE_M) / spec.cell)))
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(dst, x=x, y=y, z=z, use=use, per_cell=per, tile=tile)
    return {"spec": spec, "per": per, "adjusted": len(steps)}


def _buildings(gpkg, spec, inward):
    """The cells inside the buildings found, a little in from their roofs' edge."""
    from osgeo import gdal, ogr

    from .grids import gdal_errors

    with gdal_errors():
        src = ogr.Open(str(gpkg))
        lyr = src.GetLayerByName("buildings") if src else None
        if lyr is None:
            return None
        vds = ogr.GetDriverByName("Memory").CreateDataSource("b")
        out = vds.CreateLayer("b")
        for f in lyr:
            shape = f.GetGeometryRef()
            small = shape.Buffer(-inward) if shape is not None else None
            if small is not None and not small.IsEmpty():
                h = ogr.Feature(out.GetLayerDefn())
                h.SetGeometry(small)
                out.CreateFeature(h)
        ds = gdal.GetDriverByName("MEM").Create("", spec.width, spec.height, 1, gdal.GDT_Byte)
        ds.SetGeoTransform(spec.geotransform)
        gdal.RasterizeLayer(ds, [1], out, burn_values=[1])
        return ds.GetRasterBand(1).ReadAsArray() > 0


def geotiff(tiles: Path, grid: dict, dst: Path, made: str = "", key: str = ""):
    """The engine's pieces as one GeoTIFF: JPEG inside, empty where there is no photo, with overviews. Cut to what was
    drawn."""
    from osgeo import gdal

    from .grids import gdal_errors
    from .inuse import replace

    spec, per = grid["spec"], grid["per"]
    found = [(int(p.stem.split("_")[1]) * per, int(p.stem.split("_")[2]) * per, p) for p in tiles.glob("tile_*.npy")]
    if not found:
        raise PhotoFailed("No photo saw the ground well enough to draw any of it.")
    r0, c0 = min(r for r, _c, _p in found), min(c for _r, c, _p in found)
    size = {p: np.load(p, mmap_mode="r").shape for _r, _c, p in found}
    r1, c1 = max(r + size[p][0] for r, _c, p in found), max(c + size[p][1] for _r, c, p in found)
    px = spec.cell / per
    part = dst.with_name(dst.stem + ".part.tif")
    how = ["TILED=YES", "COMPRESS=JPEG", "PHOTOMETRIC=YCBCR", "JPEG_QUALITY=90", "BIGTIFF=IF_SAFER", "SPARSE_OK=TRUE"]
    kept = {
        k: gdal.GetConfigOption(k) for k in ("GDAL_TIFF_INTERNAL_MASK", "COMPRESS_OVERVIEW", "PHOTOMETRIC_OVERVIEW")
    }
    try:
        for k, v in (
            ("GDAL_TIFF_INTERNAL_MASK", "YES"),
            ("COMPRESS_OVERVIEW", "JPEG"),
            ("PHOTOMETRIC_OVERVIEW", "YCBCR"),
        ):
            gdal.SetConfigOption(k, v)
        with gdal_errors():
            ds = gdal.GetDriverByName("GTiff").Create(str(part), c1 - c0, r1 - r0, 3, gdal.GDT_Byte, how)
            ds.SetGeoTransform((spec.xmin + c0 * px, px, 0.0, spec.ymax - r0 * px, 0.0, -px))
            ds.SetProjection(spec.wkt)
            ds.SetMetadataItem("TIFFTAG_IMAGEDESCRIPTION", "The ground from the scanner's own photos (Ridge Points)")
            ds.SetMetadataItem(MADE_FROM, made)
            ds.SetMetadataItem(LAID_ON, key)
            ds.CreateMaskBand(gdal.GMF_PER_DATASET)
            for r, c, p in found:
                a = np.load(p)
                for b in range(3):
                    ds.GetRasterBand(b + 1).WriteArray(a[..., b], c - c0, r - r0)
                ds.GetRasterBand(1).GetMaskBand().WriteArray(a[..., 3], c - c0, r - r0)
            ds.FlushCache()
            levels, n = [], 2
            while max(c1 - c0, r1 - r0) / n > 256:
                levels.append(n)
                n *= 2
            if levels:
                ds.BuildOverviews("AVERAGE", levels)
            ds = None
    finally:
        for k, v in kept.items():
            gdal.SetConfigOption(k, v)
    replace(part, dst)
    return dst


def make(work, scans_dir, site: str, ground_tif, gpkg, progress=None, cancelled=None, again=True) -> dict:
    """The ground photo of a finished site: {"path", "acres", "pixel_in", "photos", "without_photos", ...}.
    progress(percent, words); cancelled() stops it. again: False keeps the one there is
    when nothing it depends on changed ({"path", "kept": True}). Raises PhotoFailed in plain words."""
    from . import tidy

    work, say = Path(work), progress or (lambda *_a: None)
    py, src = engine.python(), engine.source()
    if not py or not src:
        raise PhotoFailed(engine.status()[1])
    if not ground_tif or not os.path.isfile(ground_tif):
        raise PhotoFailed("It is laid on the ground a run finds, and there is none yet: Run first.")
    folder, made = work / FOLDER, made_from(work)
    shutil.rmtree(folder, ignore_errors=True)
    cleared = [p for p in work.glob(f"*/ingest/{tidy.PHOTOS_GONE}") if not p.parent.is_symlink()]
    try:
        say(0, "Reading the ground")
        grid = plan(ground_tif, gpkg, work, folder / "plan.npz")
        key, dst = laid_on(folder / "plan.npz", made), path(scans_dir, site)
        if not again and made and _same(dst, key):
            return {"path": str(dst), "kept": True}
        done = _run(
            [py, "-m", "points_engine.scan.ground_photo", "--site", str(work)]
            + ["--plan", str(folder / "plan.npz"), "--out", str(folder)],
            folder / "DONE.json",
            work / "ground_photo.log",
            say,
            cancelled,
        )
        say(96, "Writing the picture")
        geotiff(folder, grid, dst, made, key)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        if cleared:  # taken out of the recordings for this only (Fen 261220: working files go after a run)
            tidy.photos(work)
    acres = done["ground_m2"] / 4046.8564224
    return {**done, "path": str(dst), "acres": round(acres, 2), "pixel_in": round(done["pixel_m"] / 0.0254, 2)}


def _run(cmd, marker: Path, log: Path, say, cancelled) -> dict:
    """The engine's part, its progress passed on. PhotoFailed with its own last words when it doesn't finish."""
    import platform
    import threading

    own = {"creationflags": 0x08000000 | 0x200} if platform.system() == "Windows" else {"start_new_session": True}
    last, stopped = [], []
    with open(log, "w") as out:
        p = subprocess.Popen(  # noqa: S603 (our own program)
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            env=engine.run_env(),
            **own,
        )

        def watch():
            while p.poll() is None:
                if cancelled and cancelled():
                    stopped.append(True)
                    _stop(p)
                    return
                time.sleep(0.5)

        threading.Thread(target=watch, daemon=True).start()
        for line in p.stdout:
            if line.startswith("PROGRESS "):
                _w, pct, text = line.rstrip().split(" ", 2)
                say(float(pct), text)
                continue
            out.write(line)
            last = (last + [line.strip()])[-20:] if line.strip() else last
        p.wait()
    if stopped:
        raise PhotoFailed("Stopped. Nothing was changed.")
    if p.returncode != 0 or not marker.is_file():
        raise PhotoFailed((last[-1] if last else "The scan engine stopped without saying why")[:400])
    return json.loads(marker.read_text())


def _stop(p):
    """The engine's process and the ones it started."""
    import platform
    import signal

    if platform.system() == "Windows":
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)  # noqa: S603, S607
        return
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
