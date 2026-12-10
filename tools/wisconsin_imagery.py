"""Bind Wisconsin DNR's leaf-off mosaic to its county acquisition-year index."""
import json
import math
from urllib.parse import parse_qs, urlsplit

BASE = 'https://dnrmaps.wi.gov/arcgis_image/rest/services/DW_Imagery/EN_Image_Basemap_Latest_Leaf_Off'
SERVICE = BASE + '/ImageServer'
DATES = BASE + '_Index/MapServer/0/query'


def footprints(frame, root, checked_on, evidence):
    export_url = urlsplit(frame['url'])
    params = parse_qs(export_url.query, keep_blank_values=True)
    if set(params) != {'bbox', 'bboxSR', 'imageSR', 'size', 'format', 'f'} or params['format'] != ['jpg'] or len(params['bbox']) != 1:
        raise ValueError('Unexpected Wisconsin imagery selection')

    item = frame['dateEvidence']
    url = urlsplit(item['url'])
    expected = dict(where=['1=1'], geometry=params['bbox'], inSR=['3857'],
                    outSR=['4326'], outFields=['*'], returnGeometry=['true'],
                    spatialRel=['esriSpatialRelIntersects'], f=['json'],
                    geometryType=['esriGeometryEnvelope'])
    if url._replace(query='').geturl() != DATES or parse_qs(url.query, keep_blank_values=True) != expected:
        raise ValueError('Wisconsin county index does not match image footprint')

    receipt = json.loads(evidence(root, frame['rasterReceipt']))
    export = json.loads(evidence(root, frame['exportResponse']))
    pixel = urlsplit(receipt['pixelUrl'])
    output = '/arcgis_image/rest/directories/arcgisoutput/DW_Imagery/EN_Image_Basemap_Latest_Leaf_Off_ImageServer/'
    if (receipt['metadataUrl'] != frame['url'] or receipt['countyIndex'] != item
            or receipt['imagery'] != {k: frame[k] for k in ('file', 'sha256')}
            or receipt['export'] != frame['exportResponse'] or receipt['pixelUrl'] != export.get('href')
            or pixel.scheme != 'https' or pixel.netloc != export_url.netloc
            or pixel.path.rpartition('/')[0] + '/' != output or not pixel.path.endswith('.jpg')):
        raise ValueError('Wisconsin raster receipt does not match its native export')

    data = json.loads(evidence(root, item))
    if (not data.get('features') or data.get('error') or data.get('exceededTransferLimit')
            or data.get('geometryType') != 'esriGeometryPolygon' or data.get('spatialReference', {}).get('wkid') != 4326):
        raise ValueError('Incomplete Wisconsin county index')
    years = set()
    for feature in data['features']:
        attrs = feature.get('attributes', {})
        year = attrs.get('AIRPHOTO_YEAR', '')
        rings = feature.get('geometry', {}).get('rings', [])
        if (not isinstance(year, str) or len(year) != 4 or not year.isascii() or not year.isdigit()
                or not 2000 <= int(year) <= checked_on.year or not attrs.get('COUNTY_NAME')
                or not rings or any(len(r) < 4 or r[0] != r[-1] for r in rings)
                or any(len(pt) != 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in pt)
                       or abs(pt[0]) > 180 or abs(pt[1]) > 90 for r in rings for pt in r)):
            raise ValueError('Invalid Wisconsin imagery year or county boundary')
        years.add(int(year))
    if sorted(years) != frame.get('collectionYears'):
        raise ValueError('Wisconsin imagery years differ from the county index')
    return data['features']
