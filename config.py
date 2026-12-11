"""Shared settings for the lidar-city pipeline.

Cities (bbox, EPT dataset, time zone, ...) live in cities.json. Every script
takes --city <slug> (default: seattle) and writes under data/<slug>/.
"""

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CITIES_JSON = ROOT / "cities.json"
EPT_BASE = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public"

SRC_SRS = "EPSG:3857"   # EPT native

# ASPRS classes. Kept: 1 unclassified, 2 ground, 6 building, 9 water,
# 17 bridge deck, 20 ignored ground. Vegetation 3/4/5 only with --trees.
# Many 3DEP surveys (Seattle, NYC, SF, ...) have no class 6: their buildings
# AND trees are class 1, so trees are suppressed by keeping only *last* returns
# for class 1 (roofs give a single return; canopy pulses usually continue to
# the ground).
NOISE_CLASSES = (7, 18)
KEEP_CLASSES = (1, 2, 6, 9, 17, 20)
VEGETATION_CLASSES = (3, 4, 5)
UNCLASSIFIED = 1
WATER_CLASS = 9
INCLUDE_TREES = False

# Default EPT octree resolution cap (EPSG:3857 units, so ~0.2 m on the ground at
# mid latitudes). Only very dense surveys (e.g. SF at ~150 pts/m2) are thinned.
EPT_RESOLUTION = None

RESOLUTIONS = (0.5, 1.0)  # DSM cell sizes in meters
NODATA = -9999.0

# Cleanup
SMALL_HOLE_SEARCH_M = 6.0     # IDW fill reaches this far for small holes
LARGE_HOLE_AREA_M2 = 400.0    # no-data blobs larger than this are treated as water
                              # when they touch the edge or sit at water level
WATER_TOLERANCE_M = 1.5       # "at water level" tolerance
LOW_OUTLIER_M = 10.0          # cells this far below the 0.5th percentile are dropped
MEDIAN_SIZE = 3               # median window (cells)
MEDIAN_THRESHOLD_M = 1.0      # only replace cells that differ from the median by more


def tag(res: float) -> str:
    return f"{res:g}m".replace(".", "p")


@dataclass
class City:
    slug: str
    name: str
    area: str
    state: str
    bbox: tuple
    ept: str
    tz: str
    view_from: float = 215.0
    ept_resolution: float | None = None
    extra: dict = field(default_factory=dict)

    @property
    def ept_url(self) -> str:
        return f"{EPT_BASE}/{self.ept}/ept.json"

    @property
    def center(self):
        return ((self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2)

    @property
    def work_srs(self) -> str:
        """UTM zone (meters) for the bbox center, northern hemisphere."""
        lon, _ = self.center
        return f"EPSG:{32600 + int((lon + 180) // 6) + 1}"

    # ---- paths
    @property
    def dir(self) -> Path:
        return DATA / self.slug

    @property
    def points_laz(self) -> Path:
        return self.dir / "points.laz"

    @property
    def extent_json(self) -> Path:
        return self.dir / "extent.json"

    def dsm_raw(self, res):
        return self.dir / f"dsm_{tag(res)}_raw.tif"

    def water_count(self, res):
        return self.dir / f"water_count_{tag(res)}.tif"

    def dsm_clean(self, res):
        return self.dir / f"dsm_{tag(res)}.tif"

    def heightfield_npy(self, res):
        return self.dir / f"heightfield_{tag(res)}.npy"

    def heightfield_json(self, res):
        return self.dir / f"heightfield_{tag(res)}.json"


def load_cities() -> list[City]:
    out = []
    for d in json.loads(CITIES_JSON.read_text()):
        known = {k: d[k] for k in City.__dataclass_fields__ if k in d and k != "extra"}
        known["bbox"] = tuple(known["bbox"])
        out.append(City(**known, extra={k: v for k, v in d.items() if k not in known}))
    return out


def get_city(slug: str) -> City:
    for c in load_cities():
        if c.slug == slug:
            return c
    raise SystemExit(f"unknown city {slug!r}; known: {', '.join(c.slug for c in load_cities())}")


def city_arg(ap: argparse.ArgumentParser):
    ap.add_argument("--city", default="seattle", help="city slug from cities.json")
