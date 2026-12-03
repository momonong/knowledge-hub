"""Identify explicit, attributable study boundaries in a publisher sentence."""
import re


LIMIT = re.compile(
    r'\b(?:is limited to|are limited to|limitation of our|one limitation|'
    r'we (?:do not (?:evaluate|test|support)|have not (?:evaluated|tested|validated)|leave .{1,75} for future work)|'
    r'only (?:support\w*|evaluat\w*|test\w*|applicable|applies|work\w*|run(?:s|ning)?)|'
    r'does not (?:support|generalize|scale)|cannot generalize|remains? resident|'
    r'(?:identif(?:y|ies|ied)|reveal\w*|highlight\w*|expos\w*) '
    r'(?:(?:its|their|our|the) )?(?:(?:current|main|key|notable|remaining) )?'
    r'limitations?[,]? (?:including|such as|in|with|when)|'
    r'requires? (?:at least|access to|a minimum))\b|'
    r'\btrade.off\s*[:：]|僅適用|僅支援|僅測試|目前只|未支援|不支援|研究限制|尚未驗證', re.I)
IMPERSONAL_PRIOR = re.compile(
    r'^(?:the |most |many )?(?:prior|previous|conventional|existing|other|another|recent)\b', re.I)
RESIDENCY = re.compile(r'^(.{2,65}?) remains? resident[.!?。]?$', re.I)

SUPPORT_LIMIT = re.compile(
    r'\b(?:currently )?supports? (?:only (.{2,90}?)|(.{2,90}?) only)[.!?。]?$', re.I)
_BOUNDARY_EXTERNAL = re.compile(
    r'\b(?:before this (?:study|work)|prior to (?:this|our) (?:study|work)|'
    r'most of them|most teams|these works|that line of work|'
    r'(?:prior|previous|existing|traditional|other|recent) (?:studies|work|methods|approaches|systems|models))\b'
    r'|既有方法|以往研究|多數團隊', re.I)
_BOUNDARY_SELF = re.compile(
    r'\b(?:we|our|this (?:work|study|paper|release|system|method|approach|model)|'
    r'the (?:proposed )?(?:system|method|approach|model|release))\b|我們|本文|本研究|本方法|此方法|本版', re.I)
_BOUNDARY_FAILURE = re.compile(
    r'\b(?:a limitation (?:is|of (?:our|this))|(?:its|our|the) (?:main|primary|remaining) weakness|'
    r'(?:is|are|remain(?:s|ed)?) (?:a )?(?:(?:practical|significant|major|fundamental) ){0,2}limitations?|'
    r'remain(?:s|ed)? (?:the )?(?:most )?(?:difficult|challenging)|'
    r'(?:is|are|remain(?:s|ed)?) limited by|not (?:considered|evaluated|tested) here|'
    r'not captured by (?:our|this|the reported)|'
    r'(?:still|consistently) fails? (?:to|when|on)|cannot (?:be assumed|recover|generalize|support))\b'
    r'|本(?:文|方法|研究).{0,28}(?:限制|失效|無法)|僅適用|僅測試|尚未驗證', re.I)
_BOUNDARY_CONTROL = re.compile(
    r'\b(?:only when|'
    r'under (?:the |an? )?(?:original|fixed|identical) (?:calibration|conditions?|budget|settings?)|'
    r'holding .{2,100} fixed|'
    r'does not (?:in general |necessarily )?(?:satisfy|establish|imply|demonstrate))\b', re.I)
_BOUNDARY_COST = re.compile(r'^\s*(?:[-*]\s+)?trade.off\s*[:：]', re.I)
_BOUNDARY_CLAUSE = re.compile(r'[;；]|,\s*yet\b|\b(?:but|however|nevertheless|whereas)\b', re.I)
_SENSITIVITY = re.compile(r'\b(?:sensitive|sensitivity) to\b', re.I)
_UNASSERTED_SENSITIVITY = re.compile(
    r'\b(?:whether|not|no|insensitive|avoid\w*|reduc\w*|mitigat\w*|minimi[sz]\w*|'
    r'lower\w*|eliminat\w*|decreas\w*)\b', re.I)
_UNTESTED = re.compile(
    r"\b(?:(?:was|were) (?:not|never)|(?:has|have) not been|we (?:did not|have not)) "
    r"(?:stud(?:y|ied)|test(?:ed)?|evaluat(?:e|ed)|measur(?:e|ed)|validat(?:e|ed)|investigat(?:e|ed))\b", re.I)


def _stated_sensitivity(sentence):
    # A method can mitigate sensitivity in one clause and describe an ongoing
    # sensitivity in the next. Only evaluate the assertion containing the match.
    for clause in _BOUNDARY_CLAUSE.split(sentence):
        for match in _SENSITIVITY.finditer(clause):
            if not _UNASSERTED_SENSITIVITY.search(clause[:match.start()]):
                return True
    return False


def strength(sentence, role):
    if IMPERSONAL_PRIOR.search(sentence) or _BOUNDARY_EXTERNAL.search(sentence):
        return 0
    # A stated gap in evaluation is distinct from how few steps a procedure uses.
    if _UNTESTED.search(sentence):
        return 7 if role == 'limitations' else 6
    explicit = _BOUNDARY_FAILURE.search(sentence)
    own = role == 'limitations' or _BOUNDARY_SELF.search(sentence)
    if explicit and (own or role in ('conclusion', 'results')):
        return 7 if role == 'limitations' else 6
    if RESIDENCY.search(sentence) or _BOUNDARY_COST.search(sentence):
        return 4
    if own and (LIMIT.search(sentence) or SUPPORT_LIMIT.search(sentence)):
        return 5 if role == 'limitations' else 4
    if own and (_BOUNDARY_CONTROL.search(sentence) or _stated_sensitivity(sentence)):
        return 3 if role == 'limitations' else 2
    return 0
