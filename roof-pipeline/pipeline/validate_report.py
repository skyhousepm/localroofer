#!/usr/bin/env python3
"""validate_report.py - turns the validation measurements (validate.py collect) and whatever the
batch has produced so far into numbers: JOB1/out/validation/validation.json and
JOB1/pipeline/VALIDATION.md. Run through `python3 validate.py report`."""
import os, sys, json, glob, datetime
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
VAL = os.path.join(JOB1, "out", "validation")
sys.path.insert(0, HERE)
from merge_export import merge_flights, agreement, read_tiles
from validate import TILES, VARIANTS, FLIGHTS


def load_variant(v):
    parts = []
    for f in sorted(glob.glob(os.path.join(VAL, v, "*", "*.parquet"))):
        parts.append(pd.read_parquet(f))
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    # keep only tiles measured by both flights
    n = df.groupby("tile")["flight"].nunique()
    return df[df["tile"].isin(n[n >= 2].index)]


def pct(x):
    return "%.0f%%" % (100 * x)


def block(d):
    d = np.asarray(d, float)
    d = d[np.isfinite(d)]
    if not len(d):
        return dict(n=0)
    return dict(n=int(len(d)), median=round(float(np.median(d)), 2), p90=round(float(np.percentile(d, 90)), 2),
                w2=round(float((d <= 2).mean()), 4), w3=round(float((d <= 3).mean()), 4), w5=round(float((d <= 5).mean()), 4),
                w10=round(float((d <= 10).mean()), 4))


def row(name, b):
    if not b.get("n"):
        return "| %s | 0 | | | | | | |" % name
    return "| %s | %d | %.2f%% | %.1f%% | %s | %s | %s | %s |" % (name, b["n"], b["median"], b["p90"], pct(b["w2"]), pct(b["w3"]), pct(b["w5"]), pct(b["w10"]))


HEAD = "| | houses | median abs diff | 90th pct | within 2% | within 3% | within 5% | within 10% |\n|---|---|---|---|---|---|---|---|"


