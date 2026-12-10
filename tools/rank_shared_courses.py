"""Rank local map research by sections that can share a downstream access chain.

Run python3 tools/rank_shared_courses.py [--state MN]. Matching stable access
IDs suggests a corridor to review. Use --adjacent to find untraced sections
that could also support new floats upstream, downstream, or across the gap.
Use --max-trip-miles to prioritize shorter itineraries by catalog mileage. Every
actual line join, hazard and shoreline still needs checking. With --review-existing,
also rank older mapped lines where fresh imagery review could unlock new trips.
"""
import argparse
from collections import defaultdict
from heapq import heappop, heappush
import math
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.route_catalog import COURSE_INTERVAL, SHARED_COURSE
from tools.mapped_distance import distance


def component_chain(target, departures, reviewed):
    """Minimize missing traces, then number of legs, for one named trip."""
    start = target['putInAccessId']
    end = target['takeOutAccessId']
    queue = [(0, 0, start, ())]
    visited = set()
    while queue:
        gaps, length, point, legs = heappop(queue)
        if point == end:
            return legs
        if point in visited:
            continue
        visited.add(point)
        for leg in departures[point]:
            sid = leg['id']
            if sid != target['id']:
                heappush(queue, (gaps + (sid not in reviewed), length + 1,
                                 leg['takeOutAccessId'], legs + (sid,)))
    return ()


def rank(catalog, index, state=None):
    visible = defaultdict(set)
    for route in index['routes']:
        if route['features']['display']:
            visible[route['riverId']].add(route['sectionId'])
    result = []
    for river in catalog['rivers']:
        if state and river['state'] != state:
            continue
        reviewed = visible[river['id']]
        sections = {s['id']: s for s in river['sections'] if s.get('mapReleased')
                    and s.get('putInAccessId') and s.get('takeOutAccessId')}
        departures = defaultdict(list)
        for section in sections.values():
            departures[section['putInAccessId']].append(section)
        for sid, section in sections.items():
            if sid in reviewed:
                continue
            legs = component_chain(section, departures, reviewed)
            if len(legs) < 2:
                continue
            missing = [leg for leg in legs if leg not in reviewed]
            result.append(dict(state=river['state'], riverId=river['id'], sectionId=sid,
                               components=legs, missingComponents=missing,
                               planningMileageDifference=round(
                                   sum(sections[k]['miles'] for k in legs) - section['miles'], 2)))
    uses = defaultdict(int)
    for row in result:
        if len(row['missingComponents']) == 1:
            uses[row['riverId'], row['missingComponents'][0]] += 1
    for row in result:
        missing = row['missingComponents']
        row['potentialSectionsWithOneTrace'] = 1 + uses[row['riverId'], missing[0]] if len(missing) == 1 else 0
    return sorted(result, key=lambda row: (len(row['missingComponents']), -row['potentialSectionsWithOneTrace'],
                                           row['state'], row['riverId'], row['sectionId']))


def extensions(station, neighbors, upstream, visited, seam=None):
    """Follow consecutive reviewed lines away from the missing stretch."""
    yield ()
    def walk(station, seam, path, seen):
        for section, coords in neighbors[station]:
            finish = section['putInAccessId' if upstream else 'takeOutAccessId']
            near, far = (coords[-1], coords[0]) if upstream else (coords[0], coords[-1])
            if finish in seen or (seam is not None and distance(seam, near) >= .01):
                continue
            extended = (section,) + path if upstream else path + (section,)
            yield extended
            yield from walk(finish, far, extended, seen | {finish})
    yield from walk(station, seam, (), visited)


