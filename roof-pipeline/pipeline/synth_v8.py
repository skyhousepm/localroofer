#!/usr/bin/env python3
"""synth_v8.py - bias check on made-up roofs (for finding bugs; NEVER an accuracy figure).

  python3 synth_v8.py [--n 40] [--seed 1] [--out JOB1/out/v8/synth.parquet] [--dens 8,11] [--bldg]

Makes gable, hip, cross-gable and dormered roofs whose true surface area is known, samples them
the way an airborne scanner does, and runs version 7 and version 8 on the points:
  - 1 or 2 flight lines, each a lattice of scan lines (line spacing 0.3-0.9 m, point spacing so
    that the two lines together give 8-11 points/m2), each seen from its own off-nadir angle
    (up to 20 degrees: facets facing the aircraft get more points, walls are hit, ground is shadowed)
  - a beam 0.16-0.44 m wide: pulses that clip a roof edge return twice (roof, then what is below)
  - 5 cm vertical noise; horizontal error either "strip" (each flight line shifted as a whole by
    about 0.14 m, plus 5 cm per point: what the real flights show) or "point" (15 cm per point)
  - scenarios: clean; a tree over one corner; one flight line missing; a flight-line edge across
    the house; the footprint 2 m off (what the open footprints are against these flights)
  - a neighbour of the same kind 1.5 m away (drip edge to drip edge) in every scene
The footprint handed to the measurement is the roof's true outline (drip edge), as the City of
Toronto's and the machine-traced footprints are roof outlines.
"""
import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import sys, math, argparse, time
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
sys.path.insert(0, HERE)
X0, Y0 = 630500.0, 4840500.0          # scene centre (middle of fake tile E6300_N48400)
TILE = "E6300_N48400"
NEG = -1e9


# ----------------------------------------------------------------------------- roofs (local frame)
class Roof:
    """Height field in a local frame (x along the main ridge). parts: list of gables / hips."""
    def __init__(self, kind, rng):
        self.kind = kind
        L = rng.uniform(9, 15); W = rng.uniform(7, 10.5)
        p = math.tan(math.radians(rng.uniform(18, 45)))
        he = rng.choice([3.0, 5.8, 6.2])
        self.L, self.W, self.p, self.he = L, W, p, he
        self.rects = [(-L / 2, -W / 2, L / 2, W / 2)]
        self.extra = []
        if kind == "cross":
            Ww = rng.uniform(4.5, min(W, 7.0)); Lw = rng.uniform(2.5, 5.0); xw = rng.uniform(-L / 2 + Ww / 2, L / 2 - Ww / 2)
            self.extra.append(("wing", xw, Ww, Lw, p))
            self.rects.append((xw - Ww / 2, -W / 2 - Lw, xw + Ww / 2, -W / 2))
        if kind == "dormer":
            nd = rng.integers(1, 4)
            xs = np.linspace(-L / 2, L / 2, nd + 2)[1:-1]
            for xk in xs:
                self.extra.append(("dormer", float(xk), rng.uniform(1.6, 2.4), rng.uniform(0.6, 1.2), math.tan(math.radians(rng.uniform(20, 35))), rng.uniform(0.9, 1.3)))

    def height(self, x, y):
        """-> (z, sec) arrays; z = NEG outside the roof."""
        L, W, p, he = self.L, self.W, self.p, self.he
        inside = (np.abs(x) <= L / 2) & (np.abs(y) <= W / 2)
        if self.kind == "hip":
            z = he + p * np.minimum(L / 2 - np.abs(x), W / 2 - np.abs(y))
        else:
            z = he + p * (W / 2 - np.abs(y))
        z = np.where(inside, z, NEG)
        sec = np.full(np.shape(x), math.sqrt(1 + p * p))
        for e in self.extra:
            if e[0] == "wing":
                _, xw, Ww, Lw, pw = e
                dom = (np.abs(x - xw) <= Ww / 2) & (y >= -W / 2 - Lw) & (y <= 0)
                zw = np.where(dom, he + pw * (Ww / 2 - np.abs(x - xw)), NEG)
                up = zw > z
                z = np.where(up, zw, z); sec = np.where(up, math.sqrt(1 + pw * pw), sec)
            else:
                _, xk, wd, inset, pd_, hw = e
                yf = -W / 2 + inset                              # dormer front wall
                zf = he + p * inset + hw                         # dormer eave height
                dom = (np.abs(x - xk) <= wd / 2) & (y >= yf) & (y <= 0)
                zd = np.where(dom, zf + pd_ * (wd / 2 - np.abs(x - xk)), NEG)
                up = zd > z
                z = np.where(up, zd, z); sec = np.where(up, math.sqrt(1 + pd_ * pd_), sec)
        return z, sec

    def true_area(self, step=0.02):
        x0 = min(r[0] for r in self.rects); y0 = min(r[1] for r in self.rects)
        x1 = max(r[2] for r in self.rects); y1 = max(r[3] for r in self.rects)
        xs = np.arange(x0 + step / 2, x1, step); ys = np.arange(y0 + step / 2, y1, step)
        gx, gy = np.meshgrid(xs, ys)
        z, sec = self.height(gx, gy)
        ok = z > NEG / 2
        return float(sec[ok].sum() * step * step), float(ok.sum() * step * step)

    def outline(self):
        from shapely.geometry import box
        from shapely.ops import unary_union
        return unary_union([box(*r) for r in self.rects])


