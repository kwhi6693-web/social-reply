"""Validation and comparison for private-chat suggestion feedback."""
from bisect import bisect_right
from collections import Counter
from itertools import accumulate
import re
import unicodedata

from .integrity import Error, text
from .knowledge import TOPICS, bundled_card_ids

MAX_SUGGESTION_VERSIONS = 10
SUGGESTION_CARD_LINE_LIMIT = 120
RESULTS = {'verbatim', 'edited', 'unused', 'unknown'}
USED_RESULTS = {'verbatim', 'edited'}
REACTION_CATEGORIES = ('接住展开', '平淡回应', '冷淡单字', '回避转移', '主动推进', '拒绝收住')
CARD_ID = re.compile(r'V(?:0[1-9]|[1-9][0-9])')
REACTION_PREFIX = re.compile(r'\[反应\]\s*\[V[0-9]{2}\]')
REACTION_CLAIM = re.compile(rf'\[反应\] \[({CARD_ID.pattern})\] ({"|".join(REACTION_CATEGORIES)})：.+')
SUGGESTION_FIELDS = {'replies', 'cards', 'topic', 'round', 'event_group', 'chat_source_id'}
PARTICLES = frozenset('呀啊啦吧呢哦嘛哈')
SEPARATORS = ',。!?、 '
TAIL_ONLY_MARKS = '～…'
TAIL_ONLY_RUNS = re.compile(r'[~〜]|(?:\.{3,}|。{3,})+')
WITHOUT_TAIL_ONLY_MARKS = str.maketrans('', '', TAIL_ONLY_MARKS)
OUTCOMES = {'verbatim': 'verbatim', 'restyled': 'edited', 'added': 'edited',
            'partial': 'edited', 'own': 'unused'}
KEYCAP = re.compile(r'[#*0-9]\ufe0f?\u20e3')
EMOJI = re.compile(r'[\U0001f000-\U0001faff\u2600-\u27bf'
                   r'\ufe0e\ufe0f\u200d\u20e3\U000e0020-\U000e007f©®™❤]')


# Compile only on split replies. Match keycaps before counting digits as text.
EDGE_PATTERN = f'(?:{KEYCAP.pattern}|{EMOJI.pattern}|[{re.escape(SEPARATORS)}])+'


def _fold(value):
    value = unicodedata.normalize('NFKC', value).casefold()
    return TAIL_ONLY_RUNS.sub(lambda match: '～' if match[0] in ('~', '〜') else '…', value)


def _decoration(char):
    return (char in TAIL_ONLY_MARKS or char.isspace()
            or unicodedata.category(char).startswith('P') or bool(EMOJI.fullmatch(char)))


def _normalized_reply(reply, *, folded=False):
    value = reply if folded else _fold(reply)
    left, right = 0, len(value)
    while left < right:
        if keycap := KEYCAP.match(value, left):
            left = keycap.end()
        elif _decoration(value[left]):
            left += 1
        else:
            break
    return _without_suffix(value[left:])


def _without_suffix(value):
    right = len(value)
    while right and _decoration(value[right - 1]):
        if value[right-1] == '\u20e3':
            start = right - (3 if value[right-2:right-1] == '\ufe0f' else 2)
            if start >= 0 and KEYCAP.fullmatch(value, start, right):
                right = start
                continue
        right -= 1
    return value[:right]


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


def _changes(before, after, reply, messages, ends):
    """Map each addition back to the bubble containing its folded text offset."""
    prior_marks = 0
    for offset in sorted(before.keys() | after.keys()):
        old, new = before.get(offset, []), after.get(offset, [])
        start = 0
        while start < min(len(old), len(new)) and old[start] == new[start]:
            start += 1
        position = offset + prior_marks + start
        prior_marks += len(new)
        old, new = old[start:], new[start:]
        while old and new and old[-1] == new[-1]:
            old.pop()
            new.pop()
        if old:
            yield 'remove', _original_part(''.join(old), reply), 0
        # Consecutive marks can span several bubbles, including identical ones.
        used = 0
        while used < len(new):
            bubble = bisect_right(ends, position)
            size = min(ends[bubble] - position, len(new) - used)
            part = ''.join(new[used:used + size])
            yield 'add', _original_part(part, messages[bubble]), bubble
            position += size
            used += size


