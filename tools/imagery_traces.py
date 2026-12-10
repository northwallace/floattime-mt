"""Offline source fidelity for interpreted, display-only river traces.

This module does not verify water depth, access permission or navigability. It
keeps traced pixels distinct from original agency/OSM vector geometry. No
existing route source method or production registry is modified here.
"""
import hashlib,json,math,struct
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit,parse_qs

if __package__:
 from . import missouri_imagery, oklahoma_imagery, minnesota_imagery, wisconsin_imagery, stac_naip, arkansas_imagery
else:
 import missouri_imagery, oklahoma_imagery, minnesota_imagery, wisconsin_imagery, stac_naip, arkansas_imagery

METHOD='reviewed-imagery-pixel-order'
KIND='imagery-traced-river-course-v1'
DOWNSTREAM = 'interpreted-downstream'
TRIP_ORDER = 'interpreted-trip-order'
PROVIDERS={
 'usda-naip-stac-v1':dict(state=None,dateFormat='stac-naip',service=stac_naip.SERVICE,
  credit='USDA NAIP, distributed by Microsoft Planetary Computer'),
 'montana-naip-2025-v1':dict(state='MT',year=2025,
  service='https://gisservice.mt.gov/arcgis/rest/services/MSDI_Framework/msdi_naip2025_provisional_image_v1/ImageServer',
  dates='https://services.arcgis.com/qnjIrwR8z5Izc0ij/ArcGIS/rest/services/NAIP_2025_Image_Dates/FeatureServer/54/query',
  credit='USDA-FPAC-BC Farm Production and Conservation Business Center; Montana State Library'),
 'missouri-leaf-off-2023-2024':dict(state='MO',service=missouri_imagery.SERVICE,
  dateFormat='missouri-collection',credit='Missouri Spatial Data Information Service (MSDIS), statewide leaf-off imagery 2023–2024, CC BY 4.0'),
 'oklahoma-leaf-off-2025':dict(state='OK', dateFormat='oklahoma-wms', service=oklahoma_imagery.SERVICE,
  credit='Oklahoma statewide 2025 leaf-off aerial imagery, distributed by OKMaps'),
 'minnesota-wabasha-2025':dict(state='MN', dateFormat='minnesota-wms', service=minnesota_imagery.SERVICE,
  credit='Wabasha County spring 2025 imagery, distributed by MnGeo'),
 'wisconsin-dnr-leaf-off':dict(state='WI',dateFormat='wisconsin-county-index',service=wisconsin_imagery.SERVICE,
  dates=wisconsin_imagery.DATES,credit='Wisconsin Department of Natural Resources and county imagery partners'),
 'arkansas-leaf-off-2023':dict(state='AR',dateFormat='arkansas-ortho',service=arkansas_imagery.SERVICE,
  credit='Arkansas GIS Office, 2023 statewide nine-inch leaf-off imagery'),
 'usgs-naip-v1':dict(state=None,dateFormat='usgs-naip',
  service='https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer',
  dates='https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer/query',
  credit='USDA NAIP, distributed by USGS The National Map'),
}
MAX_SEGMENT_METERS=250

def valid_direction(direction):
 """Structural recognition only; validate_trace_record proves source/review."""
 return (isinstance(direction,dict) and set(direction)=={'method','providerId','fragmentIds','orientation'}
  and direction.get('method')==METHOD and direction.get('providerId') in PROVIDERS
  and direction.get('orientation') in (DOWNSTREAM, TRIP_ORDER)
  and isinstance(direction.get('fragmentIds'),list) and bool(direction['fragmentIds'])
  and all(isinstance(v,str) and bool(v) for v in direction['fragmentIds'])
  and len(set(direction['fragmentIds']))==len(direction['fragmentIds']))

def require(ok,message):
 if not ok:raise ValueError(message)
def finite(v):return type(v) in (int,float) and math.isfinite(v)
def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def evidence(root,item,image=False):
 require(isinstance(item,dict) and isinstance(item.get('file'),str) and item['file'].startswith('research/'),'Trace evidence must stay in research')
 path=(root/item['file']).resolve();require(path.is_relative_to((root/'research').resolve()) and path.is_file(),'Trace evidence missing or outside research')
 raw=path.read_bytes();require(hashlib.sha256(raw).hexdigest()==item.get('sha256'),'Trace evidence changed; re-review required')
 if image:image_size(raw)
 return raw

