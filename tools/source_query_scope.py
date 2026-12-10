"""Evidence-backed discovery extents and immutable hydrography snapshots.

An extraction envelope is not a channel selection, access verification or
route approval. Existing default extents retain their previous meaning.
"""
import hashlib
import json
import math
from pathlib import Path


def query_scope(river, stream, names, root):
    points = [s[k] for s in river['sections'] for k in ('putInCoords', 'takeOutCoords') if k in s]
    if not points:
        raise ValueError('No mapped endpoints')
    bounds = [min(p['lon'] for p in points) - .06, min(p['lat'] for p in points) - .06,
              max(p['lon'] for p in points) + .06, max(p['lat'] for p in points) + .06]
    review = stream.get('queryCoverage')
    if review is not None:
        if not isinstance(review, dict) or set(review) != {'bounds', 'evidenceFile', 'sha256', 'reason'}:
            raise ValueError('Query coverage needs explicit bounds, evidence and a reason')
        bounds = review['bounds']
        if (not isinstance(bounds, list) or len(bounds) != 4
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in bounds)
                or not (-180 <= bounds[0] < bounds[2] <= 180 and -85 <= bounds[1] < bounds[3] <= 85)):
            raise ValueError('Invalid query coverage bounds')
        if not isinstance(review['reason'], str) or not review['reason'].strip():
            raise ValueError('Query coverage needs a review reason')
        name = review['evidenceFile']
        if not isinstance(name, str) or not name.startswith('research/') or '..' in Path(name).parts:
            raise ValueError('Query coverage evidence must be under research')
        path = (Path(root) / name).resolve()
        if not path.is_relative_to((Path(root) / 'research').resolve()) or not path.is_file():
            raise ValueError('Query coverage evidence missing or outside research')
        raw = path.read_bytes()
        if len(raw) > 10_000_000 or hashlib.sha256(raw).hexdigest() != review['sha256']:
            raise ValueError('Query coverage evidence changed')
        payload = json.loads(raw)
        geometry = payload.get('geometry') if isinstance(payload, dict) else None
        coords = geometry.get('coordinates') if isinstance(geometry, dict) else None
        if (not isinstance(geometry, dict) or geometry.get('type') != 'LineString'
                or not isinstance(coords, list) or not 2 <= len(coords) <= 20000
                or any(not isinstance(p, list) or len(p) != 2
                       or any(type(v) not in (int, float) or not math.isfinite(v) for v in p) for p in coords)):
            raise ValueError('Query coverage needs saved LineString course evidence')
        if any(not (bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]) for x, y in coords):
            raise ValueError('Query coverage cuts off its evidenced river course')
        if any(not (bounds[0] <= p['lon'] <= bounds[2] and bounds[1] <= p['lat'] <= bounds[3]) for p in points):
            raise ValueError('Query coverage excludes an access endpoint')
    scope = dict(riverName=stream['riverName'], bounds=','.join(str(v) for v in bounds))
    if len(names) > 1:
        scope['riverNames'] = names
    if review is not None:
        scope['coverageReview'] = {k: review[k] for k in ('evidenceFile', 'sha256', 'reason')}
    return scope


def cached_source(folder, river_id, policy, scope):
    """Prefer the newest matching saved version, retaining every older source."""
    base = Path(folder) / (river_id + '.json')
    paths = [base] if base.exists() else []
    for path in Path(folder).glob(river_id + '-*.json'):
        suffix = path.stem[len(river_id) + 1:]
        if len(suffix) == 16 and all(c in '0123456789abcdef' for c in suffix):
            paths.append(path)
    matches = []
    for path in paths:
        raw = path.read_bytes()
        if path != base and path.stem != river_id + '-' + hashlib.sha256(raw).hexdigest()[:16]:
            raise ValueError('Versioned source filename does not match its content hash')
        payload = json.loads(raw)
        if payload.get('queryPolicy') == policy and payload.get('queryScope') == scope:
            matches.append((payload.get('checkedOn', ''), path.stat().st_mtime_ns, path, payload))
    if not matches:
        return None
    _, _, path, payload = max(matches, key=lambda row: row[:2])
    return path, payload


def save_source(folder, river_id, payload):
    """Never overwrite an older snapshot that an approved route may reference."""
    raw = (json.dumps(payload, separators=(',', ':')) + '\n').encode()
    path = Path(folder) / (river_id + '.json')
    if path.exists() and path.read_bytes() != raw:
        path = Path(folder) / (river_id + '-' + hashlib.sha256(raw).hexdigest()[:16] + '.json')
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError('Source snapshot hash collision')
    else:
        with path.open('xb') as out:
            out.write(raw)
    return path
