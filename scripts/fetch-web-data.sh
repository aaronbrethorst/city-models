#!/usr/bin/env bash
# Download the packaged viewer data (a GitHub Release asset) and unpack it into
# viewer/, producing the complete static site in viewer/. Used as the build
# step on both GitHub Pages (.github/workflows/pages.yml) and Render (render.yaml).
#
#   DATA_RELEASE=data-v2 ./scripts/fetch-web-data.sh
#   DATA_URL=https://example.com/viewer-data.zip ./scripts/fetch-web-data.sh
set -euo pipefail

REPO="${DATA_REPO:-aaronbrethorst/city-models}"
TAG="${DATA_RELEASE:-data-v2}"
URL="${DATA_URL:-https://github.com/${REPO}/releases/download/${TAG}/viewer-data.zip}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Fetching viewer data: $URL"
curl -fsSL --retry 3 -o "$TMP/viewer-data.zip" "$URL"
rm -rf "$ROOT/viewer/data"
# python3's zipfile is on every CI/build image; unzip isn't guaranteed.
python3 -m zipfile -e "$TMP/viewer-data.zip" "$ROOT/viewer/"
test -f "$ROOT/viewer/data/cities.json"
echo "Unpacked $(python3 -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "$ROOT/viewer/data/cities.json") cities into viewer/data"
