"""Validation and comparison for private-chat suggestion feedback."""
import re
import unicodedata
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


def _normalized_reply(reply):
    if not isinstance(reply, str):
        return ''
    value = unicodedata.normalize('NFKC', reply).casefold().strip()
    while value and unicodedata.category(value[-1]).startswith('P'):
        value = value[:-1].rstrip()
    return _join_reply_parts(value.split())


def _skip_separators(reply, offset):
    while offset < len(reply):
        char = reply[offset]
        if not (char.isspace() or unicodedata.category(char).startswith('P')):
            break
        offset += 1
    return offset


def _is_non_cjk_alnum(char):
    return char.isalnum() and not _is_cjk(char)


def _matches_message_boundaries(reply, parts):
    if not reply.startswith(parts[0]):
        return False
    offset = len(parts[0])
    for part in parts[1:]:
        next_content = _skip_separators(reply, offset)
        # Leading punctuation in the next message still has to match.
        start = next_content - _skip_separators(part, 0)
        if start < offset or not reply.startswith(part, start):
            return False
        if next_content == offset and _is_non_cjk_alnum(reply[offset - 1]) and _is_non_cjk_alnum(part[0]):
            return False
        offset = start + len(part)
    return offset == len(reply)


def match_suggestion(versions, sent_reply, *, exact_only=False):
    """Return the closest 1-based delivery and result, or (None, 'unknown')."""
    messages = sent_reply if isinstance(sent_reply, list) else [sent_reply]
    if not messages or any(not isinstance(part, str) or not part.strip() for part in messages):
        return None, 'unknown'
    parts = [part for message in messages if (part := _normalized_reply(message))]
    if not parts:
        return None, 'unknown'
    sent = _join_reply_parts(parts)
    candidates = [(_normalized_reply(reply), version)
                  for version, delivery in enumerate(versions, 1) for reply in delivery['replies']]
    for candidate, version in reversed(candidates):
        if candidate == sent:
            return version, 'verbatim'
    if len(parts) > 1:
        for candidate, version in reversed(candidates):
            if _matches_message_boundaries(candidate, parts):
                return version, 'verbatim'
    if exact_only:
        return None, 'unknown'

    scores = ((SequenceMatcher(None, candidate, sent, autojunk=False).ratio(), version)
              for candidate, version in candidates if candidate)
    score, version = max(scores, default=(0.0, None))
    if version is None:
        return None, 'unknown'
    return version, 'edited' if score >= EDITED_THRESHOLD else 'unused'


def classify_reply(replies, sent_reply):
    """Compare one delivery containing one or more candidate replies."""
    return match_suggestion([{'replies': replies}], sent_reply)[1]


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


def feedback_positions(bubbles, sent_reply, sent_lines):
    """Only a unique, contiguous sequence can establish message identity."""
    parts = sent_reply if isinstance(sent_reply, list) else [sent_reply]
    if not parts or not all(isinstance(p, str) and p.strip() for p in parts):
        if sent_lines is not None:
            raise Error('sent_lines requires sent_reply')
        return []
    matches = []
    for start in range(len(bubbles) - len(parts) + 1):
        lines = list(range(start+1, start+1+len(parts)))
        if sent_lines is not None and sent_lines != lines:
            continue
        if all(bubbles[i-1]['speaker'] == '我' and bubbles[i-1]['text'] == part
               for i, part in zip(lines, parts)):
            matches.append(lines)
    if sent_lines is not None and (not matches or any(type(i) is not int for i in sent_lines)):
        raise Error('sent_lines must locate consecutive matching user bubbles')
    return matches
