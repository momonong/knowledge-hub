"""Match explicit measurement questions to quantities in the cited publisher text."""
import re
from fractions import Fraction
from hashlib import sha256
import unicodedata

from .metric_notation import plain_math


# Factors yield joules, metres, watts and seconds. A compound unit keeps its
# denominator, so a battery capacity cannot establish consumption per kilometre.
_ENERGY = {'mWh': '3.6', 'Wh': 3600, 'kWh': 3600000, 'MWh': 3600000000,
           'mJ': '0.001', 'J': 1, 'kJ': 1000, 'MJ': 1000000,
           'watt-hour': 3600, 'kilowatt-hour': 3600000,
           '瓦時': 3600, '千瓦時': 3600000, '焦耳': 1}
_DISTANCE = {'km': 1000, 'kilometer': 1000, 'kilometre': 1000, '公里': 1000,
             'm': 1, 'meter': 1, 'metre': 1, '公尺': 1, 'mi': '1609.344', 'mile': '1609.344', '英里': '1609.344'}
_POWER = {'mW': '0.001', 'W': 1, 'kW': 1000, 'MW': 1000000, 'watt': 1, '瓦': 1, '千瓦': 1000}
_TIME = {'μs': '0.000001', 'us': '0.000001', 'ms': '0.001', 'millisecond': '0.001', '毫秒': '0.001',
         's': 1, 'second': 1, '秒': 1, 'min': 60, 'minute': 60, '分鐘': 60}
_PERCENT = {'%': 1, 'percent': 1}
_PLURALS = {'watt','watt-hour','kilowatt-hour','meter','metre','kilometer','kilometre','mile','millisecond','second','minute'}


def _units(table):
    return '|'.join(re.escape(unit) + ('s?' if unit in _PLURALS else '')
                    for unit in sorted(table, key=len, reverse=True))


_RATIO = rf'(?P<energy>{_units(_ENERGY)})\s*(?:/|\bper\b|每)\s*(?P<scale>100\s*)?(?P<distance>{_units(_DISTANCE)})'
_UNIT = re.compile(rf"(?<![A-Za-z'/’])(?:{_RATIO}|(?P<capacity>{_units(_ENERGY)})|(?P<power>{_units(_POWER)})|"
                   rf'(?P<time>{_units(_TIME)})|(?P<percent>{_units(_PERCENT)}))(?![A-Za-z])', re.I)
_NUMBER = r'[+−-]?\d+(?:,\d{3})*(?:\.\d+)?'
_BEFORE = re.compile(rf'(?<![\w.])(?:({_NUMBER})\s*(?:to|至|到|–|—|-)\s*)?({_NUMBER})\s*$', re.ASCII)
_AFTER = re.compile(rf'^\s*[)\]]?\s*(?:(?:is|was|were|of|of about|averaged)\s+|[:=為約]\s*)({_NUMBER})', re.I)
_ASK = re.compile(r'多少|幾|多久|有無|有沒有|是否|報告|量測|測得|分別|how (?:much|many|long)|what (?:is|was|are|were)|report', re.I)
_NAMED = {
    'intensity': re.compile(r'每(?:公|英)里.{0,8}(?:能耗|耗電|耗能)|energy (?:consumption|use) per (?:kilo)?met', re.I),
    'duration': re.compile(r'延遲|耗時|需要多久|latency|elapsed time', re.I),
    'power': re.compile(r'功耗|功率|power (?:draw|consumption)', re.I),
    'percent': re.compile(r'成功率|準確率|success rate|accuracy', re.I),
}


def _plain(text):
    return unicodedata.normalize('NFKC', plain_math(text)).replace('−', '-')