def osm_guide(payload,root):
 """A recorded vector guide remains a source, including its native evidence and credit."""
 if 'osmGuide' not in payload:return None
 guide=json.loads(evidence(root,payload['osmGuide']))
 require(guide.get('direction',{}).get('method')=='osm-original-river-way-order','Trace guide must retain its original OSM identity')
 require(all(guide.get(k)==payload.get(k) for k in ['state','riverId','sectionId']),'Trace guide belongs to another section')
 source=guide.get('source',{});evidence(root,dict(file=source.get('evidenceFile'),sha256=source.get('sha256')))
 license=guide.get('license',{})
 require(license.get('name')=='ODbL 1.0' and license.get('url')=='https://opendatacommons.org/licenses/odbl/1-0/' and license.get('attribution')=='© OpenStreetMap contributors' and license.get('attributionUrl')=='https://www.openstreetmap.org/copyright','Trace guide license missing or changed')
 return guide

def image_size(raw):
 """Read stored PNG/JPEG dimensions without runtime GIS/image dependencies."""
 if raw.startswith(b'\x89PNG\r\n\x1a\n'):
  require(len(raw)>=24 and raw[12:16]==b'IHDR','Invalid trace PNG');return struct.unpack('>II',raw[16:24])
 require(raw.startswith(b'\xff\xd8'),'Trace raster must be PNG or JPEG');i=2
 while i<len(raw):
  require(raw[i]==255,'Invalid trace JPEG marker')
  while i<len(raw) and raw[i]==255:i+=1
  require(i<len(raw),'Truncated trace JPEG');marker=raw[i];i+=1
  if marker in (0xD8,0x01) or 0xD0<=marker<=0xD7:continue
  require(marker not in (0xD9,0xDA) and i+2<=len(raw),'JPEG dimensions missing')
  length=struct.unpack('>H',raw[i:i+2])[0];require(length>=2 and i+length<=len(raw),'Truncated trace JPEG segment')
  if marker in (0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF):
   require(length>=8,'Invalid JPEG size segment');h,w=struct.unpack('>HH',raw[i+3:i+7]);require(w>0 and h>0,'Invalid JPEG dimensions');return w,h
  i+=length
 raise ValueError('Trace image has no dimensions')

def lonlat(x,y):return [math.degrees(x/6378137),math.degrees(2*math.atan(math.exp(y/6378137))-math.pi/2)]
def raster_pixel(frame, point):
    lon, lat = map(math.radians, point)
    extent = frame['actualExtent']
    x = 6378137 * lon
    y = 6378137 * math.asinh(math.tan(lat))
    return ((x - extent['xmin']) * frame['width'] / (extent['xmax'] - extent['xmin']) - .5,
            (extent['ymax'] - y) * frame['height'] / (extent['ymax'] - extent['ymin']) - .5)


def pixel_point(frame,pixel):
 w,h=frame['width'],frame['height'];x,y=pixel;e=frame['actualExtent']
 return lonlat(e['xmin']+(x+.5)/w*(e['xmax']-e['xmin']),e['ymax']-(y+.5)/h*(e['ymax']-e['ymin']))
def distance(a,b):
 x,y=map(math.radians,[a[1],b[1]]);dl=math.radians(b[0]-a[0]);return 12742017.6*math.asin(min(1,math.sqrt(math.sin((y-x)/2)**2+math.cos(x)*math.cos(y)*math.sin(dl/2)**2)))
def in_ring(point,ring):
 x,y=point;inside=False
 for a,b in zip(ring,ring[1:]+ring[:1]):
  if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:inside=not inside
 return inside

def segment_covered(a,b,rectangles):
 """Prove the whole pixel segment is covered, including between vertices."""
 intervals=[]
 for x0,y0,x1,y1 in rectangles:
  lo,hi=0.,1.
  for p,delta,lower,upper in [(a[0],b[0]-a[0],x0,x1),(a[1],b[1]-a[1],y0,y1)]:
   if abs(delta)<1e-12:
    if not lower<=p<=upper:hi=-1;break
   else:
    v,w=sorted(((lower-p)/delta,(upper-p)/delta));lo=max(lo,v);hi=min(hi,w)
  if lo<=hi:intervals.append((lo,hi))
 end=0.
 for lo,hi in sorted(intervals):
  if lo>end+1e-9:return False
  end=max(end,hi)
 return end>=1-1e-9

