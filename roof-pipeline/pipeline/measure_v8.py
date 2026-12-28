#!/usr/bin/env python3
"""measure_v8.py - roof measurement, version 8: the roof's extent comes from the LiDAR points.

Same interface and output columns as measure.py (version 7, frozen) plus a few new columns;
`ver` = 8.  Works on GTA2015, York_2019 and GTA_2023 (whose building class, 6, is used).
The footprint only says WHICH building is meant.  It is used to find the roof (0), to choose the
roof's facets (3), to cut a roof plane that runs on over an attached neighbour (3) and to fill
roof hidden under a tree crown (5).  Its area and its edges are not in the number.

Method per house (deterministic):
  0. Register.  The open footprints sit up to 2 m away from the roofs in the LiDAR (Leaside:
     0.5 m west, 1.9 m north, the same in all three flights).  Each footprint is slid (at most
     3 m, 0.25 m steps) to where it covers the most raised solid returns and the least bare
     ground; the answer must agree with the neighbourhood's median shift within 1.25 m, else the
     neighbourhood's shift is used.  Everything below uses the slid footprint.
  1. Points in a 3 m window around the footprint, more than 1.8 m above ground.  Points lying more
     than 1 m on a neighbouring footprint's side of the line half-way between the two footprints
     are left out before fitting (they can only be the neighbour's).
  2. Planes: exactly version 7 (per flight line, co-register the lines, refit pooled); the code
     is imported from measure.py.  Hypothesis patches sit on an absolute grid.
  3. Facets = connected pieces of a plane on an ABSOLUTE 0.5 m raster (so a moved footprint sees
     the same cells).  A facet is the house's when
        - at least half of its points lie inside the footprint (seed), or
        - it continues the accepted roof surface (touches it in plan AND height), most of its
          points are nearer this footprint than any other, and it looks like roof: not low,
          mostly last returns, tight plane, little clutter; with a building class in the data
          (GTA_2023) instead: mostly building-class points.
     A facet that covers real parts of this footprint AND of a neighbour's (semi, row house:
     one plane over both) is cut at the line half-way between the two footprints.
  4. Area, from the roof's own returns on a 0.125 m raster:
        inside  every cell belongs to the roof return nearest to it; the cells of returns that
                are surrounded by other roof returns are plain geometry - exact whatever the
                point density, scan pattern or overlap of flight lines;
        rim     the outermost returns are counted: each stands for the area a return stands for
                just inside it (local density); a pulse that clipped the edge (a roof return
                followed by a lower return of the same pulse) counts half - it lies on the edge.
     sloped_m2 = sum over planes of plan area / cos(pitch).  Ground and wall returns are not
     used to place the edge: beams are slanted, so where a missed pulse landed says little about
     where it passed the roof's level.
  5. Hidden roof: enclosed holes without ground returns are roof; footprint cells under returns
     above the roof (tree crowns), without roof or ground returns, are roof.  Only here does the
     footprint's outline still enter the number (tree_flag houses).
`sloped_m2` has the same meaning as in version 7: surface area of the roof planes to the drip
edge, without waste.  New columns: ring_share (share of the area that was counted, not traced),
fill_m2 (hidden roof added), shared (planes cut at a party line), border_pts and ext_m (how far the
roof runs past the footprint), nb_dist (nearest other footprint, m), roof_pts, bldg_share,
nonlast_roof, reg_dx / reg_dy / reg_q / reg_how (the slide of step 0).  Checks and numbers: V8.md.
"""
import zlib
import os, math, time, tempfile
import numpy as np
import shapely
from shapely import STRtree
from scipy import ndimage
from scipy.spatial import cKDTree

import measure as M7
from measure import (TilePoints, tile_origin, tile_name, tile_index, segment_planes, storeys_from,
                     _http_get, _las_arrays, _fit, _wmedian, _S8, rows_to_frame as _rows_to_frame7)

JOB1 = M7.JOB1
VERSION = 8

PRM = dict(M7.PRM)
PRM.update(
    halo=3.0,          # m search window outside the footprint
    deep=1.0,          # m beyond the half-way line to a neighbour: points dropped before fitting
    share_in=0.3,      # m inside a footprint for a point to count as "really on it" (shared planes)
    low_out=2.2,       # m above ground: facets mostly outside the footprint must be at least this high
    border=0.4,        # m band at the window limit; roof points there = roof runs on past the window
    grid=0.125,        # m: fine raster the area is worked out on
    cap_k=0.5,         # the roof raster reaches cap_k / sqrt(density) past its returns (0.17 m at 9 points/m2)
    cap_min=0.12, cap_max=0.40,
    close_r=0.5,       # m: gaps between scan lines narrower than twice this are closed
    s_deep=0.6,        # m: clipped pulses further inside the roof than this are ordinary returns
    ring_box=1.0,      # m: half-size of the box the local density is taken from
    w_straddle=0.5,    # a roof return followed by a lower return of the same pulse: the pulse clipped the edge
    out_last=0.8,      # facets outside the footprint: share of last returns at least this
    out_rms=0.05,      # ... plane residual (m) at most this
    purity=0.25,       # facets outside the footprint: at most this share of off-plane points in their cells
    touch_dz=0.5,      # m: ... and, for facets outside the footprint, this close in height
    touch=0.45,        # m: a facet touches the roof when its points come this close to roof points
    reg_max=3.0,       # m: footprints are slid at most this far to find their roof
    reg_step=0.25,     # m
    reg_tol=0.02,      # plateau = shifts scoring within this share of the footprint of the best
    reg_dev=1.25,      # m: allowed deviation from the neighbourhood's median shift
)
_S4 = ndimage.generate_binary_structure(2, 1)
_DISCS = {}


