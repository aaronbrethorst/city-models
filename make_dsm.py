"""Step 2: grid the cached points into max-Z DSM GeoTIFFs with PDAL writers.gdal,
plus per resolution: a water-point count (to flatten the bay), a bridge-deck
point count and a bare-ground mean height (both used by classify.py).

    python make_dsm.py --city seattle [--trees]
    python make_dsm.py --city seattle --aux-only   # only the extra rasters
"""

import argparse
import json

import pdal

import config as C


def class_expression(city, include_trees: bool) -> str:
    classes = C.KEEP_CLASSES + (C.VEGETATION_CLASSES if include_trees else ())
    classes += tuple(int(k) for k, v in city.class_aliases.items() if v in classes)
    keep = " || ".join(f"Classification == {c}" for c in classes)
    expr = f"({keep})"
    if not include_trees:
        # Class 1 holds buildings and trees: keep only last returns for it.
        expr += f" && (Classification != {C.UNCLASSIFIED} || ReturnNumber == NumberOfReturns)"
    return expr


def gdal_writer(path, res, ext, output_type, srs, inputs=None):
    w = {
        "type": "writers.gdal", "filename": str(path), "resolution": res,
        "output_type": output_type, "binmode": True,  # strict per-cell binning
        "window_size": 0,                              # no PDAL hole fill; we do our own
        "nodata": C.NODATA, "data_type": "float32",
        "bounds": f"([{ext[0]},{ext[2] - res / 2}],[{ext[1]},{ext[3] - res / 2}])",
        "override_srs": srs,
        "gdalopts": "COMPRESS=DEFLATE,PREDICTOR=3,TILED=YES",
    }
    if inputs:
        w["inputs"] = inputs
    return w


def run(stages, label):
    n = pdal.Pipeline(json.dumps(stages)).execute()
    print(f"  {label}: {n:,} points")


def aux_rasters(city, ext, srs):
    """Water count, bridge count, ground mean and vegetation/cover counts for every resolution, from a
    single read of the LAZ (tagged branches). A survey with no points of a
    class makes writers.gdal fail; fall back to one branch at a time then."""
    veg = " || ".join(f"Classification == {c}" for c in C.VEGETATION_CLASSES)
    jobs = [("water", city.class_test(C.WATER_CLASS), "count", city.water_count),
            ("bridge", city.class_test(C.BRIDGE_CLASS), "count", city.bridge_count),
            ("ground", city.class_test(C.GROUND_CLASS), "mean", city.ground),
            # tree detection in classify.py: multi-return share of class-1/vegetation returns
            ("veg", f"(Classification == {C.UNCLASSIFIED} && NumberOfReturns > 1) || {veg}", "count", city.veg_count),
            ("cover", f"Classification == {C.UNCLASSIFIED} || {veg}", "count", city.cover_count)]
    for _, _, _, path in jobs:
        for res in C.RESOLUTIONS:
            path(res).unlink(missing_ok=True)

    def stages(subset):
        # PDAL only executes what feeds the final stage, so every branch ends in
        # writers (which pass points through) joined by one filters.merge.
        st = [{"type": "readers.las", "filename": str(city.points_laz), "tag": "pts"}]
        leaves = []
        for name, test, kind, path in subset:
            st.append({"type": "filters.expression", "expression": test,
                       "inputs": ["pts"], "tag": name})
            for res in C.RESOLUTIONS:
                w = gdal_writer(path(res), res, ext, kind, srs, [name])
                w["tag"] = f"{name}_{C.tag(res)}"
                leaves.append(w["tag"])
                st.append(w)
        st.append({"type": "filters.merge", "inputs": leaves})
        return st

    try:
        run(stages(jobs), "water/bridge/ground/vegetation rasters")
        return
    except RuntimeError as exc:
        print(f"  combined aux pass failed ({exc}); retrying per class")
    for job in jobs:
        for res in C.RESOLUTIONS:
            job[3](res).unlink(missing_ok=True)
        try:
            run(stages([job]), f"{job[0]} rasters")
        except RuntimeError as exc:
            print(f"  no {job[0]}-class points ({exc})")


def main():
    ap = argparse.ArgumentParser()
    C.city_arg(ap)
    ap.add_argument("--trees", action="store_true", help="include vegetation (all class-1 returns)")
    ap.add_argument("--aux-only", action="store_true", help="only rebuild the water/bridge/ground/vegetation rasters")
    args = ap.parse_args()
    include_trees = args.trees or C.INCLUDE_TREES

    city = C.get_city(args.city)
    extent = json.loads(city.extent_json.read_text())
    ext, srs = extent["utm_extent"], extent["srs"]
    reader = {"type": "readers.las", "filename": str(city.points_laz)}
    expr = class_expression(city, include_trees)

    if not args.aux_only:
        print(f"{city.slug}: class filter: {expr}")
        for res in C.RESOLUTIONS:
            run([reader, {"type": "filters.expression", "expression": expr},
                 gdal_writer(city.dsm_raw(res), res, ext, "max", srs)], f"DSM -> {city.dsm_raw(res).name}")
    aux_rasters(city, ext, srs)


if __name__ == "__main__":
    main()