class Placed:
    def __init__(self, roof, cx, cy, az):
        self.roof, self.cx, self.cy, self.c, self.s = roof, cx, cy, math.cos(az), math.sin(az)

    def height(self, X, Y):
        dx, dy = X - self.cx, Y - self.cy
        return self.roof.height(self.c * dx + self.s * dy, -self.s * dx + self.c * dy)[0]

    def polygon(self):
        from shapely.affinity import rotate, translate
        return translate(rotate(self.roof.outline(), math.degrees(math.atan2(self.s, self.c)), origin=(0, 0)), self.cx, self.cy)


# ----------------------------------------------------------------------------- scanner
def scan(objs, rng, dens, strips=2, noise="strip", tree=None, edge=False, half=28.0, bldg_class=False, beam=0.15):
    """-> arrays x, y, z, cls, rn, nr, src (scene coordinates around 0,0)."""
    out = []
    per = dens / 2.0                                   # the flights reach their density with two overlapping lines
    for s in range(strips):
        az = rng.uniform(0, math.pi)                   # flight direction
        ux, uy = math.cos(az), math.sin(az)            # along track
        vx, vy = -uy, ux                               # scan-line direction (across track)
        dl = rng.uniform(0.3, 0.9); dp = 1.0 / (per * dl)
        th = math.radians(rng.uniform(-20, 20))
        tx, ty = math.tan(th) * vx, math.tan(th) * vy  # horizontal offset per metre of height
        nu = int(2 * half * 1.5 / dl); nv = int(2 * half * 1.5 / dp)
        iu, iv = np.meshgrid(np.arange(-nu // 2, nu // 2), np.arange(-nv // 2, nv // 2), indexing="ij")
        u = (iu + rng.uniform(0, 1)) * dl + rng.normal(0, 0.04 * dl, iu.shape)
        v = (iv + rng.uniform(0, 1) + 0.5 * (iu % 2)) * dp + rng.normal(0, 0.08 * dp, iu.shape)
        px = (u * ux + v * vx).ravel(); py = (u * uy + v * vy).ravel()
        k = (np.abs(px) < half) & (np.abs(py) < half)
        if edge and s == 1:                            # this line's swath ends across the house
            k &= (px * vx + py * vy) > rng.uniform(-2.5, 2.5)
        px, py = px[k], py[k]
        n = len(px)

        def trace(qx, qy):
            zh = np.zeros(len(qx)); rh = np.zeros(len(qx), bool); alive = np.ones(len(qx), bool)
            for z in np.arange(13.0, 0.0, -0.04):
                ii = np.flatnonzero(alive)
                if not len(ii):
                    break
                X = qx[ii] + tx * z; Y = qy[ii] + ty * z
                h = np.full(len(ii), NEG)
                for o in objs:
                    h = np.maximum(h, o.height(X, Y))
                hit = h >= z
                if hit.any():
                    j = ii[hit]
                    surf = (h[hit] - z) < 0.12            # the surface from above; otherwise a wall
                    zh[j] = np.where(surf, h[hit], z); rh[j] = surf
                    alive[j] = False
            return zh, rh

        zhit, roofhit = trace(px, py)
        rn = np.ones(n, np.uint8); nr = np.ones(n, np.uint8)
        dual = np.zeros(n, bool); z2 = zhit; r2 = roofhit
        if beam > 0:
            # the beam has a width: a second ray somewhere in the beam; when it meets a surface at
            # another height the pulse returns twice, both recorded on the beam axis
            rb = beam * np.sqrt(rng.uniform(size=n)); ab = rng.uniform(0, 2 * math.pi, n)
            z2, r2 = trace(px + rb * np.cos(ab), py + rb * np.sin(ab))
            dual = np.abs(z2 - zhit) > 0.5
        zlo = np.where(dual, np.minimum(zhit, z2), zhit)
        up2 = dual & (z2 > zhit)
        zhit = np.where(up2, z2, zhit); roofhit = np.where(up2, r2, roofhit)
        hx = px + tx * zhit; hy = py + ty * zhit
        nr[dual] = 2
        cls = np.where(zhit == 0, 2, 6 if bldg_class else 1).astype(np.uint8)
        if not bldg_class:
            cls[zhit > 0] = 1
        else:
            cls[(zhit > 0) & ~roofhit] = 1
        ex = [np.zeros(0)] * 3
        if tree is not None:                           # canopy: an ellipsoid of twigs and leaves
            cx, cy, cz, rx, rz, pc = tree
            # depth of canopy the ray crosses above its surface hit (vertical chord is close enough)
            d2 = ((hx - cx) / rx) ** 2 + ((hy - cy) / rx) ** 2
            half_ch = rz * np.sqrt(np.clip(1 - d2, 0, None))
            top = cz + half_ch; bot = np.maximum(cz - half_ch, zhit + 0.3)
            through = (d2 < 1) & (top > bot)
            caught = through & (rng.uniform(size=n) < pc * np.clip((top - bot) / rz, 0, 1))
            zc = bot[caught] + rng.uniform(size=int(caught.sum())) * (top - bot)[caught]
            lost = caught & (rng.uniform(size=n) < 0.4)              # nothing comes back from below
            rn[caught & ~lost] = 2; nr[caught & ~lost] = 2
            ex = [hx[caught] + tx * (zc - zhit[caught]), hy[caught] + ty * (zc - zhit[caught]), zc]
            exn = np.where(lost[caught], 1, 2).astype(np.uint8)
            keep = ~lost
        else:
            keep = np.ones(n, bool); exn = np.zeros(0, np.uint8)
        dk = dual & keep                               # the lower return of pulses that returned twice
        nd = int(dk.sum())
        x = np.concatenate([hx[keep], ex[0], px[dk] + tx * zlo[dk]]); y = np.concatenate([hy[keep], ex[1], py[dk] + ty * zlo[dk]])
        z = np.concatenate([zhit[keep], ex[2], zlo[dk]])
        rn = np.concatenate([rn[keep], np.ones(len(ex[0]), np.uint8), np.full(nd, 2, np.uint8)])
        nr = np.concatenate([nr[keep], exn, np.full(nd, 2, np.uint8)])
        cls = np.concatenate([cls[keep], np.ones(len(ex[0]), np.uint8), np.where(zlo[dk] == 0, 2, 1).astype(np.uint8)])
        if noise == "strip":
            sx, sy = rng.normal(0, 0.10, 2); sp = 0.035
        else:
            sx = sy = 0.0; sp = 0.106
        x = x + sx + rng.normal(0, sp, len(x)); y = y + sy + rng.normal(0, sp, len(x))
        z = z + rng.normal(0, 0.05, len(x)) + (rng.normal(0, 0.03) if noise == "strip" else 0.0)
        out.append((x, y, z, cls, rn, nr, np.full(len(x), 100 + s, np.uint16)))
    return [np.concatenate([o[i] for o in out]) for i in range(7)]


def make_scene(kind, scenario, rng, dens, noise, bldg_class=False):
    roof = Roof(kind, rng)
    az = rng.uniform(0, math.pi)
    house = Placed(roof, rng.uniform(-1, 1), rng.uniform(-1, 1), az)
    nb = Roof("gable" if rng.uniform() < 0.5 else "hip", rng)
    # neighbour beside the house, 1.5 m between drip edges, along the house's ridge direction
    y_lo = min(r[1] for r in roof.rects)
    d = roof.L / 2 + 1.5 + nb.L / 2
    nbp = Placed(nb, house.cx + d * math.cos(az), house.cy + d * math.sin(az), az)
    tree = None
    if scenario == "tree":
        c = np.array(house.polygon().exterior.coords)[rng.integers(0, 4)]
        tree = (c[0] + rng.normal(0, 0.7), c[1] + rng.normal(0, 0.7), roof.he + rng.uniform(2.0, 4.0), rng.uniform(2.0, 3.2), rng.uniform(1.5, 2.5), rng.uniform(0.5, 0.9))
    strips = 1 if scenario == "one_line" else 2
    beam = rng.uniform(0.08, 0.22)                     # beam radius at the roof, m
    x, y, z, cls, rn, nr, src = scan([house, nbp], rng, dens, strips=strips, noise=noise, tree=tree, edge=(scenario == "line_edge"), bldg_class=bldg_class, beam=beam)
    sloped, plan = roof.true_area()
    return dict(house=house, nb=nbp, arrays=(x + X0, y + Y0, z + 100.0, cls, rn, nr, src), sloped=sloped, plan=plan, tree=tree)


def run(n, seed, dens_rng=(8.0, 11.0), noises=("strip", "point"), bldg_class=False, verbose=True):
    import pandas as pd
    from shapely.affinity import translate
    import measure as M7, measure_v8 as M8
    rng = np.random.default_rng(seed)
    rows = []
    t0 = time.time()
    for noise in noises:
        for scenario in ["clean", "tree", "one_line", "line_edge", "footprint_2m_off"]:
            for kind in ["gable", "hip", "cross", "dormer"]:
                for it in range(n):
                    dens = rng.uniform(*dens_rng)
                    sc = make_scene(kind, scenario, rng, dens, noise, bldg_class)
                    tp = M8.points_from_arrays(*sc["arrays"], bounds=(X0 - 500, Y0 - 500, X0 + 500, Y0 + 500))
                    off = (0.0, 0.0)
                    if scenario == "footprint_2m_off":
                        a = rng.uniform(0, 2 * math.pi); off = (2.0 * math.cos(a), 2.0 * math.sin(a))
                    polys = [translate(sc["house"].polygon(), X0 + off[0], Y0 + off[1]), translate(sc["nb"].polygon(), X0 + off[0], Y0 + off[1])]
                    mm = np.array([True, False])
                    r = dict(noise=noise, scenario=scenario, kind=kind, dens=dens, true_sloped=sc["sloped"], true_plan=sc["plan"])
                    for name, M in (("v7", M7), ("v8", M8)):
                        q = M.measure_buildings(tp, TILE, "SYNTH", ["house", "nb"], polys, np.array([1, 1]), mm)[0]
                        r[name] = q["sloped_m2"]; r[name + "_plan"] = q["roof_plan_m2"]; r[name + "_conf"] = q["conf"]; r[name + "_tree"] = q["tree_flag"]
                        r[name + "_why"] = q["why"]; r[name + "_fit"] = q["fit_pct"]
                    rows.append(r)
            if verbose:
                print("  %s %s done (%.0f s)" % (noise, scenario, time.time() - t0), flush=True)
    return pd.DataFrame(rows)


def summary(df):
    import pandas as pd
    out = []
    for (noise, scenario), g in df.groupby(["noise", "scenario"], sort=False):
        for v in ("v7", "v8"):
            ok = g[v + "_conf"] >= 1
            q = (g[v] / g["true_sloped"])[ok]
            qp = (g[v + "_plan"] / g["true_plan"])[ok]
            out.append(dict(noise=noise, scenario=scenario, ver=v, n=len(g), usable=int(ok.sum()),
                            median=round(float(q.median()), 4), mean=round(float(q.mean()), 4), p10=round(float(q.quantile(.1)), 4), p90=round(float(q.quantile(.9)), 4),
                            within2=round(float(((q - 1).abs() <= 0.02).mean()), 3), within5=round(float(((q - 1).abs() <= 0.05).mean()), 3),
                            plan_median=round(float(qp.median()), 4)))
    by_kind = []
    for (noise, kind), g in df[df["scenario"] == "clean"].groupby(["noise", "kind"], sort=False):
        for v in ("v7", "v8"):
            ok = g[v + "_conf"] >= 1
            q = (g[v] / g["true_sloped"])[ok]
            by_kind.append(dict(noise=noise, kind=kind, ver=v, usable=int(ok.sum()), median=round(float(q.median()), 4), p10=round(float(q.quantile(.1)), 4), p90=round(float(q.quantile(.9)), 4)))
    return pd.DataFrame(out), pd.DataFrame(by_kind)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=40, help="roofs per (noise model, scenario, roof kind)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--dens", default="8,11")
    ap.add_argument("--noise", default="strip,point")
    ap.add_argument("--bldg", action="store_true", help="give roof points the building class (as GTA_2023 has)")
    ap.add_argument("--out", default=os.path.join(JOB1, "out", "v8", "synth.parquet"))
    a = ap.parse_args()
    df = run(a.n, a.seed, tuple(float(v) for v in a.dens.split(",")), tuple(a.noise.split(",")), a.bldg)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    df.to_parquet(a.out, index=False)
    s, k = summary(df)
    import pandas as pd
    pd.set_option("display.width", 200)
    print("\nmeasured / true sloped area, usable results (conf >= 1). Synthetic: a bug finder, not an accuracy figure.\n")
    print(s.to_string(index=False))
    print("\nclean scenes by roof kind\n")
    print(k.to_string(index=False))