def _disc(r):
    if r not in _DISCS:
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        _DISCS[r] = (xx * xx + yy * yy) <= r * r + 1
    return _DISCS[r]
BLDG_BIT = 1 << 20
HEAVY_BYTES = 300e6   # tiles above this size are thinned on reading (see load_tile_points)


# ----------------------------------------------------------------------------- points
def _pack(a):
    """Keep the building class (6) through TilePoints' sort by hiding it in the flight-line id."""
    x, y, z, cls, rn, nr, src = a
    return x, y, z, cls, rn, nr, src.astype(np.int32) + (cls == 6) * BLDG_BIT


def _unpack(tp):
    s = np.asarray(tp.src)
    tp.bldg = s >= BLDG_BIT
    tp.src = (s & (BLDG_BIT - 1)).astype(np.uint16)
    tp.has_bldg = bool(tp.bldg.mean() > 0.01) if len(s) else False
    return tp


def load_tile_points(tile, flight, strips=None, tmpdir=None, timing=None):
    """As measure.load_tile_points, but the result also has .bldg (class 6) and .has_bldg."""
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
        if nbytes > HEAVY_BYTES:
            # A tile flown twice over (about 50 points per m2) needs over 10 GB decoded whole. Read it in
            # pieces and keep a random share of the points, down to the density of an ordinary tile.
            keep = HEAVY_BYTES * 0.85 / nbytes
            rs = np.random.RandomState(zlib.crc32(("%s|%s" % (flight, tile)).encode()) & 0x7fffffff)
            parts = []
            with laspy.open(tmp, laz_backend=laspy.LazBackend.Lazrs) as rd:
                for chunk in rd.chunk_iterator(3_000_000):
                    a = _pack(_las_arrays(chunk))
                    m = rs.random_sample(len(a[0])) < keep
                    parts.append(tuple(np.ascontiguousarray(v[m]) for v in a))
                    del a, chunk
            arrs = [tuple(np.concatenate([q[i] for q in parts]) for i in range(7))]
            del parts
            if timing is not None:
                timing["thinned_to"] = round(keep, 2)
        else:
            las = laspy.read(tmp, laz_backend=laspy.LazBackend.Lazrs)
            arrs = [_pack(_las_arrays(las))]
            del las
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    t2 = time.time()
    ex, ey = tile_origin(tile)
    missing = []

    def strip(job):
        nt, (x0, y0, x1, y1) = job
        if (flight, nt) not in idx:
            return nt, None
        for k in range(3):
            try:
                with laspy.CopcReader.open(idx[(flight, nt)][0]) as rd:
                    q = rd.query(Bounds(mins=np.array([x0, y0]), maxs=np.array([x1, y1])))
                a = _pack(_las_arrays(q))
                m = (a[0] >= x0) & (a[0] <= x1) & (a[1] >= y0) & (a[1] <= y1)
                return nt, tuple(v[m] for v in a)
            except Exception:
                time.sleep(1 + 2 * k)
        return nt, None
    if strips:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(min(4, len(strips))) as pool:
            for nt, a in pool.map(strip, strips):
                if a is None:
                    missing.append(nt)
                else:
                    arrs.append(a)
    t3 = time.time()
    cat = [np.concatenate([a[i] for a in arrs]) if len(arrs) > 1 else arrs[0][i] for i in range(7)]
    del arrs
    tp = _unpack(TilePoints(*cat, bounds=(ex, ey, ex + 1000.0, ey + 1000.0)))
    if timing is not None:
        timing.update(download_s=round(t1 - t0, 2), decode_s=round(t2 - t1, 2), strips_s=round(t3 - t2, 2),
                      index_s=round(time.time() - t3, 2), mb=round(nbytes / 1e6, 1), points=int(tp.n))
    return tp, missing


def load_window_points(tile, flight, box):
    import laspy
    from laspy.copc import Bounds
    url = tile_index()[(flight, tile)][0]
    with laspy.CopcReader.open(url) as rd:
        q = rd.query(Bounds(mins=np.array(box[:2], float), maxs=np.array(box[2:], float)))
    return _unpack(TilePoints(*_pack(_las_arrays(q)), bounds=tuple(box)))


def points_from_arrays(x, y, z, cls, rn, nr, src, bounds):
    """TilePoints for version 8 from plain arrays (synthetic tests)."""
    return _unpack(TilePoints(*_pack((np.asarray(x, float), np.asarray(y, float), np.asarray(z, float), np.asarray(cls, np.uint8),
                                      np.asarray(rn, np.uint8), np.asarray(nr, np.uint8), np.asarray(src, np.uint16))), bounds=bounds))


# ----------------------------------------------------------------------------- geometry helpers
def _sdist(poly, pts):
    """Signed distance of point geometries to a polygon: negative inside."""
    d = shapely.distance(poly, pts)
    ins = d == 0
    if ins.any():
        d[ins] = -shapely.distance(poly.boundary, pts[ins])
    return d


