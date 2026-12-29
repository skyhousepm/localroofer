#!/usr/bin/env python3
"""diag.py ID [ID ...] - one picture per sampled building: the photo with the tracer's outline (cyan), the open-map outline
(white dashed) and what the laser survey sees as roof near it (yellow, slid onto the map outline); beside it the height map.
For looking into disagreements after scoring. Downloads the survey tile of each building (cached, removed with --clean)."""
import sys, os, json, shutil, numpy as np, pandas as pd, shapely
from shapely import wkb
J='roof-pipeline'; H=J+'/photocheck'
sys.path.insert(0,J+'/pipeline'); sys.path.insert(1,J+'/data')
import v8cache
import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from scipy import ndimage
from PIL import Image
s=pd.read_parquet(H+'/sample.parquet').set_index('id'); res=pd.read_csv(H+'/results.csv').set_index('id')
m=pd.read_parquet(J+'/out/merged_v8.parquet',columns=['bid','flight']).set_index('bid')
ids=[a for a in sys.argv[1:] if not a.startswith('--')]; os.makedirs(H+'/diag',exist_ok=True)
for tile,grp in s.loc[ids].groupby('tile'):
  for pid,r in grp.iterrows():
    flight=str(m.loc[r.bid,'flight']).split('+')[-1]
    g=wkb.loads(bytes(pd.read_parquet(J+'/data/buildings.parquet',filters=[('bid','==',r.bid)]).wkb.iloc[0]))
    tp=v8cache.get(tile,flight); c=tp.CELL; x0,y0,x1,y1=r.x0,r.y0,r.x1,r.y1; sl=[]
    for iy in range(max(0,int((y0-tp.oy)//c)),min(tp.ny-1,int((y1-tp.oy)//c))+1):
        a=iy*tp.nx+max(0,int((x0-tp.ox)//c)); e=iy*tp.nx+min(tp.nx-1,int((x1-tp.ox)//c)); sl.append(np.arange(tp.start[a],tp.start[e+1]))
    idx=np.concatenate(sl); x=np.asarray(tp.x[idx]);y=np.asarray(tp.y[idx]);z=np.asarray(tp.z[idx]);gr=np.asarray(tp.ground[idx])
    k=(x>=x0)&(x<=x1)&(y>=y0)&(y<=y1); x,y,z,gr=x[k],y[k],z[k],gr[k]; h=z-(np.median(z[gr]) if gr.any() else z.min())
    cell=0.25; nx=int((x1-x0)/cell)+1; ny=int((y1-y0)/cell)+1
    Hh=np.full((ny,nx),np.nan); o=np.argsort(h); Hh[((y[o]-y0)/cell).astype(int).clip(0,ny-1),((x[o]-x0)/cell).astype(int).clip(0,nx-1)]=h[o]
    with np.errstate(all='ignore'):
        import warnings; warnings.simplefilter('ignore')
        filled=np.where(np.isnan(Hh),ndimage.generic_filter(Hh,np.nanmedian,size=3,mode='nearest'),Hh)
    sm=ndimage.median_filter(np.nan_to_num(filled,nan=0),size=3)
    XX,YY=np.meshgrid(x0+(np.arange(nx)+.5)*cell,y0+(np.arange(ny)+.5)*cell); inside=shapely.contains_xy(g,XX,YY); near=shapely.contains_xy(g.buffer(3),XX,YY)
    blob=(sm>1.8)&near; best=(0,0,0)
    for dy in range(-14,15,2):
        for dx in range(-14,15,2):
            sh=ndimage.shift(blob.astype(np.uint8),(dy,dx),order=0)>0; iou=(sh&inside).sum()/max(1,(sh|inside).sum())
            if iou>best[0]: best=(iou,dx,dy)
    sx,sy=best[1]*cell,best[2]*cell
    full=Image.open(H+'/photos/%s.png'%pid).convert('RGB'); im=full.crop((44,44,full.size[0],full.size[1]))
    t=json.load(open(H+'/trace/%s.json'%pid)); P=lambda p:(x0+p[0]/r.scale, y1-p[1]/r.scale)
    fig,ax=plt.subplots(1,2,figsize=(12,6.2),dpi=110); ex=[x0,x1,y0,y1]
    ax[0].imshow(im,extent=ex); ax[0].contour(XX+sx,YY+sy,blob.astype(float),levels=[.5],colors=['#ffd400'],linewidths=1.2)
    gx,gy=g.exterior.xy; ax[0].plot(gx,gy,'w--',lw=1)
    o_=t.get('outline') or []
    if len(o_)>=3: q=[P(p) for p in o_]+[P(o_[0])]; ax[0].plot([a for a,_ in q],[b for _,b in q],color='#00e5ff',lw=1.4)
    for fp in t.get('flat') or []:
        if len(fp)>=3: q=[P(p) for p in fp]+[P(fp[0])]; ax[0].plot([a for a,_ in q],[b for _,b in q],color='#ff7a00',lw=1.2,ls=':')
    im2=ax[1].imshow(sm,origin='lower',extent=ex,cmap='viridis',vmin=0,vmax=max(6,float(np.percentile(sm[inside],99)) if inside.any() else 6)); ax[1].plot(gx,gy,'w--',lw=1); fig.colorbar(im2,ax=ax[1],fraction=.046)
    rr=res.loc[pid]
    fig.suptitle('%s  photo %.0f m2 | survey roof %.0f | map outline %.0f | err %+.0f%% | conf %d n_addr %d | %s | slid %.1f,%.1f' % (pid,rr.photo_m2,rr.roof_plan_m2,rr.plan_m2,rr.err,rr.conf,rr.n_addr,str(rr.why)[:40],sx,sy),fontsize=10)
    for a in ax: a.set_xticks([]); a.set_yticks([]); a.set_xlim(x0,x1); a.set_ylim(y0,y1)
    fig.tight_layout(); fig.savefig(H+'/diag/%s.png'%pid); plt.close(fig); print(pid,'ok',flush=True)
  if '--clean' in sys.argv: shutil.rmtree(v8cache.cache_dir(tile,flight),ignore_errors=True)
