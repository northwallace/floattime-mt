"""State-independent route validation and publication; standard library only.
Passing geometry checks is necessary, but does not grant review or permissions.
"""
import hashlib,json,math,re
from datetime import date
from pathlib import Path
try:
    from tools.mapped_distance import REVIEWED_METHOD, reviewed_line
    from tools.agency_courses import METHOD as AGENCY_COURSE, valid_direction as valid_agency_direction, validate_agency_course, nearest_position, trim_chain
except ModuleNotFoundError:
    from mapped_distance import REVIEWED_METHOD, reviewed_line
    from agency_courses import METHOD as AGENCY_COURSE, valid_direction as valid_agency_direction, validate_agency_course, nearest_position, trim_chain
try:
    from tools.osm_courses import METHOD as OSM_COURSE, valid_direction as valid_osm_direction, validate_osm_course
except ModuleNotFoundError:
    from osm_courses import METHOD as OSM_COURSE, valid_direction as valid_osm_direction, validate_osm_course
try:
    from tools.imagery_traces import METHOD as IMAGERY_COURSE, valid_direction as valid_imagery_direction, validate_trace_record
except ModuleNotFoundError:
    from imagery_traces import METHOD as IMAGERY_COURSE, valid_direction as valid_imagery_direction, validate_trace_record
SLUG=re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
FEATURES={'display','landOverlay','distanceEstimate','remainingTime'}
OVERVIEW='river-course-overview'
SHARED_COURSE='reviewed-section-chain'
COURSE_INTERVAL='reviewed-section-interval'
OVERVIEW_MAX_OFFSET_METERS=1000
OVERVIEW_MAX_REVIEWED_SEGMENT_METERS=2000

# Michigan DNR's older and newer surface-rights snapshots identify the
# same Comins Flats parcel (ParID 82403). Keep the source IDs for provenance.
RIVERFRONT_SITE_ALIASES = {'au-sable-mio': {46228: 'mi-dnr-parcel-82403', 46235: 'mi-dnr-parcel-82403'}}

def review_signature(record):
    """Bind an overview decision to its geometry, source and access snapshots."""
    fields=('geometry','direction','source','putIn','takeOut','catalogMiles')
    if 'license' in record:
        fields += ('license',)
    if 'osmReview' in record:
        fields += ('osmReview',)
    if 'imageryTraceReview' in record:
        fields += ('imageryTraceReview',)
    if 'sourceSegmentReview' in record:
        fields += ('sourceSegmentReview',)
    if 'distanceDiscrepancyReview' in record:
        fields += ('distanceDiscrepancyReview',)
    if 'courseAnchors' in record:
        fields += ('courseAnchors',)
    if 'outAndBack' in record:
        fields += ('outAndBack',)
    return hashlib.sha256(json.dumps({k:record[k] for k in fields},sort_keys=True,separators=(',',':')).encode()).hexdigest()

def reviewed_distance_discrepancy(record,section,root):
    """Display a checked source course while disputed planning mileage stays held.

    This is never a distance correction or a navigation/timing approval. Require
    the original downstream source vertices and saved imagery, not just a
    re-signed geometry or a larger numerical tolerance.
    """
    review=record.get('distanceDiscrepancyReview')
    if review is None:return False
    method=record.get('direction',{}).get('method')
    require(record.get('scope')==OVERVIEW and method in ('usgs-flow-directed-network',OSM_COURSE),
            'Distance discrepancy requires a source-reconstructed downstream overview')
    require(isinstance(review,dict) and isinstance(section.get('distanceReview'),str) and bool(section['distanceReview'].strip())
            and review.get('planningDistanceReview')==section['distanceReview'],
            'Planning distance review changed; re-review course')
    flags = record['features']
    require(flags['display'] and not flags['distanceEstimate'] and not flags['remainingTime'],
            'Disputed planning distance permits display only')
    if flags['landOverlay']:
        require(record.get('landEvidence', {}).get('kind') == 'riverfront-areas',
                'Disputed mileage requires separately reviewed riverfront areas')
    require(isinstance(review.get('note'),str) and review['note'].strip(),'Distance discrepancy needs a review explanation')
    imagery=review.get('imageryEvidence')
    require(isinstance(imagery,list) and imagery,'Distance discrepancy needs saved imagery review')
    for item in imagery:
        require(isinstance(item,dict),'Invalid distance review imagery')
        path=safe_file(root,item.get('file'),'research')
        require(path.suffix.lower() in ('.png','.jpg','.jpeg','.webp'),'Distance review evidence must be imagery')
        require(hashlib.sha256(path.read_bytes()).hexdigest()==item.get('sha256'),'Distance review imagery changed; re-review required')
    if method==OSM_COURSE:
        raw=safe_file(root,record['source']['evidenceFile'],'research').read_bytes()
        require(hashlib.sha256(raw).hexdigest()==record['source']['sha256'],'Disputed-distance source changed')
        # This checks original native way nodes, exact shared-node joins and
        # the source/geometry-bound complete imagery review. It cannot turn a
        # re-signed arbitrary polyline into an accepted distance exception.
        validate_osm_course(record,raw,root)
    else:
        reconstruct_directed_source(record,root)
    return True