def _segment_house(Xs, Ys, Z, last, srcs, prm):
    """Version 7's plane segmentation of one house, verbatim (measure.measure_one, middle part):
    per flight line, co-register the lines on matching planes, re-segment pooled."""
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
        if len(us) > 1 and planes:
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
        else:
            minor = ~np.isin(sinv, major)
            if minor.any():
                mi = np.flatnonzero(minor)
                Rm = np.abs(P[:, 0:1] * Xs[mi] + P[:, 1:2] * Ys[mi] + P[:, 2:3] - Z[mi]) / np.sqrt(1 + P[:, 0:1] ** 2 + P[:, 1:2] ** 2)
                lab[mi] = np.where(Rm.min(0) <= 3 * prm["thr"], Rm.argmin(0), -1)
    return planes, lab, strip_of, pstrip, coreg, shift_max, len(major), len(us), Xs, Ys, Z


# ----------------------------------------------------------------------------- footprint registration
def register_one(poly, tp, prm=PRM):
    """Score of every shift of the footprint (within +-reg_max) against the points:
    +1 for each footprint cell on elevated solid returns (roof), -1 on bare ground.
    Returns (score map [ny, nx] float32, footprint cell count); shift of cell (j, i) is
    ((i - S) * step, (j - S) * step) with S = reg_max / step."""
    from scipy.signal import fftconvolve
    c = prm["reg_step"]; S = int(round(prm["reg_max"] / c))
    bx0, by0, bx1, by1 = poly.bounds
    pad = prm["reg_max"] + 2 * c
    x0, y0 = bx0 - pad, by0 - pad
    nx = int(math.ceil((bx1 + pad - x0) / c)); ny = int(math.ceil((by1 + pad - y0) / c))
    idx = tp.box(x0, y0, x0 + nx * c - 1e-6, y0 + ny * c - 1e-6)
    gz = tp.ground_z(bx0 - 1.5, by0 - 1.5, bx1 + 1.5, by1 + 1.5)
    if len(idx) < 30 or not np.isfinite(gz):
        return None, 0
    h = tp.z[idx].astype(np.float64) - gz
    jx = ((tp.x[idx] - x0) / c).astype(np.int64); jy = ((tp.y[idx] - y0) / c).astype(np.int64)
    if getattr(tp, "has_bldg", False):
        el = np.asarray(tp.bldg[idx]) & (h > prm["zmin"])
    else:
        el = (h > prm["zmin"]) & (h < prm["zmax"]) & np.asarray(tp.last[idx]) & ~np.asarray(tp.ground[idx])
    lo = h < 1.0
    E = np.zeros((ny, nx), bool); E[jy[el], jx[el]] = True
    G = np.zeros((ny, nx), bool); G[jy[lo], jx[lo]] = True
    E = ndimage.binary_dilation(E, _S8)
    G = ndimage.binary_dilation(G, _S8) & ~E
    V = E.astype(np.float32) - G.astype(np.float32)
    gyy, gxx = np.mgrid[0:ny, 0:nx]
    Mk = shapely.contains_xy(poly, x0 + (gxx.ravel() + 0.5) * c, y0 + (gyy.ravel() + 0.5) * c).reshape(ny, nx).astype(np.float32)
    n = int(Mk.sum())
    if n < 20:
        return None, 0
    full = fftconvolve(V, Mk[::-1, ::-1], mode="same")           # cross-correlation
    cy, cx = (ny - 1) // 2, (nx - 1) // 2                        # zero shift ('same' centring for a flipped kernel)
    if (ny % 2 == 0):
        cy += 1
    if (nx % 2 == 0):
        cx += 1
    return full[cy - S:cy + S + 1, cx - S:cx + S + 1].astype(np.float32), n


def _plateau(sc, n, prm, centre=None, radius=None):
    """Centre of the near-maximal region of a score map (optionally inside a disc).
    Returns (dx, dy, best score / n, plateau extent in m)."""
    c = prm["reg_step"]; S = (sc.shape[0] - 1) // 2
    jj, ii = np.mgrid[-S:S + 1, -S:S + 1]
    dx, dy = ii * c, jj * c
    ok = np.ones(sc.shape, bool)
    if centre is not None:
        ok = (dx - centre[0]) ** 2 + (dy - centre[1]) ** 2 <= radius * radius
        if not ok.any():
            return centre[0], centre[1], 0.0, 0.0
    best = float(sc[ok].max())
    pl = ok & (sc >= best - prm["reg_tol"] * n)
    L, nl = ndimage.label(pl, structure=_S8)
    if nl > 1:                                   # keep the piece that holds the maximum
        j, i = np.unravel_index(np.argmax(np.where(ok, sc, -np.inf)), sc.shape)
        pl = L == L[j, i]
    ext = max(float(dx[pl].max() - dx[pl].min()), float(dy[pl].max() - dy[pl].min()))
    return float(dx[pl].mean()), float(dy[pl].mean()), best / n, ext


