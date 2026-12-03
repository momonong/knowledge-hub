"""Compare assignments, not just the set of numbers in an L4 citation."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from knowledge_hub.followup import Followups
from knowledge_hub.sources import parse_arxiv_html
from knowledge_hub.store import KnowledgeStore


PAPER = 'https://arxiv.org/html/2612.01153v1'
RATES = ('Compared with uniform sampling from the experience store, grouping alone raises MiniGrid success '
         'from 56.17% to 56.64% (Fig. 5(a)) and lines cleared per Tetris episode from 0.84 to 0.94.')
VARIANCE = ('Why uniform deduplication alone is insufficient on sparse rewards: On MiniGrid, uniform Grouping '
            '(56.64±18.78%) yields virtually no mean gain over random sampling (56.17±6.24%) and triples '
            'cross-seed variance because rare goal-reaching trajectories receive no priority over routine '
            'exploratory steps.')
INVERTED = ('此結果是基於 uniform sampling 的隨機性與變異數較高，且 grouping alone 在稀疏獎勵下僅能減少重複失敗，'
            '無法解決重要軌跡缺乏優先權的問題。')
SPEED = 'CPU decoding speed decreases by 23%, whereas NPU decoding speed decreases by 1.3%.'
NO_INCREASE = 'The CPU shows no higher variance than the NPU.'
COORDINATED = 'The CPU reports 2× throughput and the NPU reports 4× throughput.'
NOTATION = r'CPU reports 2\times throughput, whereas NPU reports 4\times throughput.'
TABLE = 'CPU: 2× throughput; NPU: 4× throughput.'
MEASUREMENTS = ('The CPU attains 80% precision and 63% recall, whereas the NPU attains 91% precision '
                'and 72% recall.')


class ComparisonFollowups(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name)/'reading.db'
        self.store = KnowledgeStore(self.db)
        html = ('<article><h1>Comparison study</h1><h2>3 Results</h2>'
                f'<p id="rates">{RATES}</p><p id="limits">{VARIANCE}</p>'
                f'<p id="hardware">{MEASUREMENTS}</p><p id="speed">{SPEED}</p>'
                f'<p id="coord">{COORDINATED}</p><p id="table">{TABLE}</p>'
                f'<p id="notation">{NOTATION}</p><p id="no-gain">{NO_INCREASE}</p></article>').encode()
        iid, vid, _ = self.store.upsert_parsed_entry(parse_arxiv_html(html, PAPER))
        self.item = self.store.get_item(iid)
        self.version = self.store.select_version(self.item['versions'], vid)
        self.service = Followups(self.store, {'primary':SimpleNamespace(model='fixture', structured=True)})

    def run_turn(self, field, claim, anchor, quotes, key='comparison'):
        def stream(_config, messages, **options):
            evidence = json.loads(messages[-1]['content'])['evidence']
            refs = [next(r['id'] for r in evidence if r['quote']==quote) for quote in quotes]
            for kind in ('evidence','limits','inference'):
                yield json.dumps({'kind':kind, 'text':claim if kind==field else '原文未交代',
                                  'ids':refs if kind==field else []})

        with patch('knowledge_hub.model_stream.stream_model', side_effect=stream):
            events = list(self.service.run(self.item, self.version, '兩個方法的結果有何差別？',
                                           anchor, key, quote=quotes[0]))
        self.assertEqual(events[-1][0], 'done', events[-1])
        return events[0][1]['id'], next(s for event,s in events if event=='section' and s['kind']==field)

    def test_real_variance_reversal_uses_the_original_and_records_the_reason(self):
        tid, shown = self.run_turn('limits', INVERTED, 'limits', [VARIANCE])
        self.assertNotIn(INVERTED, shown['text'])
        self.assertIn(VARIANCE, shown['text'])
        self.assertEqual(shown['citations'][0]['anchor'], 'limits')
        self.assertEqual(shown['attribution']['reason'], 'comparison_attribution_unverified')
        self.assertEqual(shown['attribution']['original_text_sha256'], hashlib.sha256(INVERTED.encode()).hexdigest())
        self.assertEqual(self.service.get(tid)['sections'][1], shown)

    def test_confirmed_variance_owner_and_reported_rate_assignment_keep_natural_answers(self):
        cases = (('limits','grouping 的跨種子變異數較高。','limits',[VARIANCE]),
                 ('limits','分組的變異數為原本的三倍。','limits',[VARIANCE]),
                 ('evidence','在 MiniGrid 上，uniform sampling 的成功率為 56.17%，而僅加上 grouping 時的成功率提升至 56.64%。',
                  'rates',[RATES,VARIANCE]))
        for i,(kind,claim,anchor,quotes) in enumerate(cases):
            with self.subTest(claim=claim):
                _, shown = self.run_turn(kind,claim,anchor,quotes,str(i))
                self.assertEqual(shown['text'], claim)

    def test_swapping_methods_or_metrics_in_one_citation_cannot_be_published_as_a_comparison(self):
        cases = ((True, 'NPU 的精確率為 91%，召回率為 72%；CPU 的精確率為 80%，召回率為 63%。'),
                 (False, 'CPU 的精確率為 91%，召回率為 72%；NPU 的精確率為 80%，召回率為 63%。'),
                 (False, 'CPU 的精確率為 63%，召回率為 80%；NPU 的精確率為 91%，召回率為 72%。'),
                 (False, 'CPU 的損失為 63%，NPU 的損失為 72%。'))
        for i,(valid,claim) in enumerate(cases):
            with self.subTest(claim=claim):
                _, shown = self.run_turn('evidence',claim,'hardware',[MEASUREMENTS],str(i))
                if valid:
                    self.assertEqual(shown['text'], claim)
                else:
                    self.assertIn(MEASUREMENTS, shown['text'])
                    self.assertNotIn(claim, shown['text'])

    def test_numeric_direction_and_its_owner_must_fit_the_same_result(self):
        cases = ((True, 'CPU 解碼速度降低 23%，NPU 降低 1.3%。'),
                 (False, 'CPU 解碼速度降低 1.3%，NPU 降低 23%。'),
                 (False, 'CPU 解碼速度提升 23%，NPU 降低 1.3%。'))
        for i,(valid,claim) in enumerate(cases):
            with self.subTest(claim=claim):
                _, shown = self.run_turn('evidence', claim, 'speed', [SPEED], str(i))
                if valid:
                    self.assertEqual(shown['text'], claim)
                else:
                    self.assertIn(SPEED, shown['text'])

    def test_coordinated_clauses_with_new_subjects_do_not_share_measurements(self):
        for anchor, quote in [('coord', COORDINATED), ('table', TABLE)]:
            for i, (claim, valid) in enumerate((('CPU 的吞吐量為 2×，NPU 的吞吐量為 4×。', True),
                                               ('CPU 的吞吐量為 4×，NPU 的吞吐量為 2×。', False))):
                with self.subTest(anchor=anchor, valid=valid):
                    _, shown = self.run_turn('evidence', claim, anchor, [quote], anchor + str(i))
                    if valid:
                        self.assertEqual(shown['text'], claim)
                    else:
                        self.assertIn(quote, shown['text'])

    def test_a_negated_source_comparison_cannot_support_an_affirmative_claim(self):
        _, shown = self.run_turn('limits', 'CPU 的變異數較高。', 'no-gain', [NO_INCREASE])
        self.assertIn(NO_INCREASE, shown['text'])

    def test_published_fallback_keeps_the_selected_citation_verbatim(self):
        claim = 'CPU 吞吐量為 4×，NPU 吞吐量為 2×。'
        tid, shown = self.run_turn('evidence', claim, 'notation', [NOTATION])
        self.assertIn(NOTATION, shown['text'])
        self.assertEqual(shown['attribution']['citation_id'], shown['citations'][0]['id'])
        self.assertEqual(self.service.history(self.item['id'], self.version['id'])[0]['sections'][0], shown)
        self.assertEqual(self.service.get(tid)['sections'][0], shown)

    def test_qualitative_inversion_without_a_digit_is_checked(self):
        for i,claim in enumerate(('均勻取樣的跨種子變異數增加了三倍。', 'grouping 的跨種子變異數較低。',
                                  'grouping 的變異數並未較高。', 'grouping 的變異數為原本的四倍。',
                                  '均勻取樣的變異數上升。')):
            _, shown = self.run_turn('limits', claim, 'limits', [VARIANCE], str(i))
            self.assertIn(VARIANCE, shown['text'])

    def test_reopening_a_legacy_turn_repairs_every_reader_without_rewriting_history(self):
        tid, _ = self.run_turn('limits', INVERTED, 'limits', [VARIANCE])
        with self.store._connect() as conn:
            raw = json.loads(conn.execute('SELECT sections_json FROM followup_turns WHERE id=?',(tid,)).fetchone()[0])
            raw[1].pop('attribution', None)
            raw[1]['text'] = INVERTED
            previous = json.dumps(raw, ensure_ascii=False)
            conn.execute('UPDATE followup_turns SET sections_json=? WHERE id=?',(previous,tid))
        reopened = Followups(KnowledgeStore(self.db))
        with patch('knowledge_hub.model_stream.stream_model', side_effect=AssertionError('reopened sent again')):
            history = reopened.history(self.item['id'],self.version['id'])
            replay = list(reopened.run(self.item,self.version,'兩個方法的結果有何差別？','limits','comparison',quote=VARIANCE))
        self.assertEqual(len(history),1)
        self.assertTrue(replay[0][1]['replayed'])
        sections = [history[0]['sections'][1], reopened.get(tid)['sections'][1], replay[2][1]]
        for section in sections:
            self.assertNotIn(INVERTED, section['text'])
            self.assertIn(VARIANCE, section['text'])
            self.assertEqual(section['attribution']['original_text_sha256'], hashlib.sha256(INVERTED.encode()).hexdigest())
        with self.store._connect() as conn:
            self.assertEqual(conn.execute('SELECT sections_json FROM followup_turns WHERE id=?',(tid,)).fetchone()[0], previous)
