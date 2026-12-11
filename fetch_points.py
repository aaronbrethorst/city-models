"""Step 1: pull a city's bbox from its EPT dataset, drop noise/withheld,
reproject to the local UTM zone, crop, and cache it as a local LAZ.

The cache remembers which bbox/dataset it holds and refetches automatically
when cities.json changes, so a stale cache can't silently feed later steps.

    python fetch_points.py --city seattle [--force]
"""

import argparse
import json
import math
import re
import urllib.request

import pdal
from pyproj import Transformer

import config as C


def densify(x0, y0, x1, y1, n=50):
    pts = []
    for i in range(n + 1):
        t = i / n
        pts += [(x0 + t * (x1 - x0), y0), (x0 + t * (x1 - x0), y1),
                (x0, y0 + t * (y1 - y0)), (x1, y0 + t * (y1 - y0))]
    return pts


def envelope(transformer, rect):
    xs, ys = zip(*(transformer.transform(x, y) for x, y in densify(*rect)))
    return min(xs), min(ys), max(xs), max(ys)


def utm_extent(city):
    """Axis-aligned UTM rectangle covering the lon/lat bbox, snapped to 1 m so
    the 0.5 m and 1 m grids line up exactly."""
    to_utm = Transformer.from_crs("EPSG:4326", city.work_srs, always_xy=True)
    x0, y0, x1, y1 = envelope(to_utm, city.bbox)
    return math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1)


def survey_info(city):
    """Best-effort USGS project name and survey metadata for attribution."""
    info = {"ept": city.ept, "project": city.ept}
    try:
        with urllib.request.urlopen(f"{C.EPT_BASE}/{city.ept}/ept-sources/list.json", timeout=30) as r:
            first = json.load(r)[0]["path"]
        m = re.search(r"Projects/([^/]+)/", first)
        if m:
            info["project"] = m.group(1)
    except Exception as exc:  # attribution is nice-to-have
        print(f"  (no source list: {exc})")
    return info


def main():
    ap = argparse.ArgumentParser()
    C.city_arg(ap)
    ap.add_argument("--force", action="store_true", help="re-download even if cached")
    args = ap.parse_args()
    city = C.get_city(args.city)

    city.dir.mkdir(parents=True, exist_ok=True)
    ext = utm_extent(city)
    want = {"bbox_lonlat": list(city.bbox), "ept": city.ept,
            "ept_resolution": city.ept_resolution or C.EPT_RESOLUTION}

    have = json.loads(city.extent_json.read_text()) if city.extent_json.exists() else {}
    fresh = city.points_laz.exists() and all(have.get(k) == v for k, v in want.items())
    if fresh and not args.force:
        print(f"{city.slug}: {city.points_laz.name} is current; use --force to refetch")
        return

    # Query bounds in EPSG:3857: envelope of the UTM rectangle, padded 20 m.
    utm_to_merc = Transformer.from_crs(city.work_srs, C.SRC_SRS, always_xy=True)
    mx0, my0, mx1, my1 = envelope(utm_to_merc, ext)
    pad = 20
    bounds = f"([{mx0 - pad},{mx1 + pad}],[{my0 - pad},{my1 + pad}])"

    reader = {"type": "readers.ept", "filename": city.ept_url, "bounds": bounds, "threads": 16}
    if want["ept_resolution"]:
        reader["resolution"] = want["ept_resolution"]
    noise = " && ".join(f"Classification != {c}" for c in C.NOISE_CLASSES)
    pipeline = [
        reader,
        {"type": "filters.expression", "expression": f"Withheld == 0 && {noise}"},
        {"type": "filters.reprojection", "in_srs": C.SRC_SRS, "out_srs": city.work_srs},
        {"type": "filters.crop", "bounds": f"([{ext[0]},{ext[2]}],[{ext[1]},{ext[3]}])"},
        {"type": "writers.las", "filename": str(city.points_laz), "compression": "laszip",
         "minor_version": 4, "dataformat_id": 6,
         "scale_x": 0.01, "scale_y": 0.01, "scale_z": 0.01,
         "offset_x": "auto", "offset_y": "auto", "offset_z": "auto"},
    ]
    (city.dir / "fetch_pipeline.json").write_text(json.dumps(pipeline, indent=2))
    print(f"{city.slug}: {city.ept} -> {city.work_srs}, UTM extent {ext}")
    n = pdal.Pipeline(json.dumps(pipeline)).execute()
    print(f"{city.slug}: wrote {n:,} points")

    city.extent_json.write_text(json.dumps(
        {**want, "utm_extent": ext, "srs": city.work_srs, "points": n,
         "survey": survey_info(city)}, indent=2))


if __name__ == "__main__":
    main()