def rank_adjacent(catalog, index, route_root, state=None, max_trip_miles=None, review_existing=False):
    """Rank a missing course by the distinct new endpoint pairs one review could serve."""
    reviewed = {(row['riverId'], row['sectionId']): row for row in index['routes']
                if row['features']['display']}
    result = []
    for river in catalog['rivers']:
        rid = river['id']
        if state and river['state'] != state:
            continue
        sections = river['sections']
        known = {(s.get('putInAccessId'), s.get('takeOutAccessId')) for s in sections}
        eligible = [s for s in sections if s.get('mapReleased') and s.get('putInAccessId')
                    and s.get('takeOutAccessId') and not s.get('accessReview')
                    and not s.get('distanceReview') and not s.get('routeReview')
                    and s['putInAccessId'] != s['takeOutAccessId']]
        gaps = [s for s in eligible if (rid, s['id']) not in reviewed]
        existing_lines = {}
        if not gaps and not review_existing:
            continue
        departures = defaultdict(list)
        arrivals = defaultdict(list)
        for leg in eligible:
            entry = reviewed.get((rid, leg['id']))
            if not entry:
                continue
            # A longer chain can join only independently reviewed source sections.
            route = json.loads((route_root / 'routes' / river['state'] / Path(entry['file']).name).read_bytes())
            proof = route.get('review', {}).get('fullCourse') or route.get('osmReview', {}).get('fullCourse')
            coords = route['geometry']['coordinates']
            if route['direction']['method'] in (COURSE_INTERVAL, SHARED_COURSE) or len(coords) < 2:
                continue
            if not proof:
                if review_existing:
                    gaps.append(leg)
                    existing_lines[leg['id']] = coords
                continue
            departures[leg['putInAccessId']].append((leg, coords))
            arrivals[leg['takeOutAccessId']].append((leg, coords))
        for gap in gaps:
            options = defaultdict(list)
            endpoints = {gap['putInAccessId'], gap['takeOutAccessId']}
            current = existing_lines.get(gap['id'])
            left = list(extensions(gap['putInAccessId'], arrivals, True, endpoints, current[0] if current else None))
            right = list(extensions(gap['takeOutAccessId'], departures, False, endpoints, current[-1] if current else None))
            for before in left:
                for after in right:
                    if not before and not after:
                        continue
                    legs = before + (gap,) + after
                    stations = [legs[0]['putInAccessId']] + [leg['takeOutAccessId'] for leg in legs]
                    pair = (stations[0], stations[-1])
                    if pair in known or len(stations) != len(set(stations)):
                        continue
                    miles = sum(leg['miles'] for leg in legs)
                    if max_trip_miles is not None and miles > max_trip_miles:
                        continue
                    options[pair].append([leg['id'] for leg in legs])
            if options:
                result.append(dict(state=river['state'], riverId=rid, sectionId=gap['id'],
                                   planningMiles=gap['miles'], potentialSectionsWithOneTrace=len(options) + (0 if current else 1),
                                   **({'existingDottedPath': bool(current)} if review_existing else {}),
                                   candidateTrips=[dict(putInAccessId=a, takeOutAccessId=z, alternatives=paths)
                                                  for (a, z), paths in sorted(options.items())]))
    return sorted(result, key=lambda row: (-row['potentialSectionsWithOneTrace'], row['planningMiles'],
                                           row['state'], row['riverId'], row['sectionId']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', help='Two-letter state code')
    parser.add_argument('--adjacent', action='store_true', help='Rank new trips unlocked by one gap between imagery-reviewed sections')
    parser.add_argument('--review-existing', action='store_true', help='Also check older dotted paths for new trips sharing their exact endpoints')
    parser.add_argument('--max-trip-miles', type=float, help='Only count adjacent trip combinations within this planning distance')
    args = parser.parse_args()
    if args.review_existing and not args.adjacent:
        parser.error('--review-existing requires --adjacent')
    if args.max_trip_miles is not None and (not args.adjacent or not math.isfinite(args.max_trip_miles)
                                            or args.max_trip_miles <= 0):
        parser.error('--max-trip-miles requires --adjacent and a positive finite distance')
    catalog = json.loads((ROOT / 'public/catalog.json').read_bytes())
    routes = json.loads((ROOT / 'public/routes/index.json').read_bytes())
    state = args.state.upper() if args.state else None
    rows = rank_adjacent(catalog, routes, ROOT / 'catalog', state, args.max_trip_miles, args.review_existing) if args.adjacent else rank(catalog, routes, state)
    print(json.dumps(rows, indent=2))
