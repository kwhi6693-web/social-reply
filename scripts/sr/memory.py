"""Profile & Memory: compact claims are separate from retained evidence."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import re
import uuid
from typing import NamedTuple, Optional
from .integrity import (Error, voice_key, STYLE_DEFAULTS, STYLE_DESCRIPTION_LIMIT, STYLE_FIELDS, STYLE_REASON, canonical, now,
                        person_id, sha, text, expected_version, validate_configuration)
from .feedback import (MAX_SUGGESTION_VERSIONS, REACTION_CATEGORIES, REACTION_CLAIM,
                       REACTION_PREFIX, RESULTS, SUGGESTION_CARD_LINE_LIMIT, SUGGESTION_FIELDS,
                       USED_RESULTS, feedback_positions, card_ids, match_suggestion, reaction_text, suggestion_data)
from .voice import (NOTICE_SCOPE, STYLE_LABELS, VOICE_END, VOICE_HEADER, StyleLearningDisabled,
                    LegacyExclusions, ReplyMatcher, align, decide_origin, fingerprint, match_text, normalized_words,
                    ordered_evidence, render_voice, sample_stats, scoped_mac, select_voice, signatures,
                    style_ready, verified_messages, day_boundary, iso_day, pair_hits)

ORIGIN_FIELDS = ('state', 'explicit', 'version', 'candidate', 'mixed', 'mixed_tail', 'approved', 'requested', 'day', 'cutoff')
MAX_CLAIMS = 48
MAX_SOURCE_REFS = 8
TYPES = {'fact','statement','user_statement','inference','unknown'}
REASONS = {'stable_fact','preference','boundary','correction','stable_pattern','reaction','hypothesis'}
DIMENSIONS = ('边界', '基础', '节奏', '投入', '偏好', '反应', '待核实')
STYLE_DIMENSIONS = tuple(STYLE_LABELS)
DIMENSION_LIMITS = dict.fromkeys(DIMENSIONS[1:], 6)
DIMENSION_LIMITS['反应'] = 12
UNCLASSIFIED = '未分栏'
MAX_PROFILE_CHANGES = 5
TRANSCRIPT_LIMIT = 2 * 1024 * 1024
PROFILE_HEADER = '[SOCIAL-REPLY PROFILE v2.3]'
PROFILE_HEADERS = {'[SOCIAL-REPLY PROFILE v2.2]', PROFILE_HEADER}
PROFILE_END = '[/SOCIAL-REPLY PROFILE]'
OWNED_SOURCE_SQL = 's.person_id=c.person_id AND s.sent=1'
OWNED_EVIDENCE_SQL = f"""
    EXISTS (
        SELECT 1 FROM claim_sources cs JOIN sources s ON s.id=cs.source_id
        WHERE cs.claim_id=c.id AND {OWNED_SOURCE_SQL}
    )
"""
VALID_CLAIM_SQL = f"""
    ({OWNED_EVIDENCE_SQL} OR (
        c.evidence_type='unknown' AND c.confidence='unknown' AND c.status='pending'
        AND NOT EXISTS (SELECT 1 FROM claim_sources cs WHERE cs.claim_id=c.id)
    ))
