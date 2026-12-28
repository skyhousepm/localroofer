#!/usr/bin/env python3
"""match_v2.py - address -> building assignment, version 2 (street frame, lateral gap, one assignment per municipality).

    python3 fetch_roads.py                 # once: Overture road segments -> raw/segments.parquet (7 s)
    python3 match_v2.py                    # -> ../data/addresses_v2.parquet, ../data/buildings_v2.parquet, ../data/match_v2_modes.json
                                           #    (about 3 minutes; memory peaks at 3.6 GB for some seconds in the Toronto step)
    python3 match_v2.py --cities Mississauga,Oakville --suffix _test --out-dir /some/dir   # a few municipalities only (the others keep version 1)
    python3 match_v2_report.py             # before / after table per municipality

It reads ../data/addresses.parquet and ../data/buildings.parquet (version 1, made by build.py + match.py) and never
writes to them.  The method and its tests are described in MATCH_V2.md.  In short:

  0. a point inside a footprint keeps that footprint (as in version 1) and counts towards its capacity;
  1. street frame of every other point: the nearest road segment that carries the address's own street name gives the
     direction of the street at the point and the side the point is on.  A point close to the centre line, or on the
     side where the other parity lives, takes the side its house-number parity has on that street (voted per street);
  2. candidates: main buildings within 30 m that are not across the street.  For each: distance, and the lateral gap =
     how far the point is, measured along the street, from the stretch of street the footprint occupies (0 = the
     footprint is straight behind the point);
  3. eligible when the lateral gap is at most LAT_MAX; cost = distance + ALPHA x lateral gap;
  4. one minimum-cost assignment for all points of a municipality together.  A footprint takes addresses up to its
     free capacity (1 for a detached house, 2 for a semi, one per 150 m2 otherwise, one per 60 m2 for terraces and
     apartment buildings) at no charge; every further address pays a penalty.  A point stays untied when no eligible
     candidate is left under the cost limit;
  5. an address beyond the free capacity stays only when the footprint is straight behind its point (gap <= 1 m) and
     within 15 m; otherwise it is untied;
  6. sheds and garages only when there is no main building within 15 m (as in version 1); isolated pairs (rural lots):
     an untied point with no other address within 40 m and an address-less footprint that are each other's nearest.

Municipalities where at least 60 % of the address points lie inside a footprint (Toronto, Brampton, Markham, ...) run
in "keep mode": the version-1 tie of an outside point stays unless its footprint is across the street or the point is
one address too many on a footprint that is not straight behind it; only the points set free that way and the points
version 1 left untied go through steps 2-6.
"""
import os, re, sys, json, time, argparse
import numpy as np, pandas as pd, shapely, pyarrow as pa, pyarrow.parquet as pq
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import min_weight_full_bipartite_matching

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data")
RAW = os.path.join(HERE, "raw")

P = dict(
    RX=30.0,        # candidate radius, metres (as version 1)
    R_NEAR=15.0,    # plain "nearest within" radius of version 1, used for points with no street frame and for sheds
    ALPHA=1.5,      # cost = distance + ALPHA x lateral gap
    LAT_MAX=10.0,   # eligible only when the lateral gap is at most this
    C_MAX=34.0,     # ... and cost (with the capacity penalty) at most this, else untied
    LAM=10.0,       # capacity penalty for an address beyond the footprint's free capacity (full value)
    A_FULL=150.0,   # per extra address: penalty LAM when the footprint has under A_FULL m2 for it, 0 from 2 x A_FULL
    SIDE_MIN=4.0,   # a point closer than this to the street centre line has no side of its own (taken from house-number parity)
    ISO_R=40.0,     # isolated pairs: radius
    PAR_R=12.0,     # a point within this distance of the centre line on the side where the other parity lives is moved (in thought) to its own parity's side
    INSIDE_KEEP=0.6,       # municipalities with at least this share of address points inside a footprint run in keep mode
    X_LAT=1.0, X_D=15.0,   # an address beyond the footprint's free capacity stays only when the footprint is straight behind the point (gap <= X_LAT) and within X_D
)
MINOR_CLASSES = ["garage", "garages", "shed", "outbuilding", "roof", "carport", "shelter", "hut", "greenhouse"]
HOW = np.array([None, "in", "near", "street", "far", "moved"], dtype=object)     # codes 0..5 ("moved" only for kept version-1 ties)

FULL = {"rd": "road", "st": "street", "ave": "avenue", "av": "avenue", "dr": "drive", "cres": "crescent", "cr": "crescent", "crt": "court", "ct": "court",
        "blvd": "boulevard", "pl": "place", "cir": "circle", "pky": "parkway", "pkwy": "parkway", "terr": "terrace", "gdns": "gardens", "hts": "heights",
        "sq": "square", "hwy": "highway", "siderd": "sideroad", "tline": "townline", "circt": "circuit", "ptway": "pathway", "crssng": "crossing",
        "landng": "landing", "pssge": "passage", "prom": "promenade", "prmnde": "promenade", "pk": "park", "pt": "point", "lanewy": "laneway",
        "drvway": "driveway", "conc": "concession", "pvt": "private", "wlkway": "walkway", "harbr": "harbour", "lkout": "lookout", "gteway": "gateway",
        "crnrs": "corners", "trnabt": "turnabout", "n": "north", "s": "south", "e": "east", "w": "west", "ne": "northeast", "nw": "northwest",
        "se": "southeast", "sw": "southwest", "mt": "mount", "ln": "lane", "trl": "trail", "grv": "grove", "ter": "terrace", "gdn": "garden"}