def point_in_frame(point,frame):
 lon,lat=point
 if not finite(lon) or not finite(lat) or abs(lat)>=85:return False
 x=6378137*math.radians(lon);y=6378137*math.log(math.tan(math.pi/4+math.radians(lat)/2));e=frame['actualExtent']
 return e['xmin']<=x<=e['xmax'] and e['ymin']<=y<=e['ymax']

def validate_frame(frame,provider,root,checked_on):
 require(isinstance(frame,dict) and isinstance(frame.get('id'),str) and frame['id'],'Trace frame ID required')
 raw=evidence(root,frame,True);w,h=image_size(raw);require((w,h)==(frame.get('width'),frame.get('height')) and w>=256 and h>=256,'Trace raster size does not match source')
 if provider.get('dateFormat')=='stac-naip':
  return stac_naip.footprints(frame,root,checked_on,evidence)
 if provider.get('dateFormat')=='minnesota-wms':
  return minnesota_imagery.footprints(frame,root,checked_on,evidence)
 if provider.get('dateFormat')=='arkansas-ortho':
  return arkansas_imagery.footprints(frame,root,checked_on,evidence)
 if provider.get('dateFormat')=='oklahoma-wms':
  return oklahoma_imagery.footprints(frame,root,checked_on,evidence)
 export=json.loads(evidence(root,frame.get('exportResponse')));require((export.get('width'),export.get('height'))==(w,h) and export.get('extent')==frame.get('actualExtent'),'Trace extent differs from native export response')
 e=frame['actualExtent'];sr=e.get('spatialReference',{});require(sr.get('wkid') in (102100,3857) or sr.get('latestWkid')==3857,'Trace frame requires native Web Mercator extent')
 require(all(finite(e.get(k)) for k in ('xmin','ymin','xmax','ymax')) and e['xmin']<e['xmax'] and e['ymin']<e['ymax'] and max(abs(e[k]) for k in ['xmin','ymin','xmax','ymax'])<=20037509,'Invalid trace extent')
 require(max((e['xmax']-e['xmin'])/w,(e['ymax']-e['ymin'])/h)<=10,'Trace export resolution is too coarse')
 url=urlsplit(frame.get('url',''));q=parse_qs(url.query);require(url.scheme+'://'+url.netloc+url.path==provider['service']+'/exportImage','Unknown trace imagery service')
 require(all(q.get(k)==[v] for k,v in dict(bboxSR='3857',imageSR='3857',size=f'{w},{h}',f='json').items()),'Trace export request does not match raster')
 try:requested=list(map(float,q['bbox'][0].split(',')))
 except (ValueError,KeyError,IndexError) as exc:raise ValueError('Trace export request bbox missing') from exc
 require(len(requested)==4 and all(finite(v) for v in requested) and all(abs(v-e[k])<.01 for v,k in zip(requested,['xmin','ymin','xmax','ymax'])),'Trace extent does not match requested export')
 if provider.get('dateFormat')=='wisconsin-county-index':
  return wisconsin_imagery.footprints(frame,root,checked_on,evidence)
 if provider.get('dateFormat')=='missouri-collection':
  return missouri_imagery.tile_footprints(frame,root,checked_on,evidence)
 if provider.get('dateFormat')=='usgs-naip':
  try:from tools.naip_frames import native_dates
  except ModuleNotFoundError:from naip_frames import native_dates
  return native_dates(frame,provider,root,checked_on,evidence)
 item=frame.get('dateEvidence',{});u=urlsplit(item.get('url',''));require(u.scheme+'://'+u.netloc+u.path==provider['dates'],'Unknown trace date-index source');payload=json.loads(evidence(root,item));require(not payload.get('error') and not payload.get('exceededTransferLimit') and payload.get('features'),'Trace acquisition-date coverage missing')
 actual=sorted({f.get('attributes',{}).get('IDATE','') for f in payload['features']});require(actual==frame.get('photoDates'),'Trace acquisition dates do not match native index')
 for value in actual:
  try:d=date.fromisoformat(value)
  except (ValueError,TypeError) as exc:raise ValueError('Invalid trace acquisition date') from exc
  require(d.year==provider['year'] and d<=checked_on,'Trace photo date is future or wrong collection')
 return payload['features']

