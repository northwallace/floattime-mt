"""Compare a draft river line with saved USACE Inland ENC structure layers.

Run from the project root with a GeoJSON LineString Feature and a JSON list of
layer snapshots. Each entry names the layer, its GeoJSON file, SHA-256 and
sourceUrl. Example inputs are in research/mississippi-pool25-intake-20261128.
The output identifies places for imagery and chart review.
"""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pyproj import CRS, Transformer
from shapely.geometry import box, mapping, shape
from shapely.ops import nearest_points, transform


def query_bounds(url):
    """Read the spatial extent from a geographic ArcGIS envelope request."""
    query = parse_qs(urlsplit(url).query)
    if (query.get('geometryType') != ['esriGeometryEnvelope'] or query.get('inSR') != ['4326']
            or query.get('spatialRel') != ['esriSpatialRelIntersects']):
        return None
    values = query.get('geometry', [''])[0].split(',')
    if len(values) != 4:
        return None
    try:
        west, south, east, north = map(float, values)
    except ValueError:
        return None
    if -180 <= west < east <= 180 and -90 <= south < north <= 90:
        return box(west, south, east, north)
    return None


def screen(course_file, layers_file, radius):
    course = json.loads(course_file.read_bytes())
    line = shape(course['geometry'])
    if line.geom_type != 'LineString' or line.is_empty or line.length == 0:
        raise ValueError('The course must be a nonempty WGS84 LineString feature')
    if not (0 <= radius <= 5000):
        raise ValueError('Choose a review radius between 0 and 5000 meters')
    center = line.interpolate(0.5, normalized=True)
    projection = CRS.from_proj4(f'+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m')
    project = Transformer.from_crs(4326, projection, always_xy=True).transform
    unproject = Transformer.from_crs(projection, 4326, always_xy=True).transform
    route = transform(project, line)
    layers = json.loads(layers_file.read_bytes())
    if not layers:
        raise ValueError('At least one chart layer is required')
    corridor = transform(unproject, route.buffer(radius)) if radius else line
    unconfirmed_layers = []
    results = []
    feature_count = 0
    for layer in layers:
        raw = Path(layer['file']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != layer['sha256']:
            raise ValueError('Chart snapshot has changed: ' + layer['file'])
        data = json.loads(raw)
        if (data.get('type') != 'FeatureCollection' or data.get('exceededTransferLimit')
                or data.get('properties', {}).get('exceededTransferLimit')):
            raise ValueError('Incomplete chart snapshot: ' + layer['file'])
        extent = query_bounds(layer['sourceUrl'])
        if extent is None:
            unconfirmed_layers.append(layer['layer'])
        elif not extent.covers(corridor):
            raise ValueError('Chart query does not cover the full review corridor: ' + layer['layer'])
        if 'count' in layer and len(data['features']) != layer['count']:
            raise ValueError('Chart snapshot feature count differs from its index: ' + layer['file'])
        feature_count += len(data['features'])
        for f in data['features']:
            if f.get('geometry') is None:
                raise ValueError('Missing chart feature geometry: ' + layer['file'])
            feature = transform(project, shape(f['geometry']))
            near, _ = nearest_points(route, feature)
            separation = route.distance(feature)
            if separation > radius:
                continue
            p = f['properties']
            results.append({
                'layer': layer['layer'], 'id': p.get('OBJECTID', p.get('objectid')),
                'name': p.get('Object_Name'), 'structure': p.get('Category_of_Shoreline_Construction'),
                'waterLevel': p.get('Water_Level'), 'intersects': route.intersects(feature),
                'distanceMeters': round(separation, 1),
                'distanceAlongCourseMiles': round(route.project(near) / 1609.344, 2),
                'reviewLocation': mapping(transform(unproject, near)), 'sourceUrl': layer['sourceUrl'],
            })
    results.sort(key=lambda row: (row['distanceAlongCourseMiles'], row['layer']))
    return {
        'course': str(course_file), 'courseSha256': hashlib.sha256(course_file.read_bytes()).hexdigest(),
        'sourceIndex': str(layers_file), 'sourceIndexSha256': hashlib.sha256(layers_file.read_bytes()).hexdigest(),
        'reviewRadiusMeters': radius, 'chartFeaturesRead': feature_count,
        'spatialQueryCoverage': 'unconfirmed' if unconfirmed_layers else 'full-corridor',
        'layersWithoutQueryBounds': unconfirmed_layers,
        'directIntersections': sum(row['intersects'] for row in results), 'features': results,
        'scope': 'Only features in the supplied chart snapshots were screened. Review chart coverage, imagery and current manager guidance for this reach.',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('course', type=Path)
    parser.add_argument('layer_snapshots', type=Path)
    parser.add_argument('--radius-meters', type=float, default=125)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = screen(args.course, args.layer_snapshots, args.radius_meters)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(f"{result['directIntersections']} intersecting chart features; {len(result['features'])} within the review radius")


if __name__ == '__main__':
    main()