def norm_name(s):
    """'Airdrie RD' and 'Airdrie Road' -> 'airdrieroad' (street types and directions spelled out, punctuation dropped)."""
    if s is None or s != s:
        return ""
    tk = re.sub(r"[^a-z0-9 ]", "", str(s).lower().replace("-", " ").replace("saint ", "st ")).split()
    return "".join("st" if (w == "st" and i == 0) else FULL.get(w, w) for i, w in enumerate(tk))


DRIVE = {"residential", "tertiary", "secondary", "primary", "unclassified", "living_street", "trunk", "service", "unknown"}


def load_roads(path=None):
    """-> (DataFrame class, nn (normalised name), main (bool)), array of LineStrings in EPSG:2958."""
    from pyproj import Transformer
    fwd = Transformer.from_crs(4326, 2958, always_xy=True)
    t = pq.read_table(path or os.path.join(RAW, "segments.parquet")).to_pandas()
    t = t[t["class"].isin(DRIVE)].reset_index(drop=True)
    g = shapely.from_wkb(t.geometry.to_numpy())
    k = shapely.get_type_id(g) == 1
    t = t[k].reset_index(drop=True); g = g[k]
    g = shapely.transform(g, lambda c: np.column_stack(fwd.transform(c[:, 0], c[:, 1])))
    un = t.name.unique()
    t["nn"] = t.name.map(dict(zip(un, map(norm_name, un))))
    t["main"] = ~t["class"].isin(["service", "unknown"])
    return t[["class", "nn", "main"]], g


class Roads:
    def __init__(self, rt, rg):
        self.rt, self.rg = rt, rg
        self.nn = rt.nn.to_numpy()
        self.named = np.flatnonzero(self.nn != "")
        self.tree_named = shapely.STRtree(rg[self.named])
        self.main = np.flatnonzero(rt.main.to_numpy())
        self.tree_main = shapely.STRtree(rg[self.main])


def frames(ux, sname, num, roads, R=150.0, RF=60.0, side_min=4.0, par_r=12.0):
    """Street frame of each point.  ux (n,2); sname normalised street name; num civic number (0 = none).
    -> dict of arrays: tx,ty unit vector along the street; nx,ny unit normal pointing from the street to the point's
       side (nan when the side is unknown); d_road distance to the centre line; src 2 = own street by name,
       1 = nearest main road, 0 = none; side_src 1 = geometry, 2 = house-number parity, 0 = unknown; seg road index."""
    n = len(ux); pts = shapely.points(ux[:, 0], ux[:, 1]); rg = roads.rg
    tx = np.full(n, np.nan); ty = tx.copy(); off = tx.copy(); s_ = tx.copy()
    src = np.zeros(n, np.int8); seg = np.full(n, -1, np.int64)
    sn_ = np.asarray(sname, dtype=object); Q = []; RI = []
    for i0 in range(0, n, 40000):                               # a chunk of points at a time (bounded memory)
        qi, ri = roads.tree_named.query(pts[i0:i0 + 40000], predicate="dwithin", distance=R); qi = qi + i0; ri = roads.named[ri]
        ok = roads.nn[ri] == sn_[qi]; qi, ri = qi[ok], ri[ok]
        d = shapely.distance(pts[qi], rg[ri]); o = np.lexsort((d, qi)); qi, ri = qi[o], ri[o]
        f_ = np.r_[True, qi[1:] != qi[:-1]] if len(qi) else np.zeros(0, bool)
        Q.append(qi[f_]); RI.append(ri[f_])
    qi = np.concatenate(Q) if Q else np.zeros(0, np.int64); ri = np.concatenate(RI) if RI else np.zeros(0, np.int64)
    first = np.ones(len(qi), bool)

    def fill(qi, ri, code):
        if not len(qi):
            return
        ln = rg[ri]; s = shapely.line_locate_point(ln, pts[qi]); L = shapely.length(ln)
        f = shapely.line_interpolate_point(ln, s)
        a_ = shapely.line_interpolate_point(ln, np.maximum(s - 4, 0)); b_ = shapely.line_interpolate_point(ln, np.minimum(s + 4, L))
        vx = shapely.get_x(b_) - shapely.get_x(a_); vy = shapely.get_y(b_) - shapely.get_y(a_)
        tl = np.hypot(vx, vy); tl[tl == 0] = 1.0; vx, vy = vx / tl, vy / tl
        tx[qi] = vx; ty[qi] = vy; s_[qi] = s
        off[qi] = (ux[qi, 0] - shapely.get_x(f)) * (-vy) + (ux[qi, 1] - shapely.get_y(f)) * vx      # > 0: left of the segment's direction
        src[qi] = code; seg[qi] = ri

    fill(qi[first], ri[first], 2)
    rem = np.flatnonzero(src == 0)
    if len(rem):
        q2, r2 = roads.tree_main.query_nearest(pts[rem], max_distance=RF, all_matches=False)
        fill(rem[q2], roads.main[r2], 1)
    d_road = np.abs(off)
    side = np.where(d_road >= side_min, np.sign(off), 0.0); side[np.isnan(off)] = 0.0
    side_src = (side != 0).astype(np.int8)
    # points on or near the centre line: take the side their house-number parity has on this street.
    # "up" = direction of increasing house numbers along the segment; parity -> left/right of up, voted per street.
    num = np.asarray(num, dtype=np.int64)
    df = pd.DataFrame(dict(i=np.arange(n), seg=seg, s=s_, num=num, par=num % 2, side=side, st=np.asarray(sname, dtype=object)))
    df = df[(df.seg >= 0) & (df.num > 0) & (src[df.i.to_numpy()] == 2)]
    if len(df):
        gseg = df.groupby("seg")
        ms = gseg.s.transform("mean"); mn = gseg.num.transform("mean")
        cov = ((df.s - ms) * (df.num - mn)).groupby(df.seg).transform("sum")
        df["up"] = np.sign(cov)                                   # +1: numbers grow along the segment's direction
        df["rel"] = df.side * df.up                               # +1: left of "up"
        v = df[(df.side != 0) & (df.up != 0)]
        vote = v.groupby(["st", "par"]).rel.agg(["sum", "size"])
        vote = vote[(vote["size"] >= 3) & (vote["sum"].abs() >= 0.8 * vote["size"])]
        vmap = np.sign(vote["sum"]).to_dict()
        todo = df[(df.up != 0) & (d_road[df.i.to_numpy()] < par_r)]
        if len(todo) and vmap:
            rel = np.array([vmap.get(k, 0.0) for k in zip(todo.st, todo.par)])
            want = rel * todo.up.to_numpy()
            okk = (rel != 0) & (want != todo.side.to_numpy())    # side unknown, or on the other parity's side close to the centre line
            ii = todo.i.to_numpy()[okk]
            side[ii] = want[okk]; side_src[ii] = 2
    nx = np.where(side != 0, -ty * side, np.nan); ny = np.where(side != 0, tx * side, np.nan)
    d_side = np.where(side != 0, off * side, d_road)              # distance from the centre line towards the point's side (< 0: the point lies across it)
    return dict(tx=tx, ty=ty, nx=nx, ny=ny, d_road=d_road, d_side=d_side, src=src, side_src=side_src, seg=seg, s=s_, side=side)


