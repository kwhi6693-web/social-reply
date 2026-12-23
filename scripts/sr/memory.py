"""Profile & Memory: compact claims are separate from retained evidence."""
from datetime import datetime, timedelta
import json
import re
import uuid
from .integrity import (Error, private_path, STYLE_DEFAULTS, STYLE_DESCRIPTION_LIMIT, STYLE_FIELDS, STYLE_REASON, canonical, now,
                        person_id, sha, text, expected_version, validate_configuration)
from .feedback import (Match, MAX_SUGGESTION_VERSIONS, REACTION_CATEGORIES, REACTION_CLAIM,
                       REACTION_PREFIX, RESULTS, SUGGESTION_CARD_LINE_LIMIT, SUGGESTION_FIELDS,
                       USED_RESULTS, bundled_cards, card_ids, best_match, bubble_value, sticker, reaction_text, suggestion_data)
from .voice import (NOTICE_SCOPE, STYLE_LABELS, VOICE_END, VOICE_HEADER, StyleLearningDisabled,
                    PENDING_NOTICE, classify_messages, normalized_words, render_voice, sample_count_keys, sample_stats, select_voice,
                    style_metrics, style_ready, verified_groups, verified_messages)

MAX_CLAIMS = 48
MAX_SOURCE_REFS = 8
TYPES = {'fact','statement','user_statement','inference','unknown'}
REASONS = {'stable_fact','preference','boundary','correction','stable_pattern','reaction','hypothesis'}
DIMENSIONS = ('边界', '基础', '节奏', '投入', '偏好', '反应', '对方说话风格', '待核实')
STYLE_DIMENSIONS = tuple(STYLE_LABELS)
DIMENSION_LIMITS = dict.fromkeys(DIMENSIONS[1:], 6)
DIMENSION_LIMITS['反应'] = 12
DIMENSION_LIMITS['对方说话风格'] = 3
UNCLASSIFIED = '未分栏'
MAX_PROFILE_CHANGES = 5
TRANSCRIPT_LIMIT = 2 * 1024 * 1024
PROFILE_HEADER = '[SOCIAL-REPLY PROFILE v2.3]'
PROFILE_HEADERS = {'[SOCIAL-REPLY PROFILE v2.2]', PROFILE_HEADER}
PROFILE_END = '[/SOCIAL-REPLY PROFILE]'
OWNED_SOURCE_SQL = ("(s.person_id=c.person_id OR (s.kind='style-archive' "
                    f"AND c.person_id='SELF' AND c.reason='{STYLE_REASON}')) AND s.sent=1")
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
    """Attributed messages are complete blocks. Unknown speaker text is also checked by line."""
    content = content.replace('\r\n', '\n')
    for block in re.split(r'(?m)(?=^[ \t]*(?:我|对方)[:：])', content):
        if not block.strip():
            continue
        prefix = re.match(r'^[ \t]*(我|对方)[:：]', block)
        if prefix:
            if prefix[1] == '我':
                yield block[prefix.end():].strip()
        else:
            yield block.strip()
            yield from block.splitlines()


