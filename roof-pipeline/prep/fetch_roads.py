# usage: python3 fetch_roads.py   -> raw/segments.parquet
# Overture road segments (theme=transportation, type=segment, subtype=road) for the same lon/lat box as fetch.py.
# Used by match_v2.py: every address point is put in the frame of its own street (which way the street runs, which side the lot is on).
import time, os
import numpy as np
import pyarrow as pa, pyarrow.dataset as ds, pyarrow.fs as pafs, pyarrow.compute as pc, pyarrow.parquet as pq
from pyproj import Transformer
pa.set_cpu_count(2); pa.set_io_thread_count(16)
t = time.time()
HERE = os.path.dirname(os.path.abspath(__file__))
E0, E1, N0, N1 = 566000, 663000, 4791000, 4879000
inv = Transformer.from_crs(2958, 4326, always_xy=True).transform
xs = np.r_[np.linspace(E0, E1, 50), np.linspace(E0, E1, 50), np.full(50, E0), np.full(50, E1)]
ys = np.r_[np.full(50, N0), np.full(50, N1), np.linspace(N0, N1, 50), np.linspace(N0, N1, 50)]
lo, la = inv(xs, ys); x0, x1, y0, y1 = lo.min() - 0.002, lo.max() + 0.002, la.min() - 0.002, la.max() + 0.002
fs = pafs.S3FileSystem(anonymous=True, region="us-west-2")
R = "overturemaps-us-west-2/release/2026-12-16.0/theme=transportation/type=segment/"
d = ds.dataset(R, filesystem=fs, format="parquet")
print("dataset", len(d.files), "files", round(time.time() - t, 1), "s", flush=True)
B = lambda k: pc.field("bbox", k)
f = (B("xmin") <= x1) & (B("xmax") >= x0) & (B("ymin") <= y1) & (B("ymax") >= y0) & (pc.field("subtype") == "road")
sc = d.scanner(columns=["id", "geometry", "class", "names"], filter=f, batch_size=65536, use_threads=True, fragment_readahead=8)
w = None; n = 0; out = os.path.join(HERE, "raw", "segments.parquet")
for b in sc.to_batches():
    if b.num_rows == 0:
        continue
    tb = pa.Table.from_batches([b])
    tb = tb.append_column("name", pc.struct_field(tb["names"], "primary")).drop(["names"])
    if w is None:
        w = pq.ParquetWriter(out + ".tmp", tb.schema, compression="zstd")
    w.write_table(tb); n += b.num_rows
    print(n, round(time.time() - t, 1), "s", flush=True)
w.close(); os.rename(out + ".tmp", out)
print("DONE segments", n, "rows", round(time.time() - t, 1), "s", os.path.getsize(out) / 1e6, "MB", flush=True)
