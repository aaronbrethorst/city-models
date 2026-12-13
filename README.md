# Lidar cities

"Lidar city" models of US downtowns, built from USGS 3D Elevation Program
(3DEP) point clouds. Buildings, terrain, piers and elevated roads form one
surface on a solid base slab. You can view them in a WebGL viewer with a city
picker, or open them as Blender scenes.

## Run it

Requires [mise](https://mise.jdx.dev), Homebrew (for native PDAL), and Blender
at `/Applications/Blender.app`.

```sh
mise install          # Python 3.13 + uv
mise run setup        # brew install pdal; uv sync (builds python-pdal against it)
mise run cities       # every city in cities.json, 3 at a time (a few minutes)
mise run viewer       # picker + viewer at http://localhost:8765
```

One or more cities:

```sh
mise run city chicago boston            # fetch -> dsm -> clean -> osm -> classify -> web
mise run city boston --force --trees    # refetch; keep vegetation
mise run blender --city chicago --res 0.5 --render out/chicago.png
```

| Step | Script | Output in `data/<slug>/` (or `viewer/data/<slug>/`, `out/`) |
|---|---|---|
| fetch | `fetch_points.py` | `points.laz`: the bbox, without noise, in the local UTM zone. Cached (see below) |
| dsm | `make_dsm.py` | `dsm_0p5m_raw.tif`, `dsm_1m_raw.tif`; `water_count_*`, `bridge_count_*`, `ground_*`, `veg_count_*`, `cover_count_*.tif` (`--aux-only` rebuilds just these) |
| clean | `clean_dsm.py` | `dsm_0p5m.tif`, `dsm_1m.tif`, `heightfield_*.npy/.json`, `water_mask_*.npy` |
| osm | `fetch_osm.py` | `osm_roads.json`, `osm_water.json`, `osm_green.json`: OpenStreetMap roads, water and green areas for the bbox from Overpass. Cached |
| classify | `classify.py` | `classes_*.npy`: per-cell surface class (ground, water, road, bridge deck, tree, park) |
| web | `export_web.py` | `viewer/data/<slug>/height_*.bin`, `classes_*.bin`, `thumb.png`, `plate.png`, `city.json`, plus `viewer/data/cities.json` |
| blender | `build_city.py` | `out/<slug>_lidar_city_1m.blend` |

`pipeline.py` runs fetch → dsm → clean → osm → classify → web, each step in its own process with
one retry, and writes a log to `data/<slug>/pipeline.log`.

## Cities

The cities are defined in `cities.json`:

| City | Area | EPT dataset |
|---|---|---|
| Seattle | Pioneer Square to Belltown | `WA_KingCo_1_2021` |
| New York | Lower Manhattan | `NY_NewYorkCity` |
| Chicago | The Loop | `USGS_LPC_IL_4County_Cook_2017_LAS_2019` |
| San Francisco | Financial District & SoMa | `CA_SanFrancisco_1_B23` (thinned, see below) |
| Los Angeles | Downtown LA | `CA_LosAngeles_1_B23` |
| Boston | Downtown & the Waterfront | `MA_CentralEastern_1_2021` |
| Portland | Downtown & the Willamette | `OR_OLCMetro_2019` |
| Las Vegas | The Strip | `NV_ClarkCo_2_B22` |
| Nashville | Downtown & the Cumberland | `TN_DavidsonCo_1_2022` |
| New Orleans | CBD | `LA_2021GNO_1_C22` |
| Pittsburgh | The Golden Triangle | `PA_WesternPA_2_2019` |
| Charlotte | Uptown | `USGS_LPC_NC_Phase4_Mecklenburg_2016_LAS_2019` |

**Adding a city** means adding an entry with these fields:
- `slug`, `name`, `area`, `state`
- `bbox`: `[min_lon, min_lat, max_lon, max_lat]`; about 1.5–2 km on a side works well
- `ept`: the dataset folder in the
  [usgs-lidar-public](https://s3-us-west-2.amazonaws.com/usgs-lidar-public/) bucket
- `tz`: the IANA time zone, used for the real-sun mode
- `view_from`: the compass direction the hero camera looks from
- `ept_resolution` (optional): caps density for very dense surveys

Then run `mise run city <slug>`.

To find a dataset, check that its `ept.json` `boundsConforming` (in EPSG:3857)
covers the bbox. Surveys checked and rejected: Miami (`FL_Southeast_B2` has a
gap over downtown) and St. Louis (2017, about 2 pts/m²).

**Changing a bbox:** edit it in `cities.json` and rerun `mise run city <slug>`.
The fetch cache records the bbox, dataset and resolution it was built from, and
refetches automatically when any of them changes. `--force` refetches regardless.

## Data notes

- **Source:** USGS 3DEP lidar, public domain. The points come from the Entwine
  Point Tile (EPT) copies in the `usgs-lidar-public` bucket on AWS, stored in
  EPSG:3857. The pipeline reprojects each city to its own UTM zone, in meters.
  The official USGS project name (for example, `WA_KingCounty_2021_B21` for
  Seattle's `WA_KingCo_1_2021`) is read from each dataset's `ept-sources` list
  and shown in the viewer.
- **Classes:** the pipeline keeps 1 (unclassified), 2 (ground), 6 (building),
  9 (water), 17 (bridge deck) and 20 (ignored ground). It drops noise (7, 18),
  points flagged Withheld, and, by default, vegetation (3/4/5). Many surveys
  (Seattle, NYC, SF, LA, Portland, Las Vegas, ...) have no building class:
  buildings and trees are both class 1.
- **Trees:** in class 1, only *last returns* are kept by default. Roofs usually
  return a single pulse, while canopy pulses usually continue to the ground, so
  most trees disappear. Dense canopy leaves some texture. `--trees` keeps every
  return, plus classes 3/4/5.
- **Density:** San Francisco's survey is about 150 pts/m². Its entry sets
  `ept_resolution: 0.75`, so the EPT reader stops at a shallower octree depth.
  That gives about 34 pts/m², similar to Chicago and Portland and plenty for a
  0.5 m grid. The full survey would be about 470 M points and a 2.3 GB LAZ.
- **Gridding:** PDAL `writers.gdal` with `output_type=max` and `binmode=true`,
  so each cell uses only its own points. The default radius mode would make
  every building about half a cell wider.
- **Water:** the level is the 25th percentile of cells containing class‑9
  points. If the survey has none, it's the low end of the terrain instead. Large
  empty areas that touch the edge or sit at water level, plus class‑9 cells at
  that level, are flattened to that constant.
- **Holes and outliers:** cells more than 10 m below the 0.5th percentile are
  dropped first. Small holes are then filled with GDAL's inverse-distance
  `fillnodata`, reaching up to 6 m. Anything larger falls back to the nearest
  valid cell.
- **Despeckle:** a cell is replaced by its 3×3 median only if at least 7 of its
  8 neighbors differ from it by more than 1 m. This removes 1–2 px spikes and
  pits, and leaves building edges and corners unrounded.
- **Surface classes:** `classify.py` tints the model, with one class per cell:
  - Water is the lidar water mask that `clean_dsm.py` flattens.
  - Roads are OpenStreetMap `highway=*` lines. Each is widened to its `width`
    tag, or to its lane count × 3.4 m, or to a default for its road type
    (`ROAD_WIDTH_M` in `config.py`).
  - A road cell is only painted where the surface is within 2.5 m of bare
    ground (the mean of the class‑2 points, interpolated under buildings). So
    roofs over a street, overpass decks, and the street under an overpass stay
    untinted.
  - Tunnels, covered ways, parking aisles and pedestrian areas are skipped.
  - Bridge decks are cells with lidar class‑17 points, plus OSM ways tagged
    `bridge=*`.
  - OSM roads are usually within 1–3 m of the lidar, so their edges are a
    little soft.
  - Trees are canopy that the last-return filter leaves in the model (e.g.
    Battery Park in NYC). A cell is a tree when at least 25% of its class‑1 and
    vegetation returns come from multi-return pulses (roofs give one return),
    and it stands 2–30 m above bare ground. The share is taken on the 1 m grid
    (finer cells hold too few returns) and opened with a 5 m disk, which
    drops the thin multi-return rims along roof edges (and the smallest
    street trees).
  - Parks are OSM green areas (`GREEN_TAGS` in `config.py`: parks, gardens,
    grass, woods, ...) on cells within 1.5 m of bare ground.

## Blender scene

- The heightfield is a real mesh with one vertex per DSM cell, no displacement
  modifier. 1 unit = 1 m, the model is centered on the origin, +Y is north, and
  the lowest point is at z = 0.
- The base slab has side walls and a bottom face, so the block is closed and
  watertight and can be exported to STL if needed.
- Seattle at 1 m is 2.9 M vertices and a 75 MB `.blend`; at 0.5 m it's
  11.6 M vertices and 313 MB. Both build in a few seconds.
- Material: matte off-white Principled. `MATERIAL_COLOR` holds linear RGB.
  When `classes_*.npy` exists, the top surface gets a `surface` color
  attribute (water, road, bridge, tree and park tints; white elsewhere), which the material
  multiplies into the base color. `--no-tint` builds the plain model, and the
  tints are in `SURFACE_TINTS`.
- Lighting: a sun at 32°, set 75° clockwise of the hero camera's direction,
  plus a soft gray world.
- Cameras: a hero camera looking from the city's `view_from` direction, and
  `CameraTop`, a straight-down orthographic view.
- Rendering: Cycles on the GPU (Metal) with denoising.
- Object custom properties record the source survey, the NW UTM origin, the z
  offset that was subtracted, and the exaggeration.

## WebGL viewer

`mise run viewer` serves `viewer/`, a static Three.js page (r187, loaded from
jsDelivr, no build step).

- **Picker:** the page opens on an alphabetical list of every exported city
  beside a large hillshade of the selected one, with its area, size, relief and
  survey. Hovering, focusing or tapping a name previews that city; *Open* on a
  row, or *Open model* under the preview, loads its packed heightfield (16-bit,
  centimeter steps, about 6 MB at 1 m) and rebuilds the same carved block as
  Blender. *All cities*, top left, returns to the picker; so do the browser's
  back button and Esc.
- **Links:** `?city=<slug>` opens a city directly. Add `&res=0.5` for the
  0.5 m grid, which has 4× the triangles and needs a strong GPU.
- **Navigation:** drag to orbit, scroll to zoom, right-drag to pan. Buttons
  for the hero, top-down and low-angle views.
- **Sun:** set azimuth and elevation by hand (each city starts with the sun
  75° clockwise of its camera direction), or tick *Real \<city\> sun* and pick
  a date and local time. The solar position uses the city's center and its
  time zone, including daylight saving time.
- **Controls:** a compact panel, top right, with collapsible sections. Below
  640 px wide it becomes a bottom sheet with one tab per section and
  touch-sized controls, and the model fills the space above it.
- **Look:** switches between the flat-tint model and the night, cartographic
  and realistic-ish material looks.
- **Model:** color picker, roughness, and vertical scale from 0.5× to 4×.
- **Surfaces:** water, roads, bridge decks, trees and parks are tinted, with a
  toggle and a color for each. The grid is `classes_<res>.bin`, 1 byte per cell. Without
  it, a city simply loads untinted.
- **Screenshot:** *Save screenshot* downloads a PNG.
- **Performance:** shadows (an 8192² map where the GPU allows it) re-render
  only when the sun or the exaggeration changes, and frames render only while
  the camera moves.

## Deploying the viewer

`viewer/` plus a `data/` folder is the whole site. It's static, uses relative
paths, and routes with `?city=` query strings, so it needs no SPA rewrite rules
and works at a domain root or under a subpath such as GitHub Pages'
`/city-models/`.

The city data is not in git. It ships as a release asset, and each host
downloads it at build time:

1. Build the cities (`mise run cities`), then package the 1 m grids:
   `mise run package` writes `dist/viewer-data.zip` (about 50 MB for 12
   cities). `python package_web.py --res 1 0.5` also includes the 0.5 m grids;
   without them, `&res=0.5` falls back to 1 m.
2. Publish the zip: `gh release create data-v4 dist/viewer-data.zip`. For a new
   data version, use a new tag (for example `data-v5`) and point the hosts at
   it. `data-v1` has no surface classes; `data-v2` adds them; `data-v3` adds
   trees and parks; `data-v4` adds `plate.png`, the picker's large preview
   (without it the picker falls back to `thumb.png`).
3. Deploy. Both hosts run `scripts/fetch-web-data.sh`, which downloads the zip
   for `DATA_RELEASE` (default `data-v4`) and unpacks it into `viewer/`:
   - **GitHub Pages:** `.github/workflows/pages.yml` runs on pushes to `main`
     that touch `viewer/`, or on demand, where you can enter a different tag.
     It needs Settings → Pages → Source set to "GitHub Actions".
   - **Render static site:** `render.yaml` is a Blueprint with build command
     `./scripts/fetch-web-data.sh` and publish directory `./viewer`. It also
     sets a one-day cache header on `/data/*`. Change `DATA_RELEASE` in its
     env vars to switch data versions.

`mise run site` repeats a host's build locally: it fetches the published
release into `viewer/data` and serves it.

## Credits

- Lidar: USGS 3D Elevation Program, public domain.
- Roads: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright),
  available under the Open Database License (ODbL). The viewer shows this
  credit whenever road tints are on. Include it with any render or image that
  shows tinted roads.
