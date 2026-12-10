"""Validate Arkansas GIS Office's 2023 statewide orthophotos and tile coverage."""

import json
import math
from urllib.parse import parse_qs, urlsplit

SERVICE = 'https://gis.arkansas.gov/arcgis/rest/services/ImageServices/IMAGERY_9IN_2023/ImageServer'
TILES = 'https://gis.arkansas.gov/arcgis/rest/services/FEATURESERVICES/Imagery_Footprints/FeatureServer/56/query'
BOUNDS = ('xmin', 'ymin', 'xmax', 'ymax')


def query_bounds(url, endpoint, parameters, coordinate_parameter):
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)
    if (parsed.scheme + '://' + parsed.netloc + parsed.path != endpoint
            or any(query.get(key) != [value] for key, value in parameters.items())):
        raise ValueError('Arkansas imagery request differs from the official collection')
    values = query.get(coordinate_parameter, ())
    if len(values) != 1 or len(values[0].split(',')) != len(BOUNDS):
        raise ValueError('Arkansas imagery request needs a bounding box')
    bounds = [float(value) for value in values[0].split(',')]
    x0, y0, x1, y1 = bounds
    if not (all(math.isfinite(value) and abs(value) <= 20037509 for value in bounds)
            and x0 < x1 and y0 < y1):
        raise ValueError('Invalid Arkansas imagery bounds')
    return bounds


def footprints(frame, root, checked_on, evidence):
    extent = frame['actualExtent']
    bounds = [extent[key] for key in BOUNDS]
    x0, y0, x1, y1 = bounds
    w, h = frame['width'], frame['height']
    x_step, y_step = (x1 - x0) / w, (y1 - y0) / h
    request = query_bounds(frame['url'], SERVICE + '/exportImage',
                           dict(bboxSR='3857', imageSR='3857', size=f'{w},{h}',
                                format='jpg', f='json'), 'bbox')
    spatial_reference = extent.get('spatialReference', {})
    response = json.loads(evidence(root, frame['exportResponse']))
    if (checked_on.year < 2023 or response.get('width') != w or response.get('height') != h
            or response.get('extent') != extent or frame.get('collectionYear') != 2023
            or spatial_reference.get('latestWkid', spatial_reference.get('wkid')) != 3857
            or not (0 < x_step <= 10 and 0 < y_step <= 10)
            or any(abs(a - b) > step for a, b, step in zip(bounds, request, (x_step, y_step) * 2))):
        raise ValueError('Arkansas export extent, dimensions or collection changed')

    tile_index = frame['tileEvidence']
    west, south, east, north = query_bounds(
        tile_index['url'], TILES,
        dict(where='1=1', geometryType='esriGeometryEnvelope', inSR='3857', outSR='4326',
             spatialRel='esriSpatialRelIntersects', outFields='objectid,name', returnGeometry='true', f='json'),
        'geometry')
    if not (west <= x0 <= x1 <= east and south <= y0 <= y1 <= north):
        raise ValueError('Arkansas tile query does not cover the export')
    payload = json.loads(evidence(root, tile_index))
    features = payload.get('features')
    if (payload.get('spatialReference', {}).get('wkid') != 4326
            or payload.get('geometryType') != 'esriGeometryPolygon'
            or payload.get('exceededTransferLimit') or not isinstance(features, list) or not features):
        raise ValueError('Missing or incomplete Arkansas tile footprints')
    for feature in features:
        attrs = feature.get('attributes', {})
        rings = feature.get('geometry', {}).get('rings')
        if (type(attrs.get('objectid')) is not int or not attrs.get('name')
                or not isinstance(rings, list) or not rings
                or any(not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]
                       or any(not isinstance(point, list) or len(point) != 2
                              or not all(type(value) in (float, int) and math.isfinite(value)
                                         for value in point)
                              or not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90)
                              for point in ring) for ring in rings)):
            raise ValueError('Invalid Arkansas tile footprint')
    return features
