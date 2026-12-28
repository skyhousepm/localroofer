#!/usr/bin/env python3
"""match_v2_simtest.py - recovery test for the address-to-building assignment on simulated frontage points.

  python3 match_v2_simtest.py [--city Brampton] [--quick]

In a municipality whose address points lie inside the footprints (Brampton, Markham) the true footprint of each such
address is known.  Each of those points is moved from its building towards its street, to a random place between the
centre line and the front of the building (frontage placement), optionally with noise along the street, with footprints
deleted in patches (missing footprints), or re-placed by number interpolation along the block with stretch and shift
(what Mississauga's points look like).  Version 1 (match.py: nearest within 15 m, then its "moved" and "far" steps) and
version 2 (match_v2.py, full re-match, and keep mode on top of the version-1 result) then tie the moved points.
right = the true footprint, wrong = another footprint, untied = none; for addresses whose footprint was deleted,
"gone_tied" = share tied to some other footprint (always wrong).  About 1.5 GB of memory, 2-3 minutes per scenario.
Helper code: v2work/sim.py (moving the points), v2work/city.py (loading one municipality).
"""
import argparse, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "v2work"))
from sim import *          # noqa: brings np, M (match_v2), load, roads, truth_frame, move, delete_patches, run_v1, score


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--city", default="Brampton")
    ap.add_argument("--quick", action="store_true", help="first scenario only")
    a_ = ap.parse_args()
    R = roads()
    a, pt, b, g = load(a_.city); ux, F, tb, truth = truth_frame(pt, b, g, R)

    def run(new, g, b, keep_b=None):
        kh = None if keep_b is None else np.where(keep_b >= 0, 2, 0).astype(np.int8)
        return M.match_points(new, pt.sn.to_numpy(), pt.num.to_numpy(), g, b.area_m2.to_numpy(), b["class"].to_numpy(dtype=object), b.minor.to_numpy(), R,
                              w_pt=pt.w.to_numpy(), log=lambda s: None, keep_b=keep_b, keep_how=kh)[0]

    scen = [("frontage placement only", dict(), 0),
            ("frontage + 2 m noise along the street", dict(sigma=2.0), 0),
            ("frontage + 2 m noise, 30% of 250 m squares lose 85% of their footprints", dict(sigma=2.0), 0.3),
            ("interpolated along the block: stretch +-12%, shift sd 5 m, jitter 2 m", dict(blk_share=1.0), 0),
            ("interpolated along the block: stretch +-20%, shift sd 8 m, jitter 3 m", dict(blk_share=1.0, da=0.2, sb=8, sj=3), 0)]
    for label, kw, dele in scen[:1] if a_.quick else scen:
        rng = np.random.default_rng(1); new, moved = move(ux, F, tb, g, rng, pt=pt, **kw)
        if dele:
            keep = delete_patches(b, rng, share=dele); bk = b[keep].reset_index(drop=True); gk = g[keep]; back = np.flatnonzero(keep)
        else:
            keep = None; bk = b; gk = g; back = np.arange(len(b))
        full = lambda u: np.where(u >= 0, back[np.maximum(u, 0)], -1)
        u1l = run_v1(new, gk, bk)
        print(label)
        print("   version 1          ", score(full(u1l), truth, moved, keep))
        print("   version 2 (full)   ", score(full(run(new, gk, bk)), truth, moved, keep), flush=True)
        print("   version 2 (keep)   ", score(full(run(new, gk, bk, keep_b=u1l)), truth, moved, keep), flush=True)


if __name__ == "__main__":
    main()
