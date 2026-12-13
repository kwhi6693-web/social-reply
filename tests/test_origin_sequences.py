"""Seeded integration checks. The generator specifies provenance, never infers it from storage."""
from dataclasses import dataclass
import json
from pathlib import Path
import random
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from sr.integrity import Store
from sr.memory import Memory
from sr.voice import scoped_mac

OWNER = 'PERSON_A'
LENGTH = '[风格:句长] 短句'
MARKS = '[风格:标点] 常省略句号'


@dataclass(frozen=True)
class Fact:
    key: str
    raw: str
    state: str = 'self'
    safe: str = ''
    mark: str = ''

    def sample(self):
        if self.state == 'self':
            return 'self', self.raw
        if self.state == 'edited' and self.safe:
            return 'edited', self.safe
        if self.mark:
            return 'punctuation', self.mark
        return None


class OriginSequences(unittest.TestCase):
    def test_five_rules(self):
        rng = random.Random(8795886)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name).resolve() / 'private', create=True)
        self.addCleanup(self.store.close)
        self.memory = Memory(self.store)
        self.memory.person(OWNER)
        # SQLite backups isolate sequences and replay the same saved sources.
        self.db = sqlite3.connect(':memory:', isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        initial = self.store.db
        self.addCleanup(initial.close)
        self.store.db = self.db
        saved = sqlite3.connect(':memory:')
        self.addCleanup(saved.close)
        for n in range(2000):
            with self.subTest(sequence=n):
                initial.backup(self.db)
                self.db.execute('PRAGMA reverse_unordered_selects=' + str(n % 2))
                self.facts, self.events, self.labels, self.order = {}, {}, {}, []
                self.selected, self.live, self.enabled = set(), set(), True
                self.run_sequence(rng, saved)

    def save(self, group, facts, labels=(), anchor=None):
        bubbles = [dict(speaker='我', id=f.key, text=f.raw) for f in facts]
        if anchor:
            bubbles = [anchor] + bubbles
        sid = self.memory.profile_update(OWNER, dict(kind='chat', bubbles=bubbles, event_group=group, new_start=1,
            chat_date='2026-12-0'+{'A':'1','B':'2','D':'3'}.get(group,'4'),
            submitted_on='2026-12-0'+{'A':'1','B':'2','D':'3'}.get(group,'4')),
                                         [], self.store.revision('person:' + OWNER))['source_id']
        self.facts[sid] = facts
        self.events[sid] = group
        self.labels[sid] = labels
        self.order.append((sid, self.enabled))
        self.live.add(sid)
        self.check()
        return sid

    def learn(self, sid, indices=None):
        facts = self.facts[sid]
        which = list(range(len(facts))) if indices is None else indices
        receipt = self.memory.style_update(sid, [facts[i].raw for i in which],
                                           ops=[dict(content=c) for c in self.labels[sid]])
        self.assertEqual([m['state'] for m in receipt['messages']], [facts[i].state for i in which])
        if not any(facts[i].state in ('self', 'edited') and facts[i].sample() for i in which):
            self.assertFalse(receipt['show_notice'])
        earlier = {f.key for source, _ in self.order[:[a for a, _ in self.order].index(sid)]
                   for f in self.facts[source]}
        self.selected.update(facts[i].key for i in which if facts[i].key not in earlier)
        return self.check()

    def switch(self, enabled):
        before = self.check()
        self.store.configure('global', {'style_learning': enabled}, self.store.revision('config:global'))
        self.enabled = enabled
        self.assertEqual(before, self.check())

    def delete(self, sid):
        self.memory.delete_source(sid)
        self.live.discard(sid)
        self.check()

    def check(self):
        # Compute from current facts only. All generated content uses Chinese
        # letters and optional trailing marks, so normalization is independent.
        expected, raw_instances = {}, {}
        for sid, enabled in self.order:
            if sid not in self.live:
                continue
            for fact in self.facts[sid]:
                raw_instances[fact.key] = fact.state
                if enabled and fact.key in self.selected and fact.sample():
                    expected.setdefault(fact.key, (sid, self.events[sid], *fact.sample()))
        mac = scoped_mac(self.db, OWNER)
        states, identities = {}, {}
        for row in self.db.execute("SELECT content FROM sources WHERE kind='style-origin' ORDER BY id"):
            for item in json.loads(row[0])['items']:
                if 'state' in item:
                    stable = item['stable']
                    self.assertEqual(states.setdefault(stable, item['state']), item['state'])
                    identities[item['key']] = stable
        for key, state in raw_instances.items():
            self.assertEqual(states[mac('id/' + key)], state, key)
        actual, source_by_ref = {}, {}
        for row in self.db.execute("SELECT * FROM sources WHERE kind='style-sample' ORDER BY id"):
            sample = json.loads(row['content'])
            sid = sample['chat_source_id']
            source_by_ref[row['id']] = sid
            for m in sample['messages']:
                stable = identities[m['instance']]
                self.assertNotIn(stable, actual)
                actual[stable] = (sid, row['event_group'], m['kind'], m['text'])
        self.assertEqual(actual, {mac('id/' + k): v for k, v in expected.items()})

        def totals(values):
            valid = [(group, text.rstrip('！？。')) for _, group, kind, text in values if kind != 'punctuation']
            return dict(chats=len({g for g, _ in valid}), messages=len({t for _, t in valid}))

        stats = totals(expected.values())
        style = self.memory.voice_style(OWNER)
        self.assertEqual(style['samples'], stats)
        self.assertEqual(style['ready'], stats['messages'] >= 5 and stats['chats'] >= 2)
        expected_claims = {}
        for label in (LENGTH, MARKS):
            rows = [v for v in expected.values() if label in self.labels[v[0]] and v[2] != 'punctuation']
            if rows:
                own = totals(rows)
                active = own['messages'] >= 5 and own['chats'] >= 2
                expected_claims[label] = ('active' if active else 'pending', {v[0] for v in rows})
        claims = {}
        for claim in self.db.execute("SELECT * FROM claims WHERE person_id='SELF' ORDER BY id"):
            refs = self.db.execute("SELECT source_id FROM claim_sources WHERE claim_id=? ORDER BY source_id",
                                   (claim['id'],))
            claims[claim['content']] = (claim['status'], {source_by_ref[r[0]] for r in refs})
        self.assertEqual(claims, expected_claims)
        active_labels = {LENGTH: 'length', MARKS: 'punctuation'}
        self.assertEqual(set(style['global']), {active_labels[label] for label, (status, _) in
                                                expected_claims.items() if status == 'active'})
        return stats, claims

    def run_sequence(self, rng, saved):
        words = rng.sample(list('甲乙丙丁戊己庚辛'), rng.randint(2, 6))
        shared = rng.choice(['收到', '知道', '了解'])
        labels = [(LENGTH, MARKS) if rng.randrange(2) else (LENGTH,) for _ in range(3)]
        a = self.save('A', [Fact(str(i), t) for i, t in enumerate(words)], labels[0])
        b = self.save('A', [Fact('a', shared)], labels[1])
        c = self.save('B', [Fact('b', shared + rng.choice(['！', '']))], labels[2])
        order = [a, b, c]
        if rng.randrange(2):
            # This crop may be submitted before its original. The copied
            # instance remains attached to A, and the new expression to D.
            crop = self.save('D', [self.facts[a][0], Fact('fresh', '独立原话')], labels[0])
            order.append(crop)
        rng.shuffle(order)
        self.db.backup(saved)
        for sid in order:
            baseline = self.learn(sid)
        for sid in order:
            self.assertEqual(self.learn(sid), baseline)
        # Replay from exactly the same database, without prior samples or claims.
        saved.backup(self.db)
        self.selected.clear()
        shuffled = rng.sample(order, len(order))
        if shuffled == order:
            shuffled.reverse()
        for sid in shuffled:
            for i in range(len(self.facts[sid])):
                individual = self.learn(sid, [i])
        self.assertEqual(individual, baseline)
        if len(order) > 3:
            self.delete(crop)
        if rng.randrange(2):
            self.delete(b)
        self.switch(False)
        secret = rng.choice(['海边集合', '车站会合', '公园碰面'])
        closed = self.save('关', [Fact('off', shared, 'off'), Fact('secret', secret, 'off')])
        self.switch(True)
        if rng.randrange(2):
            self.delete(closed)
        copy = self.save('开', [Fact('copy', shared, 'off'), Fact('mix', '先去' + secret + '呀', 'pending')])
        self.learn(copy)
        self.learn(c)
        anchor = dict(speaker='对方', id='anchor', text='你打算做什么')
        origin = self.save('交付', [], anchor=anchor)
        ai = rng.choice(['明天一起去看电影', '今晚一起去看演出'])
        delivery = [ai, '好', '我去买票']
        sid = self.memory.suggestion_record(OWNER, delivery, [], 'daily', 1, '交付', origin)['source_id']
        self.check()
        mark = rng.choice(['？', '！', ''])
        delta = rng.choice(['带伞', '背包', '拿水'])
        facts = [Fact('ai', ai + mark, 'ai-inferred'),
                 Fact('edited', '我去买票' + delta, 'ai-inferred'),
                 Fact('part', ai[:4], 'ai-inferred')]
        rng.shuffle(facts)
        reply = self.save('回复', facts, (LENGTH,), anchor)
        self.learn(reply)
        if rng.randrange(3) == 0:
            self.switch(False)
            later = self.save('关后', [Fact('later', delta, 'off')])
            self.switch(True)
            self.learn(reply)
            if rng.randrange(2):
                self.delete(later)
        short = self.save('短词', [Fact('short', '好', 'ai-inferred')], anchor=anchor)
        self.learn(short)
        args = dict(sent_reply='好', cards=[])
        self.memory.feedback_record(OWNER, short, sid, **args)
        self.check()
        result = rng.choice(['unused', 'verbatim'])
        self.memory.feedback_record(OWNER, short, sid, **args, result=result, authored=result == 'unused')
        self.facts[short] = [Fact('short', '好', 'self' if result == 'unused' else 'ai-confirmed')]
        self.check()
        self.learn(short)
        current = self.check()
        for source in rng.sample([a, c, copy, reply, short], 5):
            self.assertEqual(self.learn(source), current)
        if rng.randrange(2):
            self.delete(sid)
        for source in rng.sample([a, c, reply, short], rng.randint(1, 4)):
            self.delete(source)


class MixedReplay(unittest.TestCase):
    """Replay identical facts from one backup, ignoring generated database IDs."""

    def snapshot(self):
        owners = self.db.execute("SELECT DISTINCT person_id FROM sources WHERE kind='style-origin'").fetchall()
        instances, keys = [], {}
        for owner, in owners:
            for row in self.db.execute("SELECT content FROM sources WHERE person_id=? AND kind='style-origin'",
                                       (owner,)):
                for item in json.loads(row[0])['items']:
                    if 'state' in item:
                        keys[item['key']] = (owner, item['stable'])
                        instances.append((owner, item['stable'], item['state']))
        claims = {r['id']: (r['content'], r['status']) for r in self.memory._style_claims(self.db)}
        samples = self.memory._style_samples(self.db)
        rows = {sid: (s['event_group'], tuple(sorted(
            (keys[m['instance']], m['kind'], m['text'], tuple(sorted(claims[c] for c in m['support'])))
            for m in s['messages']))) for sid, s in samples.items()}
        refs = [(claims[c], rows[s]) for c, s in self.db.execute('SELECT claim_id,source_id FROM claim_sources')]
        style = self.memory.voice_style(OWNER)
        return (sorted(instances), sorted(rows.values()), sorted(refs), sorted(claims.values()),
                style['global'], style['samples'], style['notice_shown'])

    def test_mixed_replay(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        store = Store(Path(temporary.name).resolve() / 'private', create=True)
        self.addCleanup(store.close)
        self.memory = Memory(store)
        self.db = store.db
        for person in (OWNER, 'PERSON_B', 'PERSON_C', 'PERSON_D', 'PERSON_E'):
            self.memory.person(person)
        with store.write("person:" + OWNER) as db:
            from sr.integrity import voice_key
            voice_key(db, create=True)
        initial = sqlite3.connect(':memory:')
        self.addCleanup(initial.close)
        self.db.backup(initial)
        for seed in range(12):
            with self.subTest(seed=seed):
                initial.backup(self.db)
                batch = list(self.scenario(random.Random(seed), store, True))
                initial.backup(self.db)
                steps = list(self.scenario(random.Random(seed), store, False))
                self.assertEqual(len(batch), len(steps))
                for i, (a, b) in enumerate(zip(batch, steps)):
                    self.assertEqual(a, b, (seed, i))

    def scenario(self, rng, store, batch):
        memory = self.memory
        memory._delivery_day = lambda: "2026-12-02"
        def bubble(key, text):
            return dict(speaker='我', id=key, text=text)

        anchor = dict(speaker='对方', id='anchor', text='最近在忙什么')
        def save(owner, group, bubbles):
            return memory.profile_update(owner, dict(kind='chat', event_group=group, bubbles=bubbles, new_start=1,
                chat_date='2026-12-01' if group == 'A' else '2026-12-02',
                submitted_on='2026-12-01' if group == 'A' else '2026-12-02'),
                                         [], store.revision('person:' + owner))['source_id']

        def deliver(owner, text):
            base = save(owner, '起点', [anchor])
            return memory.suggestion_record(owner, [text], [], 'daily', 1, '起点', base)['source_id']

        def learn(source, words, label=None):
            ops = [dict(content=label)] if label else []
            for part in ([words] if batch else [[w] for w in words]):
                receipt = memory.style_update(source, part, ops=ops)
            return receipt

        # M3: the very first safe body is recovered through explicit feedback.
        sid = deliver('PERSON_B', '好')
        yield self.snapshot()
        short = save('PERSON_B', '短', [anchor, bubble('short', '好')])
        yield self.snapshot()
        learn(short, ['好'])
        yield self.snapshot()
        r = memory.feedback_record('PERSON_B', short, sid, result='unused', authored=True, cards=[], sent_reply='好')
        self.assertTrue(r.get('show_notice'))
        yield self.snapshot()

        # H3/H2: one unsupported body, a wide crop and deletion of its original.
        words = rng.sample(list('甲乙丙丁戊己庚辛'), 5)
        own = [bubble(str(i), w) for i, w in enumerate(words)]
        original = save(OWNER, 'A', own[:3])
        yield self.snapshot()
        wide = save(OWNER, 'B', own)
        yield self.snapshot()
        learn(original, words[:3], LENGTH)
        yield self.snapshot()
        learn(wide, words[3:4], LENGTH)
        yield self.snapshot()
        learn(wide, words[4:])
        self.assertEqual(self.memory.voice_style(OWNER)['global'], {})
        yield self.snapshot()
        memory.delete_source(original)
        before = self.snapshot()
        yield before
        learn(wide, words)
        self.assertEqual(before, self.snapshot())
        yield self.snapshot()

        store.configure('global', {'style_learning': False}, store.revision('config:global'))
        yield self.snapshot()
        secret = rng.choice(['海边集合', '车站碰头'])
        off = save(OWNER, '关', [bubble('off', secret)])
        yield self.snapshot()
        store.configure('global', {'style_learning': True}, store.revision('config:global'))
        yield self.snapshot()
        early = rng.choice([True, False])
        if early:
            memory.delete_source(off)
            yield self.snapshot()
        mixed = save(OWNER, '开', [bubble('mix', '先去' + secret + '呀')])
        yield self.snapshot()
        self.assertEqual(learn(mixed, ['先去' + secret + '呀'])['messages'][0]['state'], 'pending')
        yield self.snapshot()

        if not early:
            memory.delete_source(off)
            yield self.snapshot()
            self.assertEqual(learn(mixed, ['先去' + secret + '呀'])['messages'][0]['state'], 'pending')
            yield self.snapshot()

        # M2: auto must not free either ambiguous instance or its punctuation.
        sid = deliver('PERSON_C', '好')
        yield self.snapshot()
        mark = rng.choice(['！', '？'])
        pair = ['好' + mark] * 2
        chat = save('PERSON_C', '同文', [anchor, bubble('one', pair[0]), bubble('two', pair[1])])
        yield self.snapshot()
        # Identical text is positioned by sequence, so preserve both positions.
        memory.style_update(chat, pair)
        yield self.snapshot()
        memory.feedback_record('PERSON_C', chat, sid, sent_reply=pair[0], sent_lines=[2], cards=[])
        self.assertFalse(any(s['person_id'] == 'PERSON_C' for s in memory._style_samples(self.db).values()))
        yield self.snapshot()

        # M1 then H1: restore the same support, then interleave new deliveries.
        person = 'PERSON_D'
        sid = deliver(person, '明天一起去看电影')
        yield self.snapshot()
        left = bubble('left', '明天一起去看电')
        raw = '影呀' + rng.choice(['天空白云', '星星月亮']) * 6
        right = bubble('right', raw)
        original = save(person, '二', [anchor, right])
        yield self.snapshot()
        learn(original, [raw], LENGTH)
        self.assertIn('length', memory.voice_style(OWNER)['global'])
        yield self.snapshot()
        save(person, '二', [anchor, left])
        yield self.snapshot()
        crop = save(person, '二', [anchor, left, right])
        yield self.snapshot()
        learn(crop, [raw])
        self.assertEqual(memory.voice_style(OWNER)['global'], {})
        yield self.snapshot()
        memory.feedback_record(person, original, sid, result='unused', authored=True, sent_reply=raw, cards=[])
        self.assertIn('length', memory.voice_style(OWNER)['global'])
        yield self.snapshot()
        left = bubble('left', '明天一起')
        person = 'PERSON_E'
        deliver(person, '明天一起去看电影')
        yield self.snapshot()
        first = save(person, '二', [anchor, left])
        yield self.snapshot()
        learn(first, [left['text']])
        yield self.snapshot()
        memory.suggestion_record(person, ['吃饭吗'], [], 'daily', 2, '二', first)
        yield self.snapshot()
        tail = rng.choice(['先去看电影呀', '看电影呀', '去先看电影呀'])
        last = save(person, '三', [anchor, left, bubble('tail', tail)])
        yield self.snapshot()
        self.assertEqual(learn(last, [left['text'], tail])['messages'][-1]['state'], 'ai-inferred')
        yield self.snapshot()
