#!/usr/bin/env python3
"""score.py - the owner's final check: our roof areas against real ones.

  python3 score.py TRUTH.csv                                   # against JOB1/out/merged.parquet
  python3 score.py TRUTH.csv --export /path/to/export_dir       # against the public shards (what the site serves)
  python3 score.py TRUTH.csv --per-house /owner/only/results.csv   # per-house lines, to a file the owner chooses
  python3 score.py TRUTH.csv --worst 10                         # also print the 10 worst misses (shows addresses!)
  python3 score.py --selftest                                   # tiny made-up test, proves it runs

TRUTH.csv: one roof per line with the columns
  address   "123 Bessborough Drive", "12A Main St E", "Unit 4 - 88 Queen Street West", "45 Elm Ave, Toronto, ON M4G 1X1"
  city      "Toronto" (former municipalities - North York, Scarborough, Etobicoke, East York, York - are read as Toronto)
  one of    squares | sloped_sqft | sloped_m2        the roof's true sloped area
  source    optional (paid report, roofer's invoice, tape) - summarised by source when present

What it prints, and nothing more unless asked: how many roofs were found in our data, the share
within 5 % and within 10 % of the truth, the median signed error (bias), the same by confidence
level and by attached / detached, and how many misses are large.  The owner's target is the
"within 5 %" line: 9 of 10.  Addresses and per-house numbers are never printed (the truth set must
stay unseen by the people building the measurement): they go only to --per-house FILE, or to the
screen with --worst N.

Matching is by civic number + street key exactly as merge_export.py publishes them:
  number  upper case, spaces removed, must look like 123 or 123A          (merge_export.NUM_RE)
  key     lower-case street with everything but a-z0-9 removed + "|" + the same for the city
          (merge_export.KEY_RE); the street is first brought to the spelling the address table
          displays (Drive -> Dr, Crescent -> Cres, Court -> Crt, West -> W ...)
Our value is the published one: squares of the building, divided by the number of civic addresses
on the footprint (shared roofs), confidence capped at 1 for shared roofs.
"""
import os, sys, re, csv, json, argparse, math, tempfile, shutil
HERE = os.path.dirname(os.path.abspath(__file__))
JOB1 = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(1, os.path.join(JOB1, "data"))
from merge_export import NUM_RE, KEY_RE, fnv1a          # the one normalisation, shared with the export

SQFT_PER_M2 = 10.7639
# long form -> the form addresses.parquet displays (street_disp); keys are compared lower-case
TYPES = {"street": "st", "str": "st", "avenue": "ave", "av": "ave", "road": "rd", "drive": "dr", "crescent": "cres", "cr": "cres", "cresc": "cres",
         "court": "crt", "ct": "crt", "boulevard": "blvd", "boul": "blvd", "place": "pl", "circle": "cir", "terrace": "terr", "ter": "terr",
         "square": "sq", "gardens": "gdns", "heights": "hts", "parkway": "pkwy", "pky": "pkwy", "highway": "hwy", "point": "pt",
         "private": "pvt", "pathway": "ptwy", "circuit": "circt", "concession": "conc", "trl": "trail", "ln": "lane", "gt": "gate", "grv": "grove"}
DIRS = {"north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw"}
CITY_ALIAS = {"northyork": "toronto", "scarborough": "toronto", "etobicoke": "toronto", "eastyork": "toronto", "york": "toronto",
              "oldtoronto": "toronto", "cityoftoronto": "toronto", "leaside": "toronto", "weston": "toronto", "willowdale": "toronto",
              "donmills": "toronto", "stouffville": "whitchurchstouffville", "georgetown": "haltonhills", "acton": "haltonhills",
              "bolton": "caledon", "thornhill": "", "woodbridge": "vaughan", "maple": "vaughan", "concord": "vaughan", "kleinburg": "vaughan",
              "unionville": "markham", "streetsville": "mississauga", "portcredit": "mississauga", "malton": "mississauga"}
_strip = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())


