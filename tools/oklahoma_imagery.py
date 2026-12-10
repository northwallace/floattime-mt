"""Read the Oklahoma statewide 2025 WMS raster and WFS flight-tile receipts."""

import json
import math
from datetime import date
from urllib.parse import parse_qs, urlsplit

SERVICE = 'https://okmaps.org/geoserver/wms'
INDEX = 'https://okmaps.org/geoserver/wfs'
LAYER = 'ogi:Aerial2025_Composite'
FLIGHTS = 'ogi:aerial2025_tile_index_rgb75_4326'


def query(url, endpoint, parameters):
    parsed = urlsplit(url)
    values = parse_qs(parsed.query)
    if (parsed.scheme + '://' + parsed.netloc + parsed.path != endpoint
            or any(values.get(k) != [v] for k, v in parameters.items())):
        raise ValueError('Oklahoma imagery request does not match the agency service')
    boxes = values.get('bbox', [])
    if len(boxes) != 1 or len(boxes[0].split(',')) != 4:
        raise ValueError('Missing Oklahoma imagery bounding box')
    return [float(v) for v in boxes[0].split(',')]


def footprints(frame, root, checked_on, evidence):
    extent = frame['actualExtent']
    bounds = [extent[k] for k in ('xmin', 'ymin', 'xmax', 'ymax')]
    w, h = frame['width'], frame['height']
    request = query(frame['url'], SERVICE, dict(service='WMS', version='1.1.1', request='GetMap',
                    layers=LAYER, format='image/jpeg', srs='EPSG:3857', width=str(w), height=str(h)))
    if bounds != request or extent.get('spatialReference', {}).get('wkid') != 3857:
        raise ValueError('Oklahoma imagery extent differs from requested frame')
    x0, y0, x1, y1 = bounds
    if not (all(math.isfinite(v) and abs(v) <= 20037509 for v in bounds)
            and 0 < (x1-x0)/w <= 10 and 0 < (y1-y0)/h <= 10):
        raise ValueError('Invalid Oklahoma raster bounds or resolution')
    item = frame['dateEvidence']
    coverage = query(item['url'], INDEX, dict(service='WFS', version='1.0.0', request='GetFeature',
                     typeName=FLIGHTS, srsName='EPSG:4326', outputFormat='application/json'))
    geographic = [math.degrees(x0/6378137), math.degrees(math.atan(math.sinh(y0/6378137))),
                  math.degrees(x1/6378137), math.degrees(math.atan(math.sinh(y1/6378137)))]
    if len(coverage) != 4 or any(abs(a-b) > 1e-7 for a,b in zip(geographic, coverage)):
        raise ValueError('Oklahoma flight index belongs to another frame')
    index = json.loads(evidence(root, item))
    features = index['features']
    if index.get('crs', {}).get('properties', {}).get('name') != 'urn:ogc:def:crs:EPSG::4326':
        raise ValueError('Oklahoma flight footprints need longitude and latitude')
    if not features or index.get('numberMatched') != len(features) or index.get('numberReturned') != len(features):
        raise ValueError('Incomplete Oklahoma flight tile response')
    dates = set()
    polygons = []
    for feature in features:
        stamp = date.fromisoformat(feature['properties']['majorityda'].removesuffix('Z'))
        if stamp.year != 2025 or stamp > checked_on or not feature['properties']['strtile']:
            raise ValueError('Unexpected Oklahoma acquisition date or tile identifier')
        dates.add(stamp.isoformat())
        geom = feature['geometry']
        if geom['type'] not in ('Polygon', 'MultiPolygon'):
            raise ValueError('Missing Oklahoma flight footprint')
        for rings in geom['coordinates'] if geom['type'] == 'MultiPolygon' else [geom['coordinates']]:
            polygons.append(dict(geometry=dict(rings=rings)))
    if sorted(dates) != frame['photoDates']:
        raise ValueError('Oklahoma frame dates differ from flight index')
    return polygons