def reconstruct_directed_source(record,root):
    """Require original source vertices, including trimmed endpoint features."""
    payload=json.loads(safe_file(root,record['source']['evidenceFile'],'research').read_text())
    require(not payload.get('error') and not payload.get('exceededTransferLimit'),'Incomplete downstream source evidence')
    features={str(f['attributes']['permanent_identifier']):f for f in payload['features']}
    parts=[features[k]['geometry']['paths'][0] for k in record['direction']['featureIds']]
    chain=[]
    for part in parts:
        require(len(part)>=2 and all(len(p)==2 and all(finite(v) for v in p) for p in part),'Invalid downstream source line')
        # Independently transformed NHD edges can differ by a few float ULPs
        # at the same source junction. Allow only arithmetic round-off
        # (1e-12 degrees is under 0.2 micrometres), never a spatial gap.
        # Keep the original preceding vertex; do not move or add coordinates.
        if chain:require(all(abs(a-b)<=1e-12 for a,b in zip(chain[-1],part[0])),
                         'Source reconstruction cannot invent connectors')
        chain.extend(part if not chain else part[1:])
    coords=record['geometry']['coordinates']
    clip={side:nearest_position(chain,dict(lon=p[0],lat=p[1])) for side,p in [('start',coords[0]),('end',coords[-1])]}
    require(clip['start']['segment']<len(parts[0])-1 and clip['end']['segment']>=len(chain)-len(parts[-1]),
            'Downstream source trim omits a reviewed endpoint feature')
    expected=[]
    # A projected trim can land within sub-millimetre rounding of an existing
    # source vertex. Match the importer's duplicate removal, not a new connector.
    for point in trim_chain(chain,clip)['coordinates']:
        if not expected or distance(expected[-1],point)>.001:expected.append(point)
    require(len(coords)==len(expected) and all(distance(a,b)<.1 for a,b in zip(coords,expected)),
            'Overview geometry differs from original downstream source vertices')

def validate_course_anchors(record,root):
    anchors=record.get('courseAnchors')
    if anchors is None:return
    require(record.get('scope')==OVERVIEW and record.get('direction',{}).get('method')=='usgs-flow-directed-network',
            'Course anchors are limited to downstream river overviews')
    require(isinstance(anchors,dict) and anchors and set(anchors)<={'putIn','takeOut'},'Invalid course anchors')
    payload=json.loads(safe_file(root,record['source']['evidenceFile'],'research').read_text())
    require(payload.get('queryPolicy')=='named-and-unnamed-flowlines-v1','Course anchors require complete named and unnamed source coverage')
    ids=record['direction']['featureIds']
    for side,row in anchors.items():
        require(isinstance(row,dict) and row.get('featureId')==ids[0 if side=='putIn' else -1],
                'Course anchor differs from its endpoint source feature')
        require(isinstance(row.get('reason'),str) and row['reason'].strip(),'Course anchor needs a review reason')
        imagery=row.get('imageryEvidence')
        require(isinstance(imagery,list) and imagery,'Course anchor needs saved imagery review')
        for item in imagery:
            require(isinstance(item,dict),'Invalid course anchor evidence')
            path=safe_file(root,item.get('file'),'research')
            require(path.suffix.lower() in ('.png','.jpg','.jpeg','.webp'),'Course anchor evidence must be imagery')
            require(hashlib.sha256(path.read_bytes()).hexdigest()==item.get('sha256'),'Course anchor imagery changed; re-review required')
    flags = record.get('features', {})
    require(not flags.get('distanceEstimate') and not flags.get('remainingTime'),
            'Course anchors cannot enable distance or timing estimates')
    if flags.get('landOverlay'):
        # The channel anchor verifies an on-water station. Riverfront areas
        # carry a separate geometry-bound ownership and imagery review.
        require(record.get('landEvidence', {}).get('kind') == 'riverfront-areas',
                'An anchored course needs independently reviewed riverfront areas')
    reconstruct_directed_source(record,root)

def reviewed_source_segments(record,root):
    """A long original agency segment can be real straight water, not a gap.

    This exception requires source reconstruction elsewhere in validate(), plus
    explicit imagery review of every long segment. Never interpolate vertices
    to evade the ordinary gap check or extend this to navigation routes.
    """
    rows=record.get('sourceSegmentReview')
    if rows is None:return []
    method=record.get('direction',{}).get('method')
    require(record.get('scope')==OVERVIEW and method in (AGENCY_COURSE,'usgs-flow-directed-network'),
            'Long segment review requires a source-reconstructed agency overview')
    if method=='usgs-flow-directed-network':
        # A sparse NHD lake centerline can contain a real long segment. Require
        # complete source coverage and exact reconstruction before accepting its
        # imagery review; never turn this into a generic geometry-gap waiver.
        source=record['source'];raw=safe_file(root,source.get('evidenceFile'),'research').read_bytes()
        require(hashlib.sha256(raw).hexdigest()==source.get('sha256'),'Long NHD source evidence changed')
        payload=json.loads(raw)
        require(payload.get('queryPolicy')=='named-and-unnamed-flowlines-v1',
                'Long NHD segments require complete named and unnamed source coverage')
        require(record.get('features')==dict(display=True,landOverlay=False,distanceEstimate=False,remainingTime=False),
                'Long NHD source segments permit display only')
        reconstruct_directed_source(record,root)
    coords=record['geometry']['coordinates']
    lengths=[distance(a,b) for a,b in zip(coords,coords[1:])]
    require(all(.001<d<=OVERVIEW_MAX_REVIEWED_SEGMENT_METERS for d in lengths),
            'Long segment review cannot accept duplicates or segments beyond 2000 metres')
    expected=[i for i,d in enumerate(lengths) if d>1000]
    require(isinstance(rows,list) and bool(expected) and len(rows)==len(expected),
            'Every long source segment needs exactly one review')
    indices=[]
    for row in rows:
        require(isinstance(row,dict) and type(row.get('segment')) is int,'Invalid long source segment index')
        indices.append(row['segment'])
        require(isinstance(row.get('note'),str) and row['note'].strip(),'Long source segment needs an imagery verdict')
        evidence=row.get('imageryEvidence')
        require(isinstance(evidence,list) and evidence,'Long source segment needs saved imagery evidence')
        for item in evidence:
            require(isinstance(item,dict),'Invalid long source segment evidence')
            path=safe_file(root,item.get('file'),'research')
            require(path.suffix.lower() in ('.png','.jpg','.jpeg','.webp'),'Long source segment evidence must be imagery')
            require(hashlib.sha256(path.read_bytes()).hexdigest()==item.get('sha256'),
                    'Long source segment imagery changed; re-review required')
    require(sorted(indices)==expected,'Long source segment reviews do not match geometry')
    return expected

