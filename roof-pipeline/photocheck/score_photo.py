#!/usr/bin/env python3
"""score_photo.py - compare the traced air-photo outlines with the measurement.
photo plan area = traced polygon area / scale^2.  Compared with roof_plan_m2 (the roof seen from above, as measured from
the laser survey).  The sloped area is that plan area divided by the cosine of the pitch, so an outline error carries
straight through to the published area; the pitch itself is not checked by a photo."""
import json, os, glob, numpy as np, pandas as pd
J='roof-pipeline'; H=J+'/photocheck'
def area(p): return abs(sum(p[i][0]*p[(i+1)%len(p)][1]-p[(i+1)%len(p)][0]*p[i][1] for i in range(len(p))))/2
s=pd.read_parquet(H+'/sample.parquet')
m=pd.read_parquet(J+'/out/merged_v8.parquet',columns=['bid','plan_m2','roof_plan_m2','sloped_m2','flat_m2','flat_class','conf','n_addr','tree_flag','flight','pitch12','storeys','facets','why'])
s=s.merge(m,on='bid',how='left')
rows=[]
for _,r in s.iterrows():
    f=H+'/trace/%s.json'%r.id
    if not os.path.exists(f): continue
    t=json.load(open(f)); o=t.get('outline') or []
    d=dict(r); d.update(skip=bool(t.get('skip')) or len(o)<3, attached=bool(t.get('attached')), hidden=float(t.get('hidden_pct') or 0), confident=bool(t.get('confident',True)), note=t.get('note',''))
    d['photo_m2']=area(o)/r.scale**2 if len(o)>=3 else np.nan
    d['photo_flat_m2']=sum(area(p) for p in (t.get('flat') or []) if len(p)>=3)/r.scale**2
    if r.rep and os.path.exists(H+'/trace/%s.json'%r.rep):
        t2=json.load(open(H+'/trace/%s.json'%r.rep)); o2=t2.get('outline') or []
        d['photo2_m2']=area(o2)/r.scale**2 if len(o2)>=3 else np.nan; d['attached2']=bool(t2.get('attached'))
    rows.append(d)
d=pd.DataFrame(rows); d['ratio']=d.roof_plan_m2/d.photo_m2; d['err']=(d.ratio-1)*100
d.drop(columns=[c for c in ('wkb',) if c in d]).to_csv(H+'/results.csv',index=False)
def line(name,g):
    e=g.err.dropna()
    if not len(e): return print(name,'n=0')
    print('%-46s n=%3d  median %+5.1f%%  within 5%%: %3.0f%%  within 10%%: %3.0f%%  beyond 20%%: %2d' % (name,len(e),e.median(),100*(e.abs()<=5).mean(),100*(e.abs()<=10).mean(),(e.abs()>20).sum()))
print('traced',len(d),'skipped',int(d.skip.sum()),'attached',int(d.attached.sum()),'not confident',int((~d.confident).sum()))
ok=d[~d.skip]
if 'photo2_m2' in d:
    rp=ok.dropna(subset=['photo2_m2']); rp=rp[rp.attached==rp.attached2]; q=(rp.photo2_m2/rp.photo_m2-1)*100
    print('repeat tracing on the other year (n=%d): median gap %+.1f%%, median abs %.1f%%, within 5%%: %.0f%%, within 3%%: %.0f%%' % (len(q),q.median(),q.abs().median(),100*(q.abs()<=5).mean(),100*(q.abs()<=3).mean()))
line('all traced',ok)
free=ok[~ok.attached]; line('stands alone (not attached)',free)
clean=free[free.confident&(free.hidden<=10)]; line('  of those: clear view, tracer confident',clean)
line('  of those: one price (conf 2)',clean[clean.conf==2]); line('  of those: range (conf 1)',clean[clean.conf==1])
line('  tree over the roof or tracer not sure',free[~(free.confident&(free.hidden<=10))])
line('attached (semi or row)',ok[ok.attached])
fl=ok[(ok.photo_flat_m2>0)|(ok.flat_m2.fillna(0)>0)]
print('flat parts: photo says flat on',int((ok.photo_flat_m2>0).sum()),'; measurement says flat on',int((ok.flat_m2.fillna(0)>0).sum()),'; both',int(((ok.photo_flat_m2>0)&(ok.flat_m2.fillna(0)>0)).sum()))
print(fl[['id','photo_flat_m2','flat_m2','photo_m2','roof_plan_m2','flat_class']].round(1).to_string(index=False))
print('worst:'); print(ok.reindex(ok.err.abs().sort_values(ascending=False).index)[['id','photo_m2','roof_plan_m2','plan_m2','err','conf','attached','hidden','confident','n_addr','why','note']].head(25).round(1).to_string(index=False))
