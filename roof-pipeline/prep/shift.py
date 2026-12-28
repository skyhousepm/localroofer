import pyarrow.parquet as pq, pandas as pd, numpy as np, shapely, time
pd.set_option("display.width",250)
D="../data/"
a=pq.read_table(D+"addresses.parquet",columns=["city","borough","x","y","tile"]).to_pandas().drop_duplicates(["x","y"])
b=pq.read_table(D+"buildings.parquet",columns=["x","y","area_m2","city"]).to_pandas()
b=b[(b.area_m2>=40)&(b.area_m2<=600)]
tree=shapely.STRtree(shapely.points(b.x.to_numpy(),b.y.to_numpy()))
def peak(s,R=30):
    P=shapely.points(s.x.to_numpy(),s.y.to_numpy())
    qi,bi=tree.query(P,predicate="dwithin",distance=R*1.5)
    dx=s.x.to_numpy()[qi]-b.x.to_numpy()[bi]; dy=s.y.to_numpy()[qi]-b.y.to_numpy()[bi]
    H,xe,ye=np.histogram2d(dx,dy,bins=np.arange(-R-.5,R+1,1.0))
    # smooth 3x3
    from numpy.lib.stride_tricks import sliding_window_view
    Hs=sliding_window_view(np.pad(H,1),(3,3)).sum(axis=(2,3))
    i,j=np.unravel_index(Hs.argmax(),Hs.shape)
    # refine: mean of vectors within 3 m of the peak
    px,py=xe[i]+.5,ye[j]+.5; m=np.hypot(dx-px,dy-py)<3
    return round(dx[m].mean(),1),round(dy[m].mean(),1),round(Hs[i,j]/len(s),2),round(Hs[R,R]/len(s),2),len(s)
for c in ["Toronto","Mississauga","Brampton","Markham","Vaughan","Oakville","Burlington","Richmond Hill","Ajax","Pickering","Milton","Caledon","Halton Hills","Hamilton","Aurora","Newmarket","Orangeville","Whitby","Whitchurch-Stouffville","King"]:
    s=a[a.city==c]; s=s.sample(min(len(s),40000),random_state=0); print(c,"shift(dx,dy), peak share, share at 0:",peak(s),flush=True)
for bo in a.borough.dropna().unique():
    s=a[a.borough==bo]; s=s.sample(min(len(s),30000),random_state=0); print(bo,peak(s))
