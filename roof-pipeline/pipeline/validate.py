#!/usr/bin/env python3
"""validate.py - repeatability and footprint-sensitivity numbers for job 1 (no ground truth exists).

  python3 validate.py collect [--workers 2]     # measure the validation tiles: both flights x {base, jitter, shrink}
  python3 validate.py report                    # numbers -> JOB1/out/validation/validation.json + printed tables

Variants of the footprint (the LiDAR points are identical):
  base    the footprint as delivered
  jit     every footprint moved 0.5 m in a random direction (same move for both flights)
  shrink  every footprint shrunk by 0.5 m (as if traced at the walls instead of the eaves)
Neighbours' footprints are left unmodified in all variants.
"""
import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import sys, time, json, argparse, zlib, math
HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(1, os.path.join(JOB1, "data"))
VAL = os.path.join(JOB1, "out", "validation")
FLIGHTS = ["GTA2015", "York_2019"]
TILES = {  # tile: (group, place)
    "E6280_N48350": ("old Toronto", "Annex / Seaton Village"),
    "E6340_N48360": ("old Toronto", "Riverdale / Danforth"),
    "E6240_N48340": ("old Toronto", "Roncesvalles / High Park"),
    "E6310_N48400": ("post-war suburb", "Leaside"),
    "E6400_N48450": ("post-war suburb", "Scarborough (Kilgreggan)"),
    "E6170_N48350": ("post-war suburb", "Etobicoke"),
    "E6190_N48440": ("post-war suburb", "north Etobicoke"),
    "E6380_N48550": ("newer subdivision", "Markham (Milliken)"),
    "E6230_N48510": ("newer subdivision", "Vaughan"),
    "E6020_N48360": ("newer subdivision", "Brampton"),
}
VARIANTS = ["base", "jit", "shrink"]


def variant_polys(bids, polys, mask, variant):
    import numpy as np, shapely
    from shapely.affinity import translate
    out = np.array(polys, dtype=object)
    if variant == "base":
        return out
    for i in np.flatnonzero(mask):
        p = polys[i]
        if variant == "jit":
            a = (zlib.crc32(str(bids[i]).encode()) % 3600) / 3600.0 * 2 * math.pi
            out[i] = translate(p, 0.5 * math.cos(a), 0.5 * math.sin(a))
        elif variant == "shrink":
            q = p.buffer(-0.5, join_style="mitre")
            if q.geom_type == "MultiPolygon":
                q = max(q.geoms, key=lambda g: g.area)
            out[i] = q if (not q.is_empty and q.area >= 20) else p
    return out


def collect_one(job):
    tile, flight = job
    import numpy as np
    import measure as M
    from run_tiles import tile_frame
    done = all(os.path.exists(os.path.join(VAL, v, flight, tile + ".parquet")) for v in VARIANTS)
    if done:
        return tile, flight, 0, 0.0
    t0 = time.time()
    bld = tile_frame(tile)
    polys = np.asarray(bld["geometry"], dtype=object); bids = list(bld["bid"]); mm = bld["measure"].values
    tp, _ = M.load_tile_points(tile, flight, strips=None)
    ex, ey = M.tile_origin(tile)
    missing = [M.tile_name(ex + 1000 * dx, ey + 1000 * dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    n = 0
    for v in VARIANTS:
        vp = variant_polys(bids, polys, mm, v)
        rows = M.measure_buildings(tp, tile, flight, bids, vp, bld["n_addr"].values, mm, missing_neighbours=missing, protect_polys=polys)
        df = M.rows_to_frame(rows)
        d = os.path.join(VAL, v, flight); os.makedirs(d, exist_ok=True)
        df.to_parquet(os.path.join(d, tile + ".parquet.tmp"), index=False)
        os.replace(os.path.join(d, tile + ".parquet.tmp"), os.path.join(d, tile + ".parquet"))
        n = len(df)
    return tile, flight, n, time.time() - t0


def collect(workers):
    jobs = [(t, f) for t in TILES for f in FLIGHTS]
    import multiprocessing as mp
    with mp.get_context("spawn").Pool(workers, maxtasksperchild=4) as pool:
        for tile, flight, n, s in pool.imap_unordered(collect_one, jobs, chunksize=1):
            print("%s %s houses=%d s=%.1f" % (tile, flight, n, s), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["collect", "report"])
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    if a.cmd == "collect":
        collect(a.workers)
    else:
        from validate_report import report
        report()
