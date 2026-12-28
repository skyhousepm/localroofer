# Builds JOB1/data/{buildings,addresses,tiles_todo}.parquet + stats.json from raw/*.parquet (single process, local only)
import time, os, json, re, collections, sys
import numpy as np, pandas as pd, shapely, pyarrow as pa, pyarrow.parquet as pq, pyarrow.compute as pc
from pyproj import Transformer
T={}; t0=time.time()
def lap(k):
    global t0; T[k]=round(time.time()-t0,1); print(f"[{k}] {T[k]} s",flush=True); t0=time.time()
J="roof-pipeline/"; OUT=J+"data/"; RAW=J+"prep/raw/"
E0,E1,N0,N1=566000,663000,4791000,4879000
LAM=float(os.environ.get("LAM","8"))
fwd=Transformer.from_crs(4326,2958,always_xy=True); inv=Transformer.from_crs(2958,4326,always_xy=True)
proj=lambda c: np.column_stack(fwd.transform(c[:,0],c[:,1]))
def tilekey(x,y):
    e=(np.floor(x/1000).astype(np.int64)*10); n=(np.floor(y/1000).astype(np.int64)*10)
    return pd.Series(e).map("E{:04d}".format).str.cat(pd.Series(n).map("N{:05d}".format),sep="_").to_numpy(), e, n
def largest_poly(g):
    """array of geoms -> largest Polygon part of each (None if no polygon)"""
    parts,idx=shapely.get_parts(g,return_index=True)
    # collections may nest: flatten once more
    tid=shapely.get_type_id(parts)
    if (tid>3).any():
        p2,i2=shapely.get_parts(parts,return_index=True); parts,idx=p2,idx[i2]; tid=shapely.get_type_id(parts)
    ok=tid==3; parts,idx=parts[ok],idx[ok]; ar=shapely.area(parts)
    out=np.full(len(g),None,dtype=object)
    o=np.lexsort((ar,idx)); last=np.r_[idx[o][1:]!=idx[o][:-1],True] if len(o) else np.array([],bool)
    out[idx[o][last]]=parts[o][last]; return out

# ---------------- divisions (municipality polygons) ----------------
dv=pq.read_table(RAW+"divisions.parquet",columns=["geometry","subtype","names"])
dd=dv.drop(["geometry"]).to_pandas(); dd["name"]=dd.names.map(lambda n:n["primary"])
dg=shapely.from_wkb(dv["geometry"].to_numpy(zero_copy_only=False))
m=dd.subtype.isin(["locality","county"]).to_numpy()
dd=dd[m].reset_index(drop=True); dg=shapely.transform(dg[m],proj); shapely.prepare(dg)
dtree=shapely.STRtree(dg)
BORO={"Scarborough","North York","Etobicoke","York","East York"}
SINGLE={"Toronto","Hamilton","Guelph","Kawartha Lakes"}       # single-tier: county polygon IS the municipality
def muni(x,y):
    """municipality + (Toronto) former borough for points, by point-in-polygon on Overture division areas"""
    pts=shapely.points(x,y); pi,di=dtree.query(pts,predicate="within")
    loc=np.full(len(x),None,dtype=object); cty=np.full(len(x),None,dtype=object)
    isl=(dd.subtype.to_numpy()[di]=="locality"); nm=dd.name.to_numpy()[di]
    loc[pi[isl]]=nm[isl]; cty[pi[~isl]]=nm[~isl]
    loc=pd.Series(loc); cty=pd.Series(cty)
    city=loc.where(~loc.isin(BORO),"Toronto").replace({"Arkell":"Puslinch","Eden Mills":"Guelph/Eramosa"}); city=city.where(~cty.isin(SINGLE),cty)
    boro=loc.where(loc.isin(BORO)); boro=boro.where(~((cty=="Toronto")&boro.isna()),"Old Toronto")
    return city.to_numpy(dtype=object),boro.to_numpy(dtype=object),cty.to_numpy(dtype=object)
