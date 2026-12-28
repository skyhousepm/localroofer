#!/usr/bin/env python3
"""match_v2_report.py - before / after numbers for the address-to-building assignment, per municipality.

  python3 match_v2_report.py [--v2-dir JOB1/data] [--suffix _v2] [--json OUT.json]

Reads JOB1/data/addresses.parquet + buildings.parquet (version 1) and addresses<suffix>.parquet (version 2); only a few
columns, about 1 GB of memory.  All counts are civic addresses (number + street; units collapse), as in the export.

  tied / untied       civic addresses with / without a footprint
  shared %            share of tied addresses on a footprint that holds 2 or more addresses
  det=1 %             share of OSM-tagged detached houses (class "detached", 40-600 m2) with exactly one address
  det 0 / det 2+      ... with none / with two or more
  house0              footprints of 40-600 m2 (not sheds or garages) with no address
  mixed               footprints holding odd and even numbers of the same street
  order %             house-number order check, which the assignment itself does not use: for three consecutive tied
                      numbers of one street and parity (number steps of at most 8) on three different footprints, the
                      middle footprint has to lie between the outer two (it is nearer to each than they are to each
                      other).  Share of such triples that fail.
  same / moved / untied+ / tied+   version 1 -> version 2: same footprint, other footprint, lost its tie, gained one
  to unmeasured       version-2 addresses on a house-sized footprint that had no address in version 1 (no roof
                      measurement exists for it yet)
"""
import argparse
import json
import os

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data")
MINOR_CLASSES = ["garage", "garages", "shed", "outbuilding", "roof", "carport", "shelter", "hut", "greenhouse"]


def order_fail(c, bx, by):
    """c: civic addresses of one municipality (street, num, bi >= 0).  -> (triples, failures)"""
    c = c[(c.num > 0) & (c.bi >= 0)].sort_values(["street", "par", "num"])
    st = c.street.to_numpy(); par = c.par.to_numpy(); num = c.num.to_numpy(); bi = c.bi.to_numpy()
    if len(c) < 3:
        return 0, 0
    A, B, C = bi[:-2], bi[1:-1], bi[2:]
    ok = (st[:-2] == st[2:]) & (par[:-2] == par[2:]) & (num[1:-1] - num[:-2] <= 8) & (num[2:] - num[1:-1] <= 8) & (A != B) & (B != C) & (A != C)
    A, B, C = A[ok], B[ok], C[ok]
    dab = np.hypot(bx[A] - bx[B], by[A] - by[B]); dbc = np.hypot(bx[B] - bx[C], by[B] - by[C]); dac = np.hypot(bx[A] - bx[C], by[A] - by[C])
    near = (dab < 150) & (dbc < 150)
    fail = near & ((dac < dab) | (dac < dbc))
    return int(near.sum()), int(fail.sum())


