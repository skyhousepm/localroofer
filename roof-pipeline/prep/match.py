import numpy as np, pandas as pd, shapely
def tangents(ux, street, num, maxgap=80.0):
    """unit vector along the street at each address point, from the previous/next civic number of the same street and parity
    (fallback: any parity); NaN where there is no neighbour within maxgap metres."""
    n=len(ux); t=np.full((n,2),np.nan)
    for keys in (["street","par","num"],["street","num"]):
        d=pd.DataFrame(dict(i=np.arange(n),street=street,num=num,par=num%2,x=ux[:,0],y=ux[:,1])); d=d[d.num>0].sort_values(keys)
        grp=["street","par"] if "par" in keys else ["street"]
        same_p=(d[grp]==d[grp].shift(1)).all(axis=1).to_numpy(); same_n=(d[grp]==d[grp].shift(-1)).all(axis=1).to_numpy()
        x=d.x.to_numpy(); y=d.y.to_numpy()
        px=np.r_[np.nan,x[:-1]]; py=np.r_[np.nan,y[:-1]]; nx=np.r_[x[1:],np.nan]; ny=np.r_[y[1:],np.nan]
        okp=same_p&(np.hypot(x-px,y-py)<maxgap)&(np.hypot(x-px,y-py)>1); okn=same_n&(np.hypot(nx-x,ny-y)<maxgap)&(np.hypot(nx-x,ny-y)>1)
        ax=np.where(okp,px,x); ay=np.where(okp,py,y); bx=np.where(okn,nx,x); by=np.where(okn,ny,y)
        vx=bx-ax; vy=by-ay; L=np.hypot(vx,vy); ok=(L>1)
        idx=d.i.to_numpy(); need=ok&np.isnan(t[idx,0])
        t[idx[need],0]=vx[need]/L[need]; t[idx[need],1]=vy[need]/L[need]
    return t
def match(ux, g, area, minor, R=15.0, RX=30.0, LAM=8.0, rounds=6, extend=True, moves=True, street=None, num=None, RAY=25.0, log=print):
    """ux: (n,2) unique address point coords; g: building polygons
    -> (ub building index or -1, ud distance to it, how: 0 none, 1 in, 2 near, 3 moved, 4 far, 5 ray)"""
    pts=shapely.points(ux[:,0],ux[:,1]); n=len(pts)
    tree=shapely.STRtree(g)
    ub=np.full(n,-1,dtype=np.int64); ud=np.full(n,np.nan); how=np.zeros(n,dtype=np.int8)
    pi,bi=tree.query(pts,predicate="within")
    o=np.lexsort((-area[bi],pi)); pi,bi=pi[o],bi[o]; first=np.r_[True,pi[1:]!=pi[:-1]] if len(pi) else np.array([],bool)
    ub[pi[first]]=bi[first]; ud[pi[first]]=0.0; how[pi[first]]=1
    rem=np.flatnonzero(ub<0)
    if street is not None:
        # points outside any footprint: look straight across the street line (perpendicular to the run of house numbers), both ways,
        # and take the first main building met; this finds the house directly behind a lot-frontage point even when a neighbour's corner is nearer
        t=tangents(ux,street,num)[rem]; ok=~np.isnan(t[:,0]); r=rem[ok]; nx=-t[ok,1]; ny=t[ok,0]
        ln=shapely.linestrings(np.stack([np.column_stack([ux[r,0]-RAY*nx,ux[r,1]-RAY*ny]),np.column_stack([ux[r,0]+RAY*nx,ux[r,1]+RAY*ny])],axis=1))
        qi,cb=tree.query(ln,predicate="intersects"); keep=~minor[cb]; qi,cb=qi[keep],cb[keep]
        d=shapely.distance(pts[r[qi]],shapely.intersection(ln[qi],g[cb]))
        c=pd.DataFrame(dict(p=r[qi],b=cb,d=d)).sort_values(["p","d"]).drop_duplicates("p")
        ub[c.p.to_numpy()]=c.b.to_numpy(); ud[c.p.to_numpy()]=shapely.distance(pts[c.p.to_numpy()],g[c.b.to_numpy()]); how[c.p.to_numpy()]=5
        log(f"  ray: {len(c)} of {len(rem)} outside points matched to the building straight behind/in front (street direction known for {int(ok.sum())})")
        rem=np.flatnonzero(ub<0)
    qi,cb=tree.query(pts[how!=1],predicate="dwithin",distance=RX)
    cp=np.flatnonzero(how!=1)[qi]; cd=shapely.distance(pts[cp],g[cb])
    c=pd.DataFrame(dict(p=cp,b=cb,d=cd,minor=minor[cb]))
    # no ray match: nearest main building within R, else nearest of any kind within R
    c1=c[(c.d<=R)&(ub[c.p.to_numpy()]<0)].sort_values(["p","minor","d"]).drop_duplicates("p")
    ub[c1.p.to_numpy()]=c1.b.to_numpy(); ud[c1.p.to_numpy()]=c1.d.to_numpy(); how[c1.p.to_numpy()]=2
    cm=c[~c.minor]
    if moves:
        for r_ in range(rounds):
            cnt=np.bincount(ub[ub>=0],minlength=len(g))
            cur=ub[cm.p.to_numpy()]; curd=ud[cm.p.to_numpy()]
            ok=(cur>=0)&(how[cm.p.to_numpy()]>=2)&(cur!=cm.b.to_numpy())&(cnt[np.maximum(cur,0)]>=2)&(cnt[cm.b.to_numpy()]==0)&(cm.d.to_numpy()<=curd+LAM)
            m=cm[ok].assign(src=cur[ok],gain=(cm.d.to_numpy()-curd)[ok])
            if not len(m): break
            m=m.sort_values("gain").drop_duplicates("b").drop_duplicates("p").drop_duplicates("src")
            ub[m.p.to_numpy()]=m.b.to_numpy(); ud[m.p.to_numpy()]=m.d.to_numpy(); how[m.p.to_numpy()]=3
            log(f"  move round {r_}: {len(m)} points moved to address-less neighbours")
    if extend:
        for r_ in range(3):
            cnt=np.bincount(ub[ub>=0],minlength=len(g))
            ok=(ub[cm.p.to_numpy()]<0)&(cnt[cm.b.to_numpy()]==0)
            m=cm[ok].sort_values("d"); bp=m.drop_duplicates("p"); bb=m.drop_duplicates("b")
            mu=bp.merge(bb,on=["p","b","d"])
            if not len(mu): break
            ub[mu.p.to_numpy()]=mu.b.to_numpy(); ud[mu.p.to_numpy()]=mu.d.to_numpy(); how[mu.p.to_numpy()]=4
            log(f"  extend round {r_}: {len(mu)} unmatched points paired with address-less buildings up to {RX} m away")
    return ub,ud,how
