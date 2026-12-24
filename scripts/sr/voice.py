"""Private-chat style evidence and the portable VOICE section."""
from itertools import groupby
import re
import unicodedata

from .feedback import EMOJI, KEYCAP, Match, _normalized_reply, best_match, bubble_value, resolve_restyles, model_match, sticker
from .integrity import Error, STYLE_FIELDS, text

VOICE_HEADER = '[SOCIAL-REPLY VOICE v2.3]'
VOICE_END = '[/SOCIAL-REPLY VOICE]'
VOICE_LIMIT = 280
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

CHINESE = re.compile(r'[\u4e00-\u9fff]')
# WeChat-style stickers arrive as bracketed words such as [笑哭].
STICKER_WORD = re.compile(r'\[[\u4e00-\u9fff]{1,4}\]')
EMOJI_RUN = re.compile(rf'{EMOJI.pattern}+')
# Lengths grow under NFKC, so only bound them where float arithmetic stays exact.
METRIC_LIMITS = {'p75_chars': 2 ** 53, 'end_period_rate': 1, 'space_break_rate': 1,
                 'particle_rate': 1, 'emoji_rate': 1}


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
        if isinstance(message, dict) and 'type' not in message:
            if set(message) != {'id', 'text'}:
                raise Error('expected a message string, {id, text} or sticker')
            bubble_id = text(message['id'], 120)
            message = message['text']
        value = message if sticker(message) else text(message, limit)
        index = next((i for i, b in available if bubble_value(b) == value
                      and (bubble_id is None or b.get('id') == bubble_id)), None)
        if index is None:
            raise Error('each message must match its own 我：bubble in the saved private chat, in order')
        verified.append(index)
    return verified


def user_runs(bubbles):
    for speaker, items in groupby(enumerate(bubbles), key=lambda pair: pair[1]['speaker']):
        if speaker == '我':
            yield tuple(i for i, _ in items)


def verified_groups(bubbles, groups, version_count):
    """Map one-based line numbers to complete, disjoint runs in this saved chat."""
    if groups is None:
        return {}
    if not isinstance(groups, list):
        raise Error('groups must be a list')
    runs = set(user_runs(bubbles))
    result = {}
    for group in groups:
        if not isinstance(group, dict) or set(group) - {'bubbles', 'adoption', 'user_parts', 'version'}:
            raise Error('invalid adoption group')
        lines = group.get('bubbles')
        if not isinstance(lines, list) or not lines or any(type(n) is not int for n in lines):
            raise Error('bubbles must list one-based lines')
        run = tuple(n - 1 for n in lines)
        if run not in runs or run in result:
            raise Error('each judgement needs a distinct full run of consecutive user bubbles')
        version = group.get('version')
        if version is not None and (type(version) is not int or not 1 <= version <= version_count):
            raise Error('version must refer to the preceding round')
        words = [bubbles[i]['text'] for i in run if 'text' in bubbles[i]]
        model = model_match(words, group.get('adoption'), group.get('user_parts'))
        result[run] = model, version
    return result


def classify_messages(bubbles, requested, deliveries, groups):
    """Score a whole run and each individual message before selecting evidence."""
    versions = [delivery for _, _, delivery in deliveries]
    selected = set(requested)
    for run in user_runs(bubbles):
        if selected.isdisjoint(run):
            continue
        text_lines = [i for i in run if 'text' in bubbles[i]]
        positions = {line: index for index, line in enumerate(text_lines)}
        words = [bubbles[i]['text'] for i in text_lines]
        full = best_match(versions, words)
        model, version = groups.get(run, (Match(), None))
        for i in run:
            if i not in selected:
                continue
            if 'type' in bubbles[i]:
                yield i, dict(line=i + 1, kind='unused', **Match(nontext=True, judged_by='code').fields())
                continue
            value = bubbles[i]['text']
            single = full if len(words) == 1 else best_match(versions, value)
            if single.nontext and not full.nontext:
                single = Match()
            match = max((full, single), key=lambda item: item.rank)
            if single.adoption == full.adoption == 'restyled' and single is not full:
                match = resolve_restyles([full, single])
            if not match.judged_by:
                match = model
            fields = match.fields(bubble=positions[i] if match is full else None)
            if match is model and match.parts:
                fragments = [part for part in match.parts if part in value]
                fields.update(user_parts=fragments, learnable=bool(fragments))
            if match.adoption == 'own' and not _normalized_reply(value):
                fields['user_parts'] = [value]
            kind = 'self' if match.adoption == 'own' else match.result
            outcome = dict(line=i + 1, kind=kind, **fields)
            if match.version:
                source_id, number, _ = deliveries[match.version - 1]
                outcome.update(suggestion_source_id=source_id, suggestion_version=number)
            elif match is model and version:
                outcome['suggestion_version'] = version
            yield i, outcome


