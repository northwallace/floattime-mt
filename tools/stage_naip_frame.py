#!/usr/bin/env python3
"""Download one dated native NAIP frame into research; never approve a path.

Example: python3 tools/stage_naip_frame.py --state WI --bbox X0 Y0 X1 Y1
  --output research/example-frame --year 2022
Bounds use Web Mercator metres. A new output folder preserves older evidence.
"""
import argparse, hashlib, json, math, socket, sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.naip_frames import SERVICE, STATES, MAX_IMAGE_SIZE, collection_filter
from tools.imagery_traces import PROVIDERS, validate_frame, image_size

def stage_frame(state, bounds, output, year=None, width=1536, height=1152, root=ROOT, *, also_year=None):
    root=Path(root).resolve(); output=Path(output).resolve()
    if state not in STATES or not output.is_relative_to(root/'research') or output.exists():
        raise ValueError('Use a supported state and a new folder under research/')
    if not (len(bounds)==4 and all(type(v) in (float,int) and math.isfinite(v) and abs(v)<=20037509 for v in bounds)
            and bounds[0]<bounds[2] and bounds[1]<bounds[3]):
        raise ValueError('Invalid Web Mercator bounds')
    if not (type(width) is int and type(height) is int and 256<=width<=MAX_IMAGE_SIZE and 256<=height<=MAX_IMAGE_SIZE
            and max((bounds[2]-bounds[0])/width,(bounds[3]-bounds[1])/height)<=10):
        raise ValueError(f'Use a high-resolution frame no larger than{MAX_IMAGE_SIZE} pixels per side')
    # ArcGIS otherwise expands the requested extent to fit the image. Reject
    # that mismatch before fetching pixels or date footprints for another area.
    if abs((bounds[2]-bounds[0])/width-(bounds[3]-bounds[1])/height)*max(width,height)>=.01:
        raise ValueError('Map bounds must match the image aspect ratio; use equal map metres per pixel on both axes')
    if year is not None and not (type(year) is int and 2000<=year<=date.today().year):
        raise ValueError('Invalid collection year')
    if also_year is not None:
        if type(also_year) is not int or year is None:
            raise ValueError('Specify both collection years for a combined flight')
        collection_filter(sorted([year, also_year]), date.today())
    output.mkdir(parents=True); receipts=[]
    def save(name, raw, url):
        path=output/name;path.write_bytes(raw)
        receipts.append(dict(url=url,file=str(path.relative_to(root)),sha256=hashlib.sha256(raw).hexdigest()))
        (output/'requests.json').write_text(json.dumps(receipts,indent=2)+'\n')
        return path
    def download(name,url):
        for attempt in range(1,4):
            try:
                with urlopen(url,timeout=60) as response:
                    if response.status!=200:raise ValueError('NAIP request failed')
                    raw=response.read()
                return save(name,raw,url)
            except (HTTPError,URLError,TimeoutError,socket.timeout) as exc:
                errors_path=output/'failed-requests.json'
                errors=json.loads(errors_path.read_text()) if errors_path.exists() else []
                errors.append(dict(url=url,attempt=attempt,code=getattr(exc,'code',None),
                                   at=datetime.now(timezone.utc).isoformat(),error=str(exc)))
                errors_path.write_text(json.dumps(errors,indent=2)+'\n')
                if attempt==3 or isinstance(exc,HTTPError) and exc.code not in (429,500,502,503,504):raise
    def query(where,name):
        url=SERVICE+'/query?'+urlencode(dict(where=where,geometry=','.join(map(str,bounds)),
            geometryType='esriGeometryEnvelope',inSR=3857,spatialRel='esriSpatialRelIntersects',
            outFields='*',returnGeometry='true',outSR=4326,f='json'))
        path=download(name,url);data=json.loads(path.read_text())
        if data.get('error') or data.get('exceededTransferLimit') or not data.get('features'):
            raise ValueError('NAIP acquisition footprints are absent or incomplete; keep saved response for research')
        return path,url,data
    if year is None:
        _,_,data=query('Category=1','available-collections.json')
        years=[f.get('attributes',{}).get('Year') for f in data['features']]
        if not all(type(y) is int and 2000<=y<=date.today().year for y in years):
            raise ValueError('Unknown NAIP collection year')
        # At a state line a newer neighboring flight can cover only the far
        # bank. Prefer the requested state's own flight when one is available.
        state_years = [f['attributes']['Year'] for f in data['features']
                       if f.get('attributes', {}).get('State') == state]
        year = max(state_years or years)
    years = sorted([year, also_year]) if also_year is not None else [year]
    dates_path,dates_url,data=query(collection_filter(years, date.today()),'date-footprints.json')
    ids=sorted(f['attributes']['OBJECTID'] for f in data['features'])
    photo_dates=sorted({datetime.fromtimestamp(f['attributes']['acquisition_date']/1000,timezone.utc).date().isoformat()
                       for f in data['features']})
    mosaic=dict(mosaicMethod='esriMosaicLockRaster',lockRasterIds=ids,mosaicOperation='MT_FIRST')
    url=SERVICE+'/exportImage?'+urlencode(dict(bbox=','.join(map(str,bounds)),bboxSR=3857,imageSR=3857,
        size=f'{width},{height}',format='jpg',f='json',mosaicRule=json.dumps(mosaic,separators=(',',':')),
        renderingRule=json.dumps(dict(rasterFunction='NaturalColor'),separators=(',',':'))))
    export_path=download('export-response.json',url);export=json.loads(export_path.read_text())
    href=urlsplit(export.get('href',''))
    if export.get('error') or href.scheme!='https' or href.hostname!='imagery.nationalmap.gov':
        raise ValueError('Unexpected NAIP raster response; no trace staged')
    try:
        pixels=download('native.jpg',href.geturl())
    except HTTPError as exc:
        if exc.code not in (404, 502, 503, 504):
            raise
        # ArcGIS temporary image URLs can expire before the export metadata.
        # Request pixels from the same locked mosaic, bounds, and rendering rule.
        from urllib.parse import parse_qsl, urlunsplit
        parsed = urlsplit(url)
        params = dict(parse_qsl(parsed.query))
        params['f'] = 'image'
        image_url = urlunsplit(parsed._replace(query=urlencode(params)))
        pixels=download('native.jpg',image_url)
    if image_size(pixels.read_bytes())!=(width,height):raise ValueError('Unexpected native raster dimensions')
    artifact=lambda path:dict(file=str(path.relative_to(root)),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    frame=dict(id=output.name,url=url,**artifact(pixels),width=width,height=height,actualExtent=export['extent'],
               photoDates=photo_dates,exportResponse=artifact(export_path),
               dateEvidence=dict(url=dates_url,**artifact(dates_path)))
    if also_year is None:
        frame['collectionYear'] = year
    else:
        frame['collectionYears'] = years
    validate_frame(frame,PROVIDERS['usgs-naip-v1'],root,date.today())
    result=dict(localOnly=True,published=False,approved=False,providerId='usgs-naip-v1',state=state,
                checkedOn=date.today().isoformat(),frame=frame,
                note='Native dated pixels only. No trace, channel choice, access permission, current condition or map approval.')
    (output/'frame.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--state',required=True)
    p.add_argument('--bbox',nargs=4,type=float,required=True);p.add_argument('--year',type=int)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--width',type=int,default=1536)
    p.add_argument('--height',type=int,default=1152)
    p.add_argument('--also-year',type=int,help='Include a second flight year for a border river')
    args=p.parse_args()
    try:r=stage_frame(args.state,args.bbox,args.output,args.year,args.width,args.height,also_year=args.also_year)
    except (OSError,ValueError,KeyError,TypeError) as exc:p.error(str(exc))
    print(json.dumps(dict(localOnly=True,approved=False,year=r['frame'].get('collectionYears',r['frame'].get('collectionYear')),
                         photoDates=r['frame']['photoDates'],file=r['frame']['file'])))
