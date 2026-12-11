"""Step 2: grid the cached points into max-Z DSM GeoTIFFs with PDAL writers.gdal,
plus a water-point count raster per resolution (used to flatten the bay).

    python make_dsm.py --city seattle [--trees]
"""

import argparse
import json

import pdal

import config as C


def class_expression(include_trees: bool) -> str:
    classes = C.KEEP_CLASSES + (C.VEGETATION_CLASSES if include_trees else ())
    keep = " || ".join(f"Classification == {c}" for c in classes)
    expr = f"({keep})"
    if not include_trees:
        # Class 1 holds buildings and trees: keep only last returns for it.
        expr += f" && (Classification != {C.UNCLASSIFIED} || ReturnNumber == NumberOfReturns)"
    return expr


def gdal_writer(path, res, ext, output_type, srs):
    return {
        "type": "writers.gdal", "filename": str(path), "resolution": res,
        "output_type": output_type, "binmode": True,  # strict per-cell binning
        "window_size": 0,                              # no PDAL hole fill; we do our own
        "nodata": C.NODATA, "data_type": "float32",
        "bounds": f"([{ext[0]},{ext[2] - res / 2}],[{ext[1]},{ext[3] - res / 2}])",
        "override_srs": srs,
        "gdalopts": "COMPRESS=DEFLATE,PREDICTOR=3,TILED=YES",
    }


def run(stages, label):
    n = pdal.Pipeline(json.dumps(stages)).execute()
    print(f"  {label}: {n:,} points")


def main():
    ap = argparse.ArgumentParser()
    C.city_arg(ap)
    ap.add_argument("--trees", action="store_true", help="include vegetation (all class-1 returns)")
    args = ap.parse_args()
    include_trees = args.trees or C.INCLUDE_TREES

    city = C.get_city(args.city)
    extent = json.loads(city.extent_json.read_text())
    ext, srs = extent["utm_extent"], extent["srs"]
    reader = {"type": "readers.las", "filename": str(city.points_laz)}
    expr = class_expression(include_trees)
    print(f"{city.slug}: class filter: {expr}")

    for res in C.RESOLUTIONS:
        print(f"{res} m:")
        run([reader, {"type": "filters.expression", "expression": expr},
             gdal_writer(city.dsm_raw(res), res, ext, "max", srs)], f"DSM -> {city.dsm_raw(res).name}")
        city.water_count(res).unlink(missing_ok=True)
        try:
            run([reader, {"type": "filters.expression", "expression": f"Classification == {C.WATER_CLASS}"},
                 gdal_writer(city.water_count(res), res, ext, "count", srs)], f"water -> {city.water_count(res).name}")
        except RuntimeError as exc:  # survey has no class-9 points
            print(f"  no water-class points ({exc}); water level will come from ground")


if __name__ == "__main__":
    main()
