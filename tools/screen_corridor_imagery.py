"""Overlay candidate routes and access pins on the same dated aerials for review.

Run python -m tools.screen_corridor_imagery PATH/TO/frame-plan.json
Paths in sourceSegments identify research candidates beside the corridor folder.
Requires Pillow. This writes research files only.
"""
import argparse
import hashlib
import json
import math
from itertools import groupby
from datetime import date
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from tools.imagery_traces import PROVIDERS, point_in_frame, validate_frame
from tools.render_trace_review import raster_pixel, vegetation_spans

ROOT = Path(__file__).resolve().parents[1]


def reference(path):
    return dict(file=str(path.relative_to(ROOT)), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def imagery_mask(image):
    """A uniformly black patch on an orthophoto cannot establish channel coverage."""
    red, green, blue = image.convert('RGB').split()
    brightest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    return brightest.filter(ImageFilter.MaxFilter(5))


def segment_has_imagery(mask, start, end):
    """Sample the original pixels along the segment, including both ends."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    steps = max(1, math.ceil(max(abs(dx), abs(dy))))
    for step in range(steps + 1):
        x = round(start[0] + dx * step / steps)
        y = round(start[1] + dy * step / steps)
        if not (0 <= x < mask.width and 0 <= y < mask.height) or mask.getpixel((x, y)) == 0:
            return False
    return True


def screen(plan_file):
    plan_file = plan_file.resolve()
    plan_file.relative_to((ROOT / 'research').resolve())
    folder = plan_file.parent
    plan = json.loads(plan_file.read_bytes())
    sections = {}
    for sid in plan['sourceSegments']:
        path = folder.parent / sid / 'candidate.json'
        path.resolve().relative_to((ROOT / 'research').resolve())
        course = json.loads(path.read_bytes())
        if course['sectionId'] != sid:
            raise ValueError(f'Course identity mismatch for {sid}')
        source = reference(path)
        if 'sourceCandidates' in plan and plan['sourceCandidates'].get(sid) != source:
            raise ValueError(f'Candidate has changed since frame planning: {sid}')
        sections[sid] = dict(course=course, source=source, covered=set(), seen=set())
    frames = []
    for entry in plan['frames']:
        path = folder / entry['id'] / 'frame.json'
        path.resolve().relative_to(folder)
        frame = json.loads(path.read_bytes())['frame']
        if frame['id'] != entry['id']:
            raise ValueError(f'Frame identity mismatch for {path}')
        validate_frame(frame, PROVIDERS['usgs-naip-v1'], ROOT, date.fromisoformat(plan['checkedOn']))
        image = Image.open(ROOT / frame['file']).convert('RGB')
        mask = imagery_mask(image)
        overlay = image.copy()
        draw = ImageDraw.Draw(overlay)
        labels = {}
        onscreen = {}
        flags = {}
        blank_segments = {}
        for i, (sid, data) in enumerate(sections.items()):
            course = data['course']
            coordinates = course['geometry']['coordinates']
            pixels = [raster_pixel(frame, p) for p in coordinates]
            draw.line(pixels,
                      fill=['#29ddff', '#fa8358', '#de6beb'][i % 3], width=2)
            segments = [j for j, (a, b) in enumerate(zip(coordinates, coordinates[1:]))
                        if point_in_frame(a, frame) and point_in_frame(b, frame)]
            visible = [j for j in segments if segment_has_imagery(mask, pixels[j], pixels[j + 1])]
            data['covered'].update(visible)
            blank_segments[sid] = sorted(set(segments) - set(visible))
            onscreen[sid] = segments
            flags[sid] = []
            # Evaluate consecutive in-frame segments against the original pixels.
            # A course may exit and re-enter a frame around different bends.
            for _, run in groupby(enumerate(visible), key=lambda pair: pair[1] - pair[0]):
                indices = [index for _, index in run]
                start = indices[0]
                for first, last in vegetation_spans(image, pixels[start:indices[-1] + 2]):
                    flags[sid].append(dict(startSegment=start + first[0], endSegment=start + last[0],
                                           startPixel=first[1:], endPixel=last[1:]))
            for side in ('putIn', 'takeOut'):
                access = course[side]
                point = (access['lon'], access['lat'])
                pixel = raster_pixel(frame, point)
                if point_in_frame(point, frame) and segment_has_imagery(mask, pixel, pixel):
                    labels[point] = access['name']
                    data['seen'].add(side)
        for point, name in labels.items():
            x, y = raster_pixel(frame, point)
            draw.ellipse((x-5, y-5, x+5, y+5), outline='#ff69d2', width=3)
            draw.text((x+7, y+7), name, fill='white', stroke_width=2, stroke_fill='black')
        path = folder / (frame['id'] + '-candidate-screen.jpg')
        overlay.save(path, quality=94)
        frames.append(dict(frame=entry['id'], image=reference(path), native=reference(ROOT / frame['file']),
                           dates=frame['photoDates'], containedSegments=onscreen, blankSegments=blank_segments, vegetationSpans=flags))
    results = {}
    for sid, data in sections.items():
        count = len(data['course']['geometry']['coordinates']) - 1
        results[sid] = dict(candidate=data['source'], segments=count,
                            uncoveredSegments=sorted(set(range(count)) - data['covered']),
                            missingEndpoints=sorted({'putIn','takeOut'} - data['seen']))
    report = dict(status='research-only', framePlan=reference(plan_file), frames=frames, sections=results)
    (folder / 'corridor-screen.json').write_text(json.dumps(report, indent=2) + '\n')
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    for section, result in screen(parser.parse_args().plan).items():
        print(section, result['segments'], 'segments;', len(result['uncoveredSegments']),
              'uncovered;', 'missing access frames:', result['missingEndpoints'])
