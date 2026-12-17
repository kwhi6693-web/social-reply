"""Validation and comparison for private-chat suggestion feedback."""
import re
import unicodedata

from .integrity import Error, text
from .knowledge import TOPICS

MAX_SUGGESTION_VERSIONS = 10
SUGGESTION_CARD_LINE_LIMIT = 120
RESULTS = {'verbatim', 'edited', 'unused', 'unknown'}
USED_RESULTS = {'verbatim', 'edited'}
REACTION_CATEGORIES = ('接住展开', '平淡回应', '冷淡单字', '回避转移', '主动推进', '拒绝收住')
CARD_ID = re.compile(r'V(?:0[1-9]|[1-3][0-9])')
REACTION_PREFIX = re.compile(r'\[反应\]\s*\[V[0-9]{2}\]')
REACTION_CLAIM = re.compile(rf'\[反应\] \[({CARD_ID.pattern})\] ({"|".join(REACTION_CATEGORIES)})：.+')
SUGGESTION_FIELDS = {'replies', 'cards', 'topic', 'round', 'event_group', 'chat_source_id'}
PARTICLES = frozenset('呀啊啦吧呢哦嘛哈')
SEPARATORS = frozenset(',。!?、 ')
OUTCOMES = {'verbatim': 'verbatim', 'restyled': 'edited', 'added': 'edited',
            'partial': 'edited', 'own': 'unused'}
KEYCAP = re.compile(r'[#*0-9]\ufe0f?\u20e3')
EMOJI = re.compile(r'[\U0001f000-\U0001faff\u2600-\u27bf'
                   r'\ufe0e\ufe0f\u200d\u20e3\U000e0020-\U000e007f©®™❤]')


def _fold(value):
    return unicodedata.normalize('NFKC', value).casefold()


def _decoration(char):
    return char.isspace() or unicodedata.category(char).startswith('P') or bool(EMOJI.fullmatch(char))


def _normalized_reply(reply):
    value = _fold(reply)
    left, right = 0, len(value)
    while left < right:
        if keycap := KEYCAP.match(value, left):
            left = keycap.end()
        elif _decoration(value[left]):
            left += 1
        else:
            break
    while right > left and _decoration(value[right - 1]):
        if value[right-1] == '\u20e3':
            start = right - (3 if value[right-2:right-1] == '\ufe0f' else 2)
            if start >= left and KEYCAP.fullmatch(value, start, right):
                right = start
                continue
        right -= 1
    return value[left:right]


def _surface(value):
    """Keep protected punctuation in the content. Index edits by the surrounding text."""
    core, marks = [], {}
    keycap_end = 0
    for i, char in enumerate(value):
        if char.isdigit() and (keycap := KEYCAP.match(value, i)):
            keycap_end = keycap.end()
        between = 0 < i < len(value) - 1
        protected = between and (
            (char == '.' and value[i-1].isdigit() and value[i+1].isdigit()) or
            (char in '-‐' and value[i-1].isalnum() and value[i+1].isalnum()))
        if not protected and (i < keycap_end or char in PARTICLES or _decoration(char)):
            marks.setdefault(len(core), []).append(char)
        else:
            core.append(char)
    return ''.join(core), marks


def _changes(before, after):
    changes = []
    for offset in sorted(before.keys() | after.keys()):
        old, new = before.get(offset, []), after.get(offset, [])
        start = 0
        while start < min(len(old), len(new)) and old[start] == new[start]:
            start += 1
        old, new = old[start:], new[start:]
        while old and new and old[-1] == new[-1]:
            old.pop()
            new.pop()
        for action, chars in [('remove', old), ('add', new)]:
            if chars:
                changes.append((action, ''.join(chars)))
    return tuple(changes)


def _at_boundaries(candidate, pieces):
    """Consume each real boundary once. Standalone marks must occur at that edge."""
    offset = 0
    for i, part in enumerate(pieces):
        standalone = not _normalized_reply(part)
        if i:
            if standalone:
                # Ordinary separators can surround an original punctuation bubble.
                while (offset < len(candidate) and candidate[offset] in SEPARATORS
                       and not candidate.startswith(part, offset)):
                    offset += 1
            else:
                while offset < len(candidate) and candidate[offset] in SEPARATORS:
                    offset += 1
                part = part.lstrip(',。!?、 ')
        if i + 1 < len(pieces) and not standalone:
            part = part.rstrip(',。!?、 ')
        if not candidate.startswith(part, offset):
            return False
        offset += len(part)
    return not candidate[offset:].strip(',。!?、 ')


