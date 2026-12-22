#!/usr/bin/env python3
"""Download the USGS 3DEP airborne lidar tiles that cover a scan (public data, no login).

The scan's bounding box (from georeference/, plus --margin) is sent to the USGS National Map
product search (TNM Access API); of the lidar collections it returns, the newest one is chosen
and its tiles that overlap the box are downloaded to <work>/3dep/. A list of what was found and
chosen is written to 3dep/tiles.json.

This is the pipeline's only network step. Run it on a machine with internet access:
    python -m points_engine.scan.fetch_3dep --work <work> [--margin 50]
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from pyproj import Transformer

API = "https://tnmaccess.nationalmap.gov/api/v1/products"


def scan_bbox_lonlat(work: Path, margin: float):
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    traj = np.loadtxt(work / "georeference" / "poses_utm.tum", comments="#")[:, 1:3]
    lo, hi = traj.min(0) - margin, traj.max(0) + margin
    tr = Transformer.from_crs(f"EPSG:{geo['utm_epsg']}", "EPSG:4326", always_xy=True)
    xs, ys = tr.transform([lo[0], hi[0], lo[0], hi[0]], [lo[1], lo[1], hi[1], hi[1]])
    return min(xs), min(ys), max(xs), max(ys)


def collection(title: str) -> str:
    # 'USGS Lidar Point Cloud <project> <tile>' -> '<project>'
    parts = title.replace("USGS Lidar Point Cloud ", "").split(" ")
    return " ".join(parts[:-1]) if len(parts) > 1 else parts[0]


def main():
    ap = argparse.ArgumentParser(description="Download USGS 3DEP lidar covering the scan")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--margin", type=float, default=50.0, help="m around the scanned path")
    ap.add_argument("--collection", help="choose a collection by name instead of the newest")
    args = ap.parse_args()
    out = args.work / "3dep"
    out.mkdir(parents=True, exist_ok=True)
    w, s, e, n = scan_bbox_lonlat(args.work, args.margin)
    q = urllib.parse.urlencode({"bbox": f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}",
                                "datasets": "Lidar Point Cloud (LPC)", "prodFormats": "LAZ",
                                "outputFormat": "JSON", "max": 100})
    with urllib.request.urlopen(f"{API}?{q}", timeout=60) as r:
        items = json.load(r).get("items", [])
    if not items:
        raise SystemExit("USGS returned no lidar tiles for this area")
    by = {}
    for it in items:
        by.setdefault(collection(it["title"]), []).append(it)
    newest = max(by, key=lambda c: max((i.get("publicationDate") or "") for i in by[c]))
    chosen = args.collection or newest
    if chosen not in by:
        raise SystemExit(f"collection '{chosen}' not found; available: {', '.join(by)}")
    listing = {"bbox_lonlat": [w, s, e, n], "chosen": chosen,
               "collections": {c: [{"title": i["title"], "date": i.get("publicationDate"),
                                    "mb": round((i.get("sizeInBytes") or 0) / 1e6, 1),
                                    "url": i["downloadURL"]} for i in v] for c, v in by.items()}}
    (out / "tiles.json").write_text(json.dumps(listing, indent=1))
    for it in by[chosen]:
        dst = out / Path(urllib.parse.urlparse(it["downloadURL"]).path).name
        if dst.exists() and dst.stat().st_size == (it.get("sizeInBytes") or -1):
            print(f"have {dst.name}")
            continue
        print(f"downloading {dst.name} ({(it.get('sizeInBytes') or 0) / 1e6:.0f} MB) ...", flush=True)
        download(candidate_urls(it), dst)
    print(f"done: collection '{chosen}', {len(by[chosen])} tile(s) in {out}")


def candidate_urls(item):
    """The S3 mirror of USGS staged products first (no rate limit), then the listed URLs.
    rockyweb.usgs.gov answered 429 Too Many Requests on 2026-12-02."""
    urls = []
    for u in (item.get("downloadURL"), item.get("downloadLazURL"),
              (item.get("urls") or {}).get("LAZ")):
        if not u:
            continue
        if "rockyweb.usgs.gov/vdelivery/Datasets/Staged/" in u:
            urls.append(u.replace("https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/",
                                  "https://prd-tnm.s3.amazonaws.com/StagedProducts/"))
        urls.append(u)
    return list(dict.fromkeys(urls))  # unique, order kept


def download(urls, dst, tries=5):
    import time
    headers = {"User-Agent": "scan-pipeline/0.1 (open-source lidar processing)"}
    tmp = dst.with_suffix(".part")
    last = None
    for url in urls:
        for k in range(tries):
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
                    while chunk := r.read(1 << 20):
                        f.write(chunk)
                tmp.rename(dst)
                print(f"  from {urllib.parse.urlparse(url).netloc}")
                return
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code == 429:  # rate limited: wait as asked (or back off), then retry
                    wait = int(exc.headers.get("Retry-After", 0) or 0) or 15 * (k + 1)
                    print(f"  {urllib.parse.urlparse(url).netloc}: busy (429), waiting {wait} s")
                    time.sleep(wait)
                    continue
                print(f"  {urllib.parse.urlparse(url).netloc}: HTTP {exc.code}, trying next")
                break
            except urllib.error.URLError as exc:
                last = exc
                print(f"  {urllib.parse.urlparse(url).netloc}: {exc.reason}, trying next")
                break
    raise SystemExit(f"could not download {dst.name}: {last}")


if __name__ == "__main__":
    main()
