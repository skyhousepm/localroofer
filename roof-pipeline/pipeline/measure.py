#!/usr/bin/env python3
"""measure.py - core roof measurement for job 1.

Given a 1 km LiDAR tile (key like "E6310_N48400"), a flight ("GTA2015", "York_2019", ...) and
that tile's building polygons in EPSG:2958, return one row per building in the contract's
internal format (see JOB1/CONTRACT.md).

Method per house (all deterministic, no random sampling):
  1. Points inside the footprint plus a 1.5 m halo (minus anything inside a neighbouring
     footprint), more than 1.8 m above local ground.
  2. Flight lines within one flight are shifted against each other by 0.1-0.35 m, more than
     the plane tolerance on a pitched roof. Pass 1 segments each flight line on its own; the
     offsets between matching planes give each line's shift; pass 2 segments the pooled,
     co-registered points (falls back to per-line results when that fits worse).
  3. Plane hypotheses = least-squares planes of 1.5 m patches on two fixed absolute grids
     (so both flights propose nearly the same planes). All hypotheses are scored against all
     points in one matrix product; greedy pick, refit, merge coplanar, final nearest-plane
     assignment, connectivity clean-up on a 0.5 m raster.
  4. Vegetation: tree canopy does not produce low-residual patches, so it stays as residue;
     planes dominated by non-last returns are rejected; residue above the roof and footprint
     cells with no roof return are counted and set `tree_flag`.
  5. Roof extent: roof-plane points per m2 in the halo ring relative to roof-plane points per
     m2 inside the footprint gives the covered share of the ring (the eave overhang);
     roof_plan_m2 = footprint (minus bare-ground cells) + covered ring.
  6. sloped_m2 = roof_plan_m2 x sum_k(share_k / cos(pitch_k)), share_k = plane k's share of
     roof-plane points (LiDAR density is uniform in plan, so point share = plan-area share).

`sloped_m2` is therefore the true surface area of the roof planes out to the drip edge as seen
from above, including eave overhang, excluding waste, hip/ridge caps and starter courses.
Numbers and limits: VALIDATION.md.  VERSION 7 is frozen: the Toronto batch ran with it.
"""
import os, json, math, time, tempfile
import numpy as np
import shapely
from shapely import STRtree
from scipy import ndimage

JOB1 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = 7

PRM = dict(
    halo=1.5,        # m outside the footprint searched for eave overhang
    zmin=1.8,        # m above ground: lower points are not roof
    zmax=45.0,
    thr=0.10,        # m perpendicular plane tolerance
    patch=1.5,       # m hypothesis patch size
    patch_min=5,     # points per patch
    patch_rms=0.05,  # m
    max_slope=2.2,   # tan(65.6 deg)
    max_planes=14,
    min_plane_pts=12,
    cell=0.5,        # m raster for connectivity / hidden-area
    min_roof_pts=60,
)

_S8 = np.ones((3, 3), bool)


