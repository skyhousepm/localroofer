"""Fast per-tile access to JOB1/data/*.parquet.  Coordinates are NAD83(CSRS) UTM 17N (EPSG:2958), metres.

    import sys; sys.path.insert(0, "roof-pipeline/data")
    from load import buildings_for_tile, addresses_for_tile, tile_urls, todo
    for bid, poly, n_addr in buildings_for_tile("E6310_N48400"): ...

Both files are sorted by `tile` with small row groups, so one tile = 1-2 row groups (about 10-30 ms warm).
A building belongs to the tile that holds its centroid; `edge` (in buildings_table) is True when its outline
crosses the tile border, i.e. you need points from the neighbouring tile too.
"""
import os, functools
import pyarrow as pa, pyarrow.parquet as pq, pyarrow.compute as pc

DATA = os.path.dirname(os.path.abspath(__file__))

@functools.lru_cache(maxsize=None)
def _index(name):
    """(ParquetFile, [(min_tile, max_tile)] per row group) - rebuilt automatically when the file is replaced."""
    path = os.path.join(DATA, name)
    f = pq.ParquetFile(path)
    ci = f.schema_arrow.get_field_index("tile")
    md = f.metadata
    rng = [(md.row_group(i).column(ci).statistics.min, md.row_group(i).column(ci).statistics.max) for i in range(md.num_row_groups)]
    return f, rng, os.stat(path).st_mtime_ns

def _read(name, tile, columns=None):
    f, rng, mt = _index(name)
    if os.stat(os.path.join(DATA, name)).st_mtime_ns != mt:      # file was atomically replaced
        _index.cache_clear(); f, rng, mt = _index(name)
    groups = [i for i, (lo, hi) in enumerate(rng) if lo <= tile <= hi]
    if not groups:
        return f.schema_arrow.empty_table() if columns is None else f.schema_arrow.empty_table().select(columns)
    cols = None if columns is None else list(dict.fromkeys(list(columns) + ["tile"]))
    t = f.read_row_groups(groups, columns=cols)
    t = t.filter(pc.equal(t["tile"], tile))
    return t if columns is None else t.select(columns)

def buildings_table(tile, columns=None):
    """pyarrow Table of every building whose centroid is in `tile` (all columns unless `columns` given)."""
    return _read("buildings.parquet", tile, columns)

def addresses_table(tile, columns=None):
    return _read("addresses.parquet", tile, columns)

def buildings_for_tile(tile):
    """-> list of (bid, shapely Polygon in EPSG:2958, n_addr).  n_addr = distinct civic addresses (number+street) on the footprint."""
    import shapely
    t = buildings_table(tile, ["bid", "wkb", "n_addr"])
    polys = shapely.from_wkb(t["wkb"].to_numpy(zero_copy_only=False))
    return list(zip(t["bid"].to_pylist(), polys, t["n_addr"].to_pylist()))

def addresses_for_tile(tile):
    """-> list of dicts: number, street, street_disp, unit, postcode, city, community, x, y, tile, bid, bid_dist, key ..."""
    return addresses_table(tile).to_pylist()

def addresses_for_bids(tile, bids=None):
    """-> {bid: [address dict, ...]} for the tile's matched addresses (address point and building can sit in
    different tiles; this looks in the building's tile and its 8 neighbours)."""
    e, n = int(tile[1:5]), int(tile[7:12]); out = {}
    want = None if bids is None else set(bids)
    have = set(buildings_table(tile, ["bid"])["bid"].to_pylist()) if want is None else want
    for de in (-10, 0, 10):
        for dn in (-10, 0, 10):
            for r in addresses_table(f"E{e+de:04d}_N{n+dn:05d}").to_pylist():
                if r["bid"] in have: out.setdefault(r["bid"], []).append(r)
    return out

@functools.lru_cache(maxsize=1)
def _tiles():
    return pq.read_table(os.path.join(DATA, "tiles.parquet")).to_pylist()

def tile_urls(tile, extra=False):
    """-> list of dicts (project, url, size_bytes, flight_date, core) for the LiDAR flights covering the tile, oldest first.
    Default: only the five core projects (GTA2014, GTA2015, PEEL, York_2019, HALTON).  extra=True adds the other
    projects found on the bucket (GTA_2023 = TRCA 2023 flight over almost the whole extent, BRAMPTON, MILTON,
    Lake_Simcoe_2019, Hamilton_Niagara_2021_2, Whitby)."""
    return sorted([r for r in _tiles() if r["tile"] == tile and (extra or r["core"])], key=lambda r: r["flight_date"])

def todo(extra=False):
    """-> list of dicts from tiles_todo.parquet, in processing order (City of Toronto centre outward, then the rest).
    extra=True returns tiles_todo_extra.parquet instead: tiles that no core project covers but an extra project does."""
    return pq.read_table(os.path.join(DATA, "tiles_todo_extra.parquet" if extra else "tiles_todo.parquet")).to_pylist()

if __name__ == "__main__":
    import sys, time
    tile = sys.argv[1] if len(sys.argv) > 1 else "E6310_N48400"
    t = time.time(); b = buildings_for_tile(tile); t1 = time.time() - t
    t = time.time(); b = buildings_for_tile(tile); t2 = time.time() - t
    t = time.time(); a = addresses_for_tile(tile); t3 = time.time() - t
    print(f"{tile}: {len(b)} buildings (cold {t1*1000:.0f} ms, warm {t2*1000:.0f} ms), {len(a)} addresses ({t3*1000:.0f} ms)")
    print(b[0]); print(a[0]); print([(r["project"], r["flight_date"]) for r in tile_urls(tile, extra=True)]); print(todo()[0])