"""
# Match the prefix first, then redact the entire remainder of the conclusion.
LOCAL_PATH = re.compile(
    r"""
    (?:
        (?<![A-Za-z0-9_])(?i:file://)
      | (?<![A-Za-z0-9_/\\])(?:[A-Za-z]:[/\\]|\.{1,2}/)
      | (?<![\w/\\])(?://|\\\\)
      | (?:~|\$[A-Za-z_][A-Za-z0-9_]*|\$\{[A-Za-z_][A-Za-z0-9_]*\}|%[A-Za-z_][A-Za-z0-9_()]{0,63}%)[/\\]
      | (?<![^\s:："'“”‘’＂＇«»‹›()（）\[\]［］{}｛｝<>＜＞【】〔〕〈〉《》「」『』])[/\\]
    ).*\Z
    """,
    re.VERBOSE | re.DOTALL,
)


def claim_label(content):
    label, separator, _ = content.partition(']')
    return label[1:] if separator and label.startswith('[') else ''


def claim_dimension(content):
    label = claim_label(content)
    return label if label in DIMENSIONS else UNCLASSIFIED


def validate_claim_scope(identifier, content):
    label = claim_label(content)
    if identifier == 'SELF' and label in DIMENSIONS:
        raise Error('person field labels cannot be written to SELF')
    if identifier != 'SELF' and label in STYLE_DIMENSIONS:
        raise Error('style labels can only be written to SELF')


def require_unstructured_claim(content):
    if REACTION_PREFIX.match(content):
        raise Error('use feedback-record for card-linked reactions')


def change_summary(changes):
    parts = [f'{label} {changes[key]} 条' for key, label in
             (('added', '新增'), ('merged', '归并'), ('corrected', '纠正')) if changes[key]]
    return '，'.join(parts) or '无变化'


class NoMemoryChange(Exception):
    """Leave the write transaction without advancing its revision."""

    def __init__(self, receipt):
        self.receipt = receipt


class CardCheckError(Error):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def check_card(identifier, content, *, matches_alias=None):
    identifier = text(identifier, 80)
    header = None
    voice_sections = []
    in_profile = in_voice = saw_profile = saw_voice = False
    for line in text(content, TRANSCRIPT_LIMIT).splitlines():
        line = line.strip()
        if in_voice:
            if line == VOICE_END:
                in_voice = False
            elif line:
                voice_sections[-1].append(line)
        elif in_profile:
            if line == PROFILE_END:
                in_profile = False
            elif line in PROFILE_HEADERS or line == VOICE_HEADER:
                raise CardCheckError('invalid_profile_card', 'Paste one complete profile card')
            elif header is None and line:
                header = line
        elif line == VOICE_HEADER:
            in_voice = saw_voice = True
            voice_sections.append([])
        elif line in PROFILE_HEADERS:
            if saw_profile:
                raise CardCheckError('invalid_profile_card', 'Paste one complete profile card')
            in_profile = saw_profile = True
    if not saw_profile and saw_voice and not in_voice:
        raise CardCheckError('voice_card_only', 'Paste the target’s PROFILE card along with any VOICE section')
    match = re.fullmatch(r'(?:对象|對象)[:：]\s*([^|｜]+)(?:[|｜].*)?', header or '')
    if in_profile or in_voice or not match or not match[1].strip():
        raise CardCheckError('invalid_profile_card', 'Paste a complete v2.2 or v2.3 profile card with an 对象 header')
    target = text(match[1], 80)
    if target == identifier:
        matched_by = 'identifier'
    elif matches_alias is not None and matches_alias(identifier, target):
        matched_by = 'alias'
    else:
        raise CardCheckError('target_mismatch', 'The pasted profile card does not belong to the current target')
    return dict(matched_by=matched_by, **select_voice(voice_sections, {target, identifier}))


def _off_text_bodies(content):
    """Keep every line, plus whole multiline blocks for unknown initial text and 我."""
    speaker = None
    block = []
    for line in content.splitlines():
        body = line.strip()
        prefix = re.match(r'^(我|对方)\s*[:：]', body)
        if prefix:
            if len(block) > 1:
                yield '\n'.join(block).strip()
            block = []
            speaker = prefix.group(1)
            body = body[prefix.end():].strip()
        if body:
            yield body
        if speaker != '对方':
            block.append(body)
    if len(block) > 1:
        yield '\n'.join(block).strip()


class InstanceLocation(NamedTuple):
    key: Optional[str]
    home: str
    storage: str
    line: Optional[int]
    event: Optional[str]


class OriginScreens:
    """One owner, one write transaction. Decode each relevant snapshot at most once."""

    def __init__(self, rows):
        self.raw = {row['digest']: row['content'] for row in rows}
        self.loaded = {}
        self.sources = {}  # keyed chat digest -> live source ID, never persisted
        self.transitions = set()
        self.lines = {}
        # Before instance proofs, located edits lived only on the feedback
        # crop. Recover them even if the next operation opens a different crop.
        for token, raw in self.raw.items():
            if '"result":"edited"' in raw:
                screen = self.get(token)
                self.bind_edits(screen, screen.get('feedback', {}))

    def bind_edits(self, screen, evidence):
        homes = set()
        if evidence.get('result') != 'edited':
            return homes
        keys = set(evidence.get('keys', ()))
        for item in screen['items']:
            if item['key'] not in keys or item.get('ambiguous'):
                continue
            origin = self.instance(item)
            if origin.get('explicit') != 'authored':
                origin.setdefault('exclusion', {'reason': 'edited'})
                homes.add(item['home'])
        return homes

    def get(self, key, default=None):
        if key not in self.raw:
            return default
        if key not in self.loaded:
            self.loaded[key] = json.loads(self.raw[key])
        return self.loaded[key]

    def _line(self, home, key):
        if home not in self.lines:
            original = self.get(home, {})
            self.lines[home] = {old['key']: i for i, old in enumerate(original.get('items', ()))}
        return self.lines[home].get(key)

    def instance(self, item):
        """The original style-origin outlives both chat and suggestion deletion.
        Crop states are projections. Only the home item owns the exclusion proof.
        """
        home = item['home']
        line = self._line(home, item['key'])
        return self.get(home)['items'][line] if line is not None else item

    def admission_state(self, item, state=None):
        """Check the home instance even when restoring or moving an existing row."""
        origin = self.instance(item)
        if origin.get('state') in ('ai-confirmed', 'off'):
            return origin['state']
        if state is None:
            # Persistence must re-read the reconciled state, never trust a
            # replacement payload or a crop's local projection.
            state = origin.get('state', 'pending')
        if state not in ('self', 'pending'):
            return state
        proof = origin.get('exclusion')
        if proof:
            if proof['reason'] == 'ai-inferred' and not item.get('explicit'):
                return 'ai-inferred'
            return 'pending'
        return state

    def reconcile(self, item, state, trusted, reason):
        origin = self.instance(item)
        if trusted and origin.get('state') not in ('off', 'ai-confirmed'):
            # Only a verified, individually located authored reply can release
            # a proof. Terminal states still veto admission below.
            origin.pop('exclusion', None)
        elif state == 'ai-inferred' or origin.get('state') == 'ai-inferred':
            origin['exclusion'] = {'reason': 'ai-inferred'}
        elif reason and not item.get('ambiguous'):
            origin.setdefault('exclusion', {'reason': reason})
        return self.admission_state(item, state)

    def locate(self, token, line):
        """Resolve a local line via its own screenshot, never the retry's line number."""
        screen = self.get(token)
        if not screen or not 0 <= line < len(screen['items']):
            return InstanceLocation(None, token, token, line, None)
        item = screen['items'][line]
        key = item['key']
        home = item.get('home', token)
        original = self.get(home, {})
        moved = original.get('moved', {}).get(key)
        if moved:
            return InstanceLocation(key, home, moved['target'], moved['line'], moved['event'])
        if home != token:
            line = self._line(home, key)
        return InstanceLocation(key, home, home, line, None)

    def sample_key(self, mac, sample, message):
        return message.get('instance')

    def related(self, signatures, event=None):
        # Exact hex tokens are only a prefilter. Both body and ID are necessary:
        # missing IDs can align by context, and a conflicting ID must still be seen.
        tokens = set(signatures)
        if event:
            tokens.add(event)
        tokens = sorted(tokens)
        for key, raw in self.raw.items():
            if key == event or len(tokens) > 64 or any(t in raw for t in tokens):
                yield key, self.get(key)


class Memory:
    def __init__(self, store):
        self.s = store

    def person(self, identifier, aliases=None, allow_recreate=False):
        identifier = person_id(identifier)
        aliases = [] if aliases is None else aliases
        if type(allow_recreate) is not bool:raise Error('recreation requires an explicit boolean')
        if not isinstance(aliases,list) or len(aliases)>16:
            raise Error('invalid aliases')
        aliases = list(dict.fromkeys(text(a,80) for a in aliases))
        with self.s.write('person:'+identifier) as db:
            if db.execute('SELECT 1 FROM tombstones WHERE id=?',(identifier,)).fetchone() and allow_recreate is not True:
                raise Error('deleted person cannot be rebuilt without explicit recreation')
            if db.execute('SELECT 1 FROM people WHERE id=?',(identifier,)).fetchone():
                raise Error('person exists; aliases require a versioned update')
            db.execute('DELETE FROM tombstones WHERE id=?',(identifier,))
            db.execute('INSERT INTO people VALUES(?,?)',(identifier,canonical(aliases)))
            db.executemany('INSERT INTO aliases VALUES(?,?)',[(a,identifier) for a in aliases])
        return {'person_id':identifier,'revision':self.s.revision('person:'+identifier)}

    def resolve(self, alias):
        rows = self.s.query('SELECT person_id FROM aliases WHERE alias=? ORDER BY person_id',(text(alias,80),))
        return {'matches':[r['person_id'] for r in rows], 'resolved':len(rows)==1}

    def matches_card_alias(self, identifier, alias):
        owners = self.s.query('SELECT person_id FROM aliases WHERE alias=? UNION SELECT id FROM people WHERE id=?',
                              (alias, alias))
        return owners == [{'person_id': identifier}]

    def update_aliases(self,identifier,aliases,expected):
        person_id(identifier);expected_version(expected)
        if not isinstance(aliases,list) or len(aliases)>16:raise Error('invalid aliases')
        values=list(dict.fromkeys(text(a,80) for a in aliases))
        with self.s.write('person:'+identifier,expected) as db:
            if not db.execute('SELECT 1 FROM people WHERE id=?',(identifier,)).fetchone():raise Error('person unavailable')
            db.execute('UPDATE people SET aliases=? WHERE id=?',(canonical(values),identifier))
            db.execute('DELETE FROM aliases WHERE person_id=?',(identifier,))
            db.executemany('INSERT INTO aliases VALUES(?,?)',[(a,identifier) for a in values])
        return {'person_id':identifier,'revision':self.s.revision('person:'+identifier)}

    def source(self, identifier, kind, content, event_group=None, sent=True):
        if kind == 'suggestion':
            data = json.loads(text(content, TRANSCRIPT_LIMIT))
            if not isinstance(data, dict) or set(data) != SUGGESTION_FIELDS:
                raise Error('suggestion content must contain replies, cards, topic, round, event_group and chat_source_id')
            if event_group is not None and text(event_group, 120) != data['event_group']:
                raise Error('suggestion event_group must match its content')
            return self.suggestion_record(identifier, **data)
        if identifier is not None:
            person_id(identifier)
            if not self.s.db.execute('SELECT 1 FROM people WHERE id=?',(identifier,)).fetchone():
                raise Error('unknown person; explicit creation required')
        if kind not in {'chat','document','feedback','transcript','legacy','video-note'} or type(sent) is not bool:
            raise Error('invalid source metadata')
        content = text(content, TRANSCRIPT_LIMIT)
        try:
            with self.s.write('person:'+identifier if identifier else 'knowledge') as db:
                digest, row = self._source_identity(db, identifier, kind, content)
                if row:
                    raise NoMemoryChange({'source_id': row[0], 'duplicate': True})
                source_id = self._insert_source(db, identifier, kind, content, digest,
                                                text(event_group or digest, 120), sent)
                if kind == 'chat' and sent and identifier not in (None, 'SELF'):
                    self._mark_learning_off(db, identifier, source_id, content)
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return {'source_id':source_id,'duplicate':False}

    def _source_identity(self, db, owner, kind, content, prefix=''):
        digest = prefix + 'hmac:' + scoped_mac(db, owner, 'source/' + kind)(content)
        # Read-only fallback for existing ordinary transcripts and documents.
        existing = (self._find_source(db, owner, kind, digest)
                    or self._find_source(db, owner, kind, prefix + sha(content)))
        return digest, existing

    def _mark_learning_off(self, db, owner, source_id, content, bubbles=()):
        if self.style_switches()['style_learning']:
            return
        mac = scoped_mac(db, owner)
        blocked = {}
        if bubbles:
            bodies = (part for b in bubbles if b['speaker'] == '我'
                      for part in (b['text'], *b['text'].splitlines()))
        else:
            bodies = _off_text_bodies(content)
        for body in bodies:
            if body:
                words = normalized_words(body)
                blocked[mac(words)] = fingerprint(words, mac)
        # Even an empty map marks the source as ineligible. Each source owns
        # its own copy so deletion never removes another source's exclusion.
        self._insert_source(db, owner, 'style-off-fingerprint', canonical(blocked),
                            scoped_mac(db, owner, 'off-source')(source_id), source_id, sent=False)

    @staticmethod
    def _find_source(db, identifier, kind, digest):
        return db.execute("SELECT id,content FROM sources WHERE COALESCE(person_id,'')=? AND kind=? AND digest=?",
                          (identifier or '', kind, digest)).fetchone()

    @staticmethod
    def _insert_source(db, identifier, kind, content, digest, event_group, sent=True):
        source_id = 'S' + uuid.uuid4().hex
        created = datetime.now(timezone.utc).isoformat(timespec='microseconds')
        if kind in ('chat', 'suggestion'):
            # Coarse system clocks can return the same instant for subsequent
            # writes. Preserve delivery boundaries without SQLite row numbers.
            previous = db.execute(
                "SELECT max(created_at) FROM sources WHERE person_id IS ? AND kind IN ('chat','suggestion')",
                (identifier,)).fetchone()[0]
            if previous and previous >= created:
                created = (datetime.fromisoformat(previous) + timedelta(microseconds=1)).isoformat(
                    timespec='microseconds')
        db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?,?)',
                   (source_id, identifier, kind, content, digest, event_group, int(sent), created))
        return source_id

    @staticmethod
    def _delivery_day():
        return datetime.now().astimezone().date().isoformat()

    def _save_fingerprints(self, db, owner, data, delivered=None):
        mac = scoped_mac(db, owner)
        anchor = mac('chat/' + data['chat_source_id'])
        # Replays, deletion and version appends never re-date previous deliveries.
        saved = set()
        for row in db.execute("SELECT content FROM sources WHERE person_id=? AND kind='style-fingerprint' "
                              "AND event_group=?", (owner, anchor)):
            prior = json.loads(row[0])
            if isinstance(prior, dict):
                saved.add((prior['version'], prior['index'], prior['whole']))
        added = False
        for record in ordered_evidence(data.get('versions') or [data], mac, anchor, data['round']):
            if (record['version'], record['index'], record['whole']) in saved:
                continue
            record['day'] = self._delivery_day() if record['version'] == delivered else None
            digest = mac(canonical(record))
            if not self._find_source(db, owner, 'style-fingerprint', digest):
                self._insert_source(db, owner, 'style-fingerprint', canonical(record), digest, anchor, False)
                added = True
        return added

    def _origins(self, db, owner):
        screens = OriginScreens(db.execute(
            "SELECT digest,content FROM sources WHERE person_id=? AND kind='style-origin' ORDER BY digest,id", (owner,)))
        return screens

    def _remember_screen(self, db, owner, source, bubbles, screens, metadata):
        mac = scoped_mac(db, owner)
        token = mac('chat/' + source)
        items = signatures(bubbles, mac, source)
        for item in items:
            item['home'] = token
        for i, bubble in enumerate(bubbles):
            if i and bubble.get('gap_before'):
                items[i-1]['gap_after'] = True
        anchors = {}
        for row in db.execute("SELECT content FROM sources WHERE person_id=? AND kind='style-fingerprint' ORDER BY digest,id", (owner,)):
            record = json.loads(row[0])
            if isinstance(record, dict):
                anchors[record['anchor']] = record['round']
        for row in db.execute("SELECT content FROM sources WHERE person_id=? AND kind='suggestion' ORDER BY digest,id", (owner,)):
            data = json.loads(row[0])
            if data.get('chat_source_id'):
                anchors[mac('chat/' + data['chat_source_id'])] = data['round']
        last_round = max(anchors.values(), default=None)
        latest = {a for a in anchors if anchors[a] == last_round}
        anchor = next(iter(latest)) if len(latest) == 1 else None
        day = metadata.get('day')
        screen = dict(items=items, anchor=anchor, uncertain=bool(anchors and not anchor),
                      day=day, submitted=metadata.get('submitted_on'), cutoff=last_round or 0)
        timeline = {}
        if metadata.get('labels'):
            if not day_boundary(metadata['labels'], metadata['submitted_on'], timeline)[1]:
                timeline.clear()
        current_day = next(iter(timeline.values()), day)
        for i, item in enumerate(items):
            current_day = timeline.get(i, current_day)
            item.update(day=current_day, cutoff=screen['cutoff'])
        candidates = [set() for _ in items]
        bound = {}
        stable = {x['stable'] for x in items if x['stable']}
        bodies = {x['body'] for x in items}
        missing = {x['body'] for x in items if not x['stable']}
        tokens = bodies | stable
        prior = {}
        known_gaps = set()
        for old_token, old in screens.related(tokens, anchor):
            if not any(x['stable'] in stable or x['body'] in (missing if x['stable'] else bodies)
                       for x in old['items']):
                continue
            known_gaps.update(tuple(pair) for pair in old.get('gaps', []))
            pairs, uncertain = align(items, old['items'])
            if not old.get('day') and old_token != anchor:
                # An undated stable ID still identifies the instance. Do not infer
                # continuity from an undated text-only overlap.
                pairs = {i: j for i, j in pairs.items() if items[i]['stable']
                         and items[i]['stable'] == old['items'][j]['stable']}
                known_ids = {it['stable'] for it in old['items'] if it['stable']}
                uncertain = {i for i in uncertain if items[i]['stable'] in known_ids}
            if old_token == anchor:
                bound = pairs
            for i in uncertain:
                items[i]['ambiguous'] = True
            for i, j in pairs.items():
                if (i+1 in pairs and pairs[i+1] > j+1 and items[i]['stable'] and items[i+1]['stable']
                        and old['items'][j]['stable'] and old['items'][pairs[i+1]]['stable']):
                    items[i]['gap_after'] = True
            for i, j in pairs.items():
                matched = old['items'][j]
                candidates[i].add(matched['key'])
                prior[matched['key']] = screens.instance(matched)
        dated = bool(metadata.get('labels') or metadata.get('chat_date'))
        local_ids = Counter(it['stable'] for it in items)
        used = Counter(next(iter(c)) for c in candidates if len(c) == 1)
        for i, item in enumerate(items):
            if item['stable'] and local_ids[item['stable']] > 1:
                item['ambiguous'] = True
            if len(candidates[i]) > 1 or any(used[k] > 1 for k in candidates[i]):
                item['ambiguous'] = True
            elif candidates[i] and not item.get('ambiguous'):
                previous = prior[next(iter(candidates[i]))]
                item['key'] = previous['key']
                item['aligned'] = True
                item['stable'] = item['stable'] or previous['stable']
                for field in ('home', 'reply', *ORIGIN_FIELDS):
                    if field in previous and (field != 'day' or previous[field] or not dated):
                        item[field] = previous[field]
        # Only the end of a known chat (or an aligned reply in another crop)
        # establishes which side of the delivery boundary we are looking at.
        tail = len(screens.get(anchor, {}).get('items', [])) - 1
        edge = next((i for i, j in bound.items() if j == tail and not items[i].get('ambiguous')), None)
        if anchor:
            for i, item in enumerate(items):
                if item.get('reply') == anchor and edge is None:
                    edge = i-1
                if edge is not None and i > edge and i not in bound and item.get('state') in (None, 'pending'):
                    if item.get('state') == 'pending' and item.get('reply'):
                        item.setdefault('candidate', item['reply'])
                    item['reply'] = anchor
        # A repeat can correct provenance, but cannot select an old instance anew.
        aligned = [i for i, it in enumerate(items) if it.get('aligned')]
        boundary = metadata.get('boundary')
        explicit_start = metadata.get('new_start')
        floor = max(max(aligned, default=-1)+1, boundary or 0)
        start = max(explicit_start-1, floor) if explicit_start else (floor if aligned or boundary is not None else None)
        # Alignment fixes position, never an otherwise ambiguous calendar day.
        if not dated and aligned:
            last_day = items[aligned[-1]].get('day')
            if not last_day or (last_day != day and floor < len(items)):
                day = None
                for it in items:
                    if not it.get('aligned'):
                        it['day'] = None
        if explicit_start and explicit_start-1 < floor:
            screen['rejected_start'] = True
        screen.update(day=day, floor=floor, start=start if day else None, dated=dated)
        # Keep actual interruptions separate from calendar breaks. C1 may
        # compare a remainder across dates, never across missing messages.
        screen['gaps'] = []
        for left, right in zip(items, items[1:]):
            pair = (left['key'], right['key'])
            if left.get('gap_after') or pair in known_gaps:
                left['gap_after'] = True
                screen['gaps'].append(pair)
        self._date_breaks(screen, boundary)
        screen['boundary'] = boundary
        screen['edge'] = edge
        screens.raw[token] = canonical(screen)
        screens.loaded[token] = screen
        self._insert_source(db, owner, 'style-origin', screens.raw[token], token, token, False)
        return screen

    @staticmethod
    def _date_breaks(screen, boundary):
        # Every matcher (including pending continuations and prefix lookup)
        # consumes the same edges. Preserve physical gaps on date confirmation.
        items = screen['items']
        if boundary:
            items[boundary-1]['gap_after'] = True
        for left, right in zip(items, items[1:]):
            if left.get('day') and right.get('day') and left['day'] != right['day']:
                left['gap_after'] = True

    @staticmethod
    def _reply_prefix(db, owner, screens, anchor, first, mac):
        """Walk only unambiguous adjacent predecessors in overlapping live crops."""
        if not anchor or first.get('candidate', first.get('reply')) != anchor:
            return []
        previous = {}
        related = dict(screens.related((), anchor))
        for screen in related.values():
            if not screen.get('day'):
                continue
            for left, right in zip(screen['items'], screen['items'][1:]):
                if right.get('candidate', right.get('reply')) == anchor:
                    previous.setdefault(right['key'], set()).add(
                        left['key'] if left.get('candidate', left.get('reply')) == anchor
                        and not left.get('ambiguous') and not left.get('gap_after') else None)
        if first['key'] not in previous:
            return []
        lookup = {}
        for row in db.execute("SELECT id,content FROM sources WHERE person_id=? AND kind='chat' "
                              "AND digest LIKE 'bubbles:%' ORDER BY id", (owner,)):
            old = related.get(mac('chat/' + row['id']))
            if old:
                for item, bubble in zip(old['items'], json.loads(row['content'])['bubbles']):
                    lookup[item['key']] = bubble
        prefix = []
        key = first['key']
        for _ in range(4):
            choices = previous.get(key, set())
            if len(choices) != 1:
                break
            key = next(iter(choices))
            if key not in lookup or lookup[key]['speaker'] != '我':
                break
            prefix.insert(0, (key, lookup[key]))
        return prefix

    @staticmethod
    def _pending_tail(items, bubbles, start, event, resolved):
        # No concatenation or comparison beyond the five-bubble window.
        # Propagate uncertainty only, stopping at a known interruption.
        for k in range(start, len(items)):
            if bubbles[k]['speaker'] != '我' or (k > start and items[k-1].get('gap_after')):
                break
            item = items[k]
            if item.get('state') in ('self', 'edited') and not item.get('mixed'):
                # Ambiguity alone cannot revoke an independently verified sample.
                continue
            item.update(candidate=event, mixed_tail=True, mixed=True)
            resolved[k] = ('pending', None)

    def _complete_pending(self, db, owner, screens, items, bubbles, mac, matchers):
        """Resolve a pending run against its original delivery before the new one."""
        resolved, predecessors = {}, {}
        for i, item in enumerate(items):
            event = item.get('candidate', item.get('reply'))
            replay = item.get('state') in ('ai-confirmed', 'ai-inferred') and 'candidate' in item
            if not event or item.get('ambiguous') or i in resolved or bubbles[i]['speaker'] != '我':
                continue
            matcher = matchers.get(event)
            if not matcher:
                continue
            if item.get('state') != 'pending' and not replay:
                continue
            if item.get('mixed_tail') and not replay:
                self._pending_tail(items, bubbles, i, event, resolved)
                continue
            prefix = self._reply_prefix(db, owner, screens, event, item, mac) if i == 0 else []
            joined = ''.join(match_text(b['text']) for _, b in prefix)
            for j in range(i, min(i+5-len(prefix), len(items))):
                if (bubbles[j]['speaker'] != '我' or items[j].get('ambiguous')
                        or (j > i and items[j-1].get('gap_after'))):
                    break
                if replay and items[j].get('candidate') != event:
                    break
                joined += match_text(bubbles[j]['text'])
                if j == i and not prefix:
                    continue
                version = matcher.exact.get(mac(joined))
                if version:
                    for key, bubble in prefix:
                        state = 'ai-inferred'
                        predecessors[key] = dict(state=state, version=version)
                    for k in range(i, j+1):
                        resolved[k] = ('ai-inferred', version)
                        items[k]['reply'] = items[k]['candidate'] = event
                    break
                # Keep an incomplete continuation tied to the same event, even
                # when another suggestion is delivered before the next crop.
                if replay:
                    continue
                continuation = match_text(bubbles[j]['text'])
                left = joined[:-len(continuation)]
                mixed, partial = matcher.historical_fragment(left, continuation)
                if not matcher.complete or mixed or partial:
                    for k in range(i, j+1):
                        items[k]['candidate'] = event
                        resolved[k] = ('pending', None)
                        if mixed and not partial:
                            items[k]['mixed'] = True
                    if mixed and not partial:
                        self._pending_tail(items, bubbles, j, event, resolved)
                        break
                else:
                    break
        return resolved, predecessors

    @staticmethod
    def _remember_remainders(screens, screen, bubbles, past, records, mac):
        """C1 checks only the remaining text of the identified older delivery."""
        homes = set()
        if not past:
            return homes
        items = screen['items']
        gaps = {tuple(pair) for pair in screen.get('gaps', ())}
        for i, (left, right) in enumerate(zip(items, items[1:])):
            event = left.get('candidate', left.get('reply'))
            if (event not in past or not left.get('aligned') or left.get('ambiguous')
                    or left.get('state') not in ('pending', 'ai-inferred', 'ai-confirmed')
                    or right.get('ambiguous') or (left['key'], right['key']) in gaps
                    or bubbles[i]['speaker'] != '我' or bubbles[i+1]['speaker'] != '我'):
                continue
            prefix = match_text(bubbles[i]['text'])
            body = match_text(bubbles[i+1]['text'])
            if not prefix or not body:
                continue
            # Compare a whole delivery, never a run, pair or isolated suffix.
            # The stored length fixes the exact cut even after text deletion.
            version = None
            for record in records[event]:
                need = record.get('length', 0) - len(prefix)
                if 0 < need <= len(body) and mac(prefix + body[:need]) == record['whole']:
                    version = record['version']
                    break
            if version is None:
                # Older deliveries may predate length-bearing fingerprints.
                version = next((v for text, v in past[event].candidates
                                if len(prefix) < len(text) and text.startswith(prefix)
                                and body.startswith(text[len(prefix):])), None)
            if version is not None:
                screens.instance(right).setdefault('exclusion', dict(
                    reason='remainder', prefix=left['key'], event=event, version=version))
                homes.add(right['home'])
        return homes

    def _classify_screen(self, db, owner, source, bubbles, screens, feedback=None):
        mac = scoped_mac(db, owner)
        token = mac('chat/' + source)
        screen = screens.get(token)
        items, anchor = screen['items'], screen['anchor']
        off, legacy = LegacyExclusions(mac), LegacyExclusions(mac)
        pending = {item.get('candidate', item.get('reply')) for item in items
                   if item.get('state') == 'pending' or 'candidate' in item}
        pending.update(item['reply'] for item in items if item.get('reply')
                       and item.get('state') in ('edited', 'ai-inferred', 'ai-confirmed'))
        pending -= {None, anchor}
        closed = False
        records, originals, historical = [], [], set()
        deliveries = []
        past_records = {key: [] for key in sorted(pending)}
        past_originals = {key: [] for key in sorted(pending)}
        ref = None
        for row in db.execute("SELECT kind,digest,content,id,event_group FROM sources WHERE person_id=? "
                              "AND kind IN ('style-off-fingerprint','style-fingerprint','suggestion') ORDER BY kind,digest,id", (owner,)):
            data = json.loads(row['content'])
            if row['kind'] == 'style-fingerprint' and isinstance(data, dict) and data['anchor'] != token:
                deliveries.append(data)
            if row['kind'] == 'style-off-fingerprint':
                closed |= row['event_group'] == source
                off.archived.update({key: set(value) for key, value in data.items()})
            elif row['kind'] == 'suggestion':
                if not data.get('chat_source_id'):
                    continue
                event = mac('chat/' + data['chat_source_id'])
                if event == anchor or event in pending:
                    texts = [(raw, n) for n, version in enumerate(data.get('versions') or [data], 1)
                             for raw in version['replies']]
                    if event == anchor:
                        ref, originals = row['id'], texts
                    else:
                        past_originals[event] = texts
            elif isinstance(data, list):
                legacy.archived[row['digest']] = set(data)
            elif data['anchor'] == anchor:
                records.append(data)
            elif data['anchor'] != token and data['round'] <= screen['cutoff']:
                historical.update([data['whole'], *data['runs']])
                if data['anchor'] in pending:
                    past_records[data['anchor']].append(data)
        past = {key: ReplyMatcher(past_records[key], past_originals[key], mac) for key in sorted(pending)}
        matcher = ReplyMatcher(records, originals, mac)
        matchers = {**past, anchor: matcher}
        proof_homes = self._remember_remainders(screens, screen, bubbles, past, past_records, mac)
        evidence = feedback or screen.get('feedback', {})
        # A located edit is independent of any unanswered calendar question.
        proof_homes.update(screens.bind_edits(screen, evidence))
        if not screen.get('day'):
            if feedback:
                # Keep individually attested keys through multiple replies
                # without changing any origin until the calendar is resolved.
                if feedback.get('authored'):
                    key, = feedback['keys']
                    keys = screen.setdefault('deferred_authorship', [])
                    if key not in keys:
                        keys.append(key)
                screen['feedback'] = feedback
            # The prefix proof does not depend on a calendar day. Keep it
            # even if the original delivery is deleted before the answer.
            for home in {token, *proof_homes}:
                encoded = canonical(screens.get(home))
                if encoded != screens.raw[home]:
                    db.execute("UPDATE sources SET content=? WHERE person_id=? AND kind='style-origin' AND digest=?",
                               (encoded, owner, home))
            return {}, bool(feedback)
        self._date_breaks(screen, screen.get('boundary'))
        completions, predecessors = self._complete_pending(db, owner, screens, items, bubbles, mac, matchers)
        edge = screen['edge']
        start = edge + 1 if edge is not None else 0
        prefix = self._reply_prefix(db, owner, screens, anchor, items[0], mac) if edge == -1 else []
        sequence = [b for _, b in prefix] + bubbles[start:]
        offset = start - len(prefix)
        gaps = {i-offset for i, item in enumerate(items) if item.get('gap_after')}
        if screen.get('boundary'):
            gaps.add(screen['boundary']-1-offset)
        hits = {i+offset: hit for i, hit in matcher.sequence(sequence, gaps).items()}
        pairs, singles, whole, dated = {}, {}, {}, {}

        def remember(index, digest, number):
            index[digest] = min(number, index.get(digest, number))

        versions = {}
        # The prior delivery may predate ordered fingerprints.
        for candidate, number in matcher.candidates:
            if len(candidate) == 1:
                remember(singles, mac(candidate), screen['cutoff'])
            for j in range(len(candidate)-1):
                digest = mac(candidate[j:j+2])
                remember(pairs, digest, screen['cutoff'])
                versions.setdefault(digest, set()).add(number)
        for record in deliveries:
            number = record['round']
            if number > screen['cutoff']:
                continue
            remember(whole.setdefault(record.get('length', 0), {}), record['whole'], number)
            # Only the immediate suggestion and undated deliveries apply
            # to every day. An overlap retains its own comparison date.
            local_pairs, local_singles = pairs, singles
            if record['anchor'] != anchor and record.get('day'):
                local_pairs, local_singles = dated.setdefault(record['day'], ({}, {}))
            for digest in record.get('pairs', ()):
                remember(local_pairs, digest, number)
            if record.get('single'):
                remember(local_singles, record['whole'], number)
        breaks = {i for i, it in enumerate(items) if it.get('gap_after')}
        if screen.get('boundary'):
            breaks.add(screen['boundary']-1)
        r1, exhausted = pair_hits(bubbles, breaks, pairs, singles, mac, items, whole, dated)
        # Unordered legacy windows can only establish uncertainty (R14).
        legacy_hits = set()
        if legacy.archived:
            windows = {digest: 0 for hashes in legacy.archived.values() for digest in hashes}
            legacy_hits, limited = pair_hits(bubbles, breaks, windows, {}, mac, items,
                                            {0: dict.fromkeys(legacy.archived, 0)})
            exhausted |= limited
        explicit_keys = ()
        if evidence.get('source') == 'explicit' and (evidence.get('authored') or evidence['result'] != 'unused'):
            explicit_keys = evidence.get('keys', ())
        short_hits = Counter(match_text(bubbles[i]['text']) for i, (_, width) in hits.items()
                             if i >= 0 and not width and items[i]['key'] not in explicit_keys)
        if feedback:
            screen['feedback'] = feedback
        deferred = set(screen.pop('deferred_authorship', ()))
        results = {}
        homes = {screens.locate(token, i).storage for i in range(len(items))} - {token}
        screens.sources[token] = source
        if homes:
            for row in db.execute("SELECT id FROM sources WHERE person_id=? AND kind='chat' ORDER BY id",
                                  (owner,)):
                home = mac('chat/' + row['id'])
                if home in homes:
                    screens.sources[home] = row['id']
        for i, (item, bubble) in enumerate(zip(items, bubbles)):
            if bubble['speaker'] != '我':
                continue
            raw = bubble['text']
            body = match_text(raw)
            old = item.get('state')
            event = item.get('candidate', item.get('reply', anchor))
            if item['key'] in deferred and event == anchor:
                item['explicit'] = 'authored'
            if (item['key'] in evidence.get('keys', ()) and evidence['source'] == 'explicit'
                    and (event == anchor or evidence['result'] == 'verbatim')):
                if evidence.get('authored') and len(evidence['keys']) == 1:
                    item['explicit'] = 'authored'
                elif evidence['result'] != 'unused':
                    item['explicit'] = evidence['result']
            delivery = matchers.get(event, matcher)
            in_reply = None if edge is None else i > edge
            state, version, value = decide_origin(
                item, raw, delivery, off, closed=closed, explicit=item.get('explicit'),
                completion=completions.get(i), unresolved=item['key'] in evidence.get('unresolved', ()),
                uncertain=exhausted or i in legacy_hits or screen['uncertain'] or legacy.excluded(normalized_words(raw)),
                has_anchor=bool(anchor), in_reply=in_reply, historical=mac(body) in historical,
                hit=hits.get(i) if event == anchor else None, duplicate_short=short_hits[body] > 1)
            # The comparison scope is frozen at observation. Later suggestions
            # cannot censor an earlier original (even on a same-day retry).
            trusted = item.get('explicit') == 'authored' and state == 'self'
            prior_self = old == 'self' and item.get('cutoff', 0) < screen['cutoff']
            historical_hit = len(body) >= 3 and mac(body) in historical
            if ((i in r1 or (historical_hit and not prior_self)) and not trusted and not item.get('ambiguous')
                    and state not in ('off', 'ai-confirmed') and not closed
                    and not (len(body) < 3 and short_hits[body] > 1)):
                state, value = 'ai-inferred', ''
                if not version and item.get('reply') == anchor:
                    matching = {v for j in range(len(body)-1) for v in versions.get(mac(body[j:j+2]), ())}
                    if len(matching) == 1:
                        version = matching.pop()
                if item.get('reply'):
                    item.setdefault('candidate', item['reply'])
            edited = (item.get('explicit') == 'edited' or
                      (evidence.get('result') == 'edited' and item['key'] in evidence.get('keys', ())))
            if state == 'edited' or (edited and state == 'self' and not trusted):
                state, value = 'pending', ''
            if state == 'ai-inferred' and prior_self and i not in r1 and not item.get('explicit'):
                state, value = 'self', raw
            if state == 'self' and not trusted and (i in legacy_hits or (exhausted and not old)):
                state = 'pending'
            # An unknown reply position alone is not AI evidence (A34).
            # Calendar/start questions return before this loop.
            reason = None
            if state == 'pending' and (edited or i in completions or item.get('mixed')
                                       or i in legacy_hits or i in hits or in_reply is True):
                reason = 'edited' if edited else 'ai-pending'
            state = screens.reconcile(item, state, trusted, reason)
            if state != 'self':
                value = ''
            if old in ('pending', 'ai-inferred', 'edited') and state != old and not closed:
                screens.transitions.add(item['key'])
            if state in ('pending', 'ai-inferred') and old in ('self', 'edited'):
                item['requested'] = True
            item['state'] = state
            item['version'] = version
            kind = 'verbatim' if state.startswith('ai-') else 'learning_was_off' if state == 'off' else state
            outcome = dict(line=i+1, kind=kind, state=state)
            if anchor:
                outcome['coverage_complete'] = not exhausted and delivery.complete and delivery.budget >= 0
                if not outcome['coverage_complete']:
                    item['incomplete'] = True
            if version and ref and event == anchor and item.get('reply') == anchor:
                outcome.update(suggestion_source_id=ref, suggestion_version=version)
            sample = None
            if value:
                sample = dict(line=i, text=value, kind='self', instance=item['key'], day=item.get('day'))
            results[i] = outcome, sample
        changed = False
        by_key = {item['key']: item for item in items if 'state' in item}
        by_key.update(predecessors)
        for i, (key, bubble) in enumerate(prefix, -len(prefix)):
            if i in hits and i + hits[i][1] >= 0:
                state = 'ai-inferred'
                by_key[key] = dict(state=state, version=hits[i][0])
        for key, old_screen in screens.related(by_key, token):
            if key != token:
                for old_item in old_screen['items']:
                    updated = by_key.get(old_item['key'])
                    if updated and old_item.get('state') not in ('off', 'ai-confirmed'):
                        if old_item.get('state') in ('self', 'edited') and updated['state'] in ('pending', 'ai-inferred'):
                            old_item['requested'] = True
                        for field in ('stable', *ORIGIN_FIELDS):
                            if field in updated:
                                old_item[field] = updated[field]
            encoded = canonical(old_screen)
            if encoded != screens.raw[key]:
                changed = True
                screens.raw[key] = encoded
                db.execute("UPDATE sources SET content=? WHERE person_id=? AND kind='style-origin' AND digest=?",
                           (encoded, owner, key))
        return results, changed

    def suggestion_record(self, identifier, replies, cards, topic, round, event_group, chat_source_id):
        person_id(identifier)
        validated = suggestion_data(replies, cards, topic, round, event_group)
        event_group = validated['event_group']
        delivery = {key: validated[key] for key in ('replies', 'cards', 'topic')}
        try:
            with self.s.write('person:' + identifier) as db:
                if db.execute('SELECT 1 FROM tombstones WHERE id=?', (identifier,)).fetchone():
                    raise Error('person was deleted; suggestion not recorded')
                if not db.execute('SELECT 1 FROM people WHERE id=?', (identifier,)).fetchone():
                    raise Error('unknown person; explicit creation required')
                chat = self._owned_chat(db, identifier, chat_source_id)
                if chat is None or chat['event_group'] != event_group:
                    raise Error('suggestion requires an owned, sent chat source from the same event_group')
                digest = scoped_mac(db, identifier, 'suggestion-event')(event_group)
                existing = db.execute(
                    "SELECT id,content FROM sources WHERE COALESCE(person_id,'')=? AND kind='suggestion' "
                    "AND digest IN (?,?) ORDER BY digest,id",
                    (identifier, digest, sha(event_group)),
                ).fetchone()
                if existing:
                    data = json.loads(existing['content'])
                    if data.get('chat_source_id') not in (None, chat_source_id) or data['round'] != round:
                        raise Error('suggestion deliveries for one event must use the same chat source and round')
                    # Pre-fix records had a single delivery and no chat binding.
                    versions = data.get('versions') or [{key: data[key] for key in ('replies', 'cards', 'topic')}]
                    if delivery in versions and data.get('chat_source_id'):
                        receipt = {'source_id': existing['id'], 'duplicate': True,
                                   'version': versions.index(delivery) + 1}
                        if self._save_fingerprints(db, identifier, data):
                            return receipt
                        raise NoMemoryChange(receipt)
                else:
                    versions = []
                if db.execute("SELECT 1 FROM sources WHERE person_id=? AND kind='chat' AND sent=1 "
                              "AND (created_at,id)>(?,?) ORDER BY created_at,id LIMIT 1",
                              (identifier, chat['created_at'], chat['id'])).fetchone():
                    raise Error('record new suggestion deliveries before saving the next sent chat')
                if delivery not in versions:
                    if len(versions) >= MAX_SUGGESTION_VERSIONS:
                        raise Error(f'suggestion delivery limit reached ({MAX_SUGGESTION_VERSIONS} versions per event)')
                    versions.append(delivery)
                data = {'chat_source_id': chat_source_id, 'event_group': event_group,
                        'round': round, 'versions': versions}
                self._save_fingerprints(db, identifier, data, len(versions))
                if existing:
                    source_id = existing['id']
                    db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(data), source_id))
                else:
                    source_id = self._insert_source(db, identifier, 'suggestion', canonical(data),
                                                    digest, event_group, sent=False)
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return {'source_id': source_id, 'duplicate': False, 'version': versions.index(delivery) + 1}

    @staticmethod
    def _owned_chat(db, identifier, source_id):
        return db.execute(
            "SELECT id,created_at,event_group,content FROM sources WHERE id=? AND person_id=? AND kind='chat' AND sent=1",
            (source_id, identifier),
        ).fetchone()

    @classmethod
    def _latest_suggestion(cls, db, identifier, before=None):
        rows = db.execute(
            "SELECT id,content,created_at FROM sources WHERE COALESCE(person_id,'')=? "
            "AND kind='suggestion' AND sent=0 AND (? IS NULL OR (created_at,id)<(?,?)) ORDER BY created_at DESC,id DESC",
            (identifier, before and before[0], *(before or (None, None))),
        )
        for row in rows:
            data = json.loads(row['content'])
            origin = cls._owned_chat(db, identifier, data.get('chat_source_id'))
            if origin and (before is None or (origin['created_at'], origin['id']) < before):
                return row, data
        return None

    @staticmethod
    def _feedback_result(db, identifier, suggestion_source_id):
        return db.execute(
            "SELECT id,content FROM sources WHERE COALESCE(person_id,'')=? AND kind='suggestion-result' AND digest=?",
            (identifier, sha(suggestion_source_id)),
        ).fetchone()

    def last_suggestion(self, identifier):
        suggestion = self._latest_suggestion(self.s.db, identifier)
        if suggestion is None:
            return None
        row, data = suggestion
        return dict(data, source_id=row['id'],
                    feedback_recorded=self._feedback_result(self.s.db, identifier, row['id']) is not None)

    def style_switches(self, global_config=None):
        if global_config is None:
            global_config = self.s.get_config('global')
        return dict({key: global_config.get(key, default) for key, default in STYLE_DEFAULTS.items()},
                    notice_shown=bool(self.s.revision(NOTICE_SCOPE)))

    @staticmethod
    def _style_samples(db):
        rows = db.execute("SELECT id,content,event_group FROM sources "
                          "WHERE person_id='SELF' AND kind='style-sample' AND sent=1 ORDER BY digest,id")
        samples = {row['id']: dict(json.loads(row['content']), event_group=row['event_group']) for row in rows}

        # Line-only rows remain available to deletion and reset. Never
        # reconstruct their identity, date or support from overlapping crops.
        macs = {}
        for sample in samples.values():
            owner = sample['person_id']
            if not any(m.get('instance') and m.get('day') for m in sample['messages']):
                for m in sample['messages']:
                    m['support'] = []
                continue
            if owner not in macs:
                macs[owner] = scoped_mac(db, owner)
            token = macs[owner]('chat/' + sample['chat_source_id'])
            row = Memory._find_source(db, owner, 'style-origin', token)
            items = json.loads(row['content'])['items'] if row else []
            for msg in sample['messages']:
                line = msg['line']
                if (not msg.get('instance') or not msg.get('day') or not 0 <= line < len(items)
                        or items[line]['key'] != msg['instance'] or items[line].get('day') != msg['day']):
                    msg.pop('day', None)
                    msg['support'] = []
        return samples

    @staticmethod
    def _style_claims(db):
        return db.execute("SELECT id,content,confidence,status FROM claims WHERE person_id='SELF' AND reason=? ORDER BY content,id",
                          (STYLE_REASON,)).fetchall()

    def voice_style(self, identifier, *, global_config=None, person_config=None):
        samples = self._style_samples(self.s.db)
        stats = sample_stats(samples.values())
        ready = style_ready(stats)
        if person_config is None:
            person_config = self.s.get_config(identifier) if identifier not in (None, 'SELF') else {}
        tuning = person_config.get('style_tuning', {}) if identifier not in (None, 'SELF') else {}
        descriptions = {}
        active = {}
        for claim in self._style_claims(self.s.db):
            key = STYLE_LABELS[claim_label(claim['content'])]
            descriptions[key] = claim['content'].partition(']')[2].strip()
            if ready and style_ready(sample_stats(self._style_evidence(self.s.db, samples, claim['id']))):
                active[key] = descriptions[key]
        tuning = tuning if isinstance(tuning, dict) else {}
        deltas = {key: value for key, value in tuning.items()
                  if key in STYLE_FIELDS and isinstance(value, str) and value != descriptions.get(key)}
        return {**self.style_switches(global_config), 'samples': stats, 'ready': ready,
                'global': active, 'style_tuning': deltas}

    @staticmethod
    def _style_ops(ops):
        ops = [] if ops is None else ops
        if not isinstance(ops, list) or len(ops) > len(STYLE_FIELDS):
            raise Error('style ops must list up to five field updates')
        updates = {}
        for op in ops:
            if not isinstance(op, dict) or 'content' not in op or set(op) - {'content', 'source_refs'}:
                raise Error('a style op requires content and may name supporting sample IDs')
            content = text(op['content'], STYLE_DESCRIPTION_LIMIT + 16)
            label = claim_label(content)
            if label not in STYLE_LABELS or label in updates:
                raise Error('style ops must use distinct SELF style field labels')
            description = text(content.partition(']')[2].strip(), STYLE_DESCRIPTION_LIMIT)
            refs = op.get('source_refs', [])
            if (not isinstance(refs, list) or len(refs) > MAX_SOURCE_REFS
                    or any(not isinstance(ref, str) for ref in refs)):
                raise Error('style source_refs must list supporting sample IDs')
            updates[label] = (f"[{label}] {' '.join(description.split())}", refs)
        return updates

    def _write_style_ops(self, db, updates, sample_ids, samples, selected, screens, mac):
        existing = {claim_label(row['content']): row for row in self._style_claims(db)}
        changed = False
        for label, (content, sources) in sorted(updates.items()):
            if set(sources) - samples.keys():
                raise Error('style evidence must refer to saved SELF style samples')
            previous = existing.get(label)
            unchanged = False
            refs = {*sample_ids, *sources}
            if previous and previous['content'] == content:
                historical = {row[0] for row in db.execute('SELECT source_id FROM claim_sources WHERE claim_id=? ORDER BY source_id',
                                                           (previous['id'],))}
                unchanged = refs <= historical
                refs.update(historical & samples.keys())
            else:
                # Adopt an identical older manual entry without treating its old raw sources as style evidence.
                identical = db.execute("SELECT id FROM claims WHERE person_id='SELF' AND content=?", (content,)).fetchone()
                if identical:
                    if previous:
                        db.execute('DELETE FROM claims WHERE id=?', (previous['id'],))
                    previous = identical
            if unchanged:
                cid = previous['id']
            else:
                cid = self._write_claim(db, 'SELF', previous['id'] if previous else None, content, refs,
                                        'fact', 'low', STYLE_REASON, 'pending')
                changed = True
            reset = previous and 'content' in previous.keys() and previous['content'] != content
            for sid, sample in samples.items():
                if not reset and sid not in refs:
                    continue
                dirty = False
                for msg in sample['messages']:
                    support = set(msg.get('support', ()))
                    if reset:
                        support.discard(cid)
                    if msg.get('instance') and msg.get('day') and msg['kind'] == 'self' and (sid in sources or
                            (sid in sample_ids and screens.sample_key(mac, sample, msg) in selected)):
                        support.add(cid)
                    if sorted(support) != msg.get('support', []):
                        msg['support'] = sorted(support)
                        dirty = True
                if dirty:
                    self._store_sample(db, sid, sample)
                    changed = True
        return changed

    @staticmethod
    def _store_sample(db, sid, sample):
        payload = {k: v for k, v in sample.items() if k != 'event_group'}
        db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(payload), sid))

    @staticmethod
    def _style_evidence(db, samples, claim_id):
        evidence = []
        for row in db.execute('SELECT source_id FROM claim_sources WHERE claim_id=? ORDER BY source_id',
                              (claim_id,)):
            sample = samples.get(row[0])
            if sample:
                messages = [m for m in sample['messages'] if m.get('instance') and m.get('day') and claim_id in m.get('support', ())
                            and m['kind'] == 'self']
                if messages:
                    evidence.append(dict(sample, messages=messages, ref=row[0]))
        return evidence

    def _refresh_style_claims(self, db, samples):
        removed = []
        for claim in self._style_claims(db):
            surviving = self._style_evidence(db, samples, claim['id'])
            if not surviving:
                db.execute('DELETE FROM claims WHERE id=?', (claim['id'],))
                removed.append(claim['id'])
                continue
            refs = {sample['ref'] for sample in surviving}
            stale = [r[0] for r in db.execute('SELECT source_id FROM claim_sources WHERE claim_id=?',
                                              (claim['id'],)) if r[0] not in refs]
            for ref in stale:
                db.execute('DELETE FROM claim_sources WHERE claim_id=? AND source_id=?', (claim['id'], ref))
            ready = style_ready(sample_stats(surviving))
            confidence, status = ('medium', 'active') if ready else ('low', 'pending')
            if (confidence, status) != (claim['confidence'], claim['status']):
                db.execute('UPDATE claims SET confidence=?,status=?,updated_at=? WHERE id=?',
                           (confidence, status, now(), claim['id']))
        return removed

    def _first_notice(self):
        switches = self.style_switches()
        if switches['style_learning'] and switches['style_learning_notice'] and not switches['notice_shown']:
            self.s.advance_revision(NOTICE_SCOPE)
            return True
        return False

    def _write_samples(self, db, owner, samples, source, results, screens, selected=()):
        """Single admission point for replacements, restorations and explicit selections."""
        # Only admitted entries may reach either an occupied slot or a new row.
        mac = scoped_mac(db, owner)
        token = mac('chat/' + source)
        current = screens.get(token)['items']
        for i, (outcome, message) in results.items():
            if message:
                state = screens.admission_state(current[i])
                if state != 'self':
                    kind = 'verbatim' if state.startswith('ai-') else 'learning_was_off' if state == 'off' else state
                    results[i] = (dict(outcome, state=state, kind=kind), None)
        admitted = results if self.style_switches()['style_learning'] else {}
        by_key = {current[i]['key']: pair for i, pair in results.items()}
        changed, removed = False, set()
        gained_body = False
        claims = {r['id']: mac(r['content']) for r in self._style_claims(db)}
        homes = {it['key']: screens.locate(token, i).home for i, it in enumerate(current)}
        dirty = set()
        for sid, sample in list(samples.items()):
            if sample['person_id'] != owner:
                continue
            kept = []
            for msg in sample['messages']:
                line = msg['line']
                key = screens.sample_key(mac, sample, msg)
                if not msg.get('day') or key not in by_key:
                    kept.append(msg)
                    continue
                outcome, replacement = by_key[key]
                if outcome['state'] in ('pending', 'ai-inferred') and msg.get('support'):
                    home = homes[key]
                    screen = screens.get(home)
                    screen.setdefault('suspended', {})[key] = dict(
                        body=mac(msg['text']), claims={c: claims[c] for c in msg['support'] if c in claims})
                    dirty.add(home)
                if replacement and not admitted:
                    # A correction may retract a body while disabled. Never substitute
                    # a different body, even in an already occupied punctuation slot.
                    if (msg['kind'], msg['text']) == (replacement['kind'], replacement['text']):
                        kept.append(msg)
                    continue
                if replacement:
                    gained_body |= msg['kind'] == 'punctuation' and replacement['kind'] in ('self', 'edited')
                    updated = dict(replacement, line=line, support=[])
                    if 'instance' in msg:
                        updated['instance'] = key
                    if msg['text'] == updated['text'] and msg['kind'] == updated['kind']:
                        updated['support'] = msg.get('support', [])
                    kept.append(updated)
            if kept == sample['messages']:
                continue
            changed = True
            if kept:
                sample['messages'] = kept
                self._store_sample(db, sid, sample)
            else:
                db.execute('DELETE FROM sources WHERE id=?', (sid,))
                del samples[sid]
                removed.add(sid)
        # Corrections can restore a previously requested instance even if
        # there was no text row to replace (pending / short AI inference).
        restored = []
        for i, (outcome, message) in results.items():
            key = current[i]['key']
            home = homes[key]
            proofs = screens.get(home).get('suspended', {})
            if outcome['state'] in ('off', 'ai-confirmed') and key in proofs:
                del proofs[key]
                dirty.add(home)
            elif i in admitted and message and current[i].get('requested') and (
                    key in screens.transitions or key in proofs):
                restored.append(i)
        if restored:
            saved, evidence = self._save_selected(db, owner, source, screens, samples, admitted, restored)
            changed |= saved
            gained_body |= bool(saved and evidence)
            # Only consume a proof after finding the actual saved body. Index
            # by instance, since several restored lines can share one sample.
            restored_keys = {current[i]['key'] for i in restored}
            for sid in evidence:
                sample = samples[sid]
                for message in sample['messages']:
                    key = screens.sample_key(mac, sample, message)
                    if key not in restored_keys or message['kind'] not in ('self', 'edited'):
                        continue
                    home = homes[key]
                    prior = screens.get(home).get('suspended', {}).pop(key, None)
                    if not prior:
                        continue
                    dirty.add(home)
                    changed = True
                    if mac(message['text']) != prior['body']:
                        continue
                    refs = {c for c, digest in prior['claims'].items() if claims.get(c) == digest}
                    message['support'] = sorted(set(message['support']) | refs)
                    self._store_sample(db, sid, sample)
                    db.executemany('INSERT OR IGNORE INTO claim_sources VALUES(?,?)',
                                   [(c, sid) for c in sorted(refs)])
        for home in dirty:
            db.execute("UPDATE sources SET content=? WHERE person_id=? AND kind='style-origin' AND digest=?",
                       (canonical(screens.get(home)), owner, home))
        if changed:
            self._refresh_style_claims(db, samples)
        if gained_body:
            self._first_notice()
        saved, evidence = False, []
        if admitted and selected:
            saved, evidence = self._save_selected(db, owner, source, screens, samples, admitted, selected)
        return changed, removed, saved, evidence

    def _save_selected(self, db, owner, source, screens, samples, results, requested):
        """Store an instance on its original chat, even when the wider crop is processed first."""
        mac = scoped_mac(db, owner)
        token = mac('chat/' + source)
        seen = {screens.sample_key(mac, sample, m): sid
                for sid, sample in samples.items() if sample['person_id'] == owner for m in sample['messages'] if m.get('day')}
        additions, evidence = {}, set()
        screen = screens.get(token)
        for i in requested:
            outcome, message = results[i]
            key, home, storage, line, event = screens.locate(token, i)
            sid = seen.get(key)
            if sid:
                if samples[sid]['chat_source_id'] != source or home != token:
                    outcome['duplicate'] = True
                if (outcome['state'] == 'self' and home == token and screen.get('start') is not None
                        and i >= screen['start']):
                    evidence.add(sid)
                continue
            if not message or not message.get('day'):
                continue
            if not screen['items'][i].get('requested') and (
                    screen.get('start') is None or i < screen['start'] or home != token):
                continue
            target = source if storage == token else screens.sources.get(storage)
            if target is None or line is None:
                continue
            additions.setdefault((target, home, event), {})[line] = dict(message, line=line)

        changed = False
        for (target, home, event), entries in sorted(additions.items()):
            digest = sha(target) if event is None else sha(canonical([target, home]))
            existing = self._find_source(db, 'SELF', 'style-sample', digest)
            sid = existing[0] if existing else None
            if event is not None and not sid:
                # An active sibling may already have moved with its old source
                # digest. Rejoin it just as if confirmation preceded deletion.
                sid = next((ref for ref, sample in samples.items()
                            if sample['chat_source_id'] == target and sample['event_group'] == event
                            and any(screens.locate(mac('chat/' + target), m['line']).home == home
                                    for m in sample['messages'])), None)
            if sid and not all(m.get('instance') and m.get('day') for m in samples[sid]['messages']):
                digest = sha(canonical(['dated', target, home]))
                existing = self._find_source(db, 'SELF', 'style-sample', digest)
                sid = existing[0] if existing else None
            old = samples[sid]['messages'] if sid else []
            by_line = {m['line']: m for m in old}
            for line, entry in entries.items():
                entry['support'] = by_line.get(line, {}).get('support', [])
            by_line.update(entries)
            kept = [by_line[i] for i in sorted(by_line)]
            payload = dict(chat_source_id=target, person_id=owner, messages=kept)
            if sid:
                if kept != old:
                    samples[sid]['messages'] = kept
                    self._store_sample(db, sid, samples[sid])
            else:
                if db.execute("SELECT 1 FROM tombstones WHERE id='SELF'").fetchone():
                    raise Error('SELF was deleted; explicit recreation is required')
                db.execute("INSERT OR IGNORE INTO people VALUES('SELF', '[]')")
                group = event if event is not None else self._owned_chat(db, owner, target)['event_group']
                sid = self._insert_source(db, 'SELF', 'style-sample', canonical(payload), digest, group)
                samples[sid] = dict(payload, event_group=group)
            changed |= kept != old
            if any(m['kind'] != 'punctuation' for m in entries.values()):
                evidence.add(sid)
        return changed, sorted(evidence, key=lambda sid: (samples[sid]['chat_source_id'] != source,
                                                         samples[sid]['chat_source_id']))

    def style_update(self, chat_source_id, messages, ops=None, tuning=None, new_start=None, chat_date=None):
        chat_source_id = text(chat_source_id, 80)
        try:
            with self.s.write('person:SELF') as db:
                chat = db.execute("SELECT person_id,content,digest,event_group FROM sources "
                                  "WHERE id=? AND kind='chat' AND sent=1 AND person_id<>'SELF'",
                                  (chat_source_id,)).fetchone()
                if chat is None:
                    raise Error('style-update needs a saved one-to-one private chat with a person')
                owner = chat['person_id']
                switches = self.style_switches()
                blocked = db.execute("SELECT 1 FROM sources WHERE person_id=? AND kind='style-off-fingerprint' "
                                     "AND event_group=?", (owner, chat_source_id)).fetchone()
                if not blocked and not switches['style_learning']:
                    raise StyleLearningDisabled('风格学习已关闭，未保存样本。可随时说“开启风格学习”。')
                samples = self._style_samples(db)
                if blocked:
                    # Check key integrity even when no sampling is allowed.
                    voice_key(db)
                    stats = sample_stats(samples.values())
                    raise NoMemoryChange(dict(status='learning_was_off_not_sampled', sample_source_id=None,
                                              messages=[], suggestion_source_id=None, samples=stats,
                                              ready=style_ready(stats), show_notice=False, removed_source_refs=[]))
                updates = self._style_ops(ops)
                if tuning is not None:
                    validate_configuration({'style_tuning': tuning}, scope=owner)
                refs = {ref for _, sources in updates.values() for ref in sources}
                if refs - samples.keys():
                    raise Error('style evidence must refer to saved SELF style samples')
                stats = sample_stats(samples.values())
                receipt = {'sample_source_id': None, 'messages': [], 'suggestion_source_id': None,
                           'samples': stats, 'ready': style_ready(stats), 'show_notice': False,
                           'removed_source_refs': []}
                if not chat['digest'].startswith('bubbles:'):
                    receipt['status'] = 'legacy_transcript_not_sampled'
                    raise NoMemoryChange(receipt)
                transcript = json.loads(chat['content'])
                bubbles = transcript['bubbles']
                screens = self._origins(db, owner)
                mac = scoped_mac(db, owner)
                token = mac('chat/' + chat_source_id)
                if token not in screens.raw or 'submitted_on' not in transcript:
                    receipt['status'] = 'legacy_transcript_not_sampled'
                    raise NoMemoryChange(receipt)
                requested = verified_messages(bubbles, messages, TRANSCRIPT_LIMIT)
                screen = screens.get(token)
                if new_start is not None and (type(new_start) is not int or not 1 <= new_start <= len(bubbles)):
                    raise Error('new_start must locate a message, counting from 1')
                if screen.get('rejected_start') or (new_start and new_start-1 < screen.get('floor', 0)):
                    receipt['rejected_start'] = True
                if chat_date is not None:
                    day = iso_day(chat_date)
                    if day > screen['submitted']:
                        raise Error('chat_date cannot follow submission')
                    if screen.get('day') and day != screen['day'] and (screen.get('dated') or
                            any(it.get('requested') for it in screen['items']) or
                            any(s['chat_source_id'] == chat_source_id for s in samples.values())):
                        raise Error('chat_date conflicts with existing evidence')
                    unresolved = not screen.get('day')
                    replace_day = not screen.get('dated') or unresolved
                    screen.update(day=day, dated=True)
                    for it in screen['items']:
                        if replace_day and (not it.get('aligned') or not it.get('day')):
                            # A wider dated crop may have resolved this ID while
                            # the question was outstanding. Never re-date it.
                            if unresolved and it.get('state') and it.get('day') not in (None, day):
                                raise Error('chat_date conflicts with existing evidence')
                            it['day'] = day
                if screen.get('day') and screen.get('start') is None:
                    floor = screen.get('floor', screen.get('boundary') or 0)
                    if new_start is not None or floor:
                        screen['start'] = max((new_start or 1)-1, floor)
                if screen.get('start') is None:
                    receipt['status'] = 'unknown_start'
                    if screen.get('asked'):
                        raise NoMemoryChange(receipt)
                    screen['asked'] = True
                    db.execute("UPDATE sources SET content=? WHERE person_id=? AND kind='style-origin' AND digest=?",
                               (canonical(screen), owner, token))
                    receipt['question'] = ('新对话从哪句开始' if screen.get('day') else '新对话是哪一天、从哪句开始')
                    return receipt
                for index in requested:
                    item = screen['items'][index]
                    if index >= screen['start'] and item.get('home') == token and item.get('state') in ('pending', 'ai-inferred'):
                        item['requested'] = True
                results, recorded = self._classify_screen(db, owner, chat_source_id, bubbles, screens)
                pruned, removed, changed, evidence = self._write_samples(
                    db, owner, samples, chat_source_id, results, screens, requested)
                updates = {label: (content, [ref for ref in sources if ref not in removed])
                           for label, (content, sources) in updates.items()}
                stats = sample_stats(samples.values())
                receipt.update(samples=stats, ready=style_ready(stats), removed_source_refs=sorted(refs & removed))
                receipt['messages'] = [results[i][0] for i in requested]
                refs = {m['suggestion_source_id'] for m in receipt['messages'] if 'suggestion_source_id' in m}
                if len(refs) == 1:
                    receipt['suggestion_source_id'] = refs.pop()
                receipt['show_notice'] = not switches['notice_shown'] and bool(self.s.revision(NOTICE_SCOPE))
                if not evidence:
                    if pruned or recorded or changed:
                        return receipt
                    raise NoMemoryChange(receipt)
                sample_id = evidence[0]
                claims_changed = self._write_style_ops(
                    db, updates, evidence, samples,
                    {screens.locate(token, i).key for i in requested if results[i][1]}, screens, mac)
                # A retry can also repair a pre-upgrade, order-dependent status.
                before_refresh = db.total_changes
                self._refresh_style_claims(db, samples)
                claims_changed |= db.total_changes != before_refresh
                tuning_changed = False
                if tuning is not None:
                    current = self.s.get_config(owner).get('style_tuning', {})
                    merged = self.s.patch_configuration(db, owner, {'style_tuning': tuning})
                    if current != merged['style_tuning']:
                        self.s.advance_revision('config:' + owner)
                        tuning_changed = True
                show_notice = receipt['show_notice'] or self._first_notice()
                stats = sample_stats(samples.values())
                receipt.update(sample_source_id=sample_id, samples=stats, ready=style_ready(stats),
                               show_notice=show_notice)
                if not (recorded or pruned or changed or claims_changed or tuning_changed or show_notice):
                    raise NoMemoryChange(receipt)
        except NoMemoryChange as unchanged:
            return unchanged.receipt
        return receipt

    def style_reset(self):
        with self.s.write('person:SELF') as db:
            removed = db.executemany("DELETE FROM claims WHERE person_id='SELF' AND content LIKE ?",
                                     ((f'[{label}]%',) for label in STYLE_DIMENSIONS)).rowcount
            samples = db.execute("DELETE FROM sources WHERE person_id='SELF' AND kind='style-sample'").rowcount
            for row in db.execute("SELECT id,content FROM sources WHERE kind='style-origin' "
                                  "AND (content LIKE '%requested%' OR content LIKE '%suspended%') ORDER BY id").fetchall():
                screen = json.loads(row['content'])
                screen.pop('suspended', None)
                for item in screen['items']:
                    item.pop('requested', None)
                db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(screen), row['id']))
            configs = db.execute("SELECT scope,data FROM config WHERE typeof(scope)='text' "
                                 "AND scope NOT IN ('SELF','global')").fetchall()
            for row in configs:
                if json.loads(row['data']).get('style_tuning'):
                    self.s.patch_configuration(db, row['scope'], {'style_tuning': {}})
                    self.s.advance_revision('config:' + row['scope'])
        return {'reset': True, 'claims_removed': removed, 'samples_removed': samples}

    def _feedback_origins(self, db, owner, source, sent_reply, sent_lines, result, explicit, version, authored):
        chat = db.execute('SELECT content,digest FROM sources WHERE id=?', (source,)).fetchone()
        if not chat['digest'].startswith('bubbles:'):
            if authored:
                raise Error('authorship requires one structured message')
            if sent_lines is not None:
                raise Error('sent_lines requires structured bubbles')
            return False
        transcript = json.loads(chat['content'])
        bubbles = transcript['bubbles']
        screens = self._origins(db, owner)
        token = scoped_mac(db, owner)('chat/' + source)
        if token not in screens.raw or 'submitted_on' not in transcript:
            if authored:
                raise Error('authorship requires a current message instance')
            return False
        screen = screens.get(token)
        matches = feedback_positions(bubbles, sent_reply, sent_lines)
        items = screen['items']
        if screen['edge'] is not None:
            matches = [lines for lines in matches if lines[0]-1 > screen['edge']]
            if sent_lines is not None and not matches:
                raise Error('sent_lines must follow the bound conversation')
        keys = [items[i-1]['key'] for i in matches[0]] if len(matches) == 1 else []
        uncertain = [] if keys else [items[i-1]['key'] for group in matches for i in group]
        if not matches and result in USED_RESULTS:
            uncertain = [item['key'] for item in items if item.get('reply') == screen['anchor']]
        if uncertain:
            mac = scoped_mac(db, owner)
            protected = {screens.sample_key(mac, sample, m) for sample in self._style_samples(db).values()
                         if sample['person_id'] == owner for m in sample['messages'] if m.get('day')}
            uncertain = [key for key in uncertain if key not in protected]
        if authored and (len(keys) != 1 or items[matches[0][0]-1].get('ambiguous')):
            raise Error('authorship requires a uniquely located sent reply')
        evidence = dict(authored=authored, source='explicit' if explicit else 'auto', result=result, keys=keys,
                        unresolved=uncertain, version=version)
        prior = screen.get('feedback')
        if prior and prior['source'] == 'explicit' and (not explicit or prior['keys']):
            separate = authored and prior['result'] == 'unused' and prior['keys'] != keys
            if explicit and keys and prior['keys'] != keys and not separate:
                raise Error('feedback already identifies a different instance')
            if not separate and not (authored and not prior.get('authored') and prior['result'] == 'unused'):
                return False
        if prior == evidence:
            return False
        results, changed = self._classify_screen(db, owner, source, bubbles, screens, evidence)
        if not results:
            return changed
        corrected, _, _, _ = self._write_samples(db, owner, self._style_samples(db), source, results, screens)
        if corrected:
            self.s.advance_revision('person:SELF')
        if changed and explicit and keys and prior and prior['source'] == 'auto':
            return 'upgrade'
        return changed

    def _feedback_snapshot(self, db, owner):
        """Capture both visible wording and supporting evidence for a correction."""
        events = self._reaction_events(db, owner)
        snapshot = {}
        for claim in self._feedback_claims(db, owner):
            content = claim['content']
            match = REACTION_CLAIM.fullmatch(content)
            if not match and not content.startswith('[待核实] [V'):
                continue
            refs = frozenset(row[0] for row in db.execute(
                'SELECT source_id FROM claim_sources WHERE claim_id=? ORDER BY source_id', (claim['id'],)))
            count = len(events.get(match.groups(), {})) if match else len(refs)
            snapshot[claim['id']] = (content, count, refs, claim['status'])
        return snapshot

    @staticmethod
    def _feedback_changes(before, after):
        changes = []
        for key, old in before.items():
            if key not in after:
                changes.append('撤回 ' + old[0])
            elif after[key] != old:
                new = after[key]
                wording = old[0] if old[0] == new[0] else f'{old[0]} → {new[0]}'
                changes.append(f'更新 {wording}（证据 {old[1]} → {new[1]}）')
        changes.extend('新增 ' + entry[0] for key, entry in after.items() if key not in before)
        return changes

    def feedback_record(self, identifier, chat_source_id, suggestion_source_id, result=None,
                        sent_reply=None, reaction=None, cards=None, category=None, suggestion_version=None,
                        sent_lines=None, authored=False):
        if type(authored) is not bool or (authored and (result != 'unused' or not sent_reply)):
            raise Error('authored requires explicit unused feedback and sent_reply')
        if authored and ((isinstance(sent_reply, list) and len(sent_reply) != 1)
                         or (sent_lines is not None and (not isinstance(sent_lines, list) or len(sent_lines) != 1))):
            raise Error('authorship requires exactly one message')
        explicit = result is not None
        person_id(identifier)
        if result is not None and (not isinstance(result, str) or result not in RESULTS):
            raise Error('feedback result must be verbatim, edited, unused or unknown')
        if result == 'unknown' or (result is None and sent_reply is None):
            return {'result': 'unknown', 'recorded': False}
        try:
            with self.s.write('person:' + identifier) as db:
                chat = self._owned_chat(db, identifier, chat_source_id)
                if not chat:
                    raise Error('feedback requires an owned, sent chat source')
                suggestion = self._latest_suggestion(db, identifier, before=(chat['created_at'], chat['id']))
                if suggestion is None or suggestion[0]['id'] != suggestion_source_id:
                    raise Error('feedback requires this person’s latest suggestion bound to an earlier chat')
                row, data = suggestion
                if data['event_group'] == chat['event_group']:
                    raise Error('feedback requires a different event_group from the suggestion’s chat')
                versions = data['versions']
                version, inferred = match_suggestion(versions, sent_reply)
                if result == 'verbatim' and inferred != 'verbatim':
                    raise Error('verbatim feedback requires sent_reply to match a delivered reply after normalization')
                result = result or inferred
                if result == 'unknown':
                    raise NoMemoryChange({'result': result, 'recorded': False})
                if version is None and suggestion_version is None and len(versions) == 1:
                    version = 1
                if suggestion_version is not None:
                    # An explicit non-use report can identify a different version
                    # from the one that most closely resembles the sent text.
                    if not (explicit and result == 'unused') and version is not None and suggestion_version != version:
                        raise Error('suggestion_version must match the closest delivery when sent_reply is supplied')
                    version = suggestion_version
                if type(version) is not int or not 1 <= version <= len(versions):
                    raise Error('provide sent_reply or the matching 1-based suggestion_version')
                delivered_cards = versions[version - 1]['cards']
                selected = set(delivered_cards if cards is None else card_ids(cards))
                if selected - set(delivered_cards):
                    raise Error('feedback cards must come from the matching delivery')
                cards = [card for card in delivered_cards if card in selected]
                if result in USED_RESULTS and cards:
                    if category not in REACTION_CATEGORIES:
                        raise Error('card feedback needs a valid reaction category')
                    reaction = reaction_text(reaction)
                else:
                    category = reaction = None
                payload = {
                    'result': result, 'cards': cards, 'category': category, 'reaction': reaction, 'suggestion_version': version,
                    'suggestion_source_id': suggestion_source_id, 'chat_source_id': chat_source_id,
                    'event_group': chat['event_group'],
                }
                previous = self._feedback_result(db, identifier, suggestion_source_id)
                notice_before = self.s.revision(NOTICE_SCOPE)
                strengthened = self._feedback_origins(db, identifier, chat_source_id, sent_reply,
                                                      sent_lines, result, explicit, version, authored)
                pending_cards = cards
                before = None
                if previous:
                    prior = json.loads(previous['content'])
                    warnings = prior.pop('warnings', [])
                    pending_cards = prior.pop('skipped_cards', [])
                    if prior != payload:
                        if (strengthened != 'upgrade' or prior['chat_source_id'] != chat_source_id
                                or prior['result'] == result):
                            raise Error('this suggestion already has a different recorded result')
                        before = self._feedback_snapshot(db, identifier)
                        # Replace an automatic observation in place. Rebuild affected card evidence.
                        db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(payload), previous['id']))
                        _, _, removed = self._rebuild_deleted_reactions(db, [], identifier, self._reaction_keys(prior))
                        db.executemany('DELETE FROM claims WHERE id=?', [(r['id'],) for r in removed])
                        pending_cards = cards
                    if not pending_cards and not strengthened:
                        raise NoMemoryChange(dict(result=result, recorded=True, duplicate=True, changes=[],
                                                  suggestion_version=version, cards=cards, warnings=warnings,
                                                  skipped_cards=[]))
                else:
                    result_id = self._insert_source(
                        db, identifier, 'suggestion-result', canonical(payload), sha(suggestion_source_id),
                        f'{suggestion_source_id}:{chat_source_id}', sent=False,
                    )
                self._clean_legacy_claims(db, identifier)
                changes = []
                warnings = set()
                skipped_cards = []
                observations = self._reaction_events(db, identifier) if result in USED_RESULTS and pending_cards else {}
                if result in USED_RESULTS:
                    for card in pending_cards:
                        key = (card, category)
                        change = self._write_feedback_reaction(
                            db, identifier, key, observations[key], reuse_same_card=previous is None,
                        )
                        if change is None:
                            skipped_cards.append(card)
                            warnings.add('反应栏已满，未新增条目')
                        else:
                            changes.append(change)
                affected_cards = set(pending_cards) if result == 'unused' else set()
                if before is not None:
                    affected_cards.update(prior['cards'])
                for card in sorted(affected_cards):
                    self._refresh_unused(db, identifier, card, changes, warnings, skipped_cards)
                if before is not None:
                    changes = self._feedback_changes(before, self._feedback_snapshot(db, identifier))
                receipt = dict(result=result, recorded=True, duplicate=previous is not None and not strengthened,
                               changes=changes,
                               suggestion_version=version, cards=cards, warnings=sorted(warnings),
                               skipped_cards=skipped_cards)
                if self.s.revision(NOTICE_SCOPE) != notice_before:
                    receipt['show_notice'] = True
                if previous and not changes and not strengthened:
                    raise NoMemoryChange(receipt)
                payload.update(warnings=receipt['warnings'], skipped_cards=skipped_cards)
                db.execute('UPDATE sources SET content=? WHERE id=?',
                           (canonical(payload), previous['id'] if previous else result_id))
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return receipt

    def _refresh_unused(self, db, identifier, card, changes, warnings, skipped_cards, *, existing_only=False):
        """Keep the newest still-supported pair, even after an older result changes."""
        content = f'[待核实] [{card}] 本人连续两次未采用，核对该卡的适用场景'
        claim = self._claim_by_content(db, identifier, content)
        if (existing_only and not claim) or (claim and claim['reason'] != 'hypothesis'):
            return
        previous = None
        for item in db.execute(
                "SELECT id,content FROM sources WHERE person_id=? AND kind='suggestion' "
                "AND sent=0 ORDER BY created_at DESC,id DESC", (identifier,)):
            if not any(card in v['cards'] for v in json.loads(item['content']).get('versions', ())):
                continue
            row = self._feedback_result(db, identifier, item['id'])
            outcome = json.loads(row['content']) if row else {}
            if outcome.get('result') != 'unused' or card not in outcome['cards']:
                previous = None
                continue
            if previous and previous['event_group'] != outcome['event_group']:
                refs = {previous['chat_source_id'], outcome['chat_source_id']}
                if claim:
                    current = {r[0] for r in db.execute(
                        'SELECT source_id FROM claim_sources WHERE claim_id=? ORDER BY source_id', (claim['id'],))}
                    if current == refs:
                        return
                elif not self._feedback_has_room(self._feedback_claims(db, identifier), '待核实'):
                    warnings.add('待核实栏已满，未新增条目')
                    skipped_cards.append(card)
                    return
                self._write_claim(db, identifier, claim['id'] if claim else None, content, refs,
                                  'inference', 'low', 'hypothesis', 'pending')
                changes.append(content)
                return
            previous = outcome
        if claim:
            db.execute('DELETE FROM claims WHERE id=?', (claim['id'],))

    @staticmethod
    def _feedback_claims(db, identifier):
        return db.execute(
            f'SELECT c.id,c.content,c.status FROM claims c WHERE c.person_id=? AND {VALID_CLAIM_SQL} '
            'ORDER BY c.updated_at,c.id', (identifier,),
        ).fetchall()

    @staticmethod
    def _feedback_has_room(claims, dimension):
        count = sum(claim_dimension(claim['content']) == dimension and claim['status'] in {'active', 'pending'}
                    for claim in claims)
        return len(claims) < MAX_CLAIMS and count < DIMENSION_LIMITS[dimension]

    def _write_feedback_reaction(self, db, identifier, key, events, *, reuse_same_card):
        claims = self._feedback_claims(db, identifier)
        keyed = [(match.groups(), claim) for claim in claims
                 if (match := REACTION_CLAIM.fullmatch(claim['content']))]
        matching = [claim for claim_key, claim in keyed if claim_key == key]
        live = {'active', 'pending'}
        if not any(claim['status'] in live for claim in matching) and not self._feedback_has_room(claims, '反应'):
            if matching or not reuse_same_card:
                return None
            replacement = next((claim for claim_key, claim in keyed
                                if claim_key[0] == key[0] and claim['status'] in live), None)
            if replacement is None:
                return None
            matching = [replacement]
        return self._save_feedback_reaction(db, identifier, key, events, matching)

    def _save_feedback_reaction(self, db, identifier, key, events, matching, status='active'):
        card, category = key
        newly_observed = next(iter(events.values()))
        content = f"[反应] [{card}] {category}：{newly_observed['reaction']}"
        existing = matching[0]['id'] if matching else None
        db.executemany('DELETE FROM claims WHERE id=?', [(claim['id'],) for claim in matching[1:]])
        refs = [event['chat_source_id'] for event in list(events.values())[:MAX_SOURCE_REFS]]
        self._write_claim(db, identifier, existing, content, refs, 'fact', 'medium', 'reaction', status)
        return content

    @staticmethod
    def _reaction_keys(outcome):
        category = outcome.get('category')
        if outcome['result'] in USED_RESULTS and category in REACTION_CATEGORIES:
            return [(card, category) for card in outcome['cards']]
        return []

    def _reaction_events(self, db, identifier):
        # Newest chat first and only one observation per independent event.
        observations = {}
        rows = db.execute(
            "SELECT r.content FROM sources r JOIN sources c ON c.id=substr(r.event_group,instr(r.event_group,':')+1) "
            "AND c.person_id=r.person_id AND c.kind='chat' AND c.sent=1 "
            "JOIN sources s ON s.id=substr(r.event_group,1,instr(r.event_group,':')-1) "
            "AND s.person_id=r.person_id AND s.kind='suggestion' AND s.sent=0 AND s.event_group<>c.event_group "
            "WHERE COALESCE(r.person_id,'')=? AND r.kind='suggestion-result' AND r.sent=0 "
            "ORDER BY c.created_at DESC,c.id DESC,r.id DESC",
            (identifier,),
        )
        for row in rows:
            outcome = json.loads(row['content'])
            for key in self._reaction_keys(outcome):
                observations.setdefault(key, {}).setdefault(outcome['event_group'], outcome)
        return observations

    def card_feedback_summary(self, identifier, claims):
        claim_ids = {}
        for claim in claims:
            match = REACTION_CLAIM.fullmatch(claim['content'])
            if match:
                claim_ids[match.groups()] = (claim['id'], claim['status'] == 'active')
        observations = self._reaction_events(self.s.db, identifier)
        return [
            {'card': card, 'category': category, 'claim_id': claim_id, 'event_group_count': len(events),
             'selection_eligible': len(events) >= 2 and active}
            for (card, category), events in sorted(observations.items())
            for claim_id, active in [claim_ids.get((card, category), (None, True))]
        ]

    def claim_upsert(self, **request):
        content = text(request['content'], 1000)
        require_unstructured_claim(content)
        validate_claim_scope(request['identifier'], content)
        if claim_dimension(content) not in {UNCLASSIFIED, '反应'}:
            raise Error('use profile-update for conclusions with a field label')
        return self.claim(**request)

    def claim(self, identifier, content, source_refs, evidence_type, confidence, reason, expected,
              claim_id=None, status='active', preserve_existing=False):
        person_id(identifier)
        content = text(content,1000)
        require_unstructured_claim(content)
        if type(expected) is not int:
            raise Error('expected person revision required')
        with self.s.write('person:'+identifier,expected) as db:
            legacy_cleaned, _ = self._clean_legacy_claims(db, identifier)
            self._validate_claim(db, identifier, source_refs, evidence_type, confidence, reason, status)
            existing = self._claim_by_content(db, identifier, content)
            if existing and preserve_existing:
                return {'claim_id': existing['id'], 'preserved_existing': True, 'legacy_cleaned': legacy_cleaned}
            if existing and claim_id is None:
                claim_id = existing['id']
            if claim_id:
                previous = self._claim_by_id(db, identifier, claim_id)
                require_unstructured_claim(previous['content'])
                if previous['reason'] == STYLE_REASON:
                    raise Error('use style-update for learned style claims')
                if claim_dimension(previous['content']) == '边界':
                    raise Error('use profile-update with a direct statement to change a tagged boundary')
            elif db.execute(f'SELECT count(*) FROM claims c WHERE c.person_id=? AND {VALID_CLAIM_SQL}',
                            (identifier,)).fetchone()[0] >= MAX_CLAIMS:
                raise Error('compact profile limit reached; consolidate before adding')
            claim_id = self._write_claim(db, identifier, claim_id, content, source_refs,
                                         evidence_type, confidence, reason, status)
            if claim_dimension(content) == '反应':
                self._check_profile_capacity(db, identifier)
        return {'claim_id':claim_id,'revision':self.s.revision('person:'+identifier),
                'legacy_cleaned':legacy_cleaned}

    def _validate_claim(self, db, identifier, source_refs, evidence_type, confidence, reason, status):
        if evidence_type not in TYPES or confidence not in {'high','medium','low','unknown'} or reason not in REASONS:
            raise Error('invalid promotion metadata')
        if (status not in {'active', 'pending', 'corrected', 'revoked'}
                or not isinstance(source_refs, list) or not 1 <= len(source_refs) <= MAX_SOURCE_REFS):
            raise Error('important claims require bounded actual sources')
        if reason == 'hypothesis' and status != 'pending':
            raise Error('hypothesis must have pending status')
        if evidence_type in {'inference','unknown'} and confidence=='high':
            raise Error('inference cannot be a verified high-confidence fact')
        evidence = self._claim_evidence(db, identifier, source_refs)
        if reason == 'stable_pattern' and len({row['event_group'] for row in evidence}) < 2:
            raise Error('stable pattern needs independent contexts')

    @staticmethod
    def _claim_evidence(db, identifier, source_refs):
        evidence = []
        for ref in dict.fromkeys(source_refs):
            row = db.execute(
                'SELECT id,event_group,created_at FROM sources '
                "WHERE id=? AND person_id=? AND sent=1 AND kind<>'style-sample'",
                (ref, identifier),
            ).fetchone()
            if not row:
                raise Error('missing, draft, or cross-person evidence')
            evidence.append(row)
        return evidence

    @staticmethod
    def _claim_by_content(db, identifier, content):
        return db.execute(f'SELECT c.* FROM claims c WHERE c.person_id=? AND c.content=? AND {VALID_CLAIM_SQL}',
                          (identifier, content)).fetchone()

    @staticmethod
    def _claim_by_id(db, identifier, claim_id):
        row = db.execute(f'SELECT c.* FROM claims c WHERE c.person_id=? AND c.id=? AND {VALID_CLAIM_SQL}',
                         (identifier, claim_id)).fetchone()
        if row is None:
            raise Error('claim does not belong to person')
        return row

    @staticmethod
    def _clean_legacy_claims(db, identifier):
        # Check eligibility before unlinking, so a pending legacy claim cannot become an approved summary.
        removed = db.execute(
            f'DELETE FROM claims WHERE id IN (SELECT c.id FROM claims c '
            f'WHERE c.person_id=? AND NOT {VALID_CLAIM_SQL})', (identifier,),
        ).rowcount
        unlinked = db.execute(
            f"""
            DELETE FROM claim_sources WHERE (claim_id,source_id) IN (
                SELECT cs.claim_id,cs.source_id FROM claims c JOIN claim_sources cs ON cs.claim_id=c.id
                LEFT JOIN sources s ON s.id=cs.source_id AND {OWNED_SOURCE_SQL}
                WHERE c.person_id=? AND s.id IS NULL
            )
            """, (identifier,),
        ).rowcount
        return removed, unlinked

    @staticmethod
    def _write_claim(db, identifier, claim_id, content, source_refs, evidence_type, confidence, reason, status):
        validate_claim_scope(identifier, content)
        if claim_id is None:
            claim_id = 'C' + uuid.uuid4().hex
            db.execute('INSERT INTO claims VALUES(?,?,?,?,?,?,?,?)',
                       (claim_id, identifier, content, evidence_type, confidence, status, reason, now()))
        else:
            db.execute('UPDATE claims SET content=?,evidence_type=?,confidence=?,status=?,reason=?,updated_at=? '
                       'WHERE id=? AND person_id=?',
                       (content, evidence_type, confidence, status, reason, now(), claim_id, identifier))
            db.execute('DELETE FROM claim_sources WHERE claim_id=?', (claim_id,))
        db.executemany('INSERT INTO claim_sources VALUES(?,?)', [(claim_id, ref) for ref in sorted(set(source_refs))])
        return claim_id

    def profile_update(self, identifier, source, ops, expected):
        person_id(identifier)
        expected_version(expected)
        content, target_statements, bubbles = self._profile_chat(source)
        group = text(source['event_group'], 120)
        if not isinstance(ops, list) or any(not isinstance(op, dict) for op in ops):
            raise Error('profile ops must be a list of objects')
        if len(ops) > MAX_PROFILE_CHANGES:
            raise Error('profile update allows at most 5 claim changes')
        for op in ops:
            if isinstance(op.get('content'), str):
                require_unstructured_claim(op['content'].strip())
        changes = dict(added=0, merged=0, corrected=0)
        unlinked_source_ids = []
        try:
            with self.s.write('person:' + identifier, expected) as db:
                if not db.execute('SELECT 1 FROM people WHERE id=?', (identifier,)).fetchone():
                    raise Error('unknown person; explicit creation required')
                legacy_cleaned, legacy_unlinked = self._clean_legacy_claims(db, identifier)
                digest, duplicate = self._source_identity(db, identifier, 'chat', content,
                                                          'bubbles:' if bubbles else '')
                if duplicate and bubbles and all('id' not in b and len(match_text(b['text'])) < 3
                                                 for b in bubbles):
                    # A second event with only short unlabelled bubbles is not a retry.
                    prior = self._owned_chat(db, identifier, duplicate['id'])
                    if prior and prior['event_group'] != group:
                        digest, duplicate = self._source_identity(
                            db, identifier, 'chat', canonical([group, content]), 'bubbles:')
                round_number, _ = self._chat_round(db, identifier)
                if duplicate:
                    repaired = bool(legacy_cleaned or legacy_unlinked)
                    receipt = {'source_id': duplicate['id'], 'duplicate': True, 'revision': expected + repaired,
                               'round': round_number, 'changes': changes, 'legacy_cleaned': legacy_cleaned,
                               'summary': '重复聊天，已清理旧数据' if repaired else '重复聊天，无变化',
                               'unlinked_source_ids': []}
                    if repaired:
                        return receipt
                    raise NoMemoryChange(receipt)
                notice_before = self.s.revision(NOTICE_SCOPE)
                source_id = self._insert_source(db, identifier, 'chat', content, digest, group)
                self._mark_learning_off(db, identifier, source_id, content, bubbles)
                if bubbles and identifier != 'SELF':
                    screens = self._origins(db, identifier)
                    screen = self._remember_screen(db, identifier, source_id, bubbles, screens, json.loads(content))
                    results, _ = self._classify_screen(db, identifier, source_id, bubbles, screens)
                    token = scoped_mac(db, identifier)('chat/' + source_id)
                    if results and any(item.get('home') != token for item in screen['items']):
                        corrected, _, _, _ = self._write_samples(
                            db, identifier, self._style_samples(db), source_id, results, screens)
                        if corrected:
                            self.s.advance_revision('person:SELF')
                changed_ids = set()
                for op in ops:
                    claim_ids, change, unlinked = self._profile_op(
                        db, identifier, source_id, target_statements, **op)
                    if changed_ids.intersection(claim_ids):
                        raise Error('a claim can change only once per profile update')
                    changed_ids.update(claim_ids)
                    if len(changed_ids) > MAX_PROFILE_CHANGES:
                        raise Error('profile update allows at most 5 claim changes')
                    changes[change] += len(claim_ids)
                    unlinked_source_ids.extend(unlinked)
                self._check_profile_capacity(db, identifier)
                show_notice = self.s.revision(NOTICE_SCOPE) != notice_before
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return {**({'show_notice': True} if show_notice else {}),
                'source_id': source_id, 'duplicate': False, 'revision': expected + 1,
                'round': round_number + 1, 'changes': changes, 'summary': change_summary(changes),
                'legacy_cleaned': legacy_cleaned,
                'unlinked_source_ids': list(dict.fromkeys(unlinked_source_ids))}

    @staticmethod
    def _profile_chat(source):
        if isinstance(source, dict) and 'chat_type' in source:
            raise Error('Profile updates support only one-to-one private chats. '
                        'Skip profile updates for group chats. For a private chat, send kind, content or bubbles, and event_group.')
        fields = {'kind', 'event_group', 'bubbles'}
        options = {'new_start', 'submitted_on', 'chat_date'}
        if (not isinstance(source, dict) or source.get('kind') != 'chat'
                or (set(source) != {'kind', 'content', 'event_group'} and set(source) - options != fields)):
            raise Error('private chat source needs kind set to chat, content or bubbles, and event_group')
        if 'bubbles' in source:
            if not isinstance(source['bubbles'], list) or not source['bubbles']:
                raise Error('expected a nonempty list of bubbles')
            bubbles, labels = [], []
            for item in source['bubbles']:
                if isinstance(item, dict) and set(item) == {'time'}:
                    labels.append((len(bubbles), text(item['time'], 80)))
                    continue
                if (not isinstance(item, dict) or set(item) - {'speaker', 'text', 'id', 'date', 'time', 'gap_before'}
                        or item.get('speaker') not in ('我', '对方')):
                    raise Error('invalid private chat bubble')
                bubble = dict(speaker=item['speaker'], text=text(item.get('text'), TRANSCRIPT_LIMIT))
                if 'id' in item:
                    bubble['id'] = text(item['id'], 120)
                if 'time' in item or 'date' in item:
                    labels.append((len(bubbles), ' '.join(text(item[k], 80) for k in ('date', 'time') if k in item)))
                if item.get('gap_before'):
                    bubble['gap_before'] = True
                bubbles.append(bubble)
            transcript = text('\n'.join(f"{b['speaker']}：{b['text']}" for b in bubbles), TRANSCRIPT_LIMIT)
            statements = [b['text'] for b in bubbles if b['speaker'] == '对方']
            # A plain source-add digest can never opt into the structured format.
            submitted = iso_day(source.get('submitted_on', datetime.now().astimezone().date().isoformat()))
            boundary, day = day_boundary(labels, submitted)
            start = source.get('new_start')
            if start is not None and (type(start) is not int or not 1 <= start <= len(bubbles)):
                raise Error('new_start must locate a message, counting from 1')
            if source.get('chat_date') is not None:
                confirmed = iso_day(source['chat_date'])
                if confirmed > submitted or (labels and day and confirmed != day):
                    raise Error('chat_date conflicts with submission or time labels')
                day = confirmed
            payload = canonical(dict(content=transcript, bubbles=bubbles, labels=labels,
                                     submitted_on=submitted, day=day, boundary=boundary, new_start=start,
                                     chat_date=source.get('chat_date')))
            return payload, statements, bubbles
        content = text(source['content'], TRANSCRIPT_LIMIT)
        statements = []
        for line in content.splitlines():
            speaker, separator, words = line.strip().replace('：', ':', 1).partition(':')
            if separator and speaker.strip() == '对方':
                statements.append(words.strip())
        return content, statements, []

    def _profile_op(self, db, identifier, source_id, target_statements, *, content, evidence_type, confidence,
                    reason, claim_id=None, status='active', source_refs=None, merge_from=None, boundary_statement=None):
        content = text(content, 1000)
        validate_claim_scope(identifier, content)
        dimension = claim_label(content)
        if dimension not in (*DIMENSIONS, *STYLE_DIMENSIONS) or not content.partition(']')[2].strip():
            raise Error('profile claim must start with a field label followed by its conclusion')
        match = self._claim_by_content(db, identifier, content)
        existing = self._claim_by_id(db, identifier, claim_id) if claim_id is not None else match
        existing_id = existing['id'] if existing else None
        if match and match['id'] != existing_id:
            raise Error('another claim already has this conclusion')
        merge_from = [] if merge_from is None else merge_from
        if (not isinstance(merge_from, list) or len(merge_from) >= MAX_PROFILE_CHANGES or
                any(not isinstance(ref, str) for ref in merge_from) or
                len(set(merge_from)) != len(merge_from) or existing_id in merge_from or
                (merge_from and existing is None)):
            raise Error('merge_from must list distinct, other claims to combine into an existing claim')
        merged = [self._claim_by_id(db, identifier, ref) for ref in merge_from]
        for claim in ([existing] if existing else []) + merged:
            require_unstructured_claim(claim['content'])
            if claim['reason'] == STYLE_REASON:
                raise Error('use style-update for learned style claims')
        if merged:
            candidates = [existing, *merged]
            if any(claim_label(row['content']) != dimension or row['status'] not in {'active', 'pending'}
                   for row in candidates) or status not in {'active', 'pending'}:
                raise Error('merge_from requires live claims in the same field')
            if dimension == '边界' or any(row['reason'] == 'boundary' for row in candidates):
                raise Error('boundaries require individual corrections')
        if existing and (claim_dimension(existing['content']) == '边界' or existing['reason'] == 'boundary'):
            self._require_boundary_statement(target_statements, boundary_statement, evidence_type, confidence)
        if dimension == '边界' and (evidence_type != 'statement' or confidence != 'high'):
            raise Error('a boundary requires a high-confidence direct statement')
        if existing is None and status in {'corrected', 'revoked'}:
            raise Error('a correction or revocation requires an existing claim')
        if source_refs is not None and (not isinstance(source_refs, list) or
                                        any(not isinstance(ref, str) for ref in source_refs)):
            raise Error('source_refs must be a list of existing source IDs')
        refs = [*(source_refs or []), source_id]
        if merged or source_refs is None:
            refs.extend(row['source_id'] for ref in [existing_id, *merge_from] if ref is not None
                        for row in db.execute(
                            f'SELECT cs.source_id FROM claim_sources cs JOIN claims c ON c.id=cs.claim_id '
                            f'JOIN sources s ON s.id=cs.source_id WHERE cs.claim_id=? AND {OWNED_SOURCE_SQL}',
                            (ref,),
                        ))
        refs = list(dict.fromkeys(refs))
        unlinked = []
        if len(refs) > MAX_SOURCE_REFS:
            historical = self._claim_evidence(db, identifier, (ref for ref in refs if ref != source_id))
            historical.sort(key=lambda row: (row['created_at'], row['id']), reverse=True)
            historical_ids = [row['id'] for row in historical]
            refs = [source_id, *historical_ids[:MAX_SOURCE_REFS - 1]]
            unlinked = historical_ids[MAX_SOURCE_REFS - 1:]
        self._validate_claim(db, identifier, refs, evidence_type, confidence, reason, status)
        new_id = self._write_claim(db, identifier, existing_id, content, refs, evidence_type, confidence, reason, status)
        db.executemany('DELETE FROM claims WHERE id=?', [(ref,) for ref in merge_from])
        if existing is None:
            change = 'added'
        elif not merged and (status in {'corrected', 'revoked'} or existing['status'] in {'corrected', 'revoked'} or
                             existing['content'] != content):
            change = 'corrected'
        else:
            change = 'merged'
        return [new_id, *merge_from], change, unlinked

    @staticmethod
    def _require_boundary_statement(target_statements, statement, evidence_type, confidence):
        if evidence_type != 'statement' or confidence != 'high' or not isinstance(statement, str) or not statement.strip():
            raise Error('boundary changes require a direct statement of the other person’s new intent')
        if statement.strip() not in target_statements:
            raise Error('boundary statement must match a 对方-labelled line in this chat source')

    @staticmethod
    def _check_profile_capacity(db, identifier):
        counts = dict.fromkeys((*DIMENSIONS, UNCLASSIFIED), 0)
        total = revoked = 0
        for row in db.execute(f'SELECT c.content,c.status FROM claims c WHERE c.person_id=? AND {VALID_CLAIM_SQL}',
                              (identifier,)):
            total += 1
            revoked += row['status'] == 'revoked'
            if row['status'] in {'active', 'pending'}:
                counts[claim_dimension(row['content'])] += 1
        if total > MAX_CLAIMS and revoked:
            raise Error(f'画像总量最多 {MAX_CLAIMS} 条，可先清理已撤销条目（{revoked} 条）')
        for dimension, limit in DIMENSION_LIMITS.items():
            if counts[dimension] > limit:
                raise Error(f'[{dimension}] 最多 {limit} 条，请先归并 [{dimension}]')
        if total > MAX_CLAIMS:
            message = f'画像总量最多 {MAX_CLAIMS} 条'
            dimension = max((field for field in counts if field != '边界'), key=counts.get)
            if counts[dimension]:
                raise Error(f'{message}，请先归并 [{dimension}]')
            if counts['边界']:
                raise Error(f'{message}，请先逐条核对 [边界]，边界不能因容量被删除')
            raise Error(f'{message}，可先核对已纠正条目')

    @staticmethod
    def _chat_round(db, identifier):
        return db.execute("SELECT count(*),max(created_at) FROM sources WHERE person_id=? AND kind='chat'",
                          (identifier,)).fetchone()

    def profile(self, identifier):
        return self._read_profile(identifier)

    def _read_profile(self, identifier, include_round=False):
        if self.s.db.in_transaction:
            return self._profile(identifier, include_round)
        try:
            self.s.db.execute('BEGIN')
            result=self._profile(identifier, include_round)
            self.s.db.execute('COMMIT')
            return result
        except Exception:
            if self.s.db.in_transaction:self.s.db.execute('ROLLBACK')
            raise

    def _profile(self, identifier, include_round):
        person_id(identifier)
        rows=self.s.query('SELECT id,aliases FROM people WHERE id=?',(identifier,))
        if not rows:
            raise Error('unknown person')
        claims = self.s.query(
            f"""
            SELECT c.id,c.content,c.evidence_type,c.confidence,c.status,c.reason,c.updated_at
            FROM claims c
            WHERE c.person_id=? AND {VALID_CLAIM_SQL}
            ORDER BY c.id LIMIT ?
            """, (identifier, MAX_CLAIMS))
        refs = self.s.query(
            'SELECT cs.claim_id,cs.source_id,s.event_group,s.created_at FROM claim_sources cs '
            'JOIN claims c ON c.id=cs.claim_id JOIN sources s ON s.id=cs.source_id '
            f'WHERE c.person_id=? AND {OWNED_SOURCE_SQL} ORDER BY cs.claim_id,cs.source_id',
            (identifier,))
        by_claim = {}
        for ref in refs:
            by_claim.setdefault(ref['claim_id'], []).append(ref)
        for claim in claims:
            evidence = by_claim.get(claim['id'], [])
            claim['source_refs'] = [ref['source_id'] for ref in evidence]
            dimension = claim_dimension(claim['content'])
            if dimension == '边界' and (claim['evidence_type'], claim['confidence']) != ('statement', 'high'):
                dimension = UNCLASSIFIED
            claim['dimension'] = dimension
            if claim['reason'] == STYLE_REASON and identifier == 'SELF':
                valid = self._style_evidence(self.s.db, self._style_samples(self.s.db), claim['id'])
                claim['event_group_count'] = sample_stats(valid)['chats']
            else:
                claim['event_group_count'] = len({ref['event_group'] for ref in evidence})
            claim['latest_source_date'] = max((ref['created_at'][:10] for ref in evidence), default=None)
        result = {'person_id': identifier, 'aliases': json.loads(rows[0]['aliases']),
                  'revision': self.s.revision('person:' + identifier), 'claims': claims}
        if include_round:
            count, latest = self._chat_round(self.s.db, identifier)
            source_dates = [claim['latest_source_date'] for claim in claims if claim['latest_source_date']]
            if latest:
                source_dates.append(latest[:10])
            result.update(round=count, updated_date=max(source_dates, default='未知'),
                          last_suggestion=self.last_suggestion(identifier),
                          card_feedback_summary=self.card_feedback_summary(identifier, claims),
                          voice_style=self.voice_style(identifier))
        return result

    def profile_card(self, identifier):
        profile = self._read_profile(identifier, include_round=True)
        lines = [PROFILE_HEADER,
                 f"对象: {identifier} | 更新: {profile['updated_date']} | 轮次: {profile['round']}",
                 '本轮变化: 未提供']
        suggestion = profile['last_suggestion']
        if suggestion and not suggestion['feedback_recorded']:
            version = suggestion['versions'][-1]
            cards = '、'.join(version['cards']) or '无选卡'
            replies = [canonical(' '.join(LOCAL_PATH.sub('[路径已省略]', reply).split()))
                       for reply in version['replies']]
            line = f"上轮建议: {cards} | " + ' / '.join(replies)
            if len(line) > SUGGESTION_CARD_LINE_LIMIT:
                line = line[:SUGGESTION_CARD_LINE_LIMIT - 1] + '…'
            lines.append(line)
        feedback_counts = {item['claim_id']: item['event_group_count'] for item in profile['card_feedback_summary']}
        groups = {dimension: [] for dimension in (*DIMENSIONS, UNCLASSIFIED)}
        for claim in profile['claims']:
            if claim['status'] not in {'active', 'pending'} or claim_label(claim['content']) in STYLE_DIMENSIONS:
                continue
            dimension = claim['dimension']
            content = claim['content'] if dimension == UNCLASSIFIED else claim['content'].partition(']')[2]
            content = ' '.join(LOCAL_PATH.sub('[路径已省略]', content).split())
            details = []
            count = feedback_counts.get(claim['id'], claim['event_group_count'])
            if count and REACTION_CLAIM.fullmatch(claim['content']):
                content += f"（×{count}）"
            elif count:
                details.append(f"×{count}")
            if claim['latest_source_date']:
                details.append(f"最近 {claim['latest_source_date']}")
            suffix = ' [' + '，'.join(details) + ']' if details else ''
            groups[dimension].append(f"- ({claim['evidence_type']}|{claim['confidence']}) {content}{suffix}")
        for dimension, entries in groups.items():
            if dimension != UNCLASSIFIED or entries:
                lines.extend(['', f'[{dimension}]', *entries])
        lines.append(PROFILE_END)
        style = profile['voice_style']
        for key in ('global', 'style_tuning'):
            style[key] = {field: ' '.join(LOCAL_PATH.sub('[路径已省略]', value).split())
                          for field, value in style[key].items()}
        lines.extend(('', render_voice(identifier, style)))
        return '\n'.join(lines)

    @staticmethod
    def _has_owned_evidence(db, claim):
        # A claim linked to the source being removed cannot already be a source-less summary.
        return db.execute(
            f'SELECT 1 FROM claims c WHERE c.id=? AND {OWNED_EVIDENCE_SQL}', (claim['id'],),
        ).fetchone() is not None

    def _remove_unsupported_claims(self, db, orphans, current_owner, rebuilt=()):
        db.executemany('DELETE FROM claims WHERE id=?', [(claim['id'],) for claim in orphans])
        affected = {claim['person_id'] for claim in (*orphans, *rebuilt)}
        for other in sorted(affected - {current_owner}):
            self.s.advance_revision('person:' + other)

    def _delete_bound_feedback(self, db, identifier, source_id, event_group):
        suggestions = db.execute(
            "SELECT id,content FROM sources WHERE person_id IS ? AND kind='suggestion' AND event_group=? ORDER BY id",
            (identifier, event_group),
        )
        bound = []
        for row in suggestions:
            data = json.loads(row['content'])
            if data.get('chat_source_id') == source_id:
                bound.append(row['id'])
            elif row['id'] != source_id:
                continue
            # Backfill bound deliveries written before fingerprinting was available.
            if data.get('chat_source_id'):
                self._save_fingerprints(db, identifier, data)
        removed = {}
        for related in [source_id, *bound]:
            for row in db.execute(
                "SELECT id,content FROM sources WHERE person_id IS ? AND kind='suggestion-result' AND "
                "(id=? OR substr(event_group,1,instr(event_group,':')-1)=? "
                "OR substr(event_group,instr(event_group,':')+1)=?) ORDER BY id",
                (identifier, related, related, related),
            ):
                removed[row['id']] = json.loads(row['content'])
        db.executemany('DELETE FROM sources WHERE id=?', [(item,) for item in [*bound, *removed] if item != source_id])
        for card in sorted({card for outcome in removed.values() if outcome['result'] == 'unused'
                            for card in outcome['cards']}):
            self._refresh_unused(db, identifier, card, [], set(), [], existing_only=True)
        return {key for outcome in removed.values() for key in self._reaction_keys(outcome)}

    def _rebuild_deleted_reactions(self, db, affected, owner, removed_keys=()):
        keys_by_person = {}
        general = []
        for claim in affected:
            match = REACTION_CLAIM.fullmatch(claim['content'])
            if match:
                keys_by_person.setdefault(claim['person_id'], set()).add(match.groups())
            else:
                general.append(claim)
        if removed_keys:
            keys_by_person.setdefault(owner, set()).update(removed_keys)
        rebuilt = []
        removed = []
        for person, keys in sorted(keys_by_person.items()):
            observations = self._reaction_events(db, person)
            matching = {}
            for claim in db.execute(
                "SELECT id,person_id,content,status FROM claims WHERE person_id=? AND content LIKE '[反应] [V%' "
                "ORDER BY updated_at,id", (person,),
            ):
                match = REACTION_CLAIM.fullmatch(claim['content'])
                if match and match.groups() in keys:
                    matching.setdefault(match.groups(), []).append(claim)
            for key, claims in sorted(matching.items()):
                if key in observations:
                    self._save_feedback_reaction(db, person, key, observations[key], claims, status=claims[0]['status'])
                    rebuilt.append(claims[0])
                    removed.extend(claims[1:])
                else:
                    removed.extend(claims)
        return general, rebuilt, removed

    def _detach_chat_samples(self, db, owner, source, deleting_person=False):
        """Keep each surviving instance on a live crop with its original event."""
        if deleting_person:
            ids = [(sid,) for sid, sample in self._style_samples(db).items() if sample['person_id'] == owner]
            db.executemany('DELETE FROM sources WHERE id=?', ids)
            return len(ids)
        chat = self._owned_chat(db, owner, source)
        if chat is None:
            # Drafts never own learning evidence or recovery metadata.
            return 0
        screens = self._origins(db, owner)
        samples = self._style_samples(db)
        if not screens.raw:
            ids = [(sid,) for sid, sample in samples.items()
                   if sample['person_id'] == owner and sample['chat_source_id'] == source]
            db.executemany('DELETE FROM sources WHERE id=?', ids)
            return len(ids)
        mac = scoped_mac(db, owner)
        affected = [(sid, sample) for sid, sample in samples.items()
                    if sample['person_id'] == owner and sample['chat_source_id'] == source]
        token = mac('chat/' + source)
        original = screens.get(token, {})
        live = {}
        for row in db.execute("SELECT id FROM sources WHERE person_id=? AND kind='chat' AND id<>? "
                              "AND sent=1 AND NOT EXISTS (SELECT 1 FROM sources f WHERE "
                              "f.kind='style-off-fingerprint' AND f.event_group=sources.id) ORDER BY created_at,id",
                              (owner, source)):
            target = mac('chat/' + row[0])
            for line, item in enumerate(screens.get(target, {}).get('items', ())):
                if not item.get('ambiguous') and item.get('state') != 'off':
                    live.setdefault(item['key'], (row[0], line))
        # A withdrawn instance has no sample row. Move its storage binding
        # independently, preserving the original chat event until the last crop.
        group = chat['event_group']
        lost = set()
        for i, item in enumerate(original.get('items', ())):
            key, home, storage, _, event = screens.locate(token, i)
            terminal = item.get('state') in ('ai-confirmed', 'off')
            if storage != token and not terminal:
                continue
            origin = screens.get(home)
            if key in live and not terminal:
                target, line = live[key]
                origin.setdefault('moved', {})[key] = dict(
                    target=mac('chat/' + target), line=line, event=group if event is None else event)
            else:
                lost.add(key)
                origin.get('moved', {}).pop(key, None)
                origin.get('suspended', {}).pop(key, None)
        if lost:
            for _, screen in screens.related(lost):
                for item in screen['items']:
                    if item['key'] in lost:
                        item.pop('requested', None)
        for digest, screen in screens.loaded.items():
            encoded = canonical(screen)
            if encoded != screens.raw[digest]:
                db.execute("UPDATE sources SET content=? WHERE person_id=? AND kind='style-origin' AND digest=?",
                           (encoded, owner, digest))
        for sid, sample in affected:
            groups = {}
            for message in sample['messages']:
                key = screens.sample_key(mac, sample, message)
                location = live.get(key)
                if location and message.get('day'):
                    target, line = location
                    item = screens.get(mac('chat/' + target))['items'][line]
                    if screens.admission_state(item) == 'self':
                        groups.setdefault(target, []).append(dict(message, line=line, instance=key))
            if not groups:
                db.execute('DELETE FROM sources WHERE id=?', (sid,))
                continue
            for index, (target, messages) in enumerate(groups.items()):
                payload = canonical(dict(person_id=owner, chat_source_id=target, messages=messages))
                if not index:
                    db.execute('UPDATE sources SET content=? WHERE id=?', (payload, sid))
                else:
                    extra = self._insert_source(db, 'SELF', 'style-sample', payload, sha(uuid.uuid4().hex),
                                                sample['event_group'])
                    db.execute('INSERT INTO claim_sources SELECT claim_id,? FROM claim_sources WHERE source_id=?',
                               (extra, sid))
        return len(affected)

    def delete_source(self, source_id, retain_anonymized=None):
        if retain_anonymized is not None:
            retain_anonymized=text(retain_anonymized,1000)
            require_unstructured_claim(retain_anonymized)
        row=self.s.db.execute('SELECT person_id,event_group,kind FROM sources WHERE id=?',(source_id,)).fetchone()
        if not row:
            raise Error('source not found; nothing deleted')
        if row['kind'] in ('style-fingerprint', 'style-off-fingerprint', 'style-origin'):
            raise Error('style fingerprints are removed with their person')
        identifier=row[0]
        kept = []
        with self.s.write('person:'+identifier if identifier else 'knowledge') as db:
            legacy_cleaned = 0
            if identifier is not None:
                legacy_cleaned, _ = self._clean_legacy_claims(db, identifier)
            existing = None
            if retain_anonymized is not None and identifier is not None:
                existing = self._claim_by_content(db, identifier, retain_anonymized)
            affected = db.execute(
                'SELECT c.id,c.person_id,c.content FROM claim_sources cs JOIN claims c ON c.id=cs.claim_id '
                'WHERE cs.source_id=? AND c.reason<>? ORDER BY c.id', (source_id, STYLE_REASON),
            ).fetchall()
            removed_keys = self._delete_bound_feedback(db, identifier, source_id, row['event_group'])
            derived = self._detach_chat_samples(db, identifier, source_id) if row['kind'] == 'chat' else 0
            if not db.execute('DELETE FROM sources WHERE id=?', (source_id,)).rowcount:
                raise Error('source not found; nothing deleted')
            styles_removed = []
            if derived or row['kind'] == 'style-sample':
                styles_removed = self._refresh_style_claims(db, self._style_samples(db))
                if identifier != 'SELF':
                    self.s.advance_revision('person:SELF')
            affected, rebuilt, removed_reactions = self._rebuild_deleted_reactions(db, affected, identifier, removed_keys)
            kept.extend(claim['id'] for claim in rebuilt)
            orphans = []
            for claim in affected:
                if self._has_owned_evidence(db, claim):
                    kept.append(claim['id'])
                else:
                    orphans.append(claim)
            owned_orphans = [claim['id'] for claim in orphans if claim['person_id'] == identifier]
            if retain_anonymized is not None and owned_orphans:
                summary_id = existing['id'] if existing else owned_orphans[0]
                if summary_id in owned_orphans:
                    validate_claim_scope(identifier, retain_anonymized)
                    db.execute("UPDATE claims SET content=?,evidence_type='unknown',confidence='unknown',status='pending',updated_at=? WHERE id=?",(retain_anonymized,now(),summary_id))
                    orphans = [claim for claim in orphans if claim['id'] != summary_id]
                    kept.append(summary_id)
                elif not self._has_owned_evidence(db, existing):
                    kept.append(summary_id)
            orphans.extend(removed_reactions)
            self._remove_unsupported_claims(db, orphans, identifier, rebuilt)
            from .knowledge import Knowledge
            Knowledge(self.s).purge_source(db,source_id)
        return {'source_deleted':True,'claims_removed':[claim['id'] for claim in orphans] + styles_removed,'claims_retained':kept,
                'legacy_cleaned':legacy_cleaned,
                'boundary':'local managed records only; external originals and platform backups are outside this operation'}

    def delete_person(self, identifier, expected):
        person_id(identifier)
        expected_version(expected)
        with self.s.write('person:'+identifier,expected) as db:
            if not db.execute('SELECT 1 FROM people WHERE id=?',(identifier,)).fetchone():
                raise Error('person not found')
            affected = db.execute(
                'SELECT DISTINCT c.id,c.person_id,c.content FROM sources s JOIN claim_sources cs ON cs.source_id=s.id '
                'JOIN claims c ON c.id=cs.claim_id WHERE s.person_id=? AND c.person_id<>? ORDER BY c.id',
                (identifier, identifier),
            ).fetchall()
            db.execute('DELETE FROM extension_history WHERE scope=?',(identifier,))
            db.execute('DELETE FROM extensions WHERE scope=?',(identifier,))
            db.execute('DELETE FROM config WHERE scope=?',(identifier,))
            derived = self._detach_chat_samples(db, identifier, None, deleting_person=True)
            db.execute('DELETE FROM people WHERE id=?',(identifier,))
            if derived and identifier != 'SELF':
                self._refresh_style_claims(db, self._style_samples(db))
                self.s.advance_revision('person:SELF')
            if identifier == 'SELF':
                db.execute('DELETE FROM revisions WHERE scope=?', (NOTICE_SCOPE,))
            affected, rebuilt, removed_reactions = self._rebuild_deleted_reactions(db, affected, identifier)
            orphans = [claim for claim in affected if not self._has_owned_evidence(db, claim)]
            self._remove_unsupported_claims(db, [*orphans, *removed_reactions], identifier, rebuilt)
            db.execute('INSERT OR REPLACE INTO tombstones VALUES(?,?)',(identifier,now()))
            db.execute('DELETE FROM revisions WHERE scope IN (?,?)',('config:'+identifier,'extension:'+identifier))
        return {'person_deleted':True,'scope':'profile, evidence, extensions, configuration, aliases, local cache',
                'boundary':'external originals, prior exports and platform versions are not remotely erased'}