# ----------------------------------------------------------------------------- points
class TilePoints:
    """All non-noise points of a tile (plus optional neighbour strips), indexed on an 8 m grid."""
    CELL = 8.0

    def __init__(self, x, y, z, cls, rn, nr, src, bounds):
        # bounds = (x0, y0, x1, y1) of the area for which the data is complete
        self.bounds = bounds
        keep = (cls != 7) & (cls != 18)
        if not keep.all():
            x, y, z, cls, rn, nr, src = x[keep], y[keep], z[keep], cls[keep], rn[keep], nr[keep], src[keep]
        self.ox, self.oy = float(np.floor(x.min())) if len(x) else 0.0, float(np.floor(y.min())) if len(y) else 0.0
        self.nx = int((x.max() - self.ox) // self.CELL) + 1 if len(x) else 1
        self.ny = int((y.max() - self.oy) // self.CELL) + 1 if len(y) else 1
        ix = ((x - self.ox) // self.CELL).astype(np.int64)
        iy = ((y - self.oy) // self.CELL).astype(np.int64)
        cid = iy * self.nx + ix
        ncell = self.nx * self.ny
        order = np.argsort(cid.astype(np.uint16) if ncell < 65536 else cid, kind="stable")
        self.x, self.y, self.z = x[order], y[order], z[order].astype(np.float32)
        self.ground = (cls[order] == 2)
        self.last = (rn[order] >= nr[order])          # single or last return
        self.src = src[order]                         # flight line (strips are mis-registered by decimetres)
        self.start = np.zeros(ncell + 1, np.int64)
        np.cumsum(np.bincount(cid, minlength=ncell), out=self.start[1:])
        # ground grid, 4 m cells, mean z of ground-class points
        g = self.ground
        self.gcell = 4.0
        self.gnx = int((self.x.max() - self.ox) // self.gcell) + 1 if len(x) else 1
        self.gny = int((self.y.max() - self.oy) // self.gcell) + 1 if len(x) else 1
        gid = ((self.y[g] - self.oy) // self.gcell).astype(np.int64) * self.gnx + ((self.x[g] - self.ox) // self.gcell).astype(np.int64)
        cnt = np.bincount(gid, minlength=self.gnx * self.gny)
        s = np.bincount(gid, weights=self.z[g].astype(np.float64), minlength=self.gnx * self.gny)
        with np.errstate(invalid="ignore", divide="ignore"):
            self.gz = (s / cnt).reshape(self.gny, self.gnx)
        self.n = len(self.x)

    def box(self, x0, y0, x1, y1):
        """Indices (as a list of slices) of points in the 8 m cells touching the box."""
        c = self.CELL
        ix0 = max(0, int((x0 - self.ox) // c)); ix1 = min(self.nx - 1, int((x1 - self.ox) // c))
        iy0 = max(0, int((y0 - self.oy) // c)); iy1 = min(self.ny - 1, int((y1 - self.oy) // c))
        if ix1 < ix0 or iy1 < iy0:
            return np.zeros(0, np.int64)
        parts = [np.arange(self.start[iy * self.nx + ix0], self.start[iy * self.nx + ix1 + 1]) for iy in range(iy0, iy1 + 1)]
        idx = np.concatenate(parts)
        xs, ys = self.x[idx], self.y[idx]
        m = (xs >= x0) & (xs <= x1) & (ys >= y0) & (ys <= y1)
        return idx[m]

    def ground_z(self, x0, y0, x1, y1):
        for pad in (8.0, 20.0, 40.0):
            c = self.gcell
            ix0 = max(0, int((x0 - pad - self.ox) // c)); ix1 = min(self.gnx - 1, int((x1 + pad - self.ox) // c))
            iy0 = max(0, int((y0 - pad - self.oy) // c)); iy1 = min(self.gny - 1, int((y1 + pad - self.oy) // c))
            if ix1 < ix0 or iy1 < iy0:
                continue
            w = self.gz[iy0:iy1 + 1, ix0:ix1 + 1]
            w = w[np.isfinite(w)]
            if len(w) >= 3:
                return float(np.median(w))
        return float("nan")


def tile_origin(tile):
    """'E6310_N48400' -> (631000.0, 4840000.0) south-west corner in EPSG:2958."""
    e, n = tile.split("_")
    return float(e[1:]) * 100.0, float(n[1:]) * 100.0


def tile_name(e, n):
    return "E%04d_N%05d" % (int(round(e / 100.0)), int(round(n / 100.0)))


_TILES = None


def tile_index():
    """{(flight, tile): (url, flight_date)} from JOB1/data/tiles.parquet (fallback: trial tiles.json)."""
    global _TILES
    if _TILES is not None:
        return _TILES
    out = {}
    p = os.path.join(JOB1, "data", "tiles.parquet")
    if os.path.exists(p):
        import pandas as pd
        t = pd.read_parquet(p)
        for pr, ti, url, d in zip(t["project"], t["tile"], t["url"], t["flight_date"]):
            out[(pr, ti)] = (url, str(d))
    else:
        import re
        base = "https://canelevation-lidar-point-clouds.s3.ca-central-1.amazonaws.com/"
        t = json.load(open(os.path.join(os.path.dirname(JOB1), "data-trial", "tiles.json")))
        for k, lst in t.items():
            pr = k.strip("/").split("/")[-1]
            for key, _size in lst:
                m = re.search(r"_(\d{8})_.*_(E\d{4}_N\d{5})_", key)
                if m:
                    out[(pr, m.group(2))] = (base + key, m.group(1))
    _TILES = out
    return out


def _http_get(url, dst, tries=4):
    import requests
    last = None
    for k in range(tries):
        try:
            with requests.get(url, stream=True, timeout=(20, 120)) as r:
                r.raise_for_status()
                want = int(r.headers.get("content-length", 0))
                n = 0
                with open(dst, "wb") as f:
                    for ch in r.iter_content(1 << 20):
                        f.write(ch); n += len(ch)
                if want and n != want:
                    raise IOError("short download %d of %d" % (n, want))
                return n
        except Exception as e:  # retry
            last = e
            time.sleep(2 + 3 * k)
    raise last


def _las_arrays(las):
    return (np.asarray(las.x), np.asarray(las.y), np.asarray(las.z), np.asarray(las.classification),
            np.asarray(las.return_number), np.asarray(las.number_of_returns), np.asarray(las.point_source_id))


def load_tile_points(tile, flight, strips=None, tmpdir=None, timing=None):
    """Download the tile (deleted afterwards) and read it single-threaded.
    strips: list of (neighbour_tile, (x0, y0, x1, y1)) boxes to add by COPC range query.
    Returns (TilePoints, list of neighbour tiles that could not be read)."""
    import laspy
    from laspy.copc import Bounds
    idx = tile_index()
    if (flight, tile) not in idx:
        raise KeyError("no %s tile %s" % (flight, tile))
    url = idx[(flight, tile)][0]
    tmpdir = tmpdir or os.path.join(JOB1, "out", "tmp")
    os.makedirs(tmpdir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".copc.laz", prefix="%s_%s_" % (flight, tile), dir=tmpdir)
    os.close(fd)
    t0 = time.time()
    try:
        nbytes = _http_get(url, tmp)
        t1 = time.time()
        las = laspy.read(tmp, laz_backend=laspy.LazBackend.Lazrs)
        arrs = [_las_arrays(las)]
        del las
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    t2 = time.time()
    ex, ey = tile_origin(tile)
    bx0, by0, bx1, by1 = ex, ey, ex + 1000.0, ey + 1000.0
    missing = []
    def strip(job):
        nt, (x0, y0, x1, y1) = job
        if (flight, nt) not in idx:
            return nt, None
        for k in range(3):
            try:
                with laspy.CopcReader.open(idx[(flight, nt)][0]) as rd:
                    q = rd.query(Bounds(mins=np.array([x0, y0]), maxs=np.array([x1, y1])))
                a = _las_arrays(q)
                m = (a[0] >= x0) & (a[0] <= x1) & (a[1] >= y0) & (a[1] <= y1)
                return nt, tuple(v[m] for v in a)
            except Exception:
                time.sleep(1 + 2 * k)
        return nt, None
    if strips:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(min(4, len(strips))) as ex:      # network-bound range queries
            for nt, a in ex.map(strip, strips):
                if a is None:
                    missing.append(nt)
                else:
                    arrs.append(a)
    t3 = time.time()
    cat = [np.concatenate([a[i] for a in arrs]) if len(arrs) > 1 else arrs[0][i] for i in range(7)]
    tp = TilePoints(*cat, bounds=(bx0, by0, bx1, by1))
    if timing is not None:
        timing.update(download_s=round(t1 - t0, 2), decode_s=round(t2 - t1, 2), strips_s=round(t3 - t2, 2),
                      index_s=round(time.time() - t3, 2), mb=round(nbytes / 1e6, 1), points=int(tp.n))
    return tp, missing


def load_window_points(tile, flight, box):
    """COPC range query of a window (used by tests / validation, no full download)."""
    import laspy
    from laspy.copc import Bounds
    url = tile_index()[(flight, tile)][0]
    with laspy.CopcReader.open(url) as rd:
        q = rd.query(Bounds(mins=np.array(box[:2], float), maxs=np.array(box[2:], float)))
    return TilePoints(*_las_arrays(q), bounds=tuple(box))


# ----------------------------------------------------------------------------- planes
def _patch_planes(X, Y, Z, key, prm):
    """Least-squares plane z = a x + b y + c for every patch (points sharing `key`)."""
    u, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    cntf = cnt.astype(np.float64)
    mx = np.bincount(inv, X) / cntf; my = np.bincount(inv, Y) / cntf; mz = np.bincount(inv, Z) / cntf
    dx = X - mx[inv]; dy = Y - my[inv]; dz = Z - mz[inv]
    sxx = np.bincount(inv, dx * dx); sxy = np.bincount(inv, dx * dy); syy = np.bincount(inv, dy * dy)
    sxz = np.bincount(inv, dx * dz); syz = np.bincount(inv, dy * dz); szz = np.bincount(inv, dz * dz)
    det = sxx * syy - sxy * sxy
    ok = (cnt >= prm["patch_min"]) & (det > 0.003 * cntf * cntf)
    det = np.where(ok, det, 1.0)
    a = (sxz * syy - syz * sxy) / det
    b = (syz * sxx - sxz * sxy) / det
    c = mz - a * mx - b * my
    rms = np.sqrt(np.maximum(szz - a * sxz - b * syz, 0.0) / cntf)
    ok &= (rms < prm["patch_rms"]) & (a * a + b * b < prm["max_slope"] ** 2)
    return a[ok], b[ok], c[ok]


def _fit(X, Y, Z):
    mx, my, mz = X.mean(), Y.mean(), Z.mean()
    dx, dy, dz = X - mx, Y - my, Z - mz
    sxx, sxy, syy = dx @ dx, dx @ dy, dy @ dy
    det = sxx * syy - sxy * sxy
    if det < 1e-9 * max(1.0, sxx * syy) or det <= 0:
        return None
    a = ((dx @ dz) * syy - (dy @ dz) * sxy) / det
    b = ((dy @ dz) * sxx - (dx @ dz) * sxy) / det
    return a, b, mz - a * mx - b * my


def segment_planes(X, Y, Z, last, prm=PRM):
    """Return (planes [(a,b,c)...], label per point (-1 = residue))."""
    N = len(X)
    lab = np.full(N, -1, np.int64)
    if N < prm["min_plane_pts"]:
        return [], lab
    g = prm["patch"]
    hyp = []
    for off in (0.0, g / 2):
        kx = np.floor((X + off) / g).astype(np.int64); ky = np.floor((Y + off) / g).astype(np.int64)
        hyp.append(_patch_planes(X, Y, Z, (kx - kx.min()) * 4096 + (ky - ky.min()), prm))
    a = np.concatenate([h[0] for h in hyp]); b = np.concatenate([h[1] for h in hyp]); c = np.concatenate([h[2] for h in hyp])
    if len(a) == 0:
        return [], lab
    thr = prm["thr"]
    X32, Y32, Z32 = X.astype(np.float32), Y.astype(np.float32), Z.astype(np.float32)
    a32, b32, c32 = a.astype(np.float32), b.astype(np.float32), c.astype(np.float32)
    R = np.abs(a32[:, None] * X32 + b32[:, None] * Y32 + (c32[:, None] - Z32))
    D = (R <= (0.8 * thr * np.sqrt(1 + a32 * a32 + b32 * b32))[:, None]).astype(np.float32)
    rem = np.ones(N, np.float32)
    planes = []
    alive = np.ones(len(a), bool)
    while len(planes) < prm["max_planes"]:
        cnt = D @ rem
        cnt[~alive] = -1
        h = int(np.argmax(cnt))
        if cnt[h] < prm["min_plane_pts"]:
            break
        alive[h] = False
        inl = (D[h] > 0) & (rem > 0)
        pl = (a[h], b[h], c[h])
        for _ in range(2):
            f = _fit(X[inl], Y[inl], Z[inl])
            if f is None or f[0] ** 2 + f[1] ** 2 > prm["max_slope"] ** 2:
                break
            pl = f
            inl2 = (np.abs(pl[0] * X + pl[1] * Y + pl[2] - Z) <= thr * math.sqrt(1 + pl[0] ** 2 + pl[1] ** 2)) & (rem > 0)
            if inl2.sum() < prm["min_plane_pts"]:
                break
            inl = inl2
        # vegetation test: a roof plane is made of single / last returns
        if last[inl].mean() < 0.55:
            rem[inl & ~last] = 0  # drop the canopy returns, keep the rest in play
            continue
        planes.append(pl)
        rem[inl] = 0
    if not planes:
        return [], lab
    # merge coplanar planes (same normal within ~3.5 deg and same height where they meet)
    P = np.array(planes)
    K = len(P)
    nrm = np.c_[-P[:, 0], -P[:, 1], np.ones(K)]
    nrm /= np.linalg.norm(nrm, axis=1)[:, None]
    Rk = np.abs(P[:, 0:1] * X + P[:, 1:2] * Y + P[:, 2:3] - Z) / np.sqrt(1 + P[:, 0:1] ** 2 + P[:, 1:2] ** 2)
    own = np.where(Rk.min(0) <= thr, Rk.argmin(0), -1)
    parent = list(range(K))
    for i in range(K):
        for j in range(i + 1, K):
            if nrm[i] @ nrm[j] > 0.9981:
                mj = own == j
                if mj.sum() >= 3:
                    d = np.median(np.abs(P[i, 0] * X[mj] + P[i, 1] * Y[mj] + P[i, 2] - Z[mj]))
                    if d < 1.5 * thr:
                        parent[j] = parent[i]
    if any(parent[k] != k for k in range(K)):
        roots = sorted(set(parent))
        newP = []
        for r in roots:
            m = np.isin(own, [k for k in range(K) if parent[k] == r])
            f = _fit(X[m], Y[m], Z[m]) if m.sum() >= 3 else None
            newP.append(f if f is not None else tuple(P[r]))
        P = np.array(newP); K = len(P)
        Rk = np.abs(P[:, 0:1] * X + P[:, 1:2] * Y + P[:, 2:3] - Z) / np.sqrt(1 + P[:, 0:1] ** 2 + P[:, 1:2] ** 2)
    lab = np.where(Rk.min(0) <= thr, Rk.argmin(0), -1)
    # final refit on assigned points
    out = []
    for k in range(K):
        m = lab == k
        f = _fit(X[m], Y[m], Z[m]) if m.sum() >= prm["min_plane_pts"] else None
        if f is None or f[0] ** 2 + f[1] ** 2 > prm["max_slope"] ** 2:
            lab[m] = -1
            out.append(None)
        else:
            out.append(f)
    # compact
    keep = [k for k in range(K) if out[k] is not None]
    remap = np.full(K + 1, -1, np.int64)
    for i, k in enumerate(keep):
        remap[k] = i
    lab = remap[lab]
    return [out[k] for k in keep], lab


# ----------------------------------------------------------------------------- one house
def _wmedian(v, w):
    o = np.argsort(v)
    cw = np.cumsum(w[o])
    return float(v[o][np.searchsorted(cw, cw[-1] / 2.0)])


def storeys_from(eave, ridge, pitch):
    if not np.isfinite(eave):
        return float("nan")
    if eave < 3.9:
        # low eave with a tall steep roof over it = storey-and-a-half
        return 1.5 if (np.isfinite(ridge) and ridge - eave >= 3.2 and pitch >= 33) else 1.0
    if eave < 4.9:
        return 1.5
    if eave < 7.9:
        return 2.0
    return 3.0


EMPTY = dict(roof_plan_m2=np.nan, sloped_m2=np.nan, squares=np.nan, pitch_deg=np.nan, pitch12=np.nan, facets=0,
             flat_share=np.nan, eave_m=np.nan, ridge_m=np.nan, storeys=np.nan, pts=0, dens=0.0, fit_pct=0.0,
             tree_flag=False, conf=0, why="", hidden_share=np.nan, veg_share=np.nan, over_share=np.nan,
             bare_share=np.nan, overhang_m=np.nan, slope_factor=np.nan, n_planes=0, ring_cover=np.nan,
             ring_outer=np.nan, last_share=np.nan, strips=0, coreg=0, strip_shift_m=np.nan)


def measure_one(poly, tp, others=(), prm=PRM, detail=False):
    """Measure one footprint. `others` = neighbouring footprints whose points must not be used."""
    r = dict(EMPTY)
    A = poly.area
    halo = prm["halo"]
    hp = poly.buffer(halo)
    x0, y0, x1, y1 = hp.bounds
    idx = tp.box(x0, y0, x1, y1)
    gz = tp.ground_z(x0, y0, x1, y1)
    if len(idx) == 0 or not np.isfinite(gz):
        r["why"] = "no lidar points" if len(idx) == 0 else "no ground reference"
        return r
    x, y = tp.x[idx], tp.y[idx]
    h = tp.z[idx].astype(np.float64) - gz
    inH = shapely.contains_xy(hp, x, y)
    idx, x, y, h = idx[inH], x[inH], y[inH], h[inH]
    inF = shapely.contains_xy(poly, x, y)
    free = np.ones(len(x), bool)
    ring_poly = hp
    for o in others:
        free &= ~shapely.contains_xy(o, x, y)
    free |= inF
    if len(others):
        try:
            ring_poly = hp.difference(shapely.union_all(list(others)))
        except Exception:
            ring_poly = hp
    A_ring = max(ring_poly.area - A, 0.1) if len(others) else hp.area - A
    high = free & (h > prm["zmin"]) & (h < prm["zmax"]) & ~tp.ground[idx]
    nF = int((high & inF).sum())
    r["pts"] = nF
    r["dens"] = round(nF / A, 2)
    if nF < prm["min_roof_pts"]:
        r["why"] = "too few roof points"
        return r
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hi = np.flatnonzero(high)
    Z = h[hi].copy()
    last = tp.last[idx][hi]
    F = inF[hi]
    g = prm["patch"]
    oxg, oyg = math.floor(cx / g) * g, math.floor(cy / g) * g   # local origin on the absolute patch grid
    Xs = x[hi] - oxg; Ys = y[hi] - oyg
    # Flight lines are mis-registered against each other by 0.2-0.4 m horizontally (measured on
    # GTA2015), more than the plane tolerance on a pitched roof.  Pass 1: segment each line on
    # its own.  Then shift every line onto the reference line using the offsets between matching
    # planes, and (pass 2) segment the pooled, co-registered points.
    srcs = tp.src[idx][hi]
    us, sinv, scnt = np.unique(srcs, return_inverse=True, return_counts=True)
    planes = []; lab = np.full(len(Z), -1, np.int64); pstrip = []
    major = [k for k in range(len(us)) if scnt[k] >= max(40, 0.12 * len(Z))] or [int(np.argmax(scnt))]
    for k in major:
        m = np.flatnonzero(sinv == k)
        pl, lb = segment_planes(Xs[m], Ys[m], Z[m], last[m], prm)
        lab[m] = np.where(lb >= 0, lb + len(planes), -1)
        planes += pl; pstrip += [k] * len(pl)
    pstrip = np.array(pstrip, np.int64)
    strip_of = sinv
    coreg = 0; shift_max = 0.0
    if len(major) == 1:
        coreg = 1
        strip_of = np.zeros(len(Z), np.int64); pstrip[:] = 0
        if len(us) > 1 and planes:           # a few points from other lines: looser tolerance
            Pm = np.array(planes); mi = np.flatnonzero(sinv != major[0])
            Rm = np.abs(Pm[:, 0:1] * Xs[mi] + Pm[:, 1:2] * Ys[mi] + Pm[:, 2:3] - Z[mi]) / np.sqrt(1 + Pm[:, 0:1] ** 2 + Pm[:, 1:2] ** 2)
            lab[mi] = np.where(Rm.min(0) <= 3 * prm["thr"], Rm.argmin(0), -1)
    elif planes:
        share1 = float((lab >= 0).sum()) / max(int(np.isin(sinv, major).sum()), 1)
        nas = [int(((lab >= 0) & (sinv == k)).sum()) for k in major]
        ref = major[int(np.argmax(nas))]
        P = np.array(planes)
        nrm = np.c_[-P[:, 0], -P[:, 1], np.ones(len(P))]
        nrm /= np.linalg.norm(nrm, axis=1)[:, None]
        refi = np.flatnonzero(pstrip == ref)
        Xc, Yc, Zc = Xs.copy(), Ys.copy(), Z.copy()
        for q in major:
            if q == ref:
                continue
            rows, rhs, wt = [], [], []
            for j in np.flatnonzero(pstrip == q):
                mj = lab == j
                n = int(mj.sum())
                if n < 15:
                    continue
                bestr = None
                for i in refi[nrm[refi] @ nrm[j] > 0.9976]:
                    rj = float(np.median(Z[mj] - (P[i, 0] * Xs[mj] + P[i, 1] * Ys[mj] + P[i, 2])))
                    if abs(rj) < 0.8 and (bestr is None or abs(rj) < abs(bestr[1])):
                        bestr = (i, rj)
                if bestr is not None:
                    rows.append([P[bestr[0], 0], P[bestr[0], 1], -1.0]); rhs.append(bestr[1]); wt.append(n)
            if rows:
                Mq = np.array(rows); wv = np.array(wt, float)
                d = np.linalg.solve(Mq.T @ (Mq * wv[:, None]) + 1e-3 * wv.sum() * np.eye(3), Mq.T @ (wv * np.array(rhs)))
                if np.abs(d).max() < 1.5:
                    mq = sinv == q
                    Xc[mq] += d[0]; Yc[mq] += d[1]; Zc[mq] += d[2]
                    shift_max = max(shift_max, float(math.hypot(d[0], d[1])))
        pl2, lab2 = segment_planes(Xc, Yc, Zc, last, prm)
        if pl2 and float((lab2 >= 0).mean()) >= share1 - 0.05:
            coreg = 1
            planes, lab = pl2, lab2
            Xs, Ys, Z = Xc, Yc, Zc
            strip_of = np.zeros(len(Z), np.int64); pstrip = np.zeros(len(planes), np.int64)
        else:                               # co-registration failed: keep the per-line result
            minor = ~np.isin(sinv, major)
            if minor.any():
                mi = np.flatnonzero(minor)
                Rm = np.abs(P[:, 0:1] * Xs[mi] + P[:, 1:2] * Ys[mi] + P[:, 2:3] - Z[mi]) / np.sqrt(1 + P[:, 0:1] ** 2 + P[:, 1:2] ** 2)
                lab[mi] = np.where(Rm.min(0) <= 3 * prm["thr"], Rm.argmin(0), -1)
    X = Xs + oxg; Y = Ys + oyg
    # raster masks, 0.5 m
    c = prm["cell"]
    nxc = int((x1 - x0) / c) + 1; nyc = int((y1 - y0) / c) + 1
    jx = np.clip(((X - x0) / c).astype(np.int64), 0, nxc - 1); jy = np.clip(((Y - y0) / c).astype(np.int64), 0, nyc - 1)
    K = len(planes)
    comp_pts = []        # (plane, n points) per connected facet
    if K:
        for k in range(K):
            m = (lab == k) & (strip_of == pstrip[k])
            g = np.zeros((nyc, nxc), bool)
            g[jy[m], jx[m]] = True
            L, nl = ndimage.label(ndimage.binary_dilation(g, _S8), structure=_S8)
            pl = L[jy[m], jx[m]]
            cn = np.bincount(pl, minlength=nl + 1)
            cin = np.bincount(pl, weights=F[m], minlength=nl + 1)
            small = (cn < 8) | (cin < np.maximum(3, 0.1 * cn))     # tiny, or (almost) wholly outside the footprint
            small[0] = False
            if small.any():
                drop = small[pl]
                ii = np.flatnonzero(m)
                lab[ii[drop]] = -1
            for q in range(1, nl + 1):
                if not small[q]:
                    comp_pts.append((k, int(cn[q])))
    asg = lab >= 0
    n_asg = int(asg.sum())
    n_in = int((asg & F).sum())
    r["fit_pct"] = round(100.0 * n_in / max(nF, 1), 1)
    r["n_planes"] = len(set(k for k, _ in comp_pts))
    r["strips"] = len(major)
    r["coreg"] = coreg
    r["strip_shift_m"] = round(shift_max, 2)
    if n_in < prm["min_roof_pts"] // 2 or not comp_pts:
        r["why"] = "no roof planes found"
        r["tree_flag"] = bool(last[F].mean() < 0.7)
        return r
    # per-plane stats
    a = np.array([p[0] for p in planes]); b = np.array([p[1] for p in planes])
    slope = np.sqrt(a * a + b * b)
    pitch = np.degrees(np.arctan(slope))
    npl = np.bincount(lab[asg], minlength=K).astype(np.float64)
    w = npl / npl.sum()
    sf = float((w * np.sqrt(1 + slope * slope)).sum())
    flat = pitch < 10.0
    flat_share = float(w[flat].sum())
    use = flat if flat_share > 0.5 else ~flat
    use &= npl > 0
    dom = _wmedian(pitch[use], npl[use])
    # raster: seen / hidden / vegetation / bare
    gyy, gxx = np.mgrid[0:nyc, 0:nxc]
    cellF = shapely.contains_xy(poly, x0 + (gxx.ravel() + 0.5) * c, y0 + (gyy.ravel() + 0.5) * c).reshape(nyc, nxc)
    nFc = max(int(cellF.sum()), 1)
    roofm = np.zeros((nyc, nxc), bool); roofm[jy[asg], jx[asg]] = True
    seen = ndimage.binary_dilation(roofm, _S8)
    resm = np.zeros((nyc, nxc), bool); resm[jy[~asg], jx[~asg]] = True
    resm = ndimage.binary_dilation(resm, _S8)
    lowsel = free & ~high
    lowm = np.zeros((nyc, nxc), bool)
    lowm[np.minimum(((y[lowsel] - y0) / c).astype(np.int64), nyc - 1), np.minimum(((x[lowsel] - x0) / c).astype(np.int64), nxc - 1)] = True
    hidden = cellF & ~seen
    hidden_share = hidden.sum() / nFc
    veg_share = (hidden & resm).sum() / nFc
    bare_share = (hidden & ~resm & lowm).sum() / nFc
    # residue clearly above the roof surface (canopy over a roof that is still seen through it)
    top = np.full((nyc, nxc), -np.inf)
    np.maximum.at(top, (jy[asg], jx[asg]), Z[asg])
    top = ndimage.grey_dilation(top, footprint=_S8)
    res_i = np.flatnonzero(~asg & F)
    over = Z[res_i] > top[jy[res_i], jx[res_i]] + 0.7
    over_share = float(over.sum()) / max(nF, 1)
    nonlast_share = 1.0 - float(last[F].mean())
    tree = bool(veg_share >= 0.06 or over_share >= 0.08 or (hidden_share >= 0.15 and nonlast_share > 0.25))
    # Roof extent.  Inside the footprint everything is roof unless bare ground is seen there.
    # Outside it, the eave overhang is measured by counting: roof-plane points per m2 in the
    # halo ring relative to roof-plane points per m2 inside gives the covered share of the ring.
    # (Tried and rejected: locating the roof edge per footprint side, and the area of the closed
    # point raster. Both were noisier between flights and the second needs a density-dependent
    # edge correction; counting is unbiased and sits at its Poisson floor.)
    n_out = int((asg & ~F).sum())
    rho_in = n_in / (A * max(1.0 - hidden_share, 0.3))
    ring_cover = min(1.0, (n_out / A_ring) / rho_in) if rho_in > 0 else 0.0
    roof_plan = A * (1.0 - bare_share) + ring_cover * A_ring
    # is the outermost 0.3 m of the ring as full as the roof itself? then the roof runs on past it
    outer = asg & ~F
    if outer.any():
        inner_poly = poly.buffer(halo - 0.3)
        n_outer = int((~shapely.contains_xy(inner_poly, X[outer], Y[outer])).sum())
        A_outer = max(hp.area - inner_poly.area, 0.1) * (A_ring / max(hp.area - A, 0.1))
        ring_outer = min(1.5, (n_outer / A_outer) / rho_in)
    else:
        ring_outer = 0.0
    sloped = roof_plan * sf
    # facets = main roof faces: connected plane pieces of at least 6 m2 and 8 % of the roof
    # (the threshold that agreed best between flights: 67 % identical, 96 % within one)
    # counted on the flight line with the most roof points (each line sees every facet once)
    n_strip = np.bincount(pstrip, weights=npl, minlength=len(us))
    best = int(np.argmax(n_strip))
    min_f = max(6.0, 0.08 * roof_plan) * n_strip[best] / roof_plan
    facets = sum(1 for k, n in comp_pts if pstrip[k] == best and n >= min_f)
    # heights
    lows, wts = [], []
    for k in range(K):
        if w[k] >= 0.05:
            lows.append(np.percentile(Z[lab == k], 5)); wts.append(npl[k])
    eave = _wmedian(np.array(lows), np.array(wts)) if lows else float(np.percentile(Z[asg], 5))
    ridge = float(np.percentile(Z[asg], 99.5))
    per = poly.length
    r.update(
        roof_plan_m2=round(roof_plan, 1), sloped_m2=round(sloped, 1), squares=round(sloped * 10.7639 / 100.0, 2),
        pitch_deg=round(dom, 1), pitch12=round(12 * math.tan(math.radians(dom)), 1), facets=int(max(facets, 1)),
        flat_share=round(flat_share, 3), eave_m=round(eave, 2), ridge_m=round(ridge, 2),
        storeys=storeys_from(eave, ridge, dom), tree_flag=tree, hidden_share=round(float(hidden_share), 3),
        veg_share=round(float(veg_share), 3), over_share=round(over_share, 3), bare_share=round(float(bare_share), 3),
        overhang_m=round((roof_plan - A) / max(per, 1.0), 2), slope_factor=round(sf, 4),
        ring_cover=round(ring_cover, 3), ring_outer=round(ring_outer, 3), last_share=round(1 - nonlast_share, 3))
    # single-flight confidence: 1 = usable, 0 = do not price.  (2 is only given by the merge step.)
    why = []
    conf = 1
    if r["dens"] < 2.0:
        conf = 0; why.append("sparse points")
    if r["fit_pct"] < 60:
        conf = 0; why.append("roof not planar or obscured")
    if hidden_share > 0.35:
        conf = 0; why.append("roof mostly hidden")
    ratio = roof_plan / A
    if ratio < 0.80 or bare_share > 0.12:
        conf = 0; why.append("footprint larger than roof")
    if (ring_outer > 0.6 and ring_cover > 0.6) or ratio > 1.5:
        conf = 0; why.append("roof extends past footprint")
    if tree:
        why.append("trees over roof")
    r["conf"] = conf
    r["why"] = "; ".join(why)
    if detail:
        r["_detail"] = dict(X=X, Y=Y, Z=Z, lab=lab, planes=planes, F=F,
                            comp_m2=sorted((n * roof_plan / n_strip[best] for k, n in comp_pts if pstrip[k] == best), reverse=True))
    return r


# ----------------------------------------------------------------------------- one tile
def edge_strips(tile, polys, halo=PRM["halo"], pad=2.0):
    """Boxes of neighbouring tiles needed to complete buildings that cross this tile's edge."""
    ex, ey = tile_origin(tile)
    need = {}
    for p in polys:
        x0, y0, x1, y1 = p.bounds
        x0 -= halo + pad; y0 -= halo + pad; x1 += halo + pad; y1 += halo + pad
        if x0 >= ex and y0 >= ey and x1 <= ex + 1000 and y1 <= ey + 1000:
            continue
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                tx0, ty0 = ex + 1000 * dx, ey + 1000 * dy
                bx0, by0, bx1, by1 = max(x0, tx0), max(y0, ty0), min(x1, tx0 + 1000), min(y1, ty0 + 1000)
                if bx1 > bx0 and by1 > by0:
                    nt = tile_name(tx0, ty0)
                    if nt in need:
                        o = need[nt]
                        need[nt] = (min(o[0], bx0), min(o[1], by0), max(o[2], bx1), max(o[3], by1))
                    else:
                        need[nt] = (bx0, by0, bx1, by1)
    return sorted(need.items())


def measure_buildings(tp, tile, flight, bids, polys, n_addr, measure_mask=None, missing_neighbours=(),
                      protect_polys=None, prm=PRM):
    """polys: every footprint near the tile (all are used to protect neighbours' roofs);
    measure_mask: which of them to measure. Returns a list of row dicts (contract columns)."""
    from pyproj import Transformer
    n = len(polys)
    polys = np.asarray(polys, dtype=object)
    if measure_mask is None:
        measure_mask = np.ones(n, bool)
    # protect_polys: footprints used to keep neighbours' roofs out (default: the same polygons;
    # the validation's jitter / shrink tests pass the unmodified ones)
    prot = polys if protect_polys is None else np.asarray(protect_polys, dtype=object)
    tree = STRtree(list(prot))
    todo = np.flatnonzero(measure_mask)
    cent = shapely.centroid(polys[todo]) if len(todo) else []
    cxs = np.array([c.x for c in cent]); cys = np.array([c.y for c in cent])
    if len(todo):
        lon, lat = Transformer.from_crs(2958, 4326, always_xy=True).transform(cxs, cys)
    ex, ey = tile_origin(tile)
    date = tile_index().get((flight, tile), ("", ""))[1]
    missing = set(missing_neighbours)
    rows = []
    for j, i in enumerate(todo):
        p = polys[i]
        t0 = time.perf_counter()
        near = tree.query(p, predicate="dwithin", distance=prm["halo"])
        others = [prot[k] for k in near if k != i]
        try:
            r = measure_one(p, tp, others, prm)
        except Exception as e:  # one bad polygon must not kill the tile
            r = dict(EMPTY); r["why"] = "error: %s" % (str(e)[:60])
        # tile edge
        x0, y0, x1, y1 = p.bounds
        h = prm["halo"]
        edge = 0
        if x0 - h < ex or y0 - h < ey or x1 + h > ex + 1000 or y1 + h > ey + 1000:
            edge = 1
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if (dx or dy):
                        tx0, ty0 = ex + 1000 * dx, ey + 1000 * dy
                        if min(x1 + h, tx0 + 1000) > max(x0 - h, tx0) and min(y1 + h, ty0 + 1000) > max(y0 - h, ty0):
                            if tile_name(tx0, ty0) in missing:
                                edge = 2
        if edge == 2:
            r["conf"] = 0
            r["why"] = (r["why"] + "; " if r["why"] else "") + "cut by tile edge"
        if r["conf"] == 0 and not r["why"]:
            r["why"] = "not measured"
        row = dict(bid=bids[i], flight=flight, tile=tile, x=round(float(cxs[j]), 2), y=round(float(cys[j]), 2),
                   lat=round(float(lat[j]), 7), lon=round(float(lon[j]), 7), plan_m2=round(float(p.area), 1))
        row.update(r)
        row["n_addr"] = int(n_addr[i])
        row["edge"] = edge
        row["flight_date"] = date
        row["ms"] = round(1000 * (time.perf_counter() - t0), 1)
        row["ver"] = VERSION
        rows.append(row)
    return rows


COLUMNS = ["bid", "flight", "tile", "x", "y", "lat", "lon", "plan_m2", "roof_plan_m2", "sloped_m2", "squares",
           "pitch_deg", "pitch12", "facets", "flat_share", "eave_m", "ridge_m", "storeys", "pts", "dens", "fit_pct",
           "tree_flag", "n_addr", "conf", "why",
           # extras (not in the contract, safe to ignore)
           "hidden_share", "veg_share", "over_share", "bare_share", "overhang_m", "slope_factor", "n_planes",
           "ring_cover", "ring_outer", "last_share", "strips", "coreg", "strip_shift_m", "edge", "flight_date", "ms", "ver"]


def rows_to_frame(rows):
    import pandas as pd
    df = pd.DataFrame(rows, columns=COLUMNS)
    if len(df):
        df["facets"] = df["facets"].astype("int32"); df["pts"] = df["pts"].astype("int32")
        df["conf"] = df["conf"].astype("int8"); df["n_addr"] = df["n_addr"].astype("int32")
        df["tree_flag"] = df["tree_flag"].astype(bool); df["edge"] = df["edge"].astype("int8")
    return df


def measure_tile(tile, flight, bld, neighbours=True, prm=PRM, timing=None):
    """bld: DataFrame with columns bid, geometry (shapely, EPSG:2958), n_addr and optional
    boolean `measure` (default: n_addr >= 1 and 40 <= area <= 600). Returns a DataFrame."""
    polys = np.asarray(bld["geometry"], dtype=object)
    bids = list(bld["bid"]); n_addr = np.asarray(bld["n_addr"]).astype(int)
    if "measure" in bld:
        mm = np.asarray(bld["measure"]).astype(bool)
    else:
        area = shapely.area(polys)
        mm = (n_addr >= 1) & (area >= 40) & (area <= 600)
    strips = edge_strips(tile, polys[mm]) if neighbours else []
    tp, missing = load_tile_points(tile, flight, strips=strips, timing=timing)
    if not neighbours:
        ex, ey = tile_origin(tile)
        missing = [tile_name(ex + 1000 * dx, ey + 1000 * dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    t0 = time.time()
    rows = measure_buildings(tp, tile, flight, bids, polys, n_addr, mm, missing_neighbours=missing, prm=prm)
    if timing is not None:
        timing["measure_s"] = round(time.time() - t0, 2)
    return rows_to_frame(rows)
