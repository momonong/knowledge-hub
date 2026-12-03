"""Connect an edition's illustrations to the passages that actually cite them."""
from collections import Counter, defaultdict
import re

from . import excerpts, grounding, study_context, visuals
from .local_study import section_labels
from .metric_notation import plain_metric


_METHOD = re.compile(r'\b(?:architectur\w*|pipeline|workflow|construction|design|overview|procedure|distillation|framework|setup)\b|架構|流程', re.I)
_RESULT = re.compile(r'\b(?:results?|ablation|sensitivity|accuracy|comparison|comparative|performance|effects?|errors?|latency|outperform\w*|evaluation|success rates?)\b|結果|評測', re.I)
_FINDING = re.compile(r'\b(?:higher|lower|increase\w*|decrease\w*|achieve\w*|improve\w*|drop[s]?|falls?|outperform\w*|reduce\w*|peak|generaliz\w*|compared)\b|降低|提升', re.I)
_OPERATION = re.compile(r'\b(?:uses?|takes?|learns?|combines?|processes|shares?|predicts?|supervises?|guides?|compares?|stage[s]?|inputs?|outputs?|allocate\w*|encode\w*|first|next)\b|輸入|訓練', re.I)
_MENTION = re.compile(r'\b(fig(?:ure)?|tab(?:le)?)\.?\s*([A-Z]?\d+(?:\.\d+){0,2}[A-Z]?|[IVXLCDM]+)\b', re.I)
_CELL = re.compile(r'(-?\d+(?:\.\d+)?)(?:\s*(%|ms|s|×|GB|GiB))?', re.I)


def _mentions(text, labels=()):
    for kind, number in visuals.figure_mentions(text):
        label = (kind, number)
        yield label if label in labels else (kind, visuals.parent_number(number))


def _sentences(text):
    text = plain_metric(grounding._plain_math(' '.join(text.split())))
    return [text[a:b] for a, b, _ in excerpts.sentence_spans(text) if b-a >= 12]


def _focus(caption, reference, role):
    """Select one author statement without fabricating a result from a diagram."""
    parts = visuals.caption_parts(caption)
    body = parts[2].lstrip(':：. ') if parts else caption
    captions = _sentences(body)
    # A short caption can be only a title. The citing paragraph may explain what was measured.
    citing = []
    if parts:
        only_this = set(_mentions(reference, (parts[:2],))) == {parts[:2]}
        cited = False
        for sentence in _sentences(reference):
            mentions = set(_mentions(sentence, (parts[:2],)))
            if mentions:
                cited = mentions == {parts[:2]}
            if cited and (mentions or only_this):
                citing.append(sentence)
    choices = [(s, True) for s in captions] + [(s, False) for s in citing]
    pattern = _FINDING if role == 'results' else _OPERATION
    if choices:
        def rank(row):
            sentence, in_caption = row
            return (bool(pattern.search(sentence)), len(sentence) >= 35, in_caption, len(sentence) <= 240)
        best = max(choices, key=rank)[0]
        if len(best) <= 260:
            return best
        # Present a complete subject/clause where possible; mark an actual excerpt.
        return excerpts.preview(best, 210)[0].rstrip() + '…'
    return body.strip()


def _table_measure(panel, summary):
    """Name a cell only if the printed value uniquely identifies it in a regular table."""
    rows = panel.get('rows') or []
    if len(rows) < 2 or not all(c.get('colspan', 1) == c.get('rowspan', 1) == 1 for c in rows[0]):
        return ''
    headers = [plain_metric(c['text']).replace(r'\uparrow', '↑').replace(r'\downarrow', '↓') for c in rows[0]]
    group = ''
    matches = []
    for row in rows[1:]:
        if len(row) == 1 and row[0].get('colspan', 1) == len(headers):
            group = row[0]['text']
        if len(row) != len(headers) or not all(c.get('colspan', 1) == c.get('rowspan', 1) == 1 for c in row):
            continue
        for heading, cell in zip(headers[1:], row[1:]):
            value = plain_metric(cell['text']).strip()
            number = _CELL.fullmatch(value)
            if not number or not heading or not row[0]['text']:
                continue
            unit = r'\s*' + re.escape(number[2]) if number[2] else ''
            hit = re.search(r'(?<![\d.])' + re.escape(number[1]) + unit + r'(?![\d.])', summary, re.I)
            if hit:
                matches.append((hit.start(), group, row[0]['text'], heading, value))
    counts = Counter(m[0] for m in matches)
    for pos, group, name, heading, value in sorted(matches):
        if counts[pos] == 1:
            section = f'「{group}」區塊的' if group else ''
            return f'找{section}「{name}」那一列，沿「{heading}」欄讀到 {value}，可核對正文報告的量測。'
    return ''