def validate_full_course_geometry(record,root):
    """Keep saved visual reviews bound to the geometry actually inspected.

    A fresh overview signature is not a substitute for reviewing changed
    coordinates. Older evidence without a geometry hash retains its existing
    validation; new complete reviews carry this explicit binding.
    """
    item=record.get('review',{}).get('fullCourse')
    if item is None:return
    require(isinstance(item,dict),'Invalid full course evidence')
    path=safe_file(root,item.get('file'),'research')
    require(hashlib.sha256(path.read_bytes()).hexdigest()==item.get('sha256'),
            'Full course review changed; re-review required')
    proof=json.loads(path.read_text())
    if 'geometrySha256' not in proof:return
    actual=hashlib.sha256(json.dumps(record['geometry'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
    require(proof['geometrySha256']==actual,'Geometry differs from the complete imagery review')

def validate_overview(record,section,metrics,issues,root):
    review=record.get('overviewReview',{})
    require(review.get('signature')==review_signature(record),'River-course overview changed; re-review required')
    accepted=review.get('acceptedIssues',{})
    allowed={'endpoint-offset-over-100m','mileage-difference-over-5-percent'}
    if reviewed_source_segments(record,root):allowed.add('route-gap-or-duplicate-vertex')
    require(set(accepted)==set(issues) and set(issues)<=allowed,'Overview has unresolved geometry checks')
    require(all(isinstance(v,str) and v.strip() for v in accepted.values()),'Overview exceptions need reasons')
    discrepancy=reviewed_distance_discrepancy(record,section,root)
    require(max(metrics['endpointOffsetsMeters'])<=OVERVIEW_MAX_OFFSET_METERS and (metrics['mileageDifferencePercent']<=20 or discrepancy),'Overview extends beyond reviewed access vicinity or mileage bounds')
    require(not section.get('distanceReview') or discrepancy,'Overview needs an explicit planning distance review')
    require(review.get('routeReview')==section.get('routeReview'),'Overview barrier review changed')
    require(isinstance(review.get('note'),str) and review['note'].strip(),'Overview limitations required')
    connections=review.get('connections',{})
    require(set(connections)=={'putIn','takeOut'},'Overview must describe both access connections')
    for connection in connections.values():
        require(connection.get('status')=='not-mapped' and isinstance(connection.get('note'),str) and connection['note'].strip(),'Overview must not claim an exact landing connection')
    if record['features']['landOverlay']:
        require(record.get('landEvidence', {}).get('kind') == 'riverfront-areas',
                'Overview cannot imply a reviewed land-access corridor')

def require(ok,message):
    if not ok: raise ValueError(message)

def finite(v): return type(v) in (int,float) and math.isfinite(v)
def distance(a,b):
    x,y=math.radians(a[1]),math.radians(b[1]);dl=math.radians(b[0]-a[0])
    return 12742017.6*math.asin(min(1,math.sqrt(math.sin((y-x)/2)**2+math.cos(x)*math.cos(y)*math.sin(dl/2)**2)))

def geometry_checks(record):
    geometry=record.get('geometry',{});c=geometry.get('coordinates')
    require(geometry.get('type')=='LineString' and isinstance(c,(list,tuple)) and 2<=len(c)<=20000,'Invalid route geometry')
    require(all(isinstance(p,(list,tuple)) and len(p)==2 and all(finite(v) for v in p) and abs(p[0])<=180 and abs(p[1])<=85 for p in c),'Invalid route coordinates')
    lengths=[distance(a,b) for a,b in zip(c,c[1:])]
    miles=sum(lengths)/1609.344
    require(finite(record.get('catalogMiles')) and record['catalogMiles']>0,'Invalid catalog mileage')
    turnaround = record.get('outAndBack')
    offsets=[]
    for field,end in [('outAndBack' if turnaround else 'putIn',c[0]),('takeOut',c[-1])]:
        p=record.get(field,{})
        require(finite(p.get('lat')) and finite(p.get('lon')),'Invalid endpoint snapshot')
        offsets.append(distance(end,[p['lon'],p['lat']]))
    trip_miles = miles * 2 if turnaround else miles
    difference=abs(trip_miles-record['catalogMiles'])/record['catalogMiles']
    issues=[]
    if any(d<=.001 or d>1000 for d in lengths): issues.append('route-gap-or-duplicate-vertex')
    if max(offsets)>100: issues.append('endpoint-offset-over-100m')
    if difference>.05: issues.append('mileage-difference-over-5-percent')
    d=record.get('direction',{})
    measured = (d.get('method')=='agency-measures-increase-upstream'
                and all(finite(d.get(k)) for k in ('putInMeasure','takeOutMeasure'))
                and d['putInMeasure']>d['takeOutMeasure'])
    downstream = (d.get('method')=='usgs-downstream-mainstem'
                  and all(finite(d.get(k)) for k in ('putInChainageMeters','takeOutChainageMeters'))
                  and 0<=d['putInChainageMeters']<d['takeOutChainageMeters']
                  and isinstance(d.get('featureIds'),list) and bool(d['featureIds'])
                  and all(isinstance(v,str) and v.isdigit() for v in d['featureIds']))
    directed = (d.get('method')=='usgs-flow-directed-network'
                and isinstance(d.get('featureIds'),list) and bool(d['featureIds'])
                and all(isinstance(v,str) and bool(v) for v in d['featureIds'])
                and all(finite(d.get(k)) and d[k]>=0 for k in ('putInOffsetMeters','takeOutOffsetMeters')))
    if not (d.get('method') in (SHARED_COURSE, COURSE_INTERVAL) or measured or downstream or directed or valid_agency_direction(d) or valid_osm_direction(d) or valid_imagery_direction(d)):
        issues.append('downstream-order-unconfirmed')
    return {'routeMiles':round(trip_miles,4),'endpointOffsetsMeters':[round(v,1) for v in offsets],'mileageDifferencePercent':round(difference*100,2),'maxSegmentMeters':round(max(lengths),1),'vertices':len(c)},issues

def safe_file(root,path,prefix):
    require(isinstance(path,str) and path.startswith(prefix+'/') and '..' not in Path(path).parts,'Invalid evidence path')
    resolved=(root/path).resolve();require(root.resolve() in resolved.parents,'Evidence escapes project')
    require(resolved.is_file(),'Missing evidence file: '+path)
    return resolved

def validate_riverfront_areas(land, payload, root, *, shared=False):
    """Bind administrative shading to its source features and visual bank review."""
    review_path = safe_file(root, land.get('reviewFile'), 'research')
    require(hashlib.sha256(review_path.read_bytes()).hexdigest() == land.get('reviewSha256'),
            'Riverfront review has changed')
    review = json.loads(review_path.read_text())
    for key in ('routeSha256', 'sha256', 'url', 'corridorMeters', 'inputs'):
        require(review.get(key) == land[key], 'Riverfront evidence differs from reviewed inputs')
    require(review.get('imagery') and review.get('note'), 'Riverfront imagery review missing')
    for item in review['imagery']:
        path = safe_file(root, item.get('file'), 'research')
        require(hashlib.sha256(path.read_bytes()).hexdigest() == item.get('sha256'),
                'Riverfront review imagery changed')
    require(bool(land.get('sourceName')) and bool(payload['features']), 'Riverfront source or sites missing')
    approved_ids = review.get('siteIds', [])
    sites_by_id = {}
    for feature in payload['features']:
        site = feature.get('properties', {})
        require(feature.get('geometry', {}).get('type') in ('Polygon', 'MultiPolygon')
                and site.get('name') and type(site.get('sourceId')) is int
                and site.get('rulesUrl', '').startswith('https://') and 'mapAccess' not in site,
                'Invalid riverfront site or permission claim')
        site_id = site['sourceId']
        if site_id in sites_by_id:
            # The shared course separately verifies each original clipped polygon.
            require(shared and sites_by_id[site_id] == site, 'Inconsistent or duplicate riverfront site')
        sites_by_id[site_id] = site
    require(sorted(sites_by_id) == sorted(approved_ids),
            'Riverfront sites differ from reviewed set')


def validate_course_interval(record, section, catalog, root, bundle):
    """Reproduce a downstream slice of an imagery-reviewed, registered river course."""
    require(record.get('scope') == OVERVIEW and record['source'].get('kind') == COURSE_INTERVAL
            and all(bundle.get(k) == record[k] for k in ('state', 'riverId', 'sectionId')),
            'Interval evidence belongs to a different section')
    parent = bundle.get('parent', {})
    state, river, sid = (parent.get(k) for k in ('state', 'riverId', 'sectionId'))
    require(isinstance(state, str) and re.fullmatch('[A-Z]{2}', state)
            and all(isinstance(k, str) and SLUG.fullmatch(k) for k in (river, sid)),
            'Invalid interval source section')
    index = json.loads((root / 'catalog/routes/index.json').read_text())['states']
    require(index.get(state) == state + '.json', 'Interval source state is not registered')
    registry = json.loads((root / 'catalog/routes' / index[state]).read_text())['routes']
    filename = f'{state}/{river}--{sid}.json'
    require(filename in registry, 'Interval source route is not registered')
    raw = safe_file(root, 'catalog/routes/' + filename, 'catalog/routes').read_bytes()
    require(hashlib.sha256(raw).hexdigest() == parent.get('sha256'), 'Interval source route changed')
    source = json.loads(raw)
    full_review = source.get('review', {}).get('fullCourse')
    if not full_review and source.get('direction', {}).get('method') == OSM_COURSE:
        full_review = source.get('osmReview', {}).get('fullCourse')
    require((source.get('state'), source.get('riverId'), source.get('sectionId')) == (state, river, sid)
            and source.get('direction', {}).get('method') != COURSE_INTERVAL
            and source.get('status') == 'reviewed' and source.get('features', {}).get('display')
            and isinstance(full_review, dict), 'Interval needs a reviewed source route')
    proof = safe_file(root, full_review.get('file'), 'research')
    require(json.loads(proof.read_text()).get('geometrySha256'),
            'Interval needs imagery review bound to the parent geometry')
    leg, _ = validate(source, catalog, root)
    require(not leg.get('routeReview') and not section.get('routeReview')
            and not leg.get('distanceReview'), 'Interval source has an unresolved route or mileage review')
    require(source['source']['streamId'] == record['source']['streamId']
            == section.get('distanceEvidence', {}).get('streamId'), 'Interval waterway mismatch')
    chain = source['geometry']['coordinates']
    clip = {side: nearest_position(chain, record[key])
            for side, key in [('start', 'putIn'), ('end', 'takeOut')]}
    require(record['direction'].get('clip') == clip and record['geometry'] == trim_chain(chain, clip),
            'Interval differs from its reviewed downstream source')
    license = source.get('license')
    require(license == record.get('license') and
            (not license or license['attribution'] in record.get('note', '')), 'Interval attribution mismatch')


def validate_shared_course(record, section, catalog, root, bundle):
    """Reconstruct a longer overview from registered, individually reviewed sections."""
    direction = record['direction']
    qualified = 'componentRoutes' in direction
    key = 'componentRoutes' if qualified else 'sectionIds'
    ids = direction.get(key)
    require(isinstance(ids, list) and len(ids) >= 2, 'Invalid component sections')
    require(record.get('scope') == OVERVIEW and bundle.get(key) == ids
            and all(bundle.get(k) == record[k] for k in ('state', 'riverId', 'sectionId')),
            'Shared course evidence mismatch')
    if qualified:
        require('sectionIds' not in direction and 'sectionIds' not in bundle
                and record['source'].get('kind') == SHARED_COURSE, 'Ambiguous component registry')
        components = []
        for item in ids:
            require(isinstance(item, dict) and set(item) == {'state', 'riverId', 'sectionId'}
                    and isinstance(item['state'], str) and re.fullmatch('[A-Z]{2}', item['state'])
                    and all(isinstance(item[k], str) and SLUG.fullmatch(item[k])
                            for k in ('riverId', 'sectionId')), 'Invalid qualified component')
            components.append((item['state'], item['riverId'], item['sectionId']))
    else:
        require(all(isinstance(s, str) and SLUG.fullmatch(s) for s in ids), 'Invalid component sections')
        components = [(record['state'], record['riverId'], sid) for sid in ids]
    require(len(set(components)) == len(components), 'Duplicate component section')
    registries = {}
    states = json.loads((root / 'catalog/routes/index.json').read_text())['states'] if qualified else {}
    points, licenses, land_features = [], [], []
    access = section['putInAccessId']
    for state, river, sid in components:
        name = f'{state}/{river}--{sid}.json'
        if state not in registries:
            require(not qualified or states.get(state) == state + '.json',
                    'Component state is not registered')
            registries[state] = json.loads((root / 'catalog/routes' / (state + '.json')).read_text())['routes']
        require(name in registries[state], 'Component route is not registered')
        file = safe_file(root, 'catalog/routes/' + name, 'catalog/routes')
        raw = file.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == bundle.get('componentHashes', {}).get(name if qualified else sid),
                'Component route changed since review')
        part = json.loads(raw)
        require(part.get('direction', {}).get('method') not in (SHARED_COURSE, COURSE_INTERVAL)
                and (part.get('riverId'), part.get('sectionId'), part.get('state')) == (river, sid, state)
                and part.get('status') == 'reviewed' and part.get('features', {}).get('display'),
                'Shared course needs independently reviewed components')
        leg, _ = validate(part, catalog, root)
        if qualified:
            require(part.get('scope') == OVERVIEW and part.get('review', {}).get('fullCourse')
                    and record['source']['streamId'] == part['source']['streamId']
                    == section.get('distanceEvidence', {}).get('streamId')
                    and not leg.get('routeReview')
                    and (not leg.get('distanceReview') or part.get('distanceDiscrepancyReview', {}).get('planningDistanceReview') == leg['distanceReview']),
                    'Cross-guide course needs a reviewed section on the same waterway')
        require(leg.get('putInAccessId') == access, 'Component access order mismatch')
        access = leg['takeOutAccessId']
        coords = part['geometry']['coordinates']
        if points:
            require(distance(points[-1], coords[0]) < .01, 'Component river lines do not meet')
        points.extend(coords[1:] if points else coords)
        if 'license' in part:
            licenses.append(part['license'])
        if part['features']['landOverlay']:
            land = part['landEvidence']
            require(land.get('kind') == 'riverfront-areas', 'Unsupported component land overlay')
            land_features.extend(json.loads(safe_file(root, land['file'], 'research').read_text())['features'])
    require(access == section['takeOutAccessId'] and points == record['geometry']['coordinates'],
            'Shared course differs from its reviewed sections')
    require(all(item == record.get('license') and item['attribution'] in record.get('note', '')
                for item in licenses) and bool(licenses) == bool(record.get('license')),
            'Shared course attribution mismatch')
    if record['features']['landOverlay']:
        overlay = safe_file(root, record['landEvidence']['file'], 'research')
        require(json.loads(overlay.read_text())['features'] == land_features,
                'Shared course shoreline differs from its components')


def validate(record,catalog,root):
    require(record.get('version')==1,'Invalid route version')
    require(record.get('scope','landing-to-landing') in ('landing-to-landing',OVERVIEW),'Invalid route scope')
    require(record.get('status') in ('candidate','reviewed','rejected'),'Invalid route status')
    river=next((r for r in catalog['rivers'] if r['id']==record.get('riverId')),None)
    require(river is not None and river['state']==record.get('state'),'Route river/state mismatch')
    section=next((s for s in river['sections'] if s['id']==record.get('sectionId')),None)
    require(section is not None,'Unknown route section')
    require(record.get('outAndBack') == section.get('outAndBack'), 'Water turnaround changed; re-review route')
    if 'outAndBack' in record:
        require(record.get('scope') == OVERVIEW and record.get('direction', {}).get('method') == IMAGERY_COURSE,
                'Out-and-back requires an imagery-reviewed water corridor')
    source=record.get('source',{})
    for key in ('name','url','checkedOn','streamId','evidenceFile','sha256'):
        require(isinstance(source.get(key),str) and source[key].strip(),'Missing route source '+key)
    require(source['url'].startswith('https://'),'Route source must be HTTPS')
    require(date.fromisoformat(source['checkedOn'])<=date.today(),'Future route source date')
    evidence=safe_file(root,source['evidenceFile'],'research')
    require(hashlib.sha256(evidence.read_bytes()).hexdigest()==source['sha256'],'Source evidence changed; re-review route')
    if record.get('direction', {}).get('method') == COURSE_INTERVAL:
        validate_course_interval(record, section, catalog, root, json.loads(evidence.read_text()))
    if record.get('direction', {}).get('method') == SHARED_COURSE:
        validate_shared_course(record, section, catalog, root, json.loads(evidence.read_text()))
    if record.get('direction',{}).get('method') == OSM_COURSE:
        validate_osm_course(record,evidence.read_bytes(),root)
    if record.get('direction',{}).get('method') == AGENCY_COURSE:
        validate_agency_course(record,section,json.loads(evidence.read_text()),root)
    if record.get('direction',{}).get('method') == IMAGERY_COURSE:
        validate_trace_record(record,evidence.read_bytes(),section,root)
    if record.get('direction',{}).get('method')=='usgs-downstream-mainstem':
        require(source['url'].startswith('https://api.water.usgs.gov/nldi/linked-data/comid/') and '/navigation/DM/flowlines?' in source['url'],'Downstream route requires USGS mainstem evidence')
        payload=json.loads(evidence.read_text())
        available={str(f.get('properties',{}).get('nhdplus_comid')):f for f in payload.get('features',[])}
        ids=record['direction']['featureIds']
        require(len(ids)==len(set(ids)), 'Route contains a network loop')
        require(set(ids)<=available.keys(),'Route feature missing from source evidence')
        previous=None
        for key in ids:
            geometry=available[key].get('geometry',{})
            require(geometry.get('type')=='LineString','Invalid mainstem source geometry')
            line=geometry['coordinates']
            if previous is not None:require(distance(previous,line[0])<1,'Mainstem source path is disconnected or reversed')
            previous=line[-1]
    if record.get('direction',{}).get('method')=='usgs-flow-directed-network':
        require(source['url']=='https://hydro.nationalmap.gov/arcgis/rest/services/nhd/MapServer/6' or source['url'].startswith('https://prd-tnm.s3.amazonaws.com/StagedProducts/Hydrography/NHD/HU4/GPKG/'),'Directed route requires USGS high-resolution source')
        payload=json.loads(evidence.read_text());features={str(f['attributes']['permanent_identifier']):f for f in payload.get('features',[])}
        ids=record['direction']['featureIds'];require(len(ids)==len(set(ids)),'Route contains a network loop')
        previous=None
        for key in ids:
            require(key in features,'Route feature missing from source evidence');f=features[key]
            require(f['attributes']['flowdir']==1 and len(f['geometry']['paths'])==1,'Flow direction is not established')
            line=f['geometry']['paths'][0]
            if previous is not None:require(distance(previous,line[0])<1,'Directed source path is disconnected')
            previous=line[-1]
        direction=record['direction']
        station_keys=('putInSourceStationMeters','takeOutSourceStationMeters')
        if any(k in direction for k in station_keys):
            require(all(finite(direction.get(k)) and direction[k]>=0 for k in station_keys),'Invalid source-line station distances')
            start_station,end_station=(direction[k] for k in station_keys)
        else:
            # Legacy imports named along-line stations OffsetMeters. Preserve their
            # meaning; new imports record perpendicular offsets separately.
            start_station,end_station=direction['putInOffsetMeters'],direction['takeOutOffsetMeters']
        if len(ids)==1:require(start_station<end_station,'Single-feature route is reversed')
    flags=record.get('features',{})
    require(set(flags)==FEATURES and all(type(v) is bool for v in flags.values()),'Invalid route feature flags')
    # These are reserved, separately reviewed future capabilities; never enabled by map review.
    require(not flags['remainingTime'] and not flags['distanceEstimate'],'GPS ETA and calculator distance adoption are deferred')
    require(not flags['landOverlay'] or flags['display'],'Land corridor requires route display')
    metrics,issues=geometry_checks(record)
    evidence = section.get('distanceEvidence') or {}
    if flags['display'] and evidence.get('method') == REVIEWED_METHOD:
        expected, _ = reviewed_line(root, evidence['measurement'], river, section['id'])
        displayed = record['geometry']['coordinates']
        require(len(displayed) == len(expected) and
                all(distance(a, b) < 0.01 for a, b in zip(displayed, expected)),
                'Displayed course differs from its reviewed mileage interval')
    validate_course_anchors(record,root)
    if record.get('status')=='reviewed':validate_full_course_geometry(record,root)
    require(record.get('checks',{}).get('metrics')==metrics,'Route metrics stale; rebuild candidate')
    require(isinstance(record['checks'].get('issues'),list),'Route check issues required')
    if record['status']!='reviewed':
        require(not any(flags.values()),'Unreviewed route cannot enable features');return section,metrics
    if record.get('direction',{}).get('method')=='usgs-downstream-mainstem':
        cross=record.get('resolutionReview',{})
        comparison=safe_file(root,cross.get('file'),'research')
        require(hashlib.sha256(comparison.read_bytes()).hexdigest()==cross.get('sha256'),'Resolution review changed; re-review route')
        payload=json.loads(comparison.read_text())
        require(payload.get('sampleSpacingMeters')==25,'Invalid resolution review sampling')
        match=next((r for r in payload['routes'] if r['riverId']==record['riverId'] and r['sectionId']==record['sectionId']),None)
        require(match is not None and finite(match.get('maxOffset')) and match['maxOffset']<=75,'Generalized source needs finer geometry')
        geometry_hash=hashlib.sha256(json.dumps(record['geometry'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
        require(match.get('geometrySha256')==geometry_hash,'Resolution review belongs to a different route')
        fine=safe_file(root,match.get('highResolutionEvidenceFile'),'research')
        require(hashlib.sha256(fine.read_bytes()).hexdigest()==match.get('highResolutionSha256'),'High-resolution comparison evidence changed')
    overview=record.get('scope')==OVERVIEW
    if overview:
        require(record['checks']['issues']==issues,'Overview check issues stale')
        validate_overview(record,section,metrics,issues,root)
    else:
        require('distanceDiscrepancyReview' not in record,'Distance discrepancy is for river-course overviews only')
        require(not issues and not record['checks']['issues'],'Reviewed route has unresolved checks')
        require(section.get('mapPrecision')=='exact','Reviewed route needs eligible access points')
        require(not section.get('routeReview'), 'Reviewed route has an unresolved route/portage review')
    require(section.get('mapPilot') and (not section.get('distanceReview') or overview) and not section.get('accessReview'),'Reviewed route needs eligible access points')
    require(record['catalogMiles']==section['miles'],'Published section mileage changed; re-review route')
    for field in ('putIn','takeOut'):
        p=record[field]
        require(p.get('name')==section[field] and all(p[k]==section[field+'Coords'][k] for k in ('lat','lon')),'Endpoint changed; re-review route')
    review=record.get('review',{})
    for key in ('checkedOn','reviewer','note'):
        require(isinstance(review.get(key),str) and review[key].strip(),'Missing route review '+key)
    require(date.fromisoformat(review['checkedOn'])<=date.today(),'Future route review')
    require(record.get('note'),'Approximate route description required')
    if flags['landOverlay']:
        land=record.get('landEvidence',{})
        riverfront = land.get('kind') == 'riverfront-areas'
        corridor = land.get('corridorMeters')
        require((type(corridor) is int and 0 < corridor <= 500 if riverfront else corridor == 150)
                and land.get('url','').startswith('https://'),'Invalid land corridor provenance')
        require(date.fromisoformat(land['checkedOn'])<=date.today(),'Future land evidence')
        fp=safe_file(root,land.get('file'),'research')
        require(hashlib.sha256(fp.read_bytes()).hexdigest()==land.get('sha256'),'Land corridor changed; re-review')
        require(isinstance(land.get('inputs'),list) and land['inputs'],'Land source snapshots required')
        for source_input in land['inputs']:
            raw=safe_file(root,source_input.get('file'),'research')
            require(hashlib.sha256(raw.read_bytes()).hexdigest()==source_input.get('sha256'),'Land source evidence changed; re-review')
        payload=json.loads(fp.read_text())
        require(payload.get('type')=='FeatureCollection' and isinstance(payload.get('features'),list),'Invalid land overlay')
        if riverfront:
            validate_riverfront_areas(land, payload, root, shared=record['direction']['method'] == SHARED_COURSE)
        else:
            for feature in payload['features']:
                require(feature.get('geometry',{}).get('type') in ('Polygon','MultiPolygon') and feature.get('properties',{}).get('mapAccess') in ('public','no','special'),'Invalid land feature')
        geometry_hash=hashlib.sha256(json.dumps(record['geometry'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
        require(land.get('routeSha256')==geometry_hash,'Land corridor belongs to an old route')
    return section,metrics

def overview_display_parts(record, zones):
    """Remove whole source segments that enter a documented hazard area.

    Working in a local tangent plane also catches segments with both endpoints
    outside a circle. Surviving parts retain their original reviewed vertices.
    """
    coordinates = record['geometry']['coordinates']
    hidden = set()
    names = []
    for zone in zones:
        require(isinstance(zone, dict) and isinstance(zone.get('name'), str) and zone['name'].strip()
                and finite(zone.get('lat')) and -85 <= zone['lat'] <= 85
                and finite(zone.get('lon')) and -180 <= zone['lon'] <= 180
                and finite(zone.get('radiusMeters')) and 0 < zone['radiusMeters'] <= 2000
                and isinstance(zone.get('sourceUrl'), str) and zone['sourceUrl'].startswith('https://'),
                'Invalid overview hazard area')
        def local(point):
            longitude = (point[0] - zone['lon'] + 180) % 360 - 180
            return (longitude * 111195 * math.cos(math.radians(zone['lat'])),
                    (point[1] - zone['lat']) * 111195)
        points = [local(point) for point in coordinates]
        touched = False
        for i, ((x, y), (end_x, end_y)) in enumerate(zip(points, points[1:])):
            dx, dy = end_x - x, end_y - y
            length2 = dx * dx + dy * dy
            t = min(1, max(0, -(x * dx + y * dy) / length2)) if length2 else 0
            if math.hypot(x + t * dx, y + t * dy) <= zone['radiusMeters']:
                hidden.add(i)
                touched = True
        if touched:
            names.append(zone['name'])
    if not hidden:
        return None
    require(record.get('scope') == OVERVIEW and not record['features']['remainingTime']
            and not record['features']['distanceEstimate'], 'Hazard gaps require a planning-only overview')
    parts = []
    start = 0
    for i in sorted(hidden):
        if i > start:
            parts.append(coordinates[start:i + 1])
        start = i + 1
    if start < len(coordinates) - 1:
        parts.append(coordinates[start:])
    require(bool(parts), 'Hazard areas cover the entire course')
    return {'type': 'MultiLineString', 'coordinates': parts}, names


def build_outputs(root,catalog):
    index=root/'catalog/routes/index.json'
    if not index.exists(): return {}
    registry=json.loads(index.read_text());require(registry.get('version')==1 and isinstance(registry.get('states'),dict),'Invalid route registry')
    outputs={};entries=[];seen=set()
    zones = {river['id']: river['overviewHazardAreas'] for river in catalog['rivers'] if 'overviewHazardAreas' in river}
    for state,filename in sorted(registry['states'].items()):
        require(re.fullmatch('[A-Z]{2}',state) and filename==state+'.json','Invalid route state index')
        manifest=json.loads((index.parent/filename).read_text())
        require(manifest.get('version')==1 and manifest.get('state')==state,'Route state mismatch')
        for file in manifest['routes']:
            path=safe_file(root,'catalog/routes/'+file,'catalog/routes')
            record=json.loads(path.read_text());require(record.get('state')==state,'Route registered under wrong state')
            key=(record.get('riverId'),record.get('sectionId'));require(key not in seen,'Duplicate route section');seen.add(key)
            _,metrics=validate(record,catalog,root)
            if record['status']!='reviewed' or not record['features']['display']:continue
            asset='routes/'+key[0]+'--'+key[1]+'.json'
            public={k:record[k] for k in ('version','state','riverId','sectionId','status','putIn','takeOut','catalogMiles','geometry','features','note')}
            public.update(routeMiles=metrics['routeMiles'],sourceName=record['source']['name'],sourceUrl=record['source']['url'],checkedOn=record['review']['checkedOn'])
            if 'outAndBack' in record:
                public['outAndBack'] = record['outAndBack']
            if record.get('direction',{}).get('method') == OSM_COURSE or (record.get('direction',{}).get('method') in (IMAGERY_COURSE, SHARED_COURSE, COURSE_INTERVAL) and 'license' in record):
                public['license']=record['license']
            if record.get('scope')==OVERVIEW:
                public.update(scope=OVERVIEW,overview={k:record['overviewReview'][k] for k in ('note','connections','routeReview')})
                if 'sourceSegmentReview' in record:
                    public['overview']['longSourceSegments']=[r['segment'] for r in record['sourceSegmentReview']]
                if 'distanceDiscrepancyReview' in record:
                    public['overview']['planningDistanceReview']=record['distanceDiscrepancyReview']['planningDistanceReview']
            if key[0] in zones:
                display = overview_display_parts(record, zones[key[0]])
                if display:
                    public['displayGeometry'], public['overview']['hazardGaps'] = display
            public['land']=None
            if record['features']['landOverlay']:
                land=record['landEvidence'];public.update(land=json.loads((root/land['file']).read_text()),corridorMeters=land['corridorMeters'],landCheckedOn=land['checkedOn'],landSourceUrl=land['url'],landNote='Only portions of trust-land polygons within 150 metres of the approximate river line are shown. Clipped display edges are not property boundaries or proof of river access.')
                if land.get('kind') == 'riverfront-areas':
                    aliases = RIVERFRONT_SITE_ALIASES.get(key[0], {})
                    for feature in public['land']['features']:
                        properties = feature['properties']
                        site_id = aliases.get(properties['sourceId'])
                        if site_id:
                            properties['siteId'] = site_id
                    public.update(landKind=land['kind'], landSourceName=land['sourceName'],
                                  landNote='Shading shows selected riverfront sites. Check the site rules before coming ashore. Shading alone does not establish landing permission.')
            outputs['public/'+asset]=json.dumps(public,separators=(',',':'))+'\n'
            entries.append({'riverId':key[0],'sectionId':key[1],'state':state,'file':asset,'features':record['features']})
            if record.get('scope')==OVERVIEW:entries[-1]['scope']=OVERVIEW
    outputs['public/routes/index.json']=json.dumps({'version':1,'routes':entries},indent=2)+'\n'
    return outputs

def write_or_check(root,catalog,check=False):
    return write_route_outputs(root, build_outputs(root, catalog), check=check)


def write_route_outputs(root, outputs, *, check=False):
    """Write or verify the route assets from one validated catalog build."""
    for path,content in outputs.items():
        dest=root/path
        if check: require(dest.exists() and dest.read_text()==content,'Generated route assets stale: run python3 tools/build_catalog.py')
        else:
            dest.parent.mkdir(parents=True,exist_ok=True);temp=dest.with_suffix('.tmp');temp.write_text(content);temp.replace(dest)
    # Stale public geometry must not remain accessible after a route is withdrawn.
    for path in (root/'public/routes').glob('*.json'):
        if str(path.relative_to(root)) not in outputs:
            if check: raise ValueError('Stale public route asset: '+path.name)
            path.unlink()
    return outputs
