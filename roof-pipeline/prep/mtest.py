import pyarrow.parquet as pq, pandas as pd, numpy as np, shapely, time, sys
from match import match
pd.set_option("display.width",280)
D="../data/"
a=pq.read_table(D+"addresses.parquet",columns=["number","street","community","city","x","y"]).to_pandas()
bt=pq.read_table(D+"buildings.parquet",columns=["wkb","area_m2","class","subtype","city"])
b=bt.drop(["wkb"]).to_pandas(); g=shapely.from_wkb(bt["wkb"].to_numpy(zero_copy_only=False))
minor=(b["class"].isin(["garage","garages","shed","outbuilding","roof","carport","shelter","hut","greenhouse"])|(b.subtype=="outbuilding")|(b.area_m2<25)).to_numpy()
ux,ui,uinv=np.unique(np.column_stack([a.x.to_numpy(),a.y.to_numpy()]),axis=0,return_index=True,return_inverse=True); uinv=uinv.ravel()
st=pd.factorize(a.street+"|"+a.community)[0][ui]; nm=pd.to_numeric(a.number.str.extract(r"^(\d+)")[0],errors="coerce").fillna(0).astype(np.int64).to_numpy()[ui]
civ=a.assign(p=uinv).drop_duplicates(["number","street","community"]); civ["num"]=pd.to_numeric(civ.number.str.extract(r"^(\d+)")[0],errors="coerce").fillna(0).astype(int)
house=((b.area_m2>=40)&(b.area_m2<=600)).to_numpy(); det=house&(b["class"]=="detached").to_numpy(); semi=house&(b["class"]=="semidetached_house").to_numpy()
def metrics(ub,label):
    cb=ub[civ.p.to_numpy()]; m=civ[cb>=0].assign(b=cb[cb>=0])
    n=np.bincount(m.b.to_numpy(),minlength=len(b))
    par=m.groupby(["b","street"]).num.agg(lambda s:(s%2).nunique()); mixed=par[par>1].index.get_level_values(0).nunique()
    r=dict(label=label,civ_matched=round((cb>=0).mean(),4),houses_1=int((house&(n==1)).sum()),houses_2p=int((house&(n>=2)).sum()),houses_0=int((house&(n==0)).sum()),
           det_1=round((n[det]==1).mean(),4),det_0=round((n[det]==0).mean(),4),det_2p=round((n[det]>=2).mean(),4),semi_1=int((n[semi]==1).sum()),semi_2=int((n[semi]==2).sum()),semi_3p=int((n[semi]>=3).sum()),mixed_parity=int(mixed))
    for c in ["Toronto","Mississauga","Brampton","Oakville","Burlington","Vaughan","Caledon"]:
        dc=det&(b.city==c).to_numpy(); r[c[:4]+"_det1"]=round((n[dc]==1).mean(),4); r[c[:4]+"_det2p"]=round((n[dc]>=2).mean(),4)
    return r
res=[]
for label,kw in [("nearest only",dict(moves=False,extend=False)),("nearest+moves L8+ext (current)",dict()),("ray only",dict(moves=False,extend=False,street=st,num=nm)),("ray+moves L8+ext",dict(street=st,num=nm)),("ray+moves L4+ext",dict(street=st,num=nm,LAM=4)),("ray15+moves L8+ext",dict(street=st,num=nm,RAY=15))]:
    t=time.time(); ub,ud,how=match(ux,g,b.area_m2.to_numpy(),minor,log=print,**kw); r=metrics(ub,label); r["s"]=round(time.time()-t,1); r["how"]=np.bincount(how,minlength=6).tolist(); res.append(r); print(r,flush=True)
print(pd.DataFrame(res).T.to_string())
