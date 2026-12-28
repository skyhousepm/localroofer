#!/usr/bin/env python3
"""run_tiles.py - resumable batch runner for job 1.

  python3 run_tiles.py                              # every tile in JOB1/data/tiles_todo.parquet order, all its flights, 1 worker
  python3 run_tiles.py --workers 2 --limit 200      # first 200 (tile, flight) jobs not yet done
  python3 run_tiles.py --tiles E6310_N48400,E6400_N48450 --flights GTA2015,York_2019
  python3 run_tiles.py --toronto                    # only tiles flagged toronto in tiles_todo
  python3 run_tiles.py --measure v8 --toronto --flights York_2019,GTA_2023     # version 8 -> JOB1/out/tiles_v8
  python3 run_tiles.py --measure v8 --outdir /some/dir --tiles E6310_N48400 --flights GTA_2023

For each (tile, flight): download the tile, measure every building with n_addr >= 1 and
40 <= area <= 600 m2, write JOB1/out/tiles/<flight>/<tile>.parquet atomically, delete the temp
download, append one line to JOB1/out/run.log. A failing tile is recorded in JOB1/out/failed.txt
and the batch carries on. Tiles that already have an output file are skipped (use --force to redo).
Several invocations can run side by side: a lock file per job stops double work.

--measure v7 (default) is measure.py and writes where it always did.  --measure v8 is measure_v8.py
(roof extent from the LiDAR points); it writes to JOB1/out/tiles_v8 unless --outdir says otherwise,
with its own run.log and failed.txt in that directory, so version-7 output is never touched.
Flights outside tiles_todo's list (GTA_2023) run when named with --flights.
"""
import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")          # one core per worker
import sys, time, argparse, traceback, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
OUT = os.path.join(JOB1, "out")
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(JOB1, "data"))


def out_path(tile, flight, outdir=None):
    return os.path.join(outdir or os.path.join(OUT, "tiles"), flight, tile + ".parquet")


def tile_frame(tile, min_area=40.0, max_area=600.0):
    """Buildings of the tile (measured if they have an address and a house-sized footprint) plus
    buildings of the 8 neighbouring tiles within 30 m of the border (only to protect their roofs)."""
    import numpy as np, pandas as pd, shapely
    import load
    from measure import tile_origin, tile_name
    t = load.buildings_table(tile, ["bid", "wkb", "n_addr"]).to_pandas()
    g = shapely.from_wkb(t["wkb"].values)
    area = shapely.area(g)
    ok = ~shapely.is_empty(g) & np.isin(shapely.get_type_id(g), [3, 6])
    bad = ok & ~shapely.is_valid(g)
    if bad.any():
        g = g.copy(); g[bad] = shapely.make_valid(g[bad]); ok &= np.isin(shapely.get_type_id(g), [3, 6])
    df = pd.DataFrame(dict(bid=t["bid"].values, geometry=g, n_addr=t["n_addr"].fillna(0).astype(int).values))
    df["measure"] = ok & (df["n_addr"].values >= 1) & (area >= min_area) & (area <= max_area)
    df = df[ok].reset_index(drop=True)
    ex, ey = tile_origin(tile)
    extra = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            nt = tile_name(ex + 1000 * dx, ey + 1000 * dy)
            n = load.buildings_table(nt, ["bid", "wkb", "x", "y"]).to_pandas()
            if not len(n):
                continue
            near = (n["x"] > ex - 60) & (n["x"] < ex + 1060) & (n["y"] > ey - 60) & (n["y"] < ey + 1060)
            n = n[near]
            if not len(n):
                continue
            gg = shapely.from_wkb(n["wkb"].values)
            b = shapely.bounds(gg)
            k = (b[:, 2] > ex - 30) & (b[:, 0] < ex + 1030) & (b[:, 3] > ey - 30) & (b[:, 1] < ey + 1030) & shapely.is_valid(gg)
            if k.any():
                extra.append(pd.DataFrame(dict(bid=n["bid"].values[k], geometry=gg[k], n_addr=0, measure=False)))
    if extra:
        df = pd.concat([df] + extra, ignore_index=True)
    return df


def process_one(job):
    # job = (tile, flight, outdir, neighbours[, measure version[, force]]); the short form is version 7
    tile, flight, outdir, neighbours = job[:4]
    which = job[4] if len(job) > 4 else "v7"
    force = bool(job[5]) if len(job) > 5 else False
    t0 = time.time()
    dst = out_path(tile, flight, outdir)
    lock = dst + ".lock"
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst) and not force:
            return dict(tile=tile, flight=flight, status="skip")
        try:
            if os.path.exists(lock) and time.time() - os.path.getmtime(lock) > 1800:
                os.remove(lock)                      # stale lock from a killed run
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode()); os.close(fd)
        except FileExistsError:
            return dict(tile=tile, flight=flight, status="locked")
        try:
            if which == "v8":
                import measure_v8 as M
            else:
                import measure as M
            bld = tile_frame(tile)
            timing = {}
            if int(bld["measure"].sum()) == 0:
                df = M.rows_to_frame([])
            else:
                df = M.measure_tile(tile, flight, bld, neighbours=neighbours, timing=timing)
            tmp = dst + ".tmp%d" % os.getpid()
            df.to_parquet(tmp, index=False)
            os.replace(tmp, dst)
            return dict(tile=tile, flight=flight, status="ok", houses=len(df), s=round(time.time() - t0, 1),
                        conf1=int((df["conf"] >= 1).sum()) if len(df) else 0,
                        ms=round(float(df["ms"].median()), 1) if len(df) else 0.0, **timing)
        finally:
            try:
                os.remove(lock)
            except OSError:
                pass
    except BaseException as e:      # never let one tile kill the batch
        if isinstance(e, KeyboardInterrupt):
            raise
        return dict(tile=tile, flight=flight, status="fail", s=round(time.time() - t0, 1),
                    err="%s: %s" % (type(e).__name__, str(e)[:300]), tb=traceback.format_exc()[-1500:])


