"""Private-chat style evidence and the portable VOICE section."""
import hmac
import re
import unicodedata

from .feedback import _normalized_reply, match_suggestion
from .integrity import Error, STYLE_FIELDS, canonical, text, voice_key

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


def normalized_words(words):
    # Keep punctuation-only bubbles distinct instead of matching the empty substring.
    return _normalized_reply(words) or unicodedata.normalize('NFKC', words).strip()


def scoped_mac(db, owner, purpose='voice'):
    """Bind every digest to its library, person and purpose."""
    prefix = canonical([purpose, owner]).encode('utf-8') + b'\x00'
    base = hmac.new(voice_key(db, create=True), prefix, 'sha256')

    def digest(words):
        mac = base.copy()
        mac.update(words.encode('utf-8'))
        return mac.hexdigest()

    return digest


def _windows(words, width, mac):
    return (mac(words[i:i + width]) for i in range(len(words) - width + 1))


def fingerprint(words, mac):
    """Unordered MACs only. Keep storage linear even for long replies."""
    parts = ''.join(' ' if unicodedata.category(c).startswith('P') else c for c in words).split()
    hashes = {mac(part) for part in parts}
    for width in (1, 2, 3):
        hashes.update(_windows(words, width, mac))
    return sorted(hashes)


class StyleFilter:
    """Index one person's deliveries for the duration of one style-update."""

    def __init__(self, deliveries, mac):
        self.mac = mac
        self.versions = []
        self.refs = []
        self.live = {}
        for source_id, versions in deliveries:
            for number, version in enumerate(versions, 1):
                self.versions.append(version)
                self.refs.append((source_id, number))
                for reply in version['replies']:
                    self.live[normalized_words(reply)] = (source_id, number)
        self.archived = {}

    def excluded(self, words):
        if words in self.live:
            return self.live[words]
        for reply, ref in self.live.items():
            if words in reply:
                return ref
        if self.archived:
            digest = self.mac(words)
            if digest in self.archived:
                return (None, None)
            # With the sentence deleted, require all windows in the SAME reply.
            # Reordered or repeated windows can conservatively exclude extra text.
            candidates = list(self.archived.values())
            if any(digest in hashes for hashes in candidates):
                return (None, None)
            if len(words) > 3:
                for window in _windows(words, 3, self.mac):
                    candidates = [hashes for hashes in candidates if window in hashes]
                    if not candidates:
                        return None
                return (None, None)
        return None

    def classify(self, line, words):
        ref = self.excluded(normalized_words(words))
        result = {'line': line + 1, 'kind': 'verbatim' if ref else 'self'}
        if not ref and self.versions:
            version, kind = match_suggestion(self.versions, words)
            if kind == 'edited':
                result['kind'] = kind
                ref = self.refs[version - 1]
        if ref and ref[0]:
            result.update(suggestion_source_id=ref[0], suggestion_version=ref[1])
        return result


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


def sample_stats(samples):
    seen, groups = set(), set()
    for sample in samples:
        for message in sample['messages']:
            key = (sample['person_id'], normalized_words(message['text']))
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