def candidates(ux, F, g, tree, sel, RX, chunk=30000):
    """candidates_chunk for all of sel, a chunk of points at a time (bounded memory)"""
    parts = [candidates_chunk(ux, F, g, tree, sel[i:i + chunk], RX) for i in range(0, max(len(sel), 1), chunk)]
    return pd.concat(parts, ignore_index=True) if len(parts) > 1 else parts[0]


def candidates_chunk(ux, F, g, tree, sel, RX):
    """Buildings within RX of the points ux[sel].  -> DataFrame p (index into ux), b, d, lat (lateral gap; 0 when there
    is no street frame), vc (signed distance of the footprint centroid from the point across the street direction, towards
    the point's side; nan when the side is unknown), w (width of the footprint along the street)."""
    pts = shapely.points(ux[sel, 0], ux[sel, 1])
    qi, bi = tree.query(pts, predicate="dwithin", distance=RX)
    if not len(qi):
        return pd.DataFrame(dict(p=np.zeros(0, np.int64), b=np.zeros(0, np.int64), d=np.zeros(0), lat=np.zeros(0), vc=np.zeros(0), w=np.zeros(0)))
    d = shapely.distance(pts[qi], g[bi]); p = sel[qi]
    ub_, inv = np.unique(bi, return_inverse=True)
    co, idx = shapely.get_coordinates(g[ub_], return_index=True)
    cnt = np.bincount(idx, minlength=len(ub_)); start = np.cumsum(cnt) - cnt
    c_ = cnt[inv]; first = np.cumsum(c_) - c_
    rep = np.repeat(np.arange(len(qi)), c_); vi = start[inv][rep] + (np.arange(len(rep)) - first[rep])
    dx = co[vi, 0] - ux[p, 0][rep]; dy = co[vi, 1] - ux[p, 1][rep]
    tx = F["tx"][p]; ty = F["ty"][p]; nx = F["nx"][p]; ny = F["ny"][p]
    u = dx * tx[rep] + dy * ty[rep]
    umin = np.minimum.reduceat(u, first); umax = np.maximum.reduceat(u, first)
    lat = np.where((umin <= 0) & (umax >= 0), 0.0, np.minimum(np.abs(umin), np.abs(umax)))
    lat = np.where(np.isnan(tx), 0.0, lat)
    cen = shapely.centroid(g[bi])
    vc = (shapely.get_x(cen) - ux[p, 0]) * nx + (shapely.get_y(cen) - ux[p, 1]) * ny
    return pd.DataFrame(dict(p=p, b=bi, d=d, lat=lat, vc=vc, w=np.where(np.isnan(tx), np.nan, umax - umin)))


