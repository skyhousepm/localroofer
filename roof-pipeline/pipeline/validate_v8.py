#!/usr/bin/env python3
"""validate_v8.py - the checks behind V8.md (no ground truth exists on this machine).

  python3 validate_v8.py collect      # measure the 10 validation tiles: 3 flights x {base, jit, shrink}; one core
  python3 validate_v8.py report       # numbers -> JOB1/out/v8/val/v8_checks.json + printed tables

collect  runs measure_v8 on the validation tiles of validate.py for GTA2015, York_2019 and GTA_2023
         with the footprints as delivered (base), every footprint moved 0.5 m in a random direction
         (jit) and every footprint shrunk by 0.5 m (shrink).  Unlike validate.py (version 7) the
         NEIGHBOURS' footprints are spoiled too: version 8 uses them to decide where one roof ends
         and the next begins, so leaving them right would flatter it.  With the base run of the
         two older flights it also runs version 7 on the same points, in the same process, to time
         the two against each other.  Point clouds come from JOB1/out/v8/cache (v8cache.py).
report   1 footprint sensitivity: change of the published (merged) sloped area, base -> spoiled
         2 cross-flight repeatability against version 7 (JOB1/out/validation) on the same houses
         3 the three flights against each other; houses that changed between 2019 and 2023
         4 time per tile
"""
import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import sys, time, json, glob, argparse, datetime
HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(1, os.path.join(JOB1, "data"))
from validate import TILES, VARIANTS, variant_polys
VAL8 = os.path.join(JOB1, "out", "v8", "val")
VAL7 = os.path.join(JOB1, "out", "validation")
FLIGHTS = ["GTA2015", "York_2019", "GTA_2023"]
PAIRS = [("GTA2015", "York_2019"), ("York_2019", "GTA_2023"), ("GTA2015", "GTA_2023")]