def parse_address(address):
    """'Unit 4 - 88 Queen Street West, Toronto' -> ('88', 'Queen Street West', 'Toronto' or '')."""
    a = (address or "").strip()
    parts = [p.strip() for p in a.split(",")]
    a = parts[0]
    city = parts[1] if len(parts) > 1 else ""
    a = re.sub(r"^(unit|apt|apartment|suite|ste|#)\s*[A-Za-z0-9]+\s*[-,]?\s*", "", a, flags=re.I)
    m = re.match(r"^[A-Za-z0-9]{1,5}\s*-\s*(\d.*)$", a)                    # "4-88 Queen St": unit - number
    if m:
        a = m.group(1)
    m = re.match(r"^(\d{1,6}\s?[A-Za-z]{0,2})\s+(.+)$", a)
    if not m:
        return "", a, city
    num = m.group(1).upper().replace(" ", "")
    street = re.sub(r"\s+(unit|apt|suite|#)\s*\S+$", "", m.group(2).strip(), flags=re.I)
    return num, street, city


def street_forms(street):
    """Street spellings to try, most literal first (lower case words)."""
    w = [x for x in re.split(r"[\s.]+", (street or "").lower().replace("'", "")) if x]
    forms = [" ".join(w)]
    v = list(w)
    if v and v[-1] in DIRS:
        v[-1] = DIRS[v[-1]]
    k = len(v) - 2 if (len(v) >= 2 and v[-1] in DIRS.values()) else len(v) - 1
    if k >= 1 and v[k] in TYPES:                    # never the first word ("Court Rd", "The Terrace")
        v[k] = TYPES[v[k]]
    forms.append(" ".join(v))
    if v and v[0] == "saint":
        forms.append(" ".join(["st"] + v[1:]))
    out = []
    for f in forms:
        if f not in out:
            out.append(f)
    return out


def keys_for(street, city):
    """Candidate street keys (merge_export's rule), most literal first."""
    c = _strip(city)
    cities = [c] + ([CITY_ALIAS[c]] if c in CITY_ALIAS and CITY_ALIAS[c] != c else [])
    out = []
    for f in street_forms(street):
        for cc in cities:
            k = _strip(f) + "|" + cc
            if KEY_RE.match(k) and k not in out:
                out.append(k)
    return out


def truth_squares(row):
    def num(v):
        try:
            x = float(str(v).replace(",", "").strip())
            return x if math.isfinite(x) and x > 0 else None
        except Exception:
            return None
    if num(row.get("squares")) is not None:
        return num(row.get("squares"))
    if num(row.get("sloped_sqft")) is not None:
        return num(row.get("sloped_sqft")) / 100.0
    if num(row.get("sloped_m2")) is not None:
        return num(row.get("sloped_m2")) * SQFT_PER_M2 / 100.0
    return None


# ----------------------------------------------------------------------------- our side
class ExportLookup:
    """The public shards: DIR/meta.json, DIR/h/{shard}.json -> {key: {NUMBER: [sq10, pitch, facets, storeys, conf, plan, ...]}}."""
    def __init__(self, d):
        self.d = d
        self.shards = int(json.load(open(os.path.join(d, "meta.json")))["shards"])
        self.cache = {}
        self.what = "export %s" % d

    def _shard(self, key):
        s = fnv1a(key) % self.shards
        if s not in self.cache:
            p = os.path.join(self.d, "h", "%d.json" % s)
            self.cache[s] = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
        return self.cache[s]

    def find(self, keys, number):
        """-> (status, record); status: ok | no such street | number not on street."""
        seen_street = False
        for k in keys:
            st = self._shard(k).get(k)
            if st is None:
                continue
            seen_street = True
            rec = st.get(number)
            if rec is not None:
                return "ok", dict(key=k, squares=rec[0] / 10.0, conf=int(rec[4]), bid=None)
        return ("number not on street" if seen_street else "no such street"), None