lap("divisions")

# ---------------- buildings ----------------
bt=pq.read_table(RAW+"buildings.parquet")
g=shapely.from_wkb(bt["geometry"].to_numpy(zero_copy_only=False))
b=bt.drop(["geometry","bbox"]).to_pandas(); del bt
n_raw=len(b); tid=shapely.get_type_id(g); typec=collections.Counter(tid.tolist())
g=shapely.transform(g,proj)
bad=~shapely.is_valid(g); n_invalid=int(bad.sum())
if n_invalid: g[bad]=shapely.make_valid(g[bad])
tid=shapely.get_type_id(g); multi=tid!=3; n_multi=int((tid==6).sum())
if multi.any(): g[multi]=largest_poly(g[multi])
keep=~shapely.is_missing(g); c=shapely.centroid(g[keep]); x=np.full(len(g),np.nan); y=x.copy(); x[keep]=shapely.get_x(c); y[keep]=shapely.get_y(c)
inb=keep&(x>=E0)&(x<E1)&(y>=N0)&(y<N1)
b=b[inb].reset_index(drop=True); g=g[inb]; x=x[inb]; y=y[inb]
b=b.rename(columns={"id":"bid"}); b["x"]=x.round(2); b["y"]=y.round(2)
b["lon"],b["lat"]=[v.round(7) for v in inv.transform(x,y)]
b["tile"],te,tn=tilekey(x,y)
b["area_m2"]=shapely.area(g).round(1)
bd=shapely.bounds(g); b["edge"]=(bd[:,0]<te*100)|(bd[:,1]<tn*100)|(bd[:,2]>=te*100+1000)|(bd[:,3]>=tn*100+1000)
b["city"],b["borough"],b["county"]=muni(x,y)
print("buildings raw",n_raw,"types",typec,"invalid fixed",n_invalid,"multipolygons",n_multi,"in extent",len(b))
lap("buildings_geom")

# ---------------- addresses ----------------
at=pq.read_table(RAW+"addresses.parquet")
ag=shapely.from_wkb(at["geometry"].to_numpy(zero_copy_only=False))
a=at.drop(["geometry","address_levels","postal_city"]).to_pandas()
a["community_raw"]=pc.struct_field(pc.list_element(at["address_levels"],1),"value").to_pandas()
pcity=at["postal_city"].to_pandas(); a["community_raw"]=a.community_raw.fillna(pcity); del at
ax,ay=fwd.transform(shapely.get_x(ag),shapely.get_y(ag)); del ag
n_araw=len(a); inb=(ax>=E0)&(ax<E1)&(ay>=N0)&(ay<N1)&(a.country=="CA").to_numpy()
n_us=int(((a.country!="CA").to_numpy()&(ax>=E0)&(ax<E1)&(ay>=N0)&(ay<N1)).sum())
a=a[inb].reset_index(drop=True); ax=ax[inb]; ay=ay[inb]
# civic number: "396.0 B" -> "396B", "231.0 1/2" -> "231 1/2"
def normnum(s):
    m=re.fullmatch(r"(\d+)(?:\.0+)?\s*([A-Za-z]?)\s*(\d/\d)?",s.strip())
    if not m: return s.strip().upper()
    return m.group(1)+m.group(2).upper()+((" "+m.group(3)) if m.group(3) else "")
un=a.number.unique(); a["number_ov"]=a.number; a["number"]=a.number.map(dict(zip(un,map(normnum,un))))
# street display form
AB={"AVE":"Ave","AV":"Ave","ST":"St","DR":"Dr","RD":"Rd","CRES":"Cres","BLVD":"Blvd","CRT":"Crt","PL":"Pl","PLACE":"Pl","CIR":"Cir","SQ":"Sq","TERR":"Terr",
    "PKY":"Pkwy","GDNS":"Gdns","HWY":"Hwy","HTS":"Hts","CIRCT":"Circt","PTWAY":"Ptwy","SIDERD":"Sideroad","LANEWY":"Laneway","CRSSNG":"Crossing",
    "PRMNDE":"Promenade","PROM":"Prom","LANDNG":"Landing","PK":"Park","DRVWAY":"Driveway","PT":"Pt","CONC":"Conc","PSSGE":"Passage","PVT":"Pvt",
    "TLINE":"Townline","WLKWAY":"Walkway","HARBR":"Harbour","LKOUT":"Lookout","GTEWAY":"Gateway","CRNRS":"Corners","TRNABT":"Turnabout"}
