"""Validate dated USDA NAIP imagery from Planetary Computer using local source files."""
from datetime import date
import json
import math
import struct
from urllib.parse import parse_qs, urlsplit

SERVICE = 'https://planetarycomputer.microsoft.com/api/data/v1/item/bbox'
ITEMS = 'https://planetarycomputer.microsoft.com/api/stac/v1/collections/naip/items/'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def geotiff_grid(raw):
    """Read the dimensions, scale, origin and CRS of a north-up classic GeoTIFF."""
    require(raw[:2] in (b'II', b'MM'), 'Invalid GeoTIFF byte order')
    order = '<' if raw[:2] == b'II' else '>'
    tags = {}
    try:
        magic, offset = struct.unpack_from(order + 'HI', raw, 2)
        require(magic == 42, 'Expected a classic GeoTIFF')
        count, = struct.unpack_from(order + 'H', raw, offset)
        for i in range(count):
            pos = offset + 2 + i * 12
            key, kind, size, address = struct.unpack_from(order + 'HHII', raw, pos)
            if key not in (256, 257, 33550, 33922, 34735, 34264):
                continue
            require(key != 34264 and kind in (3, 4, 12) and 0 < size <= 1024,
                    'Unsupported GeoTIFF grid')
            fmt = order + str(size) + {3: 'H', 4: 'I', 12: 'd'}[kind]
            tags[key] = struct.unpack_from(fmt, raw, pos + 8 if struct.calcsize(fmt) <= 4 else address)
        width, = tags[256]
        height, = tags[257]
        dx, dy, _ = tags[33550]
        col, row, _, x, y, _ = tags[33922]
        keys = tags[34735]
        require(len(keys) >= 4 and len(keys) == 4 + 4 * keys[3], 'Invalid GeoTIFF keys')
        fields = {keys[i]: keys[i+1:i+4] for i in range(4, len(keys), 4)}
    except (KeyError, struct.error, ValueError) as error:
        raise ValueError('Invalid GeoTIFF grid metadata') from error
    require(fields.get(3072) == (0, 1, 3857) and fields.get(1025) == (0, 1, 1)
            and col == row == 0 and 0 < dx <= 10 and 0 < dy <= 10,
            'Expected a north-up Web Mercator pixel-area grid')
    return width, height, [x, y - height*dy, x + width*dx, y]


def footprints(frame, root, checked_on, evidence):
    receipt = json.loads(evidence(root, frame['acquisition']))
    item_id = receipt['itemId']
    index = json.loads(evidence(root, frame['itemIndex']))
    matches = [f for f in index['features'] if f.get('id') == item_id]
    require(len(matches) == 1, 'Imagery must identify one NAIP acquisition')
    item = matches[0]
    props = item['properties']
    photo = date.fromisoformat(props['datetime'][:10])
    require(item.get('collection') == 'naip' and
            any(link.get('rel') == 'self' and link.get('href') == ITEMS + item_id for link in item['links'])
            and props.get('naip:state', '').upper() == frame.get('state')
            and str(photo.year) == str(props.get('naip:year')) and photo <= checked_on
            and [receipt['date']] == frame['photoDates'] == [photo.isoformat()],
            'NAIP state, date or item identity mismatch')

    width, height, extent = geotiff_grid(evidence(root, frame['geotiff']))
    require(frame['geotiff']['sha256'] == receipt['sourceSha256'] and
            frame['sha256'] == receipt['pngSha256'] and receipt.get('pngMatchesGeotiffOnValidPixels') is True
            and (width, height) == (frame['width'], frame['height']) == (receipt['width'], receipt['height']),
            'NAIP image differs from the checked source rasters')
    bounds = receipt['bbox']
    e = frame['actualExtent']
    require(e.get('spatialReference', {}).get('wkid') == 3857 and len(bounds) == 4
            and all(math.isfinite(v) and abs(v) <= 20037509 for v in bounds)
            and all(abs(v - b) < .01 and abs(e[k] - b) < .01 for v, b, k in
                    zip(extent, bounds, ('xmin', 'ymin', 'xmax', 'ymax'))),
            'NAIP frame extent differs from its georeferenced raster')
    query = {'collection': ['naip'], 'item': [item_id], 'assets': ['image'], 'asset_bidx': ['image|1,2,3'],
             'coord_crs': ['EPSG:3857'], 'dst_crs': ['EPSG:3857'], 'return_mask': ['true']}
    prefix = SERVICE + '/' + ','.join(map(str, bounds)) + f'/{width}x{height}.'
    require(frame['url'] == receipt['pngUrl'], 'NAIP image URL changed')
    for url, suffix in [(frame['url'], 'png'), (receipt['url'], 'tif')]:
        u = urlsplit(url)
        require(u.scheme + '://' + u.netloc + u.path == prefix + suffix and not u.fragment
                and parse_qs(u.query, keep_blank_values=True) == query, 'Invalid NAIP item export request')
    geometry = item['geometry']
    require(geometry['type'] == 'Polygon' and geometry['coordinates'], 'NAIP footprint polygon required')
    rings = geometry['coordinates']
    require(all(len(ring) >= 4 and ring[0] == ring[-1] and
                all(len(p) == 2 and abs(p[0]) <= 180 and abs(p[1]) <= 85 for p in ring)
                for ring in rings), 'Invalid NAIP item footprint')
    return [{'geometry': {'rings': rings}}]
