"""Step 3: fill holes, flatten Elliott Bay, kill speckle, and export the
heightfield for Blender (.npy + .json) alongside a cleaned GeoTIFF and the
water mask (water_mask_<res>.npy).

    python clean_dsm.py --city seattle
"""

import argparse
import json

import numpy as np
import rasterio
from rasterio.fill import fillnodata
from scipy import ndimage

import config as C


def water_level(dsm, valid, wcount):
    w = valid & (wcount > 0)
    if w.sum() > 100:
        # Water returns are sparse and noisy (waves, boats); a low-ish percentile
        # of the cells that contain them is a stable surface estimate.
        return float(np.percentile(dsm[w], 25)), "class-9 points"
    return float(np.percentile(dsm[valid], 0.5)), "minimum ground"


def water_mask(dsm, valid, wcount, level, res):
    near = valid & (np.abs(dsm - level) < C.WATER_TOLERANCE_M)
    water = valid & (wcount > 0) & (np.abs(dsm - level) < C.WATER_POINT_TOLERANCE_M)

    holes, n = ndimage.label(~valid)
    if n:
        sizes = ndimage.sum(np.ones_like(holes), holes, index=np.arange(1, n + 1))
        min_cells = C.LARGE_HOLE_AREA_M2 / res**2
        edge_ids = set(np.unique(np.concatenate(
            [holes[0], holes[-1], holes[:, 0], holes[:, -1]])))
        for i in np.flatnonzero(sizes >= min_cells) + 1:
            blob = holes == i
            ring = ndimage.binary_dilation(blob, iterations=2) & valid
            at_water = ring.any() and np.median(np.abs(dsm[ring] - level)) < C.WATER_TOLERANCE_M
            if i in edge_ids or at_water:
                water |= blob

    # Grow the mask over the speckle between water returns, but only onto cells
    # that are empty or already at water level (never onto piers or seawalls).
    grown = ndimage.binary_closing(water, iterations=max(1, int(3 / res)))
    water |= grown & (~valid | near)
    return water


def despeckle(a):
    """Replace a cell with the 3x3 median only if it is an isolated outlier:
    at least 7 of its 8 neighbours differ from it by more than the threshold.
    Single/double-pixel spikes and pits go; building edges and corners stay."""
    med = ndimage.median_filter(a, size=C.MEDIAN_SIZE, mode="nearest")
    p = np.pad(a, 1, mode="edge")
    h, w = a.shape
    differ = np.zeros(a.shape, np.uint8)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                nb = p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
                differ += np.abs(nb - a) > C.MEDIAN_THRESHOLD_M
    out = a.copy()
    hit = differ >= 7
    out[hit] = med[hit]
    return out, int(hit.sum())


def process(city, res):
    with rasterio.open(city.dsm_raw(res)) as src:
        dsm = src.read(1).astype(np.float32)
        profile = src.profile
        transform = src.transform
    if city.water_count(res).exists():
        with rasterio.open(city.water_count(res)) as src:
            wcount = src.read(1)
    else:
        wcount = np.zeros(dsm.shape, np.float32)

    valid = dsm != C.NODATA
    # Drop deep low outliers (multipath "below ground" returns) before anything
    # uses the minimum; they'd otherwise become pits and skew the water level.
    floor = np.percentile(dsm[valid], 0.5) - C.LOW_OUTLIER_M
    low = valid & (dsm < floor)
    dsm[low] = C.NODATA
    valid &= ~low
    level, level_src = water_level(dsm, valid, wcount)
    water = water_mask(dsm, valid, wcount, level, res)
    print(f"{city.slug} {res} m: dropped {low.sum():,} low outliers, valid {valid.mean():.1%}, water level {level:.2f} m ({level_src}), "
          f"water {water.mean():.1%} of area")

    dsm[water] = level
    valid |= water

    # Small holes: GDAL inverse-distance fill.
    filled = fillnodata(dsm, mask=valid.astype(np.uint8),
                        max_search_distance=C.SMALL_HOLE_SEARCH_M / res, smoothing_iterations=0)
    still = (filled == C.NODATA) | ~np.isfinite(filled)
    if still.any():  # anything bigger: nearest neighbour
        idx = ndimage.distance_transform_edt(still, return_distances=False, return_indices=True)
        filled = filled[tuple(idx)]
    print(f"  filled {(~valid).sum():,} holes cells ({still.sum():,} by nearest)")

    clean, n = despeckle(filled)
    clean[water] = level  # keep the bay dead flat
    print(f"  despeckled {n:,} cells; z range {clean.min():.1f}..{clean.max():.1f} m")

    profile.update(dtype="float32", nodata=None, compress="deflate", predictor=3, tiled=True)
    with rasterio.open(city.dsm_clean(res), "w", **profile) as dst:
        dst.write(clean, 1)

    np.save(city.heightfield_npy(res), clean)
    np.save(city.water_mask(res), water)  # for classify.py (surface tints)
    city.heightfield_json(res).write_text(json.dumps({
        "resolution_m": res, "width": clean.shape[1], "height": clean.shape[0],
        "origin_utm": [transform.c, transform.f], "srs": str(profile["crs"]),
        "water_level_m": level, "z_min_m": float(clean.min()), "z_max_m": float(clean.max()),
        "row0": "north",
    }, indent=2))


def main():
    ap = argparse.ArgumentParser()
    C.city_arg(ap)
    city = C.get_city(ap.parse_args().city)
    for res in C.RESOLUTIONS:
        process(city, res)


if __name__ == "__main__":
    main()
