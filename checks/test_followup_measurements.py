"""A requested measurement must be present in the evidence offered to the reader."""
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

PAPER = 'https://arxiv.org/html/2612.04358v1'
QUESTION = '作者有沒有報告這個模型部署在量產車後的每公里耗電量 kWh/km？'
LATENCY = ('Generating skeletal maps at inference and conditioning the action expert on their features '
           'reduces success by 3.0 points while requiring an additional model forward pass, which raises '
           'inference latency 2.1×, from 113.7 to 237.9 ms, under the same runtime optimizations.')


class MeasurementFollowups(unittest.TestCase):
    def run_case(self, question, source, answer, additional=None):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = KnowledgeStore(Path(temp.name)/'test.db')
        extra = f'<p id="additional">{additional}</p>' if additional else ''
        html = f'<article><h1>Paper</h1><h2>Results</h2><p id="result">{source}</p>{extra}</article>'.encode()
        iid, vid, _ = store.upsert_parsed_entry(parse_arxiv_html(html, PAPER))
        item = store.get_item(iid)
        version = store.select_version(item['versions'], vid)
        routes = {'primary': SimpleNamespace(model='fixture', structured=True)}
        service = Followups(store, routes)

        def stream(_config, messages, **opts):
            refs = json.loads(messages[-1]['content'])['evidence']
            chosen = [next(c['id'] for c in refs if c['quote'] == q) for q in (source, additional) if q]
            for kind in ('evidence','limits','inference'):
                yield json.dumps({'kind':kind, 'text':answer if kind!='limits' else '原文未交代',
                                  'ids':chosen if kind!='limits' else []})

        args = (item, version, question,'result','measure')
        with patch('knowledge_hub.model_stream.stream_model',side_effect=stream):
            events = list(service.run(*args,quote=source))
        self.assertEqual(events[-1][0], 'done', events[-1])
        return service, args, events

    def test_soma_request_uses_auditable_gaps_for_unrelated_latency(self):
        _, _, events = self.run_case(QUESTION, LATENCY, '增加骨架輸入時，延遲從 113.7 提升到 237.9 ms。')
        for kind, shown in events[1:-1]:
            self.assertEqual(kind, 'section')
            self.assertTrue(shown['missing'])
            self.assertEqual((shown['text'], shown['citations']), ('原文未交代', []))
            if shown['kind'] != 'limits':
                self.assertEqual(shown['attribution']['reason'], 'requested_measurement_absent')

    def test_reopening_historical_excerpt_uses_the_stored_question_and_preserves_raw_rows(self):
        old_text = f'比較對象與結果的對應需核對。作者原文寫道「{LATENCY}」。'
        digest = hashlib.sha256('historical generated answer'.encode()).hexdigest()
        service, args, events = self.run_case('這段結果如何比較？', LATENCY, '作者報告推論延遲。')
        tid = events[0][1]['id']
        original = service.get(tid)['sections']
        for s in (original[0], original[2]):
            s.update(text=old_text, attribution={'presentation':'source_excerpt','reason':'comparison_attribution_unverified',
                                                'original_text_sha256':digest,'citation_id':s['citations'][0]['id']})
        payload = json.dumps(original, ensure_ascii=False)
        with service.store._connect() as db:
            db.execute('UPDATE followup_turns SET question=?,sections_json=? WHERE id=?',(QUESTION,payload,tid))
        again = Followups(service.store)
        with patch('knowledge_hub.model_stream.stream_model',side_effect=AssertionError('unexpected request')):
            replay = list(again.run(args[0],args[1],QUESTION,*args[3:],quote=LATENCY))
        self.assertTrue(replay[0][1]['replayed'])
        for result in (again.get(tid)['sections'], again.history(args[0]['id'],args[1]['id'])[0]['sections'],
                       [v for e,v in replay if e == 'section']):
            self.assertTrue(all(s['missing'] and s['citations'] == [] for s in result))
            self.assertEqual(result[0]['attribution']['original_text_sha256'], digest)
        with service.store._connect() as db:
            self.assertEqual(db.execute('SELECT sections_json FROM followup_turns WHERE id=?',(tid,)).fetchone()[0], payload)

    def test_a_related_citation_supplies_the_answer_when_another_one_reports_latency(self):
        source = 'The vehicle consumed 180 Wh/km.'
        service, _, events = self.run_case(QUESTION, LATENCY, '作者測得推論延遲 237.9 ms。', additional=source)
        shown = events[1][1]
        self.assertIn(source, shown['text'])
        self.assertNotIn('237.9', shown['text'])
        self.assertEqual([c['anchor'] for c in shown['citations']], ['additional'])
        self.assertEqual(service.get(events[0][1]['id'])['sections'][0], shown)

    def test_measurement_scope_distinguishes_quantities_and_accepts_equivalent_units(self):
        cases = [
            (QUESTION, 'The accelerator uses 18 J/ms.', '耗電量為 18 J/ms。', 'missing'),
            (QUESTION, 'The battery stores 18 kWh.', '電池的容量為 18 kWh。', 'missing'),
            (QUESTION, 'Energy intensity (kWh/km) was not measured; latency was 15 ms.', '延遲為 15 ms。', 'missing'),
            (QUESTION, 'Energy consumption was 180 Wh/km.', '每公里耗電量為 0.18 kWh/km。', 'natural'),
            (QUESTION, 'Energy intensity (kWh per 100 km) was 18.', '每公里耗電量為 0.18 kWh/km。', 'natural'),
            (QUESTION, 'Energy consumption was 180 Wh/km.', '每公里耗電量為 180 kWh/km。', 'excerpt'),
            ('每次推論需要多少毫秒？', LATENCY, '推論延遲可為 113.7 ms。', 'supported'),
            ('每次推論需要多少毫秒？', 'The latency range is 113.7–237.9 ms.', '推論延遲可為 113.7 ms。', 'natural'),
            (QUESTION, 'Energy per distance was 180 watt-hours per kilometer.', '每公里耗電量為 0.18 kWh/km。', 'natural'),
            ('車輛的耗電與推論延遲（kWh/km 和 ms），各是多少？', 'The device draws 40 W.', '功率為 40 W。', 'missing'),
            ('作者報告裝置功率是多少 W？', 'The device draws 2 MW.', '功率為 2 mW。', 'excerpt'),
            ('作者報告裝置功率是多少 W？', 'The device draws 2 MW.', '功率為 2000 kW。', 'natural'),
            ('電池容量是多少 Wh？', 'Stored energy is 2 MWh.', '容量為 2 mWh。', 'excerpt'),
            ('作者報告的能量是多少 J？', 'Energy use was 2 MJ.', '消耗了 2 mJ。', 'excerpt'),
            ('電池容量是多少 Wh？', 'Energy use was 2 kWh/hour.', '容量為 2 kWh。', 'missing'),
            ('作者測得的功率是多少 W？', 'The device consumed 150 Wh.', '作者測得 150 Wh。', 'missing'),
            ('每次推論需要多少秒？', 'Inference takes 120 ms.', '每次推論需要 0.12 秒。', 'natural'),
            ('作者測得的耗電 kWh/km 和延遲 ms 分別是多少？', 'Inference takes 120 ms.',
             '作者測得延遲 120 ms。', 'natural'),
            ('作者測得的耗電 kWh/km 和延遲 ms 分別是多少？', 'The device needs 60 W.',
             '作者測得功率 60 W。', 'missing'),
            ('這個架構的特點是什麼？', 'Inference takes 120 ms.', '作者測得延遲 120 ms。', 'natural'),
            ('在 10 ms 的限制下，作者如何表示動作？', 'Actions use a visual code.',
             '作者使用視覺代碼表示動作。', 'natural'),
        ]
        for question, source, answer, expected in cases:
            with self.subTest(question=question, source=source, answer=answer):
                _, _, events = self.run_case(question, source, answer)
                shown = events[1][1]
                if expected == 'natural':
                    self.assertEqual(shown['text'], answer)
                elif expected == 'supported':
                    self.assertFalse(shown['missing'])
                    self.assertIn(source, shown['citations'][0]['quote'])
                elif expected == 'excerpt':
                    self.assertIn(source, shown['text'])
                    self.assertNotIn(answer, shown['text'])
                else:
                    self.assertEqual((shown['missing'], shown['text'], shown['citations']), (True, '原文未交代', []))