def _at_boundaries(value, cuts, *, restyled=False):
    """Drop only decorations at actual cuts, counting text rather than repeated substrings."""
    if not cuts:
        return value
    kept = []
    start = offset = 0
    for edge in re.finditer(EDGE_PATTERN, value):
        span = value[start:edge.start()]
        kept.append(span)
        offset += len(_surface(span)[0]) if restyled else len(span)
        if offset not in cuts:
            kept.append(edge.group())
        start = edge.end()
    return ''.join(kept) + value[start:]


def _trailing_edits(original, pieces, messages, last):
    """Spend each original suffix character once, including any sent with the text."""
    remaining = Counter(original[len(_without_suffix(original)):])
    for index in range(last, len(pieces)):
        piece = pieces[index]
        start = len(_without_suffix(piece)) if index == last else 0
        added = []
        for pos, char in enumerate(piece[start:], start):
            if remaining[char]:
                remaining[char] -= 1
            elif char in TAIL_ONLY_MARKS:
                added.append(char)
            elif index > last:
                added.append(messages[index][pos] if len(piece) == len(messages[index])
                             else _original_part(char, messages[index]))
        if added:
            yield 'add', ''.join(added), index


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
        return {k: v for k, v in bubble.items() if k in {'type', 'caption', 'id'}}
    return bubble['text']


class Match:
    def __init__(self, adoption=None, version=None, judged_by=None, parts=(), changes=(), nontext=False, reply_index=None):
        self.adoption = adoption
        self.version = version
        self.judged_by = judged_by
        self.parts = parts
        self.changes = changes
        self.nontext = nontext
        self.reply_index = reply_index

    @property
    def result(self):
        return 'unused' if self.nontext else OUTCOMES.get(self.adoption, 'unknown')

    @property
    def rank(self):
        return {'verbatim': 4, 'partial': 3, 'restyled': 2, 'added': 2, 'own': 1, None: 0}[self.adoption]

    def fields(self, bubble=None):
        parts = list(self.parts)
        edits = [dict(action=action, text=part) for action, part, index in self.changes
                 if bubble is None or index == bubble]
        if self.changes:
            parts = [edit['text'] for edit in edits]
        data = dict(adoption=self.adoption, judged_by=self.judged_by,
                    learnable=self.adoption == 'own' or bool(parts), user_parts=parts)
        if self.changes:
            data['edits'] = edits
        return data


def resolve_restyles(matches):
    """Prefer the newest version, keeping delivery order for alternatives."""
    latest = max(matches, key=lambda match: match.version)
    # A bubble index is local to a single-message or whole-run comparison.
    def fragments(match):
        return [(action, part) for action, part, _ in match.changes]

    if any(fragments(match) != fragments(latest) for match in matches):
        # Adoption is known but no single edit can be attributed to the user.
        return Match('restyled', latest.version, 'code', reply_index=latest.reply_index)
    return latest