class Memory:
    def __init__(self, store):
        self.s = store

    @staticmethod
    def _validated_aliases(aliases):
        if not isinstance(aliases, list) or len(aliases) > 16:
            raise Error('invalid aliases')
        return list(dict.fromkeys(text(alias, 80) for alias in aliases))

    def person(self, identifier, aliases=None, allow_recreate=False):
        identifier = person_id(identifier)
        aliases = [] if aliases is None else aliases
        if type(allow_recreate) is not bool:raise Error('recreation requires an explicit boolean')
        aliases = self._validated_aliases(aliases)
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
        values = self._validated_aliases(aliases)
        with self.s.write('person:'+identifier,expected) as db:
            if not db.execute('SELECT 1 FROM people WHERE id=?',(identifier,)).fetchone():raise Error('person unavailable')
            db.execute('UPDATE people SET aliases=? WHERE id=?',(canonical(values),identifier))
            db.execute('DELETE FROM aliases WHERE person_id=?',(identifier,))
            db.executemany('INSERT INTO aliases VALUES(?,?)',[(a,identifier) for a in values])
        return {'person_id':identifier,'revision':self.s.revision('person:'+identifier)}

    def source(self, identifier, kind, content, event_group=None, sent=True):
        if kind == 'suggestion':
            data = json.loads(text(content, TRANSCRIPT_LIMIT))
            if not isinstance(data, dict) or set(data) - {'reply_cards'} != SUGGESTION_FIELDS:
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
                    receipt = {'source_id': row[0], 'duplicate': True}
                    if kind == 'chat' and sent and identifier not in (None, 'SELF') and self._mark_learning_off(db, identifier, row[0]):
                        return receipt
                    raise NoMemoryChange(receipt)
                source_id = self._insert_source(db, identifier, kind, content, digest,
                                                text(event_group or digest, 120), sent)
                if kind == 'chat' and sent and identifier not in (None, 'SELF'):
                    self._mark_learning_off(db, identifier, source_id)
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return {'source_id':source_id,'duplicate':False}

    def _source_identity(self, db, owner, kind, content, prefix=''):
        digest = prefix + sha(content)
        return digest, self._find_source(db, owner, kind, digest)

    def _mark_learning_off(self, db, owner, source_id, *, force=False):
        learning = self.s.get_config('global').get('style_learning', STYLE_DEFAULTS['style_learning'])
        if (learning and not force) or self._find_source(db, owner, 'style-off', sha(source_id)):
            return False
        self._insert_source(db, owner, 'style-off', '', sha(source_id), source_id, sent=False)
        return True

    @staticmethod
    def _off_words(db, owner):
        rows = db.execute("SELECT c.digest,c.content FROM sources m JOIN sources c "
                          "ON m.event_group=c.id AND c.person_id=m.person_id "
                          "WHERE m.kind='style-off' AND m.person_id=? AND c.kind='chat' AND c.sent=1", (owner,))
        blocked = set()
        for row in rows:
            if row['digest'].startswith('bubbles:'):
                words = (b['text'] for b in json.loads(row['content'])['bubbles'] if b['speaker'] == '我' and 'text' in b)
            else:
                words = _off_text_bodies(row['content'])
            blocked.update(normalized_words(w) for w in words if w.strip())
        return blocked

    @staticmethod
    def _find_source(db, identifier, kind, digest):
        return db.execute("SELECT id FROM sources WHERE COALESCE(person_id,'')=? AND kind=? AND digest=?",
                          (identifier or '', kind, digest)).fetchone()

    @staticmethod
    def _insert_source(db, identifier, kind, content, digest, event_group, sent=True):
        source_id = 'S' + uuid.uuid4().hex
        db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?,?)',
                   (source_id, identifier, kind, content, digest, event_group, int(sent), now()))
        return source_id

    def suggestion_record(self, identifier, replies, cards, topic, round, event_group, chat_source_id, reply_cards=None):
        person_id(identifier)
        validated = suggestion_data(replies, cards, topic, round, event_group)
        event_group = validated['event_group']
        delivery = {key: validated[key] for key in ('replies', 'cards', 'topic')}
        if reply_cards is None:
            per_reply = [delivery['cards']] * len(delivery['replies'])
        else:
            if not isinstance(reply_cards, list) or len(reply_cards) != len(delivery['replies']):
                raise Error('reply_cards must match replies in length')
            per_reply = [bundled_cards(group) for group in reply_cards]
        delivery['cards'] = list(dict.fromkeys(card for group in per_reply for card in group))
        delivery['reply_cards'] = per_reply
        try:
            with self.s.write('person:' + identifier) as db:
                if db.execute('SELECT 1 FROM tombstones WHERE id=?', (identifier,)).fetchone():
                    raise Error('person was deleted; suggestion not recorded')
                if not db.execute('SELECT 1 FROM people WHERE id=?', (identifier,)).fetchone():
                    raise Error('unknown person; explicit creation required')
                chat = self._owned_chat(db, identifier, chat_source_id)
                if chat is None or chat['event_group'] != event_group:
                    raise Error('suggestion requires an owned, sent chat source from the same event_group')
                digest = sha(event_group)
                existing = db.execute(
                    "SELECT id,content,created_at FROM sources WHERE person_id=? AND kind='suggestion' AND digest=?",
                    (identifier, digest),
                ).fetchone()
                if existing:
                    data = json.loads(existing['content'])
                    if data.get('chat_source_id') not in (None, chat_source_id) or data['round'] != round:
                        raise Error('suggestion deliveries for one event must use the same chat source and round')
                    times = data.get('version_times', [])
                    # Pre-fix records had a single delivery and no chat binding.
                    versions = data.get('versions') or [{key: data[key] for key in ('replies', 'cards', 'topic')}]
                    if delivery in versions and data.get('chat_source_id'):
                        receipt = {'source_id': existing['id'], 'duplicate': True,
                                   'version': versions.index(delivery) + 1}
                        raise NoMemoryChange(receipt)
                else:
                    versions = []
                if db.execute("SELECT 1 FROM sources WHERE person_id=? AND kind='chat' AND sent=1 AND digest NOT LIKE 'bubbles:import:%' AND rowid>? LIMIT 1",
                              (identifier, chat['rowid'])).fetchone():
                    raise Error('record new suggestion deliveries before saving the next sent chat')
                if delivery not in versions:
                    if len(versions) >= MAX_SUGGESTION_VERSIONS:
                        raise Error(f'suggestion delivery limit reached ({MAX_SUGGESTION_VERSIONS} versions per event)')
                    versions.append(delivery)
                data = {'chat_source_id': chat_source_id, 'event_group': event_group,
                        'round': round, 'versions': versions}
                if existing and len(versions) > 1:
                    # Old records only have a source timestamp. A rewrite must not renew earlier versions.
                    data['version_times'] = times or [existing['created_at']] * (len(versions) - 1)
                    data['version_times'].append(now())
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
            "SELECT rowid,event_group FROM sources WHERE id=? AND person_id=? AND kind='chat' AND sent=1",
            (source_id, identifier),
        ).fetchone()

    @staticmethod
    def _feedback_result(db, identifier, suggestion_source_id):
        return db.execute(
            "SELECT id,content FROM sources WHERE COALESCE(person_id,'')=? AND kind='suggestion-result' AND digest=?",
            (identifier, sha(suggestion_source_id)),
        ).fetchone()

    def last_suggestion(self, identifier):
        db = self.s.db
        rows = db.execute(
            "SELECT id,content FROM sources WHERE COALESCE(person_id,'')=? "
            "AND kind='suggestion' AND sent=0 ORDER BY rowid DESC", (identifier,))
        for row in rows:
            data = json.loads(row['content'])
            if self._owned_chat(db, identifier, data.get('chat_source_id')):
                return dict(data, source_id=row['id'],
                            feedback_recorded=self._feedback_result(db, identifier, row['id']) is not None)
        return None

    def style_switches(self, global_config=None):
        if global_config is None:
            global_config = self.s.get_config('global')
        notices = dict(self.s.db.execute(
            'SELECT scope,value FROM revisions WHERE scope IN (?,?)', (NOTICE_SCOPE, PENDING_NOTICE)))
        return dict({key: global_config.get(key, default) for key, default in STYLE_DEFAULTS.items()},
                    notice_shown=bool(notices.get(NOTICE_SCOPE)),
                    notice_pending=bool(notices.get(PENDING_NOTICE)))

    @staticmethod
    def _style_samples(db):
        return {row['id']: dict(json.loads(row['content']), event_group=row['event_group'])
                for row in db.execute("SELECT id,content,event_group FROM sources "
                                      "WHERE ((person_id='SELF' AND kind='style-sample') OR kind='style-archive') AND sent=1 ORDER BY rowid")}

    @staticmethod
    def _style_claims(db):
        return db.execute("SELECT id,content,confidence,status FROM claims WHERE person_id='SELF' AND reason=?",
                          (STYLE_REASON,)).fetchall()

    def voice_style(self, identifier, *, global_config=None, person_config=None):
        samples = self._style_samples(self.s.db).values()
        stats = sample_stats(samples)
        to_person = [sample for sample in samples if sample.get('person_id') == identifier]
        tuning_samples = sample_stats(to_person)
        tuning_ready = style_ready(tuning_samples)
        ready = style_ready(stats)
        if person_config is None:
            person_config = self.s.get_config(identifier) if identifier not in (None, 'SELF') else {}
        tuning = person_config.get('style_tuning', {}) if identifier not in (None, 'SELF') else {}
        descriptions = {}
        active = {}
        for claim in self._style_claims(self.s.db):
            key = STYLE_LABELS[claim_label(claim['content'])]
            descriptions[key] = claim['content'].partition(']')[2].strip()
            if ready and claim['status'] == 'active':
                active[key] = descriptions[key]
        tuning = tuning if isinstance(tuning, dict) else {}
        deltas = {key: value for key, value in (tuning.items() if tuning_ready else ())
                  if key in STYLE_FIELDS and isinstance(value, str) and value != descriptions.get(key)}
        if identifier not in (None, 'SELF'):
            deltas.update(person_config.get('style_tuning_explicit', {}))
        # How the user writes to this person comes first; otherwise fall back to everyone.
        metrics = (style_metrics(to_person) if tuning_ready else None) or (style_metrics(samples) if ready else None)
        return {**self.style_switches(global_config), 'samples': stats, 'ready': ready,
                'tuning_samples': tuning_samples, 'tuning_ready': tuning_ready,
                'global': active, 'style_tuning': deltas, 'metrics': metrics}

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

    def _write_style_ops(self, db, updates, sample_id, samples):
        existing = {claim_label(row['content']): row for row in self._style_claims(db)}
        changed = False
        for label, (content, sources) in updates.items():
            previous = existing.get(label)
            refs = {sample_id, *sources}
            if previous and previous['content'] == content:
                historical = {row[0] for row in db.execute('SELECT source_id FROM claim_sources WHERE claim_id=?',
                                                           (previous['id'],))}
                if refs <= historical:
                    continue
                refs.update(historical & samples.keys())
            else:
                # Adopt an identical older manual entry without treating its old raw sources as style evidence.
                identical = db.execute("SELECT id FROM claims WHERE person_id='SELF' AND content=?", (content,)).fetchone()
                if identical:
                    if previous:
                        db.execute('DELETE FROM claims WHERE id=?', (previous['id'],))
                    previous = identical
            self._write_claim(db, 'SELF', previous['id'] if previous else None, content, refs,
                              'fact', 'low', STYLE_REASON, 'pending')
            changed = True
        return changed

    def _refresh_style_claims(self, db, samples):
        removed = []
        global_ready = None
        for claim in self._style_claims(db):
            surviving = [samples[row[0]] for row in db.execute(
                'SELECT source_id FROM claim_sources WHERE claim_id=?', (claim['id'],),
            ) if row[0] in samples]
            if not surviving:
                db.execute('DELETE FROM claims WHERE id=?', (claim['id'],))
                removed.append(claim['id'])
                continue
            if any('user_parts' in m for sample in surviving for m in sample['messages']):
                if global_ready is None:
                    global_ready = style_ready(sample_stats(samples.values()))
                ready = global_ready
            else:
                ready = style_ready(sample_stats(surviving))
            confidence, status = ('medium', 'active') if ready else ('low', 'pending')
            if (confidence, status) != (claim['confidence'], claim['status']):
                db.execute('UPDATE claims SET confidence=?,status=?,updated_at=? WHERE id=?',
                           (confidence, status, now(), claim['id']))
        return removed

    @staticmethod
    def _style_deliveries(db, owner, event_group):
        processed = datetime.fromisoformat(now())
        cutoff = processed - timedelta(days=30)
        rows = db.execute("SELECT id,content,created_at FROM sources WHERE person_id=? "
                          "AND kind='suggestion' AND sent=0 AND event_group<>? ORDER BY rowid DESC",
                          (owner, event_group))
        deliveries = []
        rounds = 0
        for row in rows:
            data = json.loads(row['content'])
            if not data.get('chat_source_id'):
                continue
            times = data.get('version_times')
            for number, version in reversed(list(enumerate(data.get('versions') or [data], 1))):
                generated = times[number - 1] if times else row['created_at']
                if cutoff <= datetime.fromisoformat(generated) <= processed:
                    deliveries.append((row['id'], number, version))
            rounds += 1
            if rounds == 30:
                break
        return deliveries[::-1]

    def style_notice_ack(self):
        try:
            with self.s.write('person:SELF') as db:
                if not self.s.revision(PENDING_NOTICE):
                    raise NoMemoryChange(self.style_switches())
                db.execute('DELETE FROM revisions WHERE scope=?', (PENDING_NOTICE,))
                self.s.advance_revision(NOTICE_SCOPE)
        except NoMemoryChange as unchanged:
            return unchanged.receipt
        return self.style_switches()

    @staticmethod
    def _previous_delivery(db, identifier, before, *, followup=False):
        origin = db.execute("SELECT id,rowid,content,digest FROM sources WHERE person_id=? AND kind='chat' AND sent=1 "
                            "AND digest NOT LIKE 'bubbles:import:%' AND rowid<? ORDER BY rowid DESC LIMIT 1",
                            (identifier, before)).fetchone()
        row = origin and db.execute(
            "SELECT id,content,rowid FROM sources WHERE person_id=? AND kind='suggestion' AND sent=0 "
            "AND rowid>? AND rowid<? ORDER BY rowid DESC LIMIT 1",
            (identifier, origin['rowid'], before)).fetchone()
        data = json.loads(row['content']) if row else None
        if not data or data.get('chat_source_id') != origin['id']:
            if (followup and origin and origin['digest'].startswith('bubbles:')
                    and json.loads(origin['content']).get('followup_pending') is True):
                return Memory._previous_delivery(db, identifier, origin['rowid'])
            return None, None
        return row, data

    def style_update(self, chat_source_id, messages=None, ops=None, tuning=None, groups=None, chat_id=None):
        chat_source_id = text(chat_source_id, 80)
        try:
            with self.s.write('person:SELF') as db:
                chat = db.execute("SELECT rowid,person_id,content,digest,event_group FROM sources "
                                  "WHERE id=? AND kind='chat' AND sent=1 AND person_id<>'SELF'",
                                  (chat_source_id,)).fetchone()
                if chat is None:
                    raise Error('style-update needs a saved one-to-one private chat with a person')
                owner = chat['person_id']
                switches = self.style_switches()
                blocked = db.execute("SELECT 1 FROM sources WHERE person_id=? AND kind='style-off' "
                                     "AND event_group=?", (owner, chat_source_id)).fetchone()
                if not blocked and not switches['style_learning']:
                    raise StyleLearningDisabled('风格学习已关闭，未保存样本。可随时说“开启风格学习”。')
                samples = self._style_samples(db)
                if blocked:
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
                           'samples': stats, 'ready': style_ready(stats),
                           'show_notice': switches['notice_pending'] and switches['style_learning_notice'],
                           'removed_source_refs': []}
                if not chat['digest'].startswith('bubbles:'):
                    receipt['status'] = 'legacy_transcript_not_sampled'
                    raise NoMemoryChange(receipt)
                bubbles = json.loads(chat['content'])['bubbles']
                previous = self._previous_delivery(db, owner, chat['rowid'])[1] if groups else None
                decisions = verified_groups(bubbles, groups, len(previous['versions']) if previous else 0)
                if messages is None and decisions:
                    requested = sorted(i for run in decisions for i in run)
                else:
                    requested = verified_messages(bubbles, messages, TRANSCRIPT_LIMIT)
                if isinstance(chat_id, str):
                    topic_ids = {i: text(chat_id, 120) for i in requested}
                elif isinstance(chat_id, dict):
                    valid_lines = {str(i + 1): i for i in requested}
                    if set(chat_id) - valid_lines.keys():
                        raise Error('chat_id keys must be 1-based selected bubble lines')
                    topic_ids = {valid_lines[line]: text(value, 120) for line, value in chat_id.items()}
                elif chat_id is None:
                    topic_ids = {}
                else:
                    raise Error('chat_id must be a string or a per-line object')
                digest = sha(chat_source_id)
                existing = self._find_source(db, 'SELF', 'style-sample', digest)
                old = samples[existing[0]]['messages'] if existing else []
                by_line = {m['line']: m for m in old}
                seen = {normalized_words(m['text']) for sample in samples.values()
                        if sample.get('person_id') == owner for m in sample['messages'] if 'text' in m}
                accepted = has_own = False
                deliveries = self._style_deliveries(db, owner, chat['event_group'])
                off = self._off_words(db, owner)
                for i, outcome in classify_messages(bubbles, requested, deliveries, decisions):
                    if 'type' in bubbles[i]:
                        receipt['messages'].append(outcome)
                        continue
                    words = bubbles[i]['text']
                    topic = topic_ids.get(i, bubbles[i].get('chat_id', chat['event_group']))
                    key = normalized_words(words)
                    if key in off:
                        receipt['messages'].append(dict(line=i + 1, kind='learning_was_off', learnable=False))
                        continue
                    receipt['messages'].append(outcome)
                    if not outcome['learnable']:
                        continue
                    if outcome['user_parts']:
                        entry = dict(line=i, kind=outcome['kind'], adoption=outcome['adoption'],
                                     user_parts=outcome['user_parts'], chat_id=topic)
                        if outcome.get('edits'):
                            entry['edits'] = outcome['edits']
                        by_line.setdefault(i, entry)
                        accepted = True
                        continue
                    if key in seen and i not in by_line:
                        outcome['duplicate'] = True
                        continue
                    seen.add(key)
                    accepted = True
                    stored = by_line.setdefault(i, dict(line=i, text=words, kind=outcome['kind'], chat_id=topic))
                    has_own |= 'text' in stored
                refs = {m['suggestion_source_id'] for m in receipt['messages'] if 'suggestion_source_id' in m}
                if len(refs) == 1:
                    receipt['suggestion_source_id'] = refs.pop()
                if not accepted:
                    raise NoMemoryChange(receipt)
                if not has_own:
                    updates.pop('风格:句长', None)
                    if tuning is not None:
                        tuning = {k: v for k, v in tuning.items() if k != 'length'} or None
                kept = [by_line[i] for i in sorted(by_line)]
                changed = old != kept
                if db.execute("SELECT 1 FROM tombstones WHERE id='SELF'").fetchone():
                    raise Error('SELF was deleted; explicit recreation is required')
                db.execute("INSERT OR IGNORE INTO people VALUES('SELF', '[]')")
                sample = dict(chat_source_id=chat_source_id, person_id=owner, messages=kept)
                if existing:
                    sample_id = existing[0]
                    if changed:
                        db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(sample), sample_id))
                else:
                    sample_id = self._insert_source(db, 'SELF', 'style-sample', canonical(sample),
                                                    digest, chat['event_group'])
                samples[sample_id] = dict(sample, event_group=chat['event_group'])
                claims_changed = self._write_style_ops(db, updates, sample_id, samples)
                if changed or claims_changed:
                    self._refresh_style_claims(db, samples)
                tuning_changed = False
                if tuning is not None:
                    current = self.s.get_config(owner).get('style_tuning', {})
                    merged = self.s.patch_configuration(db, owner, {'style_tuning': tuning})
                    if current != merged['style_tuning']:
                        self.s.advance_revision('config:' + owner)
                        tuning_changed = True
                show_notice = switches['style_learning_notice'] and not switches['notice_shown']
                new_notice = show_notice and not switches['notice_pending']
                if new_notice:
                    self.s.advance_revision(PENDING_NOTICE)
                stats = sample_stats(samples.values())
                receipt.update(sample_source_id=sample_id, samples=stats, ready=style_ready(stats),
                               show_notice=show_notice)
                if not (changed or claims_changed or tuning_changed or new_notice):
                    raise NoMemoryChange(receipt)
        except NoMemoryChange as unchanged:
            return unchanged.receipt
        return receipt

    def style_reset(self):
        with self.s.write('person:SELF') as db:
            removed = db.executemany("DELETE FROM claims WHERE person_id='SELF' AND content LIKE ?",
                                     ((f'[{label}]%',) for label in STYLE_DIMENSIONS)).rowcount
            samples = db.execute("DELETE FROM sources WHERE (person_id='SELF' AND kind='style-sample') OR kind='style-archive'").rowcount
            configs = db.execute("SELECT scope,data FROM config WHERE typeof(scope)='text' "
                                 "AND scope NOT IN ('SELF','global')").fetchall()
            for row in configs:
                if any(json.loads(row['data']).get(key) for key in ('style_tuning', 'style_tuning_explicit')):
                    self.s.patch_configuration(db, row['scope'], {'style_tuning': {}, 'style_tuning_explicit': {}})
                    self.s.advance_revision('config:' + row['scope'])
        return {'reset': True, 'claims_removed': removed, 'samples_removed': samples}

    def feedback_record(self, identifier, chat_source_id, suggestion_source_id, result=None,
                        sent_reply=None, reaction=None, cards=None, category=None, suggestion_version=None, groups=None, reply_number=None, followup=False):
        person_id(identifier)
        if result is not None and (not isinstance(result, str) or result not in RESULTS):
            raise Error('feedback result must be verbatim, edited, unused or unknown')
        def skip(reason):
            return dict(result='unknown', recorded=False, reason=reason, **Match().fields())

        if result == 'unknown' or (result is None and sent_reply is None and groups is None):
            return skip('undecided')
        sent = sent_reply if isinstance(sent_reply, list) else [sent_reply] if sent_reply is not None else []
        if sent_reply is not None and (not sent or any(not sticker(m) and (not isinstance(m, str) or not m.strip()) for m in sent)):
            raise Error('sent_reply requires nonempty messages')
        try:
            with self.s.write('person:' + identifier) as db:
                chat = self._owned_chat(db, identifier, chat_source_id)
                if not chat:
                    raise Error('feedback requires an owned, sent chat source')
                if type(followup) is not bool:
                    raise Error('followup must be a boolean')
                row, data = self._previous_delivery(db, identifier, chat['rowid'], followup=followup)
                if not row:
                    raise NoMemoryChange(skip('no_previous_suggestion'))
                if row['id'] != suggestion_source_id:
                    raise Error('feedback requires this person’s latest suggestion bound to an earlier chat')
                if data['event_group'] == chat['event_group']:
                    raise Error('feedback requires a different event_group from the suggestion’s chat')
                versions = data['versions']
                model, model_version = Match(), None
                if groups is not None:
                    source = db.execute("SELECT digest,content FROM sources WHERE id=?", (chat_source_id,)).fetchone()
                    if not source['digest'].startswith('bubbles:'):
                        raise Error('model groups need a structured chat')
                    bubbles = json.loads(source['content'])['bubbles']
                    decisions = verified_groups(bubbles, groups, len(versions))
                    if len(decisions) != 1:
                        raise Error('feedback-record takes one matching run')
                    run, (model, model_version) = next(iter(decisions.items()))
                    actual = [bubble_value(bubbles[i]) for i in run]
                    if sent and sent != actual:
                        raise Error('sent_reply must match the saved group')
                    sent = actual
                    if sent_reply is None:
                        sent_reply = actual
                match = best_match(versions, sent)
                if not match.judged_by:
                    match = model
                    if model_version is not None:
                        if suggestion_version is not None and suggestion_version != model_version:
                            raise Error('conflicting suggestion versions')
                        suggestion_version = model_version
                version = match.version
                if result == 'verbatim' and not sent:
                    raise Error('verbatim feedback requires sent_reply for comparison')
                explicit = result is not None
                result = result or match.result
                if result == 'unknown':
                    raise NoMemoryChange(skip('undecided'))
                if version is None and suggestion_version is None and len(versions) == 1:
                    version = 1
                if suggestion_version is not None:
                    if version is not None and suggestion_version != version:
                        raise Error('suggestion_version must match the closest delivery when sent_reply is supplied')
                    version = suggestion_version
                if type(version) is not int or not 1 <= version <= len(versions):
                    raise Error('provide sent_reply or the matching 1-based suggestion_version')
                delivery = versions[version - 1]
                index = match.reply_index
                if reply_number is not None:
                    if type(reply_number) is not int or not 1 <= reply_number <= len(delivery['replies']):
                        raise Error('reply_number must identify a reply in the matching delivery')
                    if index is not None and index != reply_number - 1:
                        raise Error('reply_number conflicts with the matched reply')
                    index = reply_number - 1
                per_reply = delivery.get('reply_cards')
                delivered_cards = delivery['cards']
                if per_reply is not None:
                    if index is not None:
                        delivered_cards = per_reply[index]
                    elif cards is None and any(group != per_reply[0] for group in per_reply[1:]):
                        delivered_cards = []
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
                metrics = match.fields()
                if explicit:
                    metrics['judged_by'] = 'user'
                if match.nontext:
                    metrics['sent_reply'] = sent_reply
                payload = {
                    **metrics, 'result': result, 'cards': cards, 'category': category, 'reaction': reaction,
                    'suggestion_version': version,
                    'suggestion_source_id': suggestion_source_id, 'chat_source_id': chat_source_id,
                    'event_group': chat['event_group'],
                }
                previous = self._feedback_result(db, identifier, suggestion_source_id)
                pending_cards = cards
                if previous:
                    prior = json.loads(previous['content'])
                    warnings = prior.pop('warnings', [])
                    pending_cards = prior.pop('skipped_cards', [])
                    for field, value in metrics.items():
                        prior.setdefault(field, value)
                    if prior['judged_by'] == 'user' and not explicit:
                        metrics['judged_by'] = payload['judged_by'] = 'user'
                    if prior != payload:
                        raise Error('this suggestion already has a different recorded result')
                    if not pending_cards:
                        raise NoMemoryChange(dict(result=result, recorded=True, duplicate=True, changes=[],
                                                  suggestion_version=version, cards=cards, **metrics, warnings=warnings,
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
                for card in pending_cards:
                    if result in USED_RESULTS:
                        key = (card, category)
                        change = self._write_feedback_reaction(
                            db, identifier, key, observations[key], reuse_same_card=previous is None,
                        )
                        if change is None:
                            skipped_cards.append(card)
                            warnings.add('反应栏已满，未新增条目')
                        else:
                            changes.append(change)
                    else:
                        previous_chat = self._previous_unused_chat(db, identifier, row['rowid'], card)
                        content = f'[待核实] [{card}] 本人连续两次未采用，核对该卡的适用场景'
                        if previous_chat and not self._find_claim(db, identifier, content):
                            claims = self._feedback_claims(db, identifier)
                            if self._feedback_has_room(claims, '待核实'):
                                self._write_claim(db, identifier, None, content, [previous_chat, chat_source_id],
                                                  'inference', 'low', 'hypothesis', 'pending')
                                changes.append(content)
                            else:
                                warnings.add('待核实栏已满，未新增条目')
                receipt = dict(result=result, recorded=True, duplicate=previous is not None, changes=changes,
                               suggestion_version=version, cards=cards, **metrics, warnings=sorted(warnings),
                               skipped_cards=skipped_cards)
                if previous and not changes:
                    raise NoMemoryChange(receipt)
                payload.update(warnings=receipt['warnings'], skipped_cards=skipped_cards)
                db.execute('UPDATE sources SET content=? WHERE id=?',
                           (canonical(payload), previous['id'] if previous else result_id))
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return receipt

    def _previous_unused_chat(self, db, identifier, before, card):
        previous = db.execute(
            "SELECT id,content FROM sources WHERE COALESCE(person_id,'')=? AND kind='suggestion' "
            "AND sent=0 AND rowid<? ORDER BY rowid DESC", (identifier, before),
        )
        for item in previous:
            data = json.loads(item['content'])
            if not any(card in delivery['cards'] for delivery in data.get('versions', ())):
                continue
            row = self._feedback_result(db, identifier, item['id'])
            outcome = json.loads(row['content']) if row else None
            if outcome and outcome['result'] == 'unused' and card in outcome['cards']:
                return outcome['chat_source_id']
            break
        return None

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
            "ORDER BY c.rowid DESC,r.rowid DESC",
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
            self._validate_claim(db, identifier, source_refs, evidence_type, confidence, reason, status, content)
            existing = self._find_claim(db, identifier, content)
            if existing and preserve_existing:
                return {'claim_id': existing['id'], 'preserved_existing': True, 'legacy_cleaned': legacy_cleaned}
            if existing and claim_id is None:
                claim_id = existing['id']
            if claim_id:
                previous = self._find_claim(db, identifier, claim_id, by_id=True)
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
            if claim_dimension(content) in {'反应', '对方说话风格'}:
                self._check_profile_capacity(db, identifier)
        return {'claim_id':claim_id,'revision':self.s.revision('person:'+identifier),
                'legacy_cleaned':legacy_cleaned}

    def _validate_claim(self, db, identifier, source_refs, evidence_type, confidence, reason, status, content):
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
        if claim_dimension(content) == '对方说话风格':
            validate_claim_scope(identifier, content)
            if len(self._other_style_topics(db, identifier, source_refs)) < 2:
                raise Error('other-person speaking style needs their messages from two topics')
        elif reason == 'stable_pattern' and len({row['event_group'] for row in evidence}) < 2:
            raise Error('stable pattern needs independent contexts')

    @staticmethod
    def _other_style_topics(db, identifier, source_refs):
        topics = set()
        for source_id in source_refs:
            row = db.execute("SELECT content,digest,event_group FROM sources WHERE id=? AND person_id=? "
                             "AND sent=1 AND kind='chat'", (source_id, identifier)).fetchone()
            if row is None:
                continue
            if row['digest'].startswith('bubbles:'):
                topics.update(b.get('chat_id', row['event_group']) for b in json.loads(row['content'])['bubbles']
                              if b['speaker'] == '对方' and b.get('text'))
            elif any(line.strip().startswith(('对方：', '对方:')) for line in row['content'].splitlines()):
                topics.add(row['event_group'])
        return topics

    @staticmethod
    def _claim_evidence(db, identifier, source_refs):
        evidence = []
        for ref in dict.fromkeys(source_refs):
            row = db.execute(
                'SELECT id,event_group,created_at,rowid AS insertion_order FROM sources '
                "WHERE id=? AND person_id=? AND sent=1 AND kind<>'style-sample'",
                (ref, identifier),
            ).fetchone()
            if not row:
                raise Error('missing, draft, or cross-person evidence')
            evidence.append(row)
        return evidence

    @staticmethod
    def _find_claim(db, identifier, value, *, by_id=False):
        key = 'c.id' if by_id else 'c.content'
        row = db.execute(f'SELECT c.* FROM claims c WHERE c.person_id=? AND {key}=? AND {VALID_CLAIM_SQL}',
                         (identifier, value)).fetchone()
        if by_id and row is None:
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
        db.executemany('INSERT INTO claim_sources VALUES(?,?)', [(claim_id, ref) for ref in set(source_refs)])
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
                round_number, _ = self._chat_round(db, identifier)
                if duplicate:
                    marked = self._mark_learning_off(db, identifier, duplicate['id'])
                    repaired = bool(marked or legacy_cleaned or legacy_unlinked)
                    receipt = {'source_id': duplicate['id'], 'duplicate': True, 'revision': expected + repaired,
                               'round': round_number, 'changes': changes, 'legacy_cleaned': legacy_cleaned,
                               'summary': '重复聊天，已标记关闭期' if marked else (
                                   '重复聊天，已清理旧数据' if repaired else '重复聊天，无变化'),
                               'unlinked_source_ids': []}
                    if repaired:
                        return receipt
                    raise NoMemoryChange(receipt)
                source_id = self._insert_source(db, identifier, 'chat', content, digest, group)
                self._mark_learning_off(db, identifier, source_id)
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
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return {'source_id': source_id, 'duplicate': False, 'revision': expected + 1,
                'round': round_number + 1, 'changes': changes, 'summary': change_summary(changes),
                'legacy_cleaned': legacy_cleaned,
                'unlinked_source_ids': list(dict.fromkeys(unlinked_source_ids))}

    @staticmethod
    def _profile_chat(source):
        if isinstance(source, dict) and 'chat_type' in source:
            raise Error('Profile updates support only one-to-one private chats. '
                        'Skip profile updates for group chats. For a private chat, send kind, content or bubbles, and event_group.')
        if (not isinstance(source, dict) or source.get('kind') != 'chat'
                or set(source) - {'followup_pending'} not in ({'kind', 'content', 'event_group'},
                    {'kind', 'bubbles', 'event_group'})):
            raise Error('private chat source needs kind set to chat, content or bubbles, and event_group')
        followup_pending = source.get('followup_pending', False)
        if type(followup_pending) is not bool or (followup_pending and 'bubbles' not in source):
            raise Error('followup_pending requires structured chat bubbles')
        if 'bubbles' in source:
            if not isinstance(source['bubbles'], list) or not source['bubbles']:
                raise Error('expected a nonempty list of bubbles')
            bubbles = []
            for item in source['bubbles']:
                if not isinstance(item, dict) or item.get('speaker') not in ('我', '对方'):
                    raise Error('invalid private chat bubble')
                if 'type' in item:
                    sticker(bubble_value(item))
                    bubble = dict(item)
                elif not set(item) - {'speaker', 'text', 'id', 'chat_id'}:
                    bubble = dict(speaker=item['speaker'], text=text(item.get('text'), TRANSCRIPT_LIMIT))
                else:
                    raise Error('invalid private chat bubble')
                if 'id' in item:
                    bubble['id'] = text(item['id'], 120)
                if 'chat_id' in item:
                    bubble['chat_id'] = text(item['chat_id'], 120)
                bubbles.append(bubble)
            transcript = text('\n'.join(f"{b['speaker']}：{b.get('text', '')}" for b in bubbles), TRANSCRIPT_LIMIT)
            statements = [b['text'] for b in bubbles if b['speaker'] == '对方' and 'text' in b]
            # A plain source-add digest can never opt into the structured format.
            payload = dict(content=transcript, bubbles=bubbles)
            if followup_pending:
                payload['followup_pending'] = True
            payload = canonical(payload)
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
        match = self._find_claim(db, identifier, content)
        existing = self._find_claim(db, identifier, claim_id, by_id=True) if claim_id is not None else match
        existing_id = existing['id'] if existing else None
        if match and match['id'] != existing_id:
            raise Error('another claim already has this conclusion')
        merge_from = [] if merge_from is None else merge_from
        if (not isinstance(merge_from, list) or len(merge_from) >= MAX_PROFILE_CHANGES or
                any(not isinstance(ref, str) for ref in merge_from) or
                len(set(merge_from)) != len(merge_from) or existing_id in merge_from or
                (merge_from and existing is None)):
            raise Error('merge_from must list distinct, other claims to combine into an existing claim')
        merged = [self._find_claim(db, identifier, ref, by_id=True) for ref in merge_from]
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
            historical.sort(key=lambda row: (row['created_at'], row['insertion_order']), reverse=True)
            historical_ids = [row['id'] for row in historical]
            refs = [source_id, *historical_ids[:MAX_SOURCE_REFS - 1]]
            unlinked = historical_ids[MAX_SOURCE_REFS - 1:]
        self._validate_claim(db, identifier, refs, evidence_type, confidence, reason, status, content)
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
            claim['event_group_count'] = len({ref['event_group'] for ref in evidence})
            if dimension == '对方说话风格':
                topics = self._other_style_topics(self.s.db, identifier, claim['source_refs'])
                claim['event_group_count'] = len(topics)
                if len(topics) < 2 and claim['status'] == 'active':
                    claim['status'] = 'pending'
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
            details = ['待核实'] if dimension == '对方说话风格' and claim['status'] == 'pending' else []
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
        style['global_persona'] = self.s.get_config('SELF').get('persona')
        style['person_persona'] = self.s.get_config(identifier).get('persona') if identifier != 'SELF' else None
        for key in ('global_persona', 'person_persona'):
            if style[key]:
                style[key] = LOCAL_PATH.sub('[路径已省略]', style[key])[:40]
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
            "SELECT id,content FROM sources WHERE person_id IS ? AND kind='suggestion' AND event_group=?",
            (identifier, event_group),
        )
        bound = []
        for row in suggestions:
            data = json.loads(row['content'])
            if data.get('chat_source_id') == source_id:
                bound.append(row['id'])
        removed = {}
        for related in [source_id, *bound]:
            for row in db.execute(
                "SELECT id,content FROM sources WHERE person_id IS ? AND kind='suggestion-result' AND "
                "(id=? OR substr(event_group,1,instr(event_group,':')-1)=? "
                "OR substr(event_group,instr(event_group,':')+1)=?)",
                (identifier, related, related, related),
            ):
                removed[row['id']] = json.loads(row['content'])
        db.executemany('DELETE FROM sources WHERE id=?', [(item,) for item in [*bound, *removed] if item != source_id])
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
        for person, keys in keys_by_person.items():
            observations = self._reaction_events(db, person)
            matching = {}
            for claim in db.execute(
                "SELECT id,person_id,content,status FROM claims WHERE person_id=? AND content LIKE '[反应] [V%' "
                "ORDER BY updated_at,id", (person,),
            ):
                match = REACTION_CLAIM.fullmatch(claim['content'])
                if match and match.groups() in keys:
                    matching.setdefault(match.groups(), []).append(claim)
            for key, claims in matching.items():
                if key in observations:
                    self._save_feedback_reaction(db, person, key, observations[key], claims, status=claims[0]['status'])
                    rebuilt.append(claims[0])
                    removed.extend(claims[1:])
                else:
                    removed.extend(claims)
        return general, rebuilt, removed

    def _delete_style_samples(self, db, chat_source_ids, delete_samples):
        anonymous_topics = {}
        live_topics = set()
        if not delete_samples:
            removed = {sha(source_id) for source_id in chat_source_ids}
            rows = db.execute("SELECT content,event_group,digest FROM sources WHERE person_id='SELF' "
                              "AND kind='style-sample' AND sent=1 ORDER BY rowid")
            _, live_topics = sample_count_keys(
                dict(json.loads(row['content']), event_group=row['event_group'])
                for row in rows if row['digest'] not in removed
            )
        count = 0
        for source_id in chat_source_ids:
            row = db.execute("SELECT id,content,event_group FROM sources WHERE person_id='SELF' "
                             "AND kind='style-sample' AND digest=?", (sha(source_id),)).fetchone()
            if row is None:
                continue
            if not delete_samples:
                sample = json.loads(row['content'])
                messages = []
                for original in sample['messages']:
                    topic = original.get('chat_id', row['event_group'])
                    key = (sample['person_id'], topic)
                    if key not in anonymous_topics:
                        anonymous_topics[key] = uuid.uuid4().hex
                    message = {k: original[k] for k in ('text', 'kind', 'adoption', 'user_parts', 'edits')
                               if k in original}
                    message['chat_id'] = anonymous_topics[key]
                    if key in live_topics:
                        message['count_chat'] = False
                    messages.append(message)
                archive_id = self._insert_source(db, None, 'style-archive',
                                                 canonical({'messages': messages}),
                                                 uuid.uuid4().hex, uuid.uuid4().hex)
                db.execute('UPDATE claim_sources SET source_id=? WHERE source_id=?', (archive_id, row['id']))
            db.execute('DELETE FROM sources WHERE id=?', (row['id'],))
            count += 1
        return count

    def _remove_import_files(self, chat_source_ids):
        directories = []
        for source_id in chat_source_ids:
            if not re.fullmatch(r'S[0-9a-f]{32}', source_id):
                continue
            directory = private_path(self.s.root / 'import-attachments' / source_id)
            if not directory.exists():
                continue
            files = list(directory.iterdir())
            if any(not re.fullmatch(r'[0-9a-f]{32}', f.name) or f.is_symlink() or not f.is_file()
                   for f in files):
                raise Error('unexpected file in managed attachment directory')
            directories.append((directory, files))
        for directory, files in directories:
            for file in files:
                file.unlink(missing_ok=True)
            directory.rmdir()

    def delete_source(self, source_id, retain_anonymized=None, delete_samples=False):
        if type(delete_samples) is not bool:
            raise Error('delete_samples must be a boolean')
        if retain_anonymized is not None:
            retain_anonymized=text(retain_anonymized,1000)
            require_unstructured_claim(retain_anonymized)
        row=self.s.db.execute('SELECT person_id,event_group,kind FROM sources WHERE id=?',(source_id,)).fetchone()
        if not row:
            raise Error('source not found; nothing deleted')
        if row['kind'] in ('style-off', 'style-fingerprint', 'style-off-fingerprint'):
            raise Error('internal style records are managed with their sources')
        identifier=row[0]
        kept = []
        with self.s.write('person:'+identifier if identifier else 'knowledge') as db:
            legacy_cleaned = 0
            if identifier is not None:
                legacy_cleaned, _ = self._clean_legacy_claims(db, identifier)
            existing = None
            if retain_anonymized is not None and identifier is not None:
                existing = self._find_claim(db, identifier, retain_anonymized)
            affected = db.execute(
                'SELECT c.id,c.person_id,c.content FROM claim_sources cs JOIN claims c ON c.id=cs.claim_id '
                'WHERE cs.source_id=? AND c.reason<>?', (source_id, STYLE_REASON),
            ).fetchall()
            removed_keys = self._delete_bound_feedback(db, identifier, source_id, row['event_group'])
            if row['kind'] == 'chat':
                db.execute("DELETE FROM sources WHERE person_id=? AND kind='style-off' "
                           "AND event_group=?", (identifier, source_id))
            derived = self._delete_style_samples(db, [source_id], delete_samples) if row['kind'] == 'chat' else 0
            if not db.execute('DELETE FROM sources WHERE id=?', (source_id,)).rowcount:
                raise Error('source not found; nothing deleted')
            styles_removed = []
            if derived or row['kind'] in {'style-sample', 'style-archive'}:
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
            if row['kind'] == 'chat':
                self._remove_import_files([source_id])
        return {'source_deleted':True,'claims_removed':[claim['id'] for claim in orphans] + styles_removed,'claims_retained':kept,
                'legacy_cleaned':legacy_cleaned,
                'boundary':'local managed records only; external originals and platform backups are outside this operation'}

    def delete_person(self, identifier, expected, delete_samples=False):
        if type(delete_samples) is not bool:
            raise Error('delete_samples must be a boolean')
        person_id(identifier)
        expected_version(expected)
        with self.s.write('person:'+identifier,expected) as db:
            if not db.execute('SELECT 1 FROM people WHERE id=?',(identifier,)).fetchone():
                raise Error('person not found')
            affected = db.execute(
                'SELECT DISTINCT c.id,c.person_id,c.content FROM sources s JOIN claim_sources cs ON cs.source_id=s.id '
                'JOIN claims c ON c.id=cs.claim_id WHERE s.person_id=? AND c.person_id<>?',
                (identifier, identifier),
            ).fetchall()
            db.execute('DELETE FROM extension_history WHERE scope=?',(identifier,))
            db.execute('DELETE FROM extensions WHERE scope=?',(identifier,))
            db.execute('DELETE FROM config WHERE scope=?',(identifier,))
            chat_ids = [row[0] for row in db.execute("SELECT id FROM sources WHERE person_id=? AND kind='chat'",
                                                    (identifier,))]
            derived = self._delete_style_samples(db, chat_ids, delete_samples)
            if identifier == 'SELF':
                db.execute("DELETE FROM sources WHERE kind='style-archive'")
            db.execute('DELETE FROM people WHERE id=?',(identifier,))
            if derived and identifier != 'SELF':
                self._refresh_style_claims(db, self._style_samples(db))
                self.s.advance_revision('person:SELF')
            if identifier == 'SELF':
                db.execute('DELETE FROM revisions WHERE scope IN (?,?)', (NOTICE_SCOPE, PENDING_NOTICE))
            affected, rebuilt, removed_reactions = self._rebuild_deleted_reactions(db, affected, identifier)
            orphans = [claim for claim in affected if not self._has_owned_evidence(db, claim)]
            self._remove_unsupported_claims(db, [*orphans, *removed_reactions], identifier, rebuilt)
            db.execute('INSERT OR REPLACE INTO tombstones VALUES(?,?)',(identifier,now()))
            db.execute('DELETE FROM revisions WHERE scope IN (?,?)',('config:'+identifier,'extension:'+identifier))
            self._remove_import_files(chat_ids)
        return {'person_deleted':True,'scope':'profile, evidence, extensions, configuration, aliases, local cache',
                'boundary':'external originals, prior exports and platform versions are not remotely erased'}
