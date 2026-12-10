"""Render native-pixel review sheets for an imagery trace. Requires Pillow.

Example: python3 -m tools.render_trace_review SOURCE PUT_IN_FRAME TAKE_OUT_FRAME OUTPUT
Each frame argument is the saved stage_naip_frame receipt. The result is an
unapproved image list for manual review, including each plotted endpoint.
Vegetation screening lists stretches worth enlarging on natural-colour imagery.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw

from tools.imagery_traces import digest, point_in_frame, raster_pixel, reconstruct_trace

ROOT = Path(__file__).resolve().parents[1]


def intersects_crop(a, b, crop):
    """Clip the segment's parameter interval to the two pixel ranges."""
    lo, hi = 0.0, 1.0
    for start, end, lower, upper in zip(a, b, crop[:2], crop[2:]):
        delta = end - start
        if delta == 0:
            if not lower <= start <= upper:
                return False
        else:
            t0, t1 = sorted(((lower - start) / delta, (upper - start) / delta))
            lo, hi = max(lo, t0), min(hi, t1)
    return lo <= hi


def vegetation_spans(image, points):
    """Find sustained green-dominant samples on the line for a closer look.

    Algae, water colour or canopy overhang may also trigger this screen. A clear
    result cannot establish open water. The operator still reviews the full path.
    """
    spans = []
    run = []
    for segment, (a, b) in enumerate(zip(points, points[1:])):
        steps = max(1, math.ceil(math.dist(a, b) / 3))
        for i in range(steps):
            x, y = [round(start + (end-start)*i/steps) for start, end in zip(a, b)]
            x = min(image.width-1, max(0, x))
            y = min(image.height-1, max(0, y))
            r, g, blue = image.getpixel((x, y))
            if g > 45 and g > 1.09*r and g > 1.15*blue:
                run.append((segment, x, y))
            else:
                if len(run) >= 3:
                    spans.append([run[0], run[-1]])
                run = []
    if len(run) >= 3:
        spans.append([run[0], run[-1]])
    return spans


def render(source, endpoints, section, folder, root=ROOT):
    folder = folder.resolve()
    folder.relative_to((root / 'research').resolve())
    geometry = reconstruct_trace(source, root)
    geometry_hash = digest(geometry)
    folder.mkdir(parents=True, exist_ok=True)
    frames = {frame['id']: frame for frame in source['frames']}
    images = []
    flags = []

    def save_image(image, name, frame, **fields):
        file = folder / (name + '.jpg')
        image.save(file, quality=94)
        images.append(dict(id=name, file=str(file.relative_to(root)),
                           imageSha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                           sourceFrameSha256=frame['sha256'], geometrySha256=geometry_hash,
                           reviewed=False, **fields))

    for number, part in enumerate(source['fragments'], 1):
        frame = frames[part['frameId']]
        with Image.open(root / frame['file']) as native:
            image = native.convert('RGB')
        pixels = [tuple(p) for p in part['pixels']]
        for first, last in vegetation_spans(image, pixels):
            flags.append(dict(frameId=frame['id'], fragmentId=part['id'], firstSegment=first[0],
                              lastSegment=last[0], firstPixel=first[1:], lastPixel=last[1:]))
        ImageDraw.Draw(image).line(pixels, fill='#2be6ff', width=2)
        for y in range(0, image.height, 640):
            for x in range(0, image.width, 900):
                crop = [max(0, x - 20), max(0, y - 20), min(image.width, x + 920), min(image.height, y + 660)]
                if any(intersects_crop(a, b, crop) for a, b in zip(pixels, pixels[1:])):
                    save_image(image.crop(crop), f'course-{number}-{x}-{y}', frame, kind='course-overlay',
                               fragmentId=part['id'], sourceCrop=crop)

    for side, endpoint in [('putIn', 0), ('takeOut', -1)]:
        frame = endpoints[side]
        at_turnaround = side == 'putIn' and 'outAndBack' in section
        location = section['outAndBack'] if at_turnaround else section[side + 'Coords']
        name = location['name'] if at_turnaround else section[side]
        access_id = None if at_turnaround else section[side + 'AccessId']
        xy = [location[key] for key in ('lon', 'lat')]
        if not all(point_in_frame(p, frame) for p in (xy, geometry['coordinates'][endpoint])):
            raise ValueError(f'{side} frame must include the route endpoint and the access pin')
        with Image.open(root / frame['file']) as native:
            image = native.convert('RGB')
        draw = ImageDraw.Draw(image)
        draw.line([raster_pixel(frame, p) for p in geometry['coordinates']], fill='#2be6ff', width=3)
        x, y = raster_pixel(frame, xy)
        draw.ellipse((x-7, y-7, x+7, y+7), outline='#ff48ab', width=3)
        save_image(image, side, frame, kind='endpoint', side=side, nativeFrame=frame,
                   accessId=access_id, snapshot=dict(name=name, lon=xy[0], lat=xy[1]))
    screening = dict(geometrySha256=geometry_hash, method='natural-colour-green-run-v1', spans=flags,
                     note='Review aid only. A flag can be overhanging canopy or water colour. Inspect all course panels.')
    (folder / 'vegetation-screen.json').write_text(json.dumps(screening, indent=2) + '\n')
    (folder / 'imagery.json').write_text(json.dumps(images, indent=2) + '\n')
    return images


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('source', 'put_in_frame', 'take_out_frame', 'output'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    source = json.loads(args.source.read_bytes())
    catalog = json.loads((ROOT / 'public/catalog.json').read_bytes())
    river = next(r for r in catalog['rivers'] if r['id'] == source['riverId'] and r['state'] == source['state'])
    section = next(s for s in river['sections'] if s['id'] == source['sectionId'])
    endpoints = {k: json.loads(p.read_bytes())['frame'] for k, p in [('putIn', args.put_in_frame), ('takeOut', args.take_out_frame)]}
    print(len(render(source, endpoints, section, args.output)), 'images ready for visual review')
