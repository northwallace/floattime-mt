#!/usr/bin/env python3
"""Stage an offline OSM river overview from explicit, versioned way selections.

Never downloads, approves or publishes. Source XML, part choices and outputs
must be under research/. All candidate capabilities remain disabled.
"""
import argparse,hashlib,json,sys
from datetime import date
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.build_catalog import build
from tools.osm_courses import METHOD,LICENSE,source_chain,validate_osm_course
from tools.agency_courses import nearest_position,trim_chain
from tools.route_catalog import geometry_checks


def _paths(source,parts_path,output,root):
    source=Path(source).resolve();parts_path=Path(parts_path).resolve();output=Path(output).resolve();research=(root/'research').resolve()
    if not all(p.is_relative_to(research) for p in (source,parts_path,output)) or output.exists():
        raise ValueError('Choose saved research inputs and a new research output folder')
    return source,parts_path,output


def _prepare(catalog,river_id,section_id,source,source_url,parts_path,output,root,source_kind=None):
    root=Path(root).resolve()
    source,parts_path,output=_paths(source,parts_path,output,root)
    river=next(r for r in catalog['rivers'] if r['id']==river_id);section=next(s for s in river['sections'] if s['id']==section_id)
    if not all(section.get(side+'Coords') for side in ('putIn','takeOut')):raise ValueError('Section needs sourced access-area coordinates')
    raw=source.read_bytes();parts=json.loads(parts_path.read_text())
    if source_kind is None:chain=source_chain(raw,parts)
    elif source_kind=='osm-native-full-way-bundle-v1':
        from tools.osm_way_bundle import bundle_chain
        chain=bundle_chain(raw,parts,root,source_url)
    else:raise ValueError('Unknown OSM source format')
    clip={label:nearest_position(chain,section[side+'Coords']) for label,side in [('start','putIn'),('end','takeOut')]}
    record=dict(version=1,state=river['state'],riverId=river_id,sectionId=section_id,status='candidate',scope='river-course-overview',source=dict(name='OpenStreetMap original river ways',url=source_url,checkedOn=date.today().isoformat(),streamId=river['name'],evidenceFile=str(source.relative_to(root)),sha256=hashlib.sha256(raw).hexdigest()),license=dict(LICENSE),putIn=dict(name=section['putIn'],**section['putInCoords']),takeOut=dict(name=section['takeOut'],**section['takeOutCoords']),catalogMiles=section['miles'],geometry=trim_chain(chain,clip),direction=dict(method=METHOD,parts=parts,clip=clip),features=dict(display=False,landOverlay=False,distanceEstimate=False,remainingTime=False),note='Research candidate only. Original OSM river-way nodes and explicit branch choices require full visual review. Edit timestamps are not survey dates. No public access, navigable channel, shoreline connector, distance adoption or timing capability is established.')
    if source_kind is not None:record['source']['kind']=source_kind
    validate_osm_course(record,raw,root);metrics,issues=geometry_checks(record);record['checks']=dict(metrics=metrics,issues=issues)
    return output,record,parts


def _write(prepared):
    output,record,parts=prepared
    output.mkdir(parents=True);(output/'candidate.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    (output/'source-selection.json').write_text(json.dumps(dict(parts=parts,sourceSha256=record['source']['sha256'],sourceUrl=record['source']['url'],capabilitiesEnabled=False),indent=2)+'\n')
    return record


def run(river_id,section_id,source,source_url,parts_path,output,root=ROOT,source_kind=None):
    _paths(source,parts_path,output,root)
    return _write(_prepare(build(root),river_id,section_id,source,source_url,parts_path,output,root,source_kind))


def run_many(jobs,root=ROOT):
    """Stage explicit selections against one catalog snapshot, with no approvals.

    Every source/selection is validated before any output is written. This avoids
    rebuilding the whole catalog for each reach; it does not skip source fidelity,
    research-only paths, geometry checks, or the later full visual review.
    """
    required={'river_id','section_id','source','source_url','parts_path','output'}
    if not isinstance(jobs,list) or not 1<=len(jobs)<=100:
        raise ValueError('Choose between one and 100 explicit research jobs')
    outputs=[]
    for job in jobs:
        if not isinstance(job,dict) or not required<=set(job) or set(job)-required-{'source_kind'}:
            raise ValueError('Batch jobs accept source selections only, not capability or approval flags')
        output=_paths(job['source'],job['parts_path'],job['output'],root)[2]
        if any(output==prior or output.is_relative_to(prior) or prior.is_relative_to(output) for prior in outputs):
            raise ValueError('Batch research output folders must be distinct and cannot overlap')
        outputs.append(output)
    catalog=build(root)
    prepared=[_prepare(catalog,root=root,**job) for job in jobs]
    return [_write(item) for item in prepared]


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--river',required=True);p.add_argument('--section',required=True);p.add_argument('--source',type=Path,required=True);p.add_argument('--source-url',required=True);p.add_argument('--parts',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--source-kind',choices=['osm-native-full-way-bundle-v1']);a=p.parse_args()
    try:r=run(a.river,a.section,a.source,a.source_url,a.parts,a.output,source_kind=a.source_kind)
    except (ValueError,OSError,KeyError,StopIteration) as e:p.error(str(e))
    print(json.dumps(dict(status=r['status'],features=r['features'],checks=r['checks']),indent=2))
