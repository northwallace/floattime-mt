"""Reproduce planning mileage from archived agency hydrography, a public KML or a reviewed river interval.

This measures a published map, not a surveyed route or a published numeric trip
length. It grants no access, course-display, navigation or timing approval.
"""
import hashlib
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

try:
    from .agency_courses import nearest_position, trim_chain
except ImportError:
    from agency_courses import nearest_position, trim_chain

METHOD = 'mapped-course-length'
REVIEWED_METHOD = 'reviewed-course-length'
ALGORITHM = 'haversine-6371008.8m'
NS = {'k': 'http://www.opengis.net/kml/2.2'}

def require(ok, message):
    if not ok: raise ValueError(message)

def distance(a, b):
    x, y = math.radians(a[1]), math.radians(b[1])
    dl = math.radians(b[0]-a[0])
    return 12742017.6 * math.asin(min(1, math.sqrt(math.sin((y-x)/2)**2 + math.cos(x)*math.cos(y)*math.sin(dl/2)**2)))

def agency_geojson_interval(raw, measurement, section):
    """Measure the downstream parts selected from a single archived agency feature."""
    payload = json.loads(raw)
    require(isinstance(payload, dict) and payload.get('type') == 'FeatureCollection'
            and not payload.get('exceededTransferLimit'), 'Incomplete agency hydrography response')
    field, feature_id = measurement.get('idField'), measurement.get('featureId')
    require(isinstance(field, str) and field and type(feature_id) in (int, str),
            'Agency hydrography feature identity required')
    matches = [f for f in payload.get('features', []) if f.get('properties', {}).get(field) == feature_id]
    require(len(matches) == 1, 'Expected one matching hydrography feature')
    geometry = matches[0]['geometry']
    require(geometry.get('type') in ('LineString', 'MultiLineString'), 'Expected river line geometry')
    parts = geometry['coordinates'] if geometry['type'] == 'MultiLineString' else [geometry['coordinates']]
    order = measurement.get('parts')
    require(isinstance(order, list) and order and all(type(i) is int and 0 <= i < len(parts) for i in order)
            and len(set(order)) == len(order), 'Invalid agency river parts')
    chain = []
    for index in order:
        part = parts[index]
        require(isinstance(part, list) and len(part) >= 2 and len(chain) + len(part) <= 100000
                and all(isinstance(p, list) and len(p) == 2 and
                        all(type(n) in (int, float) and math.isfinite(n) for n in p) and
                        -180 <= p[0] <= 180 and -90 <= p[1] <= 90 for p in part),
                'Invalid agency river coordinates')
        require(not chain or chain[-1] == part[0], 'Disconnected agency river parts')
        chain.extend(part[1:] if chain else part)
    require(isinstance(section, dict) and all(isinstance(section.get(side + 'Coords'), dict)
            for side in ('putIn', 'takeOut')), 'Agency mileage requires both access areas')
    clip = {key: nearest_position(chain, section[side + 'Coords'])
            for key, side in [('start', 'putIn'), ('end', 'takeOut')]}
    require(measurement.get('interval') == clip, 'Agency mileage endpoints changed')
    return trim_chain(chain, clip)['coordinates']


def read_line(root, measurement, section=None):
    require(isinstance(measurement, dict), 'Mapped distance measurement required')
    require(measurement.get('format') in ('kml', 'agency-geojson-interval') and measurement.get('algorithm') == ALGORITHM, 'Unsupported mapped distance format or algorithm')
    relative = measurement.get('evidenceFile')
    require(isinstance(relative, str) and relative.startswith('research/') and not Path(relative).is_absolute(), 'Mapped distance evidence must be under research/')
    folder = (root/'research').resolve(); path = (root/relative).resolve()
    require(folder in path.parents and path.is_file(), 'Mapped distance evidence path is missing or outside research/')
    require(path.stat().st_size <= 20000000, 'Mapped distance evidence file is too large')
    raw = path.read_bytes()
    require(isinstance(measurement.get('sha256'), str) and re.fullmatch('[a-f0-9]{64}', measurement['sha256']), 'Mapped distance evidence hash required')
    require(hashlib.sha256(raw).hexdigest() == measurement['sha256'], 'Mapped distance evidence changed; re-review required')
    if measurement['format'] == 'agency-geojson-interval':
        points = agency_geojson_interval(raw, measurement, section)
        return points, sum(distance(a, b) for a, b in zip(points, points[1:])) / 1609.344
    require(b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(), 'KML declarations are not supported')
    try: document = ET.fromstring(raw)
    except ET.ParseError as e: raise ValueError('Invalid mapped distance KML') from e
    name = measurement.get('featureName')
    require(isinstance(name, str) and name.strip(), 'Mapped distance feature name required')
    matches = [p for p in document.findall('.//k:Placemark', NS) if p.findtext('k:name', namespaces=NS) == name]
    require(len(matches) == 1, 'Mapped distance feature must be unique')
    lines = matches[0].findall('./k:LineString', NS)
    require(len(lines) == 1 and len(matches[0].findall('.//k:LineString', NS)) == 1, 'Mapped distance requires one unambiguous LineString')
    text = lines[0].findtext('k:coordinates', namespaces=NS) or ''
    points = []
    for item in text.split():
        parts = item.split(',')
        require(len(parts) in (2,3), 'Invalid mapped distance coordinate')
        try: lon,lat = float(parts[0]),float(parts[1])
        except ValueError as e: raise ValueError('Invalid mapped distance coordinate') from e
        require(math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180, 'Invalid mapped distance coordinate')
        points.append([lon,lat])
    require(2<=len(points)<=100000, 'Mapped distance needs a bounded line with at least two vertices')
    miles = sum(distance(a,b) for a,b in zip(points,points[1:])) / 1609.344
    require(miles > 0, 'Mapped distance line has zero length')
    return points, miles