def free_capacity(area, cls):
    """Addresses a footprint takes at no charge: 1 for a detached house, 2 for a semi, by area otherwise
    (one per 150 m2, at least 1).  Terraces and apartment buildings: one per 60 m2."""
    f = np.maximum(1, np.floor(area / 150.0)).astype(np.int64)
    cls = np.asarray(cls, dtype=object)
    f[cls == "detached"] = 1
    f[cls == "semidetached_house"] = 2
    row = np.isin(cls, ["terrace", "apartments"])
    f[row] = np.maximum(2, np.floor(area[row] / 60.0)).astype(np.int64)
    return f


def slot_penalty(area, cls, k, prm):
    """Penalty for the k-th address (k = 1, 2, ...) on a footprint, beyond what is free: LAM when the footprint would
    have under A_FULL m2 per address... scaled down linearly to 0 at 2 x A_FULL per extra address."""
    lam = prm["LAM"]; a0 = prm["A_FULL"]
    pen = lam * np.clip((k * a0 - area) / a0, 0.0, 1.0)
    cls = np.asarray(cls, dtype=object)
    pen = np.where(cls == "detached", lam, pen)
    pen = np.where((cls == "semidetached_house") & (k >= 3), lam, pen)
    return pen


def assign(c, n_in, area, cls, prm, n_pts):
    """c: eligible candidates (p, b, cost).  n_in: addresses already inside each footprint.  One minimum-cost assignment:
    each point takes one footprint slot or stays untied (cost C_MAX).  -> array of building index per point (-1 untied)."""
    out = np.full(n_pts, -1, np.int64)
    if not len(c):
        return out
    c = c.sort_values(["b", "p"]).reset_index(drop=True)
    pu, prow = np.unique(c.p.to_numpy(), return_inverse=True)
    bu, bcol = np.unique(c.b.to_numpy(), return_inverse=True)
    ncl = np.bincount(bcol)                                           # claimants per building
    free = np.maximum(free_capacity(area[bu], cls[bu]) - n_in[bu], 0)
    # slots of a building: its claimants each can take any of ncl slots; slot j (0-based) costs the penalty of address n_in + j + 1
    rows = []; cols = []; vals = []
    cost = c.cost.to_numpy()
    # uncontended buildings (claimants <= free slots): one private column per edge
    unc = (ncl <= free)[bcol]
    e = np.flatnonzero(unc)
    ncol = 0
    rows.append(prow[e]); cols.append(np.arange(len(e))); vals.append(cost[e]); ncol += len(e)
    # contended buildings: ncl x ncl block
    e = np.flatnonzero(~unc)
    if len(e):
        bb = bcol[e]; k = ncl[bb]
        rep = np.repeat(np.arange(len(e)), k)
        firstb = np.r_[0, np.cumsum(ncl)[:-1]]                       # not used for columns; columns are allocated per contended building
        cb = np.flatnonzero(ncl > free); colstart = np.full(len(bu), -1, np.int64); colstart[cb] = ncol + np.cumsum(ncl[cb]) - ncl[cb]
        j = np.arange(len(rep)) - np.repeat(np.cumsum(k) - k, k)     # slot number within the building
        bj = bb[rep]
        kk = n_in[bu][bj] + j + 1
        pen = np.where(j < free[bj], 0.0, slot_penalty(area[bu][bj], cls[bu][bj], kk, prm))
        rows.append(prow[e][rep]); cols.append(colstart[bj] + j); vals.append(cost[e][rep] + pen); ncol += int(ncl[cb].sum())
    # the "stay untied" column of every point
    rows.append(np.arange(len(pu))); cols.append(ncol + np.arange(len(pu))); vals.append(np.full(len(pu), prm["C_MAX"]));
    rows = np.concatenate(rows); cols = np.concatenate(cols); vals = np.concatenate(vals)
    keep = vals <= prm["C_MAX"]
    colb = np.full(ncol + len(pu), -1, np.int64)                      # building of each column
    e0 = np.flatnonzero(unc); colb[np.arange(len(e0))] = bcol[e0]
    if len(e):
        colb[cols[len(e0):len(e0) + len(rep)]] = bj
    M = csr_matrix((vals[keep] + 1.0, (rows[keep], cols[keep])), shape=(len(pu), ncol + len(pu)))
    ri, ci = min_weight_full_bipartite_matching(M)
    got = colb[ci]
    out[pu[ri]] = np.where(got >= 0, bu[np.maximum(got, 0)], -1)
    return out