def register_footprints(tp, polys, todo, prm=PRM):
    """Where does each footprint's roof actually sit?  Open-data footprints are often 1-2 m off
    the LiDAR roof (traced from imagery in which buildings lean).  Pass 1: every footprint slides
    over the points on its own.  Pass 2: each footprint may deviate at most reg_dev metres from
    the median shift of its well-determined neighbours, which fixes the directions its own roof
    cannot decide (along a row of attached houses) and keeps it off a neighbour's roof.
    Returns {index: (dx, dy, score, how)}; how: 2 own roof, 1 neighbourhood shift only, 0 none."""
    from scipy.spatial import cKDTree
    maps = {}
    for i in todo:
        try:
            sc, n = register_one(polys[i], tp, prm)
        except Exception:
            sc, n = None, 0
        if sc is not None:
            maps[i] = (sc, n)
    good, gs = [], []
    for i, (sc, n) in maps.items():
        dx, dy, q, ext = _plateau(sc, n, prm)
        if q >= 0.7 and ext <= 1.5:
            good.append(i); gs.append((dx, dy))
    out = {}
    cen = lambda i: (polys[i].centroid.x, polys[i].centroid.y)
    own = dict(zip(good, gs))
    if len(good) >= 5:
        gxy = np.array([cen(i) for i in good]); gs = np.array(gs)
        kd = cKDTree(gxy)
        tile_med = np.median(gs, axis=0)
    for i in todo:
        how = 2
        if len(good) >= 5:
            d, nb = kd.query(cen(i), k=min(16, len(good)))
            nb = nb[(d < 250.0) & (d > 0.01)]
            prior = np.median(gs[nb], axis=0) if len(nb) >= 4 else tile_med
        elif i in own:                           # too few neighbours to ask: trust a clear own answer
            prior = np.array(own[i])
        else:
            prior = np.zeros(2); how = 0
        if i in maps:
            sc, n = maps[i]
            dx, dy, q, ext = _plateau(sc, n, prm, centre=prior, radius=prm["reg_dev"])
            if q >= 0.5:
                out[i] = (dx, dy, q, how if how else 2)
                continue
        out[i] = (float(prior[0]), float(prior[1]), 0.0, min(how, 1))
    return out


EMPTY = dict(M7.EMPTY)
EMPTY.update(ring_share=np.nan, fill_m2=np.nan, shared=0, border_pts=0, nb_dist=np.nan, roof_pts=0, bldg_share=np.nan,
             ext_m=np.nan, nonlast_roof=np.nan, reg_dx=np.nan, reg_dy=np.nan, reg_q=np.nan, reg_how=0)