def reviewed_line(root, measurement, river, section_id):
    """Measure a reviewed section, interval, or continuous sequence."""
    require(isinstance(measurement, dict) and measurement.get('algorithm') == ALGORITHM,
            'Reviewed planning distance requires a measurement')
    code, river_id = river['state'], river['id']
    folder = root / 'catalog/routes'
    require(json.loads((folder/'index.json').read_text())['states'].get(code) == code + '.json',
            'Missing reviewed route registry')
    registered = json.loads((folder/(code + '.json')).read_text())['routes']

    def read_course(course_id, sha):
        require(isinstance(course_id, str) and re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', course_id),
                'Invalid reviewed course ID')
        relative = f'{code}/{river_id}--{course_id}.json'
        require(relative in registered, 'Reviewed course is not registered')
        raw = (folder/relative).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == sha, 'Reviewed course changed since distance review')
        route = json.loads(raw)
        require((route['state'], route['riverId'], route['sectionId']) == (code, river_id, course_id)
                and route.get('status') == 'reviewed' and route['features'].get('display')
                and (route.get('review', {}).get('fullCourse') or route.get('osmReview', {}).get('fullCourse')), 'Measurement needs a reviewed displayed course')
        return route

    def read_parent(parent, sha):
        require(parent != section_id, 'Invalid parent course')
        return read_course(parent, sha)

    if 'sectionRouteSha256' in measurement:
        require(not any(k in measurement for k in ('components', 'parentSectionId', 'parentSha256', 'interval')),
                'Section distance must identify one complete course')
        route = read_course(section_id, measurement['sectionRouteSha256'])
        points = route['geometry']['coordinates']
    elif 'components' in measurement:
        parts = measurement['components']
        require(isinstance(parts, list) and len(parts) >= 2
                and not any(k in measurement for k in ('parentSectionId', 'parentSha256', 'interval')),
                'Combined distance needs distinct consecutive sections')
        sections = {s['id']: s for s in river['sections']}
        access = sections[section_id]['putInAccessId']
        seen = set()
        points = []
        for part in parts:
            require(isinstance(part, dict), 'Invalid distance component')
            sid = part.get('sectionId')
            route = read_parent(sid, part.get('sha256'))
            leg = sections.get(sid, {})
            require(sid not in seen and leg.get('putInAccessId') == access
                    and not any(leg.get(k) for k in ('accessReview', 'routeReview', 'distanceReview')),
                    'Distance components must follow reviewed access order')
            seen.add(sid)
            access = leg['takeOutAccessId']
            coords = route['geometry']['coordinates']
            require(not points or distance(points[-1], coords[0]) < .01,
                    'Combined distance has a gap between river sections')
            points.extend(coords[1:] if points else coords)
        require(access == sections[section_id]['takeOutAccessId'], 'Combined distance ends at another take-out')
    else:
        route = read_parent(measurement.get('parentSectionId'), measurement.get('parentSha256'))
        points = trim_chain(route['geometry']['coordinates'], measurement.get('interval'))['coordinates']
    return points, sum(distance(a,b) for a,b in zip(points,points[1:])) / 1609.344


def validate(section, root, river=None):
    evidence = section['distanceEvidence'];measurement=evidence.get('measurement')
    if evidence.get('method') == REVIEWED_METHOD:
        require(river is not None, 'Reviewed distance needs a river')
        points, miles = reviewed_line(root, measurement, river, section['id'])
    else:
        points, miles = read_line(root, measurement, section)
    measured = measurement.get('measuredMiles')
    require(type(measured) in (int,float) and math.isfinite(measured) and abs(measured-miles)<.000001, 'Mapped distance measurement is not reproducible')
    require(abs(section['miles']-round(miles,1))<.000001, 'Mileage disagrees with the reviewed map line')
    require(isinstance(measurement.get('reviewNote'),str) and measurement['reviewNote'].strip(), 'Mapped distance review note required')
    for endpoint,point in [('putIn',points[0]),('takeOut',points[-1])]:
        record=evidence.get(endpoint);coords=section.get(endpoint+'Coords')
        require(isinstance(record,dict) and record.get('name')==section[endpoint], 'Mapped distance endpoint name changed')
        require(isinstance(record.get('sourceLocation'),str) and record['sourceLocation'].strip(), 'Mapped distance endpoint source location required')
        require(isinstance(coords,dict), 'Mapped distance requires reviewed access coordinates')
        for axis,lo,hi in [('lat',-90,90),('lon',-180,180)]:
            value=record.get(axis)
            require(type(value) in (int,float) and math.isfinite(value) and lo<=value<=hi, 'Invalid mapped distance endpoint coordinate')
            require(abs(value-coords[axis])<.000001, 'Mapped distance access coordinates changed; re-review required')
        require(distance(point,[record['lon'],record['lat']])<=250, 'Mapped line does not match the named endpoint or downstream order')
