"""Private-chat style evidence and the portable VOICE section."""
import re
import unicodedata

from .feedback import _normalized_reply, match_suggestion
from .integrity import Error, STYLE_FIELDS, text

VOICE_HEADER = '[SOCIAL-REPLY VOICE v2.3]'
VOICE_END = '[/SOCIAL-REPLY VOICE]'
VOICE_LIMIT = 200
MIN_CHATS = 2
MIN_MESSAGES = 5
NOTICE_SCOPE = 'notice:SELF'
STYLE_LABELS = {f'风格:{name}': key for key, name in STYLE_FIELDS.items()}
VOICE_STATS = re.compile(
    r'状态[:：]\s*学习(?:开启|关闭)\s*\|\s*提示[:：]\s*(?:已关闭|已显示|未显示)\s*\|\s*'
    r'样本\s*[:：]\s*\d+\s*次聊天\s*/\s*(\d{1,18})\s*条\s*\|\s*生效[:：]\s*[是否]')
VOICE_TARGET = re.compile(r'\[(?:对当前对象微调|對當前對象微調)\s*[:：]\s*(.+?)\s*\]')
VOICE_FIELD = re.compile(r'-\s*([^:：]+?)\s*[:：]\s*(.+)')


class StyleLearningDisabled(Error):
    pass


def message_key(item):
    if 'id' in item:
        return ('id', item['id'])
    words = item['text']
    return ('text', _normalized_reply(words) or unicodedata.normalize('NFKC', words).strip())


def verified_messages(bubbles, messages, limit):
    """Select ordered positions without interpreting quoted lines as speakers."""
    if not isinstance(messages, list):
        raise Error('messages must be an ordered list of the user’s sent messages')
    available = ((i, item['text']) for i, item in enumerate(bubbles) if item['speaker'] == '我')
    verified = []
    for message in messages:
        message = text(message, limit)
        match = next(((index, words) for index, words in available if words == message), None)
        if match is None:
            raise Error('each message must match its own 我：bubble in the saved private chat, in order')
        verified.append(match[0])
    return verified


def _split_verbatim(versions, verified):
    """Find an original suggestion sent across adjacent bubbles."""
    reply_limit = max((len(_normalized_reply(reply)) for version in versions for reply in version['replies']),
                      default=0)
    lengths = [len(_normalized_reply(words)) for _, words in verified]
    matches = {}
    for start, (line, words) in enumerate(verified):
        parts = [words]
        size = lengths[start]
        matched_to = start
        matched_version = None
        for end in range(start + 1, len(verified)):
            next_line, next_words = verified[end]
            size += lengths[end]
            if next_line != line + end - start or size > reply_limit:
                break
            parts.append(next_words)
            version, result = match_suggestion(versions, parts, exact_only=True)
            if result == 'verbatim':
                matched_to, matched_version = end, version
        if matched_version is not None:
            matches.update((index, matched_version) for index, _ in verified[start:matched_to + 1])
    return matches


def classify_samples(versions, verified):
    split_matches = _split_verbatim(versions, verified) if versions and len(verified) > 1 else {}
    outcomes = {}
    for line, words in verified:
        if line in split_matches:
            version, result = split_matches[line], 'verbatim'
        else:
            version, result = match_suggestion(versions, words) if versions else (None, 'unknown')
        kind = result if result in {'verbatim', 'edited'} else 'self'
        outcome = {'line': line + 1, 'kind': kind}
        if kind != 'self':
            outcome['suggestion_version'] = version
        outcomes[line] = outcome
    return outcomes


def sample_stats(samples):
    seen, groups = set(), set()
    for sample in samples:
        for message in sample['messages']:
            key = (sample['person_id'], message_key(message))
            if key not in seen:
                seen.add(key)
                groups.add(sample['event_group'])
    return {'chats': len(groups), 'messages': len(seen)}


def style_ready(stats):
    return stats['chats'] >= MIN_CHATS and stats['messages'] >= MIN_MESSAGES


def describe_switches(settings):
    learning = '开启' if settings['style_learning'] else '关闭'
    if not settings['style_learning_notice']:
        notice = '已关闭'
    else:
        notice = '已显示' if settings['notice_shown'] else '未显示'
    return learning, notice


def render_voice(identifier, style):
    learning, notice = describe_switches(style)
    stats = style['samples']
    active = '是' if style['ready'] else '否'
    status = f"状态: 学习{learning} | 提示: {notice} | 样本: {stats['chats']} 次聊天 / {stats['messages']} 条 | 生效: {active}"
    rows = [(VOICE_HEADER, ''), (status, ''), ('[全局]', '')]
    rows.extend((f'- {name}: ', style['global'][key]) for key, name in STYLE_FIELDS.items()
                if key in style['global'])
    tuning = [(f'- {name}: ', style['style_tuning'][key]) for key, name in STYLE_FIELDS.items()
              if key in style['style_tuning']][:3]
    tuning_header = (f'[对当前对象微调: {identifier}]', '')
    end = (VOICE_END, '')
    while tuning:
        with_tuning = [*rows, tuning_header, *tuning, end]
        # Reserve at least one visible character per description before distributing the text budget.
        minimum = len('\n'.join(prefix + ('…' if value else '') for prefix, value in with_tuning))
        if minimum <= VOICE_LIMIT:
            rows.extend([tuning_header, *tuning])
            break
        tuning.pop()
    rows.append(end)
    remaining = VOICE_LIMIT - len('\n'.join(prefix for prefix, _ in rows))
    fields = sum(bool(value) for _, value in rows)
    lines = []
    for prefix, value in rows:
        if value:
            allowance = remaining // fields
            value = value if len(value) <= allowance else value[:allowance - 1] + '…'
            remaining -= len(value)
            fields -= 1
        lines.append(prefix + value)
    return '\n'.join(lines)


def select_voice(sections, targets):
    candidates = []
    for lines in sections:
        stats = VOICE_STATS.fullmatch(lines[0]) if lines else None
        if stats:
            candidates.append((int(stats[1]), lines))
    if not candidates:
        return {}
    _, best = max(reversed(candidates), key=lambda entry: entry[0])
    kept = [VOICE_HEADER, best[0]]
    discarded = False
    section = None
    fields = {}
    for line in best[1:]:
        tuning = VOICE_TARGET.fullmatch(line)
        if tuning:
            matches = tuning[1].strip() in targets
            discarded |= not matches
            section = f'[对当前对象微调: {tuning[1].strip()}]' if matches else None
        elif line == '[全局]':
            section = line
        elif section and (field := VOICE_FIELD.fullmatch(line)):
            if field[1] in STYLE_FIELDS.values():
                fields.setdefault(section, {})[field[1]] = field[2]
        else:
            section = None
    for heading, values in fields.items():
        kept.append(heading)
        kept.extend(f'- {name}: {value}' for name, value in values.items())
    kept.append(VOICE_END)
    return {'voice': '\n'.join(kept), 'voice_tuning_discarded': discarded}