def reconstruct_trace(payload,root):
 require(isinstance(payload,dict) and payload.get('version')==1 and payload.get('kind')==KIND,'Invalid imagery trace source format')
 osm_guide(payload,root)
 provider=PROVIDERS.get(payload.get('providerId'));require(provider,'Unknown trace provider')
 if provider.get('dateFormat') in ('usgs-naip','stac-naip'):
  try:from tools.naip_frames import STATES
  except ModuleNotFoundError:from naip_frames import STATES
  require(payload.get('state') in STATES,'Trace provider/state mismatch')
 else:require(payload.get('state')==provider['state'],'Trace provider/state mismatch')
 try:checked=date.fromisoformat(payload.get('checkedOn',''))
 except (TypeError,ValueError) as exc:raise ValueError('Invalid trace check date') from exc
 require(checked<=date.today(),'Future trace check date')
 frames=payload.get('frames');parts=payload.get('fragments');require(isinstance(frames,list) and frames and isinstance(parts,list) and parts,'Trace frames and fragments required');require(all(isinstance(f,dict) and isinstance(f.get('id'),str) and f['id'] for f in frames),'Invalid trace frame');by_id={f.get('id'):f for f in frames};require(len(by_id)==len(frames),'Duplicate trace frame ID')
 if provider.get('dateFormat')=='stac-naip':
  require(all(f.get('state')==payload['state'] for f in frames),'NAIP frame belongs to another state')
 used=set();ids=set();chain=[]
 for part in parts:
  require(isinstance(part,dict) and isinstance(part.get('id'),str) and part['id'] not in ids,'Duplicate or invalid trace fragment');ids.add(part['id']);frame=by_id.get(part.get('frameId'));require(frame is not None,'Trace fragment frame missing');features=validate_frame(frame,provider,root,checked);used.add(frame['id']);pixels=part.get('pixels');require(isinstance(pixels,list) and 2<=len(pixels)<=20000,'Trace pixel vertices missing');coords=[]
  for pixel in pixels:
   require(isinstance(pixel,list) and len(pixel)==2 and all(finite(v) for v in pixel) and 0<=pixel[0]<frame['width'] and 0<=pixel[1]<frame['height'],'Trace pixel outside stored raster')
   xy=pixel_point(frame,pixel);require(all(finite(v) for v in xy) and abs(xy[1])<=85,'Invalid reconstructed trace coordinate')
   require(any(sum(in_ring(xy,r) for r in f.get('geometry',{}).get('rings',[]))%2 for f in features),'Trace point outside acquisition-date footprints');coords.append(xy)
  require(all(.001<distance(a,b)<=MAX_SEGMENT_METERS for a,b in zip(coords,coords[1:])),'Trace duplicate or unreviewably long chord')
  if chain:require(distance(chain[-1],coords[0])<=.01,'Trace fragments cannot invent a connector');coords=coords[1:]
  chain.extend(coords)
 require(used==set(by_id),'Trace source contains unused frames')
 return dict(type='LineString',coordinates=chain)