def sample_count_keys(samples):
    seen, groups = set(), set()
    for sample in samples:
        for index, message in enumerate(sample['messages']):
            # Older samples can contain standalone punctuation.
            words = _normalized_reply(message.get('text', ''))
            if not words:
                continue
            owner = sample.get('person_id')
            key = (owner, words) if owner else (sample['event_group'], index)
            if key not in seen:
                seen.add(key)
                if message.get('count_chat', True):
                    groups.add((owner, message.get('chat_id', sample['event_group'])))
    return seen, groups


def sample_stats(samples):
    seen, groups = sample_count_keys(samples)
    return {'chats': len(groups), 'messages': len(seen)}


def style_ready(stats):
    return stats['chats'] >= MIN_CHATS and stats['messages'] >= MIN_MESSAGES


def _style_traits(message):
    """Surface habits of one message; only Chinese messages are comparable."""
    value = unicodedata.normalize('NFKC', message).strip()
    bare = STICKER_WORD.sub('', KEYCAP.sub('', value))
    emoji = len(STICKER_WORD.findall(value)) + len(KEYCAP.findall(value)) + len(EMOJI_RUN.findall(bare))
    words = EMOJI.sub('', bare).strip()
    return {'chars': len(re.sub(r'\s', '', words)), 'emoji': emoji,
            'end_period': bool(re.search(r'(?:(?<!。)。|[\u4e00-\u9fff]\.)$', words)),
            'space_break': bool(re.search(r'[\u4e00-\u9fff]\s+[\u4e00-\u9fff]', words)),
            'comma': bool(re.search(r'[\u4e00-\u9fff],\s*[\u4e00-\u9fff]', words)),
            'particle': bool(re.search(r'[呀呢哦啦~～]', words))}


def style_metrics(samples):
    """Measure whole messages the user wrote; return None below the learning threshold."""
    messages = {}
    for sample in samples:
        for message in sample['messages']:
            value = message.get('text', '')
            if CHINESE.search(value):
                messages.setdefault((sample.get('person_id'), normalized_words(value)), value)
    if len(messages) < MIN_MESSAGES:
        return None
    traits = [_style_traits(value) for value in messages.values()]
    lengths = sorted(item['chars'] for item in traits)

    def rate(key):
        return round(sum(bool(item[key]) for item in traits) / len(traits), 2)

    return {'messages': len(traits), 'median_chars': lengths[(len(lengths) - 1) // 2],
            'p75_chars': lengths[(3 * len(lengths) + 3) // 4 - 1],
            'end_period_rate': rate('end_period'), 'space_break_rate': rate('space_break'),
            'particle_rate': rate('particle'), 'emoji_rate': rate('emoji')}


def style_warnings(reply, metrics):
    """Point out clear departures from the user's habits. Advisory only, never a violation."""
    if metrics is None:
        return []
    # The range check also rejects NaN, infinity and integers too large to convert to float.
    if not isinstance(metrics, dict) or any(
            type(metrics.get(key)) not in (int, float) or not 0 <= metrics[key] <= limit
            for key, limit in METRIC_LIMITS.items()):
        raise Error('style_metrics must be the metrics object returned by context')
    if not isinstance(reply, str) or not CHINESE.search(reply):
        return []
    found, warnings = _style_traits(reply), []
    if found['chars'] > metrics['p75_chars'] * 1.8 and found['chars'] - metrics['p75_chars'] >= 8:
        warnings.append('much longer than the user usually writes')
    if found['end_period'] and metrics['end_period_rate'] <= 0.1:
        warnings.append('the user rarely ends with a full stop')
    if found['comma'] and not found['space_break'] and metrics['space_break_rate'] >= 0.5:
        warnings.append('the user usually separates clauses with spaces')
    if found['particle'] and metrics['particle_rate'] <= 0.1:
        warnings.append('the user rarely uses these particles')
    if found['emoji'] and (metrics['emoji_rate'] == 0 or (found['emoji'] > 1 and metrics['emoji_rate'] < 0.5)):
        warnings.append('more emoji than the user usually sends')
    return warnings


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
    rows = [(VOICE_HEADER, ''), (status, '')]
    if style.get('global_persona'):
        rows.append(('- 全局形象: ' + style['global_persona'], ''))
    if style.get('person_persona'):
        rows.append((f'- 单人形象 [{identifier}]: ' + style['person_persona'], ''))
    rows.append(('[全局]', ''))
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
    personas = {}
    for line in best[1:]:
        tuning = VOICE_TARGET.fullmatch(line)
        global_persona = re.fullmatch(r'- 全局形象: (.{1,40})', line)
        person_persona = re.fullmatch(r'- 单人形象 \[([^\]]+)\]: (.{1,40})', line)
        if global_persona:
            personas['global'] = line
        elif person_persona:
            if person_persona[1] in targets:
                personas['person'] = line
            else:
                discarded = True
        elif tuning:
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
    kept.extend(personas.values())
    for heading, values in fields.items():
        kept.append(heading)
        kept.extend(f'- {name}: {value}' for name, value in values.items())
    kept.append(VOICE_END)
    return {'voice': '\n'.join(kept), 'voice_tuning_discarded': discarded}
