"""Find crossing or retraced segments in local dotted paths for aerial review.

Run with the GIS research environment (Shapely 2):
python tools/screen_course_backtracks.py --output /tmp/floateta-course-crossings.json
An optional --line input screens a single candidate GeoJSON before catalog integration.
"""

import argparse
import hashlib
import json
from pathlib import Path

from shapely.geometry import LineString
from shapely.strtree import STRtree


def crossings(coordinates):
    """Return segment indexes into the original geometry, ignoring repeated vertices."""
    segments = []
    indexes = []
    clean = [coordinates[0]] if coordinates else []
    for i, point in enumerate(coordinates[1:]):
        if point != clean[-1]:
            segments.append((clean[-1], point))
            indexes.append(i)
            clean.append(point)
    if len(clean) < 2 or (clean[0] != clean[-1] and LineString(clean).is_simple):
        return []
    lines = [LineString(pair) for pair in segments]
    tree = STRtree(lines)
    hits = []
    for i, line in enumerate(lines):
        for j in sorted(map(int, tree.query(line, predicate='intersects'))):
            if j <= i:
                continue
            common = line.intersection(lines[j])
            if j == i + 1 and common.geom_type == 'Point':
                continue
            p = common.representative_point()
            hits.append(dict(segments=[indexes[i], indexes[j]],
                             kind='retraced' if common.length > 0 else 'crossing',
                             lon=round(p.x, 7), lat=round(p.y, 7)))
    return hits


def scan(index_path):
    index = json.loads(index_path.read_bytes())
    public = index_path.parent.parent
    findings = []
    total = 0
    for row in index['routes']:
        if not row['features']['display']:
            continue
        data = json.loads((public / row['file']).read_bytes())
        found = crossings(data['geometry']['coordinates'])
        total += 1
        if found:
            findings.append(dict(state=row['state'], riverId=row['riverId'],
                                 sectionId=row['sectionId'], intersections=found))
    return dict(screened=total, flagged=len(findings), sections=findings,
                routeIndexSha256=hashlib.sha256(index_path.read_bytes()).hexdigest(),
                note='Inspect flagged locations against imagery. A crossing is a review lead, not proof that an access point or route is wrong.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--index', type=Path, default=Path(__file__).resolve().parents[1] / 'public/routes/index.json')
    group.add_argument('--line', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.line:
        data = json.loads(args.line.read_bytes())
        geom = data.get('geometry', data)
        if geom['type'] != 'LineString':
            parser.error('--line expects a GeoJSON LineString or a LineString feature')
        result = dict(file=str(args.line), intersections=crossings(geom['coordinates']))
    else:
        result = scan(args.index)
    output = json.dumps(result, indent=2) + '\n'
    if args.output:
        args.output.write_text(output)
    else:
        print(output, end='')
