import pyarrow.parquet as pq, pandas as pd, numpy as np, shapely, time
from numpy.lib.stride_tricks import sliding_window_view
D="../data/"
a=pq.read_table(D+"addresses.parquet",columns=["city","borough","x","y","tile"]).to_pandas().drop_duplicates(["x","y"])
bt=pq.read_table(D+"buildings.parquet",columns=["wkb","x","y","area_m2"]); b=bt.drop(["wkb"]).to_pandas()
g=shapely.from_wkb(bt["wkb"].to_numpy(zero_copy_only=False)); gtree=shapely.STRtree(g)
hb=b[(b.area_m2>=40)&(b.area_m2<=600)]; ctree=shapely.STRtree(shapely.points(hb.x.to_numpy(),hb.y.to_numpy()))
def inshare(x,y):
    pi,_=gtree.query(shapely.points(x,y),predicate="within"); return len(np.unique(pi))/len(x)
def peaks(s,R=40,k=4):
    P=shapely.points(s.x.to_numpy(),s.y.to_numpy()); qi,bi=ctree.query(P,predicate="dwithin",distance=R*1.5)
    dx=s.x.to_numpy()[qi]-hb.x.to_numpy()[bi]; dy=s.y.to_numpy()[qi]-hb.y.to_numpy()[bi]
    H,xe,ye=np.histogram2d(dx,dy,bins=np.arange(-R-.5,R+1,1.0)); Hs=sliding_window_view(np.pad(H,1),(3,3)).sum(axis=(2,3)).astype(float)
    out=[]
    for _ in range(k):
        i,j=np.unravel_index(Hs.argmax(),Hs.shape); px,py=xe[i]+.5,ye[j]+.5; m=np.hypot(dx-px,dy-py)<2.5
        out.append((round(dx[m].mean(),1),round(dy[m].mean(),1),round(Hs[i,j]/len(s),3)))
        Hs[max(i-6,0):i+7,max(j-6,0):j+7]=0
    return out
for c in ["Toronto","Mississauga","Oakville","Milton","Caledon","Halton Hills","Orangeville","Ajax","Pickering","Whitby","Burlington","Brampton","Hamilton","New Tecumseth","Mono","Erin","Guelph/Eramosa","Puslinch","Uxbridge","King","Whitchurch-Stouffville"]:
    s=a[a.city==c]; s=s.sample(min(len(s),30000),random_state=0); pk=peaks(s); x=s.x.to_numpy(); y=s.y.to_numpy()
    print(c,len(s),"in@0",round(inshare(x,y),3),[(p,round(inshare(x-p[0],y-p[1]),3)) for p in pk],flush=True)