KEEP={"EHS","WHS","II","III","IV","YMCA","NE","NW","SE","SW","N","S","E","W"}
FULL={"Road":"Rd","Drive":"Dr","Street":"St","Avenue":"Ave","Boulevard":"Blvd","Crescent":"Cres","Court":"Crt","Place":"Pl","Parkway":"Pkwy","Highway":"Hwy","Square":"Sq","Terrace":"Terr","Circle":"Cir","Gardens":"Gdns","Heights":"Hts"}
def disp(s):
    tk=s.split(); out=[]
    last=len(tk)-1
    if last>0 and tk[last].upper() in ("N","S","E","W","NE","NW","SE","SW"): last-=1
    for i,w in enumerate(tk):
        u=w.upper()
        if u in ("EHS","WHS"): out.append(u)
        elif w.isupper() and len(w)>1 and "." not in w and not any(ch.isdigit() for ch in w):
            out.append(AB.get(w) or (w if w in KEEP else w.capitalize()))
        elif i==last and i>0 and w in FULL: out.append(FULL[w])
        else: out.append(w[:1].upper()+w[1:] if i==0 else w)
    return " ".join(out)
us=a.street.unique(); dmap=dict(zip(us,map(disp,us))); a["street_disp"]=a.street.map(dmap)
a["community"]=a.community_raw.str.title().replace({"Niagara On The Lake":"Niagara-on-the-Lake"})
lap("addresses_parse")

# ---------------- systematic offset of address points (per municipality) ----------------
from numpy.lib.stride_tricks import sliding_window_view
area=b.area_m2.to_numpy(); tree=shapely.STRtree(g)
hm=(area>=40)&(area<=600); hx=x[hm]; hy=y[hm]; ctree=shapely.STRtree(shapely.points(hx,hy))
def inshare(px,py):
    pi,_=tree.query(shapely.points(px,py),predicate="within"); return len(np.unique(pi))/max(len(px),1)
def peaks(px,py,R=40,k=2):
    qi,bi=ctree.query(shapely.points(px,py),predicate="dwithin",distance=R*1.5)
    dx=px[qi]-hx[bi]; dy=py[qi]-hy[bi]
    H,xe,ye=np.histogram2d(dx,dy,bins=np.arange(-R-.5,R+1,1.0)); Hs=sliding_window_view(np.pad(H,1),(3,3)).sum(axis=(2,3)).astype(float); out=[]
    for _ in range(k):
        i,j=np.unravel_index(Hs.argmax(),Hs.shape); cx_,cy_=xe[i]+.5,ye[j]+.5; mm=np.hypot(dx-cx_,dy-cy_)<2.5
        out.append((float(dx[mm].mean()),float(dy[mm].mean()),float(Hs[i,j]/len(px)))); Hs[max(i-6,0):i+7,max(j-6,0):j+7]=0
    return out