def best_match(versions, sent_reply):
    messages = sent_reply if isinstance(sent_reply, list) else [sent_reply]
    messages = [m for m in messages if not sticker(m)]
    if not messages:
        return Match(judged_by='code', nontext=True) if sent_reply else Match()
    if any(not isinstance(m, str) or not m.strip() for m in messages):
        return Match()
    pieces = [_fold(m) for m in messages]
    last = len(pieces) - 1
    while last >= 0 and not _normalized_reply(pieces[last], folded=True):
        last -= 1
    if last < 0:
        return Match(judged_by='code', nontext=True)
    trailing = last < len(pieces) - 1
    last_suffix = pieces[last][len(_without_suffix(pieces[last])):]
    tail_only = any(char in TAIL_ONLY_MARKS for char in last_suffix)
    body = [piece.translate(WITHOUT_TAIL_ONLY_MARKS) for piece in pieces[:last + 1]]
    if trailing:
        body[-1] = _without_suffix(body[-1])
    # The same cut coordinates apply to every alternative. Keep empty entries
    # so a change still points at its original bubble after stripping edges.
    widths = [len(re.sub(EDGE_PATTERN, '', part)) for part in body] if len(body) > 1 else []
    cuts = set(accumulate(widths[:-1]))
    cleaned = [_at_boundaries(part, {0, width}) for part, width in zip(body, widths)] if cuts else body
    edit_cuts = set(accumulate(len(_surface(part)[0]) for part in cleaned[:-1]))
    ends = list(accumulate(map(len, cleaned)))
    joined = ''.join(cleaned)
    sent = _normalized_reply(joined)
    literal = re.sub(EDGE_PATTERN, '', joined) if cuts else joined
    core, marks = _surface(joined)
    edits = []
    for version in range(len(versions), 0, -1):
        for reply_index, reply in enumerate(versions[version - 1]['replies']):
            original = _fold(reply)
            base = _without_suffix(original) if trailing else original
            base = base.translate(WITHOUT_TAIL_ONLY_MARKS)
            candidate = _at_boundaries(base, cuts)
            normalized = _normalized_reply(candidate, folded=True)
            if not normalized:
                continue
            tail = tuple(_trailing_edits(original, pieces, messages, last)) if trailing or tail_only else ()
            if normalized == sent:
                if not tail:
                    return Match('verbatim', version, 'code', reply_index=reply_index)
                changes = tail
            else:
                if not core:
                    continue
                # Only fall back to content offsets if particles themselves changed.
                if cuts and re.sub(EDGE_PATTERN, '', base) != literal:
                    candidate = _at_boundaries(base, edit_cuts, restyled=True)
                other, previous = _surface(candidate)
                if other != core:
                    continue
                changes = tuple(_changes(previous, marks, reply, messages, ends)) + tail
            if changes:
                edits.append(Match('restyled', version, 'code', changes=changes, reply_index=reply_index))
    return resolve_restyles(edits) if edits else Match()


def _original_part(part, text):
    if part in text:
        return part
    start = _fold(text).find(part)
    if start >= 0:
        return text[start:start+len(part)]
    return part


def model_match(messages, adoption, user_parts):
    needs_parts = adoption in ('restyled', 'added')
    if needs_parts or user_parts is not None:
        if not isinstance(user_parts, list) or (needs_parts and not user_parts) or any(
                not isinstance(part, str) or not part.strip() or not any(part in m for m in messages)
                for part in user_parts):
            raise Error('user_parts must be nonempty fragments from sent messages')
    if adoption is None:
        return Match()
    if not isinstance(adoption, str) or adoption not in OUTCOMES:
        raise Error('invalid adoption')
    return Match(adoption, judged_by='model', parts=tuple(user_parts) if needs_parts else ())


def card_ids(cards):
    if (not isinstance(cards, list) or len(cards) > 99 or
            any(not isinstance(card, str) or not CARD_ID.fullmatch(card) for card in cards)):
        raise Error('cards must be a list of knowledge card IDs such as V01')
    return list(dict.fromkeys(cards))


def bundled_cards(cards):
    """New suggestions may only cite cards in this package; saved records keep retired IDs."""
    cards = card_ids(cards)
    if not bundled_card_ids().issuperset(cards):
        raise Error('unknown knowledge card; use IDs listed in references/kb-index.md')
    return cards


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
    return {'replies': replies, 'cards': bundled_cards(cards), 'topic': topic,
            'round': round, 'event_group': text(event_group, 120)}


def reaction_text(value):
    return text(' '.join(unicodedata.normalize('NFKC', text(value, 900)).split()), 900)
