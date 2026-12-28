# usage: fetch.py buildings|addresses|divisions   -> raw/<theme>.parquet  (I/O only; lon/lat WKB, bbox-overlap filter)
import sys, time, os
import pyarrow as pa, pyarrow.dataset as ds, pyarrow.fs as pafs, pyarrow.compute as pc, pyarrow.parquet as pq
from pyproj import Transformer
pa.set_cpu_count(2); pa.set_io_thread_count(24)
th=sys.argv[1]; t=time.time()
E0,E1,N0,N1=566000,663000,4791000,4879000
inv=Transformer.from_crs(2958,4326,always_xy=True).transform
import numpy as np
xs=np.r_[np.linspace(E0,E1,50),np.linspace(E0,E1,50),np.full(50,E0),np.full(50,E1)]
ys=np.r_[np.full(50,N0),np.full(50,N1),np.linspace(N0,N1,50),np.linspace(N0,N1,50)]
lo,la=inv(xs,ys); x0,x1,y0,y1=lo.min()-0.002,lo.max()+0.002,la.min()-0.002,la.max()+0.002
print("lonlat box",x0,x1,y0,y1,flush=True)
fs=pafs.S3FileSystem(anonymous=True,region="us-west-2")
R="overturemaps-us-west-2/release/2026-12-16.0/"
P={"buildings":"theme=buildings/type=building/","addresses":"theme=addresses/type=address/","divisions":"theme=divisions/type=division_area/"}[th]
C={"buildings":["id","geometry","bbox","subtype","class","height","num_floors","roof_shape","has_parts","sources"],
   "addresses":["id","street","number","unit","postcode","postal_city","address_levels","country","geometry","sources"],
   "divisions":["id","geometry","bbox","subtype","class","names","country","region","division_id","is_land","is_territorial"]}[th]
d=ds.dataset(R+P,filesystem=fs,format="parquet")
print("dataset",len(d.files),"files",round(time.time()-t,1),"s",flush=True)
B=lambda k:pc.field("bbox",k)
f=(B("xmin")<=x1)&(B("xmax")>=x0)&(B("ymin")<=y1)&(B("ymax")>=y0)
if th=="divisions": f=f&(pc.field("country")=="CA")
have=set(d.schema.names); C=[c for c in C if c in have]; print("cols",C,flush=True)
sc=d.scanner(columns=C,filter=f,batch_size=65536,use_threads=True,fragment_readahead=16)
w=None;n=0;out=f"raw/{th}.parquet"
for b in sc.to_batches():
    if b.num_rows==0: continue
    tb=pa.Table.from_batches([b])
    if "sources" in C:
        s=tb["sources"].combine_chunks()
        src=pc.list_element(pc.struct_field(s.cast(pa.list_(s.type.value_type)) if False else s,[0]) if False else s,0)
        tb=tb.drop(["sources"]).append_column("src",pc.struct_field(src,"dataset"))
    if w is None: w=pq.ParquetWriter(out+".tmp",tb.schema,compression="zstd")
    w.write_table(tb); n+=b.num_rows
    print(n,round(time.time()-t,1),"s",flush=True)
w.close(); os.rename(out+".tmp",out)
print("DONE",th,n,"rows",round(time.time()-t,1),"s",os.path.getsize(out)/1e6,"MB",flush=True)
