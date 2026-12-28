#!/usr/bin/env python3
"""check_address.py "8 Baybrook Cres, Toronto" [OUT.png] - one house, the survey beside an air photo.

Prints what the export holds for the address (whole roof, flat part, pitch, confidence) and draws the
City of Toronto's newest air photo (gis.toronto.ca, 8 cm; Toronto addresses only) beside the survey's
height map, with the roof edge and the flat part the survey found drawn on the photo. Elsewhere, or when
the photo host is not reachable, it draws the height map alone.  The survey tile is downloaded once
(about 350 MB, cached under JOB1/out/v8/cache)."""
import sys, os, re, urllib.request, numpy as np, pandas as pd, shapely
from shapely import wkb
HERE=os.path.dirname(os.path.abspath(__file__)); J=os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(1, J+'/data')
import v8cache
import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from scipy import ndimage
PHOTO="https://gis.toronto.ca/arcgis/rest/services/basemap/cot_ortho_2025_color_8cm/MapServer/export?bbox=%.2f,%.2f,%.2f,%.2f&bboxSR=2958&imageSR=2958&size=%d,%d&format=jpg&f=image"
q=sys.argv[1]; mm=re.match(r"\s*(\d+\w?)\s+(.+?)\s*,\s*(.+?)\s*$", q)
if not mm: sys.exit('give the address as "NUMBER STREET, TOWN"')
num,street,town=mm.groups()
a=pd.read_parquet(J+'/data/addresses_v2.parquet',columns=['number','street_disp','city','bid','bid_how'])
hit=a[(a.number.astype(str).str.lower()==num.lower())&(a.street_disp.str.lower()==street.lower())&(a.city.str.lower()==town.lower())&a.bid.notna()]
if not len(hit): sys.exit('address not found, or not tied to a building')
bid=hit.bid.iloc[0]
m=pd.read_parquet(J+'/out/merged_v8.parquet',filters=[('bid','==',bid)])
if not len(m): sys.exit('this building was not measured')
r=m.iloc[0]; tile=r.tile; flight=str(r.flight).split('+')[-1]
print('%s: whole roof %.1f m2 (%.1f squares), of which flat %.1f m2 (%.1f squares); pitch %.1f/12; roof outline %.1f m2, map outline %.1f m2; confidence %d; flights %s'
      % (q, r.sloped_m2, r.squares, r.flat_m2 or 0, r.flat_squares or 0, r.pitch12, r.roof_plan_m2, r.plan_m2, r.conf, r.flight))
out=sys.argv[2] if len(sys.argv)>2 else os.path.join(J,'check',re.sub(r'[^a-z0-9]+','-',q.lower()).strip('-')+'.png')
os.makedirs(os.path.dirname(out),exist_ok=True); title=q; plabel='City of Toronto air photo, 2025 (8 cm)'
b=pd.read_parquet(J+'/data/buildings.parquet',filters=[('bid','==',bid)]); g=wkb.loads(bytes(b.wkb.iloc[0]))
x0,y0,x1,y1=g.bounds; pad=6
photo=None
if town.lower()=='toronto':
    try:
        photo=out[:-4]+'.photo.jpg'; w=int((x1-x0+2*pad)*40); hgt=int((y1-y0+2*pad)*40)
        urllib.request.urlretrieve(PHOTO%(x0-pad,y0-pad,x1+pad,y1+pad,w,hgt),photo)
    except Exception as e: print('no air photo:',e); photo=None
