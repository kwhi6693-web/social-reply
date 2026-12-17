"""Validation and comparison for private-chat suggestion feedback."""
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from .integrity import Error, text
from .knowledge import TOPICS

EDITED_THRESHOLD = 0.35
MAX_SUGGESTION_VERSIONS = 10
SUGGESTION_CARD_LINE_LIMIT = 120
RESULTS = {'verbatim', 'edited', 'unused', 'unknown'}
USED_RESULTS = {'verbatim', 'edited'}
REACTION_CATEGORIES = ('接住展开', '平淡回应', '冷淡单字', '回避转移', '主动推进', '拒绝收住')
CARD_ID = re.compile(r'V(?:0[1-9]|[1-3][0-9])')
REACTION_PREFIX = re.compile(r'\[反应\]\s*\[V[0-9]{2}\]')
REACTION_CLAIM = re.compile(rf'\[反应\] \[({CARD_ID.pattern})\] ({"|".join(REACTION_CATEGORIES)})：.+')
SUGGESTION_FIELDS = {'replies', 'cards', 'topic', 'round', 'event_group', 'chat_source_id'}
CJK_NAMES = ('CJK ', 'HIRAGANA ', 'KATAKANA ', 'HANGUL ', 'IDEOGRAPHIC ')


def _is_cjk(char):
    return unicodedata.name(char, '').startswith(CJK_NAMES)


def _join_reply_parts(parts):
    joined = []
    previous = ''
    for part in parts:
        if not part:
            continue
        if previous and not (_is_cjk(previous[-1]) and _is_cjk(part[0])):
            joined.append(' ')
        joined.append(part)
        previous = part
    return ''.join(joined)


def _normalized_reply(reply, *, first=True, last=True):
    value = unicodedata.normalize('NFKC', reply).strip()
    start, end = 0, len(value)
    # Inside a group only ordinary separators may disappear at a bubble boundary.
    def trim(char, outer):
        return char.isspace() or (unicodedata.category(char).startswith('P') if outer else char in ',。!?、')

    while start < end and trim(value[start], first):
        start += 1
    while end > start and trim(value[end - 1], last):
        end -= 1
    return _join_reply_parts(value[start:end].split())


def _fold_boundaries(candidate, sent, breaks):
    """Drop ordinary separators only where adjacent matching text spans a real split."""
    if not breaks or candidate == sent:
        return candidate
    matcher = SequenceMatcher(None, candidate, sent, autojunk=False)
    chunks = []
    for tag, i, j, left, right in matcher.get_opcodes():
        gap = candidate[i:j]
        if (tag == 'delete' and left in breaks and i and j < len(candidate)
                and all(c in ',。!?、 ' for c in gap)
                and candidate[i-1] == sent[left-1] and candidate[j] == sent[left]):
            continue
        chunks.append(gap)
    return ''.join(chunks)


@dataclass(frozen=True)
class Match:
    version: int | None = None
    result: str = 'unknown'
    similarity: float | None = None
    learnable: bool = False

    def priority(self):
        return (self.result == 'verbatim', self.result == 'edited', not self.learnable,
                self.similarity, self.version)


def _compare(candidate, sent, punctuation, version):
    if candidate == sent:
        return Match(version, 'edited' if punctuation else 'verbatim', 1.0, False)
    matcher = SequenceMatcher(None, candidate, sent, autojunk=False)
    score = matcher.ratio()
    if len(sent) >= 4:
        longest = matcher.find_longest_match().size
        if score >= 0.70 or (longest >= 4 and longest * 5 >= len(sent) * 3):
            return Match(version, 'edited', score, False)
    return Match(version, 'edited' if score >= EDITED_THRESHOLD else 'unused', score, True)


def best_match(versions, sent_reply):
    """Compare a single bubble or a complete group against each delivery."""
    messages = sent_reply if isinstance(sent_reply, list) else [sent_reply]
    if not messages or any(not isinstance(m, str) or not m.strip() for m in messages):
        return Match()
    bodies = [m for m in messages if _normalized_reply(m)]
    punctuation = len(bodies) != len(messages)
    words = [_normalized_reply(m, first=i == 0, last=i == len(bodies) - 1)
             for i, m in enumerate(bodies)]
    if not words:
        return Match()
    sent = ''.join(words)
    breaks = set()
    offset = 0
    for word in words[:-1]:
        offset += len(word)
        breaks.add(offset)
    best = None
    for version in range(len(versions), 0, -1):
        for reply in versions[version - 1]['replies']:
            candidate = _normalized_reply(reply)
            if not candidate:
                continue
            candidate = _fold_boundaries(candidate, sent, breaks)
            match = _compare(candidate, sent, punctuation, version)
            if match.result == 'verbatim':
                return match
            if best is None or match.priority() > best.priority():
                best = match
    return best or Match()


def match_suggestion(versions, sent_reply):
    match = best_match(versions, sent_reply)
    return match.version, match.result


def classify_reply(replies, sent_reply):
    return best_match([{'replies': replies}], sent_reply).result


def card_ids(cards):
    if (not isinstance(cards, list) or len(cards) > 39 or
            any(not isinstance(card, str) or not CARD_ID.fullmatch(card) for card in cards)):
        raise Error('cards must be a list of knowledge card IDs V01–V39')
    return list(dict.fromkeys(cards))


def suggestion_data(replies, cards, topic, round, event_group):
    if not isinstance(replies, list) or not replies or any(not isinstance(reply, str) for reply in replies):
        raise Error('replies must contain at least one sendable reply')
    replies = [text(reply, 2000) for reply in replies]
    if sum(len(reply) for reply in replies) > 8000:
        raise Error('suggestion replies exceed 8000 characters in total')
    if not isinstance(topic, str) or topic not in TOPICS:
        raise Error('suggestion topic must be a supported context topic')
    if type(round) is not int or round < 0:
        raise Error('suggestion round must be a nonnegative integer')
    return {'replies': replies, 'cards': card_ids(cards), 'topic': topic,
            'round': round, 'event_group': text(event_group, 120)}


def reaction_text(value):
    return text(' '.join(unicodedata.normalize('NFKC', text(value, 900)).split()), 900)
