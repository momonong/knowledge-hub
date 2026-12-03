"""Keep comparison prose only when its reported values have the cited owners.

This handles explicit paired transitions and per-method measurements. Other
comparisons can still be read directly in the publisher's supplied excerpts.
"""
from hashlib import sha256
import re
import unicodedata
from typing import NamedTuple

from .excerpts import sentence_spans
from .grounding import _measures
from .metric_notation import plain_metric, standalone_numbers


_EXCERPT = '比較對象與結果的對應需核對。作者原文寫道「{}」。'
_METRICS = {
    'variance': r'variance|變異數|方差',
    'precision': r'precision|精確率|精準率',
    'recall': r'recall|召回率',
    'accuracy': r'accuracy|準確率',
    'success': r'success(?: rate)?|成功率',
    'latency': r'latency|延遲',
    'throughput': r'throughput|吞吐量?',
    'decoding speed': r'decoding speed|解碼速度',
    'speedup': r'speedup|加速比',
}
_METRICS = {key: re.compile(pattern, re.I) for key, pattern in _METRICS.items()}
_NAME = re.compile(r'(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_-]*(?: +[A-Za-z][A-Za-z0-9_-]*)*')
_IGNORED = {'a', 'an', 'the', 'on', 'of', 'in', 'and', 'with', 'alone', 'only', 'method', 'model'}
_COMPARISON = re.compile(r'\b(?:compar(?:ed|ing)|versus|vs\.|whereas|than|over|from .{1,50}? to )', re.I)
_PEERS = re.compile(r';|；|\b(?:whereas|while|versus|vs\.?|but)\s+|,\s*and\s+(?=[A-Z])', re.I)
_VERB = re.compile(r'\s+(?:attains?|achieves?|reports?|reaches?|scores?|yields?|has|have|gives?|'
                   r'has shown|shows?|obtains?|raises?|reduces?|increases?|decreases?|doubles?|triples?)\b', re.I)
_QUANTITY = r'[+−-]?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:[%×]|ms\b))?'
_TRANSITION = re.compile(rf'\bfrom\s+({_QUANTITY})\s+to\s+({_QUANTITY})', re.I)
_DATASET = r'[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)*'
_DATASET_RESULT = re.compile(
    rf'\s*(?P<dataset>{_DATASET})\s*的\s*(?P<metric>[^，。；]+?)\s*(?:從|由)\s*(?P<before>{_QUANTITY})'
    rf'\s*(?P<change>提升|上升|增加|提高|下降|降低|減少)?(?:到|至)\s*(?P<after>{_QUANTITY})[。.]?\s*', re.I)
_CHANGE_END = r'(?=\s*(?:(?:了|至|到|為|by)?\s*[0-9一二兩三四五六七八九十]|[。；，,;]|$))'
_NEGATED = re.compile(r'未|不(?:是|會|曾|比|再|如|及)|並不|沒有|無法|\b(?:no|not|never)\b', re.I)
_FACTOR_DIGITS = dict(zip('一二三四五六七八九十兩', [1,2,3,4,5,6,7,8,9,10,2]))
_CHINESE_FACTOR = re.compile(r'([一二兩三四五六七八九十百千零點]+)\s*倍')
_UP = re.compile(r'更(?:高|大|快)|較(?:高|大|快)|高於|大於(?!或等於)|\b(?:higher|greater)\b|'
                 r'(?:增加|提高|提升|上升|升至|increases?)' + _CHANGE_END, re.I)
_DOWN = re.compile(r'更(?:低|小|慢)|較(?:低|小|慢)|低於|小於(?!或等於)|\b(?:lower|smaller)\b|'
                   r'(?:減少|降低|下降|降至|decreases?)' + _CHANGE_END, re.I)
_SOURCE_DIRECTION = re.compile(r'\b(increases?|raises?|doubles?|triples?|higher|greater|'
                               r'reduces?|lowers?|decreases?|smaller)\b', re.I)
_EFFECT = re.compile(r'\b(?P<direction>triples?|doubles?|increases?|raises?|reduces?|lowers?|decreases?|'
                     r'higher|greater|lower|smaller)\s+(?:(?:the|its|cross.seed|sample|overall|mean)\s+)*'
                     r'(?P<metric>variance|precision|recall|accuracy|latency|throughput|success rate|speedup)\b', re.I)


class _Observation(NamedTuple):
    owner: str
    metrics: set
    amounts: set
    direction: int


