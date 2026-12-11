"""Run the whole pipeline (fetch -> dsm -> clean -> osm -> classify -> web) for one
or more cities.

    python pipeline.py seattle chicago        # specific cities
    python pipeline.py --all -j 3             # every city in cities.json, 3 at a time
    python pipeline.py boston --force --trees # refetch; keep vegetation

Each step runs in its own process so a crash in one city (PDAL can abort on a
flaky S3 read) doesn't take the others down. Logs go to data/<slug>/pipeline.log.
"""

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import config as C


def run_city(slug, force, trees):
    city = C.get_city(slug)
    city.dir.mkdir(parents=True, exist_ok=True)
    steps = [
        ["fetch_points.py", "--city", slug] + (["--force"] if force else []),
        ["make_dsm.py", "--city", slug] + (["--trees"] if trees else []),
        ["clean_dsm.py", "--city", slug],
        ["fetch_osm.py", "--city", slug],
        ["classify.py", "--city", slug],
        ["export_web.py", "--city", slug],
    ]
    t0 = time.time()
    with open(city.dir / "pipeline.log", "w") as log:
        for step in steps:
            log.write(f"$ {' '.join(step)}\n")
            log.flush()
            for attempt in (1, 2):  # one retry for transient S3/PDAL failures
                r = subprocess.run([sys.executable, *step], cwd=C.ROOT, stdout=log, stderr=subprocess.STDOUT)
                if r.returncode == 0:
                    break
                log.write(f"[exit {r.returncode}, attempt {attempt}]\n")
                log.flush()
            else:
                return slug, False, f"{step[0]} failed (see {city.dir / 'pipeline.log'})"
    return slug, True, f"{time.time() - t0:.0f}s"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cities", nargs="*", help="city slugs (default: seattle)")
    ap.add_argument("--all", action="store_true", help="every city in cities.json")
    ap.add_argument("-j", "--jobs", type=int, default=1)
    ap.add_argument("--force", action="store_true", help="refetch points")
    ap.add_argument("--trees", action="store_true", help="keep vegetation")
    args = ap.parse_args()

    slugs = [c.slug for c in C.load_cities()] if args.all else (args.cities or ["seattle"])
    for s in slugs:
        C.get_city(s)  # fail fast on typos
    print(f"running {len(slugs)} cities with {args.jobs} job(s): {', '.join(slugs)}")

    failed = []
    with ThreadPoolExecutor(args.jobs) as ex:
        for slug, ok, msg in ex.map(lambda s: run_city(s, args.force, args.trees), slugs):
            print(f"  {'ok  ' if ok else 'FAIL'} {slug}: {msg}", flush=True)
            if not ok:
                failed.append(slug)
    subprocess.run([sys.executable, "export_web.py", "--manifest-only"], cwd=C.ROOT, check=False)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
