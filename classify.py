"""Step 3c: build a per-cell surface class grid (ground / water / road / bridge /
tree / park) for tinting the model. Writes data/<slug>/classes_<res>.npy (uint8, same grid
as heightfield_<res>.npy; codes in config.SURFACE_*).

Sources:
  water   the lidar water mask saved by clean_dsm.py, plus OSM water areas
          (natural=water, waterway=riverbank) where the surface is flat at the
          area's own level (for surveys without water-class points, e.g. the
          Mississippi in New Orleans; tint only, the geometry is unchanged)
  bridge  cells holding lidar bridge-deck points (class 17), plus OSM ways
          tagged bridge=*
  road    OSM highway lines (fetch_osm.py), buffered to their width, kept only
          where the surface is near bare ground, so rooftops, overpass decks
          and the ground under them stay untinted
  tree    canopy left in the model: cells well above bare ground where a large
          share of the class-1/vegetation returns are multi-return pulses
          (veg_count / cover_count from make_dsm.py; roofs give one return)
  park    OSM green areas (parks, gardens, grass, woods) near bare ground

    python classify.py --city seattle
"""

import argparse
import functools
import json
import re

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.fill import fillnodata
from scipy import ndimage

import config as C

SKIP_SERVICE = {"parking_aisle", "drive-through"}


def is_set(v):
    return v is not None and v != "no"


def road_width(tags):
    w = re.match(r"\s*([\d.]+)\s*m?\s*$", tags.get("width", ""))
    if w:
        return float(w.group(1))
    lanes = re.match(r"\s*(\d+)", tags.get("lanes", ""))
    if lanes and tags["highway"] not in ("service", "pedestrian", "living_street"):
        return min(30.0, int(lanes.group(1)) * C.LANE_WIDTH_M + 1.0)
    return float(C.ROAD_WIDTH_M[tags["highway"]])


def split_ways(osm):
    """-> (ground roads, bridge roads), each a list of (coords lon/lat, width m)."""
    ground, bridge = [], []
    for way in osm["ways"]:
        t = way["tags"]
        if t.get("highway") not in C.ROAD_WIDTH_M or len(way["coords"]) < 2:
            continue
        if is_set(t.get("tunnel")) or t.get("covered") == "yes" or t.get("area") == "yes":
            continue
        if t.get("service") in SKIP_SERVICE or t.get("indoor") == "yes":
            continue
        try:
            if float(t.get("layer", 0)) < 0:
                continue
        except ValueError:
            pass
        (bridge if is_set(t.get("bridge")) else ground).append((way["coords"], road_width(t)))
    return ground, bridge


def strips(ways, to_utm, shape, transform, res):
    """Rasterize center lines, then widen each to its own width with one
    distance transform (each cell takes the width of its nearest line cell)."""
    if not ways:
        return np.zeros(shape, bool)
    shapes = []
    for coords, width in sorted(ways, key=lambda w: w[1]):  # wider roads drawn last win
        xs, ys = to_utm.transform(*zip(*coords))
        shapes.append(({"type": "LineString", "coordinates": list(zip(xs, ys))}, width / 2))
    half = rasterize(shapes, out_shape=shape, transform=transform, fill=0, all_touched=True, dtype="float32")
    dist, (iy, ix) = ndimage.distance_transform_edt(half == 0, return_indices=True)
    return dist * res <= np.maximum(half[iy, ix], res / 2)


def stitch(lines):
    """Join multipolygon member ways end to end into closed rings."""
    pool = [list(map(tuple, ln)) for ln in lines if len(ln) >= 2]
    rings = []
    while pool:
        ring = pool.pop()
        while ring[0] != ring[-1]:
            for i, ln in enumerate(pool):
                if ln[0] == ring[-1]:
                    ring += ln[1:]
                elif ln[-1] == ring[-1]:
                    ring += ln[::-1][1:]
                else:
                    continue
                pool.pop(i)
                break
            else:
                ring.append(ring[0])  # open chain: close it straight
        if len(ring) >= 4:
            rings.append(ring)
    return rings


def osm_area_mask(osm_areas, to_utm, shape, transform):
    def polys(rings):
        out = []
        for r in rings:
            xs, ys = to_utm.transform(*zip(*r))
            out.append(({"type": "Polygon", "coordinates": [list(zip(xs, ys))]}, 1))
        return out
    outer = polys(r for a in osm_areas["areas"] for r in stitch(a["outer"]))
    inner = polys(r for a in osm_areas["areas"] for r in stitch(a["inner"]))
    m = rasterize(outer, out_shape=shape, transform=transform, fill=0, dtype="uint8").astype(bool) if outer \
        else np.zeros(shape, bool)
    if inner:
        m &= ~rasterize(inner, out_shape=shape, transform=transform, fill=0, dtype="uint8").astype(bool)
    return m


def flat_water(area, dsm):
    """Cells of each OSM water area at that area's own surface level (so boats,
    piers and bridges inside the polygon stay untinted)."""
    labels, n = ndimage.label(area)
    out = np.zeros(area.shape, bool)
    for i in range(1, n + 1):
        blob = labels == i
        level = np.percentile(dsm[blob], 25)
        out |= blob & (np.abs(dsm - level) < C.WATER_TOLERANCE_M)
    return out


def bare_ground(city, res, shape):
    """Mean class-2 height per cell, holes (under buildings) interpolated."""
    with rasterio.open(city.ground(res)) as src:
        g = src.read(1).astype(np.float32)
    valid = g != C.NODATA
    g = fillnodata(g, mask=valid.astype(np.uint8), max_search_distance=60 / res, smoothing_iterations=0)
    still = (g == C.NODATA) | ~np.isfinite(g)
    if still.any():
        idx = ndimage.distance_transform_edt(still, return_distances=False, return_indices=True)
        g = g[tuple(idx)]
    assert g.shape == shape
    return g


