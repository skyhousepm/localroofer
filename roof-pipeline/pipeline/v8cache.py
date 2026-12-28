#!/usr/bin/env python3
"""v8cache.py - cached point clouds for the version-8 checks (validate_v8.py).

  python3 v8cache.py E6310_N48400 GTA2015 [more tile flight pairs ...]   # download + index once
A cached tile is the TilePoints index of measure.py saved as .npy files (about 350 MB each) under
JOB1/out/v8/cache/<flight>_<tile>/, memory-mapped on load, so repeated variant runs cost no download."""
import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import sys, time
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(1, os.path.join(JOB1, "data"))
CACHE = os.path.join(JOB1, "out", "v8", "cache")
ARR = ["x", "y", "z", "ground", "last", "src", "start", "gz", "bldg"]
SCL = ["ox", "oy", "nx", "ny", "gcell", "gnx", "gny", "n"]


def cache_dir(tile, flight):
    return os.path.join(CACHE, "%s_%s" % (flight, tile))


def get(tile, flight, mmap=True):
    """TilePoints of a whole tile (no neighbour strips), from the cache or downloaded and cached."""
    import measure_v8 as M
    d = cache_dir(tile, flight)
    if not os.path.exists(os.path.join(d, "done")):
        tp, _ = M.load_tile_points(tile, flight, strips=None)
        tmp = d + ".tmp%d" % os.getpid()
        os.makedirs(tmp, exist_ok=True)
        for a in ARR:
            np.save(os.path.join(tmp, a + ".npy"), getattr(tp, a))
        np.save(os.path.join(tmp, "scl.npy"), np.array([float(getattr(tp, s)) for s in SCL] + list(tp.bounds)))
        if tp.has_bldg:
            open(os.path.join(tmp, "has_bldg"), "w").write("1")
        open(os.path.join(tmp, "done"), "w").write("1")
        if os.path.exists(d):
            import shutil; shutil.rmtree(d)
        os.rename(tmp, d)
        return tp
    tp = M.TilePoints.__new__(M.TilePoints)
    for a in ARR:
        setattr(tp, a, np.load(os.path.join(d, a + ".npy"), mmap_mode="r" if mmap else None))
    s = np.load(os.path.join(d, "scl.npy"))
    for k, name in enumerate(SCL):
        setattr(tp, name, float(s[k]) if name in ("ox", "oy", "gcell") else int(s[k]))
    tp.bounds = tuple(s[len(SCL):])
    tp.has_bldg = bool(os.path.exists(os.path.join(d, "has_bldg")))
    return tp


if __name__ == "__main__":
    a = sys.argv[1:]
    for t, f in zip(a[0::2], a[1::2]):
        t0 = time.time(); tp = get(t, f)
        print(t, f, tp.n, "points", round(time.time() - t0, 1), "s", flush=True)
