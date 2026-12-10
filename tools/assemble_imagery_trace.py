"""Bind a downstream GeoJSON line to dated native imagery for local review.

Run python -m tools.assemble_imagery_trace LINE OUTPUT --state AR --river R
--section S --frames FOLDER [FOLDER ...]. Folders contain stage_naip_frame
receipts. The resulting research source can be used by render_trace_review.
A gap reports the location of the first uncovered segment.
"""
import argparse
from datetime import date
import hashlib
import json
import math
from pathlib import Path

from tools.imagery_traces import KIND, distance, raster_pixel, reconstruct_trace

ROOT = Path(__file__).resolve().parents[1]


def clipped_interval(a, b, width, height):
    """Return the part of one line segment inside the native pixel centres."""
    start, end = 0., 1.
    for x, y, maximum in zip(a, b, (width - 1, height - 1)):
        if x == y:
            if x < 0 or x > maximum:
                return None
            continue
        low, high = sorted((-x / (y-x), (maximum-x) / (y-x)))
        start, end = max(start, low), min(end, high)
        if start >= end:
            return None
    return start, end


def frame_fragments(points, frames):
    """Split at image boundaries while retaining every bend and shared seam."""
    parts = []
    for index, (a, b) in enumerate(zip(points, points[1:])):
        spans = []
        for frame in frames:
            p, q = raster_pixel(frame, a), raster_pixel(frame, b)
            span = clipped_interval(p, q, frame['width'], frame['height'])
            if span:
                spans.append((*span, frame['id'], p, q))
        current = 0.
        length = distance(a, b)
        if length <= .001:
            raise ValueError(f'Duplicate or submillimetre vertices near {a}')
        while current < 1:
            available = [span for span in spans if span[0] <= current < span[1]]
            if not available:
                raise ValueError(f'Imagery gap on edge {index+1} at fraction {current:.4f} between {a} and {b}')
            # Prefer the current image when it can finish the edge.
            previous = parts[-1]['frameId'] if parts else None
            _, end, frame_id, p, q = max(available, key=lambda v: (v[1], v[2] == previous, v[2]))
            def pixel(t):
                return [x + t*(y-x) for x, y in zip(p, q)]
            if previous != frame_id:
                parts.append(dict(id=f'fragment-{len(parts)+1}', frameId=frame_id, pixels=[pixel(current)]))
            steps = max(1, math.ceil(length*(end-current)/150))
            for step in range(1, steps+1):
                parts[-1]['pixels'].append(pixel(current + (end-current)*step/steps))
            current = end
    return parts


def assemble(line, output, state, river, section, folders):
    research = (ROOT / 'research').resolve()
    for path in [line, output, *folders]:
        path.resolve().relative_to(research)
    geometry = json.loads(line.read_bytes())
    geometry = geometry.get('geometry', geometry)
    if geometry['type'] != 'LineString' or len(geometry['coordinates']) < 2:
        raise ValueError('Supply a downstream GeoJSON LineString')
    frames = {}
    for folder in folders:
        for path in sorted(folder.rglob('frame.json')):
            receipt = json.loads(path.read_bytes())
            if receipt.get('state') != state or receipt.get('providerId') != 'usgs-naip-v1':
                continue
            frame = dict(receipt['frame'])
            identity = hashlib.sha256(frame['url'].encode()).hexdigest()
            frame['id'] = f'naip-{identity[:16]}'
            frames[identity] = frame
    parts = frame_fragments(geometry['coordinates'], list(frames.values()))
    used = {part['frameId'] for part in parts}
    source = dict(version=1, kind=KIND, providerId='usgs-naip-v1', state=state,
                  checkedOn=date.today().isoformat(), riverId=river, sectionId=section,
                  frames=[f for f in frames.values() if f['id'] in used], fragments=parts,
                  guideMaterials=[dict(file=str(line.resolve().relative_to(ROOT)),
                                       sha256=hashlib.sha256(line.read_bytes()).hexdigest())])
    reconstruct_trace(source, ROOT)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(source, indent=2)+'\n')
    return len(used), len(parts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('line', type=Path)
    parser.add_argument('output', type=Path)
    for name in ('state', 'river', 'section'):
        parser.add_argument('--'+name, required=True)
    parser.add_argument('--frames', type=Path, nargs='+', required=True)
    args = parser.parse_args()
    count, parts = assemble(args.line, args.output, args.state, args.river, args.section, args.frames)
    print(f'{count} native images cover {parts} trace fragments')
