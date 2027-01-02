#!/usr/bin/env python3
"""merge_export.py - one record per building from all tile outputs, then the public shards.

  python3 merge_export.py --out DIR [--shards 256] [--outlines] [--tiles-dir JOB1/out/tiles]
                          [--addresses JOB1/data/addresses.parquet] [--coverage "City of Toronto"]
  python3 merge_export.py --out DIR --tiles-dir JOB1/out/tiles_v8 --tiles-dir JOB1/out/tiles_v8_2023
  python3 merge_export.py --out DIR ... --match-v2 [--addresses-v2 JOB1/data/addresses_v2.parquet]
  (--match-v2, off by default: take the address-to-building assignment of prep/match_v2.py instead of the
   version-1 one; the roofs are not re-measured, only the addresses on them and the count per roof change)
  (--tiles-dir may be repeated or given as a comma list; each holds <flight>/<tile>.parquet; a directory
   that does not exist yet is skipped.  Default: JOB1/out/tiles)

Merge rules (per building).  Every flight that measured the building is used.  A flight is "usable"
when it is usable on its own (conf 1).  With two flights these are the rules of before, unchanged.
  two or more usable flights:
      any two within 3 % and neither tree-flagged -> conf 2, value = MEAN of that pair (the residual
          difference between flights is counting noise in the eave-overhang estimate, independent per
          flight, so the mean is closer than either one).  When several pairs agree, the pair with the
          newest flight is taken, then the one with the newer partner; `agree` records the pair.
      roof changed: the newest flight is clean, more than 10 % away from EACH of the two flights before
          it, those two are within 10 % of each other, and the ridge height moved by more than 1 m
          against both -> the newest flight alone, conf 1, why "roof changed since <year of the flight
          before>".  Without the ridge test this fired on 3.1 % of three-flight houses (284 of 9,041 on
          the ten validation tiles) and the points showed a changed structure on one in six of them;
          with it, on 0.2 % (19, of which 17 changed).  So where the ridge did not move ("newest
          differs") the older flights decide by the other rules, conf 1 at most, why "newest flight
          differs by N%".  --changed-ridge-m 0 = area alone decides, as first specified.
      otherwise, some pair within 10 %         -> conf 1.  Pairs of clean flights are looked at first
          (value = mean, why "flights differ by N%"), then pairs with one tree-flagged flight (value =
          the clean flight, in practice the leaf-off one), then pairs of two tree-flagged flights (mean)
      no pair within 10 %                      -> conf 0; value = the newest flight (the roof may have
          changed), or the newest leaf-off flight when the newest is leaf-on and tree-flagged
  only one flight usable (others missing or conf 0) -> that flight, conf 1 at most
  flat part (per flight: flat_m2 = roof_plan_m2 x flat_share, the roof under 10 degrees; pitched = sloped_m2 - flat_m2)
      the two flights compared are usable and their flat surfaces differ by more than 25 % of the roof
                                                -> conf 0 "flights disagree on the flat part"
          (the split between flat and pitched repeats less well than the total, see stats.json
           flat_roofs.cross_flight; this drops the ~1 % where the two flights saw a different roof)
      flat_share >= 0.3                         -> the confidence above, capped at 1 (a range, never a
          single price); why = "part flat roof", or "flat roof" from 0.8
      flat_share >= 0.05                        -> the export adds flat10 (flat surface) as 8th item
  pitch exported = pitch of the sloped part: the dominant pitch, except where most of the roof is flat
      (flat_share > 0.5, where the dominant plane is the flat one): there it is worked out from the
      sloped part's surface / plan area, kept between 10 and 45 degrees; 0 when under 1 square is sloped
  2+ addresses on one footprint (shared roof)   -> area (and flat area) split by address count, conf 1 at most
Writes DIR/meta.json, DIR/streets/{p}.json, DIR/h/{shard}.json, DIR/stats.json exactly as in
JOB1/CONTRACT.md, and JOB1/out/merged.parquet (one row per building, for inspection).  The house
records are unchanged (6, 7 or 8 items).  meta.json: `flights` lists only the flights behind a
published value, `flight_years` their years, `latest_survey_year` the newest of them,
`houses_by_survey_year` how many addresses were last seen in which year (the newest flight that
entered or confirmed the value) and `method_version` the measuring method (7 or 8).
stats.json "flat_roofs" holds the flat / part-flat counts, how many addresses were priced under the
old rule (flat_share >= 0.3 -> conf 0) and are priced now, and the cross-flight agreement of the
flat and the pitched surface.  "three_flights": conf 2 with all flights against the same buildings
without their newest flight, which pairs agreed, how far the flight outside the pair is from the value,
how often "roof changed" and "newest differs" fire.  "v8_over_v7": median ratio of the published sloped
area, version 8 over version 7 (JOB1/out/tiles, same tiles), by municipality.
"""
import os, sys, re, json, glob, argparse, datetime, math, shutil
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
LEAF_ON = {"York_2019"}                    # Aug-Sep. GTA2014 / GTA2015 are April, PEEL is May.
NUM_RE = re.compile(r"^[0-9]{1,6}[A-Z]{0,2}$")
KEY_RE = re.compile(r"^[a-z0-9]+\|[a-z0-9]*$")
SAME_PLACE_M = 500      # records of one number + street + town farther apart than this are different houses
FLAT_MIN_SHARE = 0.05       # below this the flat part is not exported (flat10 omitted)
PART_FLAT_SHARE = 0.3       # from here: "part flat roof", conf 1 at most
FLAT_SHARE = 0.8            # from here: "flat roof"
FLAT_SPLIT_MAX_PCT = 25.0   # two flights' flat surfaces further apart than this share of the roof -> conf 0
CHANGED_PCT = 10.0          # newest flight further than this from each of the two before it -> "roof changed"
CHANGED_AGREE_PCT = 10.0    # ... while those two are within this of each other
CHANGED_RIDGE_M = 1.0       # ... and the ridge height moved by more than this against both (0: area alone decides)
SQ_PER_M2 = 10.7639 / 100.0
COLS = ["bid", "flight", "tile", "x", "y", "lat", "lon", "plan_m2", "roof_plan_m2", "sloped_m2", "squares", "pitch_deg",
        "pitch12", "facets", "flat_share", "eave_m", "ridge_m", "storeys", "pts", "dens", "fit_pct", "tree_flag",
        "n_addr", "conf", "why", "flight_date", "edge", "ver"]


def fnv1a(s):
    h = 2166136261
    for b in s.encode("utf-8"):
        h ^= b
        h = (h * 16777619) % 4294967296
    return h


def storeys_from(eave, ridge, pitch):
    if not np.isfinite(eave):
        return np.nan
    if eave < 3.9:
        return 1.5 if (np.isfinite(ridge) and ridge - eave >= 3.2 and pitch >= 33) else 1.0
    if eave < 4.9:
        return 1.5
    if eave < 7.9:
        return 2.0
    return 3.0


def tile_dirs(arg):
    """--tiles-dir values (repeated and / or comma lists) -> list of directories, in the order given."""
    if isinstance(arg, str):
        arg = [arg]
    out = []
    for a_ in arg or []:
        for d in str(a_).split(","):
            d = d.strip()
            if d and d not in out:
                out.append(d)
    return out


def read_tiles(tiles_dir, tiles=None):
    """Rows of every <flight>/<tile>.parquet under one directory or a list of them (tiles: only these
    tile names).  Read only.  A file still being written or unreadable is skipped."""
    files = []
    for d in tile_dirs(tiles_dir):
        files += sorted(glob.glob(os.path.join(d, "*", "*.parquet")))
    if tiles is not None:
        files = [f for f in files if os.path.basename(f)[:-8] in tiles]
    parts = []
    for f in files:
        try:
            d = pd.read_parquet(f)
        except Exception:
            continue
        if len(d):
            parts.append(d[[c for c in COLS if c in d.columns]])
    if not parts:
        return pd.DataFrame(columns=COLS), 0
    return pd.concat(parts, ignore_index=True), len(files)


def flight_year(flight, date):
    """Survey year of a flight row: from flight_date ('20190811'), else from the flight's name ('York_2019')."""
    s = str(date)
    if len(s) >= 4 and s[:4].isdigit() and 1990 < int(s[:4]) < 2100:
        return int(s[:4])
    g = re.search(r"(19|20)\d\d", str(flight))
    return int(g.group(0)) if g else 0


