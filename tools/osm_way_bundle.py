"""Reconstruct a course from separately saved native OSM full-way responses.

No network access, XML synthesis, snapping, interpolation or approval happens here.
Each original response keeps its own URL, version and byte hash.
"""
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

try:
    from tools.osm_courses import osm_source, source_chain, require
except ModuleNotFoundError:
    from osm_courses import osm_source, source_chain, require

KIND = 'osm-native-full-way-bundle-v1'


def bundle_chain(raw, parts, root, source_url):
    require(root is not None, 'Full-way bundle needs its local research root')
    require(isinstance(raw, bytes) and len(raw) <= 1_000_000, 'Invalid full-way bundle size')
    try:
        bundle = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ValueError('Invalid full-way bundle JSON')
    require(isinstance(bundle, dict) and set(bundle) == {'version', 'type', 'ways'}
            and type(bundle['version']) is int and bundle['version'] == 1 and bundle['type'] == KIND,
            'Invalid full-way bundle format')
    require(isinstance(parts, list) and 1 <= len(parts) <= 1000, 'Full-way source parts required')
    require(all(isinstance(p, dict) and isinstance(p.get('wayId'), str) for p in parts),
            'Invalid full-way source parts')
    ids = [p['wayId'] for p in parts]
    rows = bundle['ways']
    require(len(ids) == len(set(ids)) and isinstance(rows, list) and len(rows) == len(ids),
            'Full-way bundle needs one response per selected way')
    research = (Path(root) / 'research').resolve()
    chain, refs, seen = [], [], set()
    total_bytes = 0
    for part, row in zip(parts, rows):
        require(isinstance(row, dict) and set(row) == {'wayId', 'wayVersion', 'url', 'file', 'sha256'},
                'Invalid full-way response receipt')
        key = part['wayId']
        require(key.isascii() and key.isdigit() and row['wayId'] == key
                and type(row['wayVersion']) is int and row['wayVersion'] == part.get('wayVersion'),
                'Full-way receipt differs from selected way/version')
        url = 'https://api.openstreetmap.org/api/0.6/way/' + key + '/full'
        require(row['url'] == url, 'Full-way receipt needs its exact native API URL')
        if not refs:
            require(source_url == url, 'Bundle source URL must identify its first native response')
        name = row['file']
        require(isinstance(name, str) and name.startswith('research/') and '..' not in Path(name).parts,
                'Full-way response must be saved under research')
        path = (Path(root) / name).resolve()
        require(path.is_relative_to(research) and path.is_file(), 'Full-way response missing or outside research')
        data = path.read_bytes()
        total_bytes += len(data)
        require(total_bytes <= 64_000_000, 'Full-way bundle responses are too large')
        require(hashlib.sha256(data).hexdigest() == row['sha256'], 'Full-way response bytes changed')
        nodes, ways = osm_source(data)
        tree = ET.fromstring(data)
        require(len(tree.findall('way')) == 1 and not tree.findall('relation') and set(ways) == {key},
                'Full-way response must contain exactly the requested river way')
        way = ways[key]
        require(set(nodes) == set(way['nodes']), 'Full-way response contains unrelated or missing nodes')
        points = source_chain(data, [part])
        selected = way['nodes'][part['fromNodeIndex']:part['toNodeIndex'] + 1]
        if refs:
            require(refs[-1] == selected[0] and chain[-1] == points[0],
                    'Full-way responses cannot invent or move a shared-node connector')
            selected, points = selected[1:], points[1:]
        require(not seen.intersection(selected) and len(selected) == len(set(selected)),
                'Full-way source path contains a node loop')
        refs.extend(selected)
        chain.extend(points)
        seen.update(selected)
    return chain