def report():
    res = {"generated": datetime.datetime.now().isoformat(timespec="seconds")}
    md = []
    base_rows = load_variant("base")
    if base_rows is None:
        sys.exit("run `validate.py collect` first")
    merged = {}
    for v in VARIANTS:
        r = load_variant(v)
        if r is not None:
            merged[v] = merge_flights(r)
    m = merged["base"]
    m["group"] = m["tile"].map(lambda t: TILES.get(t, ("other", ""))[0])
    tiles = sorted(m["tile"].unique())
    two = m[(m["flights"] == 2) & m["d_pct"].notna()]
    usable = two[(two["conf_a"] >= 1) & (two["conf_b"] >= 1)]
    pitched = usable[usable["flat_share"] < 0.3]
    clean = pitched[~pitched["tree_a"] & ~pitched["tree_b"]]
    treed = pitched[pitched["tree_a"] | pitched["tree_b"]]
    single = clean[clean["n_addr"] <= 1]
    res["tiles"] = {t: dict(group=TILES[t][0], place=TILES[t][1], houses=int((m["tile"] == t).sum())) for t in tiles}
    res["houses_attempted"] = int(len(m)); res["houses_two_flights"] = int(len(two))
    res["repeat"] = dict(all_two_flight=block(two["d_pct"]), both_usable=block(usable["d_pct"]), both_usable_pitched=block(pitched["d_pct"]),
                         candidates_clean=block(clean["d_pct"]), tree_flagged=block(treed["d_pct"]),
                         conf2=block(m.loc[m["conf"] == 2, "d_pct"]), conf1_two_flights=block(two.loc[two["conf"] == 1, "d_pct"]),
                         conf0_two_flights=block(two.loc[two["conf"] == 0, "d_pct"]))
    res["conf_counts"] = {str(k): int(v) for k, v in m["conf"].value_counts().sort_index().items()}
    res["conf_counts_pitched_single"] = {str(k): int(v) for k, v in m[(m["flat_share"].fillna(0) < 0.3) & (m["n_addr"] <= 1)]["conf"].value_counts().sort_index().items()}
    res["by_group"] = {}
    for g, x in clean.groupby("group"):
        res["by_group"][g] = block(x["d_pct"])
    res["by_tile"] = {}
    for t in tiles:
        x = clean[clean["tile"] == t]
        allx = m[m["tile"] == t]
        res["by_tile"][t] = dict(block(x["d_pct"]), conf2=int((allx["conf"] == 2).sum()), conf1=int((allx["conf"] == 1).sum()), conf0=int((allx["conf"] == 0).sum()),
                                 flat=int((allx["flat_share"].fillna(0) >= 0.3).sum()),
                                 overhang_ratio=round(float(np.nanmedian(allx["roof_plan_m2"] / allx["plan_m2"])), 3))
    c2 = m[m["conf"] == 2]
    res["other"] = dict(
        pitch_diff_deg=dict(conf2=round(float(c2["d_pitch"].median()), 2), usable=round(float(usable["d_pitch"].median()), 2), usable_p90=round(float(usable["d_pitch"].quantile(.9)), 2)),
        facets=dict(conf2_identical=round(float((c2["facets_a"] == c2["facets_b"]).mean()), 3), conf2_within1=round(float(((c2["facets_a"] - c2["facets_b"]).abs() <= 1).mean()), 3),
                    usable_identical=round(float((usable["facets_a"] == usable["facets_b"]).mean()), 3), usable_within1=round(float(((usable["facets_a"] - usable["facets_b"]).abs() <= 1).mean()), 3)),
        signed_mean_diff_pct_newer_minus_older=round(float((100 * (clean["sloped_b"] - clean["sloped_a"]) / ((clean["sloped_a"] + clean["sloped_b"]) / 2)).mean()), 2))
    # per-flight columns for storeys / plan
    b = base_rows[base_rows["sloped_m2"].notna()]
    pa = b[b["flight"] == FLIGHTS[0]].set_index("bid"); pb = b[b["flight"] == FLIGHTS[1]].set_index("bid")
    jj = pa.join(pb, lsuffix="_a", rsuffix="_b", how="inner")
    jj = jj[(jj["conf_a"] >= 1) & (jj["conf_b"] >= 1)]
    res["other"]["storeys_identical"] = round(float((jj["storeys_a"] == jj["storeys_b"]).mean()), 3)
    res["other"]["eave_diff_m_median"] = round(float((jj["eave_m_a"] - jj["eave_m_b"]).abs().median()), 2)
    res["other"]["roof_plan_diff_pct_median"] = round(float((100 * (jj["roof_plan_m2_a"] - jj["roof_plan_m2_b"]).abs() / jj["roof_plan_m2_a"]).median()), 2)
    res["other"]["slope_factor_diff_pct_median"] = round(float((100 * (jj["slope_factor_a"] - jj["slope_factor_b"]).abs() / jj["slope_factor_a"]).median()), 2)
    res["other"]["tree_flag_share"] = {f: round(float(b[(b["flight"] == f) & (b["conf"] >= 1)]["tree_flag"].mean()), 3) for f in FLIGHTS}
    res["other"]["ms_per_house_median"] = round(float(b["ms"].median()), 1)
    # overhang
    ok = m[(m["conf"] >= 1) & (m["flat_share"] < 0.3)]
    ratio = ok["roof_plan_m2"] / ok["plan_m2"]
    res["overhang"] = dict(n=int(len(ok)), ratio_median=round(float(ratio.median()), 3), ratio_p10=round(float(ratio.quantile(.1)), 3), ratio_p90=round(float(ratio.quantile(.9)), 3),
                           by_group={g: round(float((x["roof_plan_m2"] / x["plan_m2"]).median()), 3) for g, x in ok.groupby("group")},
                           overhang_m_median=round(float(b.loc[b["conf"] >= 1, "overhang_m"].median()), 2),
                           sloped_over_footprint_median=round(float((ok["sloped_m2"] / ok["plan_m2"]).median()), 3))
    # footprint sensitivity
    res["sensitivity"] = {}
    bi = m.set_index("bid")
    for v in VARIANTS[1:]:
        if v not in merged:
            continue
        mv = merged[v].set_index("bid")
        j = bi.join(mv, rsuffix="_v", how="inner")
        twov = mv[(mv["flights"] == 2) & mv["d_pct"].notna()]
        usv = twov[(twov["conf_a"] >= 1) & (twov["conf_b"] >= 1) & (twov["flat_share"] < 0.3)]
        clv = usv[~usv["tree_a"] & ~usv["tree_b"]]
        b2 = j[j["conf"] == 2]
        ch = 100 * (b2["sloped_m2_v"] - b2["sloped_m2"]) / b2["sloped_m2"]
        chp = 100 * (b2["roof_plan_m2_v"] - b2["roof_plan_m2"]) / b2["roof_plan_m2"]
        fp = 100 * (b2["plan_m2_v"] - b2["plan_m2"]) / b2["plan_m2"]
        res["sensitivity"][v] = dict(
            candidates_clean=block(clv["d_pct"]), conf2=block(mv.loc[mv["conf"] == 2, "d_pct"]),
            conf2_count=int((mv["conf"] == 2).sum()), base_conf2_count=int(len(b2)),
            base_conf2_still_conf2=round(float((b2["conf_v"] == 2).mean()), 3), base_conf2_now_conf0=round(float((b2["conf_v"] == 0).mean()), 3),
            value_change_signed_median_pct=round(float(ch.median()), 2), value_change_abs=block(ch.abs()),
            roof_plan_change_signed_median_pct=round(float(chp.median()), 2),
            footprint_area_change_median_pct=round(float(fp.median()), 2),
            footprint_only_method_change_pct=round(float(fp.median()), 2))
    # the batch so far
    try:
        rows, nfiles = read_tiles(os.path.join(JOB1, "out", "tiles"))
        if len(rows):
            mb = merge_flights(rows)
            res["batch"] = dict(tile_files=nfiles, tiles=int(rows["tile"].nunique()), buildings=int(len(mb)),
                                conf_counts={str(k): int(v) for k, v in mb["conf"].value_counts().sort_index().items()},
                                flat_or_mixed=int((mb["flat_share"].fillna(0) >= 0.3).sum()), agreement=agreement(mb))
    except Exception as e:
        res["batch"] = dict(error=str(e))
    os.makedirs(VAL, exist_ok=True)
    json.dump(res, open(os.path.join(VAL, "validation.json"), "w"), indent=1)

    # ------------------------------------------------------------------ markdown
    R = res["repeat"]
    md.append("# Roof measurement: validation\n")
    md.append("Generated %s by `python3 validate.py report` from `JOB1/out/validation/` (numbers also in `validation.json`). measure.py version 7.\n" % res["generated"])
    md.append("## What this is and is not\n")
    md.append("**This is repeatability, not accuracy.** There is no ground truth on this machine: no paid roof report, no roofer's invoice, no tape measure. "
              "Everything below compares two independent LiDAR flights (GTA2015, April 2015, leaf-off, and York_2019, Aug-Sep 2019, leaf-on) measured over the **same footprint polygon**. "
              "Two flights agreeing shows the measurement is stable. It does not show it is right: any error both flights share (a wrong footprint, "
              "a systematic bias in the overhang estimate, a garage counted as house) is invisible here.\n")
    md.append("## Sample\n")
    md.append("%d tiles, %d addressed house-sized footprints attempted, %d measured by both flights.\n" % (len(tiles), res["houses_attempted"], res["houses_two_flights"]))
    md.append("| tile | area | type | houses | conf 2 | conf 1 | conf 0 | of which flat/mixed | clean-pair median diff | roof plan / footprint |\n|---|---|---|---|---|---|---|---|---|---|")
    for t in tiles:
        x = res["by_tile"][t]
        md.append("| %s | %s | %s | %d | %d | %d | %d | %d | %s | %.3f |" % (t, TILES[t][1], TILES[t][0], res["tiles"][t]["houses"], x["conf2"], x["conf1"], x["conf0"], x["flat"],
                                                                 ("%.2f%%" % x["median"]) if x.get("n") else "", x["overhang_ratio"]))
    md.append("\nEdge-of-tile houses were not completed from neighbouring tiles in this validation run (the batch does that), so they sit in conf 0 here.\n")
    md.append("## Cross-flight repeatability of `sloped_m2`\n")
    md.append("Difference = |2019 - 2015| / mean, per house.\n")
    md.append(HEAD)
    md.append(row("every house measured in both flights", R["all_two_flight"]))
    md.append(row("both flights usable on their own (single-flight conf 1)", R["both_usable"]))
    md.append(row("... and pitched (flat_share < 0.3)", R["both_usable_pitched"]))
    md.append(row("**conf-2 candidates**: ... and no tree flag in either flight", R["candidates_clean"]))
    md.append(row("tree-flagged in either flight (never conf 2)", R["tree_flagged"]))
    md.append(row("final conf 2 (candidates within 3%)", R["conf2"]))
    md.append(row("final conf 1, two flights", R["conf1_two_flights"]))
    md.append(row("final conf 0, two flights", R["conf0_two_flights"]))
    c = R["candidates_clean"]
    md.append("\n**The key question.** conf 2 is *defined* as two flights within 3%%, so \"conf-2 houses within 5%%\" is 100%% by construction and says nothing. "
              "The honest reading is the candidates row: of houses that both flights could measure cleanly (decided without looking at the other flight), "
              "**%s are within 2%%, %s within 3%% (these become conf 2), %s within 5%% and %s within 10%%**. "
              "Among final conf-2 houses %s of pairs are within 2%% (median difference %.2f%%). The published conf-2 value is the mean of the two flights, "
              "so its own repeatability error is about half the pair difference: median about %.1f%%.\n" % (
                  pct(c["w2"]), pct(c["w3"]), pct(c["w5"]), pct(c["w10"]), pct(R["conf2"]["w2"]), R["conf2"]["median"], R["conf2"]["median"] / 2))
    md.append("Final confidence over all %d attempted footprints: %s. Over pitched single-address houses only: %s.\n" % (
        res["houses_attempted"], ", ".join("conf %s: %d" % kv for kv in res["conf_counts"].items()), ", ".join("conf %s: %d" % kv for kv in res["conf_counts_pitched_single"].items())))
    md.append("By neighbourhood type (conf-2 candidates):\n")
    md.append(HEAD)
    for g, bl in res["by_group"].items():
        md.append(row(g, bl))
    o = res["other"]
    md.append("\nOther outputs, both flights usable: dominant pitch median difference %.2f deg (90th percentile %.2f); facet count identical in %s, within one in %s "
              "(conf 2: %s / %s); storeys identical in %s; eave height median difference %.2f m. "
              "Where the area difference comes from: roof plan area (overhang estimate) median %.2f%%, slope factor median %.2f%%. "
              "Mean signed difference 2019 minus 2015 among candidates: %+.2f%%. Tree flag raised on %s of usable 2015 roofs and %s of 2019 roofs.\n" % (
                  o["pitch_diff_deg"]["usable"], o["pitch_diff_deg"]["usable_p90"], pct(o["facets"]["usable_identical"]), pct(o["facets"]["usable_within1"]),
                  pct(o["facets"]["conf2_identical"]), pct(o["facets"]["conf2_within1"]), pct(o["storeys_identical"]), o["eave_diff_m_median"],
                  o["roof_plan_diff_pct_median"], o["slope_factor_diff_pct_median"], o["signed_mean_diff_pct_newer_minus_older"],
                  pct(o["tree_flag_share"][FLIGHTS[0]]), pct(o["tree_flag_share"][FLIGHTS[1]])))
    md.append("## Footprint-error sensitivity\n")
    md.append("Same points, footprints deliberately spoiled the same way for both flights: `jit` moves every footprint 0.5 m in a random direction, "
              "`shrink` pulls every edge in by 0.5 m (as if traced at the walls rather than the eaves).\n")
    md.append("| footprints | conf-2 candidates within 2% | within 5% | conf 2 count | base conf-2 still conf 2 | base conf-2 now conf 0 | change in published sloped area (median, signed) | median abs change | changed by under 2% | under 5% | footprint area change |\n|---|---|---|---|---|---|---|---|---|---|---|")
    md.append("| as delivered | %s | %s | %d | | | | | | | |" % (pct(c["w2"]), pct(c["w5"]), R["conf2"]["n"]))
    for v, s in res["sensitivity"].items():
        md.append("| %s | %s | %s | %d | %s | %s | %+.2f%% | %.2f%% | %s | %s | %+.1f%% |" % (
            v, pct(s["candidates_clean"]["w2"]), pct(s["candidates_clean"]["w5"]), s["conf2_count"], pct(s["base_conf2_still_conf2"]), pct(s["base_conf2_now_conf0"]),
            s["value_change_signed_median_pct"], s["value_change_abs"]["median"], pct(s["value_change_abs"]["w2"]), pct(s["value_change_abs"]["w5"]), s["footprint_area_change_median_pct"]))
    md.append("\nReading: cross-flight agreement barely moves when the footprints are spoiled, which is exactly why agreement between flights cannot detect footprint error. "
              "What matters is the right-hand columns: how far the published area moves when the footprint is wrong. "
              "Shrink: a footprint-times-slope method (the first trial) would lose the full footprint-area change in the last column; measuring the roof extent from the points takes back roughly two thirds of it, not all. "
              "Jitter: a pure 0.5 m shift leaves footprint area unchanged, so the trial method would hardly move, while this method moves by a couple of percent and reads slightly high "
              "(the side that gains roof is counted, a strip of bare ground under 0.5 m wide on the other side is not noticed). "
              "Conclusion: a footprint that is off by 0.5 m costs about 2-6% of area, and both flights will agree on the wrong number.\n")
    ov = res["overhang"]
    md.append("## Roof plan area against footprint area\n")
    md.append("Pitched, usable houses (n = %d): `roof_plan_m2 / plan_m2` median **%.3f** (10th-90th percentile %.3f-%.3f); the equivalent uniform overhang is %.2f m median. "
              "By type: %s. `sloped_m2 / plan_m2` median %.3f. The first trial took the footprint as the roof plan, so it under-read these roofs by roughly the overhang ratio.\n" % (
                  ov["n"], ov["ratio_median"], ov["ratio_p10"], ov["ratio_p90"], ov["overhang_m_median"],
                  ", ".join("%s %.3f" % kv for kv in ov["by_group"].items()), ov["sloped_over_footprint_median"]))
    if res.get("batch", {}).get("agreement"):
        bt = res["batch"]; ag = bt["agreement"]
        md.append("## The production batch so far\n")
        md.append("%d tile files (%d tiles), %d buildings; conf counts %s; flat or mixed roofs (not priced) %d.\n" % (
            bt["tile_files"], bt["tiles"], bt["buildings"], bt["conf_counts"], bt["flat_or_mixed"]))
        md.append("| | houses | median abs diff | within 2% | within 5% | within 10% | pitch diff | facets identical |\n|---|---|---|---|---|---|---|---|")
        for k, name in [("both_flights_usable", "both flights usable"), ("both_usable_no_tree", "... and no tree flag"), ("conf2", "conf 2"), ("conf1", "conf 1 (two flights)"), ("conf0", "conf 0 (two flights)")]:
            x = ag[k]
            if x.get("n"):
                md.append("| %s | %d | %.2f%% | %s | %s | %s | %.2f deg | %s |" % (name, x["n"], x["median_abs_diff_pct"], pct(x["within_2pct"]), pct(x["within_5pct"]), pct(x["within_10pct"]), x["median_pitch_diff_deg"], pct(x["facets_identical"])))
        md.append("")
    md.append(open(os.path.join(HERE, "VALIDATION_notes.md")).read())
    open(os.path.join(HERE, "VALIDATION.md"), "w").write("\n".join(md))
    print("\n".join(md[:60]))


if __name__ == "__main__":
    report()
