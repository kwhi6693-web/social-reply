"""Private-chat style evidence and the portable VOICE section."""
import json
from datetime import date, timedelta
import hmac
import re
import unicodedata

from .feedback import _normalized_reply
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


def import_bubbles(content, format):
    """Preview speaker-labelled input. Do not guess identities or write to storage."""
    if format == 'json':
        data = json.loads(content)
        rows = data.get('bubbles') if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise Error('expected a JSON bubble list')
        return rows
    if format != 'txt':
        raise Error('expected txt or json')
    rows = []
    for line in content.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'\s*(我|对方)\s*[:：]\s*(.+)', line)
        if match:
            rows.append(dict(speaker=match[1], text=match[2]))
        elif re.fullmatch(r'[\d年月日昨今前星期周天一二三四五六 :：./-]+', line.strip()):
            rows.append(dict(time=line.strip()))
        else:
            raise Error('confirm speaker and time labels before importing')
    return rows


def iso_day(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise Error('expected an ISO calendar date') from None


def day_boundary(labels, submitted, timeline=None):
    """Last date transition in transcript order. Clock-only labels denote today."""
    today = date.fromisoformat(submitted)
    last = clock = start = None
    for line, label in labels:
        value = label.strip().replace('：', ':')
        stamp = re.search(r'(\d{1,2}):(\d\d)(?::(\d\d))?$', value)
        current = None
        if stamp:
            hour, minute, second = (int(x or 0) for x in stamp.groups())
            if hour > 23 or minute > 59 or second > 59:
                return None, None
            current = hour * 3600 + minute * 60 + second
            value = value[:stamp.start()].strip()
        days = {'今天': 0, '昨天': 1, '前天': 2}
        weekday = re.fullmatch(r'(?:星期|周)([一二三四五六日天])', value)
        try:
            if value in days:
                day = today - timedelta(days=days[value])
            elif weekday:
                delta = (today.weekday() - '一二三四五六日'.index(weekday[1].replace('天', '日'))) % 7
                if not delta:
                    return None, None
                day = today - timedelta(days=delta)
            elif not value and stamp:
                day = today
            else:
                day = date.fromisoformat(value.replace('年','-').replace('月','-').rstrip('日').replace('/', '-'))
        except (ValueError, OverflowError):
            return None, None
        if day > today or (last and day < last):
            return None, None
        if last and day != last:
            start = line
        elif current is not None and clock is not None and current < clock:
            if value:
                return None, None
            start = line
        if timeline is not None:
            timeline[line] = day.isoformat()
        last, clock = day, current
    return start, (last or today).isoformat()


def pair_hits(bubbles, gaps, pairs, singles, mac, items, whole, dated=None):
    """Keep the earliest delivery per digest. Later suggestions cannot censor prior originals."""
    hit = set()
    previous = None
    run = []
    max_length = max(whole, default=0)
    budget = 500000
    for i, bubble in enumerate(bubbles):
        if i-1 in gaps or bubble['speaker'] != '我':
            previous = None
            run.clear()
        if bubble['speaker'] != '我':
            continue
        body = projection(bubble['text'])[0]
        cutoff = items[i]['cutoff']
        local_pairs, local_singles = dated.get(items[i].get('day'), ({}, {})) if dated else ({}, {})
        if len(body) == 1 and min(singles.get(mac(body), cutoff+1),
                                  local_singles.get(mac(body), cutoff+1)) <= cutoff:
            hit.add(i)
        for char in body:
            if previous:
                digest = mac(previous[0]+char)
                delivered = pairs.get(digest)
                if digest in local_pairs:
                    delivered = min(delivered, local_pairs[digest]) if delivered is not None else local_pairs[digest]
                if delivered is not None:
                    for endpoint in (previous[1], i):
                        if delivered <= items[endpoint]['cutoff']:
                            hit.add(endpoint)
            previous = char, i
        # Only complete bubble sequences may match an older whole reply.
        # Bound work even for thousands of tiny bubbles and pre-length records.
        if not whole or not body or budget < 0:
            continue
        run.append((i, body))
        joined = body
        for k in range(len(run)-2, -1, -1):
            start, part = run[k]
            length = len(part) + len(joined)
            if 0 not in whole and length > max_length:
                break
            budget -= length
            if budget < 0:
                break
            joined = part + joined
            if length not in whole and 0 not in whole:
                continue
            digest = mac(joined)
            delivery = min(whole.get(size, {}).get(digest, cutoff+1) for size in (0, length))
            if delivery <= cutoff:
                hit.update(j for j in range(start, i+1) if delivery <= items[j]['cutoff'])
    return hit, budget < 0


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
    """Legacy window format used only for off-period exclusions."""
    parts = ''.join(' ' if unicodedata.category(c).startswith('P') else c for c in words).split()
    hashes = {mac(part) for part in parts}
    for width in (1, 2, 3):
        hashes.update(_windows(words, width, mac))
    return sorted(hashes)


class LegacyExclusions:
    """Off-period and pre-upgrade window hashes can only prevent sampling."""

    def __init__(self, mac):
        self.mac = mac
        self.archived = {}

    def embedded(self, words, separated=()):
        """Look for whole off-period lines inside a longer delta, even after deletion.

        Window hashes alone cannot establish that a substring is a whole line.
        Exhausting the bounded search is uncertainty, never permission to sample.
        """
        if not self.archived:
            return False
        budget = 32768
        for start in range(len(words)):
            for end in range(start+1, len(words)+1):
                budget -= 1
                if budget < 0:
                    return True
                digest = self.mac(words[start:end])
                if digest in self.archived and digest not in separated:
                    return True
        return False

    def excluded(self, words):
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


# Learning keeps the original spelling. Matching uses a separate coordinate map.
def projection(raw):
    letters, offsets, marks = [], [], {}
    for pos, ch in enumerate(raw):
        if unicodedata.category(ch).startswith('P'):
            marks[len(letters)] = marks.get(len(letters), '') + ch
        elif not ch.isspace():
            for c in unicodedata.normalize('NFKC', ch).casefold():
                if not c.isspace():
                    letters.append(c)
                    offsets.append(pos)
    return ''.join(letters), offsets, marks


def match_text(raw):
    return projection(raw)[0] or normalized_words(raw)


def delivery_parts(raw):
    return ''.join(' ' if unicodedata.category(c).startswith('P') else c for c in raw).split()


def ordered_evidence(versions, mac, anchor, round_number):
    for number, version in enumerate(versions, 1):
        remaining = 32
        records = []
        for index, raw in enumerate(version['replies']):
            chunks = delivery_parts(raw)
            parts = [match_text(c) for c in chunks[:remaining]]
            remaining -= len(parts)
            runs = [mac(''.join(parts[i:j])) for i in range(len(parts)) for j in range(i+1, len(parts)+1)]
            records.append(dict(anchor=anchor, round=round_number, version=number, index=index,
                                pairs=sorted(set(_windows(projection(raw)[0], 2, mac))),
                                length=len(match_text(raw)), single=len(match_text(raw)) == 1, whole=mac(match_text(raw)), parts=list(map(mac, parts)), runs=runs,
                                complete=len(chunks) == len(parts)))
        complete = all(r['complete'] for r in records)
        for record in records:
            yield dict(record, complete=complete)


def signatures(bubbles, mac, source):
    return [dict(body=mac(canonical([b['speaker'], b['text']])),
                 stable=mac('id/' + b['id']) if 'id' in b else None,
                 key=mac(canonical([source, i])), long=len(match_text(b['text'])) >= 3)
            for i, b in enumerate(bubbles)]


def align(current, previous):
    """Collect maximal contiguous runs. Never choose a tie by iteration order."""
    pairs, unsure = {}, set()
    positions = {}
    ids = {}
    for j, old in enumerate(previous):
        positions.setdefault(old['body'], []).append(j)
        if old['stable']:
            ids.setdefault(old['stable'], []).append(j)
    runs, weak = {}, set()
    work = 0
    for i, item in enumerate(current):
        stable = item['stable']
        if stable and stable in ids:
            js = ids[stable]
            if len(js) != 1 or previous[js[0]]['body'] != item['body']:
                unsure.add(i)
            else:
                pairs[i] = js[0]
            continue
        for j in positions.get(item['body'], []):
            work += 1
            if work > 50000:
                return {}, set(range(len(current)))
            if stable and previous[j]['stable']:
                continue
            # An exact stable neighbour is also valid context for a missing ID.
            if i and j and current[i-1]['body'] == previous[j-1]['body']:
                a, b = current[i-1]['stable'], previous[j-1]['stable']
                if not (a and b and a != b):
                    if not (a and b):
                        continue
            n = 0
            while i+n < len(current) and j+n < len(previous):
                a, b = current[i+n], previous[j+n]
                if a['body'] != b['body'] or (a['stable'] and b['stable'] and a['stable'] != b['stable']):
                    break
                n += 1
                work += 1
                if work > 50000:
                    return {}, set(range(len(current)))
            if n == 1 and not item['long']:
                continue
            if not any(x['long'] or (x['stable'] and previous[j+k]['stable'])
                       for k, x in enumerate(current[i:i+n])) and len({x['body'] for x in current[i:i+n]}) < 3:
                weak.update(range(i, i+n))
                continue
            for k in range(n):
                runs.setdefault(i+k, []).append((n, j+k))
    for i, choices in runs.items():
        if i in pairs:
            continue
        length = max(n for n, _ in choices)
        best = {j for n, j in choices if n == length}
        if len(best) != 1:
            unsure.add(i)
        else:
            pairs[i] = best.pop()
    unsure.update(weak - pairs.keys())
    ordered = sorted(pairs)
    if any(pairs[a] >= pairs[b] for a, b in zip(ordered, ordered[1:])):
        unsure.update(ordered)
    return {i: j for i, j in pairs.items() if i not in unsure}, unsure


class ReplyMatcher:
    """One delivery event, all versions. Bound quadratic work across a screenshot."""
    def __init__(self, records, originals, mac):
        self.mac = mac
        self.exact = {}
        self.originals = bool(originals)
        self.complete = self.originals and all(r['complete'] for r in records)
        self.budget = 2_000_000
        for r in records:
            for digest in [*r['runs'], r['whole']]:
                self.exact[digest] = r['version']
        self.candidates = []
        for raw, version in originals:
            body = match_text(raw)
            self.candidates.append((body, version))
            self.exact[mac(body)] = version

    def sequence(self, bubbles, gaps):
        hits = {}
        bodies = [match_text(b['text']) if b['speaker'] == '我' else None for b in bubbles]
        for i, body in enumerate(bodies):
            if not body:
                continue
            joined = ''
            for j in range(i, min(i+5, len(bodies))):
                if not bodies[j] or (j > i and j-1 in gaps):
                    break
                joined += bodies[j]
                version = self.exact.get(self.mac(joined))
                if version:
                    for k in range(i, j+1):
                        if k not in hits or j-i > hits[k][1]:
                            hits[k] = version, j-i
        return hits

    def historical_fragment(self, left, continuation):
        """Return (possible continuation, exact fragment), including overlapping offsets."""
        possible = False
        for text, _ in self.candidates:
            offset = 0
            while offset <= len(text) - len(left):
                self.budget -= len(text) - offset + len(left)
                if self.budget < 0:
                    return True, False
                start = text.find(left, offset)
                if start < 0:
                    break
                offset = start + 1
                end = start + len(left)
                if end == len(text):
                    continue
                self.budget -= (len(text) - end) * len(continuation)
                if self.budget < 0:
                    return True, False
                tail = text[end:]
                if tail.startswith(continuation):
                    return True, True
                if possible or continuation[0] == tail[0]:
                    possible = True
                    continue
                # Count ordered matches across insertions/replacements. Only
                # three matches are needed, so track the earliest ending offset
                # for each subsequence length rather than building a diff tree.
                ends = [0]
                for ch in continuation:
                    for size in range(len(ends), 0, -1):
                        # The first scan per character was charged above.
                        if size > 1:
                            self.budget -= len(tail) - ends[size-1]
                            if self.budget < 0:
                                return True, False
                        pos = tail.find(ch, ends[size-1])
                        if pos < 0:
                            continue
                        if size == len(ends):
                            ends.append(pos+1)
                        else:
                            ends[size] = min(ends[size], pos+1)
                    if len(ends) == 4:
                        break
                matched = len(ends) - 1
                possible = (matched >= 3 or (matched >= 2 and matched * 2 >= min(len(tail), len(continuation)))
                            or (len(continuation) == 2 and tail[0] == continuation[1]))
        return possible, False

    def original(self, raw, off):
        # R1 runs independently of similarity. Keep uncertainty protections
        # for incomplete records, single-character deliveries and cropped edges.
        body = match_text(raw)
        if not self.complete or off.embedded(normalized_words(raw)):
            return 'pending', None, ''
        for candidate, version in self.candidates:
            self.budget -= len(body) * len(candidate)
            if self.budget < 0 or body in candidate:
                return 'pending', None, ''
            if len(candidate) == 1 and candidate in body:
                return 'pending', version, ''
        return 'self', None, raw


def decide_origin(item, raw, matcher, off, *, closed, explicit, completion, unresolved,
                  uncertain, has_anchor, in_reply, historical, hit, duplicate_short):
    """Resolve one instance. Position and evidence are computed before transitions."""
    old = item.get('state')
    version = item.get('version')
    body = match_text(raw)
    prior = (old, version, raw if old == 'self' else '')
    pending = ('pending', None, '')
    if old in ('off', 'ai-confirmed'):
        return prior
    if closed and not old:
        return 'off', None, ''
    if item.get('ambiguous'):
        return pending
    if explicit == 'verbatim':
        return 'ai-confirmed', version, ''
    if not old and off.excluded(normalized_words(raw)):
        return 'off', None, ''
    if completion and completion[0] != 'pending':
        return completion[0], completion[1], ''
    if closed:
        return prior
    if completion and not explicit:
        if old in ('self', 'edited') and not item.get('mixed'):
            return prior
        return pending
    if explicit == 'authored':
        if old != 'self' and off.embedded(normalized_words(raw)):
            return pending
        return 'self', None, raw
    if item.get('mixed'):
        return pending
    if explicit == 'edited' or unresolved:
        return pending
    if old == 'self' and not hit:
        return prior
    if uncertain:
        return pending
    if not has_anchor:
        return pending if off.embedded(normalized_words(raw)) else ('self', None, raw)
    if in_reply is None or (not in_reply and old == 'pending'):
        return pending
    if not in_reply:
        if historical or old == 'ai-inferred':
            return 'ai-inferred', version, ''
        return pending if off.embedded(normalized_words(raw)) else ('self', None, raw)
    if hit:
        version, width = hit
        if not width and len(body) < 3 and duplicate_short:
            return pending
        return 'ai-inferred', version, ''
    if old == 'ai-inferred':
        return prior
    return matcher.original(raw, off)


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
    """Two independent projections of the same set of eligible instances."""
    bodies, events = set(), set()
    for sample in samples:
        owner = sample['person_id']
        for message in sample['messages']:
            if (message['kind'] != 'self' or not message.get('instance') or not message.get('day')
                    or not message['text'].strip()):
                continue
            bodies.add((owner, normalized_words(message['text'])))
            events.add((owner, message['day']))
    return {'chats': len(events), 'messages': len(bodies)}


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
