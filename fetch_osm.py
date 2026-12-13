"""Step 3b: fetch OpenStreetMap roads, water areas and green areas for a city's
bbox from Overpass and cache them in data/<slug>/osm_roads.json, osm_water.json
and osm_green.json (used by classify.py; water fills in where the lidar has no
water-class points, green areas become parks).

Overpass rate-limits clients, so the cache is reused unless the bbox changed
or --force is given. OSM data is (c) OpenStreetMap contributors, ODbL.

    python fetch_osm.py --city seattle
"""

import argparse
import json
import time
import urllib.parse
import urllib.request

import config as C

PAD_DEG = 0.001  # ~100 m, so roads crossing the bbox edge are kept whole


def bbox_str(city):
    w, s, e, n = city.bbox
    return f"{s - PAD_DEG},{w - PAD_DEG},{n + PAD_DEG},{e + PAD_DEG}"


def road_query(city):
    kinds = "|".join(C.ROAD_WIDTH_M)
    return f'[out:json][timeout:180];way["highway"~"^({kinds})$"]({bbox_str(city)});out tags geom;'


def water_query(city):
    bb = bbox_str(city)
    sel = "".join(f'{t}["{k}"="{v}"]({bb});' for t in ("way", "relation")
                  for k, v in (("natural", "water"), ("waterway", "riverbank")))
    return f"[out:json][timeout:180];({sel});out body geom;"


def green_query(city):
    bb = bbox_str(city)
    sel = "".join(f'{t}["{k}"~"^({"|".join(vs)})$"]({bb});' for t in ("way", "relation")
                  for k, vs in C.GREEN_TAGS.items())
    return f"[out:json][timeout:180];({sel});out body geom;"


def overpass(q):
    body = urllib.parse.urlencode({"data": q}).encode()
    req = urllib.request.Request(C.OVERPASS_URL, data=body, headers={"User-Agent": "lidar-cities/0.1"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 502, 503, 504) or attempt == 3:
                raise
            wait = 30 * (attempt + 1)
            print(f"  Overpass HTTP {exc.code}; retrying in {wait}s")
            time.sleep(wait)
    return data


def cached(path, city, key, extra=None):
    if not path.exists():
        return False
    c = json.loads(path.read_text())
    if c.get("bbox") != list(city.bbox) or (extra and any(c.get(k) != v for k, v in extra.items())):
        return False
    print(f"{city.slug}: cached {len(c[key]):,} {key} ({path.name})")
    return True


def fetch_roads(city, force=False):
    path = city.osm_json
    if not force and cached(path, city, "ways", {"kinds": sorted(C.ROAD_WIDTH_M)}):
        return
    data = overpass(road_query(city))
    ways = [{"tags": el.get("tags", {}), "coords": [[p["lon"], p["lat"]] for p in el["geometry"]]}
            for el in data["elements"] if el.get("type") == "way" and el.get("geometry")]
    path.write_text(json.dumps({
        "bbox": list(city.bbox), "kinds": sorted(C.ROAD_WIDTH_M),
        "osm_base": data.get("osm3s", {}).get("timestamp_osm_base"),
        "attribution": "(c) OpenStreetMap contributors, ODbL", "ways": ways,
    }))
    print(f"{city.slug}: fetched {len(ways):,} road ways -> {path.name}")


def fetch_areas(city, path, query, label, force=False, extra=None):
    """Areas as lists of rings (lon/lat). Closed ways are one outer ring;
    multipolygon relations keep their outer and inner member ways, which
    classify.py stitches into rings."""
    if not force and cached(path, city, "areas", extra):
        return
    data = overpass(query)
    areas = []
    for el in data["elements"]:
        line = lambda g: [[p["lon"], p["lat"]] for p in g]  # noqa: E731
        if el["type"] == "way" and el.get("geometry"):
            areas.append({"outer": [line(el["geometry"])], "inner": []})
        elif el["type"] == "relation":
            mem = [m for m in el.get("members", []) if m.get("type") == "way" and m.get("geometry")]
            areas.append({"outer": [line(m["geometry"]) for m in mem if m.get("role") != "inner"],
                          "inner": [line(m["geometry"]) for m in mem if m.get("role") == "inner"]})
    path.write_text(json.dumps({
        "bbox": list(city.bbox), "osm_base": data.get("osm3s", {}).get("timestamp_osm_base"),
        "attribution": "(c) OpenStreetMap contributors, ODbL", "areas": areas, **(extra or {}),
    }))
    print(f"{city.slug}: fetched {len(areas):,} {label} areas -> {path.name}")


def fetch_water(city, force=False):
    fetch_areas(city, city.osm_water_json, water_query(city), "water", force)


def fetch_green(city, force=False):
    tags = {k: sorted(v) for k, v in C.GREEN_TAGS.items()}
    fetch_areas(city, city.osm_green_json, green_query(city), "green", force, {"tags": tags})


def fetch(city, force=False):
    fetch_roads(city, force)
    time.sleep(2)  # be gentle with Overpass
    fetch_water(city, force)
    time.sleep(2)
    fetch_green(city, force)


def main():
    ap = argparse.ArgumentParser()
    C.city_arg(ap)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    fetch(C.get_city(args.city), args.force)


if __name__ == "__main__":
    main()