uxy=np.unique(np.column_stack([ax,ay]).round(2),axis=0)
c0,_,_=muni(uxy[:,0],uxy[:,1]); c0=pd.Series(c0).fillna("?").to_numpy()
SHIFT={}; PLACEMENT={}; rng=np.random.default_rng(0)
for cname,cnt_ in pd.Series(c0).value_counts().items():
    if cnt_<1500 or cname=="?": continue
    idx=np.flatnonzero(c0==cname); idx=rng.choice(idx,min(len(idx),30000),replace=False); px,py=uxy[idx,0],uxy[idx,1]
    in0=inshare(px,py); pk=peaks(px,py); (sx,sy,p1),(_,_,p2)=pk; in1=inshare(px-sx,py-sy)
    PLACEMENT[cname]=dict(points=int(cnt_),in_building_raw=round(in0,3),peak=[round(sx,1),round(sy,1)],peak_share=round(p1,3),second_peak_share=round(p2,3),in_building_at_peak=round(in1,3))
    if np.hypot(sx,sy)>3 and p1>=3*p2 and in1>=in0+0.2:
        best=(in1,sx,sy)
        for ddx in np.arange(-1.5,1.6,0.5):
            for ddy in np.arange(-1.5,1.6,0.5):
                v=inshare(px-sx-ddx,py-sy-ddy)
                if v>best[0]: best=(v,sx+ddx,sy+ddy)
        SHIFT[cname]=dict(dx=round(-best[1],2),dy=round(-best[2],2),in_building_before=round(in0,3),in_building_after=round(best[0],3))
        PLACEMENT[cname]["corrected_by_m"]=[round(-best[1],2),round(-best[2],2)]; PLACEMENT[cname]["in_building_corrected"]=round(best[0],3)
print("SHIFT",SHIFT,flush=True)
a["x_ov"]=ax.round(2); a["y_ov"]=ay.round(2)
ac0,_,_=muni(ax,ay); a["shifted"]=False
for cname,sh in SHIFT.items():
    mm=(ac0==cname); ax=np.where(mm,ax+sh["dx"],ax); ay=np.where(mm,ay+sh["dy"],ay); a.loc[mm,"shifted"]=True
a["x"]=ax.round(2); a["y"]=ay.round(2); a["tile"],_,_=tilekey(ax,ay)
lap("shift_detect")

# ---------------- city (municipality) ----------------
ux,ui,uinv=np.unique(np.column_stack([a.x.to_numpy(),a.y.to_numpy()]),axis=0,return_index=True,return_inverse=True); uinv=uinv.ravel()
ucity,uboro,ucty=muni(ux[:,0],ux[:,1])
miss=np.flatnonzero(pd.isna(ucity))
if len(miss):   # slivers between division polygons: take the nearest locality/county within 1 km
    lm=(dd.subtype=="locality").to_numpy()|dd.name.isin(SINGLE).to_numpy(); li=np.flatnonzero(lm); ltree=shapely.STRtree(dg[li])
    qi,di=ltree.query_nearest(shapely.points(ux[miss,0],ux[miss,1]),max_distance=1000,all_matches=False)
    nm=dd.name.to_numpy()[li[di]]; ucity[miss[qi]]=np.where(np.isin(nm,list(BORO)),"Toronto",nm)
a["city_div"]=ucity[uinv]; a["borough"]=uboro[uinv]
COMM2MUNI={"North York":"Toronto","Scarborough":"Toronto","Etobicoke":"Toronto","York":"Toronto","East York":"Toronto","Woodbridge":"Vaughan","Maple":"Vaughan","Concord":"Vaughan","Kleinburg":"Vaughan",
 "Unionville":"Markham","Stouffville":"Whitchurch-Stouffville","Georgetown":"Halton Hills","Acton":"Halton Hills","Bolton":"Caledon","Caledon East":"Caledon","Caledon Village":"Caledon",
 "Dundas":"Hamilton","Waterdown":"Hamilton","King City":"King","Nobleton":"King","Schomberg":"King","Tottenham":"New Tecumseth","Beeton":"New Tecumseth","Rockwood":"Guelph/Eramosa"}
fb=a.community.map(lambda c: COMM2MUNI.get(c,c))
a["city_src"]=np.where(a.city_div.notna(),"division","address"); a["city"]=a.city_div.fillna(fb)
share_div=float(a.city_div.notna().mean()); share_city=float(a.city.notna().mean())
agree=float((a.city_div==fb)[a.city_div.notna()].mean())
k=lambda s: s.str.lower().str.replace(r"[^a-z0-9]","",regex=True)
a["key"]=k(a.street_disp)+"|"+k(a.city.fillna(""))
lap("city")