class MergedLookup:
    """JOB1/out/merged.parquet (one row per building) + addresses.parquet, published the way merge_export does."""
    def __init__(self, merged, addresses, keys):
        import pandas as pd, pyarrow.parquet as pq
        self.what = "merged %s" % merged
        m = pd.read_parquet(merged, columns=["bid", "squares", "conf"])
        ad = pq.read_table(addresses, columns=["number", "key", "street_disp", "city", "bid"], filters=[("key", "in", sorted(set(keys)))]).to_pandas() if keys else None
        self.streets = set(); self.tab = {}
        if ad is None or not len(ad):
            return
        self.streets = set(ad["key"].dropna())
        ad = ad[ad["bid"].notna() & ad["bid"].isin(set(m["bid"]))].copy()
        ad["NUMBER"] = ad["number"].astype(str).str.strip().str.upper().str.replace(" ", "", regex=False)
        ad = ad[ad["NUMBER"].str.match(NUM_RE.pattern)]
        # civic numbers per building counted over ALL its streets, as the export does
        allad = pq.read_table(addresses, columns=["number", "key", "bid"], filters=[("bid", "in", sorted(set(ad["bid"])))]).to_pandas()
        allad["NUMBER"] = allad["number"].astype(str).str.strip().str.upper().str.replace(" ", "", regex=False)
        allad = allad[allad["NUMBER"].str.match(NUM_RE.pattern) & allad["key"].fillna("").str.match(KEY_RE.pattern)].drop_duplicates(["key", "NUMBER"])
        n_here = allad.groupby("bid").size()
        ad = ad.drop_duplicates(["key", "NUMBER"], keep="first")
        j = ad.merge(m, on="bid", how="inner")
        for k, num, bid, sq, conf in zip(j["key"], j["NUMBER"], j["bid"], j["squares"], j["conf"]):
            n = max(int(n_here.get(bid, 1)), 1)
            ok = sq is not None and math.isfinite(sq) and sq > 0
            c = int(conf) if ok else 0
            if n >= 2 and c > 1:
                c = 1
            self.tab[(k, num)] = dict(key=k, squares=round(sq / n, 1) if ok else 0.0, conf=c, bid=bid)

    def find(self, keys, number):
        seen = False
        for k in keys:
            if k in self.streets:
                seen = True
            r = self.tab.get((k, number))
            if r is not None:
                return "ok", r
        return ("number not on street" if seen else "no such street"), None


def attached_flags(recs, addresses):
    """recs: list of dicts with key, number[, bid].  -> {index: 'detached' | 'attached'}; missing = unknown.
    attached = another footprint within 0.3 m, or several civic addresses on the footprint."""
    out = {}
    try:
        import numpy as np, pyarrow.parquet as pq, shapely
        from shapely import STRtree
        import load
        keys = sorted({r["key"] for r in recs})
        ad = pq.read_table(addresses, columns=["number", "key", "bid", "tile"], filters=[("key", "in", keys)]).to_pandas()
        ad["NUMBER"] = ad["number"].astype(str).str.strip().str.upper().str.replace(" ", "", regex=False)
        ad = ad[ad["bid"].notna()].drop_duplicates(["key", "NUMBER"])
        loc = {(k, n): (b, t) for k, n, b, t in zip(ad["key"], ad["NUMBER"], ad["bid"], ad["tile"])}
        tiles = {}
        for i, r in enumerate(recs):
            bt = loc.get((r["key"], r["number"]))
            if bt is None:
                continue
            bid, tile = bt
            if tile not in tiles:
                t = load.buildings_table(tile, ["bid", "wkb", "n_addr", "tile"]).to_pandas()
                g = shapely.from_wkb(t["wkb"].values)
                tiles[tile] = (list(t["bid"]), g, STRtree(list(g)), t["n_addr"].fillna(0).astype(int).values)
            bids, g, tree, na = tiles[tile]
            if bid not in bids:
                continue
            k = bids.index(bid)
            near = [q for q in tree.query(g[k], predicate="dwithin", distance=0.3) if q != k]
            out[i] = "attached" if (len(near) or na[k] > 1) else "detached"
    except Exception as e:
        print("(attached / detached not available: %s)" % str(e)[:120])
    return out