def count_raster(path, shape):
    if not path.exists():
        return np.zeros(shape, np.float32)
    with rasterio.open(path) as src:
        a = src.read(1)
    return np.where(a == C.NODATA, 0, a)


@functools.cache
def coarse_tree_mask(slug):
    """Canopy on the coarsest grid: mostly multi-return pulses, 2-30 m above bare
    ground. Finer cells hold too few returns to judge, and canopy gaps reach the
    ground there, so finer grids reuse this mask. The 3x3 mean and an opening
    with a disk TREE_OPENING_M across drop the multi-return rims along roof edges."""
    city, res = C.get_city(slug), max(C.RESOLUTIONS)
    with rasterio.open(city.dsm_clean(res)) as src:
        dsm = src.read(1)
    shape = dsm.shape
    veg, cover = count_raster(city.veg_count(res), shape), count_raster(city.cover_count(res), shape)
    if not cover.any() or not city.ground(res).exists():
        return np.zeros(shape, bool)
    above = dsm - bare_ground(city, res, shape)
    share = ndimage.uniform_filter(veg, 3) / np.maximum(ndimage.uniform_filter(cover, 3), 1e-6)
    canopy = (share >= C.TREE_MIN_MULTI_RETURN_SHARE) & (above > C.TREE_MIN_ABOVE_GROUND_M) \
        & (above < C.TREE_MAX_ABOVE_GROUND_M)
    r = max(1, round(C.TREE_OPENING_M / 2 / res))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return ndimage.binary_opening(canopy, yy ** 2 + xx ** 2 <= r * r + r)


def tree_mask(city, res, shape, above):
    """The coarse canopy mask on this grid, minus cells that are near the ground here."""
    f = round(max(C.RESOLUTIONS) / res)
    m = coarse_tree_mask(city.slug)
    m = np.repeat(np.repeat(m, f, 0), f, 1)[:shape[0], :shape[1]]
    return m & (above > C.TREE_MIN_ABOVE_GROUND_M)


def process(city, res, osm, osm_water, osm_green):
    with rasterio.open(city.dsm_clean(res)) as src:
        dsm = src.read(1)
        transform, crs = src.transform, src.crs
    shape = dsm.shape
    water = np.load(city.water_mask(res)) if city.water_mask(res).exists() else np.zeros(shape, bool)
    to_utm = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    n_osm_water = 0
    if osm_water is not None and osm_water["areas"]:
        extra = flat_water(osm_area_mask(osm_water, to_utm, shape, transform), dsm) & ~water
        n_osm_water = int(extra.sum())
        water = water | extra
    classes = np.full(shape, C.SURFACE_GROUND, np.uint8)
    classes[water] = C.SURFACE_WATER
    above = dsm - bare_ground(city, res, shape) if city.ground(res).exists() else None
    if above is not None and osm_green is not None and osm_green["areas"]:
        park = osm_area_mask(osm_green, to_utm, shape, transform) & (above < C.PARK_MAX_ABOVE_GROUND_M) & ~water
        classes[park] = C.SURFACE_PARK
    if above is not None:
        classes[tree_mask(city, res, shape, above) & ~water] = C.SURFACE_TREE

    deck = (count_raster(city.bridge_count(res), shape) > 0) & ~water
    n_lidar_bridge = int(deck.sum())
    lidar_share = n_lidar_bridge / max(1, int((~water).sum()))
    if lidar_share > C.MAX_LIDAR_BRIDGE_SHARE:
        # Not every survey uses 17 for bridge decks (NYC's covers most of the
        # island): implausible coverage means the class means something else.
        print(f"  class 17 covers {lidar_share:.0%} of land: not bridge decks here; using OSM bridges only")
        deck[:] = False
        n_lidar_bridge = 0
    n_osm_bridge = 0
    if osm is not None and above is not None:
        ground_ways, bridge_ways = split_ways(osm)
        road = strips(ground_ways, to_utm, shape, transform, res) & (above < C.ROAD_MAX_ABOVE_GROUND_M) & ~water
        osm_deck = strips(bridge_ways, to_utm, shape, transform, res) & ~water
        classes[road] = C.SURFACE_ROAD
        deck |= osm_deck
        n_osm_bridge = int(osm_deck.sum())
    classes[deck] = C.SURFACE_BRIDGE

    np.save(city.classes_npy(res), classes)
    share = lambda k: f"{(classes == k).mean():.1%}"  # noqa: E731
    print(f"{city.slug} {res} m: water {share(C.SURFACE_WATER)} ({n_osm_water:,} cells from OSM), road {share(C.SURFACE_ROAD)}, "
          f"bridge {share(C.SURFACE_BRIDGE)} ({n_osm_bridge:,} OSM cells, "
          f"{n_lidar_bridge:,} lidar class-17 cells), tree {share(C.SURFACE_TREE)}, park {share(C.SURFACE_PARK)}")


def main():
    ap = argparse.ArgumentParser()
    C.city_arg(ap)
    city = C.get_city(ap.parse_args().city)
    osm = json.loads(city.osm_json.read_text()) if city.osm_json.exists() else None
    if osm is None:
        print(f"{city.slug}: no {city.osm_json.name}; roads skipped (run fetch_osm.py)")
    osm_water = json.loads(city.osm_water_json.read_text()) if city.osm_water_json.exists() else None
    osm_green = json.loads(city.osm_green_json.read_text()) if city.osm_green_json.exists() else None
    for res in C.RESOLUTIONS:
        process(city, res, osm, osm_water, osm_green)


if __name__ == "__main__":
    main()
