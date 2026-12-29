#!/usr/bin/env python3
"""overlay.py ID [ID ...] - draw your traced outline on the photo so you can check it.
Reads trace/ID.json, writes overlay/ID.png: the roof you traced, cropped and enlarged, with the same pixel grid
(labels are the photo's own coordinates). Cyan = roof outline, orange = flat sections. Prints the traced area."""
import sys, json, os
from PIL import Image, ImageDraw, ImageFont
H=os.path.dirname(os.path.abspath(__file__)); M=44
def area(p): return abs(sum(p[i][0]*p[(i+1)%len(p)][1]-p[(i+1)%len(p)][0]*p[i][1] for i in range(len(p))))/2
for pid in sys.argv[1:]:
    t=json.load(open(H+'/trace/%s.json'%pid)); o=t.get('outline') or []
    if len(o)<3: print(pid,'no outline (skipped building)'); continue
    full=Image.open(H+'/photos/%s.png'%pid).convert('RGB'); im=full.crop((M,M,full.size[0],full.size[1])); W,Hh=im.size
    xs=[p[0] for p in o]; ys=[p[1] for p in o]; pad=45
    x0=max(0,int(min(xs)-pad)); y0=max(0,int(min(ys)-pad)); x1=min(W,int(max(xs)+pad)); y1=min(Hh,int(max(ys)+pad))
    z=min(3.0,960/max(x1-x0,y1-y0)); c=im.crop((x0,y0,x1,y1)).resize((int((x1-x0)*z),int((y1-y0)*z)),Image.LANCZOS)
    can=Image.new('RGB',(c.size[0]+M,c.size[1]+M),(20,20,20)); can.paste(c,(M,M)); d=ImageDraw.Draw(can,'RGBA')
    try: f=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',12)
    except Exception: f=ImageFont.load_default()
    T=lambda p:(M+(p[0]-x0)*z, M+(p[1]-y0)*z)
    for gx in range((x0//25+1)*25,x1,25):
        d.line([T((gx,y0)),T((gx,y1))],fill=(255,255,255,60 if gx%50==0 else 25))
        if gx%50==0: d.text((T((gx,0))[0]-10,M-18),str(gx),fill=(255,255,255,255),font=f)
    for gy in range((y0//25+1)*25,y1,25):
        d.line([T((x0,gy)),T((x1,gy))],fill=(255,255,255,60 if gy%50==0 else 25))
        if gy%50==0: d.text((6,T((0,gy))[1]-7),str(gy),fill=(255,255,255,255),font=f)
    for poly in t.get('flat') or []:
        if len(poly)>=3: d.line([T(p) for p in poly]+[T(poly[0])],fill=(255,150,0,255),width=2)
    d.line([T(p) for p in o]+[T(o[0])],fill=(0,230,255,255),width=1)
    for i,p in enumerate(o):
        q=T(p); d.ellipse([q[0]-3,q[1]-3,q[0]+3,q[1]+3],outline=(255,0,255,255)); d.text((q[0]+5,q[1]-14),str(i+1),fill=(255,0,255,255),font=f)
    os.makedirs(H+'/overlay',exist_ok=True); can.save(H+'/overlay/%s.png'%pid)
    print(pid,'outline',round(area(o)),'px2, flat',[round(area(p)) for p in (t.get('flat') or []) if len(p)>=3],'-> overlay/%s.png (grid lines every 25 px, labels every 50)'%pid)