def _prose(text):
    """Separate author references from caption headings and PDF foot matter."""
    for line in re.split(r'\n+', text):
        if excerpts._BACKMATTER.search(line):
            break
        label = visuals.caption_parts(line)
        if not label or not label[2].lstrip().startswith((':', '：', '. ')):
            yield line


def _normalized(text):
    return ' '.join(text.split()).rstrip('…').casefold()


def _matching_blocks(ref, by_source, html):
    """A shared publisher section ID may represent several local paragraphs."""
    identifier = visuals.anchor(ref.get('anchor'))
    source = f'{html}#{identifier}' if identifier else html
    candidates = by_source.get(source, ())
    if ref.get('exact') and identifier and len(candidates) == 1:
        return candidates
    snippet = _normalized(ref['text'])
    if not snippet:
        return ()
    matching = [(key, content) for key, content in candidates
                if _normalized(content).startswith(snippet)]
    return matching if len(matching) == 1 else ()


def _group_links(panels, labels, by_source, html):
    """Disambiguate a publisher link to several independently numbered panels."""
    grouped = defaultdict(dict)
    for key, (panel, _) in panels.items():
        if panel.get('group_anchor') and panel.get('group_references') and labels[key]:
            grouped[panel['group_anchor']][key] = panel
    result = defaultdict(dict)
    for siblings in grouped.values():
        signatures = {}
        for key, panel in siblings.items():
            headings = ' '.join(cell['text'] for row in panel['rows'][:2] for cell in row if cell['header'])
            measures = ' '.join(cell['text'] for row in panel['rows'][1:] for cell in row)
            terms = study_context.words(labels[key][2] + ' ' + headings)
            signatures[key] = {word for word in terms if len(word) >= 3} | set(re.findall(r'\b\d+\.\d+\b', measures))
        frequencies = Counter(term for signature in signatures.values() for term in signature)
        supporting = {key:{term for term in signature if frequencies[term] == 1}
                      for key, signature in signatures.items()}
        group_labels = {labels[key][:2] for key in siblings}
        for ref in next(iter(siblings.values()))['group_references']:
            for anchor, content in _matching_blocks(ref, by_source, html):
                content = ref['text'] or content
                terms = study_context.words(content) | set(re.findall(r'\b\d+\.\d+\b', content))
                scores = {key:len(terms & signature) for key, signature in supporting.items()}
                best = max(scores.values(), default=0)
                winners = [key for key, score in scores.items() if score == best]
                visible_labels = set(_mentions(content, group_labels)) & group_labels
                if best >= 2 and len(winners) == 1:
                    result[winners[0]][anchor] = best
                elif len(group_labels) > 1 and visible_labels == group_labels:
                    for key in siblings:
                        result[key][anchor] = 1
    return result


def _reading_tip(panel, caption, role):
    if not caption:
        subject = '表' if panel['kind'] == 'table' else '圖'
        return f'這項缺少可核對的圖說。請從同版原文確認{subject}的用途與標籤。'
    brief = re.split(r'[.!?。！？:：](?:\s|$)', caption, maxsplit=1)[0].strip()
    subject, _ = excerpts.preview(brief, 62)
    if len(subject) < len(brief):
        subject = subject.rstrip() + '…'
    if re.search(r'[\u3400-\u9fff]', caption):
        return f'先讀作者圖說「{subject}」，再對照同版圖表。'
    lead = f'先看圖說中的「{subject}」'
    if panel['kind'] == 'table':
        headers = list(dict.fromkeys(
            plain_metric(cell['text']).strip() for row in panel['rows'][:2] for cell in row
            if cell.get('header') and 1 < len(cell['text']) <= 24
        ))[:2]
        if headers:
            columns = '、'.join(f'「{name}」' for name in headers)
            return f'{lead}，再用表頭{columns}核對比較方式。'
        return f'{lead}，再固定同一欄比較各列。'
    if _METHOD.search(caption) and role == 'method':
        return f'{lead}，再對照圖中的元件與流程。'
    if role == 'results':
        return f'{lead}，再用相同條件比較圖中的量測。'
    return f'{lead}，再對照圖中標籤與圖例。'


