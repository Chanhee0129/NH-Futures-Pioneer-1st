import copy,hashlib,json,sys,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from network_public import node_id,build_network
from validate_public import validate_payload

class NetworkHistoryTests(unittest.TestCase):
    def setUp(self):
        self.p=json.loads((Path(__file__).resolve().parents[1]/'dist/data/public.json').read_text(encoding='utf8'))
        self.n=self.p['networks'][0]

    def test_exact_contract_identity_not_family_similarity(self):
        self.assertEqual(node_id('contract-one'),node_id('contract-one'))
        self.assertNotEqual(node_id('contract-one'),node_id('contract-two'))
        cpi=[n for n in self.n['nodes'] if n['family']=='CPI_YOY' and n['roles']]
        self.assertEqual(2,len(cpi));self.assertEqual(2,len({n['id'] for n in cpi}))

    def test_real_exploration_counts_and_exclusions(self):
        c=self.n['counts']
        self.assertEqual((188,7,12,60,51),(c['stationarity_tested'],c['stationarity_pass'],c['tested_pairs'],c['lag_tests'],c['lag_success']))
        self.assertEqual(12,sum(r['valid'] for r in self.n['relations']))
        self.assertEqual(4,sum(r['selection']=='SELECTED' for r in self.n['relations']))
        self.assertEqual(8,sum(r['selection']=='RANK_EXCLUDED' for r in self.n['relations']))

    def test_no_fabricated_connections_for_screening_exclusions(self):
        used={r[k] for r in self.n['relations'] for k in ['leader_id','follower_id','future_id']}
        excluded=[n for n in self.n['nodes'] if n['kind']=='EVENT' and not n['roles']]
        self.assertEqual(181,len(excluded));self.assertFalse(used&{n['id'] for n in excluded})

    def test_network_link_is_historical_not_latest_fallback(self):
        self.assertTrue(all(h['network_id']==self.n['id'] for h in self.p['history'] if h['date']<'2026-12-11'))
        newer=[h for h in self.p['history'] if h['date']=='2026-12-11']
        self.assertEqual(len(newer),4)
        self.assertTrue(all(h['network_id']!=self.n['id'] and h['policy_version']=='MIDPOINT' for h in newer))
        graph=next(n for n in self.p['networks'] if n['id']==newer[0]['network_id'])
        self.assertEqual(100,len(graph['relations']))
        self.assertEqual({'ZT-2','ZT-4','MES-2','MES-3'},{r['id'] for r in graph['relations'] if r['selection']=='SELECTED'})
        self.assertFalse(any(h['date']=='2026-12-10' for h in self.p['history']))
        self.p['networks'][0]['frozen_at']='2026-12-11T08:30:00+09:00'
        with self.assertRaises(AssertionError):validate_payload(self.p)

    def test_unrecorded_node_or_raw_contract_field_rejected(self):
        self.n['relations'][0]['leader_id']='E-'+'0'*16
        with self.assertRaises(AssertionError):validate_payload(self.p)
        self.setUp();self.n['nodes'][0]['raw_contract']='restricted'
        with self.assertRaises(ValueError):validate_payload(self.p)

    def test_only_recorded_ordinal_scores_no_synthetic_weights(self):
        self.assertTrue(all(type(r['llm_score']) is int and 0<=r['llm_score']<=3 for r in self.n['relations']))
        self.n['relations'][0]['attention_weight']=.99
        with self.assertRaises(ValueError):validate_payload(self.p)

    def test_graph_extends_to_new_product_without_hardcoded_ui_asset_list(self):
        # Synthetic schema fixture only; never part of the published dataset.
        n=copy.deepcopy(self.n);n['id']='N-'+'0'*16;n['scope']='FROZEN_ONLY'
        n['nodes'].append(dict(id='F-MNQ',kind='FUTURE',family='FUTURES',label='MNQ',roles=['FUTURES'],screening='NOT_APPLICABLE'))
        n['relations'][0].update(asset='MNQ',future_id='F-MNQ')
        self.p['networks'].append(n)
        self.assertTrue(validate_payload(self.p))

    def test_new_freeze_does_not_borrow_old_research_or_missing_scores(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp);(source/'frozen').mkdir()
            rank=dict(relation_id='fixture',leader='contract-one',follower='contract-two',leader_family='CPI_YOY',follower_family='RECESSION',asset='MES',co_movement=1,mapping_sign=-1,lag=1,status='OK',per_product_selected=False)
            path=source/'frozen/ranks.json';path.write_text(json.dumps([rank]),encoding='utf8')
            (source/'frozen/manifest.json').write_text(json.dumps(dict(ranks_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),frozen_at='2026-12-11T08:00:00+09:00',files=[])),encoding='utf8')
            with patch.dict('os.environ',{'FAG_RESEARCH_GRAPH_DIR':str(source)}):n=build_network(source,{})
            self.assertEqual('FROZEN_ONLY',n['scope']);self.assertIsNone(n['counts']['tested_pairs'])
            self.assertIsNone(n['relations'][0]['llm_score']);self.assertIsNone(n['relations'][0]['product_rank'])

if __name__=='__main__':unittest.main()
