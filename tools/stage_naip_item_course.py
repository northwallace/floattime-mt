"""Stage a downstream line against dated USDA NAIP STAC items for local review.

python -m tools.stage_naip_item_course LINE.geojson ACQUISITIONS.json OUTPUT \
    --state AR --river saline-river-lower --section hwy-278-to-longview --year 2025

ACQUISITIONS.json is a saved Planetary Computer STAC search for the NAIP
collection covering the course. Requires Pillow, rasterio, shapely and pyproj
for staging. The release validator reads the resulting files offline.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import tempfile
from urllib.parse import urlencode
from urllib.request import urlopen

from PIL import Image, ImageChops
from pyproj import Transformer
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from shapely.geometry import LineString, Point, shape
from shapely.ops import substring, transform

from tools.assemble_imagery_trace import ROOT, frame_fragments
from tools.imagery_traces import KIND, reconstruct_trace
from tools.stac_naip import SERVICE
from tools.us_states import STATES

PROJECT = Transformer.from_crs(4326, 3857, always_xy=True).transform
UNPROJECT = Transformer.from_crs(3857, 4326, always_xy=True).transform


def ref(path):
    return {'file': str(path.relative_to(ROOT)), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as target:
        target.write(data)
    Path(target.name).replace(path)


def save(path, value):
    atomic_write(path, (json.dumps(value, indent=2) + '\n').encode())


def plan_frames(line, features, state, year):
    spans = []
    for item in features:
        props = item['properties']
        if (item.get('collection') != 'naip' or props.get('naip:state', '').upper() != state
                or str(props.get('naip:year')) != str(year)):
            continue
        footprint = transform(PROJECT, shape(item['geometry'])).buffer(-2)
        hit = line.intersection(footprint)
        for piece in getattr(hit, 'geoms', [hit]):
            if piece.is_empty or piece.geom_type != 'LineString':
                continue
            a, b = sorted(line.project(Point(xy)) for xy in [piece.coords[0], piece.coords[-1]])
            spans.append((a, b, item['id'], props['datetime'][:10]))
    start = 0.
    plan = []
    while line.length - start > .00001:
        cover = [s for s in spans if s[0] <= start + .00001 and s[1] > start + .00001]
        if not cover:
            lon, lat = UNPROJECT(*line.interpolate(start).coords[0])
            raise ValueError(f'NAIP coverage gap near {lat:.6f}, {lon:.6f}')
        _, stop, item, photo = max(cover, key=lambda s: (s[1], s[3], s[2]))
        end = min(stop, start + 2500)
        plan.append((item, photo, substring(line, start, end)))
        start = end
    return plan


def check_image(path, data):
    if path.suffix == '.png':
        with Image.open(BytesIO(data)) as image:
            if image.format != 'PNG':
                raise ValueError('Expected a PNG from the NAIP item service')
            image.verify()
    else:
        if data[:4] not in (b'II*\x00', b'MM\x00*'):
            raise ValueError('Expected a GeoTIFF from the NAIP item service')
        with MemoryFile(data) as memory, memory.open() as raster:
            # A truncated TIFF can have a readable header and missing pixel blocks.
            raster.read()


def get_image(path, url):
    if path.exists():
        cached = path.read_bytes()
        try:
            check_image(path, cached)
        except (ValueError, OSError, SyntaxError, RasterioError):
            pass
        else:
            return cached
    with urlopen(url, timeout=45) as response:
        data = response.read()
    check_image(path, data)
    atomic_write(path, data)
    return data


def stage_frame(plan, output, index_ref, state):
    item, photo, reach = plan
    width, height = 1400, 1000
    west, south, east, north = reach.bounds
    scale = max((east-west+200)/width, (north-south+200)/height)
    x, y = (west+east)/2, (south+north)/2
    bounds = [round(v, 4) for v in
              (x-width*scale/2, y-height*scale/2, x+width*scale/2, y+height*scale/2)]
    query = urlencode(dict(collection='naip', item=item, assets='image', asset_bidx='image|1,2,3',
                           coord_crs='EPSG:3857', dst_crs='EPSG:3857', return_mask='true'))
    location = SERVICE + '/' + ','.join(map(str, bounds)) + f'/{width}x{height}'
    tif_url, png_url = (location + '.' + ext + '?' + query for ext in ('tif', 'png'))
    folder = output / ('naip-' + hashlib.sha256(tif_url.encode()).hexdigest()[:20])
    folder.mkdir(exist_ok=True)
    tif, png = folder/'native.tif', folder/'native.png'
    tif_data = get_image(tif, tif_url)
    png_data = get_image(png, png_url)
    with MemoryFile(tif_data) as memory, memory.open() as raster, Image.open(BytesIO(png_data)) as image:
        if (raster.crs.to_epsg() != 3857 or (raster.width, raster.height) != (width, height)
                or image.size != (width, height) or any(abs(a-b) > .01 for a,b in zip(raster.bounds,bounds))):
            raise ValueError('Native NAIP raster differs from the requested grid')
        raster_mask = raster.dataset_mask()
        mask = Image.fromarray(raster_mask)
        if ImageChops.difference(mask, image.convert('RGBA').getchannel('A')).getbbox():
            raise ValueError('NAIP raster validity masks differ')
        expected = Image.fromarray(raster.read([1,2,3]).transpose(1,2,0))
        difference = ImageChops.difference(expected, image.convert('RGB'))
        if Image.composite(difference, Image.new('RGB', image.size), mask).getbbox():
            raise ValueError('NAIP natural color differs from georeferenced pixels')
        steps = max(1, math.ceil(reach.length/4))
        for i in range(steps+1):
            pt = reach.interpolate(i/steps, normalized=True)
            if not raster_mask[raster.index(pt.x, pt.y)]:
                raise ValueError('Source has missing imagery along the course')
    png_ref, tif_ref = ref(png), ref(tif)
    acquisition = dict(itemId=item,date=photo,bbox=bounds,width=width,height=height,url=tif_url,pngUrl=png_url,
                       pngSha256=png_ref['sha256'],sourceSha256=tif_ref['sha256'],
                       pngMatchesGeotiffOnValidPixels=True,courseSamplesWithImagery=steps+1)
    identity = hashlib.sha256(json.dumps(acquisition, sort_keys=True).encode()).hexdigest()
    receipt = folder / f'acquisition-{identity[:20]}.json'
    save(receipt, acquisition)
    frame = dict(id=folder.name,state=state,url=png_url,**png_ref,width=width,height=height,
                 actualExtent=dict(zip(('xmin','ymin','xmax','ymax'),bounds),spatialReference={'wkid':3857}),
                 photoDates=[photo],acquisition=ref(receipt),geotiff=tif_ref,itemIndex=index_ref)
    part, = frame_fragments(list(transform(UNPROJECT, reach).coords), [frame])
    return frame, part


def stage(line_file, item_index, output, state, river, section, year):
    line_file, item_index, output = (Path(p).resolve() for p in (line_file, item_index, output))
    for path in (line_file, item_index, output):
        path.relative_to(ROOT/'research')
    raw = json.loads(line_file.read_bytes())
    line = transform(PROJECT, shape(raw.get('geometry', raw)))
    if not isinstance(line, LineString) or not line.is_simple or line.length < 1:
        raise ValueError('Expected a continuous downstream LineString')
    plan = plan_frames(line, json.loads(item_index.read_bytes())['features'], state, year)
    if not plan:
        raise ValueError('No dated source frames')
    output.mkdir(parents=True, exist_ok=True)
    index_ref = ref(item_index)
    frames, parts = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(stage_frame, chunk, output, index_ref, state) for chunk in plan]
        for number, job in enumerate(jobs, 1):
            frame, part = job.result()
            frames.append(frame)
            parts.append(dict(part,id=f'fragment-{number}'))
    source = dict(version=1,kind=KIND,state=state,riverId=river,sectionId=section,
                  providerId='usda-naip-stac-v1',checkedOn=date.today().isoformat(),
                  frames=frames,fragments=parts,guideMaterials=[ref(line_file),index_ref])
    reconstruct_trace(source, ROOT)
    save(output/'source.json', source)
    return len(frames)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('line', 'index', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--state', choices=sorted(STATES), required=True)
    parser.add_argument('--river', required=True)
    parser.add_argument('--section', required=True)
    parser.add_argument('--year', type=int, required=True)
    args = parser.parse_args()
    print(f'Staged {stage(args.line,args.index,args.output,args.state,args.river,args.section,args.year)} frames for review')
