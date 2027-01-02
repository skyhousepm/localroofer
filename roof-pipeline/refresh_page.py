#!/usr/bin/env python3
"""Rebuild the public export, refresh the try-it page's data and status, print the file list to publish.
usage: refresh_page.py "<coverage sentence>" [--tiles-dir DIR ...] [--shards N] [--no-outlines] [--no-export]
  --tiles-dir  tile outputs to merge (<DIR>/<flight>/<tile>.parquet); repeat it or give a comma list.
               Default: JOB1/out/tiles_v8, plus JOB1/out/tiles_v8_2023 when it exists.
               (version 7 as before: --tiles-dir JOB1/out/tiles)
The merged table goes to JOB1/out/merged_v8.parquet, or to JOB1/out/merged.parquet when the input is
JOB1/out/tiles alone, so a version-8 refresh does not overwrite the version-7 table."""
import json, os, subprocess, sys, shutil, glob, datetime, random
J = os.path.dirname(os.path.abspath(__file__))
cov = sys.argv[1]
shards = int(sys.argv[sys.argv.index('--shards') + 1]) if '--shards' in sys.argv else 40
dirs = []
for i, x in enumerate(sys.argv):
    v = sys.argv[i + 1] if x == '--tiles-dir' and i + 1 < len(sys.argv) else x[len('--tiles-dir='):] if x.startswith('--tiles-dir=') else ''
    dirs += [d for d in v.split(',') if d and d not in dirs]
if not dirs:
    dirs = [J + '/out/tiles_v8'] + ([J + '/out/tiles_v8_2023'] if os.path.isdir(J + '/out/tiles_v8_2023') else [])
v7_only = [os.path.abspath(d) for d in dirs] == [os.path.abspath(J + '/out/tiles')]
cmd = ['python3', J + '/pipeline/merge_export.py', '--out', J + '/export', '--shards', str(shards), '--coverage', cov,
       '--merged', J + ('/out/merged.parquet' if v7_only else '/out/merged_v8.parquet')]
for d in dirs: cmd += ['--tiles-dir', d]
if '--no-outlines' not in sys.argv: cmd.append('--outlines')
if '--match-v1' not in sys.argv: cmd.append('--match-v2')   # version-2 address assignment and the address-certainty rule (prep/MATCH_V2.md)
if '--no-export' not in sys.argv:          # --no-export: keep JOB1/export as it is and only refresh the page's copy and status
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
st = json.load(open(J + '/export/stats.json')); meta = json.load(open(J + '/export/meta.json'))
# three example addresses: conf 2, no flat part, different streets, ordinary size
streets = {}
for f in glob.glob(J + '/export/streets/*.json'):
    for row in json.load(open(f)): streets[row[2]] = (row[0], row[1])   # [display, city, key, shard, communities?]
