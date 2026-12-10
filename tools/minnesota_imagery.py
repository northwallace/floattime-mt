"""Validate Wabasha County's spring 2025 WMS imagery and advertised coverage."""
import json
import math
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree


SERVICE = 'https://imageserver.gisdata.mn.gov/cgi-bin/wmsll'
LAYER = 'wab25'


def footprints(frame, root, checked_on, evidence):
    receipt = json.loads(evidence(root, frame['rasterReceipt']))
    url = urlsplit(frame['url'])
    extent = frame['actualExtent']
    bounds = [extent[key] for key in ('xmin', 'ymin', 'xmax', 'ymax')]
    w, h = frame['width'], frame['height']
    expected = dict(SERVICE='WMS', VERSION='1.3.0', REQUEST='GetMap', CRS='EPSG:3857',
                    BBOX=','.join(map(str, bounds)), WIDTH=str(w), HEIGHT=str(h),
                    FORMAT='image/jpeg', LAYERS=LAYER, STYLES='')
    if (url.scheme + '://' + url.netloc + url.path != SERVICE
            or parse_qs(url.query, keep_blank_values=True) != {k: [v] for k, v in expected.items()}
            or extent.get('spatialReference', {}).get('wkid') != 3857
            or not all(math.isfinite(v) and abs(v) <= 20037509 for v in bounds)
            or not (0 < (bounds[2] - bounds[0]) / w <= 10 and 0 < (bounds[3] - bounds[1]) / h <= 10)):
        raise ValueError('Minnesota image request differs from its native extent or layer')
    fields = dict(request=frame['url'], bbox=bounds, source=SERVICE, file=frame['file'],
                  frameId=frame['id'], sha256=frame['sha256'], season='spring', collection=2025, layer=LAYER)
    if checked_on.year < 2025 or any(receipt.get(k) != v for k, v in fields.items()):
        raise ValueError('Minnesota image differs from the saved collection receipt')
    doc = ElementTree.fromstring(evidence(root, frame['capabilities']))
    layer = next((item for item in doc.findall('.//{*}Layer') if item.findtext('{*}Name') == LAYER), None)
    if layer is None or layer.findtext('{*}Title') != '2025 color Wabasha 2 in':
        raise ValueError('Wabasha 2025 collection missing from WMS capabilities')
    bbox = layer.find('{*}EX_GeographicBoundingBox')
    if bbox is None:
        raise ValueError('Wabasha collection has no geographic coverage')
    keys = ('westBoundLongitude', 'southBoundLatitude', 'eastBoundLongitude', 'northBoundLatitude')
    try:
        west, south, east, north = [float(bbox.findtext('{*}' + key)) for key in keys]
    except (ValueError, TypeError) as error:
        raise ValueError('Invalid Wabasha collection bounds') from error
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError('Invalid Wabasha collection bounds')
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    return [dict(geometry=dict(rings=[ring]))]
