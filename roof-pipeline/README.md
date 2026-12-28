# Roof measuring pipeline

Measures every addressed house roof in the Greater Toronto Area from open data and
writes the static files the site's address box reads from `public/roofs`.

- LiDAR: NRCan CanElevation point clouds (public bucket `canelevation-lidar-point-clouds`),
  flights of 2014/2015, 2019 and 2023.
- Buildings and addresses: Overture Maps (public bucket `overturemaps-us-west-2`).

Layout (the scripts expect this folder to be the working root, called JOB1 in the notes):

| folder | what |
|---|---|
| `prep/` | builds `data/buildings.parquet`, `data/addresses.parquet`, `data/tiles_todo.parquet` (see `data/README.md`) |
| `prep/match_v2.py`, `prep/MATCH_V2.md` | version 2 of tying each address to a footprint (street side, one address per house), what it fixes and what no rule can fix; `prep/match_v2_simtest.py` and `prep/match_v2_ruletest.py` are its tests |
| `data/load.py` | loads one tile's buildings, addresses and LiDAR links |
| `pipeline/measure_v8.py` | the measurement (roof edge from the LiDAR points); `measure.py` is the first version |
| `pipeline/run_tiles.py` | resumable batch: `python3 run_tiles.py --measure v8 --workers 4` |
| `pipeline/merge_export.py` | one record per building from all flights, then the public files; `--match-v2` uses the version-2 address table and prices an address only where the tie to a roof is certain enough |
| `refresh_page.py` | rebuilds the export and the data of the try-it page |
| `pipeline/check_address.py` | one house: `python3 check_address.py "8 Baybrook Cres, Toronto"` prints its record and draws the City of Toronto air photo beside the survey's height map, with the flat part marked |
| `pipeline/score.py` | the accuracy check against independently measured roofs: `python3 score.py TRUTH.csv --merged out/merged_v8.parquet` |
| `pipeline/VALIDATION.md`, `pipeline/V8.md` | what was measured about the method, and what is still unknown |
| `CONTRACT.md` | the data format shared by pipeline and site |
| `PRICING.md` | where the price-per-square numbers come from |

Outputs (`out/`, `data/*.parquet`) are not in git. After an export:
`npm run roofs:sync -- roof-pipeline/export_site`

Needs Python with laspy, lazrs, numpy, scipy, shapely, pyarrow, pyproj, pandas.