def align(item, version, manifest, brief=None):
    if not manifest:
        return []
    panels = grounding._panels(item, version, manifest, gallery=True)
    if not panels:
        return []
    html = manifest['source']
    base = grounding._edition_location(item, version)
    panel_anchors = {p.get('publisher_anchor', k) for k, (p, _) in panels.items()} - {''}
    blocks = {}
    by_source = defaultdict(list)
    for block, (role, _) in zip(version['blocks'], section_labels(version['blocks'])):
        key, text = block['anchor'], block['text']
        direct = grounding._block_location(block, base)
        if not (visuals.anchor(key) and direct and role not in ('related', 'abstract')
                and not re.match(r'^(?:bib\.|ref[-.])', key, re.I)):
            continue
        if key in panel_anchors or any(key.startswith(parent + '.') for parent in panel_anchors):
            continue
        blocks[key] = (text, role)
        by_source[direct].append((key, text))
    is_pdf = base == html.replace('/html/', '/pdf/', 1)
    labels = {key: visuals.caption_parts(panel['caption']) for key, (panel, _) in panels.items()}
    counts = Counter(label[:2] for label in labels.values() if label)
    blocked = defaultdict(set)
    for ref in manifest.get('blocked_mentions', ()):
        for anchor, _ in _matching_blocks(ref, by_source, html):
            blocked[anchor].update(tuple(label) for label in ref['labels'])

    mentions = defaultdict(dict)
    for key, (text, _) in blocks.items():
        for line in _prose(text):
            for label in set(_mentions(line, counts)):
                if counts[label] == 1 and label not in blocked[key]:
                    mentions[label].setdefault(key, line)

    group_links = _group_links(panels, labels, by_source, html)
    notes = (brief or {}).get('figure_notes', {})
    metric = (brief or {}).get('metrics_source') or {}
    links = []
    for key, (panel, _) in panels.items():
        label = labels[key]
        caption = panel['caption']
        subject = '表' if panel['kind'] == 'table' else '圖'
        number = label[1].upper() if label else ''
        title = f'{subject} {number}' if label else f'未編號{subject}'
        body = label[2].lstrip(':：. ') if label else caption
        first_sentence = next(iter(_sentences(body)), body)
        method = bool(_METHOD.search(first_sentence))
        results = bool(_RESULT.search(first_sentence))
        role = 'method' if method and not results else 'results' if results else ''
        refs = []
        publisher_ref = ''
        for ref in panel.get('references', ()):
            refs.extend(anchor for anchor, _ in _matching_blocks(ref, by_source, html))
            if not publisher_ref and ref.get('exact'):
                # A different local representation can still link to the
                # actual publisher paragraph, never to a generated local ID.
                publisher_ref = visuals.anchor(ref.get('anchor'))
        group = group_links.get(key, {})
        ambiguous = {ref_anchor for ref in panel.get('group_references', ())
                     for ref_anchor, _ in _matching_blocks(ref, by_source, html)}
        candidates = {a:text for a, text in mentions[label[:2]].items()
                      if a not in ambiguous} if label else {}
        reference_kind = ('publisher_link' if refs else 'publisher_group' if group else
                          'numbered_mention' if candidates else '')
        pattern = _FINDING if role == 'results' else _OPERATION
        anchor = max(refs or group or candidates, key=lambda ref: (
            group.get(ref, 0), bool(role) and blocks[ref][1] == role,
            blocks[ref][1] in ('method','results'), bool(pattern.search(blocks[ref][0]))
        ), default='')
        passage, section = blocks.get(anchor, ('', ''))
        if is_pdf:
            passage = candidates.get(anchor, '')
        if not role:
            role = section if section in ('method','results') else (
                'results' if _FINDING.search(body) or _RESULT.search(body) else 'method')
        # Within a grouped float, the printed in-text number can disagree
        # with the author's actual child caption.
        quote = _focus(caption, passage if reference_kind != 'publisher_group' else '', role)
        focus = _reading_tip(panel, body, role)
        rank = (2 if section == role else int(bool(anchor))) + int(bool(method or results))
        if role == 'method':
            rank += 3 * bool(re.search(r'architecture|pipeline|distillation|framework', first_sentence, re.I))
        else:
            rank += 2 * bool(_FINDING.search(quote))
        if re.match(r'^A\d+(?:\.|$)', key):
            rank -= 3
        focus = notes.get(key, focus)
        if (brief and role == 'results' and metric.get('presentation') == 'summary'
              and str(metric.get('version_id')) == str(version.get('id')) and (
                  metric.get('anchor') == key or (anchor and metric.get('anchor') == anchor and label
                                                  and set(_mentions(metric['quote'], counts)) == {label[:2]}))):
            focus = _table_measure(panel, brief['l2']['metrics']) or focus
        state = ('page_only' if is_pdf else 'linked') if anchor else 'publisher_only' if publisher_ref else 'not_found'
        links.append({'anchor':key, 'role':role, 'label':title, 'focus':plain_metric(focus),
                      'focus_quote':plain_metric(quote), 'rank':rank,
                      'paragraph':anchor if state == 'linked' else '',
                      'reference_anchor':anchor,
                      'reference_state':state, 'reference_kind':reference_kind or ('publisher_link' if publisher_ref else ''),
                      'publisher_paragraph':publisher_ref})
    return sorted(links, key=lambda link: -link['rank'])
