"""Private-chat style evidence and the portable VOICE section."""
import hmac
import re
import unicodedata
from difflib import SequenceMatcher

from .feedback import _normalized_reply, EDITED_THRESHOLD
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
                                whole=mac(match_text(raw)), parts=list(map(mac, parts)), runs=runs,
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


def punctuation(raw, by_body):
    body, _, marks = projection(raw)
    known = by_body.get(body)
    if not body or not known:
        return ''
    added = []
    for pos, mark in marks.items():
        variants = {other.get(pos, '') for other in known}
        if mark in variants or len(variants) != 1:
            continue
        prior = variants.pop()
        if len(prior) * len(mark) > 10000:
            continue
        for tag, _, _, a, b in SequenceMatcher(None, prior, mark, autojunk=False).get_opcodes():
            if tag in ('insert', 'replace'):
                added.append(mark[a:b])
    return ''.join(added)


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
        self.marks = {}
        self.fragments = set()
        self.locations = {}
        for raw, version in originals:
            body, _, marks = projection(raw)
            body = body or normalized_words(raw)
            self.marks.setdefault(body, []).append(marks)
            self.fragments.add(body)
            self.fragments.update(match_text(chunk) for chunk in delivery_parts(raw)[:32])
            self.candidates.append((body, version))
            self.exact[mac(body)] = version

    def sequence(self, bubbles, gaps):
        hits = {}
        self.locations.clear()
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
                    pos = 0
                    for k in range(i, j+1):
                        location = (joined, pos)
                        if k not in hits or j-i > hits[k][1]:
                            hits[k] = version, j-i
                            self.locations[k] = location
                        elif j-i == hits[k][1] and self.locations[k] != location:
                            self.locations[k] = None
                        pos += len(bodies[k])
        return hits

    def punctuation_at(self, raw, index):
        # A uniquely matched split retains the offsets in the full delivered text.
        location = self.locations.get(index)
        if location is None:
            return '' if index in self.locations else punctuation(raw, self.marks)
        joined, start = location
        body = match_text(raw)
        if joined == body:
            return punctuation(raw, self.marks)
        variants = list(self.marks.get(body, ()))
        for marks in self.marks.get(joined, ()):
            variants.append({p-start: mark for p, mark in marks.items() if start <= p <= start+len(body)})
        return punctuation(raw, {body: variants})

    def _cover_fragments(self, body, covered):
        # Whole chunks can move between versions. Keep single-character
        # deliveries tied to this reply, never to unrelated future events.
        intervals = []
        for fragment in sorted(self.fragments):
            self.budget -= len(body)
            if self.budget < 0:
                return False
            start = body.find(fragment)
            if start >= 0:
                if body.find(fragment, start+1) >= 0:
                    return False
                intervals.append((start, start+len(fragment)))
        selected = []
        for start, end in sorted(intervals, key=lambda pair: (pair[0], -pair[1])):
            if selected and start < selected[-1][1]:
                if end <= selected[-1][1]:
                    continue
                return False
            selected.append((start, end))
        # A complete single-character version plus a partial rewrite of
        # another version has no reliable boundary (maintainer decision 10).
        if len(selected) == 1:
            start, end = selected[0]
            if end-start == 1 and any(covered[:start] + covered[end:]):
                return False
        for start, end in selected:
            covered[start:end] = b'1' * (end-start)
        return True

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

    def difference(self, raw, off, force=False, approved=()):
        body, positions, _ = projection(raw)
        if not self.complete:
            return 'pending', None, ''
        if not body:
            return 'self', None, raw
        covered = bytearray(len(body))
        best, version = 0, None
        spans = []
        for index, (candidate, v) in enumerate(self.candidates):
            self.budget -= len(body) * len(candidate)
            if self.budget < 0 or body in candidate:
                return 'pending', None, ''
            if len(candidate) >= 2 and body.count(candidate) > 1:
                return 'pending', None, ''
            matcher = SequenceMatcher(None, candidate, body, autojunk=False)
            score = matcher.ratio()
            if score >= best:
                best, version = score, v
            for block in matcher.get_matching_blocks():
                if block.size:
                    spans.append((block.b, block.size, score, index))
        edited = force or best >= EDITED_THRESHOLD
        joint = len({x[3] for x in spans if x[1] >= 2}) > 1
        for start, size, score, index in spans:
            full_reply = size >= 3 and size == len(self.candidates[index][0])
            if full_reply or (joint and size >= 2) or (
                    (score >= EDITED_THRESHOLD or force) and score == best):
                covered[start:start+size] = b'1' * size
        if not self._cover_fragments(body, covered):
            return 'pending', None, ''
        if all(covered):
            return 'ai-inferred' if len(body) < 3 else 'ai-confirmed', version, ''
        if not any(covered) and off.embedded(normalized_words(raw)):
            return 'pending', None, ''
        if not edited and not any(covered):
            return 'self', None, raw
        if not any(covered):
            return 'edited', version, ''
        pieces, separated = [], set()
        for uncovered in re.finditer(b'\x00+', covered):
            a, b = uncovered.span()
            if (a and positions[a] == positions[a-1]) or (b < len(body) and positions[b] == positions[b-1]):
                return 'pending', None, ''
            delta = raw[positions[a] if a else 0:positions[b] if b < len(body) else len(raw)].strip()
            if not delta:
                continue
            words = normalized_words(delta)
            if self.mac(delta) in approved:
                pieces.append(delta)
            elif off.excluded(words):
                separated.add(self.mac(words))
            elif off.embedded(words):
                return 'pending', None, ''
            else:
                pieces.append(delta)
        # An off line can straddle an AI match and its proposed delta.
        # Do not trim a few characters off the line and learn the remainder.
        if not approved and off.embedded(normalized_words(raw), separated):
            return 'pending', None, ''
        if not pieces:
            return 'pending', version, ''
        return 'edited', version, '\n'.join(pieces)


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
    approved = item.get('approved', ()) if old == 'edited' else ()
    if explicit == 'unused':
        # A statement about one version cannot release a different delivery.
        if old != 'self' and (not matcher.complete or off.embedded(normalized_words(raw))):
            return pending
        if len({v for _, v in matcher.candidates}) > 1:
            others = [text for text, v in matcher.candidates if v != item.get('unused_version')]
            for text in others:
                matcher.budget -= len(text) * len(body)
                if (matcher.budget < 0 or text in body or body in text or
                        SequenceMatcher(None, text, body, autojunk=False).ratio() >= EDITED_THRESHOLD):
                    return pending
        return 'self', None, raw
    if item.get('mixed'):
        return pending
    if explicit == 'edited':
        if old == 'edited' and not matcher.originals:
            return prior
        return matcher.difference(raw, off, force=True, approved=approved)
    if unresolved:
        return pending
    if old in ('self', 'edited') and not hit:
        if old == 'edited' and matcher.complete:
            return matcher.difference(raw, off, approved=approved)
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
        return ('ai-confirmed' if len(body) >= 3 else 'ai-inferred'), version, ''
    if old == 'ai-inferred':
        return prior
    return matcher.difference(raw, off)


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
            if message['kind'] not in ('self', 'edited') or not message['text'].strip():
                continue
            bodies.add((owner, normalized_words(message['text'])))
            events.add((owner, sample['event_group']))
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