def match_points(ux, sname, num, g, area, cls, minor, roads, prm=P, log=print, w_pt=None, tree=None, keep_b=None, keep_how=None):
    """ux (n,2) unique address points with their (normalised) street name and civic number; g footprints.
    -> ub (building index or -1), ud (distance), how (0 none, 1 in, 2 near, 3 street, 4 far), lat, extra dict."""
    n = len(ux); pts = shapely.points(ux[:, 0], ux[:, 1])
    if tree is None:
        tree = shapely.STRtree(g)
    if w_pt is None:
        w_pt = np.ones(n, np.int64)
    ub = np.full(n, -1, np.int64); ud = np.full(n, np.nan); how = np.zeros(n, np.int8); lat = np.full(n, np.nan)
    # 1. inside a footprint (the largest one when footprints overlap), as in version 1
    pi, bi = tree.query(pts, predicate="within")
    o = np.lexsort((-area[bi], pi)); pi, bi = pi[o], bi[o]
    first = np.r_[True, pi[1:] != pi[:-1]] if len(pi) else np.zeros(0, bool)
    ub[pi[first]] = bi[first]; ud[pi[first]] = 0.0; how[pi[first]] = 1; lat[pi[first]] = 0.0
    n_in = np.bincount(ub[ub >= 0], weights=w_pt[ub >= 0], minlength=len(g)).astype(np.int64)
    out_ = np.flatnonzero(ub < 0)
    F = frames(ux, sname, num, roads, side_min=prm["SIDE_MIN"], par_r=prm["PAR_R"])
    c = candidates(ux, F, g, tree, out_, max(prm["RX"], prm["ISO_R"]))
    c["minor"] = minor[c.b.to_numpy()]
    # across the street: the footprint's centroid lies beyond the centre line
    dr = F["d_side"][c.p.to_numpy()]
    across = (c.vc.to_numpy() < -(dr + 1.0))
    # 1b. keep mode (municipalities whose points mostly lie inside footprints): the version-1 tie of an outside point stays,
    #     unless its footprint lies across the street, or the point is one address too many on a footprint that is not
    #     straight behind it.  Points set free that way, and points version 1 left untied, go through the assignment below.
    n_kept = n_freed_across = n_freed_extra = 0
    if keep_b is not None:
        k = np.flatnonzero((ub < 0) & (keep_b >= 0))
        pr = pd.DataFrame(dict(p=k, b=keep_b[k])).merge(c.assign(across=across)[["p", "b", "d", "lat", "across"]].drop_duplicates(["p", "b"]), on=["p", "b"], how="left")
        known = pr.d.notna().to_numpy()                         # not a candidate (should not happen): keep as it is
        pr["d"] = np.where(known, pr.d, shapely.distance(pts[pr.p.to_numpy()], g[pr.b.to_numpy()])); pr["lat"] = pr.lat.fillna(0.0)
        acr = pr.across.fillna(False).to_numpy(dtype=bool)
        mn = minor[pr.b.to_numpy()]
        pr["cost"] = pr.d + prm["ALPHA"] * pr.lat
        pr["acr"] = acr
        pr = pr.sort_values(["b", "acr", "cost"]).reset_index(drop=True)
        acr = pr.acr.to_numpy(); mn = minor[pr.b.to_numpy()]
        rank = pr.groupby("b").cumcount().to_numpy() + n_in[pr.b.to_numpy()]
        fr = free_capacity(area[pr.b.to_numpy()], cls[pr.b.to_numpy()])
        extra = ~acr & ~mn & (rank >= fr) & ~((pr.lat.to_numpy() <= prm["X_LAT"]) & (pr.d.to_numpy() <= prm["X_D"]))
        kp = pr[~acr & ~extra]
        pp = kp.p.to_numpy()
        ub[pp] = kp.b.to_numpy(); ud[pp] = kp.d.to_numpy(); lat[pp] = kp.lat.to_numpy(); how[pp] = keep_how[pp] if keep_how is not None else 2
        n_kept = len(pp); n_freed_across = int(acr.sum()); n_freed_extra = int(extra.sum())
        n_in = np.bincount(ub[ub >= 0], weights=w_pt[ub >= 0], minlength=len(g)).astype(np.int64)
    # 2.-4. eligible candidates and the assignment
    cm = c[~c.minor & ~across & (c.d <= prm["RX"]) & (c.lat <= prm["LAT_MAX"]) & (ub[c.p.to_numpy()] < 0)].copy()
    cm["cost"] = cm.d + prm["ALPHA"] * cm.lat
    cm = cm[cm.cost <= prm["C_MAX"]]
    got = assign(cm[["p", "b", "cost"]], n_in, area, cls, prm, n)
    ii = np.flatnonzero(got >= 0)
    if len(ii):
        k = pd.DataFrame(dict(p=ii, b=got[ii])).merge(cm[["p", "b", "d", "lat"]].drop_duplicates(["p", "b"]), on=["p", "b"], how="left")
        ub[ii] = got[ii]; ud[ii] = k.d.to_numpy(); lat[ii] = k.lat.to_numpy()
        # "near" when it is also what the plain rule gives (nearest main building, within R_NEAR), else "street"
        nb = c[~c.minor].sort_values(["p", "d"]).drop_duplicates("p").set_index("p")
        plain = nb.b.reindex(ii).to_numpy(); pd_ = nb.d.reindex(ii).to_numpy()
        how[ii] = np.where((plain == got[ii]) & (pd_ <= prm["R_NEAR"]), 2, 3)
    # an address beyond the footprint's free capacity stays only when the footprint is straight behind the point
    n_xdrop = 0
    if len(ii):
        k = k.assign(cost=k.d + prm["ALPHA"] * k.lat).sort_values(["b", "cost"])
        rank = k.groupby("b").cumcount().to_numpy() + n_in[k.b.to_numpy()]
        fr = free_capacity(area[k.b.to_numpy()], cls[k.b.to_numpy()])
        drop = (rank >= fr) & ~((k.lat.to_numpy() <= prm["X_LAT"]) & (k.d.to_numpy() <= prm["X_D"]))
        pp = k.p.to_numpy()[drop]
        ub[pp] = -1; ud[pp] = np.nan; how[pp] = 0; lat[pp] = np.nan; n_xdrop = len(pp)
    n_assigned = len(ii) - n_xdrop
    # sheds and garages: only for a point with no main building within R_NEAR at all (version 1 rule)
    rest = np.flatnonzero(ub < 0)
    has_main = np.zeros(n, bool); has_main[c.p[~c.minor & (c.d <= prm["R_NEAR"])].to_numpy()] = True
    cs = c[c.minor & (c.d <= prm["R_NEAR"]) & ~has_main[c.p.to_numpy()] & (ub[c.p.to_numpy()] < 0)].sort_values(["p", "d"]).drop_duplicates("p")
    ub[cs.p.to_numpy()] = cs.b.to_numpy(); ud[cs.p.to_numpy()] = cs.d.to_numpy(); how[cs.p.to_numpy()] = 2; lat[cs.p.to_numpy()] = cs.lat.to_numpy()
    # 5. isolated pairs: untied point with no other address point within ISO_R, footprint without any address, each other's nearest
    cnt = np.bincount(ub[ub >= 0], minlength=len(g))
    ptree = shapely.STRtree(pts)
    rest = np.flatnonzero(ub < 0)
    n_iso = 0
    if len(rest):
        qa, qb = ptree.query(pts[rest], predicate="dwithin", distance=prm["ISO_R"])
        lonely = np.bincount(qa, minlength=len(rest)) <= 1
        lone = np.zeros(n, bool); lone[rest[lonely]] = True
        ci = c[~c.minor & lone[c.p.to_numpy()] & (cnt[c.b.to_numpy()] == 0) & ~across & (c.d <= prm["ISO_R"])].sort_values("d")
        # the point's nearest main building must be this one (among all main candidates, with or without address)
        nb_all = c[~c.minor].sort_values(["p", "d"]).drop_duplicates("p").set_index("p").b
        ci = ci[nb_all.reindex(ci.p).to_numpy() == ci.b.to_numpy()]
        bp = ci.drop_duplicates("p"); bb = ci.drop_duplicates("b")
        mu = bp.merge(bb, on=["p", "b", "d", "lat"])
        ub[mu.p.to_numpy()] = mu.b.to_numpy(); ud[mu.p.to_numpy()] = mu.d.to_numpy(); how[mu.p.to_numpy()] = 4; lat[mu.p.to_numpy()] = mu.lat.to_numpy()
        n_iso = len(mu)
    if keep_b is not None:
        log(f"  keep mode: {n_kept} version-1 ties kept, {n_freed_across} set free (footprint across the street), {n_freed_extra} set free (one address too many, footprint not straight behind)")
    log(f"  points {n}: inside {int((how == 1).sum())}, assigned {n_assigned} (same as nearest {int((how == 2).sum())}, by street frame {int((how == 3).sum())}), "
        f"isolated pairs {n_iso}, untied {int((how == 0).sum())}; frame by street name {int((F['src'] == 2).sum())}, nearest road {int((F['src'] == 1).sum())}, none {int((F['src'] == 0).sum())}")
    return ub, ud, how, lat, dict(F=F, cand=c, n_extra_dropped=n_xdrop)


