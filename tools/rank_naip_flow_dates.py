"""Rank local NAIP scenes covering one river bend by observed daily discharge.

Use an on-river USGS gauge appropriate to the bend. This research command reads
a Planetary Computer NAIP STAC response and saved USGS daily-items responses.
Discharge helps select imagery for inspection. It does not establish navigability.
"""
import argparse
import json
import math
import re
from datetime import date, datetime
from pathlib import Path

try:
    from .imagery_traces import in_ring
except ImportError:
    from imagery_traces import in_ring


def covers(geometry, point):
    polygons = geometry['coordinates']
    if geometry['type'] == 'Polygon':
        polygons = [polygons]
    elif geometry['type'] != 'MultiPolygon':
        return False
    return any(in_ring(point, rings[0]) and not any(in_ring(point, hole) for hole in rings[1:])
               for rings in polygons if rings)


def rank_scenes(acquisitions, daily_responses, station, point):
    observations = {}
    for response in daily_responses:
        if 'features' not in response:
            raise ValueError('USGS daily response is missing its features')
        for feature in response['features']:
            p = feature['properties']
            if (p.get('monitoring_location_id') != station or p.get('parameter_code') != '00060'
                    or p.get('statistic_id') != '00003' or p.get('unit_of_measure') != 'ft^3/s'):
                continue
            try:
                flow = float(p['value'])
                day = date.fromisoformat(p['time']).isoformat()
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(flow) and flow >= 0:
                observations.setdefault(day, set()).add(flow)

    scenes = {}
    for item in acquisitions['features']:
        if item.get('collection') != 'naip' or not covers(item['geometry'], point):
            continue
        # The item ID contains the local acquisition date before any reprocessing date.
        match = re.search(r'_(\d{8})(?:_|$)', item['id'])
        if not match:
            raise ValueError('Missing acquisition date in NAIP item ' + item['id'])
        day = datetime.strptime(match.group(1), '%Y%m%d').date().isoformat()
        scenes.setdefault(day, set()).add(item['id'])

    rows = []
    for day, items in scenes.items():
        values = observations.get(day, set())
        flow = next(iter(values)) if len(values) == 1 else None
        status = 'matched' if flow is not None else 'conflicting readings' if values else 'no reading'
        rows.append(dict(date=day, items=sorted(items), dailyMeanCfs=flow, status=status))
    return sorted(rows, key=lambda row: (row['dailyMeanCfs'] is None,
                                         -(row['dailyMeanCfs'] or 0), row['date']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('acquisitions', type=Path, help='NAIP STAC FeatureCollection')
    parser.add_argument('--point', type=float, nargs=2, metavar=('LONGITUDE', 'LATITUDE'), required=True)
    parser.add_argument('--station', required=True, help='USGS location ID such as USGS-07055660')
    parser.add_argument('--daily', type=Path, nargs='+', required=True, help='Saved USGS daily items JSON files')
    args = parser.parse_args()
    lon, lat = args.point
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        parser.error('Point must be longitude and latitude in decimal degrees')
    rows = rank_scenes(json.loads(args.acquisitions.read_bytes()),
                       (json.loads(p.read_bytes()) for p in args.daily), args.station, (lon, lat))
    print(json.dumps(dict(station=args.station, point=args.point, acquisitions=rows), indent=2))


if __name__ == '__main__':
    main()