# ----------------------------------------------------------------------------- one house
def measure_one(poly, tp, others=(), prm=PRM, detail=False):
    """Measure the roof that the footprint `poly` points at. `others` = neighbouring footprints."""
    r = dict(EMPTY)
    A = poly.area
    R = prm["halo"]
    hp = poly.buffer(R, quad_segs=4)
    x0, y0, x1, y1 = hp.bounds
    idx = tp.box(x0, y0, x1, y1)
    bx0, by0, bx1, by1 = poly.bounds
    gz = tp.ground_z(bx0 - 1.5, by0 - 1.5, bx1 + 1.5, by1 + 1.5)
    if len(others):
        r["nb_dist"] = round(float(min(shapely.distance(poly, o) for o in others)), 2)
    if len(idx) == 0 or not np.isfinite(gz):
        r["why"] = "no lidar points" if len(idx) == 0 else "no ground reference"
        return r
    x, y = tp.x[idx], tp.y[idx]
    inH = shapely.contains_xy(hp, x, y)
    idx, x, y = idx[inH], x[inH], y[inH]
    h = tp.z[idx].astype(np.float64) - gz
    pts = shapely.points(x, y)
    sd = _sdist(poly, pts)                       # signed distance to this footprint
    so = np.full(len(x), np.inf)                 # ... to the nearest other footprint
    for o in others:
        ox0, oy0, ox1, oy1 = o.bounds
        m = (x > ox0 - R) & (x < ox1 + R) & (y > oy0 - R) & (y < oy1 + R)
        if m.any():
            so[m] = np.minimum(so[m], _sdist(o, pts[m]))
    inF = sd < 0
    terr = sd <= so                              # this footprint's side of the half-way line
    is_high = (h > prm["zmin"]) & (h < prm["zmax"]) & ~np.asarray(tp.ground[idx])
    high = is_high & (so > sd - prm["deep"])
    nF = int((is_high & inF & (terr | (so >= 0))).sum())
    r["pts"] = nF
    r["dens"] = round(nF / A, 2)
    if nF < prm["min_roof_pts"]:
        r["why"] = "too few roof points"
        return r
    hi = np.flatnonzero(high)
    Z = h[hi].copy()
    last = np.asarray(tp.last[idx[hi]])
    F = inF[hi]; sdh = sd[hi]; soh = so[hi]; T = terr[hi]
    has_b = bool(getattr(tp, "has_bldg", False))
    B = np.asarray(tp.bldg[idx[hi]]) if has_b else None
    g = prm["patch"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    oxg, oyg = math.floor(cx / g) * g, math.floor(cy / g) * g
    planes, lab, strip_of, pstrip, coreg, shift_max, n_major, n_src, Xs, Ys, Z = _segment_house(
        x[hi] - oxg, y[hi] - oyg, Z, last, np.asarray(tp.src[idx[hi]]), prm)
    X = Xs + oxg; Y = Ys + oyg
    K = len(planes)
    r["strips"] = n_major; r["coreg"] = coreg; r["strip_shift_m"] = round(shift_max, 2)
    # absolute 0.5 m raster (two spare cells all round)
    c = prm["cell"]
    gx0 = math.floor(x0 / c) - 3; gy0 = math.floor(y0 / c) - 3
    nxc = math.floor(x1 / c) - gx0 + 4; nyc = math.floor(y1 / c) - gy0 + 4
    jx = np.clip(np.floor(X / c).astype(np.int64) - gx0, 0, nxc - 1)
    jy = np.clip(np.floor(Y / c).astype(np.int64) - gy0, 0, nyc - 1)
    # ---- facets and which of them are this house's roof
    mine = np.zeros(len(Z), bool)
    fac = []                                     # [plane, point indices, seed?, candidate?]
    n_shared = 0
    deep_me = sdh < -prm["share_in"]; deep_o = soh < -prm["share_in"]
    allc = np.zeros((nyc, nxc)); np.add.at(allc, (jy, jx), 1.0)             # all elevated points per cell
    resc = np.zeros((nyc, nxc)); np.add.at(resc, (jy[lab < 0], jx[lab < 0]), 1.0)   # ... of which on no plane
    for k in range(K):
        m = np.flatnonzero((lab == k) & (strip_of == pstrip[k]))
        if len(m) == 0:
            continue
        gm = np.zeros((nyc, nxc), bool)
        gm[jy[m], jx[m]] = True
        L, nl = ndimage.label(ndimage.binary_dilation(gm, _S8), structure=_S8)
        pl = L[jy[m], jx[m]]
        for q in range(1, nl + 1):
            ii = m[pl == q]
            n = len(ii)
            if n < 8:
                continue
            if deep_o[ii].sum() >= max(8, 0.05 * n) and deep_me[ii].sum() >= 8:
                ii = ii[T[ii]]                   # one plane over two footprints: cut at the half-way line
                n = len(ii)
                n_shared += 1
                if n < 8:
                    continue
            elif T[ii].sum() < 0.5 * n:
                continue                         # a neighbour's facet
            n_in = int(F[ii].sum())
            seed = n_in >= 0.5 * n
            ok = True
            outside = not seed
            if outside:
                # a facet mostly outside the footprint: a roof part the map missed, or a car, hedge,
                # tree crown, carport, neighbour's shed.  Thresholds from GTA_2023, where the
                # building class tells roof from the rest (V8.md).
                if np.percentile(Z[ii], 10) < prm["low_out"]:
                    ok = False
                elif has_b:
                    ok = B[ii].mean() >= 0.5
                else:
                    cells = np.unique(jy[ii] * nxc + jx[ii]); pk = planes[k]
                    rr = (pk[0] * Xs[ii] + pk[1] * Ys[ii] + pk[2] - Z[ii]) / math.sqrt(1 + pk[0] ** 2 + pk[1] ** 2)
                    ok = (n >= 12 and last[ii].mean() >= prm["out_last"] and float(np.sqrt((rr ** 2).mean())) <= prm["out_rms"]
                          and resc.ravel()[cells].sum() <= prm["purity"] * allc.ravel()[cells].sum())
            if ok:
                fac.append([k, ii, seed, n, outside])
    todo = []
    for f in fac:
        if f[2]:
            mine[f[1]] = True
        else:
            todo.append(f)
    comp = [(f[0], f[3]) for f in fac if f[2]]
    # Other facets (less than half inside the footprint) join when they continue the roof SURFACE:
    # several of their points lie within one point spacing in plan, and half a metre in height,
    # of accepted points.  A lower roof that merely abuts, mostly outside the footprint, is
    # another structure (carport, flat-roofed side garage, shed, the neighbour's).
    changed = bool(todo) and mine.any()
    while changed:
        changed = False
        mi = np.flatnonzero(mine)
        kd = cKDTree(np.c_[X[mi], Y[mi]])
        rest = []
        for f in todo:
            ii = f[1]
            d, j = kd.query(np.c_[X[ii], Y[ii]], k=4, distance_upper_bound=prm["touch"])
            near = np.isfinite(d)
            if f[4]:
                dz = np.abs(Z[mi[np.minimum(j, len(mi) - 1)]] - Z[ii][:, None])
                near &= dz < prm["touch_dz"]
            if int(near.any(1).sum()) >= max(5, 0.04 * len(ii)):
                mine[ii] = True; comp.append((f[0], f[3])); changed = True
            else:
                rest.append(f)
        todo = rest
    N = int(mine.sum())
    n_in = int((mine & F).sum())
    r["fit_pct"] = round(100.0 * n_in / max(nF, 1), 1)
    r["n_planes"] = len(set(k for k, _ in comp))
    r["roof_pts"] = N
    r["shared"] = n_shared
    if n_in < prm["min_roof_pts"] // 2 or not comp:
        r["why"] = "no roof planes found"
        r["tree_flag"] = bool(last[F].mean() < 0.7) if F.any() else False
        return r
    # ---- coarse raster (0.5 m): flags and the rough point density
    cnt = np.zeros((nyc, nxc)); np.add.at(cnt, (jy[mine], jx[mine]), 1.0)
    roofm = cnt > 0
    lowsel = ~is_high & terr
    lowm = np.zeros((nyc, nxc), bool)
    lowm[np.clip(np.floor(y[lowsel] / c).astype(np.int64) - gy0, 0, nyc - 1), np.clip(np.floor(x[lowsel] / c).astype(np.int64) - gx0, 0, nxc - 1)] = True
    rho = N / (float(ndimage.binary_closing(roofm, _S8).sum()) * c * c)
    a = np.array([p[0] for p in planes]); b = np.array([p[1] for p in planes])
    slope = np.sqrt(a * a + b * b)
    sec = np.sqrt(1 + slope * slope)
    pitch = np.degrees(np.arctan(slope))
    npl = np.bincount(lab[mine], minlength=K).astype(np.float64)
    # ---- heights
    lows, wts = [], []
    for k in range(K):
        if npl[k] >= 0.05 * N:
            lows.append(np.percentile(Z[mine & (lab == k)], 5)); wts.append(npl[k])
    eave = _wmedian(np.array(lows), np.array(wts)) if lows else float(np.percentile(Z[mine], 5))
    zlow = min(lows) if lows else eave
    ridge = float(np.percentile(Z[mine], 99.5))
    # ---- THE AREA, from the roof's own returns on a fine raster (no footprint, no ground returns)
    #  inside : every cell belongs to the return nearest to it; the cells of returns that are
    #           surrounded by other roof returns are plain geometry, whatever the point density,
    #           scan pattern or overlap of flight lines;
    #  rim    : the outermost returns (their cells reach the outside) are COUNTED: each stands for
    #           the area a return stands for just inside it (local density).  A pulse that clipped
    #           the edge (a roof return followed by a lower return) lies on the edge, half on the
    #           roof on average: it counts w_straddle.  Without this, dense flights with wide
    #           beams read larger than sparse ones;
    #  hidden : enclosed holes without ground returns, and footprint cells under tree crowns,
    #           are roof.
    # Where missed pulses landed is NOT used: beams are slanted, so a ground or wall return says
    # little about where the pulse passed the roof's level (walls under the eaves would pull the
    # edge inwards).
    gf = prm["grid"]
    r_cap = min(max(prm["cap_k"] / math.sqrt(max(rho, 0.5)), prm["cap_min"]), prm["cap_max"])
    mg = int(math.ceil((r_cap + prm["close_r"]) / gf)) + 3
    xm, ym = X[mine], Y[mine]
    fx0 = math.floor(xm.min() / gf) - mg; fy0 = math.floor(ym.min() / gf) - mg
    nxf = math.floor(xm.max() / gf) - fx0 + mg + 1; nyf = math.floor(ym.max() / gf) - fy0 + mg + 1
    ncell = nxf * nyf

    def fcell(u, v, clip=False):
        ix = np.floor(u / gf).astype(np.int64) - fx0; iy = np.floor(v / gf).astype(np.int64) - fy0
        if clip:
            ok = (ix >= 0) & (ix < nxf) & (iy >= 0) & (iy < nyf)
            return iy[ok] * nxf + ix[ok]
        return iy * nxf + ix

    cr = fcell(xm, ym); lm = last[mine]
    nP = np.bincount(cr[lm], minlength=ncell).reshape(nyf, nxf).astype(np.float64)
    nS = np.bincount(cr[~lm], minlength=ncell).reshape(nyf, nxf).astype(np.float64)
    Rm = (nP + nS) > 0
    Lk = np.zeros(ncell, np.int32); Lk[cr] = lab[mine]
    dR, ind = ndimage.distance_transform_edt(~Rm, return_indices=True)
    flab = ind[0] * nxf + ind[1]
    # the roof's raster: within r_cap of a return, gaps up to 2 x close_r closed
    M = ndimage.distance_transform_edt(dR * gf <= r_cap + prm["close_r"]) * gf > prm["close_r"]
    Lf = np.zeros(ncell, bool); Lf[fcell(x[lowsel], y[lowsel], True)] = True; Lf = Lf.reshape(nyf, nxf)
    Lo, no = ndimage.label(~M, structure=_S4)
    hol = np.zeros((nyf, nxf), bool)
    if no > 1:
        out_l = np.unique(np.concatenate([Lo[0], Lo[-1], Lo[:, 0], Lo[:, -1], Lo[Lf & ~M]]))   # open to the outside, or ground seen
        hol = (Lo > 0) & ~np.isin(Lo, out_l)
    res_i = np.flatnonzero(~mine)
    can_i = res_i[Z[res_i] > zlow + 0.5]         # returns above the roof that are not roof: tree crowns
    if has_b:
        can_i = can_i[~B[can_i]]
    if len(can_i) >= 5:
        Km = np.zeros(ncell, bool); Km[fcell(X[can_i], Y[can_i], True)] = True; Km = Km.reshape(nyf, nxf)
        hidf = ~M & ~hol & ndimage.binary_dilation(Km, _disc(int(round(0.5 / gf))))
        if hidf.any() and Lf.any():
            hidf &= ~ndimage.binary_dilation(Lf, _disc(int(round(0.3 / gf))))
        if hidf.any():
            fyy, fxx = np.nonzero(hidf)
            inq = shapely.contains_xy(poly, (fxx + fx0 + 0.5) * gf, (fyy + fy0 + 0.5) * gf)
            for o in others:
                if inq.any() and shapely.intersects(o, poly):
                    inq &= ~shapely.contains_xy(o, (fxx + fx0 + 0.5) * gf, (fyy + fy0 + 0.5) * gf)
            hidf[fyy[~inq], fxx[~inq]] = False
            if hidf.any():
                Lc, nc = ndimage.label(hidf, structure=_S8)
                sz = np.bincount(Lc.ravel(), minlength=nc + 1); sz[0] = 0
                hol |= (sz >= 1.0 / (gf * gf))[Lc]       # pieces of at least 1 m2
    Mh = M | hol
    ringc = ndimage.binary_dilation(Mh, _S8) & ~Mh
    isE = np.zeros(ncell, bool); isE[flab[ringc]] = True
    isE = isE.reshape(nyf, nxf) & Rm
    if nS.any():                                 # clipped pulses near the edge are counted wherever they are
        isE |= (nS > 0) & ~(ndimage.distance_transform_edt(Mh) * gf > prm["s_deep"])
    inner = Mh & ~isE.ravel()[flab]
    n_int = np.where(isE, 0.0, nP + nS)
    tot_n = float(n_int.sum()); tot_c = float(inner.sum())
    a_glob = tot_c / tot_n if tot_n >= 30 else 1.0 / (rho * gf * gf)
    kb = 2 * int(round(prm["ring_box"] / gf)) + 1
    cn = ndimage.uniform_filter(n_int, size=kb, mode="constant") * kb * kb
    ca = ndimage.uniform_filter(inner.astype(np.float64), size=kb, mode="constant") * kb * kb
    ey, ex = np.nonzero(isE)
    ab = np.where(cn[ey, ex] >= 8, ca[ey, ex] / np.maximum(cn[ey, ex], 1e-9), a_glob)
    thin = cn[ey, ex] < 8
    if thin.any():                               # too few returns in the box (sparse half of a roof under a
        kb2 = 2 * int(round(2 * prm["ring_box"] / gf)) + 1      # swath edge): a box twice as wide before the roof's average
        cn2 = ndimage.uniform_filter(n_int, size=kb2, mode="constant")[ey[thin], ex[thin]] * kb2 * kb2
        ca2 = ndimage.uniform_filter(inner.astype(np.float64), size=kb2, mode="constant")[ey[thin], ex[thin]] * kb2 * kb2
        ab[thin] = np.where(cn2 >= 8, ca2 / np.maximum(cn2, 1e-9), a_glob)
    ab = np.clip(ab, 0.5 * a_glob, 2.0 * a_glob)
    wr = (nP[ey, ex] + prm["w_straddle"] * nS[ey, ex]) * ab
    fl = hol & ~inner
    ak = (np.bincount(Lk[flab[inner]], minlength=K)
          + np.bincount(Lk.reshape(nyf, nxf)[ey, ex], weights=wr, minlength=K)
          + np.bincount(Lk[flab[fl]], minlength=K)) * gf * gf        # plan m2 per plane
    roof_plan = float(ak.sum())
    if roof_plan <= 0:
        r["why"] = "no roof planes found"
        return r
    ring_share = float(wr.sum()) * gf * gf / roof_plan
    fill = float(hol.sum()) * gf * gf
    sloped = float((ak * sec).sum())
    w = ak / roof_plan
    # ---- flags (as version 7, on the 0.5 m raster)
    gyy, gxx = np.mgrid[0:nyc, 0:nxc]
    ccx = (gxx.ravel() + gx0 + 0.5) * c; ccy = (gyy.ravel() + gy0 + 0.5) * c
    cellF = shapely.contains_xy(poly, ccx, ccy).reshape(nyc, nxc)
    for o in others:
        if shapely.intersects(o, poly):
            cellF &= ~shapely.contains_xy(o, ccx, ccy).reshape(nyc, nxc)
    nFc = max(int(cellF.sum()), 1)
    resm = np.zeros((nyc, nxc), bool); resm[jy[res_i], jx[res_i]] = True
    resm = ndimage.binary_dilation(resm, _S8)
    seen = ndimage.binary_dilation(roofm, _S8)
    hidden = cellF & ~seen
    hidden_share = hidden.sum() / nFc
    veg_share = (hidden & resm).sum() / nFc
    bare_share = (hidden & ~resm & lowm).sum() / nFc
    top = np.full((nyc, nxc), -np.inf)
    np.maximum.at(top, (jy[mine], jx[mine]), Z[mine])
    top = ndimage.grey_dilation(top, footprint=_S8)
    rF = res_i[F[res_i]]
    over_share = float((Z[rF] > top[jy[rF], jx[rF]] + 0.7).sum()) / max(nF, 1)
    nonlast_share = 1.0 - float(last[F].mean())
    tree = bool(veg_share >= 0.06 or over_share >= 0.08 or (hidden_share >= 0.15 and nonlast_share > 0.25))
    flat = pitch < 10.0
    flat_share = float(w[flat].sum())
    use = (flat if flat_share > 0.5 else ~flat) & (npl > 0)
    dom = _wmedian(pitch[use], npl[use])
    # facets: connected plane pieces of at least 6 m2 and 8 % of the roof, on the best flight line
    n_strip = np.bincount(pstrip, weights=npl, minlength=max(n_src, 1))
    best = int(np.argmax(n_strip))
    min_f = max(6.0, 0.08 * roof_plan) * n_strip[best] / roof_plan
    facets = sum(1 for k, n in comp if pstrip[k] == best and n >= min_f)
    # how far the roof reaches past the footprint, and whether it hits the window limit
    sdm = sdh[mine]
    n_border = int((sdm > R - prm["border"]).sum())
    ext = float(np.percentile(sdm, 99)) if len(sdm) else float("nan")
    per = poly.length
    r.update(
        roof_plan_m2=round(roof_plan, 1), sloped_m2=round(sloped, 1), squares=round(sloped * 10.7639 / 100.0, 2),
        pitch_deg=round(dom, 1), pitch12=round(12 * math.tan(math.radians(dom)), 1), facets=int(max(facets, 1)),
        flat_share=round(flat_share, 3), eave_m=round(eave, 2), ridge_m=round(ridge, 2),
        storeys=storeys_from(eave, ridge, dom), tree_flag=tree, hidden_share=round(float(hidden_share), 3),
        veg_share=round(float(veg_share), 3), over_share=round(over_share, 3), bare_share=round(float(bare_share), 3),
        overhang_m=round((roof_plan - A) / max(per, 1.0), 2), slope_factor=round(sloped / roof_plan, 4),
        last_share=round(1 - nonlast_share, 3), fill_m2=round(fill, 1), ring_share=round(ring_share, 3),
        border_pts=n_border, ext_m=round(ext, 2), nonlast_roof=round(float(1.0 - last[mine].mean()), 3),
        bldg_share=round(float(B[mine].mean()), 3) if has_b else np.nan)
    why = []
    conf = 1
    if r["dens"] < 2.0:
        conf = 0; why.append("sparse points")
    if r["fit_pct"] < 60:
        conf = 0; why.append("roof not planar or obscured")
    if hidden_share > 0.35:
        conf = 0; why.append("roof mostly hidden")
    ratio = roof_plan / A
    if ratio < 0.70 or bare_share > 0.20:
        conf = 0; why.append("footprint larger than roof")
    if n_border >= max(6, 0.01 * N) or ratio > 1.8:
        conf = 0; why.append("roof extends past footprint")
    if ring_share > 0.6:
        conf = 0; why.append("roof too narrow to measure")
    if tree:
        why.append("trees over roof")
    r["conf"] = conf
    r["why"] = "; ".join(why)
    if detail:
        r["_detail"] = dict(X=X, Y=Y, Z=Z, lab=lab, planes=planes, F=F, mine=mine, rho=rho, sd=sdh, so=soh, last=last,
                            M=Mh, inner=inner, ring=isE, hol=hol, fx0=fx0, fy0=fy0, gf=gf, r_cap=r_cap)
    return r


# ----------------------------------------------------------------------------- one tile
def edge_strips(tile, polys, halo=PRM["halo"] + PRM["reg_max"], pad=2.0):
    """Strips of the neighbouring tiles needed by buildings at the edge (the window around a
    footprint is its halo plus the distance the footprint may be slid to its roof)."""
    return M7.edge_strips(tile, polys, halo=halo, pad=pad)


def measure_buildings(tp, tile, flight, bids, polys, n_addr, measure_mask=None, missing_neighbours=(),
                      protect_polys=None, prm=PRM):
    """Same contract as measure.measure_buildings (rows with ver = 8 and the extra columns)."""
    from pyproj import Transformer
    from shapely.affinity import translate
    n = len(polys)
    polys = np.asarray(polys, dtype=object)
    if measure_mask is None:
        measure_mask = np.ones(n, bool)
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
    hh = prm["halo"]
    t_reg = time.perf_counter()
    reg = register_footprints(tp, polys, todo, prm) if prm.get("reg_max", 0) > 0 else {}
    moved = {i: translate(polys[i], reg[i][0], reg[i][1]) for i in reg}        # footprints where their roofs are
    t_reg = 1000 * (time.perf_counter() - t_reg) / max(len(todo), 1)
    for j, i in enumerate(todo):
        p = polys[i]
        t0 = time.perf_counter()
        s = reg.get(i, (0.0, 0.0, 0.0, 0))
        pm = moved.get(i, p)
        near = tree.query(pm, predicate="dwithin", distance=hh + prm.get("reg_max", 0))
        others = []
        for k in near:
            if k == i:
                continue
            o = moved[k] if k in moved else translate(prot[k], s[0], s[1])    # unmeasured neighbours move with this house
            if shapely.dwithin(o, pm, hh):
                others.append(o)
        try:
            r = measure_one(pm, tp, others, prm)
        except Exception as e:  # one bad polygon must not kill the tile
            r = dict(EMPTY); r["why"] = "error: %s" % (str(e)[:60])
        r["reg_dx"] = round(s[0], 2); r["reg_dy"] = round(s[1], 2); r["reg_q"] = round(s[2], 3); r["reg_how"] = int(s[3])
        x0, y0, x1, y1 = p.bounds
        x0 = min(x0, x0 + s[0]); x1 = max(x1, x1 + s[0]); y0 = min(y0, y0 + s[1]); y1 = max(y1, y1 + s[1])   # where it was looked for
        edge = 0
        if x0 - hh < ex or y0 - hh < ey or x1 + hh > ex + 1000 or y1 + hh > ey + 1000:
            edge = 1
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if (dx or dy):
                        tx0, ty0 = ex + 1000 * dx, ey + 1000 * dy
                        if min(x1 + hh, tx0 + 1000) > max(x0 - hh, tx0) and min(y1 + hh, ty0 + 1000) > max(y0 - hh, ty0):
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
        row["ms"] = round(1000 * (time.perf_counter() - t0) + t_reg, 1)
        row["ver"] = VERSION
        rows.append(row)
    return rows


NEW_COLUMNS = ["ring_share", "fill_m2", "shared", "border_pts", "nb_dist", "roof_pts", "bldg_share", "ext_m",
               "nonlast_roof", "reg_dx", "reg_dy", "reg_q", "reg_how"]
COLUMNS = list(M7.COLUMNS) + NEW_COLUMNS


def rows_to_frame(rows):
    import pandas as pd
    df = pd.DataFrame(rows, columns=COLUMNS)
    if len(df):
        df["facets"] = df["facets"].astype("int32"); df["pts"] = df["pts"].astype("int32")
        df["conf"] = df["conf"].astype("int8"); df["n_addr"] = df["n_addr"].astype("int32")
        df["tree_flag"] = df["tree_flag"].astype(bool); df["edge"] = df["edge"].astype("int8")
        df["shared"] = df["shared"].astype("int32"); df["border_pts"] = df["border_pts"].astype("int32")
        df["roof_pts"] = df["roof_pts"].astype("int32"); df["reg_how"] = df["reg_how"].astype("int8")
    return df


def measure_tile(tile, flight, bld, neighbours=True, prm=PRM, timing=None):
    """Same contract as measure.measure_tile."""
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
