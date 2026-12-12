"""Private-chat style evidence and the portable VOICE section."""
import re
from collections import Counter, defaultdict

from .feedback import _normalized_reply, match_suggestion
from .integrity import Error, STYLE_FIELDS, text

VOICE_HEADER = '[SOCIAL-REPLY VOICE v2.3]'
VOICE_END = '[/SOCIAL-REPLY VOICE]'
VOICE_LIMIT = 200
MIN_CHATS = 2
MIN_MESSAGES = 5
NOTICE_SCOPE = 'notice:SELF'
STYLE_LABELS = {f'风格:{name}': key for key, name in STYLE_FIELDS.items()}
VOICE_STATS = re.compile(r'样本\s*[:：]\s*\d+\s*次聊天\s*/\s*(\d+)\s*条')
VOICE_TARGET = re.compile(r'\[对当前对象微调\s*[:：]\s*(.+?)\s*\]')


class StyleLearningDisabled(Error):
    pass


def verified_messages(transcript, messages, limit):
    """Match each supplied message to a different, ordered 我 line."""
    if not isinstance(messages, list):
        raise Error('messages must be an ordered list of the user’s sent messages')
    own_lines = []
    for index, line in enumerate(line for line in transcript.splitlines() if line.strip()):
        speaker, separator, words = line.strip().replace('：', ':', 1).partition(':')
        if separator and speaker.strip() == '我' and words.strip():
            own_lines.append((index, words.strip()))
    available = iter(own_lines)
    verified = []
    for message in messages:
        message = text(message, limit)
        match = next(((index, words) for index, words in available if words == message), None)
        if match is None:
            raise Error('each message must match its own 我：line in the saved private chat, in order')
        verified.append(match)
    return verified


def _split_verbatim(versions, verified):
    """Find an original suggestion sent across adjacent bubbles."""
    reply_limit = max((len(_normalized_reply(reply)) for version in versions for reply in version['replies']),
                      default=0)
    lengths = [len(_normalized_reply(words)) for _, words in verified]
    matches = {}
    for start, (line, words) in enumerate(verified):
        if line in matches:
            continue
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
    accepted = []
    outcomes = []
    for line, words in verified:
        if line in split_matches:
            version, result = split_matches[line], 'verbatim'
        else:
            version, result = match_suggestion(versions, words) if versions else (None, 'unknown')
        kind = result if result in {'verbatim', 'edited'} else 'self'
        outcome = {'line': line + 1, 'kind': kind}
        if kind != 'self':
            outcome['suggestion_version'] = version
        outcomes.append(outcome)
        if kind != 'verbatim':
            accepted.append({'line': line, 'text': words, 'kind': kind})
    return accepted, outcomes


def sample_stats(samples):
    """Count repeated lines within one transcript, without inflating overlapping snapshots."""
    groups = set()
    messages_by_chat = defaultdict(Counter)
    for sample in samples:
        group = sample['event_group']
        groups.add(group)
        occurrence = Counter(message['text'] for message in sample['messages'])
        messages_by_chat[sample['person_id'], group] |= occurrence
    count = sum(sum(messages.values()) for messages in messages_by_chat.values())
    return {'chats': len(groups), 'messages': count}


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
        stats = VOICE_STATS.search(lines[0]) if lines and lines[0].startswith(('状态:', '状态：')) else None
        if stats:
            candidates.append((int(stats[1]), lines))
    if not candidates:
        return {}
    _, best = max(reversed(candidates), key=lambda entry: entry[0])
    kept = [VOICE_HEADER]
    discarded = skip = False
    for line in best:
        tuning = VOICE_TARGET.fullmatch(line)
        if tuning:
            skip = tuning[1].strip() not in targets
            discarded |= skip
        elif line == '[全局]':
            skip = False
        if not skip:
            kept.append(line)
    kept.append(VOICE_END)
    return {'voice': '\n'.join(kept), 'voice_tuning_discarded': discarded}
