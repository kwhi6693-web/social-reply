"""Validation and comparison for private-chat suggestion feedback."""
import re
import unicodedata
from difflib import SequenceMatcher

from .integrity import Error, text
from .knowledge import TOPICS

VERBATIM_THRESHOLD = 0.85
EDITED_THRESHOLD = 0.35
RESULTS = {'verbatim', 'edited', 'unused', 'unknown'}
USED_RESULTS = {'verbatim': '原样', 'edited': '改写'}
CARD_ID = re.compile(r'V(?:0[1-9]|[1-3][0-9])')
REACTION_CLAIM = re.compile(r'\[反应\] \[(V\d{2})\|(?:原样|改写)\] (.+)')
SUGGESTION_FIELDS = {'replies', 'cards', 'topic', 'round', 'event_group'}


def _normalized_reply(reply):
    if not isinstance(reply, str):
        return ''
    value = ''.join(unicodedata.normalize('NFKC', reply).casefold().split())
    while value and unicodedata.category(value[-1]).startswith('P'):
        value = value[:-1]
    return value


def classify_reply(replies, sent_reply):
    """Compare attributable text only. Pass None if the turn cannot be aligned."""
    sent = _normalized_reply(sent_reply)
    candidates = [normalized for reply in replies if (normalized := _normalized_reply(reply))]
    if not sent or not candidates:
        return 'unknown'
    score = max(SequenceMatcher(None, candidate, sent, autojunk=False).ratio()
                for candidate in candidates)
    if score >= VERBATIM_THRESHOLD:
        return 'verbatim'
    return 'edited' if score >= EDITED_THRESHOLD else 'unused'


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
