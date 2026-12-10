"""Find agency access points near already reviewed river paths for local research.

Input is a WGS84 GeoJSON FeatureCollection of Point features. Each feature
needs an agency ID (feature.id), properties.name, and optionally
properties.waterbody. Use active boating facilities from a single inventory.
Use --name-field for an archived point layer from fetch_agency_layer.py.
Run with the project's optional shapely and pyproj GIS dependencies.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.ops import transform
from shapely.strtree import STRtree


def read(path):
    return json.loads(path.read_bytes())


def agency_points(snapshot, name_field, water_field, requirements):
    """Adapt a project ArcGIS point archive using its own object ID field."""
    fields = {field['name'] for field in snapshot['metadata']['fields']}
    wanted = {name_field, snapshot['objectIdField'], *requirements}
    if water_field:
        wanted.add(water_field)
    if wanted - fields:
        raise ValueError(f'Fields missing from agency archive: {sorted(wanted - fields)}')
    features = []
    for row in snapshot['features']:
        attrs = row['attributes']
        if not attrs.get(name_field) or any(attrs.get(k) != v for k, v in requirements.items()):
            continue
        xy = row['geometry']
        features.append(dict(type='Feature', id=attrs[snapshot['objectIdField']],
                             geometry=dict(type='Point', coordinates=[xy['x'], xy['y']]),
                             properties=dict(name=attrs[name_field], waterbody=attrs.get(water_field))))
    return dict(type='FeatureCollection', features=features)


def screen(root, state, inventory, projected_crs):
    transform_xy = Transformer.from_crs(4326, projected_crs, always_xy=True)
    axes = transform_xy.target_crs.axis_info
    if not transform_xy.target_crs.is_projected or any(axis.unit_name != 'metre' for axis in axes[:2]):
        raise ValueError('Choose a projected CRS in metres covering the state')
    catalog = read(root / 'public/catalog.json')
    known = []
    for point in catalog['accessPoints']:
        if point['state'] != state:
            continue
        location = point if point.get('lat') is not None else point.get('areaCenter')
        if location:
            known.append(Point(transform_xy.transform(location['lon'], location['lat'])))
    known_index = STRtree(known)
    ids = set()
    sites, locations = [], []
    for feature in inventory['features']:
        site_id = feature['id']
        if site_id in ids:
            raise ValueError(f'Duplicate agency facility ID {site_id}')
        ids.add(site_id)
        point = shape(feature['geometry'])
        if point.geom_type != 'Point' or point.is_empty or not (-180 <= point.x <= 180 and -90 <= point.y <= 90):
            raise ValueError(f'Invalid WGS84 agency point for {site_id}')
        projected = transform(transform_xy.transform, point)
        if known and known_index.query(projected, predicate='dwithin', distance=125).size:
            continue
        sites.append(feature)
        locations.append(projected)
    index = STRtree(locations)
    hits = defaultdict(list)
    for path in sorted((root / 'catalog/routes' / state).glob('*.json')):
        route = read(path)
        proof = route.get('review', {}).get('fullCourse') or route.get('osmReview', {}).get('fullCourse')
        if route.get('status') != 'reviewed' or not route['features']['display'] or not proof:
            continue
        line = transform(transform_xy.transform, shape(route['geometry']))
        for i in index.query(line, predicate='dwithin', distance=160):
            station = line.project(locations[i])
            if min(station, line.length - station) >= 400:
                hits[i].append(dict(river=route['riverId'], section=route['sectionId'],
                                    channelMile=round(station / 1609.344, 2),
                                    offsetMeters=round(line.distance(locations[i]))))
    candidates = [dict(agencyId=sites[i]['id'], name=sites[i]['properties']['name'],
                       waterbody=sites[i]['properties'].get('waterbody'), matches=matches)
                  for i, matches in hits.items()]
    return sorted(candidates, key=lambda row: (-len(row['matches']), str(row['agencyId'])))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state')
    parser.add_argument('inventory', type=Path)
    parser.add_argument('--crs', required=True, help='Local projection with metre units')
    parser.add_argument('--name-field', help='Name column in an archived ArcGIS point layer')
    parser.add_argument('--water-field', help='Waterbody column in the agency archive')
    parser.add_argument('--include', action='append', default=[], metavar='FIELD=VALUE',
                        help='Require an exact agency text attribute; repeat for multiple filters')
    args = parser.parse_args()
    inventory = read(args.inventory)
    if args.name_field:
        if any('=' not in pair for pair in args.include):
            parser.error('--include expects FIELD=VALUE')
        inventory = agency_points(inventory, args.name_field, args.water_field,
                                  dict(pair.split('=', 1) for pair in args.include))
    elif args.include or args.water_field:
        parser.error('Archive attribute options require --name-field')
    elif inventory.get('type') != 'FeatureCollection':
        parser.error('Expected a WGS84 FeatureCollection or an archive with --name-field')
    result = screen(Path(__file__).resolve().parents[1], args.state, inventory, args.crs)
    print(json.dumps(result, indent=2, ensure_ascii=False))
