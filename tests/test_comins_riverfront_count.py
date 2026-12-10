import json
import unittest
from pathlib import Path


class CominsRiverfrontCountTests(unittest.TestCase):
    def test_combined_maps_count_comins_once_and_keep_both_sources(self):
        root = Path(__file__).resolve().parents[1] / 'public/routes'
        for suffix, expected in (('davis-rest-stop', 6), ('mckinley-landing', 7)):
            with self.subTest(destination=suffix):
                route = json.loads((root / f'au-sable-mio--m33-roadside-park-to-{suffix}.json').read_text())
                parcels = [feature['properties'] for feature in route['land']['features']]
                comins = [parcel for parcel in parcels if parcel['sourceId'] in (46228, 46235)]
                self.assertEqual({p['sourceId'] for p in comins}, {46228, 46235})
                self.assertEqual({p['siteId'] for p in comins}, {'mi-dnr-parcel-82403'})
                self.assertEqual(len({p.get('siteId', p['sourceId']) for p in parcels}), expected)