# ---------------- duplicates ----------------
a["_u"]=a.unit.fillna("")
dup=a.duplicated(["number","street","_u","community_raw"],keep="first"); n_dup=int(dup.sum())
keepm=~dup.to_numpy(); a=a[keepm].reset_index(drop=True)
lap("dedupe")

# ---------------- address -> building ----------------
from match import match
ux,uinv=np.unique(np.column_stack([a.x.to_numpy(),a.y.to_numpy()]),axis=0,return_inverse=True); uinv=uinv.ravel()
minor=(b["class"].isin(["garage","garages","shed","outbuilding","roof","carport","shelter","hut","greenhouse"])|(b.subtype=="outbuilding")|(b.area_m2<25)).to_numpy()
ub,ud,uhow=match(ux,g,area,minor,R=15.0,RX=30.0,LAM=LAM)
HOW=np.array([None,"in","near","moved","far","ray"],dtype=object)
ab=ub[uinv]; a["bid"]=np.where(ab>=0,b.bid.to_numpy()[np.maximum(ab,0)],None); a["bid_dist"]=ud[uinv].round(2); a["bid_how"]=HOW[uhow[uinv]]
a["_bi"]=ab
lap("match")

# ---------------- per-building address summary ----------------
m=a[a._bi>=0].copy(); m["_n"]=pd.to_numeric(m.number.str.extract(r"^(\d+)")[0],errors="coerce").fillna(10**9)
m["_hasu"]=(m._u!="")
civ=m.sort_values(["_bi","bid_dist","_hasu","_n","street"]).drop_duplicates(["_bi","number","street"])
gb=civ.groupby("_bi",sort=True)
n_addr=gb.size(); prim=civ.drop_duplicates("_bi").set_index("_bi")
civ["_s"]=civ.number+"|"+civ.street_disp
civ["_r"]=civ.groupby("_bi").cumcount()
alla=civ[civ._r<60].groupby("_bi")._s.agg(list)
n_pts=m.groupby("_bi").size(); n_streets=gb.street.nunique()
b["n_addr"]=n_addr.reindex(b.index).fillna(0).astype("int32").to_numpy()
b["n_addr_pts"]=n_pts.reindex(b.index).fillna(0).astype("int32").to_numpy()
b["n_streets"]=n_streets.reindex(b.index).fillna(0).astype("int16").to_numpy()
for col in ["number","street","street_disp","postcode","community","key"]:
    b[col]=prim[col].reindex(b.index).to_numpy()
b["addr_city"]=prim["city"].reindex(b.index).to_numpy()
b["addr_dist"]=prim["bid_dist"].reindex(b.index).to_numpy(); b["addr_how"]=prim["bid_how"].reindex(b.index).to_numpy()
civ["_par"]=(civ._n%2); pm_=civ[civ._n<10**9].groupby(["_bi","street"])._par.nunique(); mixed=pm_[pm_>1].index.get_level_values(0).unique()
b["addr_mixed_parity"]=b.index.isin(mixed)
b["city"]=b.city.fillna(b.addr_city)
b["addr_all"]=alla.reindex(b.index).to_numpy()
b["wkb"]=shapely.to_wkb(g)
lap("building_summary")

# ---------------- write ----------------
def atomic(tb,name,rg):
    pq.write_table(tb,OUT+name+".tmp",compression="zstd",row_group_size=rg,write_statistics=True); os.replace(OUT+name+".tmp",OUT+name)
b=b.sort_values(["tile","y","x"],kind="stable").reset_index(drop=True)
bcols=["bid","wkb","x","y","lon","lat","tile","area_m2","class","subtype","height","num_floors","roof_shape","src","edge","city","borough","county",
       "n_addr","n_addr_pts","n_streets","number","street","street_disp","postcode","community","addr_city","key","addr_dist","addr_how","addr_mixed_parity","addr_all"]
