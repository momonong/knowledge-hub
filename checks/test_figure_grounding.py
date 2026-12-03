"""Regressions for publisher figures and verifiable same-edition passages."""
import unittest

from knowledge_hub import editions, figure_reading, grounding, sources, visuals


PAPER = 'https://arxiv.org/html/2601.12345v3'


def read(body):
    raw = f'<article><h1>Test article</h1>{body}</article>'.encode()
    version = sources.parse_arxiv_html(raw, PAPER)
    manifest = visuals.extract(raw, PAPER)
    links = figure_reading.align({'key': version['key']}, version, manifest)
    return manifest['panels'], {row['anchor']: row for row in links}


class FigureGrounding(unittest.TestCase):
    def test_latexml_unclosed_table_float_cannot_swallow_later_article_sections(self):
        # EvoTER contains a float with a missing closing figure/section tag.
        # The ltx_figure_panel subsection belongs to that float. The next
        # real subsection does not, and carries the explicit body citation.
        panels, links = read("""
          <section id="S3" class="ltx_section">
            <section id="S3.SS2" class="ltx_subsection">
              <figure id="T1" class="ltx_table">
                <figcaption>TABLE I: Success rates.</figcaption>
                <table><tr><th>Setting</th><th>Rate</th></tr>
                  <tr><td>Full</td><td>70%</td></tr></table>
                <section class="ltx_subsection ltx_figure_panel"><p>Author's table note.</p></section>
            <section id="S3.SS3" class="ltx_subsection"><h3>3 Experiments</h3>
              <p id="experiment">Simulation failures are shown in Fig. <a href="#F2">2</a>.</p>
              <figure id="F2" class="ltx_figure"><object type="image/svg+xml" data="result.svg"></object>
                <figcaption>Fig. 2: Observed simulation failures.</figcaption></figure>
            </section></section>""")
        self.assertEqual([p['anchor'] for p in panels], ['T1', 'F2'])
        self.assertEqual(panels[0]['rows'][1][1]['text'], '70%')
        self.assertEqual(panels[1]['images'], [PAPER + '/result.svg'])
        self.assertEqual(links['F2']['paragraph'], 'experiment')

    def test_latexml_span_tables_keep_their_independent_caption_and_cells(self):
        # StereoVLM uses an ltx_table float with independently numbered
        # minipages. LaTeXML emits spans where a table is nested in a parbox.
        panels, links = read("""
          <p id="both">Tables <a href="#group">2 and 3</a> compare depth predictions.</p>
          <figure id="group" class="ltx_table"><div class="ltx_flex_figure">
            <div id="left" class="ltx_block ltx_figure_panel"><p><span class="ltx_caption">Table 2: Direct depth.</span></p>
              <p><span class="ltx_tabular"><span class="ltx_thead"><span class="ltx_tr">
                <span class="ltx_td">Model</span><span class="ltx_td">MAE</span></span></span>
                <span class="ltx_tr"><span class="ltx_td">Binocular</span><span class="ltx_td">0.4</span></span>
              </span></p></div>
            <div id="right" class="ltx_block ltx_figure_panel"><p><span class="ltx_caption">Table 3: Indirect depth.</span></p>
              <p><span class="ltx_tabular"><span class="ltx_tr"><span class="ltx_td ltx_th">MAE</span></span>
                <span class="ltx_tr"><span class="ltx_td">0.6</span></span></span></p></div></div></figure>""")
        self.assertEqual([p['anchor'] for p in panels], ['left', 'right'])
        self.assertEqual([p['caption'] for p in panels], ['Table 2: Direct depth.', 'Table 3: Indirect depth.'])
        self.assertTrue(all(p['rows'][0][0]['header'] for p in panels))
        self.assertEqual([p['rows'][1][-1]['text'] for p in panels], ['0.4', '0.6'])
        self.assertEqual({row['paragraph'] for row in links.values()}, {'both'})

    def test_a_shared_table_destination_can_disambiguate_mismatched_printed_numbers(self):
        # The publisher link for StereoVLM's two adjacent tables says
        # "Table 3" in both paragraphs, but the table captions are 2 and 3.
        _, links = read("""
          <p id="depth">Direct prediction lowers MAE to 29.93 cm from 32.63 cm (<a href="#group">Table 3</a>).</p>
          <p id="objects">Object disparity and 3D-box mIoU improve with geometry supervision
            (<a href="#group">Table 3</a>).</p>
          <p id="unclear"><a href="#group">Table 3</a> provides the detailed results.</p>
          <figure id="group" class="ltx_table">
            <figure id="depth-table" class="ltx_figure_panel"><figcaption>Table 2: Direct depth prediction.</figcaption>
              <table><tr><th>Setting</th><th>MAE (cm)</th></tr>
                <tr><td>Direct</td><td>29.93</td></tr><tr><td>Indirect</td><td>32.63</td></tr></table></figure>
            <figure id="object-table" class="ltx_figure_panel"><figcaption>Table 3: Object disparity and geometry supervision.</figcaption>
              <table><tr><th>Setting</th><th>3D-box mIoU</th></tr><tr><td>Full</td><td>38.7</td></tr></table></figure>
          </figure>""")
        self.assertEqual(links['depth-table']['paragraph'], 'depth')
        self.assertEqual(links['object-table']['paragraph'], 'objects')
        self.assertEqual(links['depth-table']['reference_kind'], 'publisher_group')

    def test_a_child_publisher_anchor_grounds_its_parent_in_the_citing_paragraph(self):
        # The ABSA paper links the literal text "1(a)" to a subfigure ID.
        panels, links = read("""
          <section id="results"><h2>4 Results</h2><p>Overview of tested settings.</p>
            <p>The first example uses a separate prompt in <a href="#F1.sf1">1(a)</a>.</p>
            <figure id="F1"><figure id="F1.sf1" class="ltx_figure_panel">
              <img src="example.png"><figcaption>(a) Separate prompts.</figcaption></figure>
              <figcaption>Figure 1: Prompt structures.</figcaption></figure>
          </section>""")
        self.assertEqual([p['anchor'] for p in panels], ['F1'])
        self.assertEqual(links['F1']['paragraph'], 'results.p2')
        self.assertEqual(links['F1']['reference_kind'], 'publisher_link')
        self.assertEqual(links['F1']['reference_state'], 'linked')

    def test_plural_ranges_and_subfigures_do_not_consume_an_unrelated_number(self):
        _, links = read("""
          <p id="comparison">Figs. 2(a)–(c), 3–4 and S2 illustrate the pipeline for 5 inputs.</p>
          <p id="preceding">Table 1: Figure 5 was shown as a prior example.</p>
          <p id="external">Another study’s <a href="https://example.org/paper#F5">Figure 5</a> differed.</p>
          <figure id="F2"><figcaption>Figure 2: Inputs.</figcaption></figure>
          <figure id="F3"><figcaption>Figure 3: Encoder.</figcaption></figure>
          <figure id="F4"><figcaption>Figure 4: Outputs.</figcaption></figure>
          <figure id="F5"><figcaption>Figure 5: Example of a separate run.</figcaption></figure>
          <figure id="SF2"><figcaption>Figure S2: Test pipeline.</figcaption></figure>
          <figure id="same"><figcaption>Figure 4: Alternate numbering.</figcaption></figure>
          """)
        self.assertEqual({key: links[key]['paragraph'] for key in ('F2', 'F3', 'SF2')},
                         {key: 'comparison' for key in ('F2', 'F3', 'SF2')})
        for key in ('F4', 'F5', 'same'):
            self.assertEqual(links[key]['paragraph'], '')
            self.assertEqual(links[key]['reference_state'], 'not_found')
        self.assertEqual(links['F2']['reference_kind'], 'numbered_mention')

    def test_a_figure_without_publisher_id_or_label_has_a_local_card_and_fallback(self):
        panels, links = read("""
          <p>This experiment illustrates the retrieval workflow.</p>
          <figure><img src="example.png"></figure>
          <figure id="F2"><img src="https://example.org/off-version.png">
            <figcaption>Figure 2: Retrieval architecture.</figcaption></figure>""")
        first, second = panels
        self.assertTrue(first['anchor'])
        self.assertEqual(first['publisher_anchor'], '')
        self.assertEqual(first['images'], [PAPER + '/example.png'])
        self.assertIn('未編號', links[first['anchor']]['label'])
        self.assertIn('圖說', links[first['anchor']]['focus'])
        self.assertEqual(links[first['anchor']]['reference_state'], 'not_found')
        self.assertEqual(second['images'], [])
        self.assertIn('圖說', links['F2']['focus'])
        self.assertIn('Retrieval architecture', links['F2']['focus_quote'])

    def test_unavailable_artwork_without_a_caption_keeps_its_publisher_card(self):
        panels, links = read("""
          <p>Artwork failed to convert in the publisher's HTML.</p>
          <figure id="F1"><img src="https://example.org/not-this-edition.png"></figure>""")
        self.assertEqual([p['anchor'] for p in panels], ['F1'])
        self.assertEqual(panels[0]['images'], [])
        self.assertIn('缺少可核對的圖說', links['F1']['focus'])
        self.assertEqual(links['F1']['reference_state'], 'not_found')

    def test_pdf_link_reports_a_referenced_page_and_never_calls_a_caption_a_paragraph(self):
        pdf = PAPER.replace('/html/', '/pdf/')
        item = {'key': 'arxiv:2601.12345'}
        version = {'label': 'v3', 'scope': 'partial', 'source_url': pdf, 'blocks': [
            {'anchor': 'page-1', 'source_url': pdf + '#page=1',
             'text': 'Figure 1: Evaluation of retrieval latency. Figure 2 introduces the benchmark.'},
            {'anchor': 'page-2', 'source_url': pdf + '#page=2',
             'text': 'The full index has the lowest latency, as shown in Figure 1.'},
        ]}
        manifest = {'source': PAPER, 'panels': [
            {'anchor': 'page-1-figure-1', 'kind': 'figure', 'caption': 'Figure 1: Evaluation of retrieval latency.',
             'page_url': pdf + '#page=1', 'page_number': 1, 'representation': 'pdf_page', 'rows': [], 'images': []},
            {'anchor': 'page-1-figure-2', 'kind': 'figure', 'caption': 'Figure 2: Benchmark.',
             'page_url': pdf + '#page=1', 'page_number': 1, 'representation': 'pdf_page', 'rows': [], 'images': []},
        ]}
        rows = {row['anchor']: row for row in figure_reading.align(item, version, manifest)}
        reading, unmentioned = rows['page-1-figure-1'], rows['page-1-figure-2']
        self.assertEqual(reading['reference_state'], 'page_only')
        self.assertEqual(reading['reference_anchor'], 'page-2')
        self.assertEqual(reading['paragraph'], '')
        self.assertEqual(unmentioned['reference_state'], 'not_found')

    def test_merged_gallery_gives_the_first_pdf_only_panel_its_own_reading(self):
        pdf = PAPER.replace('/html/', '/pdf/')
        item = {'key': 'arxiv:2601.12345'}
        version = {'label': 'v3', 'scope': 'partial', 'source_url': pdf, 'blocks': [
            {'anchor': 'page-7', 'source_url': pdf + '#page=7',
             'text': 'Figure 33 compares query latency after rebuilding the index.'},
        ]}
        artwork = [
            {'anchor': f'F{n}', 'kind': 'figure', 'caption': f'Figure {n}: Setup {n}.',
             'rows': [], 'images': [f'{PAPER}/setup-{n}.png']}
            for n in range(1, 33)
        ]
        pdf_panels = [
            {'anchor': f'page-{n}-figure-{n}', 'kind': 'figure',
             'caption': f'Figure {n}: Retrieval latency after rebuilding the index.',
             'page_url': f'{pdf}#page={n}', 'page_number': n,
             'representation': 'pdf_page', 'rows': [], 'images': []}
            for n in range(33, 65)
        ]
        manifest = {'source': PAPER, 'panels': editions._merge_visuals(artwork, pdf_panels)}
        self.assertEqual(manifest['panels'][32]['anchor'], 'page-33-figure-33')
        self.assertEqual(len(grounding._panels(item, version, manifest)), 32)
        readings = {row['anchor']: row for row in figure_reading.align(item, version, manifest)}
        panel = readings.get('page-33-figure-33', {})
        self.assertIn('Retrieval latency', panel.get('focus', ''))
        self.assertIn('latency', panel['focus_quote'])
        self.assertEqual(panel['reference_state'], 'page_only')
        self.assertEqual(panel['reference_anchor'], 'page-7')
        self.assertEqual(panel['paragraph'], '')
        self.assertEqual(len(readings), 64)

    def test_publisher_paragraph_with_no_local_body_retains_only_the_real_external_anchor(self):
        article = b"""<article><h1>Reference</h1>
        <p id="publisher-p">Refer to <a href="#F3">Figure 3</a> for the workflow.</p>
        <figure id="F3"><figcaption>Figure 3: Validation workflow.</figcaption></figure></article>"""
        item = {'key': 'arxiv:2601.12345'}
        version = {'label': 'v3', 'scope': 'abstract', 'source_url': PAPER.replace('/html/', '/abs/'), 'blocks': []}
        manifest = visuals.extract(article, PAPER)
        row = figure_reading.align(item, version, manifest)[0]
        self.assertEqual(row['reference_state'], 'publisher_only')
        self.assertEqual(row['publisher_paragraph'], 'publisher-p')
        self.assertEqual(row['reference_anchor'], '')


if __name__ == '__main__':
    unittest.main()