def merge_flights(df, conf2_pct=3.0, conf1_pct=10.0, conf2_allow_tree=False, changed_pct=CHANGED_PCT, changed_agree_pct=CHANGED_AGREE_PCT,
                  changed_ridge_m=CHANGED_RIDGE_M):
    """df: per-flight rows. Returns one row per bid with merged values, conf, why and the
    cross-flight comparison columns.  Every valid flight of a building is used (see the docstring).
    The *_a / *_b columns, d_pct, d_pitch and d_flat_roof_pct describe the compared pair (a = the
    older, b = the newer flight of it); `flights` = number of valid flights, `n_usable` = how many
    are usable on their own, `rule` = which rule decided, `agree` = the two flights that agreed
    within conf2_pct, `survey_year` = year of the newest flight that entered or confirmed the value,
    `d_third_pct` = distance of another usable flight (the newest outside the pair) from the value."""
    df = df.copy()
    df["flight_date"] = df["flight_date"].astype(str)
    df["valid"] = df["sloped_m2"].notna() & (df["sloped_m2"] > 0)
    df["leaf_on"] = df["flight"].isin(LEAF_ON)
    # flat part and the pitch of the sloped part, per flight (see the docstring)
    fs_ = df["flat_share"].astype(float).fillna(0.0).clip(0, 1).values
    rp_ = df["roof_plan_m2"].astype(float).values
    sl_ = df["sloped_m2"].astype(float).values
    df["flat_m2"] = np.where(df["valid"], rp_ * fs_, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        f_ = (sl_ - rp_ * fs_) / (rp_ * (1.0 - fs_))                     # surface / plan area of the sloped part
        eq_ = np.degrees(np.arctan(np.sqrt(np.clip(f_ * f_ - 1.0, 0, None))))
    eq_ = np.where(np.isfinite(eq_), np.clip(eq_, 10.0, 45.0), np.nan)       # nan: this flight saw no sloped part
    df["pitch_sloped_deg"] = np.where(fs_ > 0.5, eq_, df["pitch_deg"].astype(float).values)
    # the same building can be measured twice by the same flight only through a re-run: keep the last
    df = df.drop_duplicates(["bid", "flight"], keep="last")
    df = df.sort_values(["bid", "valid", "flight_date"], ascending=[True, False, True], kind="stable")
    rank = df.groupby("bid").cumcount()
    # slot 0 = newest valid flight of a building, slot 1 = the one before it, ...
    v = df[df["valid"]].copy()
    v["r"] = v.groupby("bid").cumcount(ascending=False)
    K = max(2, int(v["r"].max()) + 1 if len(v) else 2)
    B = v[v["r"] == 0].set_index("bid")
    F = [B] + [v[v["r"] == k].set_index("bid").reindex(B.index) for k in range(1, K)]
    first = df[rank == 0].set_index("bid")                        # for buildings with no valid flight
    n = len(B); rows_ = np.arange(n)
    num = lambda c: np.column_stack([F[k][c].values.astype(float) for k in range(K)])
    flag = lambda c: np.column_stack([F[k][c].astype(object).where(F[k][c].notna(), False).values.astype(bool) for k in range(K)])
    obj = lambda c: np.column_stack([F[k][c].values.astype(object) for k in range(K)])
    S = num("sloped_m2")
    C = np.nan_to_num(num("conf"), nan=-1.0)
    T = flag("tree_flag"); L = flag("leaf_on")
    FL = obj("flight")
    Y = np.column_stack([[flight_year(f, d) if isinstance(f, str) else 0 for f, d in zip(F[k]["flight"].values, F[k]["flight_date"].values)] for k in range(K)]) if n else np.zeros((0, K), int)
    present = np.isfinite(S)
    nvalid = present.sum(1)
    two = nvalid >= 2
    U = present & (C >= 1)                                         # usable on its own
    nu = U.sum(1)
    us = np.argsort(~U, axis=1, kind="stable")                    # us[:, r] = slot of the r-th newest usable flight (r < nu)
    at = lambda M, slot: M[rows_, slot]
    Su = np.take_along_axis(S, us, 1); Tu = np.take_along_axis(T, us, 1); Lu = np.take_along_axis(L, us, 1)
    pairs = [(i, j) for i in range(K) for j in range(i + 1, K)]   # newest first: pairs with the newest flight come first
    dd = {}
    for i, j in pairs:
        with np.errstate(invalid="ignore", divide="ignore"):
            dd[(i, j)] = np.where(nu > j, np.abs(Su[:, i] - Su[:, j]) / ((Su[:, i] + Su[:, j]) / 2.0), np.nan)
    c2p = conf2_pct / 100.0; c1p = conf1_pct / 100.0
    si = np.full(n, -1); sj = np.full(n, -1)                       # the chosen pair, as ranks among the usable flights
    # 1. any two flights within conf2_pct, neither tree-flagged: the first such pair in the order above
    conf2 = np.zeros(n, bool)
    for i, j in pairs:
        with np.errstate(invalid="ignore"):
            hit = (nu > j) & (dd[(i, j)] <= c2p) & (conf2_allow_tree | (~Tu[:, i] & ~Tu[:, j])) & ~conf2
        si[hit] = i; sj[hit] = j; conf2 |= hit
    # 2. the newest flight is clean, more than changed_pct away from each of the two flights before it, and
    #    those two agree with each other within changed_agree_pct (odd).  It is a changed roof when the ridge
    #    height moved too; otherwise the older flights decide and the confidence is 1 at most (newest_off)
    changed = np.zeros(n, bool); odd = np.zeros(n, bool)
    if K >= 3 and changed_pct is not None:
        Ru = np.take_along_axis(num("ridge_m"), us, 1)
        with np.errstate(invalid="ignore"):
            odd = ((nu >= 3) & ~Tu[:, 0] & (dd[(0, 1)] > changed_pct / 100.0) & (dd[(0, 2)] > changed_pct / 100.0)
                   & (dd[(1, 2)] <= changed_agree_pct / 100.0) & ~(conf2 & (si == 0)))
            changed = odd & ((changed_ridge_m <= 0) | ((np.abs(Ru[:, 0] - Ru[:, 1]) > changed_ridge_m) & (np.abs(Ru[:, 0] - Ru[:, 2]) > changed_ridge_m)))
        conf2 &= ~changed
    # 3. within conf1_pct: clean pairs first, then pairs with one tree-flagged flight, then both
    conf1 = np.zeros(n, bool)
    for ntree in (0, 1, 2):
        for i, j in pairs:
            with np.errstate(invalid="ignore"):
                hit = (nu > j) & (dd[(i, j)] <= c1p) & ((Tu[:, i].astype(int) + Tu[:, j]) == ntree) & ~conf2 & ~changed & ~conf1
            si[hit] = i; sj[hit] = j; conf1 |= hit
    far = (nu >= 2) & ~conf2 & ~changed & ~conf1                  # no two usable flights within conf1_pct
    one = (nu == 1)
    # the compared pair as slots (a older, b newer) and which value is published: 'm' mean, 'a', 'b'
    a_slot = np.ones(n, np.int64); b_slot = np.zeros(n, np.int64)  # default: the newest two valid flights
    pick = np.full(n, "b", dtype=object)
    pm = conf2 | conf1
    a_slot[pm] = us[rows_, np.clip(sj, 0, K - 1)][pm]; b_slot[pm] = us[rows_, np.clip(si, 0, K - 1)][pm]
    m_ = changed | far
    a_slot[m_] = us[m_, 1]; b_slot[m_] = us[m_, 0]
    # far apart and the newest is a tree-flagged leaf-on flight: trust the newest leaf-off one instead
    alt = np.full(n, -1)
    for r in range(K - 1, 0, -1):
        alt[(nu > r) & ~Lu[:, r]] = r
    sw = far & Lu[:, 0] & Tu[:, 0] & (alt > 0)
    a_slot[sw] = us[rows_, np.clip(alt, 0, K - 1)][sw]
    m_ = one & (us[:, 0] > 0)                                      # the only usable flight is not the newest valid one
    a_slot[m_] = us[m_, 0]; b_slot[m_] = 0
    sa, sb = at(S, a_slot), at(S, b_slot)
    ta, tb = at(T, a_slot), at(T, b_slot)
    ca = np.where(np.isfinite(sa), at(C, a_slot), -1.0); cb = at(C, b_slot)
    with np.errstate(invalid="ignore", divide="ignore"):
        d = np.abs(sa - sb) / ((sa + sb) / 2.0)
    both_ok = two & (ca >= 1) & (cb >= 1)
    pick[conf2] = "m"
    pick[conf1] = "m"
    pick[conf1 & tb & ~ta] = "a"
    pick[conf1 & ta & ~tb] = "b"
    pick[sw] = "a"
    pick[one & (us[:, 0] > 0)] = "a"
    newest_off = odd & ~changed & pm & (si != 0)                  # the pair was found without the newest flight
    conf = np.zeros(n, np.int8)
    conf[conf2 & ~newest_off] = 2
    conf[conf1 | changed | one | newest_off] = 1
    out = pd.DataFrame(index=B.index)
    for c in ["plan_m2", "roof_plan_m2", "sloped_m2", "pitch_deg", "flat_share", "flat_m2", "pitch_sloped_deg", "eave_m", "ridge_m", "dens", "fit_pct"]:
        M = num(c)
        a_, b_ = at(M, a_slot), at(M, b_slot)
        mean_ = (a_ + b_) / 2.0
        if c == "pitch_sloped_deg":                         # a flight with no sloped part has no pitch to average
            mean_ = np.where(np.isnan(a_), b_, np.where(np.isnan(b_), a_, mean_))
        out[c] = np.where(pick == "m", mean_, np.where(pick == "a", a_, b_))
    for c in ["facets", "tile", "x", "y", "lat", "lon"]:
        M = obj(c) if c == "tile" else num(c)
        out[c] = np.where(pick == "a", at(M, a_slot), at(M, b_slot))
    fa_, fb_ = at(FL, a_slot), at(FL, b_slot)
    fa_s = np.array([x if isinstance(x, str) else "" for x in fa_], dtype=object)
    out["tree_flag"] = np.where(pick == "m", ta | tb, np.where(pick == "a", ta, tb))
    out["n_addr"] = B["n_addr"].values
    out["flight"] = np.where(pick == "m", fa_s + "+" + fb_, np.where(pick == "a", fa_, fb_))
    out["flights"] = nvalid
    out["n_usable"] = nu
    out["d_pct"] = np.where(two, 100 * d, np.nan)
    PD = num("pitch_deg"); FC = num("facets")
    out["d_pitch"] = np.where(two, np.abs(at(PD, a_slot) - at(PD, b_slot)), np.nan)
    out["facets_a"] = at(FC, a_slot); out["facets_b"] = at(FC, b_slot).astype(B["facets"].dtype)
    out["conf_a"] = np.where(two, ca, np.nan); out["conf_b"] = cb
    out["tree_a"] = ta; out["tree_b"] = tb
    out["sloped_a"] = sa; out["sloped_b"] = sb
    out["flight_a"] = fa_s; out["flight_b"] = fb_
    FM = num("flat_m2")
    fa, fb = at(FM, a_slot), at(FM, b_slot)
    out["flat_a"] = fa; out["flat_b"] = fb
    with np.errstate(invalid="ignore", divide="ignore"):
        out["d_flat_roof_pct"] = np.where(two, 100 * np.abs(fa - fb) / ((sa + sb) / 2.0), np.nan)
    split_bad = both_ok & ~changed & (out["d_flat_roof_pct"].values > FLAT_SPLIT_MAX_PCT)
    out["storeys"] = [storeys_from(e, r, p) for e, r, p in zip(out["eave_m"].values, out["ridge_m"].values, out["pitch_deg"].values)]
    # which flights agreed, the survey year of the value, and the flight left out of the pair
    out["d_newest2_pct"] = 100 * dd[(0, 1)]                        # the two newest usable flights, whatever was chosen
    out["agree"] = np.where(conf2, fa_s + "+" + fb_, "")
    out["rule"] = np.select([newest_off, conf2, changed, conf1, far, one], ["newest differs", "agree", "roof changed", "within", "apart", "one usable"], default="none")
    ya, yb = at(Y, a_slot), at(Y, b_slot)
    yr = np.where(pick == "a", ya, yb)
    pub = out["sloped_m2"].values.astype(float)
    Yu = np.take_along_axis(Y, us, 1)
    with np.errstate(invalid="ignore", divide="ignore"):
        for r in range(K - 1, -1, -1):                              # a newer usable flight that confirms the value
            okc = (nu > r) & (conf >= 1) & (np.abs(Su[:, r] - pub) / pub <= c1p) & (Yu[:, r] > yr)
            yr = np.where(okc, Yu[:, r], yr)
    out["survey_year"] = np.where(np.isfinite(pub), yr, 0).astype(np.int64)
    third = np.full(n, -1)
    for r in range(K - 1, -1, -1):
        third[pm & (nu > r) & (si != r) & (sj != r)] = r
    ht = third >= 0
    tslot = us[rows_, np.clip(third, 0, K - 1)]
    with np.errstate(invalid="ignore", divide="ignore"):
        out["d_third_pct"] = np.where(ht, 100 * np.abs(at(S, tslot) - pub) / pub, np.nan)
        out["d_third_signed_pct"] = np.where(ht, 100 * (at(S, tslot) - pub) / pub, np.nan)
    out["third_flight"] = np.where(ht, at(FL, tslot), "")
    out["third_tree"] = ht & at(T, tslot)
    # reasons
    why = np.full(n, "", dtype=object)
    WB = obj("why")
    wb = np.array([x if isinstance(x, str) else "" for x in at(WB, b_slot)], dtype=object)
    dtxt = np.array(["flights differ by %.0f%%" % x if np.isfinite(x) else "" for x in out["d_pct"].values], dtype=object)
    why[conf2] = ""
    m = conf1 & (ta | tb); why[m] = "trees over roof"
    m = conf1 & ~(ta | tb); why[m] = dtxt[m]
    why[far] = dtxt[far]
    why[changed] = np.array(["roof changed since %d" % y for y in ya], dtype=object)[changed]
    why[newest_off] = np.array(["newest flight differs by %.0f%%" % x if np.isfinite(x) else "" for x in out["d_third_pct"].values], dtype=object)[newest_off]
    m = one & ~two; why[m] = np.where(wb[m] != "", "one flight only; " + wb[m], "one flight only")
    m = one & two; why[m] = "one usable flight"
    m = (conf == 0) & ~far; why[m] = np.where(wb[m] != "", wb[m], "not measurable")
    out["conf"] = conf
    out["why"] = why
    # buildings with no valid flight at all
    rest = first.loc[~first.index.isin(B.index)]
    if len(rest):
        r = pd.DataFrame(index=rest.index)
        for c in ["plan_m2", "tile", "x", "y", "lat", "lon", "n_addr", "flight"]:
            r[c] = rest[c].values
        r["conf"] = np.int8(0); r["why"] = np.where(rest["why"].fillna("") != "", rest["why"].fillna(""), "not measurable")
        r["flights"] = 0; r["facets"] = 0; r["tree_flag"] = rest["tree_flag"].values
        r["n_usable"] = 0; r["survey_year"] = 0; r["rule"] = "none"; r["agree"] = ""; r["third_flight"] = ""; r["third_tree"] = False
        r["flight_a"] = ""; r["flight_b"] = ""
        out = pd.concat([out, r])
    # flat and part-flat roofs.  conf_old = the rule before the flat part was priced (flat_share >= 0.3 -> conf 0)
    fsv = out["flat_share"].astype(float).fillna(0).values
    c_two = out["conf"].values.astype(np.int8)
    out["conf_old"] = np.where(fsv >= PART_FLAT_SHARE, 0, c_two).astype("int8")
    out["why_measure"] = out["why"].values                      # the reason from the flights alone
    bad = np.zeros(len(out), bool); bad[:len(B)] = split_bad
    c_new = c_two.copy()
    c_new[bad] = 0
    out.loc[bad, "why"] = "flights disagree on the flat part"
    fl = fsv >= PART_FLAT_SHARE
    c_new[fl & (c_new > 1)] = 1
    out.loc[fl & (c_new >= 1) & (fsv < FLAT_SHARE), "why"] = "part flat roof"
    out.loc[fl & (c_new >= 1) & (fsv >= FLAT_SHARE), "why"] = "flat roof"
    out["conf"] = c_new.astype("int8")
    out["flat_class"] = np.select([fsv >= FLAT_SHARE, fsv >= PART_FLAT_SHARE, fsv >= FLAT_MIN_SHARE], ["flat", "part flat", "small flat part"], default="pitched")
    out.loc[out["sloped_m2"].isna(), "flat_class"] = ""
    out["pitched_m2"] = (out["sloped_m2"].astype(float) - out["flat_m2"].astype(float)).clip(lower=0)
    # nothing sloped worth the name on a mostly flat roof: no pitch to give
    out.loc[(fsv > 0.5) & (out["pitched_m2"].values * SQ_PER_M2 < 1.0), "pitch_sloped_deg"] = 0.0
    out.loc[out["sloped_m2"].notna() & out["pitch_sloped_deg"].isna(), "pitch_sloped_deg"] = 0.0
    for c in ("tree_a", "tree_b", "tree_flag", "third_tree"):          # plain booleans (rows without a valid flight have none)
        out[c] = out[c].astype(object).where(out[c].notna(), False).astype(bool)
    out["squares"] = out["sloped_m2"] * 10.7639 / 100.0
    out["flat_squares"] = out["flat_m2"] * SQ_PER_M2
    out["pitch12"] = 12.0 * np.tan(np.radians(out["pitch_sloped_deg"].astype(float)))     # pitch of the sloped part
    return out.reset_index()


def flat_agreement(m):
    """Cross-flight agreement of the flat surface and of the pitched surface, separately
    (buildings where both flights are usable), by flat class."""
    t = m[(m["flights"] >= 2) & (m["conf_a"] >= 1) & (m["conf_b"] >= 1) & m["flat_a"].notna() & m["flat_b"].notna()]
    def rel(a, b):
        mean = (a + b) / 2.0
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(mean > 0, 100 * np.abs(a - b) / mean, 0.0)
    def block(d):
        return dict(median_abs_diff_pct=round(float(np.median(d)), 2), p90_abs_diff_pct=round(float(np.percentile(d, 90)), 2),
                    within_5pct=round(float((d <= 5).mean()), 4), within_10pct=round(float((d <= 10).mean()), 4))
    out = {}
    fs = t["flat_share"].astype(float).fillna(0).values
    for name, sel in [("part_flat_0.3_to_0.8", (fs >= PART_FLAT_SHARE) & (fs < FLAT_SHARE)), ("flat_0.8_up", fs >= FLAT_SHARE),
                      ("part_flat_and_flat_0.3_up", fs >= PART_FLAT_SHARE), ("small_flat_part_0.05_to_0.3", (fs >= FLAT_MIN_SHARE) & (fs < PART_FLAT_SHARE))]:
        x = t[sel]
        if not len(x):
            out[name] = dict(n=0); continue
        fa, fb = x["flat_a"].values, x["flat_b"].values
        pa, pb = np.clip(x["sloped_a"].values - fa, 0, None), np.clip(x["sloped_b"].values - fb, 0, None)
        dfr = x["d_flat_roof_pct"].values
        out[name] = dict(n=int(len(x)), whole_roof=block(x["d_pct"].values), flat_surface=block(rel(fa, fb)), pitched_surface=block(rel(pa, pb)),
                         flat_diff_as_pct_of_roof=block(dfr), flat_diff_over_25pct_of_roof=round(float((dfr > FLAT_SPLIT_MAX_PCT).mean()), 4))
    return out


def agreement(m):
    """Cross-flight agreement numbers from a merged table (buildings measured by two or more flights;
    the pair is the one the merge compared, see merge_flights; newest_two_usable is not chosen)."""
    t = m[(m["flights"] >= 2) & m["d_pct"].notna()]
    def block(x):
        if not len(x):
            return dict(n=0)
        d = x["d_pct"].values
        return dict(n=int(len(x)), median_abs_diff_pct=round(float(np.median(d)), 2), p90_abs_diff_pct=round(float(np.percentile(d, 90)), 2),
                    within_2pct=round(float((d <= 2).mean()), 4), within_5pct=round(float((d <= 5).mean()), 4),
                    within_10pct=round(float((d <= 10).mean()), 4),
                    median_pitch_diff_deg=round(float(np.nanmedian(x["d_pitch"].values)), 2),
                    facets_identical=round(float((x["facets_a"] == x["facets_b"]).mean()), 4),
                    facets_within_1=round(float(((x["facets_a"] - x["facets_b"]).abs() <= 1).mean()), 4))
    both = t[(t["conf_a"] >= 1) & (t["conf_b"] >= 1)]
    n2 = m["d_newest2_pct"].values.astype(float) if "d_newest2_pct" in m else np.zeros(0); n2 = n2[np.isfinite(n2)]
    newest2 = dict(n=int(len(n2)), median_abs_diff_pct=round(float(np.median(n2)), 2), p90_abs_diff_pct=round(float(np.percentile(n2, 90)), 2),
                   within_2pct=round(float((n2 <= 2).mean()), 4), within_5pct=round(float((n2 <= 5).mean()), 4),
                   within_10pct=round(float((n2 <= 10).mean()), 4)) if len(n2) else dict(n=0)
    return dict(all_two_flight=block(t), both_flights_usable=block(both), newest_two_usable=newest2,
                both_usable_no_tree=block(both[~both["tree_a"] & ~both["tree_b"]]),
                conf2=block(t[t["conf"] == 2]), conf1=block(t[t["conf"] == 1]), conf0=block(t[t["conf"] == 0]))


def _pct_block(d, cuts=(3, 5, 10)):
    d = np.asarray(d, float); d = d[np.isfinite(d)]
    if not len(d):
        return dict(n=0)
    out = dict(n=int(len(d)), median_abs_diff_pct=round(float(np.median(d)), 2), p90_abs_diff_pct=round(float(np.percentile(d, 90)), 2))
    for c in cuts:
        out["within_%gpct" % c] = round(float((d <= c).mean()), 4)
    return out


def three_flight_stats(m, rows, mk):
    """What a third flight does (buildings measured by three or more flights): conf 2 with every flight
    against the same buildings merged without their newest flight, which pairs agreed, how far the
    flight outside the agreeing pair is from the published value, and how often the newest flight is
    the odd one ("roof changed" when the ridge moved too, else "newest differs")."""
    nu = m["n_usable"].fillna(0).astype(int) if "n_usable" in m else pd.Series(0, index=m.index)
    out = dict(buildings_by_valid_flights={str(int(k)): int(v) for k, v in m["flights"].value_counts().sort_index().items()},
               buildings_by_usable_flights={str(int(k)): int(v) for k, v in nu.value_counts().sort_index().items()},
               thresholds=dict(conf2_pct=mk["conf2_pct"], conf1_pct=mk["conf1_pct"], changed_pct=mk["changed_pct"], changed_agree_pct=mk["changed_agree_pct"],
                               changed_ridge_m=mk["changed_ridge_m"]),
               rule_counts_buildings={str(k): int(v) for k, v in m["rule"].value_counts().items()})
    c2 = m[m["conf"] == 2]
    out["conf2_by_agreeing_pair"] = {str(k): int(v) for k, v in c2["agree"].value_counts().items()}
    t3 = m[m["flights"] >= 3]
    out["buildings_three_or_more_flights"] = int(len(t3))
    if not len(t3):
        return out
    r3 = rows[rows["bid"].isin(set(t3["bid"]))].copy()
    r3["_v"] = r3["sloped_m2"].notna() & (r3["sloped_m2"] > 0)
    r3["_d"] = r3["flight_date"].astype(str)
    newest = r3[r3["_v"]].sort_values(["bid", "_d"], kind="stable").drop_duplicates("bid", keep="last")
    drop = set(zip(newest["bid"], newest["flight"]))
    keep = [k not in drop for k in zip(r3["bid"], r3["flight"])]
    m2 = merge_flights(r3[keep].drop(columns=["_v", "_d"]), **mk).set_index("bid")["conf"].reindex(t3["bid"]).fillna(0).values
    n = len(t3); c3 = t3["conf"].values
    share = lambda k: round(float(k) / n, 4)
    out["conf2"] = dict(of_buildings=n, all_flights=int((c3 == 2).sum()), all_flights_share=share((c3 == 2).sum()),
                        without_newest_flight=int((m2 == 2).sum()), without_newest_flight_share=share((m2 == 2).sum()),
                        gained=int(((c3 == 2) & (m2 < 2)).sum()), lost=int(((c3 < 2) & (m2 == 2)).sum()))
    out["priced"] = dict(all_flights=int((c3 >= 1).sum()), all_flights_share=share((c3 >= 1).sum()),
                         without_newest_flight=int((m2 >= 1).sum()), without_newest_flight_share=share((m2 >= 1).sum()))
    c23 = t3[t3["conf"] == 2]
    third = c23[c23["d_third_pct"].notna() & ~c23["third_tree"].astype(bool)]
    out["inside_conf2"] = dict(agreeing_pair=_pct_block(c23["d_pct"].values, cuts=(1, 2, 3)),
                               third_clean_flight_vs_published=_pct_block(third["d_third_pct"].values),
                               third_by_agreeing_pair={str(k): _pct_block(g["d_third_pct"].values) for k, g in third.groupby("agree")})
    u3 = int((t3["n_usable"] >= 3).sum())
    ch = t3[t3["rule"] == "roof changed"]; nd = t3[t3["rule"] == "newest differs"]
    out["three_usable_flights"] = u3
    out["roof_changed"] = dict(buildings=int(len(ch)), share_of_three_usable=round(len(ch) / max(u3, 1), 4),
                               newest_larger=int((ch["sloped_b"] > ch["sloped_a"]).sum()), newest_smaller=int((ch["sloped_b"] < ch["sloped_a"]).sum()),
                               rule="newest flight clean, over %g%% from each of the two before it, those within %g%% of each other, ridge moved over %g m: newest flight alone, conf 1"
                                    % (mk["changed_pct"], mk["changed_agree_pct"], mk["changed_ridge_m"]))
    out["newest_differs"] = dict(buildings=int(len(nd)), share_of_three_usable=round(len(nd) / max(u3, 1), 4),
                                 newest_larger=int((nd["d_third_signed_pct"] > 0).sum()), newest_smaller=int((nd["d_third_signed_pct"] < 0).sum()),
                                 rule="as roof changed but the ridge did not move: the older flights decide, conf 1 at most")
    return out


def v8_over_v7(m, j, rows, v7dir, mk):
    """Median ratio of the published sloped area, version 8 over version 7, by municipality: buildings
    priced (conf >= 1) by both, version 7 merged from v7dir for the same tiles with the same rules."""
    tiles = set(rows["tile"].unique())
    r7, n7 = read_tiles(v7dir, tiles=tiles)
    if "ver" in r7.columns and len(r7):
        r7 = r7[~(r7["ver"].astype(float) >= 8)]
    if not len(r7):
        return dict(n=0, note="no version-7 outputs for these tiles in %s" % v7dir)
    m7 = merge_flights(r7, **mk)
    a8 = m[(m["conf"] >= 1) & (m["sloped_m2"] > 0)].set_index("bid")["sloped_m2"].astype(float)
    a7 = m7[(m7["conf"] >= 1) & (m7["sloped_m2"] > 0)].set_index("bid")["sloped_m2"].astype(float)
    r = (a8 / a7.reindex(a8.index)).dropna()
    city = j.drop_duplicates("bid").set_index("bid")["city"].fillna("").replace("", "unknown").reindex(r.index).fillna("no address")
    by = {}
    for c, g in r.groupby(city.values):
        by[str(c)] = dict(n=int(len(g)), median=round(float(g.median()), 3), p10=round(float(g.quantile(0.1)), 3), p90=round(float(g.quantile(0.9)), 3))
    by = dict(sorted(by.items(), key=lambda kv: -kv[1]["n"]))
    return dict(n=int(len(r)), median=round(float(r.median()), 3) if len(r) else None, v7_tile_files=int(n7), v7_dir=v7dir,
                what="published sloped area per building, version 8 / version 7, buildings priced (conf >= 1) by both", by_municipality=by)


def outline_of(wkb_bytes, cx, cy):
    import shapely
    g = shapely.from_wkb(wkb_bytes)
    if g.geom_type == "MultiPolygon":
        g = max(g.geoms, key=lambda q: q.area)
    g = g.simplify(0.15)
    xy = np.asarray(g.exterior.coords)[:-1]
    o = np.empty(2 * len(xy), np.int64)
    o[0::2] = np.round((xy[:, 0] - cx) * 10); o[1::2] = np.round((xy[:, 1] - cy) * 10)
    return [int(v) for v in o]


APPROX_INSIDE_SHARE = 0.15  # municipalities with fewer address points inside footprints than this: points are spaced along the street
NB_SAME_PCT = 15.0          # "the roofs next door are the same size": both nearest main footprints within this percent of the tied one
NB_ALONE_M = 35.0           # ... or no other main footprint within this distance (rural lot: nothing to confuse it with)
MULTI_CLASSES = ("semidetached_house", "terrace", "apartments")


def place_rules(j, conf, n, buildings_path, modes_path):
    """How sure is it that the address belongs to the roof it is tied to?  (prep/MATCH_V2.md)
      approximate towns (share of address points inside footprints under APPROX_INSIDE_SHARE; their points are
      spaced along the street, so a tie can be one house off):
          point inside the footprint                              -> as measured
          else the two nearest main footprints are within NB_SAME_PCT of the tied one, or none within NB_ALONE_M
                                                                  -> conf 1 at most (a range; next door is the same size)
          else                                                    -> conf 0 "address point approximate"
      shared roof (2+ addresses), split by address count only when
          every address on it lies inside the footprint, or
          the footprint is mapped as a semi, terrace or apartments and the town is not approximate
          else                                                    -> conf 0 "addresses on this roof not certain"
    Returns the new conf and counts."""
    from scipy.spatial import cKDTree
    modes = json.load(open(modes_path))["municipalities"]
    approx_towns = sorted(c for c, v in modes.items() if v["inside_share"] < APPROX_INSIDE_SHARE)
    B = pd.read_parquet(buildings_path, columns=["bid", "x", "y", "area_m2", "class"])
    mainb = B[B["area_m2"] >= 60].reset_index(drop=True)
    d, ix = cKDTree(mainb[["x", "y"]].values).query(mainb[["x", "y"]].values, k=3)
    ar = mainb["area_m2"].values
    nb = np.maximum(np.abs(ar[ix[:, 1]] - ar), np.abs(ar[ix[:, 2]] - ar)) / ar * 100.0
    nb_ok = pd.Series((nb <= NB_SAME_PCT) | (d[:, 1] > NB_ALONE_M), index=mainb["bid"].values)
    cls = B.set_index("bid")["class"]
    del B, mainb
    inside = j["_in"].values.astype(bool)
    approx = j["city"].isin(approx_towns).values
    same = j["bid"].map(nb_ok).fillna(False).values.astype(bool)
    multi = j["bid"].map(cls).isin(MULTI_CLASSES).values
    shared = n >= 2
    all_in = j["n_in"].values >= n
    before = conf.copy()
    conf = conf.copy()
    off_point = approx & ~inside & ~same
    conf[off_point] = 0
    cap = approx & ~inside & same & (conf > 1)
    conf[cap] = 1
    off_shared = shared & ~all_in & ~(multi & ~approx)
    conf[off_shared] = 0
    why = np.where(off_point, "address point approximate", np.where(off_shared, "addresses on this roof not certain", ""))
    j["why_place"] = why
    priced_b = before >= 1
    by = {}
    for c, g in pd.DataFrame(dict(city=j["city"].values, b=priced_b, a=conf >= 1, p=off_point & priced_b, s=off_shared & ~off_point & priced_b)).groupby("city"):
        by[c] = dict(addresses=int(len(g)), priced_before=int(g["b"].sum()), priced=int(g["a"].sum()),
                     dropped_point_approximate=int(g["p"].sum()), dropped_shared_not_certain=int(g["s"].sum()))
    st = dict(approximate_towns=approx_towns, rule_inside_share_below=APPROX_INSIDE_SHARE, next_door_same_pct=NB_SAME_PCT, alone_m=NB_ALONE_M,
              priced_before=int(priced_b.sum()), priced=int((conf >= 1).sum()),
              dropped_point_approximate=int((off_point & priced_b).sum()), dropped_shared_not_certain=int((off_shared & ~off_point & priced_b).sum()),
              capped_to_range=int(cap.sum()), by_municipality=by)
    return conf, st


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="directory for meta.json, streets/, h/, stats.json")
    ap.add_argument("--shards", type=int, default=256)
    ap.add_argument("--photo-city", default="", help="houses of this town also get the outline and the footprint centre, for the air photo")
    ap.add_argument("--outlines", action="store_true", help="add the footprint outline as 7th item")
    ap.add_argument("--tiles-dir", action="append", default=None,
                    help="directory of <flight>/<tile>.parquet; repeat it or give a comma list to merge several (default JOB1/out/tiles)")
    ap.add_argument("--v7-tiles-dir", default=os.path.join(JOB1, "out", "tiles"),
                    help="version-7 outputs for the v8/v7 ratio in stats.json when the input is version 8 ('' = skip)")
    ap.add_argument("--addresses", default=os.path.join(JOB1, "data", "addresses.parquet"))
    ap.add_argument("--buildings", default=os.path.join(JOB1, "data", "buildings.parquet"))
    ap.add_argument("--match-v2", action="store_true",
                    help="use the version-2 address-to-building assignment (prep/match_v2.py): addresses come from --addresses-v2, "
                         "the address count per roof (shared roofs, n_addr in the merged table) is recomputed from it, and stats.json "
                         "gets an address_match block.  Off by default; roofs are not re-measured")
    ap.add_argument("--addresses-v2", default=os.path.join(JOB1, "data", "addresses_v2.parquet"), help="address table used with --match-v2")
    ap.add_argument("--flat-extent", default=os.path.join(JOB1, "out", "flat_extent.parquet"))
    ap.add_argument("--no-photo-rules", action="store_true", help="publish without the two rules that came out of the air-photo check")
    ap.add_argument("--match-modes", default=os.path.join(JOB1, "data", "match_v2_modes.json"),
                    help="with --match-v2: share of address points inside footprints per municipality (prep/match_v2.py writes it)")
    ap.add_argument("--merged", default=os.path.join(JOB1, "out", "merged.parquet"))
    ap.add_argument("--coverage", default=None)
    ap.add_argument("--conf2-pct", type=float, default=3.0, help="two flights within this percent -> conf 2 (default 3)")
    ap.add_argument("--conf1-pct", type=float, default=10.0, help="within this percent -> conf 1 (default 10)")
    ap.add_argument("--conf2-allow-tree", action="store_true", help="let tree-flagged roofs reach conf 2 when the flights agree (default: no)")
    ap.add_argument("--changed-pct", type=float, default=CHANGED_PCT, help="roof changed: newest flight further than this from each of the two before it (default 10)")
    ap.add_argument("--changed-agree-pct", type=float, default=CHANGED_AGREE_PCT, help="... while those two are within this percent (default 10)")
    ap.add_argument("--changed-ridge-m", type=float, default=CHANGED_RIDGE_M, help="... and the ridge moved by more than this many metres (default 1; 0 = area alone decides)")
    ap.add_argument("--note", default=None)
    a = ap.parse_args()

    dirs = tile_dirs(a.tiles_dir) or [os.path.join(JOB1, "out", "tiles")]
    for d in dirs:
        if not os.path.isdir(d):
            print("skipped, not there (yet):", d, file=sys.stderr)
    rows, nfiles = read_tiles(dirs)
    if not len(rows):
        sys.exit("no tile outputs in %s" % ", ".join(dirs))
    mk = dict(conf2_pct=a.conf2_pct, conf1_pct=a.conf1_pct, conf2_allow_tree=a.conf2_allow_tree, changed_pct=a.changed_pct,
              changed_agree_pct=a.changed_agree_pct, changed_ridge_m=a.changed_ridge_m)
    m = merge_flights(rows, **mk)
    flights_in = sorted(rows["flight"].unique())
    fyear = {}
    for f, d in rows.drop_duplicates("flight")[["flight", "flight_date"]].itertuples(index=False):
        fyear[f] = flight_year(f, d)
    vers = sorted(int(v) for v in pd.unique(rows["ver"].dropna())) if "ver" in rows.columns else []
    method_version = max(vers) if vers else 7

    # addresses -> buildings
    addr_path = a.addresses_v2 if a.match_v2 else a.addresses
    import pyarrow.parquet as _pq
    extra = [c for c in ["postcode", "community", "borough", "x", "y"] if c in _pq.read_schema(addr_path).names]
    ad = pd.read_parquet(addr_path, columns=["number", "street_disp", "city", "key", "bid"] + (["bid_how"] if a.match_v2 else []) + extra)
    ad = ad.rename(columns={"x": "ax", "y": "ay"})          # the address point; the merged table has the building's x, y
    for c in ["postcode", "community", "borough"]:
        if c not in ad.columns:
            ad[c] = ""
    match_stats = None
    if a.match_v2:          # what the version-2 assignment leaves unpublished because the roof it names was never measured
        tied = ad["bid"].notna(); on_m = tied & ad["bid"].isin(set(m["bid"]))
        bt_ = pd.read_parquet(a.buildings, columns=["bid", "area_m2"])
        un = ad.loc[tied & ~on_m, ["number", "key", "bid"]].merge(bt_, on="bid", how="left")
        hs = un["area_m2"].between(40, 600)
        match_stats = dict(table=os.path.abspath(addr_path), address_rows=int(len(ad)), rows_tied=int(tied.sum()), rows_untied=int((~tied).sum()),
                           rows_on_measured_roofs=int(on_m.sum()), rows_on_unmeasured_roofs=int((tied & ~on_m).sum()),
                           unmeasured_roofs=int(un["bid"].nunique()),
                           unmeasured_roofs_house_sized=int(un.loc[hs, "bid"].nunique()), rows_on_unmeasured_house_sized_roofs=int(hs.sum()),
                           note="rows are address records (units included); an address on an unmeasured roof is not exported until "
                                "run_tiles.py has measured that roof (it measures footprints of 40-600 m2 that have an address)")
        del bt_, un
    ad = ad[ad["bid"].notna() & ad["bid"].isin(set(m["bid"]))].copy()
    ad["NUMBER"] = ad["number"].astype(str).str.strip().str.upper().str.replace(" ", "", regex=False)
    bad_num = ~ad["NUMBER"].str.match(NUM_RE.pattern)
    n_bad_num = int(ad.loc[bad_num, ["key", "NUMBER"]].drop_duplicates().shape[0])
    ad = ad[~bad_num]
    okkey = ad["key"].fillna("").str.match(KEY_RE.pattern)
    if (~okkey).any():      # rebuild keys that do not follow the contract
        st = ad.loc[~okkey, "street_disp"].fillna("").str.lower().str.replace(r"[^a-z0-9]", "", regex=True)
        ci = ad.loc[~okkey, "city"].fillna("").str.lower().str.replace(r"[^a-z0-9]", "", regex=True)
        ad.loc[~okkey, "key"] = st + "|" + ci
    ad = ad[ad["key"].str.match(KEY_RE.pattern)]
    if a.match_v2:
        ad["_in"] = (ad["bid_how"].fillna("") == "in")
        ad = ad.sort_values("_in", ascending=False, kind="stable")  # of one civic number's records keep one that lies inside a footprint
    # The same number + street + town can be two houses in two places (Toronto kept the street names of its old
    # boroughs: 10 Allen Ave is in Etobicoke and in Old Toronto, 12 km apart). Records of one civic number that lie
    # more than SAME_PLACE_M from the first one are another place; each place is kept. Place 0 is the record that
    # won before this rule, so a reader that does not know about places sees what it saw before.
    ad["_place"] = 0
    dup_stats = dict(rule="records of one number + street + town more than %d m apart are different houses; all are kept" % SAME_PLACE_M,
                     addresses_in_two_or_more_places=0, extra_houses_kept=0, told_apart_by_postal_code=0, by_municipality={})
    if "ax" in ad.columns:
        g = ad.groupby(["key", "NUMBER"], sort=False)
        wide = ((g["ax"].transform("max") - g["ax"].transform("min")) > SAME_PLACE_M) | ((g["ay"].transform("max") - g["ay"].transform("min")) > SAME_PLACE_M)
        place = {}
        for _, g2 in ad[wide.fillna(False)].groupby(["key", "NUMBER"], sort=False):
            anchors = []
            for ix, x_, y_ in zip(g2.index, g2["ax"].values, g2["ay"].values):
                for k_, (px, py) in enumerate(anchors):
                    if math.hypot(x_ - px, y_ - py) <= SAME_PLACE_M:
                        break
                else:
                    anchors.append((x_, y_)); k_ = len(anchors) - 1
                place[ix] = k_
        if place:
            ad.loc[list(place), "_place"] = list(place.values())
    ad = ad.drop_duplicates(["key", "NUMBER", "_place"], keep="first")   # units of one civic number collapse
    if int(ad["_place"].max()) > 0:
        dg = ad[ad.groupby(["key", "NUMBER"])["_place"].transform("max") > 0].groupby(["key", "NUMBER"])
        npc = dg["postcode"].nunique(dropna=False); sz = dg.size()
        dup_stats.update(addresses_in_two_or_more_places=int(len(sz)), extra_houses_kept=int((sz - 1).sum()),
                         told_apart_by_postal_code=int((npc == sz).sum()),
                         by_municipality={str(k): int(v) for k, v in dg["city"].first().value_counts().items()})
    ad["n_here"] = ad.groupby("bid")["NUMBER"].transform("size")
    if a.match_v2:
        ad["n_in"] = ad.groupby("bid")["_in"].transform("sum")
    if a.match_v2:          # the merged table's address count follows the version-2 table (the tile outputs carry the version-1 count)
        m["n_addr_v1"] = m["n_addr"].values
        m["n_addr"] = m["bid"].map(ad.drop_duplicates("bid").set_index("bid")["n_here"]).fillna(0).astype("int64").values
        match_stats.update(measured_roofs=int(len(m)), measured_roofs_with_address=int((m["n_addr"] > 0).sum()),
                           measured_roofs_without_address=int((m["n_addr"] == 0).sum()),
                           measured_roofs_shared=int((m["n_addr"] >= 2).sum()), measured_roofs_shared_v1=int((m["n_addr_v1"] >= 2).sum()))
    j = ad.merge(m, on="bid", how="inner")
    n = j["n_here"].clip(lower=1).values.astype(float)
    shared = n >= 2
    conf = j["conf"].values.copy()
    conf[shared & (conf > 1)] = 1
    conf_old = j["conf_old"].values.copy()                  # what the rule before flat pricing would publish
    conf_old[shared & (conf_old > 1)] = 1
    sq = (j["squares"].values / n)
    plan = (j["plan_m2"].values / n)
    measured = np.isfinite(sq) & (sq > 0)
    conf[~measured] = 0
    conf_old[~measured] = 0
    place_stats = None
    if a.match_v2:
        conf, place_stats = place_rules(j, conf, n, a.buildings, a.match_modes)
    # Rules from the air-photo check (pipeline/VALIDATION.md, 165 random Toronto buildings traced on the city's 2024 photo).
    #  stale survey: a building whose own flights did not agree well enough for one estimate (conf 1) and whose published
    #    value does not rest on the 2023 flight was within 10% of the photo only 39% of the time (9 of 23 over 20% off,
    #    mostly houses rebuilt since 2015/2019) -> no price, a visit.
    #  flat roof: a roof that is all flat is cut at the open-map outline, which can cover only part of it -> a visit.
    photo_stats = None
    if not a.no_photo_rules:
        bconf = j["conf"].values; fl = j["flight"].fillna("").astype(str).values
        stale = (conf >= 1) & (bconf == 1) & np.array(["2023" not in x for x in fl])
        allflat = (conf >= 1) & (j["flat_class"].fillna("").values == "flat") & ~stale
        # flat_extent.py grew each all-flat roof over the survey points past its outline. A roof that stands alone (no
        # neighbour's roof at the same height along its edge) and does not run on past the outline keeps its estimate.
        flat_ok = np.zeros(len(j), bool)
        if a.flat_extent and os.path.exists(a.flat_extent):
            fe = pd.read_parquet(a.flat_extent).merge(j[["bid", "roof_plan_m2"]].drop_duplicates("bid"), on="bid")
            good = fe[(~fe.hit_limit) & (fe.touch_m <= 2.0) & (fe.area_grown <= 1.10 * fe.roof_plan_m2)]
            flat_ok = j["bid"].isin(set(good.bid)).values
        n_flat_all = int(allflat.sum()); allflat &= ~flat_ok
        photo_stats = dict(priced_before=int((conf >= 1).sum()), dropped_stale_survey=int(stale.sum()), dropped_flat_roof=int(allflat.sum()), flat_roofs_kept_standalone=n_flat_all - int(allflat.sum()))
        conf = conf.copy(); conf[stale | allflat] = 0
        photo_stats["priced"] = int((conf >= 1).sum())
    sq10 = np.where(measured, np.round(sq * 10), 0).astype(np.int64)
    fshare = np.nan_to_num(j["flat_share"].values.astype(float))
    has_flat = measured & (fshare >= FLAT_MIN_SHARE)
    flat10 = np.where(has_flat, np.round(np.nan_to_num(j["flat_squares"].values.astype(float)) / n * 10), 0).astype(np.int64)
    flat10 = np.minimum(flat10, sq10)                       # never more flat than roof
    p10 = np.where(measured, np.round(np.nan_to_num(j["pitch12"].values.astype(float)) * 10), 0).astype(np.int64)
    fac = np.where(measured, np.nan_to_num(j["facets"].values.astype(float)), 0).astype(np.int64)
    st10 = np.where(measured, np.round(np.nan_to_num(j["storeys"].values.astype(float), nan=0) * 10), 0).astype(np.int64)
    plan_i = np.round(np.nan_to_num(plan)).astype(np.int64)
    j["conf_pub"] = conf; j["sq10"] = sq10; j["flat10"] = flat10; j["conf_pub_old"] = conf_old
    j["shard"] = [fnv1a(k) % a.shards for k in j["key"].values]

    # --photo-city TOWN: houses of that town also carry the outline and the footprint centre (UTM 17N, EPSG:2958), so the
    # site can show the town's own air photo with the outline on it. The centre is written after the postal string: "...@X,Y"
    # with X = easting - 500000 and Y = northing - 4700000, whole metres.
    outl = {}; pos = {}
    photo = (j["city"].fillna("").astype(str).str.lower() == a.photo_city.lower()).values if a.photo_city else np.zeros(len(j), bool)
    if a.outlines or photo.any():
        import pyarrow.parquet as pq, pyarrow.compute as pc, pyarrow as pa
        wantb = set(j["bid"]) if a.outlines else set(j["bid"].values[photo])
        bt = pq.read_table(a.buildings, columns=["bid", "wkb", "x", "y"], filters=[("bid", "in", wantb)]).to_pandas()
        pb = set(j["bid"].values[photo])
        for bid, w, cx, cy in zip(bt["bid"], bt["wkb"], bt["x"], bt["y"]):
            try:
                outl[bid] = outline_of(w, cx, cy)
                if bid in pb:
                    pos[bid] = "@%d,%d" % (round(cx - 500000), round(cy - 4700000))
            except Exception:
                pass

    # write: build in a temp dir, then swap in
    out = os.path.abspath(a.out)
    tmp = out.rstrip("/") + ".tmp%d" % os.getpid()
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(tmp, "streets")); os.makedirs(os.path.join(tmp, "h"))
    dump = lambda o, p: open(p, "w", encoding="utf-8").write(json.dumps(o, ensure_ascii=False, separators=(",", ":")))
    shards = [dict() for _ in range(a.shards)]
    keys = j["key"].values; nums = j["NUMBER"].values; sh = j["shard"].values; bids = j["bid"].values
    # postal code and community: the last item of a record, a string "M1P4M5" or "M1P4M5|Community". The community is
    # written only where it is not what meta.json "places" gives for the first half of the postal code.
    pcs = j["postcode"].fillna("").astype(str).str.upper().str.replace(r"[^A-Z0-9]", "", regex=True)
    pcs = pcs.where(pcs.str.match(r"^[A-Z][0-9][A-Z][0-9][A-Z][0-9]$"), "").values
    cityv = j["city"].fillna("").astype(str).values
    comm = j["community"].fillna("").astype(str).str.strip().values
    boro = j["borough"].fillna("").astype(str).str.strip().values
    comm = np.where((comm == cityv) & (boro != "") & (boro != cityv), boro, comm)    # "Toronto" inside Toronto is "Old Toronto"
    comm = np.where(comm == cityv, "", comm).astype(object)                          # a community is named only when it is not the town
    fsa = np.array([p_[:3] for p_ in pcs], dtype=object)
    places = {}
    cdf = pd.DataFrame(dict(f=fsa, c=comm))
    cdf = cdf[cdf["f"] != ""]
    for f_, c_ in cdf.groupby("f")["c"].agg(lambda v: v.value_counts().index[0]).items():
        if c_:
            places[f_] = c_
    tails = []
    for i in range(len(j)):
        d_ = places.get(fsa[i], "")
        tails.append(pcs[i] if comm[i] == d_ else pcs[i] + "|" + comm[i])
    # streets that exist in two or more separate places: the communities, for the suggestion list
    street_comms = {}
    cx_ = np.floor(j["ax"].values / 1000.0) if "ax" in j.columns else None
    if cx_ is not None:
        cy_ = np.floor(j["ay"].values / 1000.0)
        cand = pd.DataFrame(dict(key=keys, c=comm, cx=cx_, cy=cy_)).dropna()
        cand = cand[cand.groupby("key")["c"].transform("nunique") > 1]
        for k_, g2 in cand.groupby("key", sort=False):
            cells = set(zip(g2["cx"].astype(int), g2["cy"].astype(int))); comp = {}
            for c0 in cells:                                 # cells of 1 km that touch (corners too) are one place
                if c0 in comp: continue
                comp[c0] = c0; stack = [c0]
                while stack:
                    a_, b_ = stack.pop()
                    for da in (-1, 0, 1):
                        for db in (-1, 0, 1):
                            nb = (a_ + da, b_ + db)
                            if nb in cells and nb not in comp:
                                comp[nb] = c0; stack.append(nb)
            if len(set(comp.values())) < 2: continue
            lab = [comp[c_] for c_ in zip(g2["cx"].astype(int), g2["cy"].astype(int))]
            tops = sorted(set(pd.DataFrame(dict(l=lab, c=g2["c"].values)).groupby("l")["c"].agg(lambda v: v.value_counts().index[0])) - {""})
            if len(tops) >= 2:
                street_comms[k_] = "|".join(tops)
    plc = j["_place"].values
    for i in range(len(j)):
        rec = [int(sq10[i]), int(p10[i]), int(fac[i]), int(st10[i]), int(conf[i]), int(plan_i[i])]
        o = outl.get(bids[i]) if (a.outlines or photo[i]) else None
        if flat10[i] > 0:
            rec.append(o or 0)                              # 7th slot must exist before the 8th
            rec.append(int(flat10[i]))
        elif o:
            rec.append(o)
        if photo[i] and bids[i] in pos:
            rec.append(tails[i] + pos[bids[i]])
        elif tails[i]:
            rec.append(tails[i])                            # always last, always a string
        shards[sh[i]].setdefault(keys[i], {})[nums[i] if plc[i] == 0 else "%s~%d" % (nums[i], plc[i] + 1)] = rec
    for s in range(a.shards):
        dump(shards[s], os.path.join(tmp, "h", "%d.json" % s))
    st = j.groupby("key").agg(display=("street_disp", "first"), city=("city", "first"), shard=("shard", "first")).reset_index()
    st["comms"] = st["key"].map(street_comms).fillna("")
    st["display"] = st["display"].fillna(""); st["city"] = st["city"].fillna("")
    st["p"] = [(k.split("|")[0][:2]).ljust(2, "_") for k in st["key"]]
    for p, g in st.groupby("p"):
        g = g.sort_values(["display", "city"], kind="stable")
        dump([[d_, c_, k_, int(s_)] + ([cm_.split("|")] if cm_ else []) for d_, c_, k_, s_, cm_ in zip(g["display"], g["city"], g["key"], g["shard"], g["comms"])],
             os.path.join(tmp, "streets", "%s.json" % p))
    cities = j["city"].fillna("").replace("", "unknown").value_counts()
    coverage = a.coverage or ("%d LiDAR tiles so far: " % rows["tile"].nunique() + ", ".join("%s (%d)" % (c, k) for c, k in cities.head(6).items()))
    # flights behind a published value, oldest first, and the year each address was last seen
    used = set()
    for f in pd.unique(j.loc[measured, "flight"].dropna()):
        used.update(x for x in str(f).split("+") if x)
    flights = sorted(used, key=lambda f: (fyear.get(f, 0), f))
    flight_years = sorted({fyear[f] for f in flights if fyear.get(f)})
    sy = j.loc[measured, "survey_year"].fillna(0).astype(int)
    by_year = {str(int(k)): int(v) for k, v in sy[sy > 0].value_counts().sort_index().items()}
    note = a.note or ("Roof area from open LiDAR (%s survey flights where available). Estimates, not site measurements."
                      % ("two" if int(m["flights"].max()) < 3 else "two or three"))
    meta = dict(version=1, generated=datetime.date.today().isoformat(), houses=int(len(j)), streets=int(len(st)), shards=int(a.shards),
                coverage=coverage, flights=flights, note=note, flight_years=flight_years,
                latest_survey_year=(max(flight_years) if flight_years else None), houses_by_survey_year=by_year, method_version=int(method_version))
    if place_stats is not None:     # towns whose address points are spaced along the street: the page says so beside a result there
        meta["approx_towns"] = [c for c in place_stats["approximate_towns"] if c in set(j["city"].values)]
    meta["places"] = places
    meta["duplicate_addresses"] = dup_stats["addresses_in_two_or_more_places"]
    dump(meta, os.path.join(tmp, "meta.json"))
    # flat and part-flat roofs: counts, and how many addresses are priced under the old and the new rule
    cls = j["flat_class"].values
    def by_class(values, classes):
        return {c: {str(k): int(v) for k, v in pd.Series(values[classes == c]).value_counts().sort_index().items()}
                for c in ["pitched", "small flat part", "part flat", "flat"]}
    n_addr_all = int(len(j)); pb = int((conf_old >= 1).sum()); pa = int((conf >= 1).sum())
    bcls = m["flat_class"].values
    flat_stats = dict(
        classes="by share of roof plan area under 10 degrees: pitched < 0.05, small flat part 0.05-0.3, part flat 0.3-0.8, flat >= 0.8",
        addresses={c: int((cls == c).sum()) for c in ["pitched", "small flat part", "part flat", "flat"]},
        buildings={c: int((bcls == c).sum()) for c in ["pitched", "small flat part", "part flat", "flat"]},
        addresses_with_flat10=int((flat10 > 0).sum()),
        addresses_fully_flat=int(((flat10 > 0) & (sq10 - flat10 < 10)).sum()),
        conf_by_class_addresses=by_class(conf, cls), conf_by_class_addresses_old_rule=by_class(conf_old, cls),
        conf_by_class_buildings=by_class(m["conf"].values, bcls),
        priced_before=dict(rule="flat_share >= 0.3 -> conf 0", addresses=pb, share=round(pb / max(n_addr_all, 1), 4),
                           buildings=int((m["conf_old"] >= 1).sum()), buildings_share=round(float((m["conf_old"] >= 1).mean()), 4)),
        priced_after=dict(rule="flat part priced; conf 1 at most from flat_share 0.3", addresses=pa, share=round(pa / max(n_addr_all, 1), 4),
                          buildings=int((m["conf"] >= 1).sum()), buildings_share=round(float((m["conf"] >= 1).mean()), 4)),
        newly_priced_addresses=int(((conf >= 1) & (conf_old < 1)).sum()),
        no_longer_priced_addresses=int(((conf < 1) & (conf_old >= 1)).sum()),
        split_guard=dict(rule="both flights usable and flat surfaces differ by more than %g%% of the roof -> conf 0" % FLAT_SPLIT_MAX_PCT,
                         buildings=int((m["why"] == "flights disagree on the flat part").sum()),
                         addresses=int((j["why"].values == "flights disagree on the flat part").sum())),
        cross_flight=flat_agreement(m))
    three = three_flight_stats(m, rows, mk)
    rl = j["rule"].values
    three["addresses"] = dict(roof_changed=int((rl == "roof changed").sum()), newest_differs=int((rl == "newest differs").sum()),
                              conf2_by_agreeing_pair={str(k): int(v) for k, v in pd.Series(j["agree"].values[conf == 2]).value_counts().items()})
    ratio = None
    if method_version >= 8 and a.v7_tiles_dir and os.path.isdir(a.v7_tiles_dir) \
            and os.path.abspath(a.v7_tiles_dir) not in [os.path.abspath(d) for d in dirs]:
        ratio = v8_over_v7(m, j, rows, a.v7_tiles_dir, mk)
    stats = dict(
        generated=meta["generated"], tile_dirs=dirs, tile_files=nfiles, tiles=int(rows["tile"].nunique()), flights=flights, flights_in_input=flights_in,
        flight_years=flight_years, latest_survey_year=meta["latest_survey_year"], houses_by_survey_year=by_year,
        method_version=int(method_version), method_versions_in_input=vers,
        houses=int(len(j)), buildings=int(j["bid"].nunique()), streets=int(len(st)), shards=int(a.shards), outlines=bool(a.outlines),
        by_municipality={str(k): int(v) for k, v in cities.items()},
        conf_counts_addresses={str(k): int(v) for k, v in pd.Series(conf).value_counts().sort_index().items()},
        conf_counts_buildings={str(k): int(v) for k, v in m["conf"].value_counts().sort_index().items()},
        buildings_by_flights={str(k): int(v) for k, v in m["flights"].value_counts().sort_index().items()},
        shared_roof_addresses=int(shared.sum()), skipped_malformed_numbers=n_bad_num,
        duplicate_addresses=dict(dup_stats, conf_of_extra_houses={str(k): int(v) for k, v in pd.Series(conf[plc > 0]).value_counts().sort_index().items()},
                                 streets_in_two_places=int(len(street_comms)), records_with_postal_code=int(sum(1 for t in tails if t[:1].isalpha())),
                                 records_with_community_written=int(sum(1 for t in tails if "|" in t)), places_in_meta=int(len(places))),
        why_counts={str(k): int(v) for k, v in m.loc[m["conf"] < 2, "why"].value_counts().head(25).items()},
        cross_flight_agreement=agreement(m),
        three_flights=three, v8_over_v7=ratio,
        flat_roofs=flat_stats,
        medians=dict(squares=round(float(np.nanmedian(j["squares"])), 1), pitch12=round(float(np.nanmedian(j["pitch12"])), 1),
                     plan_m2=round(float(np.nanmedian(j["plan_m2"])), 1),
                     roof_plan_over_footprint=round(float(np.nanmedian(m["roof_plan_m2"] / m["plan_m2"])), 3)),
        rules="conf 2: any two flights within %g%% and no tree flag (value = mean of that pair, the pair with the newest flight first). "
              "conf 1: some pair within %g%%, or one usable flight, or shared roof, or flat_share >= 0.3 (part flat or flat roof: a range, "
              "never a single price), or roof changed (newest flight over %g%% from both older ones, which agree, and the ridge moved over %g m: "
              "newest flight alone), or newest differs (the same without the ridge moving: the older flights' value). "
              "conf 0: no two flights within %g%%, not measurable, or the compared flights' flat surfaces differ by more than 25%% of the roof. "
              "flat10 (8th item) = flat surface, exported when flat_share >= 0.05." % (a.conf2_pct, a.conf1_pct, a.changed_pct, a.changed_ridge_m, a.conf1_pct))
    if match_stats is not None:
        stats["address_match"] = dict(version=2, **match_stats)
        stats["address_place"] = place_stats
    if photo_stats is not None:
        stats["photo_rules"] = photo_stats
    open(os.path.join(tmp, "stats.json"), "w").write(json.dumps(stats, indent=1))
    old = out.rstrip("/") + ".old%d" % os.getpid()
    if os.path.exists(out):
        os.rename(out, old)
    os.rename(tmp, out)
    shutil.rmtree(old, ignore_errors=True)
    if a.merged:
        mm = m.copy()
        mm["facets"] = mm["facets"].fillna(0).astype("int32")
        mm.to_parquet(a.merged + ".tmp", index=False); os.replace(a.merged + ".tmp", a.merged)
    print(json.dumps({k: stats[k] for k in ["houses", "buildings", "streets", "conf_counts_addresses", "buildings_by_flights", "skipped_malformed_numbers"]}))
    print("flat roofs:", json.dumps({k: flat_stats[k] for k in ["addresses", "priced_before", "priced_after", "newly_priced_addresses", "no_longer_priced_addresses", "split_guard"]}))
    print("agreement (both flights usable):", json.dumps(stats["cross_flight_agreement"]["both_flights_usable"]))
    print("agreement (conf 2):", json.dumps(stats["cross_flight_agreement"]["conf2"]))
    print("flights used:", flights, "latest survey year:", meta["latest_survey_year"], "by year:", by_year, "method version:", method_version)
    if three.get("buildings_three_or_more_flights"):
        print("three flights:", json.dumps({k: three[k] for k in ["conf2", "conf2_by_agreeing_pair", "roof_changed", "newest_differs"]}))
        print("inside conf 2:", json.dumps(three["inside_conf2"]))
    if ratio:
        print("v8 / v7:", json.dumps(ratio))
    if match_stats is not None:
        print("address match v2:", json.dumps({k: v for k, v in match_stats.items() if k != "note"}))
    print("written to", out)


if __name__ == "__main__":
    main()
