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
GROUND_CLASS = 2
WATER_CLASS = 9
BRIDGE_CLASS = 17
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
WATER_POINT_TOLERANCE_M = 2.5 # looser, for cells that hold water-class points
                              # (Portland's river returns sit at two levels 1.6 m apart)
LOW_OUTLIER_M = 10.0          # cells this far below the 0.5th percentile are dropped
MEDIAN_SIZE = 3               # median window (cells)
MEDIAN_THRESHOLD_M = 1.0      # only replace cells that differ from the median by more

# Surface classes (classify.py -> classes_<res>.npy, uint8 per DSM cell). The
# viewer and Blender tint each class; 0 keeps the plain model color.
SURFACE_GROUND, SURFACE_WATER, SURFACE_ROAD, SURFACE_BRIDGE = 0, 1, 2, 3
SURFACE_TREE, SURFACE_PARK = 4, 5

# Trees: many surveys put trees in class 1 with buildings, and the last-return
# filter in make_dsm.py leaves dense canopy in the model. A canopy cell stands
# out by its share of multi-return pulses (roofs give one return).
TREE_MIN_MULTI_RETURN_SHARE = 0.25  # of class-1/vegetation returns in the cell (3x3 mean)
TREE_MIN_ABOVE_GROUND_M = 2.0       # canopy, not shrubs or lawn
TREE_MAX_ABOVE_GROUND_M = 30.0      # taller is a building wall (glass facades give multi-returns too)
TREE_OPENING_M = 5.0                # canopy narrower than this is a roof-edge rim, not a tree
# Parks: OSM green areas, painted on cells near bare ground (lawns, paths).
PARK_MAX_ABOVE_GROUND_M = 1.5
GREEN_TAGS = {
    "leisure": ("park", "garden", "nature_reserve", "dog_park"),
    "landuse": ("grass", "recreation_ground", "village_green", "meadow", "forest", "cemetery"),
    "natural": ("wood", "scrub", "grassland", "heath"),
}

# Roads come from OpenStreetMap (fetch_osm.py). Full paved width in meters per
# highway=* type when the way has no width/lanes tag; other types are skipped.
ROAD_WIDTH_M = {
    "motorway": 14, "trunk": 12, "primary": 12, "secondary": 10, "tertiary": 9,
    "motorway_link": 7, "trunk_link": 7, "primary_link": 7, "secondary_link": 7, "tertiary_link": 7,
    "residential": 7, "unclassified": 7, "living_street": 6, "pedestrian": 6, "busway": 6,
    "service": 4.5,
}
LANE_WIDTH_M = 3.4
MAX_LIDAR_BRIDGE_SHARE = 0.15  # more class-17 coverage than this means the survey uses 17 for something else
ROAD_MAX_ABOVE_GROUND_M = 2.5  # paint a road cell only if the surface is this close to bare ground
OVERPASS_URL = "https://overpass-api.de/api/interpreter"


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
    # Survey-specific classes read as standard ones, e.g. Mecklenburg 2016 puts
    # road surfaces in 13 and overpass decks in 14: {"13": 2, "14": 17}.
    class_aliases: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)

    def classes_for(self, standard: int) -> tuple:
        """The survey classes that mean `standard` (itself plus any aliases)."""
        return (standard,) + tuple(int(k) for k, v in self.class_aliases.items() if v == standard)

    def class_test(self, standard: int) -> str:
        return " || ".join(f"Classification == {c}" for c in self.classes_for(standard))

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

    def bridge_count(self, res):
        return self.dir / f"bridge_count_{tag(res)}.tif"

    def ground(self, res):
        return self.dir / f"ground_{tag(res)}.tif"

    def veg_count(self, res):
        """Returns that look like vegetation (class 3/4/5, or class 1 multi-return)."""
        return self.dir / f"veg_count_{tag(res)}.tif"

    def cover_count(self, res):
        """All class 1/3/4/5 returns (denominator for the vegetation share)."""
        return self.dir / f"cover_count_{tag(res)}.tif"

    def water_mask(self, res):
        return self.dir / f"water_mask_{tag(res)}.npy"

    def classes_npy(self, res):
        return self.dir / f"classes_{tag(res)}.npy"

    @property
    def osm_json(self) -> Path:
        return self.dir / "osm_roads.json"

    @property
    def osm_water_json(self) -> Path:
        return self.dir / "osm_water.json"

    @property
    def osm_green_json(self) -> Path:
        return self.dir / "osm_green.json"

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
