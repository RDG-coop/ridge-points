"""Finding and downloading public airborne lidar for an area (USGS 3DEP, through the National Map).

The area's box in longitude and latitude is sent to the USGS product search; the lidar
collections that cover it come back, each with its tiles. One collection is chosen (the newest
by default) and its tiles are downloaded. Public data, no login. The only thing sent is the box.

What it does not know: lidar a state publishes itself and USGS has not taken in yet, which may
be newer. The collection's date is shown so a person can tell.

No QGIS imports (the panel does the map work); the engine's `fetch_3dep` does the same for a
scan built without the panel.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

API = "https://tnmaccess.nationalmap.gov/api/v1/products"
AGENT = "ridge-points (open-source lidar processing)"
STAGED = "https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/"
MIRROR = "https://prd-tnm.s3.amazonaws.com/StagedProducts/"  # the same files, without the rate limit


class DownloadFailed(RuntimeError):
    """Said in plain words: what could not be found or fetched, and why."""


@dataclass
class Tile:
    title: str
    urls: list
    size: int  # bytes; 0 when USGS doesn't say

    @property
    def name(self) -> str:
        return Path(urllib.parse.urlparse(self.urls[0]).path).name


@dataclass
class Collection:
    name: str
    date: str  # the newest publication date among its tiles (yyyy-mm-dd), or ""
    tiles: list = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(t.size for t in self.tiles)

    def describe(self) -> str:
        n = len(self.tiles)
        mb = f"{self.size / 1e6:,.0f} MB" if self.size else "size not given"
        return f"{self.name}  (published {self.date or 'date not given'}; {n} tile{'s' if n != 1 else ''}, {mb})"


def collection_name(title: str) -> str:
    """'USGS Lidar Point Cloud <project> <tile>' -> '<project>'."""
    parts = title.replace("USGS Lidar Point Cloud ", "").split(" ")
    return " ".join(parts[:-1]) if len(parts) > 1 else parts[0]


def candidate_urls(item: dict) -> list:
    """Where a tile can be fetched from: the mirror first, then the addresses USGS lists."""
    urls = []
    for u in (item.get("downloadURL"), item.get("downloadLazURL"), (item.get("urls") or {}).get("LAZ")):
        if not u:
            continue
        if u.startswith(STAGED):
            urls.append(u.replace(STAGED, MIRROR))
        urls.append(u)
    return list(dict.fromkeys(urls))


def group(items: list) -> list:
    """The search's items as collections, newest first."""
    by = {}
    for it in items:
        urls = candidate_urls(it)
        if not urls:
            continue
        c = by.setdefault(collection_name(it.get("title", "")), Collection(collection_name(it.get("title", "")), ""))
        c.tiles.append(Tile(it.get("title", ""), urls, int(it.get("sizeInBytes") or 0)))
        c.date = max(c.date, (it.get("publicationDate") or "")[:10])
    return sorted(by.values(), key=lambda c: c.date, reverse=True)


def search(west: float, south: float, east: float, north: float, timeout: float = 60) -> list:
    """The lidar collections covering the box (degrees), newest first."""
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise DownloadFailed("The area isn't a box in longitude and latitude, so it can't be searched.")
    q = urllib.parse.urlencode(
        {
            "bbox": f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}",
            "datasets": "Lidar Point Cloud (LPC)",
            "prodFormats": "LAZ",
            "outputFormat": "JSON",
            "max": 200,
        }
    )
    items, last = None, None
    for wait in (0, 5):  # the USGS search is often slow to answer: asked twice before giving up
        time.sleep(wait)
        try:
            req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (a fixed https address)
                items = json.load(r).get("items", [])
            break
        except urllib.error.HTTPError as e:
            last = f"The USGS lidar search answered but is not working just now (error {e.code}). Try again later."
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            last = f"The USGS lidar search could not be reached ({e}). Is this computer online?"
    if items is None:
        raise DownloadFailed(last)
    found = group(items)
    if not found:
        raise DownloadFailed(
            "USGS has no lidar tiles for this area. Your state may publish its own: download it there "
            "and add the file."
        )
    return found


def download(collection: Collection, folder, progress=None, cancelled=None, tries: int = 4) -> list:
    """Fetch the collection's tiles into the folder; returns their paths. A tile already there at
    its full size is not fetched again. progress(fraction, text); cancelled() -> True stops it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    total = collection.size or len(collection.tiles)
    done, out = 0, []
    for i, tile in enumerate(collection.tiles):
        dst = folder / tile.name
        if dst.exists() and tile.size and dst.stat().st_size == tile.size:
            done += tile.size or 1
            out.append(str(dst))
            continue
        part, last = dst.with_name(dst.name + ".part"), None
        for url in tile.urls:
            for k in range(tries):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
                    with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:  # noqa: S310
                        got = 0
                        while chunk := r.read(1 << 20):
                            if cancelled and cancelled():
                                raise DownloadFailed("The download was stopped.")
                            f.write(chunk)
                            got += len(chunk)
                            if progress:
                                frac = (done + (got if collection.size else got / max(tile.size, got))) / total
                                progress(
                                    min(frac, 1.0), f"Downloading {tile.name} ({i + 1} of {len(collection.tiles)})"
                                )
                    part.replace(dst)
                    last = None
                    break
                except urllib.error.HTTPError as e:
                    last = e
                    if e.code == 429:  # busy: wait as asked, then try again
                        time.sleep(int(e.headers.get("Retry-After", 0) or 0) or 15 * (k + 1))
                        continue
                    break
                except (urllib.error.URLError, TimeoutError) as e:
                    last = e
                    break
            if dst.exists():
                break
        if not dst.exists():
            part.unlink(missing_ok=True)
            raise DownloadFailed(f"{tile.name} could not be downloaded ({last}). The tiles already fetched are kept.")
        done += tile.size or 1
        out.append(str(dst))
    return out
