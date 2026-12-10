#!/usr/bin/env python3
"""Stage a research package locally; dry-run unless --apply is supplied.

Usage: python3 tools/import_state_research.py /path/to/package [--apply]
Legacy research layouts from WA/UT/AZ are supported. Uncalibrated timing is
removed, never filled with defaults. Imports fail on cross-state ID collisions.
"""
import argparse
import errno
import json
import os
import shutil
import tempfile
from pathlib import Path
from build_catalog import ROOT, build, require
from access_registry import migrate


def read(path):
    return json.loads(path.read_text())


def prepare(package, root):
    state_files = list(package.glob('*-state-entry.json'))
    if not state_files and (package/'catalog/state.json').exists():
        state_files = [package/'catalog/state.json']
    require(len(state_files) == 1, 'Package must have one state-entry JSON')
    state = read(state_files[0]); code = state['id']
    require(isinstance(code, str) and len(code) == 2 and code.isascii() and code.isalpha() and code.isupper(),
            'Invalid state code')
    settings = read(root/'catalog/settings.json')
    existing = next((s for s in settings['states'] if s['id'] == code), None)
    if existing:
        require(existing['slug'] == state['slug'], 'State slug cannot change during import')
    else:
        settings['states'].append(state)
        settings.setdefault('mapReviewRequiredStates', []).append(code)
    (root/'catalog/settings.json').write_text(json.dumps(settings, indent=2)+'\n')
    timing_path = package/f'research/trip-times/timing-status-{code}.json'
    timings = read(timing_path).get('rivers', {}) if timing_path.exists() else {}
    for file in sorted((package/'catalog/rivers').glob('*.json')):
        river = read(file)
        require(river['state'] == code, 'Wrong river state: '+file.name)
        dest = root/'catalog/rivers'/file.name
        require(not dest.exists() or read(dest)['state'] == code, 'Cross-state river ID collision: '+file.name)
        status = timings.get(river['id'], {})
        # Existing app-supported explicit timing wins; legacy recommendations
        # never authorize a placeholder or a range to become a flow model.
        if river.get('timing', {}).get('mode') != 'model' and (
            not status or status.get('refSpeedIsPlaceholder') or status.get('recommendation') != 'publish'
        ):
            river['timing'] = {'mode': 'unavailable', 'note': 'A reviewed speed/flow calibration has not been established. Access and guide information remain available.'}
            river['refFlowCfs'] = None
            river['refSpeedMph'] = None
        dest.write_text(json.dumps(river, indent=2, ensure_ascii=False)+'\n')
    incoming = read(package/f'catalog/map_points/{code}.json')
    previous_path = root/f'catalog/map_points/{code}.json'
    previous = read(previous_path).get('points', {}) if previous_path.exists() else {}
    for name, point in incoming['points'].items():
        if name in previous and previous[name].get('id'):
            require(not point.get('id') or point['id'] == previous[name]['id'], 'Access identity changed: '+name)
            point['id'] = previous[name]['id']
            point.setdefault('aliases', previous[name].get('aliases', []))
    previous_path.write_text(json.dumps(incoming, indent=2, ensure_ascii=False)+'\n')
    migrate(root)
    return code


def stage_evidence(project, temp, package, code):
    """Mirror the evidence used by the full catalog validator without copying imagery bytes."""
    staged = temp / 'research'
    if (package/'research').is_dir():
        shutil.copytree(package/'research', staged/code,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))

    def link_existing(source, destination):
        # Incoming evidence takes precedence just as it will during an applied import.
        if not os.path.exists(destination):
            try:
                os.link(source, destination)
            except OSError as error:
                if error.errno not in (errno.EXDEV, errno.ENOTSUP, errno.EPERM):
                    raise
                shutil.copy2(source, destination)
        return destination

    shutil.copytree(project/'research', staged, dirs_exist_ok=True, symlinks=True, copy_function=link_existing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--replace-existing', action='store_true', help='Explicitly replace an existing state after inspecting the dry-run and backing up curated records')
    args = parser.parse_args()
    package = args.package.resolve()
    # Keep immutable evidence on its original volume so hard links work for large archives.
    temp_volume = Path(tempfile.gettempdir()).stat().st_dev
    project_volume = (ROOT/'research').stat().st_dev
    with tempfile.TemporaryDirectory(dir=None if temp_volume == project_volume else ROOT) as td:
        temp = Path(td)
        shutil.copytree(ROOT/'catalog', temp/'catalog')
        code = prepare(package, temp)
        stage_evidence(ROOT, temp, package, code)
        catalog = build(temp)
        incoming = [r for r in catalog['rivers'] if r['state'] == code]
        print(f'{code}: {len(incoming)} rivers; {sum(len(r["sections"]) for r in incoming)} sections; '
              f'{sum(r.get("timing", {}).get("mode") == "unavailable" for r in incoming)} rivers without a live timing model.')
        if not args.apply:
            print('Dry run passed. Use --apply to stage locally.')
            return
        if any(r['state'] == code for r in build()['rivers']) and not args.replace_existing:
            parser.error('Existing state: inspect the dry-run and backup/diff first, then use --apply --replace-existing. Existing curated records were not changed.')
        # All records pass the real builder before any catalog mutation.
        for file in (temp/'catalog/rivers').glob('*.json'):
            if read(file)['state'] == code:
                shutil.copyfile(file, ROOT/'catalog/rivers'/file.name)
        shutil.copyfile(temp/f'catalog/map_points/{code}.json', ROOT/f'catalog/map_points/{code}.json')
        shutil.copyfile(temp/'catalog/settings.json', ROOT/'catalog/settings.json')
        research = ROOT/'research'/code
        research.mkdir(parents=True, exist_ok=True)
        # Store research and evidence locally; never execute package scripts.
        shutil.copytree(package/'research', research, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('FINAL_REPORT.md', 'CHANGELOG.md', 'MANIFEST.json'):
            if (package/name).exists(): shutil.copyfile(package/name, research/name)
        print('Staged locally. Rebuild with python3 tools/build_catalog.py; no deployment performed.')


if __name__ == '__main__':
    main()
