"""Profile & Memory: compact claims are separate from retained evidence."""
import json
import re
import uuid
from .integrity import Error, canonical, now, person_id, sha, text, expected_version
from .feedback import (REACTION_CLAIM, RESULTS, SUGGESTION_FIELDS, USED_RESULTS,
                       card_ids, classify_reply, reaction_text, suggestion_data)

MAX_CLAIMS = 48
MAX_SOURCE_REFS = 8
TYPES = {'fact','statement','user_statement','inference','unknown'}
REASONS = {'stable_fact','preference','boundary','correction','stable_pattern','reaction','hypothesis'}
DIMENSIONS = ('边界', '基础', '节奏', '投入', '偏好', '反应', '待核实')
STYLE_DIMENSIONS = ('风格:句长', '风格:标点', '风格:口头禅', '风格:表情', '风格:幽默')
DIMENSION_LIMITS = dict.fromkeys(DIMENSIONS[1:], 6)
DIMENSION_LIMITS['反应'] = 12
UNCLASSIFIED = '未分栏'
MAX_PROFILE_CHANGES = 5
TRANSCRIPT_LIMIT = 2 * 1024 * 1024
PROFILE_HEADER = '[SOCIAL-REPLY PROFILE v2.3]'
PROFILE_HEADERS = {'[SOCIAL-REPLY PROFILE v2.2]', PROFILE_HEADER}
PROFILE_END = '[/SOCIAL-REPLY PROFILE]'
VOICE_HEADER = '[SOCIAL-REPLY VOICE v2.3]'
VOICE_END = '[/SOCIAL-REPLY VOICE]'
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
    in_profile = in_voice = saw_profile = saw_voice = False
    for line in text(content, TRANSCRIPT_LIMIT).splitlines():
        line = line.strip()
        if in_voice:
            if line == VOICE_END:
                in_voice = False
        elif in_profile:
            if line == PROFILE_END:
                in_profile = False
            elif line in PROFILE_HEADERS or line == VOICE_HEADER:
                raise CardCheckError('invalid_profile_card', 'Paste one complete profile card')
            elif header is None and line:
                header = line
        elif line == VOICE_HEADER:
            in_voice = saw_voice = True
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
        return {'matched_by': 'identifier'}
    if matches_alias is not None and matches_alias(identifier, target):
        return {'matched_by': 'alias'}
    raise CardCheckError('target_mismatch', 'The pasted profile card does not belong to the current target')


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
                raise Error('suggestion content must contain replies, cards, topic, round and event_group')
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
        digest = sha(content)
        row = self._find_source(self.s.db, identifier, kind, digest)
        if row:
            return {'source_id':row[0],'duplicate':True}
        with self.s.write('person:'+identifier if identifier else 'knowledge') as db:
            source_id = self._insert_source(db, identifier, kind, content, digest,
                                            text(event_group or digest, 120), sent)
        return {'source_id':source_id,'duplicate':False}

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

    def suggestion_record(self, identifier, replies, cards, topic, round, event_group):
        person_id(identifier)
        data = suggestion_data(replies, cards, topic, round, event_group)
        digest = sha(data['event_group'])
        try:
            with self.s.write('person:' + identifier) as db:
                if db.execute('SELECT 1 FROM tombstones WHERE id=?', (identifier,)).fetchone():
                    raise Error('person was deleted; suggestion not recorded')
                if not db.execute('SELECT 1 FROM people WHERE id=?', (identifier,)).fetchone():
                    raise Error('unknown person; explicit creation required')
                duplicate = self._find_source(db, identifier, 'suggestion', digest)
                if duplicate:
                    raise NoMemoryChange({'source_id': duplicate['id'], 'duplicate': True})
                source_id = self._insert_source(db, identifier, 'suggestion', canonical(data),
                                                digest, data['event_group'], sent=False)
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return {'source_id': source_id, 'duplicate': False}

    @staticmethod
    def _latest_suggestion(db, identifier, before=None):
        return db.execute(
            "SELECT id,content,rowid FROM sources WHERE COALESCE(person_id,'')=? "
            "AND kind='suggestion' AND sent=0 AND (? IS NULL OR rowid<?) ORDER BY rowid DESC LIMIT 1",
            (identifier, before, before),
        ).fetchone()

    @staticmethod
    def _feedback_result(db, identifier, suggestion_source_id):
        return db.execute(
            "SELECT content FROM sources WHERE COALESCE(person_id,'')=? AND kind='suggestion-result' AND digest=?",
            (identifier, sha(suggestion_source_id)),
        ).fetchone()

    def last_suggestion(self, identifier):
        row = self._latest_suggestion(self.s.db, identifier)
        if row is None:
            return None
        return dict(json.loads(row['content']), source_id=row['id'],
                    feedback_recorded=self._feedback_result(self.s.db, identifier, row['id']) is not None)

    def feedback_record(self, identifier, chat_source_id, suggestion_source_id, result=None,
                        sent_reply=None, reaction=None, cards=None):
        person_id(identifier)
        if result is not None and (not isinstance(result, str) or result not in RESULTS):
            raise Error('feedback result must be verbatim, edited, unused or unknown')
        if result == 'unknown' or (result is None and sent_reply is None):
            return {'result': 'unknown', 'recorded': False}
        try:
            with self.s.write('person:' + identifier) as db:
                chat = db.execute(
                    "SELECT rowid,event_group FROM sources WHERE id=? AND person_id=? AND kind='chat' AND sent=1",
                    (chat_source_id, identifier),
                ).fetchone()
                if not chat:
                    raise Error('feedback requires an owned, sent chat source')
                suggestion = self._latest_suggestion(db, identifier, before=chat['rowid'])
                if suggestion is None or suggestion['id'] != suggestion_source_id:
                    raise Error('feedback requires this person’s latest suggestion preceding the chat')
                data = json.loads(suggestion['content'])
                result = result or classify_reply(data['replies'], sent_reply)
                if result == 'unknown':
                    raise NoMemoryChange({'result': result, 'recorded': False})
                selected = set(data['cards'] if cards is None else card_ids(cards))
                if selected - set(data['cards']):
                    raise Error('feedback cards must come from the recorded suggestion')
                cards = [card for card in data['cards'] if card in selected]
                reaction = reaction_text(reaction) if result in USED_RESULTS and cards else None
                payload = canonical({
                    'result': result, 'cards': cards, 'reaction': reaction,
                    'suggestion_source_id': suggestion_source_id, 'chat_source_id': chat_source_id,
                    'event_group': chat['event_group'],
                })
                previous = self._feedback_result(db, identifier, suggestion_source_id)
                if previous:
                    if previous['content'] != payload:
                        raise Error('this suggestion already has a different recorded result')
                    raise NoMemoryChange({'result': result, 'recorded': True, 'duplicate': True, 'changes': []})
                self._clean_legacy_claims(db, identifier)
                changes = []
                for card in cards:
                    if result in USED_RESULTS:
                        content = self._write_feedback_reaction(db, identifier, chat_source_id, card, result, reaction)
                        changes.append(content)
                    else:
                        previous_chat = self._previous_unused_chat(db, identifier, suggestion['rowid'], card)
                        content = f'[待核实] [{card}] 本人连续两次未采用，核对该卡的适用场景'
                        if previous_chat and not self._claim_by_content(db, identifier, content):
                            self._write_claim(db, identifier, None, content, [previous_chat, chat_source_id],
                                              'inference', 'low', 'hypothesis', 'pending')
                            changes.append(content)
                self._check_profile_capacity(db, identifier)
                self._insert_source(db, identifier, 'suggestion-result', payload, sha(suggestion_source_id),
                                    f'{suggestion_source_id}:{chat_source_id}', sent=False)
        except NoMemoryChange as duplicate:
            return duplicate.receipt
        return {'result': result, 'recorded': True, 'duplicate': False, 'changes': changes}

    def _previous_unused_chat(self, db, identifier, before, card):
        previous = db.execute(
            "SELECT id,content FROM sources WHERE COALESCE(person_id,'')=? AND kind='suggestion' "
            "AND sent=0 AND rowid<? ORDER BY rowid DESC", (identifier, before),
        )
        for item in previous:
            if card not in json.loads(item['content'])['cards']:
                continue
            row = self._feedback_result(db, identifier, item['id'])
            outcome = json.loads(row['content']) if row else None
            if outcome and outcome['result'] == 'unused' and card in outcome['cards']:
                return outcome['chat_source_id']
            break
        return None

    def _write_feedback_reaction(self, db, identifier, chat_source_id, card, result, reaction):
        content = f'[反应] [{card}|{USED_RESULTS[result]}] {reaction}'
        existing = self._claim_by_content(db, identifier, content)
        if existing is None:
            other = 'edited' if result == 'verbatim' else 'verbatim'
            existing = self._claim_by_content(db, identifier, f'[反应] [{card}|{USED_RESULTS[other]}] {reaction}')
        refs = [chat_source_id]
        if existing:
            refs.extend(row['source_id'] for row in db.execute(
                'SELECT source_id FROM claim_sources WHERE claim_id=?', (existing['id'],),
            ))
        # Keep one chat source per event in the bounded evidence association list.
        evidence = self._claim_evidence(db, identifier, refs)
        evidence.sort(key=lambda row: row['insertion_order'], reverse=True)
        newest_by_event = {}
        for row in evidence:
            newest_by_event.setdefault(row['event_group'], row['id'])
        kept = list(newest_by_event.values())[:MAX_SOURCE_REFS]
        self._write_claim(db, identifier, existing['id'] if existing else None, content, kept,
                          'fact', 'medium', 'reaction', 'active')
        return content

    def card_feedback_summary(self, identifier, claims):
        patterns = {}
        for claim in claims:
            match = REACTION_CLAIM.fullmatch(claim['content'])
            if match and claim['status'] == 'active':
                patterns[match.groups()] = (claim['id'], set())
        if not patterns:
            return []
        rows = self.s.db.execute(
            "SELECT content FROM sources WHERE COALESCE(person_id,'')=? AND kind='suggestion-result'",
            (identifier,),
        )
        for row in rows:
            outcome = json.loads(row['content'])
            for card in outcome['cards']:
                pattern = patterns.get((card, outcome['reaction']))
                if pattern is not None:
                    pattern[1].add(outcome['event_group'])
        return [
            {'card': card, 'claim_id': claim_id, 'event_group_count': len(events),
             'selection_eligible': len(events) >= 2}
            for (card, _), (claim_id, events) in sorted(patterns.items()) if events
        ]

    def claim_upsert(self, **request):
        content = text(request['content'], 1000)
        validate_claim_scope(request['identifier'], content)
        if claim_dimension(content) != UNCLASSIFIED:
            raise Error('use profile-update for conclusions with a field label')
        return self.claim(**request)

    def claim(self, identifier, content, source_refs, evidence_type, confidence, reason, expected,
              claim_id=None, status='active', preserve_existing=False):
        person_id(identifier)
        content = text(content,1000)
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
                if claim_dimension(previous['content']) == '边界':
                    raise Error('use profile-update with a direct statement to change a tagged boundary')
            elif db.execute(f'SELECT count(*) FROM claims c WHERE c.person_id=? AND {VALID_CLAIM_SQL}',
                            (identifier,)).fetchone()[0] >= MAX_CLAIMS:
                raise Error('compact profile limit reached; consolidate before adding')
            claim_id = self._write_claim(db, identifier, claim_id, content, source_refs,
                                         evidence_type, confidence, reason, status)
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
                'SELECT id,event_group,created_at,rowid AS insertion_order FROM sources '
                'WHERE id=? AND person_id=? AND sent=1',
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
        db.executemany('INSERT INTO claim_sources VALUES(?,?)', [(claim_id, ref) for ref in set(source_refs)])
        return claim_id

    def profile_update(self, identifier, source, ops, expected):
        person_id(identifier)
        expected_version(expected)
        content, target_statements = self._profile_chat(source)
        group = text(source['event_group'], 120)
        if not isinstance(ops, list) or any(not isinstance(op, dict) for op in ops):
            raise Error('profile ops must be a list of objects')
        if len(ops) > MAX_PROFILE_CHANGES:
            raise Error('profile update allows at most 5 claim changes')
        changes = dict(added=0, merged=0, corrected=0)
        unlinked_source_ids = []
        digest = sha(content)
        try:
            with self.s.write('person:' + identifier, expected) as db:
                if not db.execute('SELECT 1 FROM people WHERE id=?', (identifier,)).fetchone():
                    raise Error('unknown person; explicit creation required')
                legacy_cleaned, legacy_unlinked = self._clean_legacy_claims(db, identifier)
                duplicate = self._find_source(db, identifier, 'chat', digest)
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
                source_id = self._insert_source(db, identifier, 'chat', content, digest, group)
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
                        'Skip profile updates for group chats. For a private chat, send kind, content and event_group only.')
        if not isinstance(source, dict) or set(source) != {'kind', 'content', 'event_group'} or source['kind'] != 'chat':
            raise Error('private chat source needs kind set to chat, content and event_group')
        content = text(source['content'], TRANSCRIPT_LIMIT)
        statements = []
        for line in content.splitlines():
            speaker, separator, words = line.strip().replace('：', ':', 1).partition(':')
            if separator and speaker.strip() == '对方':
                statements.append(words.strip())
        return content, statements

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
                          card_feedback_summary=self.card_feedback_summary(identifier, claims))
        return result

    def profile_card(self, identifier):
        profile = self._read_profile(identifier, include_round=True)
        lines = [PROFILE_HEADER,
                 f"对象: {identifier} | 更新: {profile['updated_date']} | 轮次: {profile['round']}",
                 '本轮变化: 未提供']
        suggestion = profile['last_suggestion']
        if suggestion and not suggestion['feedback_recorded']:
            cards = '、'.join(suggestion['cards']) or '无选卡'
            replies = [canonical(' '.join(LOCAL_PATH.sub('[路径已省略]', reply).split()))
                       for reply in suggestion['replies']]
            lines.append(f"上轮建议: {cards} | " + ' / '.join(replies))
        feedback_counts = {item['claim_id']: item['event_group_count'] for item in profile['card_feedback_summary']}
        groups = {dimension: [] for dimension in (*DIMENSIONS, UNCLASSIFIED)}
        for claim in profile['claims']:
            if claim['status'] not in {'active', 'pending'}:
                continue
            dimension = claim['dimension']
            content = claim['content'] if dimension == UNCLASSIFIED else claim['content'].partition(']')[2]
            content = ' '.join(LOCAL_PATH.sub('[路径已省略]', content).split())
            details = []
            count = feedback_counts.get(claim['id'], claim['event_group_count'])
            if count:
                details.append(f"×{count}")
            if claim['latest_source_date']:
                details.append(f"最近 {claim['latest_source_date']}")
            suffix = ' [' + '，'.join(details) + ']' if details else ''
            groups[dimension].append(f"- ({claim['evidence_type']}|{claim['confidence']}) {content}{suffix}")
        for dimension, entries in groups.items():
            if dimension != UNCLASSIFIED or entries:
                lines.extend(['', f'[{dimension}]', *entries])
        lines.append(PROFILE_END)
        return '\n'.join(lines)

    @staticmethod
    def _has_owned_evidence(db, claim):
        # A claim linked to the source being removed cannot already be a source-less summary.
        return db.execute(
            f'SELECT 1 FROM claims c WHERE c.id=? AND {OWNED_EVIDENCE_SQL}', (claim['id'],),
        ).fetchone() is not None

    def _remove_unsupported_claims(self, db, orphans, current_owner):
        db.executemany('DELETE FROM claims WHERE id=?', [(claim['id'],) for claim in orphans])
        for other in sorted({claim['person_id'] for claim in orphans} - {current_owner}):
            self.s.advance_revision('person:' + other)

    def delete_source(self, source_id, retain_anonymized=None):
        if retain_anonymized is not None:
            retain_anonymized=text(retain_anonymized,1000)
        row=self.s.db.execute('SELECT person_id FROM sources WHERE id=?',(source_id,)).fetchone()
        if not row:
            raise Error('source not found; nothing deleted')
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
                'SELECT c.id,c.person_id FROM claim_sources cs JOIN claims c ON c.id=cs.claim_id '
                'WHERE cs.source_id=?', (source_id,),
            ).fetchall()
            if not db.execute('DELETE FROM sources WHERE id=?', (source_id,)).rowcount:
                raise Error('source not found; nothing deleted')
            db.execute(
                "DELETE FROM sources WHERE person_id IS ? AND kind='suggestion-result' AND "
                "(substr(event_group,1,instr(event_group,':')-1)=? OR substr(event_group,instr(event_group,':')+1)=?)",
                (identifier, source_id, source_id),
            )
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
            self._remove_unsupported_claims(db, orphans, identifier)
            from .knowledge import Knowledge
            Knowledge(self.s).purge_source(db,source_id)
        return {'source_deleted':True,'claims_removed':[claim['id'] for claim in orphans],'claims_retained':kept,
                'legacy_cleaned':legacy_cleaned,
                'boundary':'local managed records only; external originals and platform backups are outside this operation'}

    def delete_person(self, identifier, expected):
        person_id(identifier)
        expected_version(expected)
        with self.s.write('person:'+identifier,expected) as db:
            if not db.execute('SELECT 1 FROM people WHERE id=?',(identifier,)).fetchone():
                raise Error('person not found')
            affected = db.execute(
                'SELECT DISTINCT c.id,c.person_id FROM sources s JOIN claim_sources cs ON cs.source_id=s.id '
                'JOIN claims c ON c.id=cs.claim_id WHERE s.person_id=? AND c.person_id<>?',
                (identifier, identifier),
            ).fetchall()
            db.execute('DELETE FROM extension_history WHERE scope=?',(identifier,))
            db.execute('DELETE FROM extensions WHERE scope=?',(identifier,))
            db.execute('DELETE FROM config WHERE scope=?',(identifier,))
            db.execute('DELETE FROM people WHERE id=?',(identifier,))
            orphans = [claim for claim in affected if not self._has_owned_evidence(db, claim)]
            self._remove_unsupported_claims(db, orphans, identifier)
            db.execute('INSERT OR REPLACE INTO tombstones VALUES(?,?)',(identifier,now()))
            db.execute('DELETE FROM revisions WHERE scope IN (?,?)',('config:'+identifier,'extension:'+identifier))
        return {'person_deleted':True,'scope':'profile, evidence, extensions, configuration, aliases, local cache',
                'boundary':'external originals, prior exports and platform versions are not remotely erased'}