# ----------------------------------------------------------------------------- collect
def collect(tiles=None, flights=None, variants=None):
    import numpy as np
    import measure as M7, measure_v8 as M8, v8cache
    from run_tiles import tile_frame
    os.makedirs(VAL8, exist_ok=True)
    tlog = open(os.path.join(VAL8, "timing.jsonl"), "a")
    frames = {}
    for v in (variants or VARIANTS):
        for tile in (tiles or TILES):
            for flight in (flights or FLIGHTS):
                out = os.path.join(VAL8, v, flight, tile + ".parquet")
                if os.path.exists(out):
                    continue
                if tile not in frames:
                    frames = {tile: tile_frame(tile)}
                bld = frames[tile]
                polys = np.asarray(bld["geometry"], dtype=object); bids = list(bld["bid"]); mm = bld["measure"].values
                tp = v8cache.get(tile, flight)
                ex, ey = M8.tile_origin(tile)
                missing = [M8.tile_name(ex + 1000 * dx, ey + 1000 * dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
                vp = variant_polys(bids, polys, mm, v)
                t0 = time.time()
                rows = M8.measure_buildings(tp, tile, flight, bids, vp, bld["n_addr"].values, mm, missing_neighbours=missing)
                t8 = time.time() - t0
                df = M8.rows_to_frame(rows)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                df.to_parquet(out + ".tmp", index=False); os.replace(out + ".tmp", out)
                rec = dict(tile=tile, flight=flight, variant=v, houses=len(df), v8_s=round(t8, 1), points=int(tp.n))
                if v == "base" and flight != "GTA_2023":
                    t0 = time.time()
                    M7.measure_buildings(tp, tile, flight, bids, vp, bld["n_addr"].values, mm, missing_neighbours=missing, protect_polys=polys)
                    rec["v7_s"] = round(time.time() - t0, 1)
                tlog.write(json.dumps(rec) + "\n"); tlog.flush()
                print(datetime.datetime.now().strftime("%H:%M:%S"), json.dumps(rec), flush=True)


# ----------------------------------------------------------------------------- report
def _load(root, variant, flights):
    import pandas as pd
    parts = []
    for f in flights:
        for p in sorted(glob.glob(os.path.join(root, variant, f, "*.parquet"))):
            parts.append(pd.read_parquet(p))
    return pd.concat(parts, ignore_index=True) if parts else None


def _block(d):
    import numpy as np
    d = np.asarray(d, float); d = d[np.isfinite(d)]
    if not len(d):
        return dict(n=0)
    return dict(n=int(len(d)), median=round(float(np.median(d)), 2), p90=round(float(np.percentile(d, 90)), 2),
                w1=round(float((d <= 1).mean()), 3), w2=round(float((d <= 2).mean()), 3), w3=round(float((d <= 3).mean()), 3),
                w5=round(float((d <= 5).mean()), 3), w10=round(float((d <= 10).mean()), 3))


def _fmt(b):
    if not b.get("n"):
        return "n=0"
    return "n=%5d  median %5.2f%%  p90 %5.1f%%  within 1/2/3/5/10%%: %3.0f %3.0f %3.0f %3.0f %3.0f" % (
        b["n"], b["median"], b["p90"], 100 * b["w1"], 100 * b["w2"], 100 * b["w3"], 100 * b["w5"], 100 * b["w10"])


def _candidates(m):
    """Pairs both flights could measure cleanly, decided without looking at the other flight."""
    two = m[(m["flights"] == 2) & m["d_pct"].notna()]
    us = two[(two["conf_a"] >= 1) & (two["conf_b"] >= 1) & (two["flat_share"] < 0.3)]
    return us[~us["tree_a"] & ~us["tree_b"]]


def report():
    import numpy as np, pandas as pd
    from merge_export import merge_flights
    res = {"generated": datetime.datetime.now().isoformat(timespec="seconds")}
    P = lambda *a: print(*a, flush=True)
    rows8 = {v: _load(VAL8, v, FLIGHTS) for v in VARIANTS}
    rows7 = {v: _load(VAL7, v, FLIGHTS[:2]) for v in VARIANTS}
    b8 = rows8["base"]
    if b8 is None:
        sys.exit("run `validate_v8.py collect` first")
    grp = lambda t: TILES.get(t, ("other", ""))[0]
    # detached single-address houses: one address, no other footprint within 0.3 m (from the base run of any flight)
    nb = b8.groupby("bid").agg(nb_dist=("nb_dist", "min"), n_addr=("n_addr", "max"), tile=("tile", "first"))
    det = set(nb.index[(nb["n_addr"] <= 1) & ~(nb["nb_dist"] <= 0.3)])
    att = set(nb.index[(nb["nb_dist"] <= 0.3)])
    res["houses"] = dict(attempted=int(len(nb)), detached_single=int(len(det)), attached=int(len(att)),
                         multi_address_not_attached=int(len(nb) - len(det) - len(att)))
    P("houses attempted %d: detached single-address %d, attached (another footprint within 0.3 m) %d, other multi-address %d" % (
        len(nb), len(det), len(att), len(nb) - len(det) - len(att)))

    def merged(rows, flights):
        r = rows[rows["flight"].isin(flights)]
        # complete tiles only
        n = r.groupby("tile")["flight"].nunique()
        r = r[r["tile"].isin(n[n >= len(flights)].index)]
        return merge_flights(r) if len(r) else None

    # ---------------------------------------------------------------- 1 footprint sensitivity
    P("\n== 1. FOOTPRINT SENSITIVITY: change of the published sloped area when the footprints are spoiled ==")
    P("   (houses that are conf 2 with the footprints as delivered; single flight: usable, pitched, no tree flag)")
    res["sensitivity"] = {}

    def sens(name, mb, mv, ver):
        j = mb.set_index("bid").join(mv.set_index("bid"), rsuffix="_v", how="inner")
        out = {}
        for cls, ids in (("detached single-address", det), ("attached", att), ("all", None)):
            x = j if ids is None else j[j.index.isin(ids)]
            ch = 100 * (x["sloped_m2_v"] - x["sloped_m2"]) / x["sloped_m2"]
            lost = float(ch.isna().mean()) if len(ch) else float("nan")
            b = _block(ch.abs()); b["signed_median"] = round(float(ch.median()), 2) if len(ch) else None
            b["no_value_after"] = round(lost, 3); b["conf0_after"] = round(float((x["conf_v"] == 0).mean()), 3) if len(x) else None
            b["still_top_conf"] = round(float((x["conf_v"] >= x["conf"]).mean()), 3) if len(x) else None
            out[cls] = b
            P("   %-3s %-22s %-7s %-25s %s  signed %+.2f%%  conf 0 after: %.0f%%" % (ver, name[0], name[1], cls, _fmt(b), b.get("signed_median") or 0, 100 * (b["conf0_after"] or 0)))
        return out

    for pair in PAIRS + [("GTA_2023",)]:
        for ver, rows in (("v7", rows7), ("v8", rows8)):
            if rows["base"] is None or not set(pair) <= set(rows["base"]["flight"].unique()):
                continue
            if len(pair) == 2:
                mb = merged(rows["base"], pair)
                mb = mb[mb["conf"] == 2]
            else:
                mb = rows["base"][rows["base"]["flight"] == pair[0]]
                mb = mb[(mb["conf"] >= 1) & (mb["flat_share"] < 0.3) & ~mb["tree_flag"].astype(bool)]
            for v in VARIANTS[1:]:
                if rows[v] is None or not set(pair) <= set(rows[v]["flight"].unique()):
                    continue
                mv = merged(rows[v], pair) if len(pair) == 2 else rows[v][rows[v]["flight"] == pair[0]]
                res["sensitivity"]["%s|%s|%s" % (ver, "+".join(pair), v)] = sens(("+".join(pair), v), mb, mv, ver)

    # ---------------------------------------------------------------- 2 repeatability
    P("\n== 2. CROSS-FLIGHT REPEATABILITY of sloped_m2 (|a - b| / mean), conf-2 candidates ==")
    res["repeat"] = {}
    m7 = merged(rows7["base"], PAIRS[0]) if rows7["base"] is not None else None
    c7 = _candidates(m7) if m7 is not None else None
    for pair in PAIRS:
        if not set(pair) <= set(b8["flight"].unique()):
            continue
        m8 = merged(b8, pair)
        m8["group"] = m8["tile"].map(grp)
        c8 = _candidates(m8)
        key = "+".join(pair)
        r = dict(v8_candidates=_block(c8["d_pct"]), v8_conf2=int((m8["conf"] == 2).sum()), v8_conf1=int((m8["conf"] == 1).sum()), v8_conf0=int((m8["conf"] == 0).sum()),
                 v8_signed_median_newer_minus_older=round(float((100 * (c8["sloped_b"] - c8["sloped_a"]) / ((c8["sloped_a"] + c8["sloped_b"]) / 2)).median()), 2),
                 v8_by_group={g: _block(x["d_pct"]) for g, x in c8.groupby("group")},
                 v8_detached=_block(c8[c8["bid"].isin(det)]["d_pct"]), v8_attached=_block(c8[c8["bid"].isin(att)]["d_pct"]))
        P("   v8 %-20s candidates           %s   (signed newer-older %+.2f%%; conf 2/1/0: %d/%d/%d)" % (key, _fmt(r["v8_candidates"]), r["v8_signed_median_newer_minus_older"], r["v8_conf2"], r["v8_conf1"], r["v8_conf0"]))
        P("      %-20s detached single-addr %s" % ("", _fmt(r["v8_detached"])))
        P("      %-20s attached             %s" % ("", _fmt(r["v8_attached"])))
        for g, bl in r["v8_by_group"].items():
            P("      %-20s %-20s %s" % ("", g, _fmt(bl)))
        if pair == PAIRS[0] and c7 is not None:
            c7 = c7.copy(); c7["group"] = c7["tile"].map(grp)
            r["v7_candidates"] = _block(c7["d_pct"])
            r["v7_conf2"] = int((m7["conf"] == 2).sum()); r["v7_conf1"] = int((m7["conf"] == 1).sum()); r["v7_conf0"] = int((m7["conf"] == 0).sum())
            r["v7_by_group"] = {g: _block(x["d_pct"]) for g, x in c7.groupby("group")}
            P("   v7 %-20s candidates           %s   (conf 2/1/0: %d/%d/%d)" % (key, _fmt(r["v7_candidates"]), r["v7_conf2"], r["v7_conf1"], r["v7_conf0"]))
            for g, bl in r["v7_by_group"].items():
                P("      %-20s %-20s %s" % ("", g, _fmt(bl)))
            both = set(c7["bid"]) & set(c8["bid"])
            s7 = c7[c7["bid"].isin(both)]; s8 = c8[c8["bid"].isin(both)]
            r["same_houses"] = dict(n=len(both), v7=_block(s7["d_pct"]), v8=_block(s8["d_pct"]),
                                    v7_by_group={g: _block(x["d_pct"]) for g, x in s7.groupby("group")},
                                    v8_by_group={g: _block(x["d_pct"]) for g, x in s8.groupby("group")},
                                    v7_detached=_block(s7[s7["bid"].isin(det)]["d_pct"]), v8_detached=_block(s8[s8["bid"].isin(det)]["d_pct"]))
            P("   SAME HOUSES (candidates under both versions):")
            P("      v7 %s" % _fmt(r["same_houses"]["v7"]))
            P("      v8 %s" % _fmt(r["same_houses"]["v8"]))
            for g in r["same_houses"]["v7_by_group"]:
                P("      %-18s v7 %s" % (g, _fmt(r["same_houses"]["v7_by_group"][g])))
                P("      %-18s v8 %s" % ("", _fmt(r["same_houses"]["v8_by_group"].get(g, dict(n=0)))))
            P("      detached single    v7 %s" % _fmt(r["same_houses"]["v7_detached"]))
            P("      %-18s v8 %s" % ("", _fmt(r["same_houses"]["v8_detached"])))
            # level: version 8 against version 7 on the same houses (merged values)
            j = m7.set_index("bid")[["sloped_m2", "roof_plan_m2", "plan_m2", "conf", "tile"]].join(m8.set_index("bid")[["sloped_m2", "roof_plan_m2", "conf"]], rsuffix="_8", how="inner")
            j = j[(j["conf"] >= 1) & (j["conf_8"] >= 1)]
            j["group"] = j["tile"].map(grp)
            r["level"] = dict(n=int(len(j)), v8_over_v7_median=round(float((j["sloped_m2_8"] / j["sloped_m2"]).median()), 3),
                              v7_plan_over_footprint=round(float((j["roof_plan_m2"] / j["plan_m2"]).median()), 3),
                              v8_plan_over_footprint=round(float((j["roof_plan_m2_8"] / j["plan_m2"]).median()), 3),
                              by_tile={t: dict(v8_over_v7=round(float((x["sloped_m2_8"] / x["sloped_m2"]).median()), 3),
                                               v7_plan_fp=round(float((x["roof_plan_m2"] / x["plan_m2"]).median()), 3),
                                               v8_plan_fp=round(float((x["roof_plan_m2_8"] / x["plan_m2"]).median()), 3)) for t, x in j.groupby("tile")})
            P("   LEVEL: published sloped area v8 / v7, median %.3f (n=%d); roof plan / footprint: v7 %.3f, v8 %.3f" % (
                r["level"]["v8_over_v7_median"], len(j), r["level"]["v7_plan_over_footprint"], r["level"]["v8_plan_over_footprint"]))
            for t, x in r["level"]["by_tile"].items():
                P("      %s %-28s v8/v7 %.3f   plan/footprint v7 %.3f  v8 %.3f" % (t, TILES[t][1], x["v8_over_v7"], x["v7_plan_fp"], x["v8_plan_fp"]))
        res["repeat"][key] = r

    # ---------------------------------------------------------------- registration
    ok = b8[(b8["conf"] >= 1)]
    res["registration"] = {}
    P("\n== footprint displacement found (median shift of the footprint to its roof, m) ==")
    for t in TILES:
        row = {}
        for f in FLIGHTS:
            x = ok[(ok["tile"] == t) & (ok["flight"] == f)]
            if len(x):
                row[f] = dict(dx=round(float(x["reg_dx"].median()), 2), dy=round(float(x["reg_dy"].median()), 2),
                              dist=round(float(np.hypot(x["reg_dx"], x["reg_dy"]).median()), 2))
        res["registration"][t] = row
        P("   %s %-28s %s" % (t, TILES[t][1], "   ".join("%s dx %+.2f dy %+.2f |%.2f|" % (f[:8], v["dx"], v["dy"], v["dist"]) for f, v in row.items())))

    # ---------------------------------------------------------------- 3 three flights
    P("\n== 3. THREE FLIGHTS ==")
    res["three"] = {}
    piv = {}
    for f in FLIGHTS:
        x = b8[b8["flight"] == f].set_index("bid")
        piv[f] = x
    if all(len(piv[f]) for f in FLIGHTS):
        j = piv[FLIGHTS[0]].join(piv[FLIGHTS[1]], rsuffix="_b", how="inner").join(piv[FLIGHTS[2]].add_suffix("_c"), how="inner")
        okk = (j["conf"] >= 1) & (j["conf_b"] >= 1) & (j["conf_c"] >= 1) & (j["flat_share"] < 0.3)
        notree = ~j["tree_flag"].astype(bool) & ~j["tree_flag_b"].astype(bool) & ~j["tree_flag_c"].astype(bool)
        u = j[okk & notree]
        sa, sb, sc = u["sloped_m2"], u["sloped_m2_b"], u["sloped_m2_c"]
        d = lambda p, q: 200 * (q - p) / (p + q)
        dab, dbc, dac = d(sa, sb), d(sb, sc), d(sa, sc)
        res["three"]["n_usable_all_three_no_tree"] = int(len(u))
        res["three"]["signed_median"] = {"2019-2015": round(float(dab.median()), 2), "2023-2019": round(float(dbc.median()), 2), "2023-2015": round(float(dac.median()), 2)}
        P("   usable, pitched, no tree flag in all three flights: %d houses" % len(u))
        P("   level (signed median): 2019 vs 2015 %+.2f%%, 2023 vs 2019 %+.2f%%, 2023 vs 2015 %+.2f%%" % (dab.median(), dbc.median(), dac.median()))
        for nm, x in (("2015-2019", dab), ("2019-2023", dbc), ("2015-2023", dac)):
            res["three"]["pair_" + nm] = _block(x.abs())
            P("   %s  %s" % (nm, _fmt(res["three"]["pair_" + nm])))
        # published value from each pair against the third flight
        for nm, (p, q, t) in (("2015+2019 vs 2023", (sa, sb, sc)), ("2019+2023 vs 2015", (sb, sc, sa)), ("2015+2023 vs 2019", (sa, sc, sb))):
            agree = (200 * (p - q).abs() / (p + q)) <= 3
            x = (100 * ((p + q) / 2 - t) / t)[agree]
            res["three"]["conf2_" + nm] = dict(_block(x.abs()), signed_median=round(float(x.median()), 2))
            P("   conf-2 value of %s: %s" % (nm, _fmt(res["three"]["conf2_" + nm])))
        # changed between 2019 and 2023: far apart, while 2015 and 2019 agree (so 2019 is not the odd one)
        ch = (dbc.abs() > 10) & (dab.abs() <= 5)
        ch_prev = (dab.abs() > 10) & (dbc.abs() <= 5)
        grew = ch & (dbc > 0)
        res["three"]["changed_2019_2023"] = dict(n=int(ch.sum()), share=round(float(ch.mean()), 4), grew=int(grew.sum()), shrank=int((ch & (dbc < 0)).sum()),
                                                 by_group={g: dict(n=int(x.sum()), of=int(len(x))) for g, x in ch.groupby(u["tile"].map(grp))})
        res["three"]["changed_2015_2019"] = dict(n=int(ch_prev.sum()), share=round(float(ch_prev.mean()), 4), grew=int((ch_prev & (dab > 0)).sum()))
        P("   changed 2019 -> 2023 (over 10%% apart while 2015 and 2019 agree within 5%%): %d of %d = %.1f%% (%d larger, %d smaller)" % (
            ch.sum(), len(u), 100 * ch.mean(), grew.sum(), (ch & (dbc < 0)).sum()))
        P("   same test one step earlier, 2015 -> 2019 (2019 and 2023 agree): %d = %.1f%% (%d larger)" % (ch_prev.sum(), 100 * ch_prev.mean(), (ch_prev & (dab > 0)).sum()))
        # everything measured by 2019 and 2023, any tree flag: eave height jump = rebuilt / storey added
        w = j[(j["conf_b"] >= 1) & (j["conf_c"] >= 1)]
        jump = (w["eave_m_c"] - w["eave_m_b"]).abs() > 1.5
        big = (200 * (w["sloped_m2_c"] - w["sloped_m2_b"]).abs() / (w["sloped_m2_c"] + w["sloped_m2_b"])) > 25
        res["three"]["rebuilt_2019_2023"] = dict(of=int(len(w)), eave_jump_over_1p5m=int(jump.sum()), area_over_25pct=int(big.sum()), both=int((jump & big).sum()))
        P("   2019 vs 2023, every house both could measure (%d): eave height moved over 1.5 m on %d, area over 25%% apart on %d, both on %d" % (len(w), jump.sum(), big.sum(), (jump & big).sum()))
        # how many houses reach the top confidence with two flights, and with any two of three
        jj = piv[FLIGHTS[0]].join(piv[FLIGHTS[1]], rsuffix="_b", how="outer").join(piv[FLIGHTS[2]].add_suffix("_c"), how="outer")
        def clean(sfx):
            return jj["sloped_m2" + sfx].where((jj["conf" + sfx] >= 1) & (jj["flat_share" + sfx] < 0.3) & ~jj["tree_flag" + sfx].fillna(True).astype(bool))
        A, B, C = clean(""), clean("_b"), clean("_c")
        near = lambda p, q: (200 * (p - q).abs() / (p + q)) <= 3
        ab, bc, ac = near(A, B), near(B, C), near(A, C)
        res["three"]["conf2_counts"] = dict(houses=int(len(jj)), p2015_2019=int(ab.sum()), p2019_2023=int(bc.sum()), p2015_2023=int(ac.sum()),
                                            any_pair=int((ab | bc | ac).sum()), all_pairs=int((ab & bc & ac).sum()))
        P("   houses at top confidence (two clean flights within 3%%), of %d attempted: 2015+2019 %d (%.1f%%), 2019+2023 %d (%.1f%%), 2015+2023 %d (%.1f%%), ANY two of the three %d (%.1f%%)" % (
            len(jj), ab.sum(), 100 * ab.mean(), bc.sum(), 100 * bc.mean(), ac.sum(), 100 * ac.mean(), (ab | bc | ac).sum(), 100 * (ab | bc | ac).mean()))
        for nm, (p, q, t, pair) in (("2015+2019 against 2023", (A, B, C, ab)), ("2019+2023 against 2015", (B, C, A, bc))):
            x = (100 * (t / ((p + q) / 2) - 1))[pair & t.notna()]
            res["three"]["third_" + nm] = dict(n=int(len(x)), over5=round(float((x.abs() > 5).mean()), 4), larger5=round(float((x > 5).mean()), 4), smaller5=round(float((x < -5).mean()), 4),
                                               over10=round(float((x.abs() > 10).mean()), 4), over25=round(float((x.abs() > 25).mean()), 4))
            P("   top-confidence value of %s (n=%d): the third flight is over 5%% away on %.1f%% (larger %.1f%%, smaller %.1f%%), over 10%% on %.1f%%, over 25%% on %.1f%%" % (
                nm, len(x), 100 * (x.abs() > 5).mean(), 100 * (x > 5).mean(), 100 * (x < -5).mean(), 100 * (x.abs() > 10).mean(), 100 * (x.abs() > 25).mean()))
        # usable share and tree flags per flight
        for f in FLIGHTS:
            x = piv[f]
            res["three"]["flight_" + f] = dict(houses=int(len(x)), usable=int((x["conf"] >= 1).sum()), tree_flag=round(float(x.loc[x["conf"] >= 1, "tree_flag"].astype(bool).mean()), 3),
                                               dens_median=round(float(x["dens"].median()), 1), plan_over_footprint=round(float((x["roof_plan_m2"] / x["plan_m2"])[x["conf"] >= 1].median()), 3))
            P("   %-10s usable %d of %d, tree flag on %.0f%% of usable, %.1f points/m2, roof plan / footprint %.3f" % (
                f, res["three"]["flight_" + f]["usable"], len(x), 100 * res["three"]["flight_" + f]["tree_flag"], res["three"]["flight_" + f]["dens_median"], res["three"]["flight_" + f]["plan_over_footprint"]))

    # ---------------------------------------------------------------- 4 time
    P("\n== 4. TIME ==")
    tl = [json.loads(l) for l in open(os.path.join(VAL8, "timing.jsonl"))] if os.path.exists(os.path.join(VAL8, "timing.jsonl")) else []
    t = pd.DataFrame(tl)
    res["time"] = {}
    if len(t):
        tb = t[t["variant"] == "base"].drop_duplicates(["tile", "flight"], keep="last")
        for f in FLIGHTS:
            x = tb[tb["flight"] == f]
            if not len(x):
                continue
            rec = dict(tiles=int(len(x)), houses=int(x["houses"].sum()), v8_s_per_tile=round(float(x["v8_s"].mean()), 1), v8_ms_per_house=round(float(1000 * x["v8_s"].sum() / x["houses"].sum()), 1))
            if "v7_s" in x and x["v7_s"].notna().any():
                rec["v7_s_per_tile"] = round(float(x["v7_s"].mean()), 1); rec["v7_ms_per_house"] = round(float(1000 * x["v7_s"].sum() / x["houses"].sum()), 1)
                rec["measure_ratio"] = round(float(x["v8_s"].sum() / x["v7_s"].sum()), 2)
            res["time"][f] = rec
            P("   %-10s measuring only, same points, same process: %s" % (f, json.dumps(rec)))
    json.dump(res, open(os.path.join(VAL8, "v8_checks.json"), "w"), indent=1)
    P("\nwritten: %s" % os.path.join(VAL8, "v8_checks.json"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["collect", "report"])
    ap.add_argument("--tiles", default="")
    ap.add_argument("--flights", default="")
    ap.add_argument("--variants", default="")
    a = ap.parse_args()
    if a.cmd == "collect":
        collect([t for t in a.tiles.split(",") if t] or None, [f for f in a.flights.split(",") if f] or None, [v for v in a.variants.split(",") if v] or None)
    else:
        report()