def _metrics(text):
    return {key for key, pattern in _METRICS.items() if pattern.search(text)}


def _names(text):
    text = re.sub(r'均勻[取採]樣', ' uniform sampling ', text)
    text = re.sub(r'隨機[取採]樣', ' random sampling ', text)
    text = text.replace('分組', ' grouping ')
    for pattern in _METRICS.values():
        text = pattern.sub(' ', text)
    return [' '.join(w for w in match[0].lower().split() if w not in _IGNORED)
            for match in _NAME.finditer(text)]


def _owner_matches(label, owner):
    return bool(label and re.search(r'(?<![a-z0-9_-])' + re.escape(label) + r'(?![a-z0-9_-])', owner, re.I))


def _amounts(text):
    text = unicodedata.normalize('NFKC', text)
    values = _measures(text)
    measured = {amount for amount, _ in values}
    factors = {(_FACTOR_DIGITS.get(word, word), '×') for word in _CHINESE_FACTOR.findall(text)}
    return values | factors | {(number, '') for number in standalone_numbers(text) - measured}


def _subject(clause):
    verb = _VERB.search(clause)
    if not verb:
        labelled = re.fullmatch(r'\s*([A-Za-z][A-Za-z0-9 _-]{0,60}):\s*(.+)', clause)
        return (labelled[1].lower().strip(), labelled[2]) if labelled else ('', '')
    # Drop a heading, task or experiment qualifier before the grammatical subject.
    prefix = re.sub(r'\([^()]*\)', '', clause[:verb.start()])
    return re.split(r'[:,]', prefix)[-1].strip(' ,').lower(), clause[verb.start():]


def _source_direction(field):
    verb = _SOURCE_DIRECTION.search(field)
    if not verb:
        return 0
    return -1 if verb[1].lower().startswith(('reduc', 'lower', 'decreas', 'smaller')) else 1


def _source_facts(quote):
    """Yield an owner, its stated metric(s), its observation and its direction."""
    for start, end, _ in sentence_spans(quote):
        sentence = quote[start:end]
        compared = re.search(r'\bcompared (?:with|to) ([^,]+),\s*(.+)', sentence, re.I)
        if compared:
            baseline, treatment = compared.groups()
            owner, predicate = _subject(treatment)
            for i, field in enumerate(re.split(r'\band\b', predicate, flags=re.I)):
                if i and _subject(field)[0]:
                    # A coordinated sentence can introduce another treatment.
                    # The baseline relationship for that subject is unspecified.
                    break
                if owner and not _NEGATED.search(field) and (pair := _TRANSITION.search(field)):
                    metrics = _metrics(field[:pair.start()])
                    before, after = _amounts(pair[1]), _amounts(pair[2])
                    if len(before) == len(after) == 1:
                        left, left_unit = next(iter(before))
                        right, right_unit = next(iter(after))
                        if left_unit == right_unit:
                            direction = (right > left) - (right < left)
                            yield _Observation(baseline, metrics, before, 0)
                            yield _Observation(owner, metrics, after, direction)
        for peer in _PEERS.split(sentence):
            owner, predicate = _subject(peer)
            if not owner:
                continue
            # A coordinated predicate ("A yields ... over B and triples
            # variance") keeps A as its subject. A different named subject
            # after "and" does not inherit A.
            for i, field in enumerate(re.split(r'\band\b', predicate, flags=re.I)):
                if i:
                    next_owner, next_predicate = _subject(field)
                    if next_owner:
                        owner, field = next_owner, next_predicate
                # The causal explanation can negate a different proposition.
                field = re.split(r'\b(?:because|although|even though)\b', field, maxsplit=1, flags=re.I)[0]
                if _NEGATED.search(field):
                    continue
                if effect := _EFFECT.search(field):
                    prefix = field[:effect.start()].strip()
                    if not prefix or _VERB.fullmatch(' ' + prefix):
                        verb = effect['direction'].lower()
                        factor = 2 if verb.startswith('double') else 3 if verb.startswith('triple') else None
                        quantities = {(factor, '×')} if factor else set()
                        yield _Observation(owner, _metrics(effect['metric']), quantities, _source_direction(effect[0]))
                quantities = _amounts(field)
                if len(quantities) == 1:
                    yield _Observation(owner, _metrics(owner) | _metrics(field), quantities, _source_direction(field))


