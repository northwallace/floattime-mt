"""Check the native tile footprints for Missouri's two-year leaf-off collection."""
import json
import math
from urllib.parse import parse_qs, urlsplit


SERVICE = 'https://stateimagery.msdis.missouri.edu/arcgis/rest/services/Missouri_6inch_Statewide_2023_2024_Dynamic/ImageServer'


def tile_footprints(frame, root, checked_on, evidence):
    if frame.get('collectionYears') != [2023, 2024] or checked_on.year < 2024:
        raise ValueError('Wrong Missouri leaf-off collection')
    item = frame.get('footprints', {})
    url = urlsplit(item.get('url', ''))
    extent = frame['actualExtent']
    bounds = ','.join(str(extent[k]) for k in ('xmin', 'ymin', 'xmax', 'ymax'))
    expected = dict(where='Category=1', geometry=bounds, geometryType='esriGeometryEnvelope',
                    inSR='3857', spatialRel='esriSpatialRelIntersects', outFields='OBJECTID,Category,Name',
                    returnGeometry='true', outSR='4326', f='json')
    if (url.scheme + '://' + url.netloc + url.path != SERVICE + '/query'
            or parse_qs(url.query) != {k: [v] for k, v in expected.items()}):
        raise ValueError('Missouri footprint query must match the native image and extent')
    response = json.loads(evidence(root, item))
    features = response.get('features')
    if (response.get('error') or response.get('exceededTransferLimit') or not isinstance(features, list) or not features
            or response.get('spatialReference', {}).get('wkid') != 4326):
        raise ValueError('Incomplete Missouri tile inventory')
    ids = set()
    for feature in features:
        attrs = feature.get('attributes', {})
        oid = attrs.get('OBJECTID')
        rings = feature.get('geometry', {}).get('rings', [])
        if (type(oid) is not int or oid <= 0 or oid in ids or type(attrs.get('Category')) is not int or attrs['Category'] != 1
                or not attrs.get('Name') or not rings):
            raise ValueError('Missing or duplicate Missouri imagery tile')
        for ring in rings:
            if (len(ring) < 4 or ring[0] != ring[-1] or any(len(p) != 2 or
                    not all(type(v) in (int, float) and math.isfinite(v) for v in p)
                    or abs(p[0]) > 180 or abs(p[1]) > 85 for p in ring)):
                raise ValueError('Invalid Missouri tile boundary')
        ids.add(oid)
    export = parse_qs(urlsplit(frame['url']).query)
    if (set(export) != {'bbox', 'bboxSR', 'imageSR', 'size', 'format', 'bandIds', 'mosaicRule', 'f'}
            or export.get('format') != ['jpg'] or export.get('bandIds') != ['0,1,2']
            or json.loads(export.get('mosaicRule', ['null'])[0]) != dict(
                mosaicMethod='esriMosaicLockRaster', lockRasterIds=sorted(ids), mosaicOperation='MT_FIRST')):
        raise ValueError('Missouri export must select the reviewed natural-color imagery tiles')
    return features
