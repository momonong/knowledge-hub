"""Reader-facing regressions for first impressions and fixed-edition artwork."""
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from wsgiref.util import setup_testing_defaults

from knowledge_hub import briefs, sources, visuals
from knowledge_hub.editions import ArticleEditions
from knowledge_hub.store import KnowledgeStore
from knowledge_hub.web import create_app
from test_v11_briefs import ANSWER, pick


PAPER = 'https://arxiv.org/html/2601.12345v3'
PDF = PAPER.replace('/html/', '/pdf/')
PNG = b'\x89PNG\r\n\x1a\nfixture'
HTML = b'''<article><h1>Allocation under contention</h1>
<section id="S2"><h2>2 Method</h2><p id="method">We divide the pool into fixed-size blocks.
The allocator reuses blocks across tenants as illustrated in <a href="#F1">Figure 1</a>.</p>
<figure id="F1"><picture><source srcset="figs/blocks.png 2x"><img data-src="figs/blocks.png"></picture>
<figcaption>Figure 1: Block allocation. Requests share a pool of fixed-size blocks.</figcaption></figure></section>
<section id="S3"><h2>3 Results</h2><p id="result">On the long queue, latency falls from 42 ms
to 18 ms with block reuse (<a href="#T1">Table 1</a>).</p>
<figure id="T1"><figcaption>Table 1: Latency on the long queue.</figcaption>
<table><tr><th>Policy</th><th>Latency</th></tr><tr><td>Block reuse</td><td>18 ms</td></tr></table></figure></section></article>'''


def get(app, path, version):
    env = {}
    setup_testing_defaults(env)
    env.update(PATH_INFO=path, QUERY_STRING=f'version={version}', HTTP_HOST='localhost')
    reply = []
    body = b''.join(app(env, lambda status, headers: reply.append(status)))
    return int(reply[0].split()[0]), body


