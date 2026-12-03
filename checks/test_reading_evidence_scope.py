"""Public-path regressions for the introduction and the fixed-edition reading guide."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from knowledge_hub import briefs, guided
from knowledge_hub.sources import parse_arxiv_html
from knowledge_hub.store import KnowledgeStore
from test_v11_briefs import ANSWER, pick


SOURCE = 'https://arxiv.org/html/2601.12345v1'
IMPROVEMENT = 'We use only one denoising step, reducing the cost of synthesizing a novel view.'
UNCHECKED = 'Determinism across chips of the same model was not studied.'
BACK_REFERENCE = ('Until they are answered, our measurements support only option (iii) of Sect. 4, '
                  'in which the reference is produced on the device that later checks it.')
ALTERNATE_LIMIT = 'Our evaluation is limited to static collections and does not cover online updates.'


def paper(extra=()):
    article = pick([('S1', '1 Method'), ('method', IMPROVEMENT),
                    ('S2', '2 Results'), ('result', 'On paired inputs the new ranking improves recall to 71%.'),
                    *extra], key='arxiv:2601.12345')
    article['item']['id'] = '1'
    article['version'].update(id='2', source_url=SOURCE)
    return article


def generate(article, limit, choose=lambda rows: 'missing', highlight=None):
    def stream(config, messages, **options):
        source = json.loads(messages[-1]['content'])
        rows = source['source']
        focus = source['intro_focus']['highlight'][0]
        value = {**ANSWER, 'l2': {**ANSWER['l2'], 'limits':limit, 'metrics':'在配對輸入上，新的排名策略將召回率提升至 71%。'},
                 'intro_evidence':{'change':focus, 'highlight':focus, 'limits':choose(rows)}}
        if highlight:
            value['l1'] = {**value['l1'], 'highlight':highlight}
        yield json.dumps(value)

    model = briefs.model_generator(SimpleNamespace(model='fixture', structured=True), stream)
    return briefs.build_brief(article, model, max_attempts=1)


class IntroductionScope(unittest.TestCase):
    def test_schema_missing_with_spurious_model_prose_keeps_other_fields_and_shows_gap(self):
        article = paper()
        raw = generate(article, '作者宣稱能應用於所有場景。')
        self.assertEqual(raw['state'], 'ready', raw['error'])
        for card in (raw, briefs.with_source_intro(raw, article)):
            self.assertEqual(card['l1'], ANSWER['l1'])
            self.assertEqual(card.get('limits_source', {}).get('state'), 'missing')
            self.assertNotIn('所有場景', briefs.reading_detail(card, 'limits'))
            self.assertIn('未交代', briefs.reading_detail(card, 'limits'))
            self.assertNotIn('limits', card.get('intro_sources', {}))

    def test_exact_selected_boundary_survives_cache_reread_with_two_choices_in_one_paragraph(self):
        article = paper([('S3', '3 Limitations'),
                         ('limits', 'A limitation is that the calibration cannot recover missing timestamps. '
                          + ALTERNATE_LIMIT)])
        def choose(rows):
            return next(r['id'] for r in rows if r['role']=='limits' and r['text']==ALTERNATE_LIMIT)
        raw = generate(article, ALTERNATE_LIMIT, choose)
        self.assertEqual(raw['state'], 'ready', raw['error'])
        for card in (raw, briefs.with_source_intro(raw, article)):
            self.assertEqual(card['reading_evidence']['limits'], {'quote':ALTERNATE_LIMIT, 'anchor':'limits'})
            self.assertIn(ALTERNATE_LIMIT, briefs.reading_detail(card, 'limits'))

    def test_unsupported_limitation_is_replaced_with_the_selected_source_excerpt(self):
        article = paper([('S3','3 Limitations'),('limited', ALTERNATE_LIMIT)])
        raw = generate(article, '作者僅在火星使用 99 個節點測試。',
                       lambda rows: next(r['id'] for r in rows if r['role']=='limits'))
        self.assertEqual(raw['state'], 'ready', raw['error'])
        self.assertEqual(raw['limits_source']['reason'], 'model_claim_replaced')
        self.assertEqual(raw['limits_source']['anchor'], 'limited')
        self.assertNotIn('火星', raw['l2']['limits'])
        self.assertIn(ALTERNATE_LIMIT, raw['l2']['limits'])

    def test_cross_chip_evaluation_claim_cannot_reverse_the_authors_stated_gap(self):
        article = paper([('S3','3 Limitations'), ('scope', UNCHECKED)])
        false_claim = '實驗已在不同晶片上驗證結果完全相同。'
        raw = generate(article, false_claim, lambda rows: next(r['id'] for r in rows if r['role']=='limits'))
        self.assertEqual(raw['state'], 'ready', raw['error'])
        for card in (raw, briefs.with_source_intro(raw, article)):
            self.assertNotIn(false_claim, card['l2']['limits'])
            self.assertIn(UNCHECKED, card['l2']['limits'])

    def test_a_measure_from_another_role_cannot_support_the_highlight(self):
        raw = generate(paper(), '未交代', highlight='作者調整生成方法，得到 71% 的召回率。')
        self.assertEqual(raw['state'], 'degraded')
        self.assertIn('highlight', raw['error'])

    def test_highlight_decimal_must_match_its_assigned_sentence_even_without_a_unit(self):
        article = paper()
        article['version']['blocks'][1]['text'] = (
            'We use an independent calibration threshold of 0.47.')
        for value, state in (('0.47', 'ready'), ('0.48', 'degraded')):
            with self.subTest(value=value):
                claim = f'作者改採獨立校準程序，把判定閾值設為 {value}。'
                result = generate(article, '未交代', highlight=claim)
                self.assertEqual(result['state'], state, result['error'])
                if state == 'ready':
                    self.assertEqual(result['l1']['highlight'], claim)
                else:
                    self.assertIn('highlight', result['error'])

    def test_quoted_publisher_phrase_must_be_in_the_selected_highlight_passage(self):
        raw = generate(paper(), '未交代', highlight='作者說這次實作的是「paired inputs the new ranking」。')
        self.assertEqual(raw['state'], 'degraded')
        self.assertIn('highlight', raw['error'])

    def test_cached_boundary_not_offered_to_the_model_is_a_gap(self):
        article = paper([('S3','3 Limitations'), *[
            ('limit'+suffix, f'We did not test generalization to {suffix} hardware.')
            for suffix in ('copper','silver','iron','nickel')]])
        choices = [r for r in briefs._model_passages(article) if r['role']=='limits']
        self.assertNotIn('limitnickel', [c['anchor'] for c in choices])
        forged = {**ANSWER, 'mode':'model', 'state':'ready', 'limits_source':{
            'state':'excerpt','reason':'exact_quote','version_id':'2','passage_id':'P12',
            'anchor':'limitnickel','quote':'We did not test generalization to nickel hardware.'}}
        card = briefs.with_source_intro(forged, article)
        self.assertEqual(card['limits_source']['state'], 'missing')
        self.assertNotIn('nickel', briefs.reading_detail(card, 'limits'))

    def test_limit_does_not_end_at_reference_abbreviation_or_outrank_explicit_untested_scope(self):
        article = paper([('S3','3 Discussion'),('design',BACK_REFERENCE),('untested',UNCHECKED)])
        card = briefs.with_source_intro(ANSWER, article)
        self.assertEqual(card['reading_evidence']['limits']['quote'], UNCHECKED)
        passages = [p['text'] for p in briefs._model_passages(article) if p['role']=='limits']
        self.assertFalse(any(p.endswith('Sect.') for p in passages))


class GuideScope(unittest.TestCase):
    def make_guide(self, paragraph):
        with TemporaryDirectory() as tmp:
            store = KnowledgeStore(Path(tmp)/'fixture.db')
            html = f'<article><h1>Edge evaluation</h1><h2>1 Method</h2><p id="method">{paragraph}</p></article>'
            item_id, v_id, _ = store.upsert_parsed_entry(parse_arxiv_html(html.encode(), SOURCE))
            item = store.get_item(item_id)
            version = item['versions'][0]
            _, evidence, choices = guided._catalog(item, version, {})
            return guided._tasks(evidence, choices), guided.guide(store, item_id, v_id, {})

    def test_source_fallback_identifies_the_exact_original_and_coverage(self):
        _, guide = self.make_guide(UNCHECKED)
        self.assertEqual(guide.get('source_url'), SOURCE)
        self.assertEqual(guide.get('scope'), 'full')

    def test_one_step_improvement_is_not_evidence_of_a_limit_on_either_route(self):
        tasks, local = self.make_guide(IMPROVEMENT)
        self.assertIsNone(tasks['limits'])
        section = next(s for s in local['sections'] if s['kind']=='limits')
        self.assertEqual((section['missing'], section['citations']), (True, []))

    def test_historical_gap_closed_by_the_current_experiment_is_not_a_study_limitation(self):
        tasks, local = self.make_guide('Before this study, the method was not tested on live streams. '
                                       'Here we evaluate the method on two live streams.')
        self.assertIsNone(tasks['limits'])
        self.assertTrue(next(s for s in local['sections'] if s['kind']=='limits')['missing'])

    def test_explicit_untested_scope_has_a_bound_excerpt_on_both_routes(self):
        tasks, local = self.make_guide(UNCHECKED)
        self.assertIsNotNone(tasks['limits'])
        self.assertEqual(tasks['limits']['quote'], UNCHECKED)
        section = next(s for s in local['sections'] if s['kind']=='limits')
        self.assertEqual([c['quote'] for c in section['citations']], [UNCHECKED])

    def test_schema_and_validator_allow_the_entire_assigned_boundary_sentence(self):
        quote = ('Our evaluation is limited to offline collections assembled by the device owner, with '
                 + 'independently verified storage and calibration settings, ' * 5
                 + 'and does not cover changes to the online service configuration.')
        tasks = {'limits':{'id':'E7', 'quote':quote}}
        text_schema = guided._schema(tasks)['properties']['limits']['properties']['text']
        self.assertGreaterEqual(text_schema['maxLength'], len(quote))
        rows = list(guided._task_rows({'limits':{'id':'E7','text':quote}}, tasks, ['limits']))
        self.assertEqual(rows[0]['ids'], ['E7'])

    def test_follow_on_question_cannot_use_measure_masked_out_of_its_evidence_task(self):
        task = {'id':'E1','quote':'Recall improves to 71%.', 'context':'Latency changes by … ms.'}
        tasks = {'chips':dict.fromkeys(('mechanism','evidence','boundary'), task)}
        chips = {'mechanism':{'id':'E1','question':'如何核對保留下來的資料？'},
                 'evidence':{'id':'E1','question':'不同條件下延遲達 99 ms 的原因是什麼？'},
                 'boundary':{'id':'E1','question':'這個比較適用在哪一種條件？'}}
        with self.assertRaisesRegex(ValueError, 'invalid_citation'):
            list(guided._task_rows({'chips':chips}, tasks, ['chips']))