def _metric_identity(label):
    # The metric and any subscript/qualifier identify the measurement together.
    metrics = _metrics(label)
    if len(metrics) != 1:
        return None
    metric = next(iter(metrics))
    return metric, _METRICS[metric].sub('', label).strip().casefold()


def _verified_dataset_result(text, quotes):
    claim = _DATASET_RESULT.fullmatch(plain_metric(text))
    if not claim or not (metric := _metric_identity(claim['metric'])):
        return False
    before, after = _amounts(claim['before']), _amounts(claim['after'])
    if len(before) != 1 or len(after) != 1:
        return False
    start, unit = next(iter(before))
    end, end_unit = next(iter(after))
    if unit != end_unit:
        return False
    if change := claim['change']:
        if end == start or (end < start) != (change in {'下降', '降低', '減少'}):
            return False
    for quote in quotes:
        for left, right, _ in sentence_spans(quote):
            sentence = plain_metric(quote[left:right])
            owner, predicate = _subject(sentence)
            pair = _TRANSITION.search(predicate)
            if not owner or not pair or _NEGATED.search(sentence):
                continue
            verb = _VERB.match(predicate)
            if not verb or _metric_identity(predicate[verb.end():pair.start()]) != metric:
                continue
            source_direction = _source_direction(verb[0])
            if source_direction and source_direction != (end > start) - (end < start):
                continue
            location = re.fullmatch(rf'\s+(?:on|in)\s+({_DATASET})[.]?', predicate[pair.end():], re.I)
            if location and location[1].casefold() == claim['dataset'].casefold():
                if _amounts(pair[1]) == before and _amounts(pair[2]) == after:
                    return True
    return False


def _verified(text, facts):
    owner = ''
    for clause in re.split(r'[，；;。]|,(?!\d{3}\b)|\bwhereas\b|而(?=\s*[a-zA-Z])', text):
        labels = [label for label in _names(clause) if label]
        if labels:
            # If the claim names a new subject it cannot borrow the preceding
            # subject's values. Unknown or ambiguous comparisons use the source.
            owner = labels[-1] if len(labels) == 1 else ''
        metrics = _metrics(clause)
        up, down = _UP.search(clause), _DOWN.search(clause)
        if up and down:
            return False
        direction = 1 if up else -1 if down else 0
        quantities = _amounts(clause)
        if not quantities and not direction:
            continue
        if _NEGATED.search(clause):
            return False
        matches = [fact for fact in facts if _owner_matches(owner, fact.owner)]
        if len({fact.owner for fact in matches}) != 1 or (direction and not (metrics or quantities)):
            return False
        if not metrics and len({a for fact in matches for a in fact.amounts}) > 1:
            return False
        # One observation must support the metric, amount and direction together.
        # Several figures in one clause cannot establish their individual roles.
        if len(quantities) > 1 or not any(
                metrics <= fact.metrics and quantities <= fact.amounts and (not direction or direction == fact.direction)
                for fact in matches):
            return False
    return True


def checked_comparison(section):
    if section.get('missing') or not (citations := section.get('citations')):
        return section
    text = section['text']
    quotes = [cite['quote'] for cite in citations]
    if any(text == _EXCERPT.format(quote) for quote in quotes):
        return section
    numbers = _amounts(text)
    if not (_UP.search(text) or _DOWN.search(text) or numbers):
        return section
    by_quote = [list(_source_facts(quote)) for quote in quotes]
    facts = [fact for group in by_quote for fact in group]
    if not (any(_COMPARISON.search(q) for q in quotes) or len({fact.owner for fact in facts}) > 1
            or any(fact.direction for fact in facts)
            or (len(numbers) > 1 and any(len(_amounts(q)) > 1 for q in quotes))):
        return section
    # A second citation about a different metric can use a longer name
    # for the same method. Evaluate the comparison within each excerpt.
    if any(_verified(text, group) for group in by_quote) or _verified_dataset_result(text, quotes):
        return section
    metrics = _metrics(text)
    selected = max(citations, key=lambda c: (len(metrics & _metrics(c['quote'])), len(numbers & _amounts(c['quote']))))
    return {
        **section,
        'text': _EXCERPT.format(selected['quote']),
        'attribution': {
            'presentation': 'source_excerpt',
            'reason': 'comparison_attribution_unverified',
            'citation_id': selected['id'],
            'original_text_sha256': sha256(text.encode()).hexdigest(),
        },
    }
