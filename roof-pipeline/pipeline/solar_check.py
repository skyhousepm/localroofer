#!/usr/bin/env python3
"""Independent comparison against Google's Solar API (buildingInsights:findClosest).
The key is added by the session's network proxy (X-Goog-Api-Key); nothing secret is in this file.
  python3 solar_check.py sample  --merged JOB1/out/merged_v8.parquet --n 2000   # pick houses, write out/solar/sample.parquet
  python3 solar_check.py fetch   [--limit 50]                                     # call the API, resumable, out/solar/results.jsonl
  python3 solar_check.py report                                                   # agreement by confidence, attached/detached
Google's "wholeRoofStats.areaMeters2" is roof area accounting for tilt, from aerial imagery: a different sensor and method.
It is not ground truth either; it is a second opinion."""
import os, sys, json, time, argparse, urllib.request, urllib.error
import numpy as np, pandas as pd
HERE = os.path.dirname(os.path.abspath(__file__)); JOB1 = os.path.dirname(HERE); OUT = os.path.join(JOB1, "out", "solar")
def sample(a):
    m = pd.read_parquet(a.merged)
    m = m[(m["conf"] >= 1) & m["sloped_m2"].between(60, 500)]
    rs = np.random.RandomState(11)
    parts = []
    for conf, n in ((2, int(a.n * 0.7)), (1, a.n - int(a.n * 0.7))):
        g = m[m["conf"] == conf]; parts.append(g.sample(min(n, len(g)), random_state=rs))
    s = pd.concat(parts); os.makedirs(OUT, exist_ok=True); s.to_parquet(os.path.join(OUT, "sample.parquet"), index=False)
    print(len(s), "houses sampled;", s["conf"].value_counts().to_dict())
def fetch(a):
    s = pd.read_parquet(os.path.join(OUT, "sample.parquet")); res = os.path.join(OUT, "results.jsonl")
    done = set(j["bid"] for j in map(json.loads, open(res)) if j.get("ok") or j.get("status") == 404) if os.path.exists(res) else set()
    todo = s[~s["bid"].isin(done)]
    if a.limit: todo = todo.head(a.limit)
    ok = fail = 0
    with open(res, "a") as f:
        for r in todo.itertuples():
            u = ("https://solar.googleapis.com/v1/buildingInsights:findClosest?location.latitude=%.7f&location.longitude=%.7f&requiredQuality=MEDIUM"
                 % (r.lat, r.lon))
            try:
                req = urllib.request.Request(u, headers={"X-Goog-Api-Key": "placeholder"})
                d = json.load(urllib.request.urlopen(req, timeout=30)); sp = d.get("solarPotential", {})
                out = dict(bid=r.bid, ok=True, whole_m2=sp.get("wholeRoofStats", {}).get("areaMeters2"), ground_m2=sp.get("wholeRoofStats", {}).get("groundAreaMeters2"),
                           bldg_m2=sp.get("buildingStats", {}).get("areaMeters2"), segments=len(sp.get("roofSegmentStats", [])),
                           seg=[(x["stats"]["areaMeters2"], x.get("pitchDegrees")) for x in sp.get("roofSegmentStats", [])],
                           quality=d.get("imageryQuality"), date=d.get("imageryDate"), center=d.get("center"))
                ok += 1
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf8", "replace")[:300]; out = dict(bid=r.bid, ok=False, status=e.code, err=body); fail += 1
                if e.code in (400, 401, 403, 429): print("stopping:", e.code, body[:160]); break
            except Exception as e:
                out = dict(bid=r.bid, ok=False, err=str(e)[:200]); fail += 1
            f.write(json.dumps(out) + "\n"); f.flush(); time.sleep(0.12)
    print("fetched ok", ok, "failed", fail)
def report(a):
    s = pd.read_parquet(os.path.join(OUT, "sample.parquet")); r = pd.DataFrame([json.loads(l) for l in open(os.path.join(OUT, "results.jsonl"))])
    d = s.merge(r[r["ok"] == True], on="bid"); d = d[d["whole_m2"].notna()]
    from pyproj import Transformer
    to = Transformer.from_crs(4326, 2958, always_xy=True)
    cx, cy = to.transform([c["longitude"] for c in d["center"]], [c["latitude"] for c in d["center"]])
    d["center_off_m"] = np.hypot(np.array(cx) - d["x"].values, np.array(cy) - d["y"].values)
    d["ratio"] = d["sloped_m2"] / d["whole_m2"]; d["ratio_b"] = d["sloped_m2"] / d["bldg_m2"]
    def line(name, g, col="ratio"):
        e = (g[col] - 1).abs() * 100
        print("%-34s n=%5d  ours/Google median %.3f  | within 5%%: %3.0f%%  within 10%%: %3.0f%%  median gap %.1f%%" % (name, len(g), g[col].median(), (e < 5).mean() * 100, (e < 10).mean() * 100, e.median()))
    print("matched", len(d), "of", len(s), "; imagery quality", d["quality"].value_counts().to_dict())
    same = d[d["center_off_m"] < 6]
    print("same building (Google's centre within 6 m of ours):", len(same))
    for nm, g in (("all, vs wholeRoofStats", same), ("conf 2", same[same["conf"] == 2]), ("conf 1", same[same["conf"] == 1]),
                  ("conf 2, one address", same[(same["conf"] == 2) & (same.get("n_addr", 1) == 1)]), ("HIGH imagery, conf 2", same[(same["conf"] == 2) & (same["quality"] == "HIGH")])):
        if len(g): line(nm, g)
    line("all, vs buildingStats", same, "ratio_b")
    same.to_parquet(os.path.join(OUT, "compare.parquet"), index=False)
if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("cmd", choices=["sample", "fetch", "report"]); p.add_argument("--merged", default=os.path.join(JOB1, "out", "merged_v8.parquet"))
    p.add_argument("--n", type=int, default=2000); p.add_argument("--limit", type=int, default=0); a = p.parse_args(); globals()[a.cmd](a)