def validate_trace_record(record,raw,section,root):
 """A candidate can be reconstructed; enabling display needs complete review."""
 require(record.get('scope')=='river-course-overview','Imagery trace permits overview only')
 require(not any(record.get('features',{}).get(k) for k in ('distanceEstimate','remainingTime')),'Imagery trace cannot enable timing')
 if record.get('features',{}).get('landOverlay'):
  require(record.get('landEvidence',{}).get('kind')=='riverfront-areas','Imagery trace requires separate reviewed riverfront evidence')
 payload=json.loads(raw);require(record.get('source',{}).get('kind')==KIND and record['source'].get('sha256')==hashlib.sha256(raw).hexdigest(),'Trace record source hash/kind mismatch');geometry=reconstruct_trace(payload,root);provider=PROVIDERS[payload['providerId']]
 require(payload.get('riverId')==record.get('riverId') and payload.get('sectionId')==record.get('sectionId') and payload.get('state')==record.get('state'),'Trace source belongs to a different section')
 require(record.get('geometry')==geometry,'Trace geometry differs from stored source pixels')
 direction=record.get('direction',{})
 expected_direction = dict(method=METHOD, providerId=payload['providerId'],
                           fragmentIds=[p['id'] for p in payload['fragments']],
                           orientation=payload.get('orientation', DOWNSTREAM))
 require(valid_direction(direction) and direction == expected_direction, 'Trace trip-order record mismatch')
 require(record.get('source',{}).get('url')==provider['service'] and 'Float ETA' in record['source'].get('name',''),'Trace must identify its interpreter and actual imagery source')
 guide=osm_guide(payload,root)
 if guide is not None:
  require(record.get('license')==guide['license'],'Trace must preserve its OSM guide license')
  require(guide['license']['attribution'] in record.get('note',''),'Trace must visibly credit its OSM guide')
 for side in ['putIn','takeOut']:
  p=record.get(side,{});require(p.get('name')==section.get(side) and all(p.get(k)==section.get(side+'Coords',{}).get(k) for k in ['lat','lon']),'Trace cannot change an access snapshot')
 if record.get('status')!='reviewed':
  require(not any(record.get('features',{}).values()),'Unreviewed trace cannot enable features');return
 full=json.loads(evidence(root,record.get('imageryTraceReview',{}).get('fullCourse')));require(full.get('status')=='reviewed-overview' and full.get('sourceSha256')==hashlib.sha256(raw).hexdigest() and full.get('geometrySha256')==digest(geometry),'Complete trace review does not match source/geometry')
 require(full.get('fragmentIds')==direction['fragmentIds'],'Complete trace review omits fragments');images=full.get('imagery',[]);ids=[i.get('id') for i in images];require(images and len(ids)==len(set(ids)) and all(isinstance(i,str) and i for i in ids) and sorted(full.get('reviewedFrameIds',[]))==sorted(ids),'Complete trace imagery must actually be reviewed')
 for im in images:evidence(root,dict(file=im.get('file'),sha256=im.get('imageSha256')),True)
 require(all(im.get('reviewed') is True for im in images),'Complete trace imagery contains an unreviewed image')
 fragment_ids=set(direction['fragmentIds'])
 require(all(im.get('fragmentId') in fragment_ids for im in images if im.get('kind')=='course-overlay'),
         'Trace overlay refers to an unknown fragment')
 geometry_hash=digest(geometry)
 for part in payload['fragments']:
  frame=next(f for f in payload['frames'] if f['id']==part['frameId'])
  overlays=[im for im in images if im.get('kind')=='course-overlay' and im.get('fragmentId')==part['id']]
  require(overlays,'Every trace fragment needs a geometry-bound overlay review')
  rectangles=[]
  for im in overlays:
   require(im.get('sourceFrameSha256')==frame['sha256'] and im.get('geometrySha256')==geometry_hash,
           'Trace overlay differs from its reviewed frame or geometry')
   crop=im.get('sourceCrop');require(isinstance(crop,list) and len(crop)==4 and all(type(v)==int for v in crop) and 0<=crop[0]<crop[2]<=frame['width'] and 0<=crop[1]<crop[3]<=frame['height'],'Trace overlay crop must identify actual source pixels')
   require(image_size(evidence(root,dict(file=im['file'],sha256=im['imageSha256']),True))==(crop[2]-crop[0],crop[3]-crop[1]),'Trace overlay dimensions differ from its native pixel crop');rectangles.append(crop)
  require(all(segment_covered(a,b,rectangles) for a,b in zip(part['pixels'],part['pixels'][1:])),'Complete trace review leaves a course gap')
 for side in ['putIn','takeOut']:
  turnaround = side == 'putIn' and 'outAndBack' in record
  p = record['outAndBack'] if turnaround else record[side]
  access_id = None if turnaround else section.get(side+'AccessId')
  matches=[i for i in images if i.get('kind')=='endpoint' and i.get('side')==side]
  require(len(matches)==1 and matches[0].get('accessId')==access_id and matches[0].get('snapshot')==p,'Both unchanged endpoint contexts need review')
  im=matches[0];frame=im.get('nativeFrame');validate_frame(frame,provider,root,date.fromisoformat(payload['checkedOn']))
  require(im.get('sourceFrameSha256')==frame['sha256'] and im.get('geometrySha256')==digest(geometry),'Endpoint image must be bound to native imagery and current geometry');require(image_size(evidence(root,dict(file=im['file'],sha256=im['imageSha256']),True))==(frame['width'],frame['height']),'Endpoint context dimensions differ from native frame')
  require(point_in_frame([p['lon'],p['lat']],frame) and point_in_frame(geometry['coordinates'][0 if side=='putIn' else -1],frame),'Endpoint context omits access marker or river-course endpoint')
 order=full.get('downstreamOrder',{});require(order.get('putInAccessId')==section.get('putInAccessId') and order.get('takeOutAccessId')==section.get('takeOutAccessId') and isinstance(order.get('reason'),str) and order['reason'].strip(),'Trace downstream order needs access-bound review');evidence(root,order.get('evidence'))
 require(provider['credit'] in record.get('note',''),'Trace imagery credit must be visible in overview note')
