#!/usr/bin/env python3
"""sample.py - draw the random sample for the air-photo check and fetch each building's photo.
Frame: buildings in Toronto with a priced result (conf >= 1) and at least one address, outside the ten tiles used while the
measurement was built. 165 buildings, seed 20261228. Photos: City of Toronto 2024 (8 cm), and 2025 for the repeat set.
Writes sample.parquet (bid, id, tile, frame of the photo, scale) - no measured numbers - and photos/<id>.png with a pixel grid."""
import os, sys, io, json, urllib.request, numpy as np, pandas as pd
from shapely import wkb
from PIL import Image, ImageDraw, ImageFont
J='roof-pipeline'; H=J+'/photocheck'
DEV="E6020_N48360 E6170_N48350 E6190_N48440 E6230_N48510 E6240_N48340 E6280_N48350 E6310_N48400 E6340_N48360 E6380_N48550 E6400_N48450 E6410_N48470".split()
URL="https://gis.toronto.ca/arcgis/rest/services/basemap/cot_ortho_%s/MapServer/export?bbox=%.2f,%.2f,%.2f,%.2f&bboxSR=2958&imageSR=2958&size=%d,%d&format=jpg&f=image"
PAD=7.0; MAXPX=1000; M=44   # margin for the grid labels
def frame(g):
    x0,y0,x1,y1=g.bounds; x0-=PAD;y0-=PAD;x1+=PAD;y1+=PAD
    s=min(30.0, MAXPX/max(x1-x0,y1-y0)); return x0,y0,x1,y1,s,int(round((x1-x0)*s)),int(round((y1-y0)*s))
def fetch(year,fr,path):
    x0,y0,x1,y1,s,w,h=fr
    if not os.path.exists(path):
        for k in range(3):
            try: urllib.request.urlretrieve(URL%(year,x0,y0,x1,y1,w,h),path); break
            except Exception as e: err=e
    try:
        im=Image.open(path).convert('RGB'); a=np.asarray(im)
        return im if a.std()>12 else None      # a blank tile is nearly one colour
    except Exception: return None
def gridded(im,cx,cy):
    W,Hh=im.size; c=Image.new('RGB',(W+M,Hh+M),(20,20,20)); c.paste(im,(M,M)); d=ImageDraw.Draw(c,'RGBA')
    try: f=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',12)
    except Exception: f=ImageFont.load_default()
    for x in range(0,W,50):
        d.line([(M+x,M),(M+x,M+Hh)],fill=(255,255,255,70 if x%100==0 else 30),width=1)
        if x%100==0: d.text((M+x-10,M-18),str(x),fill=(255,255,255,255),font=f)
    for y in range(0,Hh,50):
        d.line([(M,M+y),(M+W,M+y)],fill=(255,255,255,70 if y%100==0 else 30),width=1)
        if y%100==0: d.text((6,M+y-7),str(y),fill=(255,255,255,255),font=f)
    d.ellipse([M+cx-9,M+cy-9,M+cx+9,M+cy+9],outline=(255,230,0,255),width=2)
    d.line([(M+cx-16,M+cy),(M+cx-10,M+cy)],fill=(255,230,0,255),width=2); d.line([(M+cx+10,M+cy),(M+cx+16,M+cy)],fill=(255,230,0,255),width=2)
    return c
if __name__=='__main__':
    m=pd.read_parquet(J+'/out/merged_v8.parquet',columns=['bid','tile','conf','n_addr'])
    b=pd.read_parquet(J+'/data/buildings.parquet',columns=['bid','city','wkb'])
    d=m.merge(b,on='bid'); d=d[(d.city=='Toronto')&(d.conf>=1)&(d.n_addr>=1)&~d.tile.isin(DEV)].sort_values('bid')
    print('frame',len(d))
    d=d.sample(200,random_state=20261228).reset_index(drop=True)
    rows=[]; rep=0
    for i,r in d.iterrows():
        if len(rows)>=165: break
        g=wkb.loads(bytes(r.wkb)); fr=frame(g); n=len(rows)+1; pid='r%03d'%n
        im=fetch('2024_color_8cm',fr,H+'/raw/%s_2024.jpg'%pid); year=2024
        if im is None: im=fetch('2025_color_8cm',fr,H+'/raw/%s_2025.jpg'%pid); year=2025
        if im is None: print('no photo',r.bid); continue
        cx=(g.representative_point().x-fr[0])*fr[4]; cy=(fr[3]-g.representative_point().y)*fr[4]
        gridded(im,cx,cy).save(H+'/photos/%s.png'%pid)
        row=dict(id=pid,bid=r.bid,tile=r.tile,x0=fr[0],y0=fr[1],x1=fr[2],y1=fr[3],scale=fr[4],w=fr[5],h=fr[6],year=year,cx=cx,cy=cy,rep='')
        if n<=30 and year==2024:    # the repeat set: the same building on the other year's photo, for another tracer
            im2=fetch('2025_color_8cm',fr,H+'/raw/%s_2025.jpg'%pid)
            if im2 is not None: gridded(im2,cx,cy).save(H+'/photos/q%03d.png'%n); row['rep']='q%03d'%n
        rows.append(row)
    s=pd.DataFrame(rows); s.to_parquet(H+'/sample.parquet'); print(len(s),'photos;',(s.rep!='').sum(),'repeats; years',s.year.value_counts().to_dict(),'scale',s.scale.min(),s.scale.max())