rnd = random.Random(7); ex = []; seen = set()
files = sorted(glob.glob(J + '/export/h/*.json')); rnd.shuffle(files)
for f in files:
    for key, nums in json.load(open(f)).items():
        if key in seen or key not in streets: continue
        if any('~' in n for n in nums): continue               # a street with an address that exists in two places is not an example
        flat = lambda r: len(r) > 7 and isinstance(r[7], (int, float)) and r[7]   # the last item may be the postal code, a string
        good = [n for n, r in nums.items() if r[4] == 2 and 120 <= r[0] <= 260 and r[2] >= 4 and not flat(r)]
        if len(good) >= 8:
            n = sorted(good)[len(good) // 2]; seen.add(key)
            ex.append(f"{n} {streets[key][0]}, {streets[key][1]}")
    if len(ex) >= 3: break
meta['examples'] = ex[:3]
json.dump(meta, open(J + '/export/meta.json', 'w'), separators=(',', ':'))
# the gap between the two newest usable flights of a house (not the pair the merge chose, which would flatter it);
# with two flights per house this is the same as both_flights_usable
ag = st['cross_flight_agreement'].get('newest_two_usable') or {}
if not ag.get('n'): ag = st['cross_flight_agreement']['both_flights_usable']
c2 = st['cross_flight_agreement'].get('conf2') or {}
cc = st['conf_counts_addresses']
S = json.load(open(J + '/status_base.json'))
S.update(updated=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC'), houses=st['houses'], streets=st['streets'], coverage=cov,
         agreement={"houses": ag['n'], "median_pct": round(ag['median_abs_diff_pct'], 1), "within5_pct": round(100 * ag['within_5pct'])},
         priced={"one_price": cc.get('2', 0), "range": cc.get('1', 0), "visit": cc.get('0', 0)})
S.update(flights=meta.get('flights'), flight_years=meta.get('flight_years'), latest_survey_year=meta.get('latest_survey_year'),
         houses_by_survey_year=meta.get('houses_by_survey_year'), method_version=meta.get('method_version'))
tf = st.get('three_flights') or {}
if tf.get('buildings_three_or_more_flights'):  # what the third flight does: one price with and without it, and the newest flight being the odd one
    S['three_flights'] = {"buildings": tf['buildings_three_or_more_flights'], "one_price_share": tf['conf2']['all_flights_share'],
                          "one_price_share_without_newest": tf['conf2']['without_newest_flight_share'],
                          "roof_changed_addresses": tf['addresses']['roof_changed'], "newest_differs_addresses": tf['addresses']['newest_differs']}
if st.get('v8_over_v7') and st['v8_over_v7'].get('n'):
    S['v8_over_v7'] = {"median": st['v8_over_v7']['median'], "buildings": st['v8_over_v7']['n'],
                       "by_municipality": {k: v['median'] for k, v in st['v8_over_v7']['by_municipality'].items() if v['n'] >= 50}}
fr = st.get('flat_roofs') or {}
if fr:  # flat and part-flat roofs are priced since the flat10 change: how many addresses, and priced before and after
    S['flat_roofs'] = {"part_flat": fr['addresses']['part flat'], "flat": fr['addresses']['flat'], "small_flat_part": fr['addresses']['small flat part'],
                       "priced_before": fr['priced_before']['addresses'], "priced_after": fr['priced_after']['addresses']}
ap_ = st.get('address_place') or {}
if ap_:  # addresses not priced because public address points cannot say which roof is theirs
    S['address_place'] = {k: ap_[k] for k in ('approximate_towns', 'priced_before', 'priced', 'dropped_point_approximate', 'dropped_shared_not_certain')}
json.dump(S, open(J + '/status.json', 'w'), indent=1)
shutil.rmtree(J + '/page/roofs', ignore_errors=True)
shutil.copytree(J + '/export', J + '/page/roofs', ignore=shutil.ignore_patterns('stats.json', 'streets'))
allst = {os.path.basename(f)[:-5]: json.load(open(f)) for f in glob.glob(J + '/export/streets/*.json')}
json.dump(allst, open(J + '/page/roofs/streets.json', 'w'), separators=(',', ':'))  # one file: the artifact page is published file by file
shutil.copy(J + '/status.json', J + '/page/status.json')
fl = []
for r, _, fs in os.walk(J + '/page'):
    for f in fs:
        p = os.path.join(r, f); fl.append({"as": os.path.relpath(p, J + '/page'), "path": p})
fl.sort(key=lambda x: x['as'])
json.dump(fl, open(J + '/out/publish_files.json', 'w'))
tot = sum(os.path.getsize(x['path']) for x in fl)
print(json.dumps([x['as'] for x in fl]))
print(len(fl), 'files', round(tot / 1e6, 1), 'MB;', st['houses'], 'addresses', st['streets'], 'streets; conf', cc, '; examples', ex[:3])
print('agreement', ag, '\nconf2', c2)
print('inputs', dirs, '; flights', meta.get('flights'), '; latest survey year', meta.get('latest_survey_year'), meta.get('houses_by_survey_year'), '; method version', meta.get('method_version'))
if tf.get('buildings_three_or_more_flights'): print('three flights', json.dumps({k: tf[k] for k in ('conf2', 'roof_changed', 'newest_differs')}))
if st.get('v8_over_v7'): print('v8 / v7', json.dumps(st['v8_over_v7']))
