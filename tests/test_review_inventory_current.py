"""Local review exports track catalog truth without approving evidence or live flow."""
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tools.build_review_queue import inventory,held_access_work
R=Path(__file__).resolve().parents[1]
class CurrentReviewInventoryTests(unittest.TestCase):
 def run_inventory(self,catalog,routes=(),evidence=False):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'public/routes').mkdir(parents=True)
   (root/'public/routes/index.json').write_text(json.dumps({'routes':list(routes)}))
   if evidence:
    for state in ['AA','BB']:
     p=root/'research'/state/'access-grades'/f'{state}.json';p.parent.mkdir(parents=True)
     p.write_text(json.dumps({'points':{'Old landing':{'grade':'pending'}}}))
   before=copy.deepcopy(catalog)
   with patch('tools.build_review_queue.build',return_value=catalog):result=inventory(root)
   self.assertEqual(catalog,before)
   return result
 def sample(self,relationship='representative',hold=False):
  s=dict(id='one',putIn='Old landing',takeOut='Landing',putInAccessId='acc-a',takeOutAccessId='acc-b',mapReleased=True,mapPilot=True,mapPrecision='approximate')
  if hold:s['accessReview']='Public carry is not established.';s['mapReleased']=False
  return dict(states=[{'id':'AA'},{'id':'BB'}],rivers=[dict(id='river',name='Example',state='AA',gauge='12345678',gaugeRelationship=relationship,timing={'mode':'calibrated'},sections=[s])],accessPoints=[dict(id='acc-a',name='Landing',aliases=['Old landing','Landing'],state='AA',status='verified'),dict(id='acc-b',name='Landing',aliases=['Old landing'],state='BB',status='pending')])
 def test_reference_and_missing_gauges_do_not_become_live_models(self):
  for relationship in ['same-river-reference','other-river-reference','none']:
   with self.subTest(relationship=relationship):
    r=self.run_inventory(self.sample(relationship))['sections'][0]
    self.assertEqual(r['timing'],'unavailable');self.assertEqual(r['gaugeRelationship'],relationship)
  self.assertEqual(self.run_inventory(self.sample())['sections'][0]['timing'],'existing-model')
  self.assertEqual(self.run_inventory(self.sample(hold=True))['sections'][0]['timing'],'unavailable')
 def test_same_names_and_duplicate_aliases_preserve_state_identity(self):
  rows=self.run_inventory(self.sample(),evidence=True)['research']
  self.assertEqual({x['state']:x['accessIds'] for x in rows},{'AA':['acc-a'],'BB':['acc-b']})
  self.assertTrue(all(x['blocker']=='pending' for x in rows))
 def test_path_metadata_and_actual_review_requirements_stay_independent(self):
  route=dict(riverId='river',sectionId='one',file='routes/river--one.json',scope='river-course-overview')
  data=self.run_inventory(self.sample(hold=True),[route]);row=data['sections'][0]
  self.assertEqual(data['summary'],dict(sections=1,accessMaps=0,heldMaps=1,riverPaths=1))
  self.assertEqual(row['riverPathFile'],route['file']);self.assertEqual(row['riverPathScope'],route['scope'])
  self.assertEqual(row['reviewRequirements']['pendingEndpointIds'],['acc-b']);self.assertTrue(row['reviewRequirements']['accessReview']);self.assertTrue(row['reviewRequirements']['mapApproval']);self.assertFalse(row['reviewRequirements']['riverPathReview']);self.assertFalse(row['reviewRequirements']['distanceReview'])
  self.assertEqual(row['blocker'],'Public carry is not established.');self.assertFalse(row['released'])
 def test_every_current_section_agrees_with_catalog_and_route_index(self):
  cat=json.loads((R/'public/catalog.json').read_text());routes=json.loads((R/'public/routes/index.json').read_text())['routes'];data=self.run_inventory(cat,routes);rows={x['id']:x for x in data['sections']};paths={(x['riverId'],x['sectionId']):x for x in routes};expected={r['id']+'/'+s['id']:(r,s) for r in cat['rivers'] for s in r['sections']}
  self.assertEqual(set(rows),set(expected));self.assertEqual(data['summary']['sections'],len(expected));self.assertEqual(data['summary']['riverPaths'],len(paths))
  self.assertEqual(data['summary']['heldMaps'],sum(not s['mapReleased'] for r,s in expected.values()))
  for key,(r,s) in expected.items():
   row=rows[key];self.assertEqual(row['released'],s['mapReleased']);self.assertEqual(row['riverPath'],(r['id'],s['id']) in paths)
   if s.get('accessReview'):self.assertEqual(row['blocker'],s['accessReview']);self.assertEqual(row['timing'],'unavailable')
   if r.get('gaugeRelationship') in ['same-river-reference','other-river-reference','none']:self.assertEqual(row['timing'],'unavailable')
 def test_shared_pending_identity_is_one_task_across_multiple_sections(self):
  cat=self.sample(hold=True);second=copy.deepcopy(cat['rivers'][0]['sections'][0]);second['id']='two';cat['rivers'][0]['sections'].append(second)
  work=held_access_work(self.run_inventory(cat));self.assertEqual(work['summary'],dict(heldSections=2,sectionsWithDocumentedEndpoints=0,sectionsWithPendingEndpoints=2,uniquePendingAccessIds=1))
  self.assertEqual(work['pendingEndpointGroups'][0]['accessId'],'acc-b');self.assertEqual(work['pendingEndpointGroups'][0]['sectionIds'],['river/one','river/two'])
 def test_documented_points_do_not_release_a_section_with_an_unresolved_carry(self):
  cat=self.sample(hold=True);cat['accessPoints'][1]['status']='access-verified';work=held_access_work(self.run_inventory(cat))
  self.assertEqual(work['summary']['sectionsWithDocumentedEndpoints'],1);self.assertEqual(work['pendingEndpointGroups'],[])
  row=work['heldSectionsWithDocumentedEndpoints'][0];self.assertFalse(row['released']);self.assertEqual(row['timing'],'unavailable');self.assertEqual(row['blocker'],'Public carry is not established.')