def build_jobs(args):
    import pyarrow.parquet as pq
    todo = pq.read_table(os.path.join(JOB1, "data", "tiles_todo.parquet")).to_pylist()
    proj = {r["tile"]: list(r["projects"]) for r in todo}
    if args.tiles:
        tiles = [t.strip() for t in args.tiles.split(",") if t.strip()]
    elif args.tiles_file:
        tiles = [l.split()[0] for l in open(args.tiles_file) if l.strip() and not l.startswith("#")]
    else:
        tiles = [r["tile"] for r in todo if (not args.toronto or r.get("toronto"))]
    want = None if args.flights in (None, "", "all") else [f.strip() for f in args.flights.split(",")]
    import measure as M
    idx = M.tile_index()
    jobs = []
    for t in tiles:
        fl = list(proj.get(t) or sorted({p for (p, tt) in idx if tt == t}))
        fl += [f for f in (want or []) if f not in fl]          # flights named outright (GTA_2023 is not in tiles_todo)
        for f in fl:
            if want is not None and f not in want:
                continue
            if (f, t) not in idx:
                continue
            if not args.force and os.path.exists(out_path(t, f, args.out)):
                continue
            jobs.append((t, f, args.out, not args.no_neighbours, args.measure, bool(args.force)))
    if args.limit:
        jobs = jobs[:args.limit]
    return jobs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiles", help="comma-separated tile keys (default: tiles_todo.parquet order)")
    ap.add_argument("--tiles-file", help="text file, one tile key per line")
    ap.add_argument("--toronto", action="store_true", help="only tiles flagged toronto in tiles_todo")
    ap.add_argument("--flights", default="all", help="comma-separated flights, e.g. GTA2015,York_2019 (default: every flight of the tile)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0, help="stop after this many (tile, flight) jobs")
    ap.add_argument("--out", "--outdir", dest="out", default=None, help="output directory (default JOB1/out/tiles; JOB1/out/tiles_v8 with --measure v8)")
    ap.add_argument("--measure", choices=["v7", "v8"], default="v7", help="v7 = measure.py (default), v8 = measure_v8.py")
    ap.add_argument("--force", action="store_true", help="redo tiles that already have output")
    ap.add_argument("--no-neighbours", action="store_true", help="do not fetch neighbour strips; edge buildings get conf 0")
    args = ap.parse_args()
    if args.measure == "v8" and args.out is None:
        args.out = os.path.join(OUT, "tiles_v8")
    logdir = OUT if args.measure == "v7" else args.out          # version 8 keeps its own run.log and failed.txt
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(logdir, exist_ok=True)
    os.makedirs(os.path.join(OUT, "tmp"), exist_ok=True)
    for f in os.listdir(os.path.join(OUT, "tmp")):     # downloads left by a killed run
        p = os.path.join(OUT, "tmp", f)
        try:
            if time.time() - os.path.getmtime(p) > 3600:
                os.remove(p)
        except OSError:
            pass
    jobs = build_jobs(args)
    print("%d (tile, flight) jobs to run with %d worker(s), measure %s -> %s" % (
        len(jobs), args.workers, args.measure, args.out or os.path.join(OUT, "tiles")), flush=True)
    log = open(os.path.join(logdir, "run.log"), "a")
    n_ok = n_fail = houses = 0
    t_start = time.time()

    def handle(r):
        nonlocal n_ok, n_fail, houses
        now = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        if r["status"] == "ok":
            n_ok += 1; houses += r["houses"]
            line = "%s %s %s houses=%d s=%.1f conf1=%d ms_house=%.1f dl=%s dec=%s strips=%s idx=%s meas=%s mb=%s pts=%s" % (
                now, r["tile"], r["flight"], r["houses"], r["s"], r["conf1"], r["ms"], r.get("download_s", 0), r.get("decode_s", 0),
                r.get("strips_s", 0), r.get("index_s", 0), r.get("measure_s", 0), r.get("mb", 0), r.get("points", 0))
            log.write(line + "\n"); log.flush()
            print(line, flush=True)
        elif r["status"] == "fail":
            n_fail += 1
            line = "%s %s %s FAILED s=%.1f %s" % (now, r["tile"], r["flight"], r["s"], r["err"])
            log.write(line + "\n"); log.flush()
            with open(os.path.join(logdir, "failed.txt"), "a") as f:
                f.write("%s\t%s\t%s\t%s\n" % (r["tile"], r["flight"], now, r["err"].replace("\n", " ")))
            print(line, flush=True)

    if args.workers <= 1:
        for j in jobs:
            handle(process_one(j))
    else:
        import multiprocessing as mp
        with mp.get_context("spawn").Pool(args.workers, maxtasksperchild=8) as pool:
            for r in pool.imap_unordered(process_one, jobs, chunksize=1):
                handle(r)
    print("done: %d ok, %d failed, %d houses, %.0f s" % (n_ok, n_fail, houses, time.time() - t_start), flush=True)


if __name__ == "__main__":
    main()
