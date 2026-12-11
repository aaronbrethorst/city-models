"""Step 4 (web): pack a city's cleaned heightfields for the WebGL viewer and
refresh the picker manifest.

Writes viewer/data/<slug>/height_<res>.bin (uint16 LE, row 0 = north,
value * scale_m = meters above the lowest point) + .json, a hillshade
thumbnail viewer/data/<slug>/thumb.png, and viewer/data/cities.json listing
every exported city in cities.json order.

    python export_web.py --city seattle
    python export_web.py --manifest-only
"""

import argparse
import json
import struct
import zlib

import numpy as np

import config as C

OUT = C.ROOT / "viewer" / "data"
THUMB_W = 480


def write_png_gray(path, img):
    """Minimal 8-bit grayscale PNG writer (no extra dependencies)."""
    h, w = img.shape
    raw = b"".join(b"\x00" + img[r].tobytes() for r in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def hillshade_thumb(z, res, path):
    gy, gx = np.gradient(z, res)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = np.radians(315), np.radians(40)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    shade = np.clip(shade, 0, 1)
    f = max(1, int(np.ceil(z.shape[1] / THUMB_W)))
    h, w = (z.shape[0] // f) * f, (z.shape[1] // f) * f
    small = shade[:h, :w].reshape(h // f, f, w // f, f).mean(axis=(1, 3))
    img = (60 + small * 195).astype(np.uint8)  # keep shadows soft, like the model
    write_png_gray(path, img)


def export_city(city):
    out = OUT / city.slug
    out.mkdir(parents=True, exist_ok=True)
    extent = json.loads(city.extent_json.read_text())
    for res in C.RESOLUTIONS:
        z = np.load(city.heightfield_npy(res)).astype(np.float64)
        meta = json.loads(city.heightfield_json(res).read_text())
        zmin = float(z.min())
        rel = z - zmin
        scale = max(0.01, float(rel.max()) / 65535)  # 1 cm steps unless relief > 655 m
        q = np.round(rel / scale).astype("<u2")
        q.tofile(out / f"height_{C.tag(res)}.bin")
        (out / f"height_{C.tag(res)}.json").write_text(json.dumps({
            "width": int(z.shape[1]), "height": int(z.shape[0]), "resolution_m": res,
            "scale_m": scale, "z_min_m": zmin, "relief_m": float(rel.max()),
            "water_level_m": meta["water_level_m"], "origin_utm": meta["origin_utm"],
            "srs": meta["srs"], "bbox_lonlat": list(city.bbox),
        }, indent=2))
        if res == 1.0:
            hillshade_thumb(z, res, out / "thumb.png")
            summary = {"width_m": z.shape[1] * res, "depth_m": z.shape[0] * res,
                       "relief_m": round(float(rel.max()), 1)}
        print(f"{city.slug} {res} m: {z.shape[1]}x{z.shape[0]}, {q.nbytes / 1e6:.1f} MB")

    (out / "city.json").write_text(json.dumps({
        "slug": city.slug, "name": city.name, "area": city.area, "state": city.state,
        "center": list(city.center), "tz": city.tz, "view_from": city.view_from,
        "survey": extent.get("survey", {"ept": city.ept, "project": city.ept}),
        "points": extent.get("points"), **summary,
        "resolutions": [C.tag(r) for r in C.RESOLUTIONS],
    }, indent=2))


def write_manifest():
    cities = [json.loads((OUT / c.slug / "city.json").read_text())
              for c in C.load_cities() if (OUT / c.slug / "city.json").exists()]
    (OUT / "cities.json").write_text(json.dumps(cities, indent=2))
    print(f"manifest: {len(cities)} cities ({', '.join(c['slug'] for c in cities)})")


def main():
    ap = argparse.ArgumentParser()
    C.city_arg(ap)
    ap.add_argument("--manifest-only", action="store_true")
    args = ap.parse_args()
    if not args.manifest_only:
        export_city(C.get_city(args.city))
    write_manifest()


if __name__ == "__main__":
    main()
