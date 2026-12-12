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
        with tempfile.TemporaryDirectory() as directory:
            self.store = Store(Path(directory).resolve() / 'private', create=True)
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
        sid = self.memory.profile_update(OWNER, dict(kind='chat', bubbles=bubbles, event_group=group),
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
        self.selected.update(facts[i].key for i in which)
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
        facts = [Fact('ai', ai + mark, 'ai-confirmed', mark=mark),
                 Fact('edited', '我去买票' + delta, 'edited', safe=delta),
                 Fact('part', ai[:4], 'pending')]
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
        self.memory.feedback_record(OWNER, short, sid, **args, result=result)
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