class ArticlePresentation(unittest.TestCase):
    def test_document_relative_lazy_images_stay_inside_the_fixed_edition(self):
        panel = visuals.extract(HTML, PAPER)['panels'][0]
        self.assertEqual(panel['images'], [PAPER + '/figs/blocks.png'])
        for bad in ('../other.png', '2601.12345v4/other.png', '//example.org/i.png',
                    PAPER.replace('v3','v2') + '/i.png', 'https://example.org/i.png'):
            self.assertIsNone(visuals.image_url(PAPER, bad))

    def test_figure_inside_a_layout_table_uses_the_authors_picture(self):
        html = b'''<figure id="F2"><table><tr><td><picture>
          <source srcset="figs/layers.PNG 1x"><img src="placeholder.png">
          </picture></td><td><img data-srcset="figs/result.jpg 1x" src="placeholder.png"></td></tr></table>
          <figcaption>Figure 2: Stages of the model.</figcaption></figure>
          <table id="layout"><tr><td>unlabelled layout</td></tr></table>'''
        panels = visuals.extract(html, PAPER)['panels']
        self.assertEqual(len(panels), 1)
        self.assertEqual(panels[0]['kind'], 'figure')
        self.assertEqual(panels[0]['images'], [PAPER + '/figs/layers.PNG', PAPER + '/figs/result.jpg'])
        self.assertEqual(panels[0]['rows'], [])
        self.assertFalse(panels[0].get('image_cells'))
        self.assertEqual(visuals.media_type(panels[0]['images'][0], PNG), 'image/png')

    def test_first_screen_keeps_named_dataset_conditions_readable(self):
        limit = r'只用驗證集 $\mathcal{X}_{\mathrm{val}}$ 選擇技能，未使用測試集 $\mathcal{X}_{\mathrm{test}}$ 的分數。'
        brief = {'l1':{'change':'用執行過的經驗修改流程。'}, 'l2':{'limits':limit}}
        shown = briefs.introduction(brief)[1]
        self.assertIn('只用驗證集 X', shown)
        self.assertIn('未使用測試集 X', shown)
        self.assertNotIn('$', shown)
        self.assertNotIn('\\', shown)
        self.assertEqual(brief['l2']['limits'], limit)

    def test_named_knowledge_echo_compares_the_two_uses_instead_of_repeating_an_index_title(self):
        from knowledge_hub.knowledge_recall import _echo
        new = '把任務拆成多輪呼叫，在 zero-shot 多語情感分類下沒有提升 F1。'
        old = '將多個領域的資料集組合成檢索評測，對照詞彙與密集檢索的泛化及成本。'
        echo = _echo('zero shot', (new,), old)
        self.assertIn('零樣本', echo)
        self.assertIn('多語情感分類', echo)
        self.assertIn('泛化及成本', echo)

    def test_after_online_read_reopened_offline_app_serves_identical_bytes_and_paragraph_links(self):
        assets = {PAPER: HTML, PAPER + '/figs/blocks.png': PNG}
        def fetch(url):
            if url not in assets:
                raise OSError('publisher unavailable')
            return assets[url]
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / 'knowledge.sqlite3'
            item, version, _ = KnowledgeStore(db).upsert_parsed_entry(sources.parse_arxiv_html(HTML, PAPER))
            path = f'/items/{item}'
            online = create_app(db, fetch=fetch)
            self.assertEqual(get(online, path+'/visuals', version)[0], 200)
            self.assertEqual(get(online, path+'/visuals/0/0', version), (200, PNG))
            offline = create_app(db, cached_only=True)
            self.assertEqual(get(offline, path+'/visuals/0/0', version), (200, PNG))
            body = get(offline, path, version)[1].decode()
            self.assertIn('href="#kh-visual-F1"', body.split('id="reader-outline"',1)[1].split('data-guide-disclosure',1)[0])
            method = body.split('id="method"',1)[1].split('</section>',1)[0]
            result = body.split('id="result"',1)[1].split('</section>',1)[0]
            self.assertIn('href="#kh-visual-F1"', method)
            self.assertNotIn('#kh-visual-T1', method)
            self.assertIn('href="#kh-visual-T1"', result)
            self.assertIn('fixed-size blocks', method)

    def test_caption_survives_when_no_local_image_or_pdf_is_available(self):
        html = b'<article><h1>Queue</h1><figure id="F1"><figcaption>Figure 1: Queue architecture.</figcaption></figure></article>'
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / 'cache.db'
            item, version, _ = KnowledgeStore(db).upsert_parsed_entry(sources.parse_arxiv_html(HTML, PAPER))
            def fetch(url):
                if url == PAPER:
                    return html
                raise OSError('missing')
            status, raw = get(create_app(db, fetch=fetch), f'/items/{item}/visuals', version)
            self.assertEqual(status, 200)
            manifest = json.loads(raw)
            self.assertEqual([p['anchor'] for p in manifest['panels']], ['F1'])
            self.assertEqual(manifest['pdf_url'], PDF)
            self.assertTrue(manifest['panels'][0]['incomplete'])

    def test_partial_refresh_cannot_remove_a_known_original_from_the_same_figure(self):
        with tempfile.TemporaryDirectory() as directory:
            store = KnowledgeStore(Path(directory) / 'cache.db')
            _, version, _ = store.upsert_parsed_entry(sources.parse_arxiv_html(HTML, PAPER))
            editions = ArticleEditions(store, lambda _:None, lambda _:None)
            full = {**visuals.extract(HTML, PAPER), 'state':'ready'}
            editions.remember_panels(version, full)
            figure = full['panels'][0]
            partial = {**full, 'panels':[{**figure, 'images':[], 'incomplete':True}]}
            saved = editions.remember_panels(version, partial)['panels'][0]
            self.assertEqual(saved['images'], figure['images'])
            self.assertFalse(saved.get('incomplete'))

    def test_background_warmup_leaves_the_selected_original_available_without_an_online_reader(self):
        assets = {PAPER: HTML, PAPER + '/figs/blocks.png': PNG}
        def fetch(url):
            if url in assets:
                return assets[url]
            raise OSError('no such original')
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / 'cache.db'
            store = KnowledgeStore(db)
            item, version, _ = store.upsert_parsed_entry(sources.parse_arxiv_html(HTML, PAPER))
            editions = ArticleEditions(store, fetch, lambda _:None)
            editions.warm_figures(item, version)
            self.assertEqual(get(create_app(db, cached_only=True), f'/items/{item}/visuals/0/0', version), (200, PNG))

    def test_a_result_statement_about_a_different_table_never_becomes_the_figure_takeaway(self):
        from knowledge_hub.figure_reading import align
        entry = sources.parse_arxiv_html(HTML, PAPER)
        entry['blocks'][3]['text'] = 'Table 4 reaches 99% accuracy. Table 1 compares response times on the long queue.'
        rows = align({'key':entry['key']}, entry, visuals.extract(HTML, PAPER))
        reading = next(row for row in rows if row['anchor'] == 'T1')
        self.assertNotIn('99%', reading['focus'])
        self.assertIn('queue', reading['focus'])

    def test_verified_measurement_directs_the_reader_to_its_row_and_column(self):
        from knowledge_hub.figure_reading import align
        entry = sources.parse_arxiv_html(HTML, PAPER)
        entry['id'] = '7'
        summary = '在長佇列下使用區塊重用，延遲為 18 ms。'
        brief = {'l2':{'metrics':summary}, 'figure_notes':{'T1':'比較兩種配置的延遲。','F1':'先看焦距 $f_{x}$ 與基線 $B$。'}, 'metrics_source':{
            'version_id':'7', 'presentation':'summary', 'anchor':'T1', 'quote':'Table 1 shows latency.'}}
        rows = align({'key':entry['key']}, entry, visuals.extract(HTML, PAPER), brief)
        note = next(row['focus'] for row in rows if row['anchor'] == 'T1')
        self.assertNotEqual(note, summary)
        for label in ('Block reuse', 'Latency', '18 ms'):
            self.assertIn(label, note)
        self.assertEqual(next(row['focus'] for row in rows if row['anchor']=='F1'), '先看焦距 fₓ 與基線 B。')

    def test_model_copied_abstract_or_empty_praise_cannot_be_cached_as_a_ready_intro(self):
        source = 'We introduce an allocation policy that lets simultaneous readers reuse blocks from a shared pool.'
        item = pick([('abstract', source)])
        for highlight in (source, '這篇提出創新的方法，有效提升模型的整體表現。'):
            value = {**ANSWER, 'l1': {**ANSWER['l1'], 'highlight': highlight}}
            generate = briefs.model_generator(SimpleNamespace(model='fixture'), lambda *args: iter([json.dumps(value)]))
            self.assertEqual(briefs.build_brief(item, generate, max_attempts=1)['state'], 'degraded')

    def test_old_model_card_that_copied_the_abstract_can_be_read_without_a_model(self):
        abstract = 'We present a new system for serving variable-length requests across computing nodes.'
        method = 'Instead of allocating a fixed buffer per request, we reuse blocks shared by multiple readers.'
        card = {'mode':'model','state':'ready','l1':{'change':abstract,'highlight':abstract},
                'l2':{'limits':'僅支援同節點分享。'}}
        repaired = briefs.with_source_intro(card, pick([('abstract', abstract), ('method', method),
                                                      ('scope-heading', '3 Limitations'),
                                                      ('scope', '僅支援同節點分享。')]))
        novelty, limit = briefs.introduction(repaired)
        self.assertNotIn(abstract, novelty)
        self.assertIn('blocks', novelty)
        self.assertEqual(repaired['intro_sources']['highlight'], 'method')
        self.assertIn('僅支援同節點分享', limit)

    def test_comparative_paper_leads_with_a_finding_from_its_results(self):
        item = pick([('S1', '1 Method'), ('S1.p1', 'The workflow compares two allocation policies.'),
                     ('S2', '2 Results'), ('S2.p1', 'Blocks outperform fixed buffers in the long queue.'),
                     ('S3', '3 Limitations'), ('S3.p1', 'We only evaluate one node.')],
                    title='Comparing allocation policies for long queues', key='arxiv:2601.12345')
        item['item']['id'] = 3
        item['version'].update(id='7', label='v3', source_url=PAPER)
        def stream(_config, messages, **kwargs):
            content = json.loads(messages[-1]['content'])
            source = {r['id']:r for r in content['source']}
            highlight = content['intro_focus']['highlight'][0]
            self.assertEqual(source[highlight]['anchor'], 'S2.p1')
            self.assertIn('outperform', source[highlight]['text'])
            self.assertEqual(content['comparison_result'], 'Blocks outperform fixed buffers in the long queue.')
            yield json.dumps({**ANSWER, 'l1':{**ANSWER['l1'], 'highlight':'作者比較兩種配置策略。'},
                              'intro_evidence':{'change':highlight,'highlight':highlight,'limits':'missing'}})
        model = briefs.model_generator(SimpleNamespace(model='fixture', structured=True), stream)
        rejected = briefs.build_brief(item, model, max_attempts=1)
        self.assertEqual(rejected['state'], 'degraded')
        self.assertIn('比較結果', rejected['error'])

    def test_corrupted_percentage_in_comparison_is_never_shown_as_a_result(self):
        item = pick([('results', 'Completeness error falls by 69.7%.')])
        value = {**ANSWER,'l2':{**ANSWER['l2'],'comparison':'相對於固定配置，誤差降幅為 6ps9.7%。'}}
        generate = briefs.model_generator(SimpleNamespace(model='fixture'), lambda *args: iter([json.dumps(value)]))
        card = briefs.build_brief(item, generate, max_attempts=1)
        self.assertEqual(card['state'], 'ready')
        self.assertNotIn('6ps9.7', card['l2']['comparison'])
        self.assertIn('原文', card['l2']['comparison'])
        legacy = briefs.with_source_intro({**value, 'mode':'model', 'state':'ready'}, item)
        self.assertEqual(legacy['l2']['comparison'], card['l2']['comparison'])

    def test_reading_outline_recovers_fixed_source_comparison_mechanism_and_results_from_old_brief(self):
        from knowledge_hub.reader_views import reading_outline

        article = pick([
            ('intro', 'Conventional allocators reserve a fixed buffer for each request.'),
            ('S2', '2 Method'), ('method', 'We use a shared free list to reuse retired blocks.'),
            ('S3', '3 Results'),
            ('results', 'On the long queue, the allocator reduces median latency from 42 ms to 18 ms.'),
            ('S4', '4 Limitations'), ('limits', 'We only evaluate deployments with one host.'),
        ])
        article['version']['id'] = '8'
        markup = reading_outline(article['item'], article['version'],
                                 {'mode': 'model', 'state': 'ready',
                                  'l1': ANSWER['l1'], 'l2': {}})
        self.assertIn('先前做法', markup)
        self.assertIn('fixed buffer for each request', markup)
        self.assertIn('href="#intro"', markup)
        self.assertIn('shared free list', markup)
        self.assertIn('href="#method"', markup)
        self.assertIn('42 ms', markup)
        self.assertIn('href="#results"', markup)
        self.assertIn('href="#limits"', markup)

    def test_cached_claims_without_original_material_do_not_read_as_verified_results(self):
        from knowledge_hub.reader_views import reading_outline

        article = pick([], scope='unavailable')
        article['version']['id'] = '8'
        old = {**ANSWER, 'state':'ready', 'mode':'model',
               'l2':{**ANSWER['l2'], 'metrics':'量測下降 80%。'}}
        markup = reading_outline(article['item'], article['version'], old)
        self.assertNotIn('80%', markup)
        self.assertIn('目前沒有可用原文', markup)

    def test_older_summary_does_not_turn_unreported_results_into_abstract_evidence(self):
        from knowledge_hub.reader_views import reading_outline

        article = pick([('abstract', 'We use arrays to keep a list of recently visited nodes.')], scope='abstract')
        article['version']['id'] = '8'
        old = {**ANSWER, 'state':'ready', 'mode':'model',
               'l2':{**ANSWER['l2'], 'metrics':'延遲下降 80%。'}}
        markup = reading_outline(article['item'], article['version'], old)
        self.assertNotIn('80%', markup)
        self.assertIn('作者摘要未交代可核對的量測', markup)

    def test_visible_boundary_uses_the_source_when_the_previous_brief_missed_it(self):
        article = pick([('method', 'We use arrays to keep a list of recently visited nodes.'),
                        ('scope', 'The method is sensitive to reconstruction noise.')])
        old = {**ANSWER, 'mode':'model', 'state':'ready',
               'l2':{**ANSWER['l2'], 'limits':'目前取得的原文未交代適用條件。'}}
        repaired = briefs.with_source_intro(old, article)
        self.assertIn('reconstruction noise', briefs.introduction(repaired)[1])
        self.assertEqual(repaired['reading_evidence']['limits']['anchor'], 'scope')

    def test_author_limitation_in_appendix_displaces_generic_scope_and_stale_model_link(self):
        from knowledge_hub.reader_views import reading_outline

        article = pick([
            ('abstract', 'Most of them predict one camera view, while routing depends on three maps and on '
                         'timing that requires continual recalibration.'),
            ('method-heading', '2 Method'),
            ('method', 'Building the feature matrix requires a projection to initialize the cache indices.'),
            ('end', '3 Conclusion'),
            ('main-limit', 'A limitation is that writing long trajectories remains difficult.'),
            ('appendix', 'Appendix A Limitations'),
            ('specific', 'The proposed method remains most difficult on routes with missing position records, '
                         'where it cannot recover earlier actions.'),
        ])
        article['version']['id'] = '8'
        stale = {**ANSWER, 'mode':'model', 'state':'ready', 'intro_sources':{'limits':'abstract'},
                 'reading_evidence':{'limits':{'anchor':'abstract', 'quote':'routing depends on three maps'}},
                 'l2':{**ANSWER['l2'], 'limits':'此方法在缺少定位紀錄時無法恢復之前的路徑，錯誤率為 80%。'}}
        passages = [row for row in briefs._model_passages(article) if row['role']=='limits']
        self.assertEqual(passages[0]['anchor'], 'specific')
        self.assertNotIn('abstract', [row['anchor'] for row in passages])
        self.assertNotIn('method', [row['anchor'] for row in passages])
        repaired = briefs.with_source_intro(stale, article)
        self.assertEqual(repaired['intro_sources']['limits'], 'specific')
        self.assertEqual(repaired['reading_evidence']['limits']['anchor'], 'specific')
        self.assertNotIn('80%', repaired['l2']['limits'])
        markup = reading_outline(article['item'], article['version'], stale).split('限制／邊界</dt>', 1)[1]
        self.assertIn('missing position records', markup)
        self.assertIn('href="#specific"', markup)
        self.assertNotIn('80%', markup)
        self.assertNotIn('href="#abstract"', markup)

    def test_pipeline_step_and_industry_constraint_do_not_support_a_limit_link(self):
        from knowledge_hub.reader_views import reading_outline

        article = pick([
            ('abstract', 'While most teams are limited to expensive hardware, assigning a route requires a '
                         'reliable distribution protocol.'),
            ('mechanism', 'Our method requires a projection to initialize the cache indices.'),
        ], scope='abstract')
        article['version']['id'] = '8'
        stale = {**ANSWER, 'mode':'model', 'state':'ready', 'intro_sources':{'limits':'abstract'}}
        self.assertFalse([row for row in briefs._model_passages(article) if row['role']=='limits'])
        markup = reading_outline(article['item'], article['version'], stale).split('限制／邊界</dt>', 1)[1].split('</dd>', 1)[0]
        self.assertIn('作者摘要未交代可核對的適用條件', markup)
        self.assertNotIn('href=', markup)

    def test_pdf_limitation_heading_keeps_the_fixed_page_anchor(self):
        article = pick([
            ('page-3', 'A search graph is built by caching visited states for each route.'),
            ('page-6', '7 Limitations\n'
                       'A limitation is that position changes at night remain difficult to recover.'),
        ], scope='partial')
        repaired = briefs.with_source_intro({'mode':'model', 'state':'ready', **ANSWER}, article)
        self.assertEqual(repaired['intro_sources'].get('limits'), 'page-6')
        self.assertIn('at night remain difficult', briefs.introduction(repaired)[1])

    def test_mitigation_is_not_a_boundary_and_explicit_remaining_limitation_wins(self):
        blocks = [
            ('method-heading', '2 Method'),
            ('mitigation', 'We apply normalization to reduce sensitivity to input magnitudes.'),
            ('procedure', 'For each method, we replace only the missing context views before decoding.'),
            ('hypothesis', 'To test whether our framework is sensitive to changes in the threshold, we vary the horizon.'),
        ]
        card = {'mode':'model', 'state':'ready', **ANSWER}
        empty = briefs.with_source_intro(card, pick(blocks))
        self.assertNotIn('limits', empty['intro_sources'])
        self.assertIn('可核對的適用條件', briefs.introduction(empty)[1])
        article = pick([*blocks, ('end', '3 Conclusion'),
                        ('scope', 'Further progress depends on training data, whose coverage remains a practical limitation.')])
        candidate = briefs.with_source_intro(card, article)
        self.assertEqual(candidate['intro_sources'].get('limits'), 'scope')
        self.assertIn('coverage remains a practical limitation', briefs.introduction(candidate)[1])

    def test_explicit_residual_sensitivity_survives_mitigation_in_the_same_sentence(self):
        article = pick([('method-heading', '2 Method'),
                        ('scope', 'We apply normalization to mitigate sensitivity to input magnitudes; however, '
                         'the estimator continues to be sensitive to calibration drift.')])
        candidate = briefs.with_source_intro({'mode':'model', 'state':'ready', **ANSWER}, article)
        self.assertEqual(candidate['intro_sources'].get('limits'), 'scope')
        self.assertIn('continues to be sensitive to calibration drift', briefs.introduction(candidate)[1])

    def test_public_fixed_edition_requires_real_evidence_ids_for_the_introduction(self):
        value = pick([('method', 'We introduce a new allocator that reuses retired blocks.'),
                      ('limit', 'The pool only supports sharing within the same node.')], key='arxiv:2601.12345')
        value['item']['id'] = 3
        value['version'].update(id='7',label='v3',source_url=PAPER)
        wrong = {**ANSWER, 'intro_evidence':{'change':'P1', 'highlight':'P999', 'limits':'P1'}}
        def stream(_config, messages, **kwargs):
            self.assertIn('intro_evidence', kwargs['response_schema']['required'])
            yield json.dumps(wrong)
        model = briefs.model_generator(SimpleNamespace(model='fixture', structured=True), stream)
        result = briefs.build_brief(value, model, max_attempts=1)
        self.assertEqual(result['state'], 'degraded')
        self.assertIn('引用', result['error'])
