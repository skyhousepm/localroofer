#!/usr/bin/env python3
"""match_v2_ruletest.py - does the "roofs next door are the same size" rule protect the estimate?

  python3 match_v2_ruletest.py [--city Brampton]

In Brampton (and Markham) the true footprint of each address is known.  The points are re-placed by number
interpolation along the block (what Mississauga's points look like), version 2 ties them, and the export's rule
(pipeline/merge_export.py place_rules: publish only when the two nearest main footprints are within 15% of the tied
one's area, or none is within 35 m) decides which ties are shown.  Reported: of the shown addresses, how often the
measured roof (sloped area in out/merged_v8.parquet) of the tied footprint is within 10 / 15% of the true one's."""
import argparse, os, sys, json
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(H, "v2work"))
from sim import *          # noqa
import pandas as pd
from scipy.spatial import cKDTree

ap = argparse.ArgumentParser(); ap.add_argument("--city", default="Brampton"); a_ = ap.parse_args()
R = roads()
a, pt, b, g = load(a_.city); ux, F, tb, truth = truth_frame(pt, b, g, R)
J = os.path.dirname(H)
mg = pd.read_parquet(os.path.join(J, "out", "merged_v8.parquet"), columns=["bid", "sloped_m2", "conf"])
sl = b["bid"].map(mg[mg["conf"] >= 1].set_index("bid")["sloped_m2"]).to_numpy(dtype=float)
ar = b.area_m2.to_numpy()
mainb = np.flatnonzero(ar >= 60)
xy = np.c_[b.x.to_numpy(), b.y.to_numpy()][mainb]
d, ix = cKDTree(xy).query(xy, k=3)
nb = np.maximum(np.abs(ar[mainb][ix[:, 1]] - ar[mainb]), np.abs(ar[mainb][ix[:, 2]] - ar[mainb])) / ar[mainb] * 100
ok = np.zeros(len(b), bool); ok[mainb] = (nb <= 15.0) | (d[:, 1] > 35.0)
nbf = np.full(len(b), 1e9); nbf[mainb] = np.where(d[:, 1] > 35.0, 0.0, nb)
out = {}
for label, kw in [("interpolated +-12%, shift 5 m, jitter 2 m", dict(blk_share=1.0)), ("interpolated +-20%, shift 8 m, jitter 3 m", dict(blk_share=1.0, da=0.2, sb=8, sj=3))]:
    rng = np.random.default_rng(1); new, moved = move(ux, F, tb, g, rng, pt=pt, **kw)
    ub = M.match_points(new, pt.sn.to_numpy(), pt.num.to_numpy(), g, ar, b["class"].to_numpy(dtype=object), b.minor.to_numpy(), R,
                        w_pt=pt.w.to_numpy(), log=lambda s: None)[0]
    have = moved & (truth >= 0) & (ub >= 0)
    t = truth[have]; u = ub[have]
    both = np.isfinite(sl[t]) & np.isfinite(sl[u])          # both roofs measured and priced
    rel = np.abs(sl[u] - sl[t]) / sl[t] * 100
    shown = ok[u]
    def blk(m):
        m = m & both
        return dict(n=int(m.sum()), right_house_pct=round(100 * float((u[m] == t[m]).mean()), 1),
                    roof_within_10_pct=round(100 * float((rel[m] <= 10).mean()), 1), roof_within_15_pct=round(100 * float((rel[m] <= 15).mean()), 1),
                    roof_off_over_25_pct=round(100 * float((rel[m] > 25).mean()), 1))
    out[label] = dict(tied=int(have.sum()), shown_share=round(float(shown.mean()), 3), all_ties=blk(np.ones(len(u), bool)), shown=blk(shown), not_shown=blk(~shown))
    print(label, json.dumps(out[label]), flush=True)
    for th in (10, 15, 20, 25, 30, 40, 1e8):
        m = (nbf[u] <= th) & both
        print("   next door within %g%%: shown %.2f  roof within 15%%: %.1f  off over 25%%: %.1f" % (th, (nbf[u] <= th).mean(), 100 * (rel[m] <= 15).mean(), 100 * (rel[m] > 25).mean()), flush=True)
json.dump(out, open(os.path.join(H, "match_v2_ruletest_%s.json" % a_.city.lower()), "w"), indent=1)