bt=pa.Table.from_pandas(b[bcols],preserve_index=False)
bt=bt.set_column(bt.schema.get_field_index("addr_all"),"addr_all",pa.array([None if v is None or (isinstance(v,float)) else list(v) for v in b.addr_all],type=pa.list_(pa.string())))
atomic(bt,"buildings.parquet",4096)
a=a.sort_values(["tile","street","_n" if "_n" in a else "number","number","_u"],kind="stable").reset_index(drop=True)
acols=["number","street","street_disp","unit","postcode","city","community","borough","city_src","x","y","tile","bid","bid_dist","bid_how","key","number_ov","x_ov","y_ov","shifted","id"]
atomic(pa.Table.from_pandas(a[acols].rename(columns={"id":"aid"}),preserve_index=False),"addresses.parquet",16384)
lap("write")

# ---------------- tiles_todo + stats ----------------
tl=pq.read_table(OUT+"tiles.parquet").to_pandas()
tp=tl[tl.core].sort_values("flight_date").groupby("tile").project.agg(list)
tx=tl[~tl.core].sort_values("flight_date").groupby("tile").project.agg(list)
ad=b[b.n_addr>0]
tt=ad.groupby("tile").agg(n_buildings_with_address=("bid","size"),n_houses=("area_m2",lambda s:int(((s>=40)&(s<=600)).sum())),city=("city",lambda s:s.mode().iat[0] if s.notna().any() else None),
                         tor=("city",lambda s:float((s=="Toronto").mean()))).reset_index()
tt["n_buildings"]=b.groupby("tile").size().reindex(tt.tile).to_numpy()
tt["projects"]=tp.reindex(tt.tile).to_numpy(); tt["projects_extra"]=tx.reindex(tt.tile).to_numpy(); tt["projects_extra"]=tt.projects_extra.map(lambda v: v if isinstance(v,list) else [])
has=tt.projects.notna(); hasx=tt.projects_extra.map(len)>0
nolidar=tt[~has&~hasx]; NOLIDAR=nolidar.groupby("city").agg(tiles=("tile","size"),addr_bldgs=("n_buildings_with_address","sum")).sort_values("addr_bldgs",ascending=False).to_dict("index")
nocore=tt[~has]; NOCORE=nocore.groupby("city").agg(tiles=("tile","size"),addr_bldgs=("n_buildings_with_address","sum")).sort_values("addr_bldgs",ascending=False).to_dict("index")
SMALL=int((has&(tt.n_buildings_with_address<20)).sum()); SMALLB=int(tt[has&(tt.n_buildings_with_address<20)].n_buildings_with_address.sum())
cx,cy=fwd.transform(-79.3839,43.6529)   # Toronto City Hall
def finish(d):
    d=d.copy(); d["projects"]=d.projects.map(lambda v: v if isinstance(v,list) else []); d["n_projects"]=d.projects.map(len); d["n_projects_extra"]=d.projects_extra.map(len)
    d["e_km"]=d.tile.str[1:5].astype(int)/10; d["n_km"]=d.tile.str[7:12].astype(int)/10
    d["dist_km"]=np.hypot(d.e_km*1000+500-cx,d.n_km*1000+500-cy)/1000; d["toronto"]=d.tor>=0.5
    d=pd.concat([d[d.toronto].sort_values("dist_km"),d[~d.toronto].sort_values("n_buildings_with_address",ascending=False)]).reset_index(drop=True); d["order"]=np.arange(len(d)); return d
tcols=["order","tile","projects","n_projects","projects_extra","n_projects_extra","n_buildings_with_address","n_houses","n_buildings","city","toronto","dist_km","e_km","n_km"]
txo=finish(tt[~has&hasx&(tt.n_buildings_with_address>=20)]); tt=finish(tt[has&(tt.n_buildings_with_address>=20)])
ty=dict(projects=pa.list_(pa.string()),projects_extra=pa.list_(pa.string()))
def towrite(d): 
    t_=pa.Table.from_pandas(d[tcols],preserve_index=False)
    for c_,ty_ in ty.items(): t_=t_.set_column(t_.schema.get_field_index(c_),c_,pa.array(d[c_].tolist(),type=ty_))
    return t_
