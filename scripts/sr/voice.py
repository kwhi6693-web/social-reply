"""Private-chat style evidence and the portable VOICE section."""
from itertools import groupby
import re
import unicodedata

from .feedback import Match, _normalized_reply, best_match, model_match
from .integrity import Error, STYLE_FIELDS, text

VOICE_HEADER = '[SOCIAL-REPLY VOICE v2.3]'
VOICE_END = '[/SOCIAL-REPLY VOICE]'
VOICE_LIMIT = 200
MIN_CHATS = 2
MIN_MESSAGES = 5
NOTICE_SCOPE = 'notice:SELF'
PENDING_NOTICE = 'notice-pending:SELF'
STYLE_LABELS = {f'风格:{name}': key for key, name in STYLE_FIELDS.items()}
VOICE_STATS = re.compile(
    r'状态[:：]\s*学习(?:开启|关闭)\s*\|\s*提示[:：]\s*(?:已关闭|已显示|未显示)\s*\|\s*'
    r'样本\s*[:：]\s*\d+\s*次聊天\s*/\s*(\d{1,18})\s*条\s*\|\s*生效[:：]\s*[是否]')
VOICE_TARGET = re.compile(r'\[(?:对当前对象微调|對當前對象微調)\s*[:：]\s*(.+?)\s*\]')
VOICE_FIELD = re.compile(r'-\s*([^:：]+?)\s*[:：]\s*(.+)')


class StyleLearningDisabled(Error):
    pass


def normalized_words(words):
    # Keep punctuation-only bubbles distinct instead of matching the empty substring.
    return _normalized_reply(words) or unicodedata.normalize('NFKC', words).strip()


def verified_messages(bubbles, messages, limit):
    """Verify the original speaker, position and optional stable bubble ID."""
    if not isinstance(messages, list):
        raise Error('messages must be an ordered list of the user’s sent messages')
    available = ((i, b) for i, b in enumerate(bubbles) if b['speaker'] == '我')
    verified = []
    for message in messages:
        bubble_id = None
        if isinstance(message, dict):
            if set(message) != {'id', 'text'}:
                raise Error('expected a message string or {id, text}')
            bubble_id = text(message['id'], 120)
            message = message['text']
        words = text(message, limit)
        index = next((i for i, b in available if b['text'] == words
                      and (bubble_id is None or b.get('id') == bubble_id)), None)
        if index is None:
            raise Error('each message must match its own 我：bubble in the saved private chat, in order')
        verified.append(index)
    return verified


def classify_messages(bubbles, requested, deliveries, adoption, user_parts):
    """Evaluate the saved group, even when the host requests just one of its bubbles."""
    versions = [delivery for _, _, delivery in deliveries]
    selected = set(requested)
    for speaker, items in groupby(enumerate(bubbles), key=lambda pair: pair[1]['speaker']):
        if speaker != '我':
            continue
        group = [(i, item['text']) for i, item in items]
        if not any(i in selected for i, _ in group):
            continue
        full = best_match(versions, [words for _, words in group])
        selected_text = [words for i, words in group if i in selected]
        for i, words in group:
            if i not in selected:
                continue
            single = full if len(group) == 1 else best_match(versions, words)
            if single.nontext and not full.nontext:
                single = Match()
            if single.rank == full.rank == 2 and single.changes != full.changes:
                raise Error('bubble and group imply different edits; attribution pending')
            match = single if single.rank > full.rank else full
            if not match.judged_by:
                match = model_match(selected_text, adoption, user_parts)
            fields = match.fields()
            if match is full and len(group) > 1 and match.changes:
                # Retain additions on their actual line. A deletion has no sent text.
                changes = []
                for edit in fields['edits']:
                    line = next((j for j, value in group if edit['action'] == 'add'
                                 and edit['text'] in value), group[0][0])
                    if line == i:
                        changes.append(edit)
                fields.update(edits=changes, user_parts=[edit['text'] for edit in changes],
                              learnable=bool(changes))
            elif match.judged_by == 'model' and match.parts:
                fragments = [part for part in match.parts if part in words]
                fields.update(user_parts=fragments, learnable=bool(fragments))
            if match.adoption == 'own' and not _normalized_reply(words):
                fields['user_parts'] = [words]
            kind = 'self' if match.adoption == 'own' else match.result
            outcome = dict(line=i + 1, kind=kind, **fields)
            if match.version:
                source_id, number, _ = deliveries[match.version - 1]
                outcome.update(suggestion_source_id=source_id, suggestion_version=number)
            yield i, outcome


def sample_stats(samples):
    seen, groups = set(), set()
    for sample in samples:
        for message in sample['messages']:
            # Older samples can contain standalone punctuation.
            words = _normalized_reply(message.get('text', ''))
            if not words:
                continue
            key = (sample['person_id'], words)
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