# ----------------------------------------------------------------------------------------------------------------------
def numpart(s):
    return pd.to_numeric(s.str.extract(r"^(\d+)")[0], errors="coerce").fillna(0).astype(np.int64)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cities", default=None, help="comma list of municipalities to re-match (default: all); the others keep version 1")
    ap.add_argument("--suffix", default="_v2", help="output suffix: addresses<suffix>.parquet, buildings<suffix>.parquet (default _v2)")
    ap.add_argument("--out-dir", default=DATA)
    ap.add_argument("--no-keep", action="store_true", help="full re-match everywhere (no keep mode for inside-footprint municipalities); for tests")
    a_ = ap.parse_args()
    if a_.suffix == "":
        sys.exit("refusing to overwrite the version-1 tables: give a --suffix")
    t0 = time.time()
    import resource
    lap = lambda s: print(f"[{time.time() - t0:6.1f} s, peak {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6:.2f} GB] {s}", flush=True)
    a = pq.read_table(os.path.join(DATA, "addresses.parquet"), columns=["number", "street", "city", "x", "y", "bid", "bid_dist", "bid_how"]).to_pandas()
    bt = pq.read_table(os.path.join(DATA, "buildings.parquet"), columns=["bid", "x", "y", "area_m2", "class", "subtype", "city"])
    b = bt.to_pandas(); del bt
    wkb = pq.read_table(os.path.join(DATA, "buildings.parquet"), columns=["wkb"])["wkb"].combine_chunks()        # kept as one arrow array (compact)
    minor_all = (b["class"].isin(MINOR_CLASSES) | (b.subtype == "outbuilding") | (b.area_m2 < 25)).to_numpy()
    area_all = b.area_m2.to_numpy(); cls_all = b["class"].to_numpy(dtype=object)
    rt, rg = load_roads(); roads = Roads(rt, rg)
    lap(f"read {len(a)} address rows, {len(b)} buildings, {len(rt)} road segments")
    a["num"] = numpart(a.number)
    us = a.street.unique(); a["sn"] = a.street.map(dict(zip(us, map(norm_name, us))))
    bidx = pd.Series(np.arange(len(b)), index=b.bid.to_numpy())
    new_b = bidx.reindex(a.bid).fillna(-1).to_numpy().astype(np.int64)        # start from version 1
    new_d = a.bid_dist.to_numpy().copy(); new_how = a.bid_how.to_numpy(dtype=object).copy(); new_lat = np.full(len(a), np.nan)
    d_road = np.full(len(a), np.nan); frame = np.zeros(len(a), np.int8); redone = np.zeros(len(a), bool)
    cities = [c for c in a.city.dropna().unique()] if not a_.cities else [c.strip() for c in a_.cities.split(",")]
    bx = b.x.to_numpy(); by = b.y.to_numpy(); modes = {}
    for city in sorted(cities, key=lambda c: -int((a.city == c).sum())):
        rows = np.flatnonzero((a.city == city).to_numpy())
        if not len(rows):
            continue
        s = a.iloc[rows]
        ux, inv = np.unique(np.column_stack([s.x.to_numpy(), s.y.to_numpy()]), axis=0, return_inverse=True); inv = inv.ravel()
        # street name / number of a point: its lowest civic number; weight = distinct civic addresses at the point
        o = np.lexsort((s.num.to_numpy(), inv)); fi = np.r_[True, inv[o][1:] != inv[o][:-1]]
        rep = o[fi]
        civ = pd.DataFrame(dict(u=inv, number=s.number.to_numpy(), street=s.street.to_numpy())).drop_duplicates()
        w_pt = np.bincount(civ.u.to_numpy(), minlength=len(ux))
        x0, y0 = ux.min(0) - 200; x1, y1 = ux.max(0) + 200
        bsel = np.flatnonzero((bx >= x0) & (bx <= x1) & (by >= y0) & (by <= y1))
        g = shapely.from_wkb(wkb.take(pa.array(bsel)).to_numpy(zero_copy_only=False))
        how1 = s.bid_how.to_numpy(dtype=object)[rep]
        share_in = float((how1 == "in").mean())
        keep = share_in >= P["INSIDE_KEEP"] and not a_.no_keep
        keep_b = keep_how = None
        if keep:
            loc = np.full(len(b), -1, np.int64); loc[bsel] = np.arange(len(bsel))
            v1b = new_b[rows][rep]
            keep_b = np.where(v1b >= 0, loc[np.maximum(v1b, 0)], -1)
            keep_how = np.array([{"in": 1, "near": 2, "street": 3, "far": 4, "moved": 5}.get(h, 0) for h in how1], dtype=np.int8)
            keep_b[keep_how == 0] = -1
            del loc
        lap(f"{city}: {len(rows)} rows, {len(ux)} points, {len(bsel)} buildings, {100 * share_in:.1f}% of points inside a footprint -> {'keep mode' if keep else 'full re-match'}")
        modes[city] = dict(points=int(len(ux)), inside_share=round(share_in, 3), mode="keep" if keep else "full")
        ub, ud, how, lat, ex = match_points(ux, s.sn.to_numpy()[rep], s.num.to_numpy()[rep], g, area_all[bsel], cls_all[bsel], minor_all[bsel], roads, w_pt=w_pt,
                                            keep_b=keep_b, keep_how=keep_how)
        new_b[rows] = np.where(ub[inv] >= 0, bsel[np.maximum(ub[inv], 0)], -1)
        new_d[rows] = np.round(ud[inv], 2); new_how[rows] = HOW[how[inv]]; new_lat[rows] = np.round(lat[inv], 2)
        d_road[rows] = np.round(ex["F"]["d_road"][inv], 2); frame[rows] = ex["F"]["src"][inv]; redone[rows] = True
        del g, ex
    lap("matching done")
    del wkb, a, roads, rt, rg
    write_tables(b.bid.to_numpy(dtype=object), new_b, new_d, new_how, new_lat, d_road, frame, a_.out_dir, a_.suffix, lap)
    json.dump(dict(parameters=P, municipalities=modes), open(os.path.join(a_.out_dir, "match%s_modes.json" % a_.suffix), "w"), indent=1)


