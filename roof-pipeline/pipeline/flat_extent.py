#!/usr/bin/env python3
"""flat_extent.py - how far does an all-flat roof really reach?

The measurement cuts a flat roof at the open-map outline, and that outline can cover only part of the building (air-photo
check, pipeline/VALIDATION.md). For every priced all-flat building this grows the roof from its outline over the survey
points: cells at the roof's own height (within 0.5 m), connected to it, at most 10 m past the outline and never inside
another building's outline. Writes out/flat_extent/<flight>/<tile>.parquet: bid, area_in (roof inside the outline),
area_grown, hit_limit (the roof runs on past 10 m), touch_m (metres of edge shared with a neighbour's roof at the same
height: an attached row, where the end of this building cannot be seen), h (roof height), dx, dy (slide of the outline).

  python3 flat_extent.py --workers 3 [--min 1]          # all tiles, most flat roofs first; resumable
  python3 flat_extent.py --bid BID                      # one building, prints the row"""
import os, sys, argparse, time, warnings
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"): os.environ.setdefault(_v, "1")
import numpy as np, pandas as pd, shapely
from scipy import ndimage
HERE = os.path.dirname(os.path.abspath(__file__)); JOB1 = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(1, os.path.join(JOB1, "data"))
OUT = os.path.join(JOB1, "out", "flat_extent"); CELL = 0.25; GROW = 10.0

def todo(merged):
    m = pd.read_parquet(merged, columns=["bid", "tile", "conf", "flight", "flat_class", "n_addr"])
    f = m[(m.flat_class == "flat") & (m.conf >= 1) & (m.n_addr >= 1)].copy()
    f["last"] = f.flight.str.split("+").str[-1]
    return f