# ----------------------------------------------------------------------------- scoring
def read_truth(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in rd]
    return rows


def score(rows, lookup_factory, addresses=None, want_attached=True):
    """-> list of per-house dicts (same order as rows)."""
    parsed = []
    for r in rows:
        num, street, city2 = parse_address(r.get("address", ""))
        city = r.get("city", "") or city2
        parsed.append(dict(address=r.get("address", ""), city=city, source=r.get("source", ""), number=num, keys=keys_for(street, city),
                           truth=truth_squares(r)))
    lk = lookup_factory([k for p in parsed for k in p["keys"]])
    out = []
    for p in parsed:
        o = dict(address=p["address"], city=p["city"], source=p["source"], number=p["number"], key="", status="", conf="", kind="",
                 ours_squares="", truth_squares="" if p["truth"] is None else round(p["truth"], 2), err_pct="")
        if p["truth"] is None:
            o["status"] = "no truth value"
        elif not NUM_RE.match(p["number"] or ""):
            o["status"] = "address not understood"
        elif not p["keys"]:
            o["status"] = "address not understood"
        else:
            st, rec = lk.find(p["keys"], p["number"])
            o["status"] = st
            if rec is not None:
                o["key"] = rec["key"]; o["conf"] = rec["conf"]; o["bid"] = rec.get("bid")
                if rec["squares"] > 0:
                    o["ours_squares"] = rec["squares"]
                    o["err_pct"] = round(100.0 * (rec["squares"] - p["truth"]) / p["truth"], 2)
                else:
                    o["status"] = "found, no area published"
        out.append(o)
    hit = [i for i, o in enumerate(out) if o["key"]]
    if want_attached and addresses and os.path.exists(addresses) and hit:
        fl = attached_flags([dict(key=out[i]["key"], number=out[i]["number"]) for i in hit], addresses)
        for j, i in enumerate(hit):
            out[i]["kind"] = fl.get(j, "")
    return out, lk.what


def _line(name, errs):
    import statistics
    n = len(errs)
    if not n:
        return "  %-34s n=0" % name
    a = [abs(e) for e in errs]
    return "  %-34s n=%-4d within 5%%: %3d (%3.0f%%)   within 10%%: %3d (%3.0f%%)   median signed error %+.1f%%   median abs %.1f%%" % (
        name, n, sum(x <= 5 for x in a), 100.0 * sum(x <= 5 for x in a) / n, sum(x <= 10 for x in a), 100.0 * sum(x <= 10 for x in a) / n,
        statistics.median(errs), statistics.median(a))


