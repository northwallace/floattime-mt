"""Bind national NAIP pixels to an explicit collection and native footprints.

No downloads, approvals, access changes or timing capabilities live here.
"""
import json, math
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qs

SERVICE = 'https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer'
MAX_IMAGE_SIZE = 4000
if __package__:
    from .us_states import STATES
else:
    from us_states import STATES

def require(ok, message):
    if not ok: raise ValueError(message)

def collection_filter(years, checked_on):
    require(isinstance(years, list) and 1 <= len(years) <= 2 and
            all(type(y) is int and 2000 <= y <= checked_on.year for y in years) and
            years == sorted(set(years)), 'Invalid national NAIP collection years')
    if len(years) == 1:
        return f'Category=1 AND Year={years[0]}'
    return f'Category=1 AND Year IN ({years[0]},{years[1]})'


def native_dates(frame, provider, root, checked_on, evidence):
    """Validate the date query AND the exact rasters selected by the export."""
    if 'collectionYears' in frame:
        years = frame['collectionYears']
        require('collectionYear' not in frame and isinstance(years, list) and len(years) == 2,
                'Cross-border imagery needs two explicit collection years')
    else:
        years = [frame.get('collectionYear')]
    where = collection_filter(years, checked_on)
    item = frame.get('dateEvidence', {})
    url = urlsplit(item.get('url', '')); query = parse_qs(url.query)
    require(url.scheme+'://'+url.netloc+url.path == provider['dates'], 'Unknown national NAIP date source')
    extent = frame['actualExtent']
    expected = dict(where=where, geometryType='esriGeometryEnvelope',
                    inSR='3857', spatialRel='esriSpatialRelIntersects', outFields='*',
                    returnGeometry='true', outSR='4326', f='json')
    require(set(query) == set(expected) | {'geometry'} and all(query.get(k) == [v] for k,v in expected.items()),
            'National NAIP footprint query must select the exported collection and extent')
    try: bounds = list(map(float, query['geometry'][0].split(',')))
    except (KeyError, ValueError, TypeError, IndexError) as exc:
        raise ValueError('National NAIP footprint extent missing') from exc
    require(len(bounds) == 4 and all(math.isfinite(v) for v in bounds) and
            all(abs(v-extent[k]) < .01 for v,k in zip(bounds, ['xmin','ymin','xmax','ymax'])),
            'National NAIP footprint query differs from raster extent')
    payload = json.loads(evidence(root, item))
    features = payload.get('features')
    require(not payload.get('error') and not payload.get('exceededTransferLimit') and
            isinstance(features, list) and features, 'National NAIP acquisition footprints missing or incomplete')
    ids = []; dates = set(); seen_years = set()
    for feature in features:
        attrs = feature.get('attributes', {}); oid = attrs.get('OBJECTID')
        require(type(oid) is int and oid > 0 and oid not in ids and
                type(attrs.get('Category')) is int and attrs['Category'] == 1 and
                type(attrs.get('Year')) is int and attrs['Year'] in years,
                'National NAIP footprint has wrong collection, category or raster identity')
        ids.append(oid); stamp = attrs.get('acquisition_date')
        require(type(stamp) in (int,float) and math.isfinite(stamp), 'National NAIP photo date missing')
        try: photo = datetime.fromtimestamp(stamp/1000, timezone.utc).date()
        except (ValueError, OverflowError, OSError) as exc: raise ValueError('Invalid national NAIP photo date') from exc
        require(photo.year == attrs['Year'] and photo <= checked_on, 'National NAIP photo date is future or outside collection')
        dates.add(photo.isoformat())
        seen_years.add(photo.year)
        rings = feature.get('geometry', {}).get('rings')
        require(isinstance(rings,list) and rings, 'National NAIP date footprint geometry missing')
        for ring in rings:
            require(isinstance(ring,list) and len(ring) >= 4 and ring[0] == ring[-1] and
                    all(isinstance(p,list) and len(p)==2 and all(type(v) in (int,float) and math.isfinite(v) for v in p)
                        and abs(p[0]) <= 180 and abs(p[1]) <= 85 for p in ring),
                    'National NAIP footprint must contain native geographic rings')
    require(seen_years == set(years), 'Requested collection missing from national NAIP footprints')
    require(sorted(dates) == frame.get('photoDates'), 'National NAIP photo dates differ from native footprints')
    export_query = parse_qs(urlsplit(frame['url']).query)
    try:
        mosaic = json.loads(export_query['mosaicRule'][0]); rendering = json.loads(export_query['renderingRule'][0])
    except (KeyError, ValueError, TypeError, IndexError) as exc:
        raise ValueError('National NAIP export needs explicit raster selection and natural color') from exc
    require(mosaic == dict(mosaicMethod='esriMosaicLockRaster', lockRasterIds=sorted(ids), mosaicOperation='MT_FIRST'),
            'National NAIP export must lock exactly the acquisition-footprint rasters')
    require(rendering == dict(rasterFunction='NaturalColor'), 'National NAIP trace needs natural-color pixels')
    return features