def _factor(table, symbol):
    if symbol.lower().endswith('s') and symbol[:-1].lower() in _PLURALS:
        symbol = symbol[:-1]
    if symbol in table:
        return Fraction(table[symbol])
    # Spelled-out words admit casing variants. For SI prefixes, m/M can
    # differ by a billion; only an unambiguous spelling is admissible.
    if symbol.isascii() and len(symbol) <= 4:
        return None
    choices = {scale for name, scale in table.items() if name.casefold() == symbol.casefold()}
    return Fraction(choices.pop()) if len(choices) == 1 else None


def _matches(text):
    for m in _UNIT.finditer(text):
        if m['distance']:
            energy, distance = _factor(_ENERGY, m['energy']), _factor(_DISTANCE, m['distance'])
            if energy and distance:
                yield m, 'intensity', energy / (distance * (100 if m['scale'] else 1))
        elif not re.match(r'\s*(?:/|\bper\b)', text[m.end():], re.I):
            for key, dimension, table in [('capacity','energy',_ENERGY), ('power','power',_POWER),
                                          ('time','duration',_TIME), ('percent','percent',_PERCENT)]:
                if m[key] and (scale := _factor(table, m[key])):
                    yield m, dimension, scale
                    break


def requested_measurements(question):
    # An incidental time budget in a method question does not request a latency.
    clauses = re.split(r'[，；;。？?]|,(?!\d)', _plain(question))
    dimensions = set()
    for index, clause in enumerate(clauses):
        asks = _ASK.search(clause)
        listed = index + 1 < len(clauses) and re.match(r'\s*(?:各|分別)?是多少', clauses[index + 1])
        if asks or listed:
            dimensions.update(dim for _, dim, _ in _matches(clause))
            dimensions.update(dim for dim, name in _NAMED.items() if name.search(clause))
    return dimensions


def _values(text):
    text = _plain(text)
    for match, dimension, factor in _matches(text):
        number = _BEFORE.search(text[:match.start()]) or _AFTER.match(text[match.end():])
        if number:
            for token in filter(None, number.groups()):
                value = Fraction(token.replace(',', ''))
                yield dimension, value * factor, value, match.group(0).lower().strip()


def converted_durations(section):
    # Grounding already checks literal ms/s values. Supply only exact equivalent
    # display units for this question; retain every other claim's normal checks.
    cited = {value for cite in section['citations'] for dim, value, _, _ in _values(cite['quote']) if dim == 'duration'}
    return {(raw, 'ms' if unit in {'ms','毫秒','millisecond','milliseconds'} else 's')
            for dim, value, raw, unit in _values(section['text']) if dim == 'duration' and value in cited
            and unit in {'ms','毫秒','millisecond','milliseconds','s','秒','second','seconds'}}


def checked_measurement(section, requested):
    if not requested or section['missing']:
        return section
    citations = section['citations']
    relevant = []
    supported = set()
    for cite in citations:
        values = {(dim, value) for dim, value, _, _ in _values(cite['quote']) if dim in requested}
        if values:
            relevant.append(cite)
            supported.update(values)
    previous = section.get('attribution', {})
    original_hash = previous.get('original_text_sha256') or sha256(section['text'].encode()).hexdigest()
    if not relevant:
        return {**section, 'text':'原文未交代', 'citations':[], 'missing':True,
                'attribution':{'presentation':'missing', 'reason':'requested_measurement_absent',
                               'original_text_sha256':original_hash, 'rejected_citation_ids':[c['id'] for c in citations]}}
    if previous.get('presentation') == 'source_excerpt':
        if any(c['id'] == previous.get('citation_id') for c in relevant):
            return section
    else:
        claims = {(dim, value) for dim, value, _, _ in _values(section['text'])}
        requested_claims = {claim for claim in claims if claim[0] in requested}
        if not claims or (requested_claims and requested_claims <= supported):
            return section
    cite = relevant[0]
    return {**section, 'text':f'所問量測可核對的原文為「{cite["quote"]}」。', 'citations':relevant,
            'attribution':{'presentation':'source_excerpt', 'reason':'requested_measurement_unverified',
                           'citation_id':cite['id'], 'original_text_sha256':original_hash}}