tp=v8cache.get(tile,flight); c=tp.CELL; sl=[]
for iy in range(max(0,int((y0-pad-tp.oy)//c)), min(tp.ny-1,int((y1+pad-tp.oy)//c))+1):
    a=iy*tp.nx+max(0,int((x0-pad-tp.ox)//c)); e=iy*tp.nx+min(tp.nx-1,int((x1+pad-tp.ox)//c)); sl.append(np.arange(tp.start[a],tp.start[e+1]))
idx=np.concatenate(sl); x=np.asarray(tp.x[idx]);y=np.asarray(tp.y[idx]);z=np.asarray(tp.z[idx]);gr=np.asarray(tp.ground[idx])
k=(x>=x0-pad)&(x<=x1+pad)&(y>=y0-pad)&(y<=y1+pad); x,y,z,gr=x[k],y[k],z[k],gr[k]; h=z-np.median(z[gr])
cell=0.25; nx=int((x1-x0+2*pad)/cell)+1; ny=int((y1-y0+2*pad)/cell)+1
ix=((x-(x0-pad))/cell).astype(int); iy=((y-(y0-pad))/cell).astype(int)
H=np.full((ny,nx),np.nan); o=np.argsort(h); H[iy[o],ix[o]]=h[o]
filled=np.where(np.isnan(H), ndimage.generic_filter(H,np.nanmedian,size=3,mode='nearest'), H)
sm=ndimage.median_filter(np.nan_to_num(filled,nan=0),size=3)
xs=x0-pad+(np.arange(nx)+.5)*cell; ys=y0-pad+(np.arange(ny)+.5)*cell; XX,YY=np.meshgrid(xs,ys); inside=shapely.contains_xy(g,XX,YY)
near=shapely.contains_xy(g.buffer(3.0),XX,YY)   # the roof is looked for within 3 m of the map outline, as the measurement does
blob=(sm>1.8)&near; lab,n=ndimage.label(blob); roof=lab==np.bincount(lab[inside&blob]).argmax()
gy,gx=np.gradient(sm,cell); slope=ndimage.median_filter(np.hypot(gx,gy),size=3)
lowflat=ndimage.binary_closing(ndimage.binary_opening(roof&(slope<2/12)&(sm<np.nanpercentile(sm[roof],35)),iterations=1),iterations=2)
l2,n2=ndimage.label(lowflat); s=ndimage.sum(lowflat,l2,range(1,n2+1))*cell*cell
flat=np.isin(l2,[i+1 for i,v in enumerate(s) if v>=6])
ex=[x0-pad,x1+pad,y0-pad,y1+pad]
# the survey and the map/photo sit a metre or two apart: find the shift that best lays the survey's roof on the map outline
best=(0,0,0)
for dy in range(-14,15):
    for dx in range(-14,15):
        sh=ndimage.shift(roof.astype(np.uint8),(dy,dx),order=0)>0
        iou=(sh&inside).sum()/max(1,(sh|inside).sum())
        if iou>best[0]: best=(iou,dx,dy)
iou,dx,dy=best; sx,sy=dx*cell,dy*cell
print('shift to map m',sx,sy,'iou',round(iou,3))
fig,ax=plt.subplots(1,2,figsize=(11.5,5.9),dpi=170)
if photo: ax[0].imshow(plt.imread(photo),extent=ex)
else: ax[0].imshow(sm,origin='lower',extent=ex,cmap='Greys_r',vmin=0,vmax=8); sx=sy=0.0; plabel='Laser survey, shaded by height'
ax[0].contour(XX+sx,YY+sy,roof.astype(float),levels=[.5],colors=['#00e5ff'],linewidths=1.6)
if flat.any(): ax[0].contour(XX+sx,YY+sy,flat.astype(float),levels=[.5],colors=['#ffd400'],linewidths=2)
gx_,gy_=g.exterior.xy; ax[0].plot(gx_,gy_,color='white',lw=1.2,ls='--')
ax[0].set_title(plabel,fontsize=10.5)
im=ax[1].imshow(sm,origin='lower',extent=ex,cmap='viridis',vmin=0,vmax=max(6,np.nanpercentile(sm[roof],99.5)))
if flat.any(): ax[1].contour(XX,YY,flat.astype(float),levels=[.5],colors=['#ffd400'],linewidths=2)
ax[1].plot(gx_,gy_,color='white',lw=1.2,ls='--'); ax[1].set_title('Laser survey: height above the ground (m)',fontsize=10.5)
fig.colorbar(im,ax=ax[1],fraction=0.046,pad=0.03)
for a in ax:
    a.set_xticks([]); a.set_yticks([]); a.set_xlim(ex[0],ex[1]); a.set_ylim(ex[2],ex[3])
    a.plot([ex[0]+1,ex[0]+6],[ex[2]+1,ex[2]+1],color='white',lw=3); a.text(ex[0]+1,ex[2]+1.6,'5 m',color='white',fontsize=9)
fig.text(0.5,0.015,'Blue line: roof the survey sees within 3 m of the map outline (a quick trace; the measurement itself cuts neighbours away).   Yellow: flat part.   Dashed white: the open map outline.\nThe survey lines are moved %.1f m to sit on the photo: the two are positioned slightly differently, which does not change any area.' % float(np.hypot(sx,sy)),ha='center',fontsize=9.5)
fig.suptitle(title,fontsize=12); fig.tight_layout(rect=(0,0.07,1,1)); fig.savefig(out)
print('roof plan m2',round(roof.sum()*cell*cell,1),'flat m2',[round(v,1) for v in s if v>=6]); print(out)