atomic(towrite(tt),"tiles_todo.parquet",100000); atomic(towrite(txo),"tiles_todo_extra.parquet",100000)
exx=pd.concat([tt,txo]).explode("projects_extra").dropna(subset=["projects_extra"])
EXTRA=dict(by_project=exx.groupby("projects_extra").agg(tiles=("tile","size"),addr_bldgs=("n_buildings_with_address","sum")).to_dict("index"),
           todo_extra_tiles=len(txo),todo_extra_addr_bldgs=int(txo.n_buildings_with_address.sum()),todo_extra_by_city=txo.groupby("city").agg(tiles=("tile","size"),addr_bldgs=("n_buildings_with_address","sum")).sort_values("addr_bldgs",ascending=False).to_dict("index"),
           todo_with_2023=int(tt.projects_extra.map(lambda v:"GTA_2023" in v).sum()),todo_single_core_with_extra=int(((tt.n_projects==1)&(tt.n_projects_extra>0)).sum()),todo_single_core=int((tt.n_projects==1).sum()),
           tiles_by_project=tl.groupby(["core","project"]).agg(files=("tile","size"),gb=("size_bytes",lambda s_:round(s_.sum()/1e9,1)),first=("flight_date","min"),last=("flight_date","max")).reset_index().to_dict("records"))

house=(b.area_m2>=40)&(b.area_m2<=600)
CIV=a.drop_duplicates(["number","street","community"]).assign(how=lambda d:d.bid_how.fillna("none"))
det=house&(b["class"]=="detached"); semi=house&(b["class"]=="semidetached_house")
PMM={}
ch=pd.crosstab(CIV.city,CIV.how,normalize="index").reindex(columns=["in","near","moved","far","none"],fill_value=0)
for c_,n_ in CIV.city.value_counts().items():
    bc=(b.city==c_); dc=det&bc
    PMM[c_]=dict(civic=int(n_),**{h:round(float(ch.loc[c_,h]),3) for h in ch.columns},house_footprints=int((house&bc).sum()),
                 detached=int(dc.sum()),det_1=round(float((b.n_addr[dc]==1).mean()),3) if dc.sum() else None,det_0=round(float((b.n_addr[dc]==0).mean()),3) if dc.sum() else None,
                 det_2p=round(float((b.n_addr[dc]>=2).mean()),3) if dc.sum() else None,mixed_parity=int((b.addr_mixed_parity&bc).sum()))
PMM["(all)"]=dict(civic=len(CIV),detached=int(det.sum()),det_1=round(float((b.n_addr[det]==1).mean()),3),det_0=round(float((b.n_addr[det]==0).mean()),3),det_2p=round(float((b.n_addr[det]>=2).mean()),3),
                  semi_1=int((b.n_addr[semi]==1).sum()),semi_2=int((b.n_addr[semi]==2).sum()),semi_3p=int((b.n_addr[semi]>=3).sum()),semi_0=int((b.n_addr[semi]==0).sum()))
