"""Structured evidence from a fixed public arXiv HTML version."""
from collections import Counter
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urljoin, urlsplit

from . import hive_guide, hive_reader
from .sources import ARXIV_ASSET_PATH_RE, ARXIV_HTML_PATH_RE, SAFE_ANCHOR_RE

MAX_PANELS = 32
MAX_ROWS = 80
MAX_CELLS = 40
MAX_IMAGES = 8
_VOID = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
_SKIP = frozenset(('script', 'style', 'template', 'noscript', 'annotation', 'annotation-xml'))
_NUMBER = r'(?:[A-Z]?\d+(?:\.\d+){0,2}(?:[A-Z]|\s*\([a-z]\))?|[IVXLCDM]+)'
_CAPTION_LABEL = re.compile(
    rf'^\s*(fig(?:ure)?\.?|table|圖|表)\s*({_NUMBER})(?=[:：.\s]|$)', re.I
)
_SECTION = re.compile(r'ltx_(?:sub)*section')
_MENTION = re.compile(rf'(?<!\w)(fig(?:ures?|s)?\.?|tab(?:les?|s)?\.?|圖|表)\s*({_NUMBER})(?!\w)', re.I)
_NEXT_NUMBER = re.compile(
    rf'\s*(?P<separator>[-–—]|to\b|,\s*(?:and\b)?|、|and\b|及|與|至)\s*(?P<number>{_NUMBER}|\([a-z]\))(?!\w)',
    re.I,
)
_INTEGER = re.compile(r'([a-z]?)(\d{1,3})$')


def _number(value):
    return re.sub(r'\s+', '', value).casefold()


def caption_parts(caption):
    label = _CAPTION_LABEL.match(caption)
    if label:
        kind = 'table' if label[1].casefold() in ('table', '表') else 'figure'
        return kind, _number(label[2]), caption[label.end():]
    return None


def parent_number(number):
    return re.sub(r'(?<=\d)(?:[a-z]|\([a-z]\))$', '', number)


def figure_mentions(text):
    """Read explicit author numbers, lists and short ranges, including subfigures."""
    result = set()
    covered = 0
    for start in _MENTION.finditer(text):
        if start.start() < covered:
            continue
        kind = 'table' if start[1].casefold().startswith(('tab', '表')) else 'figure'
        number = _number(start[2])
        result.add((kind, number))
        covered = start.end()
        for _ in range(12):
            following = _NEXT_NUMBER.match(text, covered)
            if not following:
                break
            value = _number(following['number'])
            if value.startswith('('):
                value = parent_number(number) + value
            if following['separator'].strip().casefold() in {'-', '–', '—', 'to', '至'}:
                begin, end = _INTEGER.fullmatch(number), _INTEGER.fullmatch(value)
                if begin and end and begin[1] == end[1] and 0 < int(end[2]) - int(begin[2]) <= 12:
                    result.update((kind, begin[1] + str(index)) for index in range(int(begin[2]) + 1, int(end[2])))
            result.add((kind, value))
            number, covered = value, following.end()
    return result


def paper_url(key, label):
    if not key.startswith('arxiv:'):
        return None
    path = '/html/' + key.removeprefix('arxiv:') + label
    return 'https://arxiv.org' + path if ARXIV_HTML_PATH_RE.fullmatch(path) else None


def anchor(value):
    return value if value and len(value) <= 128 and SAFE_ANCHOR_RE.fullmatch(value) else ''


def image_url(source, raw):
    if not raw or len(raw) > 512 or any(ord(c) < 33 or c in '?#' for c in raw):
        return None
    try:
        parts = urlsplit(raw)
        if any(part == '..' for part in parts.path.split('/')) or '\\' in raw:
            return None
        # arXiv emits both "paper-vN/figure.png" and directory-relative
        # "figs/figure.png". Never reinterpret a different edition as a folder.
        directory_relative = (not parts.scheme and not parts.netloc and not raw.startswith('/')
                              and not re.match(r'^(?:\./)?(?:[A-Za-z.-]+/)?\d{4}[.\d]*v\d+/', raw))
        value = urljoin(source + '/' if directory_relative else source, raw)
        parsed = urlsplit(value)
    except ValueError:
        return None
    if (parsed.scheme == 'https' and parsed.netloc == 'arxiv.org' and not parsed.query
            and not parsed.fragment and value.startswith(source + '/') and ARXIV_ASSET_PATH_RE.fullmatch(parsed.path)):
        return value
    return None


def _image_candidate(source, attrs):
    candidates = [attrs.get(key) for key in ('data-src', 'data-original')]
    for key in ('data-srcset', 'srcset'):
        candidates.extend(part.split()[0] for part in (attrs.get(key) or '').split(',') if part.split())
    candidates.extend((attrs.get('src'), attrs.get('data')))
    return next((url for raw in candidates if (url := image_url(source, raw))), None)