def write_tables(bid_arr, new_b, new_d, new_how, new_lat, d_road, frame, out_dir, suffix, lap=print):
    """addresses<suffix>.parquet (same columns and row order as version 1, plus bid_lat, d_road, frame, bid_v1, bid_how_v1)
    and buildings<suffix>.parquet (same columns and row order, address summary recomputed, plus n_addr_v1).
    Both are written a row group at a time from the version-1 files."""
    bid_new = np.where(new_b >= 0, bid_arr[np.maximum(new_b, 0)], None)
    fr_names = np.array([None, "road", "street"], dtype=object)
    src = pq.ParquetFile(os.path.join(DATA, "addresses.parquet"))
    p = os.path.join(out_dir, "addresses%s.parquet" % suffix)
    w = None; r0 = 0
    for k in range(src.num_row_groups):
        t = src.read_row_group(k); r1 = r0 + t.num_rows; sl = slice(r0, r1)
        cols = {c: t[c] for c in t.column_names}
        cols["bid_v1"] = t["bid"]; cols["bid_how_v1"] = t["bid_how"]
        cols["bid"] = pa.array(bid_new[sl], type=pa.large_string(), from_pandas=True).cast(t.schema.field("bid").type)
        cols["bid_dist"] = pa.array(new_d[sl], from_pandas=True).cast(t.schema.field("bid_dist").type)
        cols["bid_how"] = pa.array(new_how[sl], type=pa.large_string(), from_pandas=True).cast(t.schema.field("bid_how").type)
        cols["bid_lat"] = pa.array(new_lat[sl], from_pandas=True)
        cols["d_road"] = pa.array(d_road[sl], from_pandas=True)
        cols["frame"] = pa.array(fr_names[frame[sl]], type=pa.large_string())
        t2 = pa.table({c: cols[c] for c in t.column_names + ["bid_lat", "d_road", "frame", "bid_v1", "bid_how_v1"]})
        if w is None:
            w = pq.ParquetWriter(p + ".tmp", t2.schema, compression="zstd", write_statistics=True)
        w.write_table(t2, row_group_size=t2.num_rows); r0 = r1
    w.close(); os.replace(p + ".tmp", p)
    assert r0 == len(new_b)
    lap(f"wrote {p}")
    # per-building address summary, exactly as build.py does it
    full = pq.read_table(os.path.join(DATA, "addresses.parquet"), columns=["number", "street", "street_disp", "unit"]).to_pandas()
    full["_row"] = np.arange(len(full)); full["_bi"] = new_b; full["bid_dist"] = new_d; full["bid_how"] = new_how
    m = full[full._bi >= 0].copy(); del full
    m["_n"] = pd.to_numeric(m.number.str.extract(r"^(\d+)")[0], errors="coerce").fillna(10 ** 9)
    m["_hasu"] = m.unit.fillna("") != ""
    civ = m.sort_values(["_bi", "bid_dist", "_hasu", "_n", "street"]).drop_duplicates(["_bi", "number", "street"])
    gb = civ.groupby("_bi", sort=True)
    n_addr = gb.size(); prim = civ.drop_duplicates("_bi").set_index("_bi")
    civ["_s"] = civ.number + "|" + civ.street_disp
    civ["_r"] = civ.groupby("_bi").cumcount()
    alla = civ[civ._r < 60].groupby("_bi")._s.agg(list)
    n_pts = m.groupby("_bi").size(); n_streets = gb.street.nunique()
    n = len(bid_arr); ix = np.arange(n)
    new = {}
    new["n_addr"] = n_addr.reindex(ix).fillna(0).astype("int32").to_numpy()
    new["n_addr_pts"] = n_pts.reindex(ix).fillna(0).astype("int32").to_numpy()
    new["n_streets"] = n_streets.reindex(ix).fillna(0).astype("int16").to_numpy()
    rest = pq.read_table(os.path.join(DATA, "addresses.parquet"), columns=["postcode", "community", "city", "key"]).take(pa.array(prim["_row"].to_numpy())).to_pandas()
    for col in ["postcode", "community", "city", "key"]:
        prim[col] = rest[col].to_numpy(dtype=object)
    del rest
    for col in ["number", "street", "street_disp", "postcode", "community", "key"]:
        new[col] = prim[col].reindex(ix).to_numpy(dtype=object)
    new["addr_city"] = prim["city"].reindex(ix).to_numpy(dtype=object)
    new["addr_dist"] = prim["bid_dist"].reindex(ix).to_numpy()
    new["addr_how"] = prim["bid_how"].reindex(ix).to_numpy(dtype=object)
    civ["_par"] = civ._n % 2
    pm_ = civ[civ._n < 10 ** 9].groupby(["_bi", "street"])._par.nunique(); mixed = pm_[pm_ > 1].index.get_level_values(0).unique()
    new["addr_mixed_parity"] = np.isin(ix, mixed)
    new["addr_all"] = np.array([None if not isinstance(v, list) else v for v in alla.reindex(ix).to_numpy(dtype=object)] + [None], dtype=object)[:-1]
    del m, civ, gb, prim, alla
    src = pq.ParquetFile(os.path.join(DATA, "buildings.parquet"))
    p = os.path.join(out_dir, "buildings%s.parquet" % suffix)
    w = None; r0 = 0
    for k in range(src.num_row_groups):
        t = src.read_row_group(k); r1 = r0 + t.num_rows; sl = slice(r0, r1)
        out = {}
        for c in t.column_names:
            if c in new:
                ty = t.schema.field(c).type
                out[c] = pa.array(list(new[c][sl]), type=ty) if c == "addr_all" else pa.array(new[c][sl], from_pandas=True).cast(ty)
            else:
                out[c] = t[c]
        out["n_addr_v1"] = t["n_addr"]
        t2 = pa.table(out)
        if w is None:
            w = pq.ParquetWriter(p + ".tmp", t2.schema, compression="zstd", write_statistics=True)
        w.write_table(t2, row_group_size=t2.num_rows); r0 = r1
    w.close(); os.replace(p + ".tmp", p)
    assert r0 == n
    lap(f"wrote {p}")


if __name__ == "__main__":
    main()
