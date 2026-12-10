"""Verify the reviewed catalog and runtime assets shipped without raw imagery."""
import hashlib
import json
from pathlib import Path
import re


RUNTIME_FILES = (
    'feedback_location.py', 'requirements.txt', 'seo.py', 'server.py',
    'tools/build_catalog.py', 'tools/flow_sources.py', 'tools/verify_release_bundle.py',
)


def bundle_paths(root):
    paths = set(RUNTIME_FILES)
    for prefix in ('catalog', 'public'):
        for path in (root / prefix).rglob('*'):
            if path.is_file():
                if path.is_symlink() or path.name.startswith(('.', '_local-')):
                    raise ValueError(f'Unexpected release file: {path}')
                paths.add(path.relative_to(root).as_posix())
    return paths


def asset_hashes(root):
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in sorted(bundle_paths(root))}


def verify(root):
    def read(name):
        return json.loads((root / name).read_text(encoding='utf-8'))

    manifest = read('release-assets.json')
    if manifest.get('version') != 1 or manifest.get('assets') != asset_hashes(root):
        raise ValueError('Release assets differ from the reviewed bundle')

    catalog = read('public/catalog.json')
    release = read('catalog/settings.json')['mapRelease']
    if release != catalog.get('mapRelease'):
        raise ValueError('Release settings differ from the generated catalog')

    rivers = {record['id']: record for record in catalog['rivers']}
    sections = {(river['id'], section['id']): section
                for river in catalog['rivers'] for section in river['sections']}
    entries = read('public/catalog-index.json')['rivers']
    if set(rivers) != {entry['id'] for entry in entries} or len(entries) != len(rivers):
        raise ValueError('Catalog and river index differ')
    for entry in entries:
        path = entry['file']
        if not re.fullmatch(r'catalog/rivers/[a-z0-9-]+\.[a-f0-9]{20}\.json', path):
            raise ValueError(f'Invalid river asset path: {path}')
        asset = read('public/' + path)
        if asset.get('river', asset) != rivers[entry['id']]:
            raise ValueError(f'River asset differs from catalog: {path}')

    files = {'public/routes/index.json'}
    for entry in read('public/routes/index.json')['routes']:
        river_id = entry['riverId']
        section_id = entry['sectionId']
        path = f'public/routes/{river_id}--{section_id}.json'
        section = sections.get((river_id, section_id), {})
        if (path in files or path != 'public/' + entry['file'] or
                rivers.get(river_id, {}).get('state') != entry['state'] or
                entry['state'] not in release['states'] or
                not section.get('mapReleased') or section.get('accessReview') or
                not all(section.get(side, {}).get('status') in ('verified', 'access-verified')
                        for side in ('putInAccess', 'takeOutAccess')) or
                entry['features'].get('display') is not True or
                entry['features'].get('remainingTime') is not False or
                entry['features'].get('distanceEstimate') is not False):
            raise ValueError(f'Ineligible route in the public index: {path}')
        files.add(path)
        asset = read(path)
        if asset.get('status') != 'reviewed' or any(asset.get(key) != entry[key]
                for key in ('state', 'riverId', 'sectionId', 'features')):
            raise ValueError(f'Route asset differs from the index: {path}')
    if files != {name for name in manifest['assets'] if name.startswith('public/routes/')}:
        raise ValueError('Public route files differ from the public route index')
    return len(rivers), len(files) - 1