def one_building(tp, g, others):
    x0, y0, x1, y1 = g.bounds; pad = GROW + 4; x0 -= pad; y0 -= pad; x1 += pad; y1 += pad; c = tp.CELL; sl = []
    for iy in range(max(0, int((y0 - tp.oy) // c)), min(tp.ny - 1, int((y1 - tp.oy) // c)) + 1):
        a = iy * tp.nx + max(0, int((x0 - tp.ox) // c)); e = iy * tp.nx + min(tp.nx - 1, int((x1 - tp.ox) // c)); sl.append(np.arange(tp.start[a], tp.start[e + 1]))
    idx = np.concatenate(sl) if sl else np.zeros(0, np.int64)
    x = np.asarray(tp.x[idx]); y = np.asarray(tp.y[idx]); z = np.asarray(tp.z[idx]); gr = np.asarray(tp.ground[idx])
    k = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1); x, y, z, gr = x[k], y[k], z[k], gr[k]
    if len(x) < 200 or not gr.any(): return None
    h = z - np.median(z[gr]); nx = int((x1 - x0) / CELL) + 1; ny = int((y1 - y0) / CELL) + 1
    H = np.full((ny, nx), np.nan); o = np.argsort(h)
    H[((y[o] - y0) / CELL).astype(int).clip(0, ny - 1), ((x[o] - x0) / CELL).astype(int).clip(0, nx - 1)] = h[o]
    hole = np.isnan(H); fill = ndimage.grey_dilation(np.nan_to_num(H, nan=-99), size=3); H[hole] = fill[hole]; H[H < -50] = 0
    sm = ndimage.median_filter(H, size=3)
    XX, YY = np.meshgrid(x0 + (np.arange(nx) + .5) * CELL, y0 + (np.arange(ny) + .5) * CELL)
    inside = shapely.contains_xy(g, XX, YY); near = shapely.contains_xy(g.buffer(3), XX, YY); blob = (sm > 1.8) & near; best = (0, 0, 0)
    for dy in range(-12, 13, 2):
        for dx in range(-12, 13, 2):
            sh = ndimage.shift(blob.astype(np.uint8), (dy, dx), order=0) > 0; iou = (sh & inside).sum() / max(1, (sh | inside).sum())
            if iou > best[0]: best = (iou, dx, dy)
    sx, sy = -best[1] * CELL, -best[2] * CELL                   # move the outline onto the roof
    ins = shapely.contains_xy(g, XX - sx, YY - sy); core = ins & (sm > 1.8)
    if core.sum() < 40: return None
    hr = float(np.median(sm[core])); level = np.abs(sm - hr) <= 0.5
    oth = np.zeros_like(ins)
    for q in others: oth |= shapely.contains_xy(q, XX - sx, YY - sy)
    oth &= ~ins
    allow = shapely.contains_xy(g.buffer(GROW), XX - sx, YY - sy) & ~oth
    lab, n = ndimage.label(level & allow); ids = np.unique(lab[core & level]); ids = ids[ids > 0]
    if not len(ids): return None
    reg = np.isin(lab, ids)
    reg = ndimage.binary_opening(reg, iterations=2) | (reg & ins)      # a 1 m neck (a fence line, a wire) does not carry the roof across
    lab, n = ndimage.label(reg); ids = np.unique(lab[core & reg]); reg = np.isin(lab, ids[ids > 0])
    edge = shapely.contains_xy(g.buffer(GROW), XX - sx, YY - sy) & ~shapely.contains_xy(g.buffer(GROW - 0.6), XX - sx, YY - sy)
    touch = ndimage.binary_dilation(reg, iterations=2) & oth & level
    return dict(area_in=round(float((core & level).sum()) * CELL * CELL, 1), area_grown=round(float(reg.sum()) * CELL * CELL, 1),
                hit_limit=bool((reg & edge).sum() * CELL > 1.0), touch_m=round(float(touch.sum()) * CELL / 2, 1), h=round(hr, 2), dx=sx, dy=sy)

def run(job):
    tile, flight, bids = job; dst = os.path.join(OUT, flight, tile + ".parquet")
    if os.path.exists(dst): return tile, flight, "skip", 0
    try:
        import measure_v8 as M, run_tiles
        warnings.simplefilter("ignore")
        bld = run_tiles.tile_frame(tile); tp = M.load_tile_points(tile, flight, strips=None)[0]
        geoms = bld.geometry.values; tree = shapely.STRtree(geoms); pos = {b: i for i, b in enumerate(bld.bid.values)}; rows = []
        for b in bids:
            if b not in pos: continue
            g = geoms[pos[b]]; nb = [geoms[i] for i in tree.query(g.buffer(GROW + 3)) if i != pos[b]]
            try: r = one_building(tp, g, nb)
            except Exception: r = None
            if r: r["bid"] = b; rows.append(r)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        pd.DataFrame(rows, columns=["bid", "area_in", "area_grown", "hit_limit", "touch_m", "h", "dx", "dy"]).to_parquet(dst + ".tmp%d" % os.getpid())
        os.replace(dst + ".tmp%d" % os.getpid(), dst); return tile, flight, "ok", len(rows)
    except BaseException as e:
        if isinstance(e, KeyboardInterrupt): raise
        return tile, flight, "fail %s: %s" % (type(e).__name__, str(e)[:120]), 0

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--workers", type=int, default=3); ap.add_argument("--min", type=int, default=1)
    ap.add_argument("--bid"); ap.add_argument("--merged", default=os.path.join(JOB1, "out", "merged_v8.parquet")); a = ap.parse_args()
    f = todo(a.merged)
    if a.bid:
        r = f[f.bid == a.bid].iloc[0]; OUT = OUT + "_one"; print(run((r.tile, r["last"], [a.bid])))
        print(pd.read_parquet(os.path.join(OUT, r["last"], r.tile + ".parquet")).to_string()); os.remove(os.path.join(OUT, r["last"], r.tile + ".parquet")); sys.exit()
    jobs = [(t, fl, list(gp.bid)) for (t, fl), gp in f.groupby(["tile", "last"]) if len(gp) >= a.min]; jobs.sort(key=lambda j: -len(j[2]))
    print(len(jobs), "tile jobs,", sum(len(j[2]) for j in jobs), "buildings", flush=True)
    import multiprocessing as mp
    with mp.get_context("spawn").Pool(a.workers, maxtasksperchild=4) as pool:
        for i, r in enumerate(pool.imap_unordered(run, jobs)):
            print(time.strftime("%H:%M:%S"), i + 1, *r, flush=True)