def summary(res, what, worst=0):
    L = []
    n = len(res)
    scored = [o for o in res if o["err_pct"] != ""]
    L.append("score.py: %d roofs in the truth file, against %s" % (n, what))
    st = {}
    for o in res:
        st[o["status"]] = st.get(o["status"], 0) + 1
    L.append("matched to an address in our data: %d of %d; with a published area: %d" % (sum(1 for o in res if o["key"]), n, len(scored)))
    for k in sorted(st, key=lambda k: -st[k]):
        if k != "ok":
            L.append("  not scored - %s: %d" % (k, st[k]))
    priced = [o for o in scored if o["conf"] in (1, 2)]
    L.append("")
    L.append(_line("PRICED (confidence 1 or 2)", [o["err_pct"] for o in priced]))
    L.append(_line("  confidence 2", [o["err_pct"] for o in scored if o["conf"] == 2]))
    L.append(_line("  confidence 1", [o["err_pct"] for o in scored if o["conf"] == 1]))
    L.append(_line("confidence 0 (shown as unreliable)", [o["err_pct"] for o in scored if o["conf"] == 0]))
    L.append(_line("everything with an area", [o["err_pct"] for o in scored]))
    L.append("")
    for kind in ("detached", "attached", ""):
        x = [o for o in priced if o["kind"] == kind]
        if x:
            L.append(_line("priced, %s" % (kind or "attached/detached unknown"), [o["err_pct"] for o in x]))
            c2 = [o["err_pct"] for o in x if o["conf"] == 2]
            if c2 and kind:
                L.append(_line("  ... of which confidence 2", c2))
    srcs = sorted({o["source"] for o in priced if o["source"]})
    if len(srcs) > 1:
        L.append("")
        for s in srcs:
            L.append(_line("priced, source: %s" % s[:20], [o["err_pct"] for o in priced if o["source"] == s]))
    a = [abs(o["err_pct"]) for o in priced]
    L.append("")
    L.append("large misses among priced roofs: over 10%%: %d, over 20%%: %d, over 30%%: %d" % (sum(x > 10 for x in a), sum(x > 20 for x in a), sum(x > 30 for x in a)))
    c2 = [abs(o["err_pct"]) for o in scored if o["conf"] == 2]
    if c2:
        L.append("TARGET (within 5%% on 9 of 10): confidence 2: %d of %d = %.0f%%;  all priced: %d of %d = %.0f%%" % (
            sum(x <= 5 for x in c2), len(c2), 100.0 * sum(x <= 5 for x in c2) / len(c2), sum(x <= 5 for x in a), len(a), 100.0 * sum(x <= 5 for x in a) / max(len(a), 1)))
    elif a:
        L.append("TARGET (within 5%% on 9 of 10): all priced: %d of %d = %.0f%%" % (sum(x <= 5 for x in a), len(a), 100.0 * sum(x <= 5 for x in a) / len(a)))
    if n and len(scored) < 20:
        L.append("note: fewer than 20 scored roofs - the percentages above are rough (one roof moves them by %.0f points)" % (100.0 / max(len(scored), 1)))
    if worst:
        L.append("")
        L.append("worst %d misses (asked for with --worst):" % worst)
        for o in sorted(scored, key=lambda o: -abs(o["err_pct"]))[:worst]:
            L.append("  %+7.1f%%  ours %6.1f  truth %6.1f squares  conf %s  %-8s  %s, %s" % (o["err_pct"], o["ours_squares"], o["truth_squares"], o["conf"], o["kind"], o["address"], o["city"]))
    else:
        L.append("(worst misses are listed, largest first, in the --per-house file; --worst N prints them here)")
    return "\n".join(L)


def write_per_house(res, path):
    cols = ["address", "city", "source", "status", "number", "key", "conf", "kind", "ours_squares", "truth_squares", "err_pct"]
    order = sorted(range(len(res)), key=lambda i: -(abs(res[i]["err_pct"]) if res[i]["err_pct"] != "" else -1))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for i in order:
            w.writerow(res[i])