cls=np.select([b.n_addr==1,b.n_addr>=2],["one","multi"],"none")
pm=pd.crosstab(b.city.fillna("(unknown)")[house],cls[house]).reindex(columns=["one","multi","none"],fill_value=0)
pm["all_bldgs"]=b.city.fillna("(unknown)").value_counts().reindex(pm.index)
pm=pm.sort_values("one",ascending=False)
ex=tt.explode("projects"); 
S=dict(timings=T, n_buildings_raw=n_raw, n_buildings=len(b), geom_types_raw={str(k):v for k,v in typec.items()}, n_invalid_fixed=n_invalid, n_multipolygon=n_multi,
  n_addresses_raw=n_araw, n_us_dropped=n_us, n_dup_dropped=n_dup, n_addresses=len(a), n_points=int(len(ux)), n_civic=int(len(a.drop_duplicates(["number","street","community"]))),
  addr_how=a.bid_how.fillna("none").value_counts(normalize=True).round(4).to_dict(), civ_how=CIV.how.value_counts(normalize=True).round(4).to_dict(),
  shift=SHIFT, placement=PLACEMENT, per_muni_match=PMM, LAM=LAM, mixed_parity=int(b.addr_mixed_parity.sum()),
  city_share=share_city, city_from_division=share_div, division_vs_address_agree=agree,
  b_src=b.src.value_counts().to_dict(), b_n_addr={"0":int((b.n_addr==0).sum()),"1":int((b.n_addr==1).sum()),"2":int((b.n_addr==2).sum()),"3-8":int(((b.n_addr>=3)&(b.n_addr<=8)).sum()),"9+":int((b.n_addr>=9).sum())},
  house_n_addr={"0":int((house&(b.n_addr==0)).sum()),"1":int((house&(b.n_addr==1)).sum()),"2":int((house&(b.n_addr==2)).sum()),"3+":int((house&(b.n_addr>=3)).sum())},
  b_edge=int(b.edge.sum()), b_city_null=int(b.city.isna().sum()),
  per_muni={c:dict(one=int(r.one),multi=int(r.multi),none=int(r.none),all_bldgs=int(r.all_bldgs)) for c,r in pm.iterrows()},
  nolidar_by_city=NOLIDAR, nocore_by_city=NOCORE, extra=EXTRA, tiles_no_core=int(len(nocore)), addr_bldgs_no_core=int(nocore.n_buildings_with_address.sum()), tiles_lidar_under20=SMALL, addr_bldgs_in_under20=SMALLB, todo_by_city=tt.groupby("city").agg(tiles=("tile","size"),addr_bldgs=("n_buildings_with_address","sum"),houses=("n_houses","sum")).sort_values("addr_bldgs",ascending=False).to_dict("index"),
  n_tiles=int(len(tl)), n_tiles_unique=int(tl.tile.nunique()), b_class=b["class"].fillna("(none)").value_counts().head(12).to_dict(), b_height_share=float(b.height.notna().mean()), b_floors_share=float(b.num_floors.notna().mean()),
  n_streets=int(a.key.nunique()), n_civic_matched=int(len(CIV[CIV.how!="none"])), units_share=float(a.unit.notna().mean()),
  tiles_with_addr_bldg=int(len(has)), tiles_no_lidar=len(nolidar), addr_bldgs_no_lidar=int(nolidar.n_buildings_with_address.sum()),
  tiles_todo=len(tt), tiles_todo_toronto=int(tt.toronto.sum()), todo_addr_bldgs=int(tt.n_buildings_with_address.sum()), todo_houses=int(tt.n_houses.sum()),
  todo_by_project=ex.groupby("projects").agg(tiles=("tile","size"),addr_bldgs=("n_buildings_with_address","sum")).to_dict("index"),
  todo_by_nproj=tt.groupby("n_projects").agg(tiles=("tile","size"),addr_bldgs=("n_buildings_with_address","sum"),houses=("n_houses","sum")).to_dict("index"),
  todo_combo={"+".join(k):int(v) for k,v in tt.projects.map(tuple).value_counts().items()},
  sizes={f:os.path.getsize(OUT+f) for f in ["tiles.parquet","buildings.parquet","addresses.parquet","tiles_todo.parquet","tiles_todo_extra.parquet"]})
lap("todo_stats"); S["timings"]=T
json.dump(S,open(J+"prep/stats.json","w"),indent=1,default=lambda o: int(o) if isinstance(o,(np.integer,)) else float(o))
print(json.dumps({k:v for k,v in S.items() if k not in("per_muni","per_muni_match","placement","todo_by_project","todo_combo")},default=str))
print(pd.DataFrame(PMM).T.head(32).to_string())
print(pm.head(45).to_string())