def sticker(value):
    if not isinstance(value, dict):
        return False
    if value.get('type') != 'sticker' or set(value) - {'type', 'caption', 'id'}:
        raise Error('expected a sticker with optional caption and id')
    if 'caption' in value:
        text(value['caption'])
    if 'id' in value:
        text(value['id'], 120)
    return True


def bubble_value(bubble):
    if 'type' in bubble:
        return {k: v for k, v in bubble.items() if k != 'speaker'}
    return bubble['text']


class Match:
    def __init__(self, adoption=None, version=None, judged_by=None, parts=(), changes=(), nontext=False):
        self.adoption = adoption
        self.version = version
        self.judged_by = judged_by
        self.parts = parts
        self.changes = changes
        self.nontext = nontext

    @property
    def result(self):
        return 'unused' if self.nontext else OUTCOMES.get(self.adoption, 'unknown')

    @property
    def rank(self):
        return {'verbatim': 4, 'partial': 3, 'restyled': 2, 'added': 2, 'own': 1, None: 0}[self.adoption]

    def fields(self):
        data = dict(adoption=self.adoption, judged_by=self.judged_by,
                    learnable=self.adoption in ('own', 'added', 'restyled'), user_parts=list(self.parts))
        if self.changes:
            data['edits'] = [dict(action=action, text=part) for action, part in self.changes]
        return data


def fewest_edits(matches):
    """Only attribute a version when both character and fragment counts agree."""
    def choose(size):
        return min(matches, key=lambda m: (size(m), -m.version))

    by_parts = choose(lambda m: len(m.changes))
    by_chars = choose(lambda m: sum(len(part) for _, part in m.changes))
    if by_parts is not by_chars:
        raise Error('fragment and character counts select different edits; attribution pending')
    if any(m.version == by_parts.version and len(m.changes) == len(by_parts.changes)
           and m.changes != by_parts.changes for m in matches):
        raise Error('different edits tied in the same delivery; attribution pending')
    return by_parts


def best_match(versions, sent_reply):
    messages = sent_reply if isinstance(sent_reply, list) else [sent_reply]
    messages = [m for m in messages if not sticker(m)]
    if not messages:
        return Match(judged_by='code', nontext=True) if sent_reply else Match()
    if any(not isinstance(m, str) or not m.strip() for m in messages):
        return Match()
    pieces = [_fold(m) for m in messages]
    extra = [not _normalized_reply(m) for m in messages]
    if all(extra):
        return Match(judged_by='code', nontext=True)
    joined = ''.join(pieces)
    sent = _normalized_reply(joined)
    core, marks = _surface(joined)
    edits = []
    for version in range(len(versions), 0, -1):
        for reply in versions[version - 1]['replies']:
            candidate = _normalized_reply(reply)
            if not candidate:
                continue
            original = _fold(reply)
            if not any(extra) and candidate == sent:
                return Match('verbatim', version, 'code')
            if len(pieces) > 1 and _at_boundaries(original, pieces):
                return Match('verbatim', version, 'code')
            if not core:
                continue
            if len(pieces) > 1:
                original = _remove_split_separators(original, pieces)
            other, previous = _surface(original)
            if other == core:
                changes = _changes(previous, marks)
                if changes:
                    changes = tuple((action, _original_part(part, reply if action == 'remove' else ''.join(messages)))
                                    for action, part in changes)
                    edits.append(Match('restyled', version, 'code', tuple(p for _, p in changes), changes))
    return fewest_edits(edits) if edits else Match()


def _original_part(part, text):
    if part in text:
        return part
    start = _fold(text).find(part)
    if start >= 0:
        return text[start:start+len(part)]
    return part


def _remove_split_separators(original, pieces):
    boundaries = set()
    offset = 0
    for piece in pieces[:-1]:
        offset += len(_surface(piece)[0])
        if piece and piece[-1] not in SEPARATORS:
            boundaries.add(offset)
    kept = []
    pos = 0
    for char in original:
        if char in SEPARATORS and pos in boundaries:
            continue
        kept.append(char)
        if char not in PARTICLES and not _decoration(char):
            pos += 1
    return ''.join(kept)


def model_match(messages, adoption, user_parts):
    if adoption is None:
        return Match()
    if not isinstance(adoption, str) or adoption not in OUTCOMES:
        raise Error('invalid adoption')
    if not messages:
        raise Error('adoption requires sent text')
    if adoption in ('restyled', 'added'):
        if not isinstance(user_parts, list) or not user_parts or any(
                not isinstance(part, str) or not part.strip() or not any(part in m for m in messages)
                for part in user_parts):
            raise Error('user_parts must be nonempty fragments from sent messages')
        return Match(adoption, judged_by='model', parts=tuple(user_parts))
    return Match(adoption, judged_by='model')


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
