#!/usr/bin/env python3
"""Compare a local branch-inventory.json to USGS downstream-main connectivity.

Run with the inventory path as the sole argument. The comparison and cached
agency responses go beside it under usgs-mainstem-review/. Reruns use those
responses offline. Use --refresh to check for a newer agency snapshot.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

SERVICE = 'https://hydro.nationalmap.gov/arcgis/rest/services/NHDPlus_HR/MapServer/3/query'
RESEARCH = Path(__file__).resolve().parents[1] / 'research'


def write_atomic(path, payload):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(payload)
            output.flush()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def source_rows(payload, identifiers):
    if ('features' not in payload or payload.get('error') or payload.get('exceededTransferLimit')):
        raise ValueError('Incomplete USGS query response')
    rows = [feature['attributes'] for feature in payload['features']]
    ids = [row['permanent_identifier'] for row in rows]
    if len(set(ids)) != len(ids) or not set(ids).issubset(identifiers):
        raise ValueError('Returned USGS identifiers differ from the request')
    return rows


def main_chain(rows, start, end):
    by_sequence = {}
    for identifier, row in rows.items():
        seq = row.get('hydroseq')
        if seq is None or seq == 0:
            continue
        if seq in by_sequence:
            raise ValueError('Two source reaches share a hydraulic sequence')
        by_sequence[seq] = identifier
    chain, seen = [], set()
    current = start
    while current in rows:
        if current in seen:
            return chain, 'USGS downstream links contain a cycle'
        seen.add(current)
        chain.append(current)
        if current == end:
            return chain, None
        current = by_sequence.get(rows[current].get('dnhydroseq'))
    return chain, 'The available downstream links do not connect both endpoint reaches'


def fetch_response(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=40) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (TimeoutError, URLError):
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def compare(inventory, refresh):
    if not inventory.is_file() or RESEARCH.resolve() not in inventory.resolve().parents:
        raise ValueError('Select a local research branch inventory')
    raw = inventory.read_bytes()
    data = json.loads(raw)
    identifiers = sorted(set(data['viableEdges']))
    out = inventory.parent / 'usgs-mainstem-review'
    out.mkdir(exist_ok=True)
    rows, sources = {}, []
    for offset in range(0, len(identifiers), 30):
        group = identifiers[offset:offset + 30]
        literals = ','.join("'" + key.replace("'", "''") + "'" for key in group)
        url = SERVICE + '?' + urlencode(dict(
            f='json', where='permanent_identifier IN (' + literals + ')',
            outFields='permanent_identifier,hydroseq,dnhydroseq,divergence',
            returnGeometry='false'))
        name = hashlib.sha256(url.encode()).hexdigest()[:24]
        if refresh or not (out / (name + '.json')).is_file():
            payload = fetch_response(url)
            source_rows(json.loads(payload), group)
            checksum = hashlib.sha256(payload).hexdigest()
            blob = out / (checksum + '.json')
            if not blob.exists():
                write_atomic(blob, payload)
            source = dict(url=url, file=blob.name, sha256=checksum,
                          retrievedAt=datetime.now(timezone.utc).isoformat())
            write_atomic(out / (name + '.json'), json.dumps(source, indent=2).encode())
        source = json.loads((out / (name + '.json')).read_bytes())
        payload = (out / source['file']).read_bytes()
        if source['url'] != url or hashlib.sha256(payload).hexdigest() != source['sha256']:
            raise ValueError('Cached USGS response does not match its receipt')
        rows.update((r['permanent_identifier'], r) for r in source_rows(json.loads(payload), group))
        sources.append(source)

    path, issue = main_chain(rows, data['putIn']['featureId'], data['takeOut']['featureId'])
    traversed = set(path)
    branches = [dict(node=b['node'], choices=b['choices'],
                     alongTracedChain=[key for key in b['choices'] if key in traversed],
                     usgsDivergence={key: rows.get(key, {}).get('divergence') for key in b['choices']})
                for b in data['branches']]
    report = dict(riverId=data['riverId'], sectionId=data['sectionId'],
                  sourceInventory=inventory.name, inventorySha256=hashlib.sha256(raw).hexdigest(),
                  sources=sources, missingIds=sorted(set(identifiers) - rows.keys()),
                  connected=issue is None, issue=issue, downstreamChain=path, junctions=branches,
                  note='Compare each modeled branch to dated imagery before drawing a visitor map.')
    write_atomic(out / 'comparison.json', (json.dumps(report, indent=2) + '\n').encode())
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inventory', type=Path)
    parser.add_argument('--refresh', action='store_true')
    args = parser.parse_args()
    result = compare(args.inventory, args.refresh)
    print(result['sectionId'], result['issue'] or 'connected',
          len(result['downstreamChain']), 'reaches,', len(result['junctions']), 'forks')
