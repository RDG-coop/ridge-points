"""Shared helpers: stage folders and done markers, message decoding, calibration."""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

POINTFIELD_DTYPES = {1: "i1", 2: "u1", 3: "i2", 4: "u2", 5: "i4", 6: "u4", 7: "f4", 8: "f8"}


class Stage:
    """A stage's output folder with a done marker. Delete the folder to redo the stage."""

    def __init__(self, work: Path, name: str):
        self.dir = work / name
        self.marker = self.dir / "DONE.json"

    def done(self) -> bool:
        return self.marker.exists()

    def start(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        self._t0 = time.time()
        return self.dir

    def finish(self, summary: dict):
        summary = {"seconds": round(time.time() - self._t0, 1), **summary}
        # numbers and yes/no values that came out of numpy are written as plain ones (a numpy
        # True is not something json can write: it stopped align3dep under NumPy 2, 2026-12-10)
        summary = json.loads(json.dumps(summary, default=plain))
        self.marker.write_text(json.dumps(summary, indent=1))
        return summary


def plain(value):
    """A numpy number, yes/no or array as the plain Python thing json can write."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {value.__class__.__name__} is not JSON serializable")


def header_stamp(msg) -> float:
    s = msg.header.stamp
    return s.sec + getattr(s, "nanosec", getattr(s, "nsec", 0)) * 1e-9


def pointcloud2_array(msg):
    """sensor_msgs/PointCloud2 -> numpy structured array (all points, NaNs included)."""
    dt = np.dtype({"names": [f.name for f in msg.fields],
                   "formats": [POINTFIELD_DTYPES[f.datatype] for f in msg.fields],
                   "offsets": [f.offset for f in msg.fields], "itemsize": msg.point_step})
    if msg.is_bigendian:
        dt = dt.newbyteorder(">")
    return np.frombuffer(bytes(msg.data), dtype=dt, count=msg.width * msg.height)


def load_calibration(raw: Path) -> dict:
    """calib.json -> per camera: K (3x3), dist (4, Kannala-Brandt), T_cam_lidar (4x4), size.

    T_cam_lidar maps lidar points into the camera frame (p_cam = T @ p_lidar); direction
    settled by scan/check_extrinsics.py. Image size is the UPRIGHT image (bag frames are
    stored on their side and rotated 90 degrees anticlockwise at ingest).
    """
    c = json.loads((raw / "calibration" / "calib.json").read_text())
    out = {"device": c.get("device", {}), "cameras": {}}
    for name, cam in c["camera_info"].items():
        out["cameras"][name] = {
            "model": "OPENCV_FISHEYE",
            "K": np.array(cam["K"], dtype=float).reshape(3, 3).tolist(),
            "dist": list(map(float, cam["coeff"])),
            "T_cam_lidar": c["out_put"][name]["transform_matrix"],
            "width": 3000, "height": 4000,
        }
    return out


def placement(work: Path, use_dem: bool = True) -> dict:
    """Where the scan sits in the world: the USGS 3DEP fit when it ran and passed its checks
    (align3dep/); else GNSS east/north/heading with the 3DEP height when that passed its own
    checks; else the GNSS placement (georeference/). Every stage works in local metres
    (UTM minus local_origin_utm, from georeference/); only georeferenced exports apply this.
    Returns {source, correction_utm (4x4, applied in UTM), local_origin_utm, utm_epsg, out_epsg,
    why}."""
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    out = {"source": "gnss", "correction_utm": np.eye(4).tolist(),
           "local_origin_utm": geo["local_origin_utm"], "utm_epsg": geo.get("utm_epsg"),
           "out_epsg": geo.get("out_epsg"), "why": "no 3DEP fit"}
    ties = work / "ties" / "placement.json"
    by_hand = json.loads(ties.read_text()) if ties.exists() else {}
    # no GNSS: Fen's transform points; with GNSS too, when a person located the scan by them (261220)
    if by_hand and (not geo.get("utm_epsg") or by_hand.get("located")):
        out = by_hand
        # transform points carry no height: it comes from the airborne ground when that
        # agreed (tiesheight/), as one offset on top
        th = work / "tiesheight" / "height.json"
        if th.exists():
            h = json.loads(th.read_text())
            if h.get("accepted"):
                D = np.array(out["correction_utm"], float)
                D[2, 3] += h["up_m"]
                out.update(correction_utm=D.tolist(), heights_are_elevations=True,
                           heights=f"elevation: from {h.get('from', 'the airborne ground')} (moved up {h['up_m']} m)",
                           why=out.get("why", "") + f"; height from {h.get('from', 'the airborne ground')}")
        return out
    done, tr = work / "align3dep" / "DONE.json", work / "align3dep" / "transform.json"
    if done.exists() and tr.exists():
        rep, t = json.loads(done.read_text()), json.loads(tr.read_text())
        if rep.get("accepted") and "correction_utm" in t:
            out.update(source="usgs_3dep", correction_utm=t["correction_utm"],
                       why=f"3DEP fit accepted: shift {rep.get('shift_from_gnss_m')}")
        elif t.get("height_only_accepted") and "correction_utm_height_only" in t:
            out.update(source="gnss_3dep_height",
                       correction_utm=t["correction_utm_height_only"],
                       why=f"3DEP horizontal fit not accepted ({rep.get('checks')}); height "
                           f"from 3DEP ground: up {rep.get('height_only', {}).get('up_m')} m")
        else:
            out["why"] = f"3DEP fit not accepted: {rep.get('checks')}"
    # a DEM Fen supplied (dem/, D36): its height on top of the horizontal placement above; it
    # was measured with that placement, so the two compose
    dem_done, dem_c = work / "dem" / "DONE.json", work / "dem" / "correction.json"
    if use_dem and dem_done.exists() and dem_c.exists():
        rep, c = json.loads(dem_done.read_text()), json.loads(dem_c.read_text())
        if rep.get("accepted"):
            H = np.array(c["correction_utm_height"])
            out.update(source=f"{out['source']}_dem_height",
                       correction_utm=(H @ np.array(out["correction_utm"])).tolist(),
                       why=out["why"] + f"; height from the DEM {Path(rep['dem']).name}: up "
                                        f"{rep.get('up_m')} m")
    return out


def local_to_utm(P, place: dict):
    """Local metres -> UTM metres at the chosen placement."""
    D = np.array(place["correction_utm"])
    U = np.asarray(P, float) + np.array(place["local_origin_utm"])
    return U @ D[:3, :3].T + D[:3, 3]