# ----------------------------------------------------------------------------- self test
def selftest():
    """A made-up export (5 streets, 9 addresses) and a made-up truth file; checks the matching and the sums."""
    d = tempfile.mkdtemp(prefix="score_selftest_")
    try:
        shards = 4
        recs = {  # key -> number -> [sq10, pitch12x10, facets, storeys x10, conf, plan_m2]
            "bessboroughdr|toronto": {"123": [152, 70, 4, 20, 2, 80], "125": [200, 80, 4, 20, 2, 95], "12A": [98, 60, 2, 10, 1, 60]},
            "queenstw|toronto": {"88": [180, 90, 2, 20, 1, 70], "90": [181, 90, 2, 20, 1, 70]},
            "stclairavee|toronto": {"7": [300, 40, 6, 20, 2, 150]},
            "elmcrt|markham": {"45": [250, 60, 8, 20, 2, 120], "47": [0, 0, 0, 0, 0, 110]},
            "theterrace|toronto": {"3": [140, 60, 4, 20, 0, 75]},
        }
        os.makedirs(os.path.join(d, "h"))
        sh = [dict() for _ in range(shards)]
        for k, v in recs.items():
            assert KEY_RE.match(k)
            sh[fnv1a(k) % shards][k] = v
        for s in range(shards):
            json.dump(sh[s], open(os.path.join(d, "h", "%d.json" % s), "w"))
        json.dump(dict(version=1, shards=shards), open(os.path.join(d, "meta.json"), "w"))
        truth = os.path.join(d, "truth.csv")
        with open(truth, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["address", "city", "squares", "sloped_sqft", "sloped_m2", "source"])
            w.writerow(["123 Bessborough Drive", "Toronto", "15.0", "", "", "report"])              # 15.2 vs 15.0  +1.3%
            w.writerow(["125 BESSBOROUGH DR.", "East York", "", "1905", "", "report"])              # 20.0 vs 19.05 +5.0% (4.99)
            w.writerow(["12a Bessborough Dr", "toronto", "", "", "100", "invoice"])                 # 9.8 vs 10.76 -8.95%
            w.writerow(["Unit 4 - 88 Queen Street West", "Toronto", "20", "", "", "invoice"])       # 18.0 vs 20 -10.0%
            w.writerow(["7 St. Clair Avenue East, Toronto, ON M4T 1L8", "", "30.3", "", "", "report"])   # 30.0 vs 30.3 -1.0%
            w.writerow(["45 Elm Court", "Markham", "24", "", "", "tape"])                           # 25.0 vs 24 +4.2%
            w.writerow(["47 Elm Court", "Markham", "22", "", "", "tape"])                           # found, no area
            w.writerow(["3 The Terrace", "Toronto", "10", "", "", "tape"])                          # conf 0: 14.0 vs 10 +40%
            w.writerow(["999 Bessborough Drive", "Toronto", "12", "", "", "tape"])                  # number not on street
            w.writerow(["5 Nowhere Lane", "Toronto", "12", "", "", "tape"])                         # no such street
            w.writerow(["Elm Court", "Markham", "12", "", "", "tape"])                              # not understood
            w.writerow(["46 Elm Court", "Markham", "", "", "", "tape"])                             # no truth value
        rows = read_truth(truth)
        res, what = score(rows, lambda keys: ExportLookup(d), addresses=None)
        print(summary(res, "a made-up export (self test)", worst=3))
        ph = os.path.join(d, "per_house.csv")
        write_per_house(res, ph)
        got = [o["err_pct"] for o in res]
        want = [1.33, 4.99, -8.95, -10.0, -0.99, 4.17, "", 40.0, "", "", "", ""]
        assert got == want, got
        assert [o["status"] for o in res][6:] == ["found, no area published", "ok", "number not on street", "no such street", "address not understood", "no truth value"]
        assert sum(1 for _ in open(ph)) == 13
        assert parse_address("4-88 Queen St W") == ("88", "Queen St W", "") and keys_for("Saint Clair Avenue East", "York")[-1] == "stclairavee|toronto"
        print("\nself test passed (12 made-up rows: 7 scored, 5 not scored for 5 different reasons; per-house file written and removed)")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("truth", nargs="?", help="CSV: address, city, squares | sloped_sqft | sloped_m2 [, source]")
    ap.add_argument("--export", help="export directory written by merge_export.py (meta.json, h/)")
    ap.add_argument("--merged", default=os.path.join(JOB1, "out", "merged.parquet"), help="merged.parquet (used when --export is not given)")
    ap.add_argument("--addresses", default=os.path.join(JOB1, "data", "addresses.parquet"))
    ap.add_argument("--per-house", help="write per-house results (addresses, our value, truth, error) to this file; nothing per-house is printed")
    ap.add_argument("--worst", type=int, default=0, help="print the N worst misses with their addresses")
    ap.add_argument("--no-attached", action="store_true", help="skip the attached / detached split (it reads the footprints)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.truth:
        ap.error("give the truth CSV (or --selftest)")
    rows = read_truth(a.truth)
    if a.export:
        factory = lambda keys: ExportLookup(a.export)
    else:
        factory = lambda keys: MergedLookup(a.merged, a.addresses, keys)
    res, what = score(rows, factory, addresses=a.addresses, want_attached=not a.no_attached)
    print(summary(res, what, worst=a.worst))
    if a.per_house:
        write_per_house(res, a.per_house)
        print("per-house results written to %s" % a.per_house)


if __name__ == "__main__":
    main()
