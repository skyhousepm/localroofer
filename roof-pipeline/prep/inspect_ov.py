import pyarrow.dataset as ds, pyarrow.fs as pafs, pyarrow.compute as pc, pyarrow.parquet as pq, time
t=time.time()
fs=pafs.S3FileSystem(anonymous=True,region="us-west-2")
R="overturemaps-us-west-2/release/2026-12-16.0/"
for th in ["theme=addresses/type=address/","theme=buildings/type=building/","theme=divisions/"]:
    infos=fs.get_file_info(pafs.FileSelector(R+th,recursive=True))
    fl=[i for i in infos if i.is_file]
    print(th,len(fl),"files",round(sum(i.size for i in fl)/1e9,1),"GB",round(time.time()-t,1),"s")
    for i in fl[:3]: print("  ",i.path,i.size)
    if "divisions" in th:
        import collections; print(collections.Counter(i.path.split("/")[4] for i in fl))
f=pq.ParquetFile(R+"theme=addresses/type=address/"+[i.base_name for i in fs.get_file_info(pafs.FileSelector(R+"theme=addresses/type=address/")) if i.is_file][0],filesystem=fs)
print(f.schema_arrow); print(f.metadata.num_row_groups,f.metadata.num_rows)
print(time.time()-t)
