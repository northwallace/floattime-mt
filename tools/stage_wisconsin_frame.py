"""Archive dated Wisconsin DNR leaf-off imagery. Bounds use EPSG:3857 metres."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

from tools.imagery_traces import PROVIDERS, image_size, validate_frame
from tools.wisconsin_imagery import DATES, SERVICE

ROOT = Path(__file__).resolve().parents[1]


def fetch(url):
    with urlopen(url, timeout=60) as response:
        return response.read()


def stage(bounds, folder):
    folder = folder.resolve()
    folder.relative_to(ROOT / 'research')
    if folder.exists():
        raise ValueError('Use a new research folder to preserve previous imagery')
    west, south, east, north = bounds
    width, height = east - west, north - south
    if not (256 <= width <= 4096 and 256 <= height <= 4096):
        raise ValueError('Use a frame from 256 to 4096 map metres on each axis')

    bbox = ','.join(map(str, bounds))
    url = SERVICE + '/exportImage?' + urlencode(dict(bbox=bbox, bboxSR=3857, imageSR=3857,
                                                     size=f'{width},{height}', format='jpg', f='json'))
    index_url = DATES + '?' + urlencode(dict(where='1=1', geometry=bbox, inSR=3857, outSR=4326,
                                            outFields='*', returnGeometry='true', f='json',
                                            spatialRel='esriSpatialRelIntersects', geometryType='esriGeometryEnvelope'))
    metadata = fetch(url)
    export = json.loads(metadata)
    href = urlsplit(export.get('href', ''))
    if href.scheme != 'https' or href.netloc != 'dnrmaps.wi.gov':
        raise ValueError('Wisconsin DNR did not return an agency raster')
    pixels = fetch(href.geturl())
    if image_size(pixels) != (width, height):
        raise ValueError('Downloaded image dimensions differ from the requested bounds')
    county = fetch(index_url)
    years = sorted({int(f['attributes']['AIRPHOTO_YEAR']) for f in json.loads(county)['features']})
    folder.mkdir(parents=True)

    def write(name, raw):
        path = folder / name
        path.write_bytes(raw)
        return dict(file=str(path.relative_to(ROOT)), sha256=hashlib.sha256(raw).hexdigest())

    def encode(value):
        return (json.dumps(value, indent=2) + '\n').encode()

    image = write('native.jpg', pixels)
    meta = write('export-response.json', metadata)
    index = dict(write('county-index.json', county), url=index_url)
    receipt = write('receipt.json', encode(dict(metadataUrl=url, pixelUrl=href.geturl(),
                                               imagery=image, export=meta, countyIndex=index)))
    frame = dict(id=folder.name, url=url, **image, width=width, height=height,
                 actualExtent=export['extent'], collectionYears=years, dateEvidence=index,
                 rasterReceipt=receipt, exportResponse=meta)
    validate_frame(frame, PROVIDERS['wisconsin-dnr-leaf-off'], ROOT, date.today())
    write('frame.json', encode(frame))
    return frame


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--bbox', type=int, nargs=4, required=True)
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    staged = stage(args.bbox, args.output)
    print(staged['file'], staged['collectionYears'])
