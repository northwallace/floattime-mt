"""Fetch the green, near-infrared and red bands for an existing dated NAIP frame.

Run python -m tools.stage_naip_infrared research/.../frame.json [more frame.json ...].
The output stays beside the original frame in research/. It helps distinguish water
from shaded trees. Bridge clearance, water depth and access still need other evidence.
"""
import argparse
import hashlib
import json
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import urlopen

from PIL import Image

from tools.imagery_traces import PROVIDERS, validate_frame

ROOT = Path(__file__).resolve().parents[1]
BANDS = ['green', 'near-infrared', 'red']


def fetch(url):
    with urlopen(url, timeout=45) as response:
        return response.read()


def comparison_url(frame):
    parsed = urlsplit(frame['url'])
    params = dict(parse_qsl(parsed.query))
    params.update(bandIds='1,3,0', format='png24', renderingRule='{"rasterFunction":"None"}')
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(sorted(params.items())), ''))


def verify(frame, url, export, image):
    expected = urlsplit(comparison_url(frame))
    actual = urlsplit(url)
    if (actual.scheme, actual.netloc, actual.path, parse_qs(actual.query)) != (
            expected.scheme, expected.netloc, expected.path, parse_qs(expected.query)):
        raise ValueError('Comparison must retain the native extent and locked NAIP raster IDs')
    if export.get('extent') != frame['actualExtent'] or (export.get('width'), export.get('height')) != (
            frame['width'], frame['height']):
        raise ValueError('Infrared export differs from the native frame')
    with Image.open(BytesIO(image)) as raster:
        if raster.format != 'PNG' or raster.mode != 'RGB' or raster.size != (frame['width'], frame['height']):
            raise ValueError('Expected a full-resolution three-band PNG')
        raster.verify()


def stage(path):
    path = path.resolve()
    path.relative_to((ROOT / 'research').resolve())
    data = json.loads(path.read_bytes())
    if data['providerId'] != 'usgs-naip-v1':
        raise ValueError('Expected an archived USGS NAIP frame')
    frame = data['frame']
    validate_frame(frame, PROVIDERS[data['providerId']], ROOT, date.fromisoformat(data['checkedOn']))
    folder = path.parent / 'infrared'
    receipt = folder / 'receipt.json'
    target = folder / 'green-nir-red.png'
    if receipt.exists():
        existing = json.loads(receipt.read_bytes())
        image = target.read_bytes()
        verify(frame, existing['request'], json.loads((folder / 'export.json').read_bytes()), image)
        if (existing['sourceSha256'] != frame['sha256'] or existing['bandOrder'] != BANDS
                or existing['sha256'] != hashlib.sha256(image).hexdigest()
                or existing['photoDates'] != frame['photoDates']):
            raise ValueError('Archived comparison no longer matches its source')
        return receipt
    url = comparison_url(frame)
    raw = fetch(url)
    metadata = json.loads(raw)
    href = urlsplit(metadata['href'])
    if href.scheme != 'https' or href.netloc != urlsplit(url).netloc:
        raise ValueError('Unexpected imagery export host')
    image = fetch(href.geturl())
    verify(frame, url, metadata, image)
    entry = dict(request=url, sourceFrame=frame['file'], sourceSha256=frame['sha256'],
                 file=str(target.relative_to(ROOT)), sha256=hashlib.sha256(image).hexdigest(),
                 bandOrder=BANDS, photoDates=frame['photoDates'], extent=frame['actualExtent'])
    with TemporaryDirectory(dir=path.parent) as temporary:
        staging = Path(temporary) / "infrared"
        staging.mkdir()
        for name, contents in [('green-nir-red.png', image), ('export.json', raw),
                               ('receipt.json', (json.dumps(entry, indent=2) + '\n').encode())]:
            item = staging / name
            item.write_bytes(contents)
        try:
            staging.rename(folder)
        except OSError:
            if receipt.exists():
                return stage(path)
            raise
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('frames', type=Path, nargs='+')
    for path in parser.parse_args().frames:
        print(stage(path).relative_to(ROOT))
