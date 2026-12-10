"""Plan aligned NAIP frames for a river course shared by several sections.

Run python -m tools.plan_corridor_frames RESEARCH_FOLDER LONGEST_SECTION [OTHER_SECTION ...]
The parent of RESEARCH_FOLDER contains one candidate.json per section directory.
The longest section supplies the course. Overlapping sections can use the same
native images with screen_corridor_imagery. For adjacent sections, pass
--connected and list them in downstream order. This tool works locally.
"""
import argparse
from datetime import date
import json
import math
from pathlib import Path

from tools.screen_corridor_imagery import ROOT, reference


def mercator(point):
    lon, lat = map(math.radians, point)
    return 6378137 * lon, 6378137 * math.asinh(math.tan(lat))


def plan(folder, sections, resolution=5, connected=False):
    folder = folder.resolve()
    folder.relative_to((ROOT / 'research').resolve())
    width, height = 1920, 1280
    # Leave space around joins for shore markers and matching the next frame.
    margin = 80 * resolution
    sources = {}
    for sid in sections:
        path = (folder.parent / sid / 'candidate.json').resolve()
        path.relative_to(folder.parent)
        data = json.loads(path.read_bytes())
        if data['sectionId'] != sid:
            raise ValueError(f'Section ID differs in {path}')
        sources[sid] = (data, reference(path))
    guide = sources[sections[0]][0]
    if any((d['state'], d['riverId']) != (guide['state'], guide['riverId']) for d, _ in sources.values()):
        raise ValueError('All sections must belong to the same river and state')
    coordinates = list(guide['geometry']['coordinates'])
    if connected:
        for sid in sections[1:]:
            reach = sources[sid][0]['geometry']['coordinates']
            if len(reach) < 2 or not coordinates or coordinates[-1] != reach[0]:
                raise ValueError(f'{sid} must start at the preceding course endpoint')
            coordinates.extend(reach[1:])
    points = [mercator(p) for p in coordinates]
    if len(points) < 2:
        raise ValueError('The guide needs at least two vertices')
    frames = []
    start = 0
    while start < len(points)-1:
        x0, y0 = x1, y1 = points[start]
        end = start
        for x, y in points[start+1:]:
            xmin, xmax = min(x0, x), max(x1, x)
            ymin, ymax = min(y0, y), max(y1, y)
            if xmax-xmin > width*resolution-2*margin or ymax-ymin > height*resolution-2*margin:
                break
            x0, x1, y0, y1 = xmin, xmax, ymin, ymax
            end += 1
        if end == start:
            raise ValueError(f'Guide segment {start} is too long for one frame')
        left = math.floor(((x0+x1)/2-width*resolution/2)/resolution)*resolution
        top = math.ceil(((y0+y1)/2+height*resolution/2)/resolution)*resolution
        frames.append(dict(id=f'frame-{len(frames)+1}', start=start, end=end,
                           bounds=[left, top-height*resolution, left+width*resolution, top]))
        start = end
    data = dict(width=width, height=height, resolution3857=resolution, frames=frames,
                sourceSegments=sections, sourceCandidates={key: ref for key, (_, ref) in sources.items()},
                checkedOn=date.today().isoformat())
    if connected:
        data['guideMode'] = 'connected-sections'
    folder.mkdir(exist_ok=True)
    output = folder / 'frame-plan.json'
    if output.exists():
        existing = json.loads(output.read_bytes())
        if {k:v for k,v in existing.items() if k!='checkedOn'} != {k:v for k,v in data.items() if k!='checkedOn'}:
            raise ValueError('Existing frame plan differs. Use a fresh research folder.')
    else:
        output.write_text(json.dumps(data, indent=2)+'\n')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('sections', nargs='+')
    parser.add_argument('--resolution', type=int, choices=range(1,11), default=5)
    parser.add_argument('--connected', action='store_true')
    args = parser.parse_args()
    print(plan(args.folder, args.sections, args.resolution, args.connected))