def block(c, b, bcity, city):
    """c civic addresses of the municipality with bi; b buildings table -> dict"""
    t = c[c.bi >= 0]
    n = np.bincount(t.bi.to_numpy(), minlength=len(b))
    inb = bcity == city
    det = inb & (b["class"].to_numpy(dtype=object) == "detached") & b.house.to_numpy()
    nd = n[det]
    pm = t[t.num > 0].groupby(["bi", "street"]).par.nunique()
    tri, fail = order_fail(c, b.x.to_numpy(), b.y.to_numpy())
    return dict(addresses=int(len(c)), tied=int(len(t)), untied=int(len(c) - len(t)),
                shared_pct=round(100 * float((n[t.bi.to_numpy()] >= 2).mean()), 1) if len(t) else None,
                detached=int(det.sum()), det1_pct=round(100 * float((nd == 1).mean()), 1) if len(nd) else None,
                det0_pct=round(100 * float((nd == 0).mean()), 1) if len(nd) else None, det2p_pct=round(100 * float((nd >= 2).mean()), 1) if len(nd) else None,
                house0=int((inb & b.house.to_numpy() & (n == 0)).sum()), house2p=int((inb & b.house.to_numpy() & (n >= 2)).sum()),
                mixed=int((pm > 1).groupby(level=0).any().sum()) if len(pm) else 0,
                order_triples=tri, order_fail_pct=round(100 * fail / tri, 2) if tri else None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--v2-dir", default=DATA)
    ap.add_argument("--suffix", default="_v2")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    cols = ["number", "street", "city", "bid", "bid_how"]
    a1 = pq.read_table(os.path.join(DATA, "addresses.parquet"), columns=cols).to_pandas()
    a2 = pq.read_table(os.path.join(a.v2_dir, "addresses%s.parquet" % a.suffix), columns=["bid", "bid_how"]).to_pandas()
    b = pq.read_table(os.path.join(DATA, "buildings.parquet"), columns=["bid", "x", "y", "area_m2", "class", "subtype", "city", "n_addr"]).to_pandas()
    minor = (b["class"].isin(MINOR_CLASSES) | (b.subtype == "outbuilding") | (b.area_m2 < 25)).to_numpy()
    b["house"] = ~minor & b.area_m2.between(40, 600).to_numpy()
    bidx = pd.Series(np.arange(len(b)), index=b.bid.to_numpy())
    a1["bi"] = bidx.reindex(a1.bid).fillna(-1).to_numpy().astype(np.int64)
    a1["bi2"] = bidx.reindex(a2.bid).fillna(-1).to_numpy().astype(np.int64)
    a1["how2"] = a2.bid_how.to_numpy(dtype=object); del a2
    a1["num"] = pd.to_numeric(a1.number.str.extract(r"^(\d+)")[0], errors="coerce").fillna(0).astype(np.int64)
    a1["par"] = a1.num % 2
    # one row per civic address: the tie of the first row that has one (units of one number share the point)
    a1["_t1"] = a1.bi < 0; a1["_t2"] = a1.bi2 < 0
    c1 = a1.sort_values("_t1", kind="stable").drop_duplicates(["city", "street", "number"])[["city", "street", "number", "num", "par", "bi", "bid_how"]]
    c2 = a1.sort_values("_t2", kind="stable").drop_duplicates(["city", "street", "number"])[["city", "street", "number", "bi2", "how2"]]
    c = c1.merge(c2, on=["city", "street", "number"])
    bcity = b.city.to_numpy(dtype=object)
    nv1 = b.n_addr.to_numpy()
    out = {}
    order = c.city.value_counts().index.tolist()
    for city in order + ["ALL"]:
        cc = c if city == "ALL" else c[c.city == city]
        v1 = block(cc[["street", "num", "par", "bi"]], b, bcity if city != "ALL" else np.full(len(b), "ALL", dtype=object), city)
        v2 = block(cc[["street", "num", "par"]].assign(bi=cc.bi2.to_numpy()), b, bcity if city != "ALL" else np.full(len(b), "ALL", dtype=object), city)
        t1 = cc.bi.to_numpy() >= 0; t2 = cc.bi2.to_numpy() >= 0; same = t1 & t2 & (cc.bi.to_numpy() == cc.bi2.to_numpy())
        newb = cc.bi2.to_numpy()[t2]
        ch = dict(same=int(same.sum()), moved=int((t1 & t2 & ~same).sum()), lost_tie=int((t1 & ~t2).sum()), gained_tie=int((~t1 & t2).sum()),
                  to_unmeasured=int(((nv1[newb] == 0) & b.house.to_numpy()[newb]).sum()),
                  lost_tie_by_v1_how={str(k): int(v) for k, v in cc.bid_how[t1 & ~t2].value_counts().items()},
                  moved_by_v1_how={str(k): int(v) for k, v in cc.bid_how[t1 & t2 & ~same].value_counts().items()},
                  v2_how={str(k): int(v) for k, v in cc.how2[t2].value_counts().items()})
        out[city] = dict(v1=v1, v2=v2, change=ch)
    hdr = "| municipality | addresses | tied v1 > v2 | untied v1 > v2 | shared % v1 > v2 | det=1 % v1 > v2 | det 0 % | det 2+ % | house0 v1 > v2 | mixed v1 > v2 | order fail % v1 > v2 |"
    print(hdr); print("|" + "---|" * 11)
    for city, r in out.items():
        u, v = r["v1"], r["v2"]
        print(f"| {city} | {u['addresses']} | {u['tied']} > {v['tied']} | {u['untied']} > {v['untied']} | {u['shared_pct']} > {v['shared_pct']} | {u['det1_pct']} > {v['det1_pct']} | "
              f"{u['det0_pct']} > {v['det0_pct']} | {u['det2p_pct']} > {v['det2p_pct']} | {u['house0']} > {v['house0']} | {u['mixed']} > {v['mixed']} | {u['order_fail_pct']} > {v['order_fail_pct']} |")
    print()
    print("| municipality | same footprint | other footprint | lost its tie | gained a tie | on a footprint not measured yet |"); print("|" + "---|" * 6)
    for city, r in out.items():
        h = r["change"]
        print(f"| {city} | {h['same']} | {h['moved']} | {h['lost_tie']} | {h['gained_tie']} | {h['to_unmeasured']} |")
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
