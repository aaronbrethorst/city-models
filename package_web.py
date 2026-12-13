"""Package viewer/data into a zip for distribution (a GitHub Release asset).

The zip unpacks into viewer/ (it contains data/...), which together with
viewer/index.html + main.js is the whole static site, so the same zip serves
GitHub Pages and Render static sites. See scripts/fetch-web-data.sh.

    python package_web.py                 # 1 m grids only (~85 MB for 12 cities)
    python package_web.py --res 1 0.5     # also ship the 0.5 m grids (~4x bigger)
"""

import argparse
import json
import zipfile
from pathlib import Path

import config as C

SRC = C.ROOT / "viewer" / "data"
DIST = C.ROOT / "dist"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--res", type=float, nargs="+", default=[1.0])
    ap.add_argument("--out", default=str(DIST / "viewer-data.zip"))
    args = ap.parse_args()
    tags = [C.tag(r) for r in args.res]

    manifest = json.loads((SRC / "cities.json").read_text())
    DIST.mkdir(exist_ok=True)
    total = 0
    with zipfile.ZipFile(args.out, "w") as z:
        for i, city in enumerate(manifest):
            slug = city["slug"]
            city = {**city, "resolutions": [t for t in city["resolutions"] if t in tags]}
            z.writestr(f"data/{slug}/city.json", json.dumps(city, indent=2))
            for img in ("thumb.png", "plate.png"):
                z.write(SRC / slug / img, f"data/{slug}/{img}", zipfile.ZIP_STORED)
            for t in city["resolutions"]:
                z.write(SRC / slug / f"height_{t}.json", f"data/{slug}/height_{t}.json", zipfile.ZIP_DEFLATED)
                z.write(SRC / slug / f"height_{t}.bin", f"data/{slug}/height_{t}.bin", zipfile.ZIP_DEFLATED, 9)
                if city.get("surfaces"):
                    z.write(SRC / slug / f"classes_{t}.bin", f"data/{slug}/classes_{t}.bin", zipfile.ZIP_DEFLATED, 9)
            manifest[i] = city
        z.writestr("data/cities.json", json.dumps(manifest, indent=2))
        total = sum(info.file_size for info in z.infolist())
    size = Path(args.out).stat().st_size
    print(f"{args.out}: {len(manifest)} cities, {'+'.join(tags)}, "
          f"{total / 1e6:.0f} MB unpacked, {size / 1e6:.0f} MB zipped")


if __name__ == "__main__":
    main()