def _text(parts, limit):
    value = re.sub(r'\s+', ' ', ''.join(parts)).strip()
    return value if len(value) <= limit else value[:limit - 1].rstrip() + '…'


def _span(value):
    return min(int(value), MAX_CELLS) if value and re.fullmatch(r'[1-9][0-9]?', value) else 1


class _Paper(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.stack = []
        self.panels = []
        self.references = {}
        self.blocked_mentions = []
        self.identifiers = Counter()
        self.panel = None
        self.outer_panels = []
        self.paragraph = None
        self.caption = None
        self.picture = None
        self.table_depth = 0
        self.head_depth = 0
        self.row = None
        self.cell = None
        self.cell_parts = []
        self.truncated = False
        self.skip = ''

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in _SKIP:
            self.skip = tag
            return
        value = dict(attrs)
        classes = set((value.get('class') or '').split())
        identifier = anchor(value.get('id'))
        if identifier:
            self.identifiers[identifier] += 1
        # A publisher can omit the end of a float. A LaTeXML article
        # section outside a figure panel resumes the article's body.
        if (self.panel and tag == 'section' and 'ltx_figure_panel' not in classes
                and any(_SECTION.fullmatch(name) for name in classes)):
            self._close(self.outer_panels[0][1] if self.outer_panels else self.panel_depth)
        if tag not in _VOID:
            if len(self.stack) >= 256:
                raise ValueError('HTML nesting exceeds the evidence parser limit')
            self.stack.append((tag, identifier))
        # LaTeXML can wrap several independently numbered table minipages
        # in a single table float, even when the children use figure classes.
        figure = tag == 'figure' or (tag == 'div' and bool(classes & {'ltx_figure', 'ltx_table'}))
        standalone_table = tag == 'table' and identifier and self.panel is None and 'ltx_equation' not in classes
        nested_table_panel = (self.panel is not None and self.panel['kind'] == 'table'
                              and self.caption is None and self.table_depth == 0
                              and 'ltx_figure_panel' in classes
                              and (figure or (tag in ('div', 'span') and 'ltx_block' in classes)))
        if nested_table_panel or ((figure or standalone_table) and self.panel is None):
            if 'ltx_float' in classes and not classes.intersection({'ltx_figure', 'ltx_table'}):
                return
            if len(self.panels) >= MAX_PANELS:
                self.truncated = True
                return
            group = self.panel['anchor'] if nested_table_panel else ''
            if self.panel is not None:
                self.outer_panels.append((self.panel, self.panel_depth))
            kind = 'table' if standalone_table or nested_table_panel or 'ltx_table' in classes else 'figure'
            self.panel = {'anchor':identifier, 'kind':kind, 'caption':'', 'rows':[], 'images':[],
                          'truncated':False, '_targets':set()}
            if standalone_table:
                self.panel['_standalone'] = True
            if group:
                self.panel['_group_anchor'] = group
            self.panel_depth = len(self.stack)
        if self.panel is not None:
            if identifier and (figure or (tag in ('img','object') and 'ltx_graphics' in classes)):
                self.panel['_targets'].add(identifier)
            if ((tag in ('figcaption','caption') or 'ltx_caption' in classes)
                    and self.caption is None and len(self.stack) < self.panel.get('_caption_depth', 257)):
                self.caption = []
                self.caption_depth = len(self.stack)
            if tag == 'picture':
                self.picture = []
            if tag in ('img','object','source') and (tag != 'source' or self.picture is not None):
                self.panel['_has_media'] = True
                url = _image_candidate(self.source, value)
                if self.picture is not None and url:
                    self.picture.append(url)
                elif url:
                    self._add_image(url)
            table = tag == 'table' or 'ltx_tabular' in classes
            if table and not self.table_depth and not self.panel['rows'] and 'ltx_equation' not in classes:
                self.table_depth = len(self.stack)
                self.panel['kind'] = 'table'
            if self.table_depth and len(self.stack) > self.table_depth:
                if (tag == 'thead' or 'ltx_thead' in classes) and not self.head_depth:
                    self.head_depth = len(self.stack)
                if (tag == 'tr' or 'ltx_tr' in classes) and self.row is None:
                    self.row = []
                    self.row_depth = len(self.stack)
                if self.row is not None and (tag in ('td','th') or 'ltx_td' in classes) and self.cell is None:
                    self.cell = {'header':tag == 'th' or 'ltx_th' in classes or bool(self.head_depth),
                                 'colspan':_span(value.get('colspan')),
                                 'rowspan':_span(value.get('rowspan'))}
                    self.cell_depth = len(self.stack)
                    self.cell_parts = []
                elif self.cell is not None:
                    if tag in ('img','object'):
                        self.panel['image_cells'] = True
                    style = (value.get('style') or '').replace(' ', '').lower()
                    if tag in ('b','strong') or 'ltx_font_bold' in classes or 'font-weight:bold' in style:
                        self.cell['bold'] = True
                    if tag == 'u' or 'ltx_underline' in classes or 'text-decoration:underline' in style:
                        self.cell['underline'] = True
            if tag == 'br':
                self.handle_data(' ')
        elif tag in ('p', 'li', 'blockquote') and self.paragraph is None:
            nearest = next((ident for _, ident in reversed(self.stack) if ident), '')
            self.paragraph = {'anchor':nearest, 'exact':bool(identifier), 'parts':[], 'visible':[], 'targets':set()}
            self.paragraph_depth = len(self.stack)
            self.foreign_link_depth = 0
        elif self.paragraph and tag == 'a':
            href = value.get('href') or ''
            try:
                parsed = urlsplit(urljoin(self.source, href))
            except ValueError:
                parsed = None
            if parsed and parsed._replace(fragment='').geturl() == self.source:
                target = anchor(unquote(parsed.fragment))
                if target and len(self.paragraph['targets']) < 16:
                    self.paragraph['targets'].add(target)
            elif href and not self.foreign_link_depth:
                self.foreign_link_depth = len(self.stack)
                self.paragraph['visible'].append(' | ')
        if tag == 'math':
            # LaTeXML exposes a plain-text equivalent for MathML cells.
            # Use it once instead of concatenating every MathML token.
            if value.get('alttext'):
                self.handle_data(value['alttext'])
                self.skip = 'math'
                self.stack.pop()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def _add_image(self, url):
        # Some publishers use a table to arrange the panels of a single figure.
        # Only the final author caption tells us whether these are artwork or table cells.
        images = self.panel.setdefault('_layout_images', []) if self.table_depth else self.panel['images']
        if url not in images:
            if len(images) < MAX_IMAGES:
                images.append(url)
            else:
                self.panel['truncated'] = True

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = ''
            return
        depth = next((i + 1 for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), 0)
        if not depth:
            return
        self._close(depth)

    def _close(self, depth):
        if self.picture is not None and any(tag == 'picture' for tag, _ in self.stack[depth - 1:]):
            if self.picture and self.panel is not None:
                self._add_image(self.picture[0])
            self.picture = None
        if self.caption is not None and depth <= self.caption_depth:
            caption = _text(self.caption, 1600)
            if caption:
                self.panel['caption'] = caption
                self.panel['_caption_depth'] = self.caption_depth
            self.caption = None
        if self.cell is not None and depth <= self.cell_depth:
            self.cell['text'] = _text(self.cell_parts, 400)
            if len(self.row) < MAX_CELLS:
                self.row.append(self.cell)
            else:
                self.panel['truncated'] = True
            self.cell = None
        if self.row is not None and depth <= self.row_depth:
            if self.row and len(self.panel['rows']) < MAX_ROWS:
                self.panel['rows'].append(self.row)
            elif self.row:
                self.panel['truncated'] = True
            self.row = None
        if self.head_depth and depth <= self.head_depth:
            self.head_depth = 0
        if self.table_depth and depth <= self.table_depth:
            self.table_depth = 0
        while self.panel is not None and depth <= self.panel_depth:
            panel = self.panel
            panel.pop('_caption_depth', None)
            layout_images = panel.pop('_layout_images', [])
            layout_only = panel.pop('_standalone', False) and not panel['caption']
            has_media = panel.pop('_has_media', False)
            label = caption_parts(panel['caption'])
            if label:
                # An HTML class describes layout. The author labels the evidence.
                panel['kind'] = label[0]
                if label[0] == 'figure' and layout_images:
                    originals = list(dict.fromkeys(panel['images'] + layout_images))
                    panel['truncated'] |= len(originals) > MAX_IMAGES
                    panel['images'] = originals[:MAX_IMAGES]
                    panel['rows'] = []
                    panel.pop('image_cells', None)
            if not layout_only and (panel['caption'] or panel['images'] or panel['rows'] or has_media):
                if len(self.panels) < MAX_PANELS:
                    self.panels.append(panel)
                else:
                    self.truncated = True
            if self.outer_panels:
                self.panel, self.panel_depth = self.outer_panels.pop()
            else:
                self.panel = None
        if self.paragraph is not None and self.foreign_link_depth and depth <= self.foreign_link_depth:
            self.foreign_link_depth = 0
        if self.paragraph is not None and depth <= self.paragraph_depth:
            para = self.paragraph
            snippet = _text(para['parts'], 840)
            if snippet:
                ref = {'anchor':para['anchor'], 'text':snippet, 'exact':para['exact']}
                for target in para['targets']:
                    entries = self.references.setdefault(target, [])
                    if len(entries) < 12:
                        entries.append(ref)
                if para['parts'] != para['visible']:
                    blocked = figure_mentions(''.join(para['parts'])) - figure_mentions(''.join(para['visible']))
                    if blocked:
                        self.blocked_mentions.append({**ref, 'labels':sorted(blocked)})
            self.paragraph = None
        del self.stack[depth - 1:]

    def handle_data(self, value):
        if self.skip:
            return
        if self.caption is not None:
            self.caption.append(value)
        if self.cell is not None:
            self.cell_parts.append(value)
        if self.paragraph is not None:
            self.paragraph['parts'].append(value)
            if not self.foreign_link_depth:
                self.paragraph['visible'].append(value)


def extract(raw, source):
    parsed = urlsplit(source)
    if parsed.scheme != 'https' or parsed.netloc != 'arxiv.org' or not ARXIV_HTML_PATH_RE.fullmatch(parsed.path):
        raise ValueError('Figure evidence requires a fixed arXiv HTML version')
    parser = _Paper(source)
    parser.feed(raw.decode('utf-8'))
    parser.close()
    if parser.stack:
        parser._close(1)
    for index, panel in enumerate(parser.panels, 1):
        key = panel['anchor']
        targets = panel.pop('_targets') | {key}
        group = panel.pop('_group_anchor', '')
        if group and parser.identifiers[group] == 1:
            panel['group_anchor'] = group
            panel['group_references'] = parser.references.get(group, [])
        if not key or parser.identifiers[key] != 1:
            key = f'figure-local-{index}'
            while key in parser.identifiers:
                key += '-'
            panel.update(anchor=key, publisher_anchor='')
        panel['references'] = []
        for target in sorted(targets, key=lambda value: (value != key, value)):
            if not target or parser.identifiers[target] != 1:
                continue
            for ref in parser.references.get(target, []):
                if ref['exact'] and parser.identifiers[ref['anchor']] != 1:
                    ref = {**ref, 'exact':False}
                if ref not in panel['references'] and len(panel['references']) < 12:
                    panel['references'].append(ref)
        guide = hive_guide.GUIDE.get(panel['anchor']) if source == hive_reader.PAPER else None
        if guide:
            panel['guide'] = {k: v for k, v in guide.items() if k != 'steps'}
            panel['steps'] = guide['steps']
        else:
            panel['steps'] = reading_steps(panel)
    return {'panels':parser.panels, 'truncated':parser.truncated, 'source':source,
            'blocked_mentions':parser.blocked_mentions}


def reading_steps(panel):
    caption = panel['caption'].lower()
    if panel['kind'] == 'table':
        labels = list(dict.fromkeys(cell['text'] for row in panel['rows'][:2] for cell in row
                                    if cell['text'] and len(cell['text']) <= 30 and re.search(r'[A-Za-z]', cell['text'])))[:6]
        steps = ['先讀表頭' + ('（例如 ' + '、'.join(labels) + '）' if labels else '') + '，分清楚比較對象、指標和單位。']
        if 'ablation' in caption:
            steps.append('找完整方法與拿掉一個元件的列。在其他設定相同時，比較同一欄，判斷該元件是否有貢獻。')
        else:
            steps.append('固定同一資料集和實驗條件，比較兩列的同一欄。從作者解讀核對指標方向及是否還有成本差異。')
        return steps
    if re.search(r'\b(?:overview|architecture|pipeline|framework|workflow)\b', caption):
        return ['先照箭頭找輸入、各階段與輸出。用圖說裡的元件名稱對照圖中標籤。',
                '順著一筆輸入走一遍，再讀作者在正文引用這張圖的段落，確認哪些步驟有證據。']
    return ['先讀圖說和圖例，確認每個子圖在比較什麼。若有座標軸，先確認單位及方向。',
            '固定一個條件，觀察兩組的差異。用作者在正文的解讀核對你看到的趨勢。']


def media_type(url, data):
    """Allow image bytes only. SVG is served with a sandbox and no active content."""
    url = url.lower()
    if url.endswith('.png') and data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if url.endswith(('.jpeg','.jpg')) and data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if url.endswith('.webp') and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    if url.endswith('.svg') and re.search(rb'<svg[\s>]', data[:8192]) and not re.search(rb'<!\s*ENTITY\b', data, re.I):
        return 'image/svg+xml'
    raise ValueError('Publisher image format is unavailable')
