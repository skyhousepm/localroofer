# tiles.parquet: one row per LiDAR file. Core = the five projects in data-trial/tiles.json; extra = other projects on the same bucket that overlap the extent (tiles_extra.json)
import json, re, time, collections, os
import pyarrow as pa, pyarrow.parquet as pq
t=time.time()
D="roof-pipeline/"
B="https://canelevation-lidar-point-clouds.s3.ca-central-1.amazonaws.com/"
rows=[];bad=collections.Counter()
def add(d,core):
    for p,ks in d.items():
        proj=p.strip("/").split("/")[-1]; provider=p.strip("/").split("/")[0]
        for k,s in ks:
            name=k.split("/")[-1]
            if not name.endswith(".copc.laz"): bad[(proj,"not copc")]+=1; continue
            m=re.search(r"_E(\d{4})_N(\d{5})_",name)
            if m: e,n=int(m.group(1)),int(m.group(2))
            else:
                m=re.search(r"_E(\d{3})_N(\d{4})_",name)                      # Hamilton_Niagara: whole km
                if m: e,n=int(m.group(1))*10,int(m.group(2))*10
                else:
                    m=re.match(r"1km17(\d{4})(\d{5})(\d{4})",name)             # Lake_Simcoe: 1km17 EEEE NNNNN YYYY
                    if m: e,n=int(m.group(1)),int(m.group(2))
                    else: bad[(proj,"name")]+=1; continue
            if not core and not (5660<=e<6630 and 47910<=n<48790): continue
            dm=re.search(r"_(\d{8})_",name); date=dm.group(1) if dm else (m.group(3) if m.re.pattern.startswith("1km") else None)
            rows.append(dict(project=proj,tile=f"E{e:04d}_N{n:05d}",e_km=e/10,n_km=n/10,url=B+k,size_bytes=s,flight_date=date,core=core,provider=provider))
add(json.load(open(D+"data-trial/tiles.json")),True)
if os.path.exists(D+"job1/prep/tiles_extra.json"): add(json.load(open(D+"job1/prep/tiles_extra.json")),False)
print("skipped",dict(bad))
tb=pa.Table.from_pylist(rows)
pq.write_table(tb,D+"job1/data/tiles.parquet.tmp",compression="zstd"); os.replace(D+"job1/data/tiles.parquet.tmp",D+"job1/data/tiles.parquet")
df=tb.to_pandas()
print(len(df),"rows",round(time.time()-t,1),"s")
print(df.groupby(["core","project"]).agg(n=("tile","count"),gb=("size_bytes",lambda s:round(s.sum()/1e9,1)),e0=("e_km","min"),e1=("e_km","max"),n0=("n_km","min"),n1=("n_km","max"),d0=("flight_date","min"),d1=("flight_date","max")))
print("unique tiles core",df[df.core].tile.nunique(),"all",df.tile.nunique(), "dup (project,tile)",df.duplicated(["project","tile"]).sum())
