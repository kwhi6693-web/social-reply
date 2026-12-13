"""Automatic voice learning from verified private chats."""
from contextlib import closing
import hashlib
import hmac
import json
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.integrity import Error, Store, STYLE_FIELDS, VOICE_KEY_SLOT, canonical, sha, voice_key
from social_reply import recover_bundle, restore
from sr.knowledge import Knowledge
from sr.memory import Memory
from sr.runtime import Runtime
from sr.voice import VOICE_END, VOICE_HEADER, render_voice


class VoiceLearningTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name).resolve() / 'private', create=True)
        self.addCleanup(self.store.close)
        Knowledge(self.store).initialize()
        self.memory = Memory(self.store)
        self.memory._delivery_day = lambda: '2026-12-04'
        self.runtime = Runtime(self.store)
        self.memory.person('PERSON_A', ['小林'])
        self.memory.person('PERSON_B', ['阿哲'])

    def command(self, command, request, code=0, *, storage=True):
        command_line = [sys.executable, '-B', str(ROOT / 'scripts' / 'social_reply.py')]
        if storage:
            command_line.extend(['--data', str(self.store.root)])
        result = subprocess.run([*command_line, command], input=canonical(request), capture_output=True,
                                encoding='utf-8')
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout if command == 'profile-card' else json.loads(result.stdout)

    def chat(self, person, group, own):
        return self.save(person, group, [{'speaker': '对方', 'text': '这句只能留在私聊'},
                                         *({'speaker': '我', 'text': msg} for msg in own)])

    def save(self, person, group, bubbles):
        # Existing scenarios explicitly identify their start. Independent
        # threshold events are on distinct calendar dates in these fixtures.
        day = {'A': 1, 'B': 2, 'C': 3, '第一轮': 1, '第二轮': 2, '新': 5, '一': 3, '乙二': 5, '方二': 5, '乙': 5, '1': 3}.get(group, 4)
        return self.memory.profile_update(
            person, {'kind': 'chat', 'bubbles': bubbles, 'event_group': group,
                     'new_start': 1, 'chat_date': f'2026-12-{day:02d}', 'submitted_on': f'2026-12-{day:02d}'}, [],
            self.store.revision('person:' + person),
        )['source_id']

    def learn(self, person, event, messages, *, ops=None, tuning=None):
        chat = self.chat(person, event, messages)
        return chat, self.memory.style_update(chat, messages, ops=ops, tuning=tuning)

    def voice(self, person='PERSON_A'):
        return self.runtime.context(person)['voice_style']

    def samples(self):
        return self.store.query("SELECT id,content,event_group,sent,person_id FROM sources WHERE kind='style-sample'")

    def test_H4_fragment_positions(self):
        for position, prefix, suffix in [('start', '', ''), ('middle', '下班后', '吧'), ('end', '下班后', ''),
                                         ('suffix', '周五', None)]:
            for tail in ('先去看电影呀', '去先看电影呀', '看电影呀', '去看电影', '去看电影呀'):
                with self.subTest(position=position, tail=tail):
                    self.delivery(prefix + '我们一起' + ('去看电影' + suffix if suffix is not None else ''))
                    first, r = self.learn('PERSON_A', '二', ['我们一起'])
                    self.assertEqual(self.states(r), ['ai-inferred'])
                    self.suggest(first, '二', '吃饭吗', 2)
                    _, r = self.learn('PERSON_A', '三', ['我们一起', tail])
                    expected = 'ai-inferred'
                    if suffix is None:
                        # No text follows a unique suffix. Do not attach an unrelated reply.
                        self.assertEqual(self.states(r), ['ai-inferred', 'self'])
                        self.assertEqual(r['samples'], dict(messages=1, chats=1))
                    else:
                        self.assertEqual(self.states(r), [expected] * 2)
                        self.assert_excluded(r)
                self.doCleanups()
                self.setUp()

    def test_H4_multiple_positions_and_deliveries(self):
        for text in ('周五我们一起喝茶我们一起去看电影', '下班后我们一起去看电影'):
            with self.subTest(text=text):
                self.delivery(text)
                first, _ = self.learn('PERSON_A', '二', ['我们一起'])
                self.suggest(first, '二', '吃饭吗', 2)
                if text.startswith('下班后'):
                    second = self.chat('PERSON_A', '三', ['我们一起', '转场'])
                    self.suggest(second, '三', '早安', 3)
                _, r = self.learn('PERSON_A', '四', ['我们一起', '去看电影呀'])
                self.assertEqual(self.states(r), ['ai-inferred', 'ai-inferred'])
                self.assert_excluded(r)
            self.doCleanups()
            self.setUp()

    def test_H5_disabled_writers(self):
        from sr.voice import StyleLearningDisabled
        for raw in ('好', '好！', '好的？'):
            for path in ('style', 'profile', 'verbatim', 'edited', 'unused', 'unknown', None,
                         'upgrade', 'line'):
                with self.subTest(raw=raw, path=path):
                    sid = self.delivery(raw.rstrip('！？'))
                    chat, _ = self.learn('PERSON_A', '二', [raw])
                    self.store.configure('global', {'style_learning': False}, 0)
                    if path == 'style':
                        with self.assertRaises(StyleLearningDisabled):
                            self.memory.style_update(chat, [raw])
                    elif path == 'profile':
                        wide = self.chat('PERSON_A', '三', [raw, '新增'])
                        self.memory.style_update(wide, [raw])
                    else:
                        if path == 'upgrade':
                            self.memory.feedback_record('PERSON_A', chat, sid, sent_reply=raw, cards=[])
                        result = 'unused' if path in ('upgrade', 'line') else path
                        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply=raw, cards=[],
                                                    result=result, sent_lines=[2] if path == 'line' else None)
                    self.assertEqual(self.voice()['samples'], dict(messages=0, chats=0))
                    self.assertTrue(all(m['kind'] == 'punctuation' for row in self.samples()
                                        for m in json.loads(row['content'])['messages']))
                    self.assertFalse(self.voice()['notice_shown'])
                self.doCleanups()
                self.setUp()

    def _strip_instances(self):
        with self.store.write('person:SELF') as db:
            for row in self.samples():
                payload = json.loads(row['content'])
                for msg in payload['messages']:
                    msg.pop('instance', None)
                db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(payload), row['id']))

    def _suspend_fifth(self, legacy=False, sibling=False):
        op = [dict(content='[风格:句长] 短句')]
        self.learn('PERSON_A', 'A', list('甲乙丙丁'), ops=op)
        sid = self.delivery('明天一起去看电影')
        anchor = dict(speaker='对方', text='这句只能留在私聊')
        left = dict(speaker='我', id='left', text='明天一起去看电')
        raw = '影呀' + '天空白云' * 6
        right = dict(speaker='我', id='right', text=raw)
        extra = [dict(speaker='我', id='sibling', text='夏天烈日炎炎')] if sibling else []
        a = self.save('PERSON_A', '二', [anchor, right, *extra])
        self.memory.style_update(a, [raw, *(m['text'] for m in extra)], ops=op)
        if legacy:
            self.assertTrue(any('instance' not in r['content'] for r in self.samples()))
        self.save('PERSON_A', '二', [anchor, left])
        b = self.save('PERSON_A', '三', [anchor, left, right, *extra])
        self.memory.style_update(b, [raw])
        self.assertEqual(self.voice()['samples'], dict(messages=4+len(extra), chats=1+len(extra)))
        self.assertEqual(len(self._suspended()), 1)
        return a, b, raw, lambda: self.memory.feedback_record(
            'PERSON_A', b, sid, result='unused', authored=True, cards=[], sent_reply=raw)

    def _suspended(self):
        return [key for row in self.store.query("SELECT content FROM sources WHERE kind='style-origin'")
                for key in json.loads(row['content']).get('suspended', {})]

    def _check_fifth(self, b, raw, legacy=False):
        from sr.voice import scoped_mac
        self.assertEqual(self.voice()['samples'], dict(messages=5, chats=2))
        self.assertEqual(self.voice()['global'], {'length': '短句'})
        self.assertEqual(self._suspended(), [])
        claim, = self.memory.profile('SELF')['claims']
        self.assertEqual(claim['status'], 'active')
        refs = self.store.query('SELECT source_id FROM claim_sources WHERE claim_id=?', (claim['id'],))
        rows = self.samples()
        if legacy:
            self.assertEqual(sum('instance' not in r['content'] for r in rows), 2)
            rows = [r for r in rows if 'instance' in r['content']]
        self.assertCountEqual([r['source_id'] for r in refs], [r['id'] for r in rows])
        mac = scoped_mac(self.store.db, 'PERSON_A')
        origins = self.memory._origins(self.store.db, 'PERSON_A')
        item = origins.get(mac('chat/' + b))['items'][2]
        self.assertEqual(item['state'], 'self')
        actual, instances = [], set()
        for row in rows:
            data = json.loads(row['content'])
            token = mac('chat/' + data['chat_source_id'])
            for msg in data['messages']:
                original = origins.get(token)['items'][msg['line']]
                self.assertEqual(original['state'], 'self')
                self.assertEqual(original['body'], mac(canonical(['我', msg['text']])))
                self.assertEqual(msg.get('instance', original['key']), original['key'])
                self.assertNotIn(original['key'], instances)
                instances.add(original['key'])
                self.assertEqual(msg['support'], [claim['id']])
                actual.append((msg['text'], row['event_group']))
                if msg['text'] == raw:
                    self.assertEqual((data['chat_source_id'], msg['line'], msg['instance'], msg['kind']),
                                     (b, 2, item['key'], 'self'))
        self.assertCountEqual(actual, [(w, 'A') for w in '甲乙丙丁'] + [(raw, '二')])

    def test_M5_delete_then_confirm(self):
        a, b, raw, confirm = self._suspend_fifth()
        self.memory.delete_source(a)
        confirm()
        self._check_fifth(b, raw)

    def test_M6_delete_last_support(self):
        a, b, raw, _ = self._suspend_fifth()
        key, = self._suspended()
        self.memory.delete_source(a)
        self.assertEqual(self._suspended(), [key])
        self.memory.delete_source(b)
        self.assertEqual(self._suspended(), [])
        for row in self.store.query("SELECT content FROM sources WHERE kind='style-origin'"):
            screen = json.loads(row['content'])
            self.assertNotIn(key, screen.get('moved', {}))
            for it in screen['items']:
                if it['key'] == key:
                    self.assertNotIn('requested', it)
                    self.assertEqual(it['state'], 'ai-inferred')

    def test_M7_shifted_legacy(self):
        for order in ('AB', 'BA', 'AB-cold', 'BA-cold'):
            with self.subTest(order=order):
                own = [dict(speaker='我', text=w, id=w) for w in '零甲乙丙']
                own[0]['speaker'] = '对方'
                a = self.save('PERSON_A', 'A', own[1:3])
                self.memory.style_update(a, list('甲乙'))
                self._strip_instances()
                with self.store.write('person:SELF') as db:
                    db.execute("DELETE FROM sources WHERE kind='style-origin'")
                if not order.endswith('-cold'):
                    self.memory.style_update(a, list('甲乙'))
                b = self.save('PERSON_A', 'B', own)
                for step in order[:2]:
                    if step == 'A':
                        self.memory.style_update(a, list('甲乙'))
                    else:
                        self.memory.style_update(b, list('甲乙丙'))
                self.memory.delete_source(a)
                self.assertEqual(self.voice()['samples'], dict(messages=3, chats=1))
                first_group = 'B'
                self.assertCountEqual([(m['text'], m['line'], r['event_group']) for r in self.samples()
                                       for m in json.loads(r['content'])['messages']],
                                      [('甲', 1, first_group), ('乙', 2, first_group), ('丙', 3, 'B')])
            self.doCleanups()
            self.setUp()

    def test_M5_M7_permutations(self):
        from itertools import permutations
        import sqlite3
        # Reuse one immutable 7d72a05 snapshot across all 24 permutations.
        for legacy in (False, True):
            if legacy:
                writer = self._legacy_writer()
                root = self.store.root.parent / 'old'
                rows = [dict(kind='chat', event_group=g, bubbles=[dict(speaker='我', text=w)])
                        for g, w in [('oldA', '甲'), ('oldB', '旧')]]
                self._seed_overlap(root, writer or 'fixture', rows, [['甲'], ['旧']],
                                   [dict(content='[风格:句长] 短句'), dict(content='[风格:标点] 少用句号')])
                with closing(Store(root)) as source, closing(sqlite3.connect(':memory:')) as saved:
                    source.db.backup(saved)
                    snapshot = list(saved.iterdump())
                if writer:
                    print('M5_M7_REAL_WRITER_CASES=1', flush=True)
            for order in permutations('ABCD'):
                with self.subTest(legacy=legacy, order=order):
                    if legacy:
                        with closing(sqlite3.connect(':memory:')) as saved:
                            saved.executescript('\n'.join(snapshot))
                            saved.backup(self.store.db)
                        self.assertEqual(self.voice()['samples'], dict(messages=0, chats=0))
                    a, b, raw, confirm = self._suspend_fifth(legacy)
                    deleted = False
                    for step in order:
                        if step == 'D':
                            self.memory.delete_source(a)
                            deleted = True
                        elif step == 'C':
                            confirm()
                        elif step == 'A' and deleted:
                            with self.assertRaisesRegex(Error, 'saved one-to-one'):
                                self.memory.style_update(a, [raw])
                        else:
                            self.memory.style_update(a if step == 'A' else b, [raw])
                    self._check_fifth(b, raw, legacy)
                self.doCleanups()
                self.setUp()

    def test_M5_rejoin_moved_sample(self):
        a, b, raw, confirm = self._suspend_fifth(sibling=True)
        self.memory.delete_source(a)
        confirm()
        self.assertEqual(self.voice()['samples'], dict(messages=6, chats=2))
        self.assertFalse(self._suspended())
        moved, = [row for row in self.samples() if row['event_group'] == '二']
        self.assertEqual([m['text'] for m in json.loads(moved['content'])['messages']], [raw, '夏天烈日炎炎'])
        self.assertEqual(len(self.store.query('SELECT * FROM claim_sources')), 2)

    def _history_case(self, original, parts, boundary=None):
        self.delivery('下班后' + original)
        first, initial = self.learn('PERSON_A', '二', parts[:1])
        self.assert_excluded(initial)
        # Beyond an interruption the new delivery independently covers the
        # suffix. It must be recognized on its own, never joined across the gap.
        suffix = ''.join(parts[boundary:]) if boundary is not None else ''
        self.suggest(first, '二', suffix or '早安', 2)
        bubbles = [dict(speaker='我', text=w, id=str(i)) for i, w in enumerate(parts)]
        original = '下班后' + original
        pairs = set(zip(original, original[1:]))
        chars = [(c, i) for i, word in enumerate(parts) for c in word]
        hit = {k for (a, i), (b, j) in zip(chars, chars[1:]) if (a, b) in pairs
               and (i == j or j != boundary) for k in (i, j)}
        expected = ['ai-inferred' if i in hit else 'self' if w in ('明天见', '再聊', '回家', '晚安')
                    else 'pending' for i, w in enumerate(parts)]
        if boundary is not None:
            expected[boundary:] = ['ai-inferred'] * (len(parts)-boundary)
            bubbles.insert(boundary, dict(speaker='对方', text='换个话题'))
            bubbles.append(dict(speaker='我', text='独立回复'))
            expected.append('self')
        wide = self.save('PERSON_A', '三', bubbles)
        for _ in range(2):
            r = self.memory.style_update(wide, [b['text'] for b in bubbles if b['speaker'] == '我'])
            actual = [m['text'] for row in self.samples() for m in json.loads(row['content'])['messages']]
            self.assertEqual(actual, [w for w, state in zip(parts, expected) if state == 'self'] + ([] if boundary is None else ['独立回复']))
            self.assertEqual(self.states(r), expected)
            if boundary is None:
                self.assertEqual(self.memory.style_update(first, parts[:1])['samples']['messages'], len(actual))
                self.assertNotIn(parts[0], actual)

    def test_H6_history_after_modified_middle_bubble(self):
        cases = [('我们一起去看电影然后吃饭', ['我们一起', '去看电影呀', '然后吃饭']),
                 ('我们一起去看电影', ['我们一起', '去呀', '看电影']),
                 ('我们一起去看场电影', ['我们一起', '先去看个电影呀']),
                 ('我们一起去看电影然后吃饭', ['我们一起', '去看电影呀', '然后', '吃饭', '明天见']),
                 ('我们一起去看电影然后吃饭', ['我们一起', '去看电影呀', '然后吃饭', '再聊', '回家', '晚安'])]
        for original, parts in cases:
            with self.subTest(parts=parts):
                self._history_case(original, parts)
            self.doCleanups()
            self.setUp()

        for gap in (False, True):
            with self.subTest(gap=gap):
                self.delivery('下班后我们一起去看电影然后吃饭')
                first, _ = self.learn('PERSON_A', '二', ['我们一起'])
                self.suggest(first, '二', '早安', 2)
                a, b, c = [dict(speaker='我', text=w, id=w) for w in ('我们一起', '去看电影呀', '然后吃饭')]
                if gap:
                    self.save('PERSON_A', '三', [a, b, dict(speaker='对方', text='插话'), c])
                    crop = self.save('PERSON_A', '四', [a, b, c])
                    self.assertEqual(self.states(self.memory.style_update(crop, [c['text']])), ['ai-inferred'])
                else:
                    self.save('PERSON_A', '三', [a, b])
                    crop = self.save('PERSON_A', '四', [b, c])
                    r = self.memory.style_update(crop, [c['text']])
                    self.assertEqual(self.states(r), ['ai-inferred'])
                    self.assert_excluded(r)
            self.doCleanups()
            self.setUp()

    def test_H6_random_splits(self):
        rng = random.Random(82406)
        for n in range(40):
            original = '我们一起去海边看日落然后坐地铁回家吃饭'
            cuts = [0, *sorted(rng.sample(range(3, len(original)-1), rng.randint(2, 4))), len(original)]
            parts = [original[a:b] for a, b in zip(cuts, cuts[1:])]
            j = rng.randrange(1, len(parts)-1)
            k = rng.randrange(len(parts[j])+1)
            parts[j] = parts[j][:k] + '呀' + parts[j][k:]
            # Insert the other speaker at a random boundary. The original
            # run ends there. An unrelated new reply must remain eligible.
            stop = rng.randint(j+1, len(parts)) if rng.randrange(2) else None
            with self.subTest(n=n, parts=parts, stop=stop):
                self._history_case(original, parts, stop)
            self.doCleanups()
            self.setUp()

    def _legacy_writer(self):
        # Full checkouts run the actual pinned writer. Only local source
        # archives also exercise its line-only fixture below without networking.
        import shutil
        import os
        import zipfile
        rev = '7d72a055e3573b4097ff7e42a32b8532247cee1b'
        if not shutil.which('git') or subprocess.run(
                ['git', 'cat-file', '-e', rev], cwd=ROOT, capture_output=True).returncode:
            if os.environ.get("CI") or (ROOT / ".git").exists():
                self.fail("Missing pinned real writer " + rev)
            return None
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        archive = root / 'writer.zip'
        subprocess.run(['git', 'archive', '--format=zip', '-o', str(archive), rev, 'scripts', 'assets'],
                       cwd=ROOT, check=True)
        with zipfile.ZipFile(archive) as files:
            files.extractall(root)
        return root / 'scripts'

    def _seed_overlap(self, root, mode, rows, selections, ops):
        if isinstance(mode, Path):
            script = """
from contextlib import closing
from pathlib import Path
import json, sys
from sr.integrity import Store
from sr.knowledge import Knowledge
from sr.memory import Memory
rows, selections, ops = json.load(sys.stdin)
with closing(Store(Path(sys.argv[1]), create=True)) as store:
    Knowledge(store).initialize()
    m = Memory(store)
    m.person('PERSON_A', [])
    ids = [m.profile_update('PERSON_A', row, [], store.revision('person:PERSON_A'))['source_id']
           for row in rows]
    for source, words in zip(ids, selections):
        m.style_update(source, words, ops=ops[:1] if source == ids[0] else ops)
"""
            subprocess.run([sys.executable, '-B', '-c', script, str(root)], cwd=mode, check=True,
                           input=json.dumps([rows, selections, ops]), text=True)
            return
        with closing(Store(root, create=True)) as store:
            Knowledge(store).initialize()
            m = Memory(store)
            m.person('PERSON_A', [])
            ids = [m.profile_update('PERSON_A', dict(row, submitted_on='2026-12-04', new_start=1), [], store.revision('person:PERSON_A'))['source_id']
                   for row in rows]
            if mode == 'fresh':
                for source, words in zip(ids, selections):
                    m.style_update(source, list('甲乙丙丁戊') if source == ids[0] else words, ops=ops[:1])
                return
            from sr.integrity import STYLE_REASON
            with store.write('person:SELF') as db:
                from sr.integrity import S2_CHECK
                db.execute('DELETE FROM revisions WHERE scope=?', (S2_CHECK,))
                db.execute("DELETE FROM sources WHERE kind='style-origin'")
                db.execute("INSERT INTO people VALUES('SELF','[]')")
                refs = []
                for source, row, words in zip(ids, rows, selections):
                    messages = [dict(line=i, kind='self', text=b['text']) for i, b in enumerate(row['bubbles'])
                                if b['text'] in words]
                    payload = dict(chat_source_id=source, person_id='PERSON_A', messages=messages)
                    refs.append(m._insert_source(db, 'SELF', 'style-sample', canonical(payload),
                                                 sha(source), row['event_group']))
                m._write_claim(db, 'SELF', None, ops[0]['content'], refs, 'fact', 'medium', STYLE_REASON, 'active')
                m._write_claim(db, 'SELF', None, ops[1]['content'], refs[1:], 'fact', 'low', STYLE_REASON, 'pending')

    def test_H7_legacy_split_selection_same_original_event(self):
        writer = self._legacy_writer()
        writer_count = 0
        for independent in (False, True):
            own = [dict(speaker='我', text=w) for w in '甲乙丙丁戊']
            extra = [dict(speaker='对方', text='后来呢')]
            if independent:
                extra.append(dict(speaker='我', text='己'))
            rows = [dict(kind='chat', event_group='A', bubbles=own),
                    dict(kind='chat', event_group='B', bubbles=own + extra)]
            selections = [list('甲乙丙'), list('丁戊己' if independent else '丁戊')]
            for order in ('AB', 'BA', 'delete-first', 'delete-wide'):
                for mode in ['fresh', 'fixture'] + ([writer] if writer else []):
                    with self.subTest(independent=independent, order=order, mode=str(mode)):
                        temp = tempfile.TemporaryDirectory()
                        self.addCleanup(temp.cleanup)
                        root = Path(temp.name).resolve() / 'private'
                        ops = [dict(content='[风格:句长] 短句'), dict(content='[风格:标点] 少用句号')]
                        self._seed_overlap(root, mode, rows, selections, ops)
                        writer_count += isinstance(mode, Path)
                        with closing(Store(root)) as store:
                            m = Memory(store)
                            db = store.db
                            ids = dict(db.execute("SELECT event_group,id FROM sources WHERE kind='chat'"))
                            if mode != 'fresh':
                                self.assertEqual(m.voice_style('PERSON_A')['samples'], dict(messages=0, chats=0))
                                self.assertFalse(m.voice_style('PERSON_A')['global'])
                                sequence = order if order in ('AB', 'BA') else 'AB'
                                deleted = {'delete-first': 'A', 'delete-wide': 'B'}.get(order)
                                if deleted:
                                    m.delete_source(ids[deleted])
                                for group in sequence*2:
                                    if group == deleted:
                                        continue
                                    r = m.style_update(ids[group], selections['AB'.index(group)],
                                                       new_start=1, chat_date='2026-12-04', ops=ops)
                                    self.assertEqual(r['status'], 'legacy_transcript_not_sampled')
                                    self.assertEqual(r['samples'], dict(messages=0, chats=0))
                                    self.assertFalse(m.voice_style('PERSON_A')['global'])
                                    self.assertFalse(any(c['status']=='active' for c in m._style_claims(db)))
                                continue
                            # Fresh controls retain full per-message support checks below.
                            for group in (order if order in ('AB', 'BA') else 'AB'):
                                m.style_update(ids[group], selections['AB'.index(group)], ops=ops[:1])
                                self.assertFalse(m.voice_style('PERSON_A')['ready'])
                            m.style_update(ids['A'], list('丁戊'), ops=ops)
                            if independent:
                                m.style_update(ids['B'], ['己'], ops=ops)
                            remaining = 'A' if order == 'delete-wide' else 'B'
                            m.delete_source(ids['B' if remaining == 'A' else 'A'])
                            style = m.voice_style('PERSON_A')
                            self.assertEqual(style['samples'], dict(messages=5+int(independent and remaining=='B'), chats=1))
                            self.assertFalse(style['global'])
                            claim, = [c for c in m._style_claims(db) if c['content'] == ops[0]['content']]
                            self.assertEqual((claim['status'], claim['confidence']), ('pending', 'low'))
                            marks, = [c for c in m._style_claims(db) if c['content'] == ops[1]['content']]
                            self.assertEqual((marks['status'], marks['confidence']), ('pending', 'low'))
                            linked = {r[0] for r in db.execute('SELECT source_id FROM claim_sources WHERE claim_id=?',
                                                               (marks['id'],))}
                            mark_refs = set()
                            samples = m._style_samples(db)
                            valid = {sid for sid, sample in samples.items()
                                     if any(msg.get('day') for msg in sample['messages'])}
                            self.assertEqual(valid, {r[0] for r in db.execute(
                                'SELECT source_id FROM claim_sources WHERE claim_id=?', (claim['id'],))})
                            actual = []
                            for sid in valid:
                                sample = samples[sid]
                                self.assertEqual(sample['chat_source_id'], ids[remaining])
                                for msg in sample['messages']:
                                    self.assertIn('instance', msg)
                                    support = [claim['id']]
                                    if msg['text'] in selections[1]:
                                        support.append(marks['id'])
                                        mark_refs.add(sid)
                                    self.assertEqual(msg['support'], sorted(support))
                                    actual.append((msg['text'], msg['day'], msg['line']))
                            self.assertEqual(linked, mark_refs)
                            self.assertCountEqual([w for w, _, _ in actual],
                                                  list('甲乙丙丁戊') + (['己'] if independent and remaining=='B' else []))
                            fresh = m.profile_update('PERSON_A', dict(kind='chat', event_group='C',
                                submitted_on='2026-12-05', new_start=1, bubbles=[dict(speaker='我', text='庚')]),
                                [], store.revision('person:PERSON_A'))['source_id']
                            m.style_update(fresh, ['庚'], ops=ops[:1])
                            self.assertEqual(m.voice_style('PERSON_A')['global'], {'length': '短句'})
        if writer:
            self.assertEqual(writer_count, 8)
            print(f'H7_REAL_WRITER_CASES={writer_count}', flush=True)

    def test_M8_delete_unsent_chat_with_existing_origins(self):
        for setup in ('empty', 'active', 'suspended'):
            with self.subTest(setup=setup):
                if setup == 'active':
                    self.learn('PERSON_A', 'A', ['合法样本'])
                elif setup == 'suspended':
                    self._suspend_fifth()
                before = self.samples(), self._suspended()
                draft = self.memory.source('PERSON_A', 'chat', '未发草稿', sent=False)['source_id']
                self.assertTrue(self.memory.delete_source(draft)['source_deleted'])
                self.assertEqual((self.samples(), self._suspended()), before)
                with self.assertRaisesRegex(Error, 'source not found'):
                    self.memory.delete_source(draft)
            self.doCleanups()
            self.setUp()

    def test_M9_confirmed_instance_clears_dead_recovery_metadata(self):
        from sr.voice import scoped_mac
        for order in ('move-first', 'confirm-first'):
            with self.subTest(order=order):
                sid = self.delivery('好')
                a, _ = self.learn('PERSON_A', '二', ['好！'])
                b = self.chat('PERSON_A', '三', ['好！', '其他内容'])
                mac = scoped_mac(self.store.db, 'PERSON_A')
                key = self.memory._origins(self.store.db, 'PERSON_A').get(mac('chat/' + a))['items'][1]['key']
                if order == 'move-first':
                    self.memory.delete_source(a)
                self.memory.feedback_record('PERSON_A', b, sid, result='verbatim', sent_reply='好！', cards=[])
                if order == 'confirm-first':
                    self.memory.delete_source(a)
                self.memory.delete_source(b)
                for row in self.store.query("SELECT content FROM sources WHERE kind='style-origin'"):
                    screen = json.loads(row['content'])
                    for field in ('moved', 'suspended'):
                        self.assertNotIn(key, screen.get(field, {}))
                    for item in screen['items']:
                        if item['key'] == key:
                            self.assertEqual(item['state'], 'ai-confirmed')
                            self.assertNotIn('requested', item)
                self.assertFalse(self.samples())
            self.doCleanups()
            self.setUp()

    def test_recovery_boundaries(self):
        for case in (1, 2, 3, 4, 6, 7, 8, 10, 15):
            with self.subTest(case=case):
                self._check_boundary(case)
            self.doCleanups()
            self.setUp()

    def _check_boundary(self, case):
        person = 'PERSON_A'
        if case in (1, 2, 3, 4):
            a, b, raw, confirm = self._suspend_fifth()
            if case == 1:
                self.memory.delete_source(b)
                self.assertEqual(len(self._suspended()), 1)
                self.memory.delete_source(a)
            if case == 2:
                self.memory.delete_source(a)
                self.store.configure('global', {'style_learning': False}, 0)
                confirm()
                self.assertEqual(self.voice()['samples'], dict(messages=4, chats=1))
                self.assertTrue(self._suspended())
                self.store.configure('global', {'style_learning': True}, 1)
                self.memory.style_update(b, [raw])
                self._check_fifth(b, raw)
            if case == 3:
                self.memory.delete_source(a)
                self.memory.style_reset()
                confirm()
                self.assertFalse(self.samples())
            if case == 4:
                c = self.save(person, '四', [dict(speaker='对方', text='这句只能留在私聊'),
                                            dict(speaker='我', id='right', text=raw),
                                            dict(speaker='对方', text='补图')])
                for source in (a, b):
                    self.memory.delete_source(source)
                    self.assertEqual(len(self._suspended()), 1)
                self.memory.delete_source(c)
            self.assertFalse(self._suspended())
        elif case == 8:
            from sr.voice import ReplyMatcher, scoped_mac
            m = ReplyMatcher([], [('甲'*5000 + '乙', 1)], scoped_mac(self.store.db, person))
            self.assertTrue(m.historical_fragment('甲', '丙'*1000)[0])
            self.assertLess(m.budget, 0)
        elif case == 10:
            sid = self.delivery('明天去散步吧')
            chat, r = self.learn(person, '二', ['明天去散步呀'])
            self.assertEqual(self.states(r), ['ai-inferred'])
            self.store.configure('global', {'style_learning': False}, 0)
            self.memory.feedback_record(person, chat, sid, sent_reply='明天去散步呀', result='unused', authored=True, cards=[])
            self.assertNotIn('明天去散步呀', canonical(self.samples()))
            self.assertEqual(self.voice()['samples'], dict(messages=0, chats=0))
        else:
            own = [dict(speaker='我', text=w, id=w) for w in '甲乙丙丁戊己']
            if case == 15:
                a = self.save(person, 'A', own)
                self.memory.style_update(a, list('甲乙丙丁戊己'))
                b = self.save(person, 'B', own[:3])
                self.save(person, 'C', own[3:])
                self.memory.delete_source(a)
                self.assertEqual(self.voice()['samples'], dict(messages=6, chats=1))
                self.memory.delete_source(b)
                self.assertEqual(self.voice()['samples'], dict(messages=3, chats=1))
                return
            a = self.save(person, 'A', own[:2])
            self.memory.style_update(a, list('甲乙'))
            b = self.save(person, 'B', own[:4])
            if case == 7:
                self.store.configure('global', {'style_learning': False}, 0)
                self.save(person, 'C', own)
                self.memory.delete_source(a)
                self.memory.delete_source(b)
                self.assertFalse(self.samples())
            if case == 6:
                self.memory.delete_source(a)
                self.memory.style_update(b, list('丙丁'))
                c = self.save(person, 'C', own)
                self.memory.delete_source(b)
                self.memory.style_update(c, list('甲乙丙丁戊己'))
                self.assertEqual(self.voice()['samples'], dict(messages=6, chats=3))

    def test_H1_history(self):
        for n, tail in enumerate(('先去看电影呀', '去先看电影呀', '看电影呀', '先去看电影吧')):
            with self.subTest(tail=tail):
                self.delivery('明天一起去看电影')
                first, _ = self.learn('PERSON_A', '二', ['明天一起'])
                self.suggest(first, '二', '吃饭吗', 2)
                if n == 3:
                    middle = self.chat('PERSON_A', '三', ['明天一起', '转场'])
                    self.suggest(middle, '三', '早安', 3)
                _, r = self.learn('PERSON_A', '四', ['明天一起', tail])
                self.assertEqual(self.states(r), ['ai-inferred', 'ai-inferred'])
                self.assert_excluded(r)
            self.doCleanups()
            self.setUp()

    def test_H2_delete_home(self):
        own = [dict(speaker='我', text=w, id=w) for w in '甲乙丙丁戊']
        first = self.save('PERSON_A', 'A', own[:4])
        self.memory.style_update(first, list('甲乙丙丁'), ops=[dict(content='[风格:句长] 短句')])
        wide = self.save('PERSON_A', 'B', own)
        ops = [dict(content='[风格:句长] 短句')]
        self.memory.style_update(wide, list('甲乙丙丁戊'), ops=ops)
        self.memory.delete_source(first)
        before = self.samples()
        self.assertEqual(self.voice()['samples'], dict(chats=2, messages=5))
        self.assertEqual(self.voice()['global'], {'length': '短句'})
        self.memory.style_update(wide, list('甲乙丙丁戊'), ops=ops)
        self.assertEqual(before, self.samples())
        self.memory.delete_source(wide)
        self.assertFalse(self.samples())

    def test_H3_only_selected(self):
        op = [dict(content='[风格:句长] 短句')]
        self.learn('PERSON_A', 'A', list('甲乙丙'), ops=op)
        long = '这是另一条比较长的消息'
        b = self.chat('PERSON_A', 'B', ['丁', long])
        self.memory.style_update(b, ['丁'], ops=op)
        self.memory.style_update(b, [long])
        self.assertTrue(self.voice()['ready'])
        self.assertEqual(self.voice()['global'], {})
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['status'], 'pending')
        self.memory.style_update(b, [long], ops=op)
        self.assertEqual(self.voice()['global'], {'length': '短句'})

    def test_M1_restore_support(self):
        op = [dict(content='[风格:句长] 短句')]
        self.learn('PERSON_A', 'A', list('甲乙丙丁'), ops=op)
        sid = self.delivery('明天一起去看电影')
        anchor = dict(speaker='对方', text='这句只能留在私聊')
        left = dict(speaker='我', id='left', text='明天一起去看电')
        raw = '影呀' + '天空白云' * 6
        right = dict(speaker='我', id='right', text=raw)
        a = self.save('PERSON_A', '二', [anchor, right])
        self.memory.style_update(a, [raw], ops=op)
        def check(count, status):
            claim, = self.memory.profile('SELF')['claims']
            self.assertEqual(claim['status'], status)
            refs = self.store.query('SELECT source_id FROM claim_sources WHERE claim_id=?', (claim['id'],))
            self.assertEqual(len(refs), count)
            self.assertCountEqual([r['source_id'] for r in refs], [r['id'] for r in self.samples()])
            self.assertEqual(self.voice()['global'], {'length': '短句'} if count == 2 else {})
        check(2, 'active')
        self.save('PERSON_A', '二', [anchor, left])
        wide = self.save('PERSON_A', '二', [anchor, left, right])
        self.memory.style_update(wide, [raw])
        check(1, 'pending')
        self.memory.feedback_record('PERSON_A', a, sid, result='unused', authored=True, cards=[], sent_reply=raw)
        check(2, 'active')

    def test_M2_auto_short(self):
        sid = self.delivery('好')
        chat, r = self.learn('PERSON_A', '二', ['好！', '好！'])
        self.assertEqual(self.states(r), ['pending', 'pending'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='好！', sent_lines=[2], cards=[])
        self.assertFalse(self.samples())
        r = self.memory.style_update(chat, ['好！', '好！'])
        self.assertEqual(self.states(r), ['pending', 'pending'])
        self.assert_excluded(r)

    def test_M3_first_notice(self):
        for route in ('feedback', 'crop', 'muted'):
            with self.subTest(route=route):
                if route == 'muted':
                    self.store.configure('global', {'style_learning_notice': False}, 0)
                sid = self.delivery('好')
                if route == 'crop':
                    bubble = dict(speaker='我', text='我要加班', id='a')
                    chat = self.save('PERSON_A', '二', [bubble])
                    self.assert_excluded(self.memory.style_update(chat, ['我要加班']))
                    def apply():
                        return self.memory.profile_update('PERSON_A', dict(kind='chat', event_group='二',
                            bubbles=[dict(speaker='对方', text='这句只能留在私聊'), bubble]), [],
                            self.store.revision('person:PERSON_A'))
                else:
                    chat, r = self.learn('PERSON_A', '二', ['好'])
                    self.assert_excluded(r)
                    def apply():
                        return self.memory.feedback_record('PERSON_A', chat, sid, result='unused', authored=True,
                                                           sent_reply='好', cards=[])
                self.assertEqual(apply().get('show_notice', False), route != 'muted')
                self.assertEqual(self.voice()['notice_shown'], route != 'muted')
                self.assertFalse(apply().get('show_notice', False))
            self.doCleanups()
            self.setUp()

    def test_H3_legacy_lines(self):
        op = [dict(content='[风格:句长] 短句')]
        self.learn('PERSON_A', 'A', list('甲乙丙'), ops=op)
        b = self.chat('PERSON_A', 'B', ['丁', '戊'])
        with self.store.write('person:SELF') as db:
            db.execute("DELETE FROM sources WHERE kind='style-origin'")
        self.memory.style_update(b, ['戊'])
        self.memory.style_update(b, ['丁'], ops=op)
        self.assertEqual(self.voice()['global'], {})

    def test_M3_distinct_stable_ids_with_repeated_body_skip_alignment(self):
        from sr.voice import align
        with patch('sr.memory.align', wraps=align) as compare:
            for n in range(12):
                self.save('PERSON_A', str(n), [dict(speaker='我', text='好呀', id=str(n))])
        self.assertEqual(compare.call_count, 0)
        # A conflicting ID must still be compared, even with a different body.
        chat = self.save('PERSON_A', '冲突', [dict(speaker='我', text='不同', id='3')])
        self.assertEqual(self.states(self.memory.style_update(chat, ['不同'])), ['pending'])

    def test_L1_pending_split_keeps_old_punctuation_after_another_delivery(self):
        self.delivery('明天见早点休息！')
        first, r = self.learn('PERSON_A', '二', ['明天见？'])
        self.assert_excluded(r)
        self.suggest(first, '二', '还没吃饭吧', 2)
        _, r = self.learn('PERSON_A', '三', ['明天见？', '早点休息！'])
        self.assertEqual(r['samples'], dict(chats=0, messages=0))
        self.assert_excluded(r)

    def test_H2_single_character_cannot_be_inferred_from_ambiguous_overlap(self):
        self.delivery('先吃', '吃饭')
        _, r = self.learn('PERSON_A', '二', ['先吃饭'])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.assert_excluded(r)

    def test_M2_corrected_unused_removes_invalid_streak(self):
        sid = self.delivery('一起去看电影')
        chat = self.chat('PERSON_A', '二', ['收到'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='收到')
        self.suggest(chat, '二', '要不要一起吃饭', 2)
        sid = self.memory.last_suggestion('PERSON_A')['source_id']
        newer = self.chat('PERSON_A', '三', ['收到', '下周吧'])
        self.memory.feedback_record('PERSON_A', newer, sid, sent_reply='下周吧')
        self.assertIn('连续两次未采用', canonical(self.memory.profile('PERSON_A')))
        r = self.memory.feedback_record('PERSON_A', newer, sid, sent_reply='下周吧', result='edited',
                                        category='平淡回应', reaction='说可以')
        self.assertNotIn('连续两次未采用', canonical(self.memory.profile('PERSON_A')))
        self.assertIn('撤回 [待核实]', canonical(r['changes']))
        self.assertIn('[反应] [V20]', canonical(r['changes']))

    def test_M2_same_description_reports_evidence_count(self):
        sid = self.delivery('收到')
        chat = self.chat('PERSON_A', '二', ['收到'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='收到', category='平淡回应', reaction='说可以')
        self.suggest(chat, '二', '好呀', 2)
        sid = self.memory.last_suggestion('PERSON_A')['source_id']
        newer = self.chat('PERSON_A', '三', ['收到', '好呀'])
        self.memory.feedback_record('PERSON_A', newer, sid, sent_reply='好呀', category='平淡回应', reaction='说可以')
        r = self.memory.feedback_record('PERSON_A', newer, sid, sent_reply='好呀', result='unused')
        self.assertIn('2 → 1', canonical(r['changes']))

    def test_A29_a_deleted_old_delivery_keeps_split_exclusion(self):
        sid = self.delivery('明天一起去看电影')
        first, _ = self.learn('PERSON_A', '二', ['明天一起'])
        self.suggest(first, '二', '还没吃饭吧', 2)
        self.memory.delete_source(sid)
        _, r = self.learn('PERSON_A', '三', ['明天一起', '去看电影'])
        self.assert_excluded(r)
        self.assertEqual(self.states(r), ['ai-inferred'] * 2)

    def test_L1_split_changed_mark_already_in_another_version(self):
        self.delivery('明天见，早点休息！', '明天见？早点休息！')
        _, r = self.learn('PERSON_A', '二', ['明天见？', '早点休息！'])
        self.assert_excluded(r)

    def assert_excluded(self, receipt):
        self.assertEqual(receipt['samples'], {'chats': 0, 'messages': 0})
        self.assertFalse(receipt['show_notice'])
        self.assertFalse(self.samples())

    def test_A29_a_pending_survives_intervening_delivery(self):
        self.delivery('明天一起去看电影')
        first, r = self.learn('PERSON_A', '二', ['明天一起'])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.suggest(first, '二', '还没吃饭吧', 2)
        last, r = self.learn('PERSON_A', '三', ['明天一起', '去看电影'])
        self.assert_excluded(r)
        self.assertEqual(self.states(r), ['ai-inferred'] * 2)
        self.assert_excluded(self.memory.style_update(last, ['去看电影']))
        self.assertEqual(self.states(self.memory.style_update(first, ['明天一起'])), ['ai-inferred'])

    def test_A29_a_three_rounds_and_stable_ids(self):
        self.delivery('放学之后我们一起去看个电影')
        a, b, c = [dict(speaker='我', text=t, id=t) for t in ('放学之后', '我们一起', '去看个电影')]
        for n, crop in enumerate(([dict(speaker='对方', text='这句只能留在私聊'), a], [a, b], [b, c]), 2):
            chat = self.save('PERSON_A', str(n), crop)
            r = self.memory.style_update(chat, [crop[-1]['text']])
            self.assert_excluded(r)
            self.assertEqual(self.states(r), ['ai-inferred'])
            if n < 4:
                self.suggest(chat, str(n), '还没吃饭吧', n)

    def test_A09_complete_single_character_and_reordered_fragments(self):
        self.delivery('好', '明天见', '好呀', '行', '明天去公园，记得带伞')
        for i, word in enumerate(('好明天见', '好呀行', '记得带伞，明天去公园')):
            with self.subTest(word=word):
                _, r = self.learn('PERSON_A', str(i), [word])
                self.assert_excluded(r)
        _, r = self.learn('PERSON_A', '单独', ['行'])
        self.assertEqual(self.states(r), ['ai-inferred'])

    def test_A19_joint_coverage_only_retains_certain_delta(self):
        self.delivery('好', '明天见')
        _, r = self.learn('PERSON_A', '二', ['好明天见我带伞'])
        self.assert_excluded(r)

    def test_S10_a_check_every_extracted_delta(self):
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '关', ['我在地铁站等你'])
        self.store.configure('global', {'style_learning': True}, 1)
        self.delivery('我去买票')
        _, r = self.learn('PERSON_A', '二', ['我去买票我在地铁站等你'])
        self.assert_excluded(r)
        _, r = self.learn('PERSON_A', '三', ['我在地铁站等你我去买票到时联系'])
        self.assert_excluded(r)

    def test_M2_feedback_correction_reports_removed_reaction(self):
        sid = self.delivery('好的')
        chat = self.chat('PERSON_A', '二', ['好的'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='好的', category='平淡回应', reaction='对方说可以')
        result = self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='好的', result='unused')
        self.assertFalse(result['duplicate'])
        self.assertIn('撤回 [反应] [V20] 平淡回应：对方说可以', result['changes'])
        self.assertFalse(self.memory.profile('PERSON_A')['claims'])
        self.assertFalse(self.runtime.context('PERSON_A')['card_feedback_summary'])
        retry = self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='好的', result='unused')
        self.assertTrue(retry['duplicate'])
        self.assertFalse(retry['changes'])

    def test_M2_corrected_evidence_rebuilds_count_and_selection(self):
        sid = self.delivery('好的')
        chat = self.chat('PERSON_A', '二', ['好的'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='好的', category='平淡回应', reaction='第一轮')
        self.suggest(chat, '二', '收到', 2)
        sid = self.memory.last_suggestion('PERSON_A')['source_id']
        newer = self.chat('PERSON_A', '三', ['好的', '收到'])
        self.memory.feedback_record('PERSON_A', newer, sid, sent_reply='收到', category='平淡回应', reaction='第二轮')
        self.assertTrue(self.runtime.context('PERSON_A')['card_feedback_summary'][0]['selection_eligible'])
        result = self.memory.feedback_record('PERSON_A', newer, sid, sent_reply='收到', result='unused')
        claim = self.memory.profile('PERSON_A')['claims'][0]
        self.assertEqual(claim['source_refs'], [chat])
        summary = self.runtime.context('PERSON_A')['card_feedback_summary'][0]
        self.assertEqual(summary['event_group_count'], 1)
        self.assertFalse(summary['selection_eligible'])
        self.assertFalse(result['duplicate'])
        self.assertIn('第一轮', canonical(result['changes']))
        self.assertIn('第二轮', canonical(result['changes']))

    def test_M3_120_chats_bound_origin_reads_and_alignment(self):
        from sr.voice import align
        # Count expensive operations, not noisy wall time on CI.
        writes = []
        self.store.db.set_trace_callback(lambda sql: writes.append(sql[:20]) if
                                         sql.startswith('UPDATE sources SET content=') else None)
        with patch('sr.memory.align', wraps=align) as compare, patch.object(
                self.memory, '_origins', wraps=self.memory._origins) as reads:
            for i in range(120):
                crop = [dict(speaker='对方', id=f'o{i}-{j}', text=f'第{i}个事件中第{j}次提问') for j in range(7)]
                crop.append(dict(speaker='我', id=f'm{i}', text=f'今天是第{i}次回复'))
                from datetime import date, timedelta
                day = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
                chat = self.memory.profile_update('PERSON_A', dict(kind='chat', event_group=str(i),
                    bubbles=crop, submitted_on=day, new_start=1), [], self.store.revision('person:PERSON_A'))['source_id']
                r = self.memory.style_update(chat, [crop[-1]['text']])
        self.store.db.set_trace_callback(None)
        self.assertEqual(r['samples'], dict(chats=120, messages=120))
        self.assertLessEqual(reads.call_count, 240)
        self.assertLessEqual(compare.call_count, 120)
        self.assertLessEqual(len(writes), 120)

    def test_L1_split_punctuation_at_unique_boundary(self):
        self.delivery('明天见，早点休息！')
        _, r = self.learn('PERSON_A', '二', ['明天见？', '早点休息！'])
        self.assertEqual(r['samples'], dict(chats=0, messages=0))
        self.assertFalse(r['show_notice'])
        self.assert_excluded(r)

    def test_A24_identical_short_screens_in_different_events(self):
        crop = [dict(speaker='对方', text='嗯'), dict(speaker='我', text='好')]
        first = self.save('PERSON_A', '第一天', crop)
        second = self.save('PERSON_A', '第二天', crop)
        self.assertNotEqual(first, second)
        self.assertEqual(second, self.save('PERSON_A', '第二天', crop))
        self.assertEqual(self.states(self.memory.style_update(second, ['好'])), ['pending'])

    def test_S06_multiline_bubbles_split_after_deletion(self):
        self.store.configure('global', {'style_learning': False}, 0)
        chat = self.chat('PERSON_A', '关', ['明天见\n记得带伞'])
        self.memory.delete_source(chat)
        self.store.configure('global', {'style_learning': True}, 1)
        _, r = self.learn('PERSON_A', '开', ['明天见', '记得带伞'])
        self.assertEqual(self.states(r), ['off', 'off'])
        off = self.store.query("SELECT content FROM sources WHERE kind='style-off-fingerprint'")
        self.assertEqual(len(json.loads(off[0]['content'])), 3)

    def test_A07_A29_overlap_cannot_bridge_intervening_other(self):
        self.delivery('明天早点去看电影')
        a = dict(speaker='我', text='明天早点', id='a')
        b = dict(speaker='我', text='去看电影', id='b')
        self.save('PERSON_A', '二', [dict(speaker='对方', text='这句只能留在私聊'),
                                     a, dict(speaker='对方', text='等等'), b])
        cropped = self.save('PERSON_A', '二', [a, b])
        self.assertEqual(self.states(self.memory.style_update(cropped, [a['text'], b['text']])), ['ai-inferred']*2)

    def test_R08_sample_lookup_does_not_disclose_instance_mac(self):
        _, r = self.learn('PERSON_A', '一', ['自己说的'])
        raw = self.command('source-get', dict(identifier='SELF', source_id=r['sample_source_id']))['result']
        self.assertNotIn('instance', raw['content'])
        self.assertIn('自己说的', raw['content'])

    def test_A19_A23_long_delivery_retains_only_clear_addition(self):
        sent = '明天一起逛公园'
        self.delivery(sent)
        _, r = self.learn('PERSON_A', '二', [sent + '我先去超市买点饮料和吃的再顺路去书店接你回家之后一起吃晚饭吧'])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.assertNotIn(sent, canonical(self.samples()))
        self.assert_excluded(r)

    def test_A35_short_duplicate_without_feedback_is_ambiguous(self):
        self.delivery('嗯')
        _, r = self.learn('PERSON_A', '二', ['嗯', '嗯'])
        self.assertEqual(self.states(r), ['pending', 'pending'])
        self.assertFalse(self.samples())

    def test_A34_pending_not_reclassified_as_historical_self(self):
        self.delivery('明天跟我一起去看电影')
        first, r = self.learn('PERSON_A', '二', ['明天跟我'])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.suggest(first, '二', '我在门口等你', 2)
        _, r = self.learn('PERSON_A', '三', ['明天跟我', '我在门口等你'])
        self.assertEqual(self.states(r), ['ai-inferred', 'ai-inferred'])
        self.assertFalse(self.samples())

    def test_A39_changed_punctuation_keeps_only_new_marks(self):
        self.delivery('到家了！')
        _, r = self.learn('PERSON_A', '二', ['到家了！？'])
        self.assertEqual(r['samples']['messages'], 0)
        self.assertFalse(self.samples())

    def test_A32_feedback_cannot_relabel_a_pre_delivery_occurrence(self):
        origin, _ = self.learn('PERSON_A', '一', ['收到'])
        self.suggest(origin, '一', '收到')
        sid = self.memory.last_suggestion('PERSON_A')['source_id']
        chat = self.chat('PERSON_A', '二', ['收到', '改天吧'])
        self.memory.feedback_record('PERSON_A', chat, sid, result='verbatim', sent_reply='收到', cards=[])
        self.assertIn('收到', canonical(self.samples()))
        self.assertEqual(self.states(self.memory.style_update(chat, ['收到', '改天吧'])), ['self', 'pending'])

    def test_A09_A19_multiple_replies_and_short_versions(self):
        origin = self.chat('PERSON_A', '一', [])
        self.memory.suggestion_record('PERSON_A', ['今晚见', '我来接你'], [], 'daily', 1, '一', origin)
        _, r = self.learn('PERSON_A', '二', ['今晚见我来接你', '今晚见我来接你我带伞'])
        self.assertEqual(self.states(r), ['ai-inferred'] * 2)
        self.assert_excluded(r)

    def test_A19_uncertain_diff_boundaries(self):
        self.delivery('我们周末去看电影')
        _, r = self.learn('PERSON_A', '二', ['我们周末去看电影我们周末去看电影'])
        self.assertFalse(self.samples())
        self.assertNotEqual(self.states(r), ['self'])
        self.assertEqual(self.states(r), ['ai-inferred'])

    def test_A38_edited_overlap_uses_original_delivery(self):
        sid = self.delivery('明天一起去散步')
        chat = self.chat('PERSON_A', '二', ['明天去散步吧'])
        self.memory.feedback_record('PERSON_A', chat, sid, result='edited', sent_reply='明天去散步吧', cards=[])
        self.memory.style_update(chat, ['明天去散步吧'])
        self.suggest(chat, '二', '晚上去看电影', 2)
        self.learn('PERSON_A', '三', ['明天去散步吧', '晚上去看电影'])
        self.assertFalse(self.samples())

    def test_A34_explicit_unused_releases_automatic_short_exclusion(self):
        sid = self.delivery('好')
        chat = self.chat('PERSON_A', '二', ['好'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='好', cards=[])
        self.assertEqual(self.states(self.memory.style_update(chat, ['好'])), ['ai-inferred'])
        self.assertEqual(self.voice()['samples'], dict(chats=0, messages=0))
        self.memory.feedback_record('PERSON_A', chat, sid, result='unused', authored=True, sent_reply='好', cards=[])
        self.assertEqual(self.voice()['samples'], dict(chats=1, messages=1))
        self.assertEqual(self.states(self.memory.style_update(chat, ['好'])), ['self'])
        self.memory.feedback_record('PERSON_A', chat, sid, result='unused', authored=True, sent_reply='好', cards=[])
        self.assertEqual(self.memory.style_update(chat, ['好'])['samples'], dict(chats=1, messages=1))

    def test_R06_excess_work_is_recorded_as_incomplete(self):
        self.delivery(*[str(i) * 1900 for i in range(10)])
        _, r = self.learn('PERSON_A', '二', ['a' * 1900, '9' * 1900])
        self.assertEqual(self.states(r), ['pending', 'ai-inferred'])
        self.assertFalse(r['messages'][0]['coverage_complete'])

    def test_R14_legacy_sample_no_new_identity_without_evidence(self):
        chat, _ = self.learn('PERSON_A', '旧', ['早先说过'])
        with self.store.write('person:SELF') as db:
            db.execute("DELETE FROM sources WHERE kind='style-origin'")
            row = self.samples()[0]
            payload = json.loads(row['content'])
            del payload['messages'][0]['instance']
            db.execute("UPDATE sources SET content=? WHERE id=?", (canonical(payload), row['id']))
        r = self.memory.style_update(chat, ['早先说过'])
        self.assertEqual(r['status'], 'legacy_transcript_not_sampled')
        self.assertEqual(self.voice()['samples']['messages'], 0)
        old, = [r for r in self.samples() if 'instance' not in r['content']]
        self.assertEqual(old['id'], row['id'])
        self.assertEqual(len(self.samples()), 1)

    def test_A30_confirm_retracts_only_one_and_rolls_back(self):
        sid = self.delivery('周五下午出去走走')
        op = {'content': '[风格:句长] 短句'}
        self.learn('PERSON_B', '一', ['一', '二', '三', '四'], ops=[op])
        chat = self.chat('PERSON_A', '新', ['周五下午出去走走'])
        # Reproduce a previously misclassified instance before stronger evidence arrives.
        with self.store.write('person:SELF') as db:
            row = db.execute("SELECT * FROM sources WHERE kind='style-origin' AND person_id='PERSON_A' "
                             "AND content LIKE '%ai-inferred%'").fetchone()
            screen = json.loads(row['content'])
            item = screen['items'][1]
            item['state'] = 'self'
            # Simulate a legacy false positive before an AI proof existed.
            # A contradictory self with a proof is blocked at sample admission.
            item.pop('exclusion', None)
            db.execute("UPDATE sources SET content=? WHERE id=?", (canonical(screen), row['id']))
        fake = dict(line=1, text='周五下午出去走走', kind='self', instance=item['key'], day=item['day'])
        with patch.object(self.memory, '_classify_screen', return_value=(
                {1: (dict(line=2, kind='self', state='self'), fake)}, False)):
            self.memory.style_update(chat, [fake['text']], ops=[op])
        self.assertTrue(self.voice('PERSON_B')['ready'])
        kwargs = dict(result='verbatim', sent_reply=fake['text'], cards=[])
        with patch.object(self.memory, '_refresh_style_claims', side_effect=Error('abort')), self.assertRaises(Error):
            self.memory.feedback_record('PERSON_A', chat, sid, **kwargs)
        self.assertTrue(self.voice('PERSON_B')['ready'])
        self.memory.feedback_record('PERSON_A', chat, sid, **kwargs)
        self.assertFalse(self.voice('PERSON_B')['ready'])
        self.assertNotIn(fake['text'], canonical(self.samples()))
        self.assertFalse(self.voice()['global'])
        self.assertEqual(self.store.query("SELECT count(*) AS n FROM claim_sources"), [{'n': 1}])

    def test_A34_unlocated_edited_result_blocks_cropped_reply(self):
        sid = self.delivery('一起去散步')
        chat = self.save('PERSON_A', '二', [dict(speaker='我', text='我得加班', id='a')])
        self.memory.feedback_record('PERSON_A', chat, sid, result='edited', cards=[])
        self.assertEqual(self.states(self.memory.style_update(chat, ['我得加班'])), ['pending'])
        self.assertEqual(self.voice()['samples'], dict(chats=0, messages=0))
        self.memory.feedback_record('PERSON_A', chat, sid, result='edited', cards=[], sent_reply='我得加班')
        self.assertEqual(self.states(self.memory.style_update(chat, ['我得加班'])), ['pending'])
        self.assertFalse(self.samples())
        r = self.memory.style_update(chat, ['我得加班'])
        self.assert_excluded(r)
        self.assertFalse(self.voice()['notice_shown'])

    def test_A24_short_context_different_events(self):
        self.delivery('行')
        chat = self.chat('PERSON_A', '二', ['好', '行'])
        self.suggest(chat, '二', '开会呢', 2)
        cropped = self.save('PERSON_A', '三', [dict(speaker='我', text='好'), dict(speaker='我', text='行')])
        self.assertEqual(self.states(self.memory.style_update(cropped, ['好', '行'])), ['pending', 'pending'])

    def test_A26_repeated_id_in_one_screen(self):
        chat = self.save('PERSON_A', '新', [dict(speaker='我', text=t, id='冲突') for t in ('不同', '正文')])
        self.assertEqual(self.states(self.memory.style_update(chat, ['不同', '正文'])), ['pending'] * 2)
        self.assertFalse(self.samples())

    def test_A29_three_crops_share_only_one_bubble(self):
        self.delivery('放学之后我们一起去看个电影')
        a, b, c = [dict(speaker='我', text=t, id=t) for t in ('放学之后', '我们一起', '去看个电影')]
        for n, crop in enumerate(([dict(speaker='对方', text='这句只能留在私聊'), a], [a, b], [b, c])):
            chat = self.save('PERSON_A', '二', crop)
            r = self.memory.style_update(chat, [crop[-1]['text']])
            self.assertEqual(self.states(r), ['ai-inferred'])
        self.assertFalse(self.samples())

    def test_A18_replay_does_not_remove_punctuation(self):
        self.delivery('今晚见啦')
        chat, _ = self.learn('PERSON_A', '二', ['今晚见啦！'])
        self.suggest(chat, '二', '晚安', 2)
        self.learn('PERSON_A', '三', ['今晚见啦！', '出去咯'])
        self.assertNotIn('punctuation', canonical(self.samples()))
        self.assertNotIn('今晚见啦', canonical(self.samples()))

    def test_A34_same_id_pending_can_be_resolved(self):
        self.delivery('今晚见啦')
        a = dict(speaker='我', text='我要加班', id='a')
        chat = self.save('PERSON_A', '二', [a])
        self.assertEqual(self.states(self.memory.style_update(chat, [a['text']])), ['pending'])
        self.assertEqual(self.voice()['samples'], dict(chats=0, messages=0))
        wider = self.save('PERSON_A', '二', [dict(speaker='对方', text='这句只能留在私聊'), a])
        self.assertEqual(self.states(self.memory.style_update(wider, [a['text']])), ['self'])
        self.assertEqual(self.voice()['samples'], dict(chats=1, messages=1))
        self.assertEqual(self.states(self.memory.style_update(chat, [a['text']])), ['self'])
        self.assertEqual(self.voice()['samples']['messages'], 1)
        self.assertEqual(self.voice()['samples'], dict(chats=1, messages=1))

    def test_S08_S09_S12(self):
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '二', ['嗯'])
        self.store.configure('global', {'style_learning': True}, 1)
        plain = self.memory.source('PERSON_A', 'chat', '我：嗯')['source_id']
        self.assertEqual(self.memory.style_update(plain, ['嗯'])['samples']['messages'], 0)
        self.store.configure('global', {'style_learning': False}, 2)
        self.store.db.execute('DELETE FROM config WHERE scope=?', (VOICE_KEY_SLOT,))
        with self.assertRaises(Error):
            self.memory.source('PERSON_A', 'chat', '我：不要采集')
        self.assertFalse(self.store.query("SELECT id FROM sources WHERE content LIKE '%不要采集%'"))
        self.assertEqual(self.store.query("SELECT count(*) AS n FROM sources WHERE kind='style-origin'"), [{'n': 1}])

    def delivery(self, *variants):
        chat = self.chat('PERSON_A', '起点', [])
        for variant in variants:
            self.suggest(chat, '起点', variant)
        return self.memory.last_suggestion('PERSON_A')['source_id']

    def states(self, result):
        return [m['state'] for m in result['messages']]

    def test_A01_A02_A03_A04_A05_A06_A08_A18_A39(self):
        self.delivery('今天，下雨了。', 'Hello, world!', '明天一起去散步')
        words = ['今天，下雨了。', 'Hello, world!', '今天，下雨了？！', '今天', '下雨了',
                 '明天一', '起去散步', '明天一', '起去', '散步']
        _, receipt = self.learn('PERSON_A', '后续', words)
        self.assertEqual(receipt['samples'], dict(chats=0, messages=0))
        self.assertFalse(receipt['show_notice'])
        self.assertTrue(all(s.startswith('ai-') for s in self.states(receipt)))
        self.assertEqual(len(receipt['messages']), len(words))
        self.assertEqual(self.states(receipt), ['ai-inferred'] * len(words))
        self.assertFalse(self.samples())

    def test_A39a_existing_punctuation(self):
        self.delivery('一起走吧。', '一起走吧！')
        _, receipt = self.learn('PERSON_A', '后续', ['一起走吧！'])
        self.assertEqual(self.states(receipt), ['ai-inferred'])
        self.assertEqual(self.samples(), [])

    def test_A07_A29_A34_A37(self):
        self.delivery('明天傍晚去逛公园')
        anchor = dict(speaker='对方', text='这句只能留在私聊')
        left, right = dict(speaker='我', text='明天傍', id='a'), dict(speaker='我', text='晚去逛公园')
        first = self.save('PERSON_A', '后续', [anchor, left])
        result = self.memory.style_update(first, ['明天傍'])
        self.assertEqual(self.states(result), ['ai-inferred'])
        self.assertFalse(result['show_notice'])
        interrupted = self.save('PERSON_A', '后续', [anchor, left, dict(speaker='对方', text='？'), right])
        self.assertEqual(self.states(self.memory.style_update(interrupted, ['明天傍', '晚去逛公园'])),
                         ['ai-inferred', 'ai-inferred'])
        last = self.save('PERSON_A', '后续', [left, right])
        self.assertEqual(self.states(self.memory.style_update(last, ['晚去逛公园'])), ['ai-inferred'])
        self.memory.delete_source(first)
        self.assertFalse(self.samples())

    def test_A09_A19_A33(self):
        self.delivery('茶水准备好了，' + '甲' * 80, '周末再见，' + '乙' * 80)
        _, r = self.learn('PERSON_A', '后续', ['茶水准备好了周末再见', '茶水准备好了我带蛋糕周末再见'])
        self.assertEqual(self.states(r), ['ai-inferred'] * 2)
        self.assert_excluded(r)

    def test_A11_A12_A13_A14_A31_A35_A36(self):
        sid = self.delivery('好的', '没问题')
        bubbles = [dict(speaker='对方', text='这句只能留在私聊'),
                   dict(speaker='我', text='好的', id='a'), dict(speaker='我', text='好的', id='b')]
        chat = self.save('PERSON_A', '后续', bubbles)
        kwargs = dict(sent_reply='好的', cards=[])
        self.memory.feedback_record('PERSON_A', chat, sid, **kwargs)
        self.assertEqual(self.states(self.memory.style_update(chat, ['好的'] * 2)), ['pending'] * 2)
        self.memory.feedback_record('PERSON_A', chat, sid, result='verbatim', sent_lines=[2], **kwargs)
        self.assertEqual(self.states(self.memory.style_update(chat, ['好的'] * 2)), ['ai-confirmed', 'ai-inferred'])
        self.assertEqual(self.voice()['samples'], dict(chats=0, messages=0))
        self.suggest(chat, '后续', '明天去公园', 2)
        later = self.save('PERSON_A', '新', bubbles + [dict(speaker='我', text='好的', id='c'),
                                                     dict(speaker='我', text='没问题', id='d')])
        # Knowing which reply was sent does not prove authorship.
        self.memory.feedback_record('PERSON_A', later, self.memory.last_suggestion('PERSON_A')['source_id'],
                                    result='unused', cards=[], sent_reply='没问题', sent_lines=[5])
        self.assertEqual(self.states(self.memory.style_update(later, ['好的'] * 3 + ['没问题'])),
                         ['ai-confirmed', 'ai-inferred', 'self', 'ai-inferred'])
        self.assertEqual(self.voice()['samples'], dict(chats=1, messages=1))
        r = self.memory.style_update(later, ['好的'] * 3 + ['没问题'])
        self.assertEqual(r['samples'], dict(chats=1, messages=1))
        self.assertEqual([m['line'] for m in json.loads(self.samples()[0]['content'])['messages']], [3])

    def test_A16_auto_single_then_explicit(self):
        sid = self.delivery('嗯')
        chat = self.chat('PERSON_A', '新', ['嗯'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='嗯', cards=[])
        self.assertEqual(self.states(self.memory.style_update(chat, ['嗯'])), ['ai-inferred'])
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply='嗯', cards=[], result='verbatim')
        self.memory.delete_source(sid)
        self.memory.style_reset()
        self.assertEqual(self.states(self.memory.style_update(chat, ['嗯'])), ['ai-confirmed'])

    def test_A15_A17_R13(self):
        sid = self.delivery('今晚一起去看电影', '，'.join(str(i) for i in range(33)))
        self.memory.delete_source(sid)
        _, r = self.learn('PERSON_A', '新', ['今晚一起去看电影', '今晚一起去看戏', '32'])
        self.assertEqual(self.states(r), ['ai-inferred'] * 3)
        self.assert_excluded(r)
        self.assertFalse(self.samples())

    def test_A20_A40(self):
        words = ['🙋🏽‍♀️！！', '？？？', '👨‍👩‍👧‍👦']
        _, r = self.learn('PERSON_A', '开头', words)
        self.assertEqual(self.states(r), ['self'] * 3)
        self.assertEqual([m['text'] for m in json.loads(self.samples()[0]['content'])['messages']], words)

    def test_A23_threshold(self):
        self.delivery('abcdefg' + 'x' * 13)
        _, r = self.learn('PERSON_A', '新', ['abcdefg' + 'y' * 13, 'abcdef' + 'z' * 14])
        self.assertEqual(self.states(r), ['ai-inferred'] * 2)
        self.assert_excluded(r)

    def test_A24_A26_A28(self):
        self.save('PERSON_A', '一', [dict(speaker='对方', text='他', id='a'),
                                    *[dict(speaker='我', text='好') for _ in range(3)]])
        conflict = self.save('PERSON_A', '二', [dict(speaker='我', text='他', id='a'),
                                               dict(speaker='我', text='好'), dict(speaker='我', text='好')])
        self.assertEqual(self.states(self.memory.style_update(conflict, ['他', '好', '好'])), ['pending'] * 3)

    def test_A30_A38_R09(self):
        sid = self.delivery('明天一起看电影')
        chat, result = self.learn('PERSON_A', '新', ['看电影顺便带上我的新相机和三脚架还有背包'])
        self.assertEqual(self.states(result), ['ai-inferred'])
        self.memory.feedback_record('PERSON_A', chat, sid, result='edited', cards=[],
                                    sent_reply='看电影顺便带上我的新相机和三脚架还有背包')
        self.assertNotIn('看电影', canonical(self.samples()))
        self.assertFalse(self.samples())

    def test_R01_R02_R03_R04_R05_R06(self):
        self.delivery(*['，，'.join(['重复'] * n) for n in [32, 33, 100, 200, 300, 400]])
        rows = [json.loads(r['content']) for r in self.fingerprints()]
        self.assertEqual(sum(r['complete'] for r in rows), 1)
        self.assertTrue(all(len(r['parts']) <= 32 and len(r['runs']) <= 528 and r['whole'] for r in rows))
        _, result = self.learn('PERSON_A', '新', ['重复重复', '未覆盖'])
        self.assertEqual(self.states(result), ['ai-inferred', 'pending'])

    def test_S10_S11_S15_S16(self):
        sid = self.delivery('明天一起看电影')
        self.store.configure('global', {'style_learning': False}, 0)
        with patch('sr.memory.fingerprint', side_effect=Error('rollback')), self.assertRaises(Error):
            self.chat('PERSON_A', '二', ['明天看电影啦'])
        self.assertEqual(len(self.store.query("SELECT id FROM sources WHERE kind='chat'")), 1)
        chat = self.chat('PERSON_A', '二', ['明天看电影啦'])
        self.store.configure('global', {'style_learning': True}, 1)
        self.memory.feedback_record('PERSON_A', chat, sid, result='edited', cards=[], sent_reply='明天看电影啦')
        self.memory.delete_source(chat)
        _, r = self.learn('PERSON_A', '三', ['明天看电影啦', '嗯'])
        self.assertEqual(self.states(r)[0], 'off')
        self.assertNotIn('明天看电影啦', canonical(self.samples()))

    def test_R14_legacy_windows_are_not_confirmation(self):
        from sr.voice import scoped_mac, fingerprint
        with self.store.write('person:PERSON_A') as db:
            mac = scoped_mac(db, 'PERSON_A')
            self.memory._insert_source(db, 'PERSON_A', 'style-fingerprint',
                                       canonical(fingerprint('明天一起散步', mac)), mac('明天一起散步'), 'old', False)
        _, result = self.learn('PERSON_A', '新', ['明天一起'])
        self.assertEqual(self.states(result), ['pending'])
        self.assertFalse(self.samples())

    def test_configuration_scope_defaults_and_plain_language_status(self):
        defaults = self.command('config-get', {'scope': 'global'})['result']
        self.assertEqual(defaults['config'], {'style_learning': True, 'style_learning_notice': True})
        for scope, data in (
            ('global', {'style_learning': 1}), ('global', {'style_learning_notice': 'true'}),
            ('SELF', {'style_learning': False}), ('PERSON_A', {'style_learning_notice': False}),
            ('global', {'style_tuning': {}}), ('SELF', {'style_tuning': {}}),
            ('PERSON_A', {'style_tuning': {'topic': '闲聊'}}),
            ('PERSON_A', {'style_tuning': {'humor': 5}}),
            ('PERSON_A', {'style_tuning': {'emoji': '哈' * 121}}),
        ):
            with self.subTest(scope=scope, data=data), self.assertRaises(Error):
                self.store.configure(scope, data, self.store.revision('config:' + scope))
        self.store.configure('PERSON_A', {'style_tuning': {'humor': '哈' * 120}}, 0)
        with self.assertRaises(Error):
            self.runtime.context('PERSON_B', custom={'style_learning': False})
        self.store.configure('global', {'style_learning': False, 'style_learning_notice': False}, 0)
        status = self.command('user-status', {'identifier': 'PERSON_B'})['result']
        self.assertEqual(status['说话风格'], {'学习': '已关闭', '首次提示': '已关闭'})
        for key in ('style_learning', 'style_learning_notice', 'style_tuning'):
            self.assertNotIn(key, canonical(status))

    def test_only_distinct_own_lines_can_be_saved_and_learning_can_be_turned_off(self):
        chat = self.chat('PERSON_A', '校验', ['好呀'])
        for messages in (['短一点'], ['这句只能留在私聊'], ['好呀', '好呀']):
            with self.subTest(messages=messages), self.assertRaisesRegex(Error, '我：'):
                self.memory.style_update(chat, messages)
        self.assertEqual(self.samples(), [])
        with self.assertRaisesRegex(Error, 'private chat'):
            self.memory.style_update(self.memory.source('PERSON_A', 'chat', '我：好呀', sent=False)['source_id'],
                                     ['好呀'])
        self.store.configure('global', {'style_learning': False}, 0)
        before = self.store.revision('person:SELF')
        result = self.command('style-update', {'chat_source_id': chat, 'messages': ['好呀']}, code=1)
        self.assertEqual(result['error'], 'style_learning_disabled')
        self.assertEqual(self.store.revision('person:SELF'), before)
        self.assertEqual(self.samples(), [])

    def test_all_delivered_versions_and_split_suggestion_are_excluded(self):
        origin = self.chat('PERSON_A', '生成建议', [])
        suggestion = self.memory.suggestion_record('PERSON_A', ['等你忙完我们再聊'], ['V20'],
                                                   'daily', 1, '生成建议', origin)
        self.memory.suggestion_record('PERSON_A', ['又加班？请你奶茶'], ['V21'], 'daily', 1, '生成建议', origin)
        own = ['等你忙完我们再聊', '又加班？', '请你奶茶', '又加班啊？下次请你喝奶茶', '收到']
        chat = self.chat('PERSON_A', '跟进', own)
        result = self.command('style-update', {'chat_source_id': chat, 'messages': own})['result']
        self.assertEqual(result['suggestion_source_id'], suggestion['source_id'])
        self.assertEqual([item['kind'] for item in result['messages']], ['verbatim'] * 4 + ['self'])
        self.assertEqual(result['messages'][3]['suggestion_version'], 2)
        sample = self.samples()[0]
        stored = json.loads(sample['content'])
        self.assertEqual((sample['person_id'], sample['sent'], sample['event_group']), ('SELF', 1, '跟进'))
        self.assertEqual(stored['chat_source_id'], chat)
        self.assertEqual([item['text'] for item in stored['messages']], [own[4]])
        self.assertNotIn('这句只能留在私聊', sample['content'])
        self.assertNotIn(own[3], canonical(self.voice('PERSON_B')))

    def test_verbatim_only_turn_cannot_update_tuning_or_consume_the_notice(self):
        origin = self.chat('PERSON_A', '生成建议', [])
        self.memory.suggestion_record('PERSON_A', ['等你忙完再聊'], ['V20'], 'daily', 1, '生成建议', origin)
        chat = self.chat('PERSON_A', '跟进', ['等你忙完再聊'])
        receipt = self.memory.style_update(chat, ['等你忙完再聊'], ops=[{'content': '[风格:句长] 常用短句'}],
                                           tuning={'length': '短一点'})
        self.assertEqual(receipt['messages'][0]['kind'], 'verbatim')
        self.assertIsNone(receipt['sample_source_id'])
        self.assertFalse(receipt['show_notice'])
        self.assertFalse(self.voice()['notice_shown'])
        self.assertEqual(self.store.get_config('PERSON_A'), {})
        self.assertEqual(self.samples(), [])

    def test_independent_chats_and_message_threshold_and_notice(self):
        op = {'content': '[风格:句长] 喜用短句'}
        first, receipt = self.learn('PERSON_A', '第一轮', ['好啊', '明白', '可以'], ops=[op])
        self.assertTrue(receipt['show_notice'])
        self.assertFalse(self.memory.style_update(first, ['好啊'])['show_notice'])
        self.assertFalse(self.voice()['ready'])
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['confidence'], 'low')
        more = self.chat('PERSON_A', '第二轮', ['没事', '在呢'])
        self.memory.style_update(more, ['没事'], ops=[op])
        self.assertEqual(self.voice()['samples'], {'chats': 2, 'messages': 4})
        self.assertFalse(self.voice()['ready'])
        self.assertEqual(self.voice()['global'], {})
        self.memory.style_update(more, ['没事', '在呢'], ops=[op])
        self.assertEqual(self.voice()['samples'], {'chats': 2, 'messages': 5})
        self.assertTrue(self.voice()['ready'])
        self.assertEqual(self.voice()['global'], {'length': '喜用短句'})
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['status'], 'active')
        self.assertTrue(self.voice()['notice_shown'])
        self.assertFalse(self.memory.style_update(more, ['在呢'])['show_notice'])
        self.assertEqual(self.voice()['samples']['messages'], 5)

    def test_one_event_with_five_messages_stays_inactive_and_overlaps_are_deduplicated(self):
        own = ['一', '二', '三', '四', '五']
        self.learn('PERSON_A', '同一聊天', own, ops=[{'content': '[风格:标点] 常省略句号'}])
        self.learn('PERSON_A', '同一聊天', own[1:], ops=[{'content': '[风格:标点] 常省略句号'}])
        self.assertEqual(self.voice()['samples'], {'chats': 1, 'messages': 5})
        self.assertFalse(self.voice()['ready'])
        self.assertEqual(self.voice()['global'], {})

    def test_tuning_is_isolated_and_does_not_duplicate_global_style(self):
        op = {'content': '[风格:句长] 多数是短句'}
        self.learn('PERSON_A', '甲', ['甲一', '甲二', '甲三'], ops=[op],
                   tuning={'length': '多数是短句', 'emoji': '小林专属表情'})
        self.learn('PERSON_B', '乙', ['乙一', '乙二'], ops=[op], tuning={'humor': '阿哲专属语气'})
        self.assertEqual(self.store.get_config('PERSON_A')['style_tuning'], {'emoji': '小林专属表情'})
        self.assertNotIn('style_tuning', self.store.get_config('SELF'))
        self.assertEqual(self.voice('PERSON_B')['style_tuning'], {'humor': '阿哲专属语气'})
        for output in (canonical(self.runtime.context('PERSON_B')), self.memory.profile_card('PERSON_B'),
                       canonical(self.runtime.status('PERSON_B'))):
            self.assertNotIn('小林专属表情', output)
        self.assertIn('小林专属表情', self.memory.profile_card('PERSON_A'))
        self.assertEqual(self.runtime.context('PERSON_A')['profile']['claims'], [])
        self.assertEqual(self.runtime.context('PERSON_A')['user_profile']['claims'], [])

    def test_source_and_person_deletion_rebuild_style_and_invalidate_other_caches(self):
        op = {'content': '[风格:标点] 句尾少加标点'}
        a, first = self.learn('PERSON_A', '甲一', ['甲回一', '甲回二', '甲回三'], ops=[op],
                              tuning={'punctuation': '对甲用问号'})
        self.learn('PERSON_B', '乙一', ['乙回一', '乙回二'], ops=[op])
        self.assertTrue(self.voice('PERSON_B')['ready'])
        self.memory.delete_source(a)
        result = self.runtime.context('PERSON_B')
        self.assertFalse(result['cache_hit'])
        self.assertEqual(result['voice_style']['samples'], {'chats': 1, 'messages': 2})
        self.assertFalse(result['voice_style']['ready'])
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['confidence'], 'low')
        self.assertNotIn(first['sample_source_id'], [sample['id'] for sample in self.samples()])
        _, remaining_a = self.learn('PERSON_A', '甲二', ['甲补一'], ops=[op])
        self.learn('PERSON_B', '乙二', ['乙回三', '乙回四', '乙回五'], ops=[op])
        self.memory.delete_person('PERSON_A', self.store.revision('person:PERSON_A'))
        current = self.voice('PERSON_B')
        self.assertEqual(current['samples'], {'chats': 2, 'messages': 5})
        self.assertEqual(current['global'], {'punctuation': '句尾少加标点'})
        self.assertNotIn(remaining_a['sample_source_id'], [sample['id'] for sample in self.samples()])
        self.assertEqual(self.store.get_config('PERSON_A'), {})
        for sample in self.samples():
            self.memory.delete_source(sample['id'])
        self.assertEqual(self.memory.profile('SELF')['claims'], [])

    def test_reset_clears_all_tuning_preserving_profiles_switches_and_other_config(self):
        self.memory.profile_update('PERSON_A', {'kind': 'chat', 'content': '对方：我喜欢散步', 'event_group': '偏好'},
                                   [{'content': '[偏好] 喜欢散步', 'evidence_type': 'statement',
                                     'confidence': 'high', 'reason': 'preference'}], 1)
        self.learn('PERSON_A', '积累', ['好'], ops=[{'content': '[风格:表情] 少用表情'}],
                   tuning={'emoji': '有时加笑脸'})
        self.store.configure('global', {'style_learning': False, 'style_learning_notice': False}, 0)
        self.store.configure('PERSON_B', {'style_tuning': {'length': '短'}, 'max_chars': 50}, 0)
        for person in ('PERSON_A', 'PERSON_B'):
            self.voice(person)
        previous = self.memory.profile('PERSON_A')
        reply = self.command('style-reset', {})['result']
        self.assertEqual((reply['claims_removed'], reply['samples_removed']), (1, 1))
        self.assertEqual(self.memory.profile('PERSON_A'), previous)
        for person in ('PERSON_A', 'PERSON_B'):
            ctx = self.runtime.context(person)
            self.assertFalse(ctx['cache_hit'])
            self.assertEqual(ctx['voice_style']['style_tuning'], {})
            self.assertEqual(self.store.get_config(person)['style_tuning'], {})
        self.assertEqual(self.store.get_config('PERSON_B')['max_chars'], 50)
        self.assertFalse(self.voice()['style_learning'])
        self.assertFalse(self.voice()['style_learning_notice'])
        self.assertEqual(self.samples(), [])

    def suggest(self, chat, group, message, number=1):
        self.memory.suggestion_record('PERSON_A', [message], ['V20'], 'daily', number, group, chat)

    def test_A10_overlap_excluded_independent_short_reuse_learned(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '又加班？老板欠你一顿饭')
        self.suggest(origin, '一', '好呀')
        second = self.chat('PERSON_A', '二', ['又加班？老板欠你一顿饭'])
        self.suggest(second, '二', '周末去公园', 2)
        _, receipt = self.learn('PERSON_A', '新', ['又加班？老板欠你一顿饭', '好呀'])
        self.assertEqual([m['kind'] for m in receipt['messages']], ['verbatim', 'self'])
        self.assertEqual(receipt['samples']['messages'], 1)

    def test_overlap_contributes_no_new_event(self):
        own = ['甲', '乙', '丙']
        self.learn('PERSON_A', '一', own)
        chat = self.save('PERSON_A', '二', [{'speaker': '对方', 'text': '这句只能留在私聊'},
                                         *({'speaker': '我', 'text': msg} for msg in own),
                                         {'speaker': '对方', 'text': '再说一句'}])
        result = self.memory.style_update(chat, own)
        self.assertEqual(result['samples'], {'chats': 1, 'messages': 3})
        self.assertFalse(result['ready'])
        self.assertEqual(len(self.samples()), 1)

    def test_A25_same_text_with_distinct_stable_ids_counts_once(self):
        for n in (1, 2):
            own = ['好', '行' + '！' * n, '好']
            chat = self.save('PERSON_A', str(n), [
                {'speaker': '我', 'text': own[0], 'id': '固定'},
                {'speaker': '我', 'text': own[1]},
                {'speaker': '我', 'text': own[2], 'id': str(n)}])
            result = self.memory.style_update(chat, own)
        self.assertEqual(len({m['instance'] for row in self.samples()
                              for m in json.loads(row['content'])['messages'] if m['text'] == '好'}), 3)
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 2})

    def test_partial_split_and_repair_of_stale_evidence(self):
        op = {'content': '[风格:句长] 短句'}
        origin, _ = self.learn('PERSON_A', '一', ['甲', '乙', '丙'], ops=[op])
        self.suggest(origin, '一', '又加班？老板欠你一顿饭')
        parts = ['又加班？', '老板欠你一顿饭']
        chat = self.chat('PERSON_A', '二', ['甲', '乙', '丙'] + parts + ['丁'])
        for part in parts:
            result = self.memory.style_update(chat, [part])
            self.assertEqual(result['messages'][0]['kind'], 'verbatim')
            self.assertIsNone(result['sample_source_id'])
        result = self.memory.style_update(chat, ['丁'], ops=[op])
        sample_id = result['sample_source_id']
        # Simulate a partial sample saved by the previous classifier.
        with self.store.write('person:SELF') as db:
            samples = self.memory._style_samples(db)
            sample = samples[sample_id]
            sample['messages'].append(dict(line=4, text=parts[0], kind='self'))
            db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(sample), sample_id))
            self.memory._refresh_style_claims(db, samples)
        self.assertFalse(self.voice()['ready'])
        result = self.memory.style_update(chat, parts)
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 4})
        self.assertFalse(result['ready'])
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['status'], 'pending')
        self.assertEqual(self.voice()['global'], {})
        self.assertFalse(any(m.get('instance') and m['text'] == parts[0] for row in self.samples()
                             for m in json.loads(row['content'])['messages']))

    def test_retry_removes_entire_invalid_sample_and_orphaned_claim(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '明天见，晚安')
        chat = self.chat('PERSON_A', '二', ['明天见', '晚安'])
        from sr.voice import scoped_mac
        key = self.memory._origins(self.store.db, 'PERSON_A').get(
            scoped_mac(self.store.db, 'PERSON_A')('chat/' + chat))['items'][2]['key']
        # Seed the same pre-proof stale row as A30. The real retry must
        # rediscover the split delivery and remove its orphaned claim.
        with self.store.write('person:PERSON_A') as db:
            row = db.execute("SELECT id,content FROM sources WHERE kind='style-origin' AND digest=?",
                             (scoped_mac(db, 'PERSON_A')('chat/' + chat),)).fetchone()
            screen = json.loads(row['content'])
            screen['items'][2]['state'] = 'self'
            screen['items'][2].pop('exclusion', None)
            db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(screen), row['id']))
        with patch.object(self.memory, '_classify_screen', return_value=(
                {2: (dict(line=3, kind='self', state='self'), dict(line=2, kind='self', text='晚安', instance=key, day='2026-12-04'))}, False)):
            stale = self.memory.style_update(chat, ['晚安'], ops=[{'content': '[风格:句长] 短句'}])
        self.assertIsNotNone(stale['sample_source_id'])
        self.assertEqual(len(self.memory.profile('SELF')['claims']), 1)
        result = self.memory.style_update(chat, ['明天见', '晚安'])
        self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
        self.assertEqual(self.samples(), [])
        self.assertEqual(self.memory.profile('SELF')['claims'], [])

    def test_A32_new_suggestion_preserves_prior_self_and_preserves_unrelated_edit(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '明天一起去散步')
        words = ['明天去散步吧', '收到']
        second, _ = self.learn('PERSON_A', '二', words)
        self.suggest(second, '二', '收到', 2)
        _, result = self.learn('PERSON_A', '新', words + ['另外一句'])
        self.assertEqual([m['kind'] for m in result['messages'][:2]], ['verbatim', 'self'])
        self.assertTrue(result['messages'][1]['duplicate'])
        self.assertIn('收到', canonical(self.samples()))
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 2})

    def fingerprints(self, person='PERSON_A'):
        return self.store.query("SELECT * FROM sources WHERE person_id=? AND kind='style-fingerprint'", (person,))

    def test_split_delivery_across_two_saved_screenshots(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '又加班？老板欠你一顿饭')
        parts = ['又加班？', '老板欠你一顿饭']
        for end in (1, 2):
            chat = self.save('PERSON_A', '二', [
                dict(speaker='我', text=word, id=str(i)) for i, word in enumerate(parts[:end])])
            result = self.memory.style_update(chat, parts[:end])
            self.assertEqual([m['kind'] for m in result['messages']], ['verbatim'] * end)
            self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
            self.assertEqual(self.samples(), [])

    def test_deleted_suggestion_retains_only_hashes_across_reset_and_retry(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '收到')
        self.suggest(origin, '一', '说好的今晚一起散步，晚点见')
        suggestion = self.memory.last_suggestion('PERSON_A')['source_id']
        words = ['收到', '好的', '今晚一起散步', '晚点见', '收到！！']
        chat, before = self.learn('PERSON_A', '二', words)
        self.assertEqual(self.states(before), ['pending'] + ['ai-inferred'] * 3 + ['pending'])
        self.memory.delete_source(suggestion)
        self.memory.style_reset()
        self.assertIsNone(self.memory.last_suggestion('PERSON_A'))
        self.assertEqual(len(self.fingerprints()), 2)
        for row in self.fingerprints():
            self.assertEqual(row['sent'], 0)
            record = json.loads(row['content'])
            for value in [row['digest'], record['whole'], record['anchor'], *record['parts'], *record['runs']]:
                self.assertRegex(value, r'^[0-9a-f]{64}$')
        after = self.memory.style_update(chat, words)
        self.assertEqual(self.states(after), self.states(before))
        self.assertEqual(after['samples'], {'chats': 0, 'messages': 0})

    def test_pre_fingerprint_delivery_backfilled_on_bound_chat_deletion(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', 'Ｆｉｎｅ, tomorrow morning!')
        with self.store.write('person:PERSON_A') as db:
            db.execute("DELETE FROM sources WHERE kind='style-fingerprint'")
        self.memory.delete_source(origin)
        self.assertEqual(len(self.fingerprints()), 1)
        _, result = self.learn('PERSON_A', '二', ['fine!', 'tomorrow MORNING', 'unrelated'])
        self.assertEqual([m['kind'] for m in result['messages']], ['verbatim', 'verbatim', 'pending'])

    def test_earlier_sample_survives_invalid_request_and_legacy_update(self):
        origin, _ = self.learn('PERSON_A', '一', ['收到'])
        self.suggest(origin, '一', '收到')
        with self.assertRaises(Error):
            self.memory.style_update(origin, ['不存在'])
        self.assertEqual(len(self.samples()), 1)
        legacy = self.memory.source('PERSON_A', 'chat', '我：其他话')['source_id']
        result = self.memory.style_update(legacy, ['其他话'])
        self.assertEqual(result['status'], 'legacy_transcript_not_sampled')
        self.assertEqual(result['samples'], {'chats': 1, 'messages': 1})
        self.assertEqual(len(self.samples()), 1)

    def test_A21_A22_person_scoped_substring_exclusion_and_recreation(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '好的那就明天见')
        # The leading fragment can be part of an incomplete delivery.
        _, a = self.learn('PERSON_A', '二', ['好的'])
        _, b = self.learn('PERSON_B', '乙', ['好的'])
        self.assertEqual(a['messages'][0]['kind'], 'verbatim')
        self.assertEqual(b['messages'][0]['kind'], 'self')
        self.assertEqual(self.fingerprints('PERSON_B'), [])
        self.memory.delete_person('PERSON_A', self.store.revision('person:PERSON_A'))
        self.assertEqual(self.fingerprints(), [])
        self.memory.person('PERSON_A', allow_recreate=True)
        _, new = self.learn('PERSON_A', '三', ['好的'])
        self.assertEqual(new['samples'], {'chats': 2, 'messages': 2})

    def test_mixed_id_overlap_in_both_orders(self):
        for person, ids_first in [('PERSON_A', False), ('PERSON_B', True)]:
            self.memory.style_reset()
            for n, with_ids in enumerate((ids_first, not ids_first)):
                words = ['甲', '乙', '丙']
                bubbles = [dict(speaker='我', text=w, **({'id': str(i)} if with_ids else {}))
                           for i, w in enumerate(words)]
                if n:
                    bubbles.append(dict(speaker='对方', text='补一句'))
                chat = self.save(person, '事件' + str(n), bubbles)
                result = self.memory.style_update(chat, words)
            samples = [r for r in self.samples() if json.loads(r['content'])['person_id'] == person]
            self.assertEqual(len(samples), 1)
            self.assertEqual(len(json.loads(samples[0]['content'])['messages']), 3)
            self.assertEqual(result['samples'], {'chats': 1, 'messages': 3})
            self.assertFalse(result['ready'])

    def test_unrelated_update_preserves_prior_evidence_and_cached_style(self):
        op = {'content': '[风格:句长] 短句'}
        self.learn('PERSON_A', '甲', ['甲', '乙', '丙'], ops=[op])
        origin, _ = self.learn('PERSON_A', '乙', ['丁', '戊'], ops=[op])
        self.suggest(origin, '乙', '甲和丁')
        self.assertTrue(self.voice('PERSON_B')['ready'])
        chat = self.chat('PERSON_A', '丙', ['甲和丁'])
        result = self.memory.style_update(chat, ['甲和丁'])
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 5})
        self.assertTrue(result['ready'])
        ctx = self.runtime.context('PERSON_B')
        self.assertTrue(ctx['voice_style']['ready'])
        self.assertEqual(ctx['voice_style']['global'], {'length': '短句'})
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['status'], 'active')

    def test_multiline_forward_and_legacy_are_not_own_messages(self):
        bubbles = [{'speaker': '对方', 'text': '转发\n我：冒名'},
                   {'speaker': '我', 'text': '收到\n对方：引用'}]
        chat = self.save('PERSON_A', '一', bubbles)
        saved = self.command('source-get', {'identifier': 'PERSON_A', 'source_id': chat})['result']
        self.assertEqual(saved['bubbles'], bubbles)
        self.assertEqual(saved['content'], '对方：转发\n我：冒名\n我：收到\n对方：引用')
        with self.assertRaises(Error):
            self.memory.style_update(chat, ['冒名'])
        legacy = self.memory.source('PERSON_A', 'chat', saved['content'])['source_id']
        result = self.memory.style_update(legacy, ['冒名'])
        self.assertEqual(result['status'], 'legacy_transcript_not_sampled')
        self.assertEqual(self.samples(), [])
        self.assertEqual(self.memory.style_update(chat, [bubbles[1]['text']])['samples']['messages'], 1)

    def test_off_chat_and_overlap_never_learn_or_consume_notice(self):
        self.store.configure('global', {'style_learning': False}, 0)
        words = ['甲', '乙', '丙']
        own = [dict(speaker='我', text=w) for w in words]
        first = self.save('PERSON_A', '甲', own)
        self.assertEqual(self.memory.style_update(first, words)['status'], 'learning_was_off_not_sampled')
        self.store.configure('global', {'style_learning': True}, 1)
        next_chat = self.save('PERSON_A', '乙', own + [dict(speaker='对方', text='嗯')])
        for chat in (next_chat, first):
            result = self.command('style-update', dict(chat_source_id=chat, messages=words))['result']
            self.assertFalse(result['show_notice'])
            self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
        self.assertEqual(result['status'], 'learning_was_off_not_sampled')
        self.assertFalse(self.voice()['notice_shown'])
        self.assertEqual(self.samples(), [])
        _, other = self.learn('PERSON_B', '新', words)
        self.assertTrue(other['show_notice'])
        self.assertEqual(other['samples']['messages'], 3)

    def check_off_text_overlap(self, entry, content, words):
        self.store.configure('global', {'style_learning': False}, 0)
        source = dict(kind='chat', content=content, event_group='旧')
        if entry == 'profile-update':
            request = dict(identifier='PERSON_A', source=source, ops=[],
                           expected=self.store.revision('person:PERSON_A'))
        else:
            request = dict(identifier='PERSON_A', **source)
        saved = self.command(entry, request)['result']['source_id']
        self.assertEqual(self.samples(), [])
        self.store.configure('global', {'style_learning': True}, 1)
        self.assertEqual(self.memory.style_update(saved, words)['status'], 'learning_was_off_not_sampled')
        _, result = self.learn('PERSON_A', '新', words)
        self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
        self.assertFalse(result['show_notice'])
        self.assertFalse(self.voice()['notice_shown'])
        self.assertEqual(self.samples(), [])

    def test_off_text_profile_overlap(self):
        self.check_off_text_overlap('profile-update', '我：甲\n我：乙\n我：丙', ['甲', '乙', '丙'])

    def test_off_text_source_overlap(self):
        self.check_off_text_overlap('source-add', '我：甲\n我：乙\n我：丙', ['甲', '乙', '丙'])

    def test_off_text_unknown_and_mixed_prefixes(self):
        self.check_off_text_overlap('source-add', '无前缀消息\r\n  \n我: 今天下雨\n对方：记得带伞\n对方: 周末见\n备注:未确认',
                                    ['无前缀消息', '今天下雨', '记得带伞', '周末见', '备注:未确认'])

    def test_off_text_profile_multiline(self):
        self.check_off_text_overlap('profile-update', '我：明天见\n记得带伞\n对方：好', ['明天见\n记得带伞'])

    def test_off_text_source_multiline(self):
        self.check_off_text_overlap('source-add', '我：明天见\n记得带伞\n对方：好', ['明天见\n记得带伞'])

    def test_off_text_middle_line_only(self):
        self.check_off_text_overlap('profile-update', '我：明天见\n记得带伞\n别迟到', ['记得带伞'])

    def test_off_text_initial_and_final_blocks(self):
        self.check_off_text_overlap('source-add', '第一行\r\n第二行\r\n对方: 好\n我: 甲\n\n乙',
                                    ['第一行\n第二行', '甲\n\n乙'])

    def test_off_text_only_lines_and_eligible_whole_blocks(self):
        self.store.configure('global', {'style_learning': False}, 0)
        self.memory.source('PERSON_A', 'chat', '甲\n乙\n对方：丙\n丁\n我: 戊\n己\n庚\n我：辛\n壬')
        rows = self.store.query("SELECT content FROM sources WHERE kind='style-off-fingerprint'")
        self.assertEqual(len(rows), 1)
        # Nine individual lines plus the initial block and two user blocks.
        self.assertEqual(len(json.loads(rows[0]['content'])), 12)

    def test_off_fingerprints_owned_by_individual_sources_and_person(self):
        self.store.configure('global', {'style_learning': False}, 0)
        a = self.chat('PERSON_A', '一', ['晚安呀', '独有'])
        b = self.chat('PERSON_A', '二', ['晚安呀'])
        self.chat('PERSON_B', '三', ['晚安呀'])
        self.store.configure('global', {'style_learning': True}, 1)
        self.memory.style_reset()
        self.memory.delete_source(a)
        chat, result = self.learn('PERSON_A', '四', ['晚安', '独有'])
        self.assertEqual(result['samples']['messages'], 0)
        self.assertEqual(result['messages'][0]['kind'], 'learning_was_off')
        self.memory.delete_source(b)
        self.assertEqual(self.memory.style_update(chat, ['晚安'])['samples']['messages'], 0)
        self.memory.delete_person('PERSON_B', self.store.revision('person:PERSON_B'))
        self.assertEqual(len(self.store.query("SELECT id FROM sources WHERE kind='style-off-fingerprint'")), 2)
        self.memory.delete_person('PERSON_A', self.store.revision('person:PERSON_A'))
        self.assertFalse(self.store.query("SELECT id FROM sources WHERE kind='style-off-fingerprint'"))

    def test_off_overlap_does_not_revoke_previously_authorized_samples(self):
        self.learn('PERSON_A', '一', ['原有'])
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '二', ['原有', '停学'])
        self.store.configure('global', {'style_learning': True}, 1)
        _, result = self.learn('PERSON_A', '三', ['原有', '停学', '新话'])
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 2})
        self.assertNotIn('停学', canonical(self.samples()))
        self.assertIn('原有', canonical(self.samples()))

    def test_earlier_reference_survives_and_invalid_reference_rolls_back(self):
        op = {'content': '[风格:句长] 句子较短'}
        _, old = self.learn('PERSON_A', '一', ['收到'], ops=[op])
        sid = old['sample_source_id']
        origin, _ = self.learn('PERSON_A', '二', ['甲', '乙', '丙', '丁'], ops=[op])
        self.suggest(origin, '二', '收到', 2)
        chat = self.chat('PERSON_A', '三', ['来了'])
        before = self.samples()
        self.assertTrue(self.voice()['ready'])
        with self.assertRaisesRegex(Error, 'saved SELF'):
            self.memory.style_update(chat, ['来了'], ops=[dict(op, source_refs=[sid, 'invalid'])])
        self.assertEqual(self.samples(), before)
        result = self.memory.style_update(chat, ['来了'], ops=[dict(op, source_refs=[sid])])
        self.assertEqual(result['removed_source_refs'], [])
        self.assertIn(sid, canonical(self.samples()))
        self.assertEqual(self.states(result), ['pending'])
        self.memory.delete_source(sid)
        self.assertNotIn(sid, canonical(self.samples()))
        self.assertEqual(self.voice()['samples'], {'chats': 1, 'messages': 4})
        self.assertEqual(self.voice()['global'], {})
        with self.assertRaisesRegex(Error, 'saved SELF'):
            self.memory.style_update(chat, ['来了'], ops=[dict(op, source_refs=[sid])])

    def test_hmac_scope_ordered_runs_and_hidden_interfaces(self):
        word = '收到，明天一起走'
        for person in ('PERSON_A', 'PERSON_B'):
            origin = self.chat(person, '一', [])
            self.memory.suggestion_record(person, [word], [], 'daily', 1, '一', origin)
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '二', ['关闭时发的'])
        key = voice_key(self.store.db)
        self.assertEqual(len(key), 32)
        self.assertNotEqual(self.fingerprints()[0]['digest'], self.fingerprints('PERSON_B')[0]['digest'])
        normalized = '收到,明天一起走'
        prefix = canonical(['voice', 'PERSON_A']).encode() + b'\x00'
        def mac(w):
            return hmac.new(key, prefix + w.encode(), hashlib.sha256).hexdigest()
        row = self.fingerprints()[0]
        self.assertEqual(row['digest'], mac(row['content']))
        pieces = {normalized[i:i+n] for n in (1, 2, 3) for i in range(len(normalized)-n+1)}
        pieces.update(['收到', '明天一起走'])
        record = json.loads(row['content'])
        self.assertEqual(record['parts'], [mac('收到'), mac('明天一起走')])
        self.assertEqual(record['runs'], [mac('收到'), mac('收到明天一起走'), mac('明天一起走')])
        self.assertEqual(record['whole'], mac('收到明天一起走'))
        records = self.store.query('SELECT * FROM sources')
        for w in pieces | {word, normalized, '关闭时发的'}:
            self.assertNotIn(sha(w), canonical(records))
        listing = self.command('memory-list', dict(identifier='PERSON_A'))['result']
        for r in records:
            if 'fingerprint' in r['kind'] or r['kind'] == 'style-origin':
                self.assertNotIn(r['id'], canonical(listing))
                self.assertNotIn(r['digest'], canonical(listing))
                self.command('source-get', dict(identifier=r['person_id'], source_id=r['id']), code=1)
        for command, args in [('config-get', dict(scope=VOICE_KEY_SLOT.decode())),
                              ('user-status', dict(identifier='PERSON_A')),
                              ('profile-get', dict(identifier='PERSON_A')),
                              ('context', dict(identifier='PERSON_A'))]:
            self.assertNotIn(key.hex(), canonical(self.command(command, args)))
        with closing(Store(self.store.root.parent / 'new', create=True)) as fresh:
            Memory(fresh).person('PERSON_A')
            Memory(fresh).source('PERSON_A', 'chat', '收到')
            self.assertNotEqual(voice_key(fresh.db), key)

    def test_both_snapshot_paths_restore_key_and_exclusions(self):
        root = self.store.root.parent
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '收到，今晚一起散步')
        self.memory.delete_source(self.memory.last_suggestion('PERSON_A')['source_id'])
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '二', ['关了再聊'])
        self.store.configure('global', {'style_learning': True}, 1)
        words = ['收到', '今晚一起', '关了再聊']
        chat = self.chat('PERSON_A', '三', words)
        key = voice_key(self.store.db)
        export = self.command('export', dict(destination=str(root / 'copy.db')))
        backup = self.command('storage-backup', dict(destination=str(root / 'bundle')))
        manifest = root / 'bundle' / 'recovery.json'
        self.assertNotIn(key.hex(), canonical([export, backup, manifest.read_text(encoding='utf-8')]))
        restore(root / 'copy.db', root / 'restored')
        recover_bundle(manifest, root / 'recovered', confirmed=True)
        for name in ('restored', 'recovered'):
            with closing(Store(root / name)) as restored:
                self.assertEqual(voice_key(restored.db), key)
                result = Memory(restored).style_update(chat, words)
                self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
                self.assertFalse(result['show_notice'])

    def test_missing_key_fails_closed_without_replacement(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '收到')
        chat = self.chat('PERSON_A', '二', ['收到'])
        self.store.db.execute('DELETE FROM config WHERE scope=?', (VOICE_KEY_SLOT,))
        with self.assertRaisesRegex(Error, 'missing voice fingerprint key'):
            self.memory.style_update(chat, ['收到'])
        with self.assertRaisesRegex(Error, 'missing voice fingerprint key'):
            self.memory.suggestion_record('PERSON_A', ['明天见'], [], 'daily', 2, '二', chat)
        self.assertIsNone(self.store.db.execute('SELECT data FROM config WHERE scope=?', (VOICE_KEY_SLOT,)).fetchone())
        self.assertEqual(self.samples(), [])

    def test_voice_whitelist_and_traditional_target(self):
        card = self.memory.profile_card('PERSON_A')
        card = card.replace(VOICE_END, '- 句长: 简短\n- 无关: 丢弃\n[未知段]\n- 表情: 丢弃\n'
                            '[對當前對象微調：PERSON_B]\n- 幽默: 专属\n随意文本\n' + VOICE_END)
        for person in ('PERSON_A', 'PERSON_B'):
            checked = self.command('card-check', {'identifier': 'PERSON_A',
                                   'content': card.replace('PERSON_B', person)}, storage=False)['result']
            self.assertIn('简短', checked['voice'])
            self.assertNotIn('丢弃', checked['voice'])
            self.assertNotIn('随意文本', checked['voice'])
            self.assertEqual('专属' in checked['voice'], person == 'PERSON_A')
            self.assertEqual(checked['voice_tuning_discarded'], person == 'PERSON_B')

    def test_voice_card_length_and_card_check_choose_the_larger_sample(self):
        ops = [{'content': f'[风格:{name}] ' + '短' * 120} for name in STYLE_FIELDS.values()]
        self.learn('PERSON_A', '方一', ['来了', '好了', '等等'], ops=ops)
        self.learn('PERSON_A', '方二', ['收到', '到了'], ops=ops,
                   tuning={key: '微' * 120 for key in STYLE_FIELDS})
        card = self.command('profile-card', {'identifier': 'PERSON_A'})
        profile, voice = card.strip().split('\n\n' + VOICE_HEADER, 1)
        voice = VOICE_HEADER + voice
        self.assertTrue(profile.endswith('[/SOCIAL-REPLY PROFILE]'))
        self.assertTrue(voice.endswith(VOICE_END))
        self.assertLessEqual(len(voice), 200)
        self.assertIn('学习开启 | 提示: 已显示 | 样本: 2 次聊天 / 5 条 | 生效: 是', voice)
        regular, tuning = voice.split('[对当前对象微调: PERSON_A]\n')
        self.assertEqual(regular.count('\n- '), 5)
        self.assertEqual(tuning.count('- '), 3)
        wrong = voice.replace('微调: PERSON_A', '微调: PERSON_B')
        smaller = voice.replace('2 次聊天 / 5 条', '1 次聊天 / 4 条')
        content = '\n\n'.join([profile, wrong, smaller])
        checked = self.command('card-check', {'identifier': 'PERSON_A', 'content': content}, storage=False)['result']
        self.assertTrue(checked['voice_tuning_discarded'])
        self.assertIn('2 次聊天 / 5 条', checked['voice'])
        self.assertNotIn('微调', checked['voice'])
        self.assertNotIn('微微', checked['voice'])
        large_style = dict(self.voice(), samples={'chats': 987654321, 'messages': 987654321})
        self.assertLessEqual(len(render_voice('A' * 32, large_style)), 200)


    def test_A29_b_modified_tail_after_another_delivery(self):
        self.delivery('明天一起去看电影')
        first, r = self.learn('PERSON_A', '二', ['明天一起'])
        self.assert_excluded(r)
        self.suggest(first, '二', '中午吃饭吗', 2)
        later, r = self.learn('PERSON_A', '三', ['明天一起', '去看电影呀'])
        self.assertEqual(self.states(r), ['ai-inferred', 'ai-inferred'])
        self.assert_excluded(r)
        self.assert_excluded(self.memory.style_update(later, ['去看电影呀']))

    def test_A29_c_off_completion_survives_reopening(self):
        self.delivery('明天一起去看电影')
        first, r = self.learn('PERSON_A', '二', ['明天一起'])
        self.assert_excluded(r)
        self.suggest(first, '二', '中午吃饭吗', 2)
        self.store.configure('global', {'style_learning': False}, 0)
        off = self.chat('PERSON_A', '三', ['明天一起', '去看电影'])
        self.store.configure('global', {'style_learning': True}, 1)
        self.assert_excluded(self.memory.style_update(off, ['去看电影']))
        _, r = self.learn('PERSON_A', '四', ['明天一起', '去看电影', '去看电影呀'])
        self.assertEqual(self.states(r), ['ai-inferred', 'off', 'ai-inferred'])
        self.assert_excluded(r)

    def test_L4_deleted_pending_and_delivery_keep_only_candidate(self):
        sid = self.delivery('明天一起去看电影')
        left = dict(speaker='我', id='left', text='明天一起')
        right = dict(speaker='我', id='right', text='去看电影')
        anchor = dict(speaker='对方', text='这句只能留在私聊')
        first = self.save('PERSON_A', '二', [anchor, left])
        self.assert_excluded(self.memory.style_update(first, [left['text']]))
        self.suggest(first, '二', '独立新建议', 2)
        self.memory.delete_source(first)
        self.memory.delete_source(sid)
        self.assertNotIn('明天一起', canonical(self.store.query("SELECT content FROM sources")))
        later = self.save('PERSON_A', '三', [left, right])
        r = self.memory.style_update(later, [left['text'], right['text']])
        self.assert_excluded(r)
        self.assertEqual(self.states(r), ['ai-inferred', 'ai-inferred'])

    def test_A09_b_A19_a_inseparable_single_character_rewrite(self):
        self.delivery('好', '明天一起去看电影')
        for index, raw in enumerate(['好明天一起去看戏', '明天一起去看戏好']):
            chat, r = self.learn('PERSON_A', str(index), [raw])
            self.assertEqual(self.states(r), ['ai-inferred'])
            self.assert_excluded(r)
            self.assert_excluded(self.memory.style_update(chat, [raw]))

    def test_S10_a_embedded_off_line_S10_b_explicit_cannot_release(self):
        self.store.configure('global', {'style_learning': False}, 0)
        closed = self.chat('PERSON_A', '关', ['地铁站等你'])
        self.store.configure('global', {'style_learning': True}, 1)
        self.memory.delete_source(closed)
        sid = self.delivery('我去买票')
        text = '我去买票就在地铁站等你呀'
        chat, r = self.learn('PERSON_A', '开', [text])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.assert_excluded(r)
        self.memory.feedback_record('PERSON_A', chat, sid, result='unused', authored=True, sent_reply=text, cards=[])
        self.assert_excluded(self.memory.style_update(chat, [text]))

    def test_S17_a_earlier_delta_preserved_later_copies_excluded(self):
        self.delivery('我去买票')
        words = ['我去买票地铁站等你', '地铁站等你']
        first = self.save('PERSON_A', '二', [dict(speaker='对方', text='这句只能留在私聊'),
                                             dict(speaker='我', text=words[0]),
                                             dict(speaker='我', text=words[1], id='a')])
        r = self.memory.style_update(first, words, ops=[{'content': '[风格:句长] 短句'}])
        saved = self.samples()
        self.assertEqual(self.states(r), ['ai-inferred', 'self'])
        self.store.configure('global', {'style_learning': False}, 0)
        b = self.save('PERSON_A', '关', [dict(speaker='我', text='地铁站等你', id='b')])
        self.store.configure('global', {'style_learning': True}, 1)
        c = self.save('PERSON_A', '开', [dict(speaker='我', text='地铁站等你', id='c')])
        self.assertEqual(self.states(self.memory.style_update(c, ['地铁站等你'])), ['off'])
        self.assertFalse(self.memory.style_update(b, ['地铁站等你'])['show_notice'])
        self.assertEqual(self.states(self.memory.style_update(first, words)), ['ai-inferred', 'self'])
        self.assertEqual(saved, self.samples())
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['source_refs'], [saved[0]['id']])
        self.assertEqual([m['text'] for m in json.loads(saved[0]['content'])['messages']], ['地铁站等你'])
        self.assertFalse(self.voice()['global'])

    def test_M5_correct_first_of_three_unused(self):
        prior = self.chat('PERSON_A', '0', [])
        chats = []
        for i, word in enumerate(['甲', '乙', '丙']):
            self.suggest(prior, str(i), '一起走吧', i+1)
            sid = self.memory.last_suggestion('PERSON_A')['source_id']
            prior = self.chat('PERSON_A', str(i+1), list('甲乙丙'[:i+1]))
            self.memory.feedback_record('PERSON_A', prior, sid, sent_reply=word)
            chats.append((prior, sid))
        receipt = self.memory.feedback_record('PERSON_A', *chats[0], sent_reply='甲', result='edited',
                                              category='平淡回应', reaction='对方说可以')
        claims = [c for c in self.memory.profile('PERSON_A')['claims'] if '连续两次' in c['content']]
        self.assertEqual(len(claims), 1)
        self.assertCountEqual(claims[0]['source_refs'], [c[0] for c in chats[1:]])
        self.assertNotIn('撤回 [待核实]', canonical(receipt))

    def test_M8_count_withdraw_reconfirm(self):
        sid = self.delivery('明天一起去看电影')
        anchor = dict(speaker='对方', text='这句只能留在私聊')
        left = dict(speaker='我', id='left', text='明天一起去看电')
        text = '影呀' + '甲乙丙丁' * 6
        right = dict(speaker='我', id='right', text=text)
        original = self.save('PERSON_A', '二', [anchor, right])
        one = dict(chats=1, messages=1)
        r = self.memory.style_update(original, [text])
        self.assertEqual(self.states(r), ['self'])
        self.assertEqual(r['samples'], one)
        self.save('PERSON_A', '二', [anchor, left])
        wide = self.save('PERSON_A', '二', [anchor, left, right])
        r = self.memory.style_update(wide, [text])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.assert_excluded(r)
        for _ in range(2):
            self.memory.feedback_record('PERSON_A', original, sid, result='unused', authored=True, cards=[],
                                        sent_reply=text, sent_lines=[2])
            self.assertEqual(self.voice()['samples'], one)
            self.assertEqual(self.memory.style_update(original, [text])['samples'], one)
            self.assertEqual(self.memory.style_update(wide, [text])['samples'], one)
            self.assertEqual(len(self.samples()), 1)

    def test_L3_punctuation_replaced_by_confirmed_original(self):
        sid = self.delivery('好')
        chat, r = self.learn('PERSON_A', '二', ['好！'])
        self.assertEqual(r['samples'], dict(chats=0, messages=0))
        self.assertFalse(self.samples())
        self.memory.feedback_record('PERSON_A', chat, sid, result='unused', authored=True, cards=[], sent_reply='好！')
        self.assertEqual(self.voice()['samples'], dict(chats=1, messages=1))
        self.assertEqual([(m['kind'], m['text']) for row in self.samples()
                          for m in json.loads(row['content'])['messages']], [('self', '好！')])

    def test_M9_same_body_two_events_survive_deletion(self):
        from itertools import permutations
        op = {'content': '[风格:句长] 短句'}
        data = [('A', list('甲乙丙丁')), ('A', ['收到']), ('B', ['收到'])]
        sources = [self.save('PERSON_A', group, [dict(speaker='我', text=w, id=f'{i}-{j}')
                                                for j, w in enumerate(words)])
                   for i, (group, words) in enumerate(data)]
        def check(indices):
            expected = {sources[i]: data[i] for i in indices}
            rows = self.samples()
            self.assertEqual(len(rows), len(expected))
            actual = {}
            keys = set()
            for row in rows:
                sample = json.loads(row['content'])
                actual[sample['chat_source_id']] = (row['event_group'], [m['text'] for m in sample['messages']])
                keys.update(m['instance'] for m in sample['messages'])
            self.assertEqual(actual, expected)
            self.assertEqual(len(keys), sum(len(x[1]) for x in expected.values()))
            self.assertEqual(self.voice()['samples'], dict(chats=2, messages=5))
            claim, = self.memory.profile('SELF')['claims']
            self.assertEqual(claim['status'], 'active')
            self.assertCountEqual(claim['source_refs'], [row['id'] for row in rows])
        for order in permutations(range(3)):
            self.memory.style_reset()
            for index in order:
                self.memory.style_update(sources[index], data[index][1], ops=[op])
            check(range(3))
        self.memory.delete_source(sources[1])
        check([0, 2])
        self.memory.style_update(sources[2], ['收到'], ops=[op])
        check([0, 2])
        self.memory.style_reset()
        for index in (2, 0):
            self.memory.style_update(sources[index], data[index][1], ops=[op])
        check([0, 2])


    def test_A29_c_off_modified_tail_stays_excluded_after_explicit_edit(self):
        self.delivery('明天一起去看电影')
        left, right = '明天一起', '去看电影呀'
        first, _ = self.learn('PERSON_A', '二', [left])
        self.suggest(first, '二', '今晚去书店', 2)
        sid = self.memory.last_suggestion('PERSON_A')['source_id']
        self.store.configure('global', {'style_learning': False}, 0)
        off = self.chat('PERSON_A', '三', [left, right])
        self.store.configure('global', {'style_learning': True}, 1)
        self.memory.feedback_record('PERSON_A', off, sid, result='edited', cards=[], sent_reply=right)
        self.assert_excluded(self.memory.style_update(off, [right]))
        _, result = self.learn('PERSON_A', '四', [left, right, '去看电影呀再说'])
        self.assertEqual(self.states(result), ['ai-inferred', 'off', 'ai-inferred'])
        self.assert_excluded(result)

    def test_S10_b_off_spans_ai_and_proposed_delta(self):
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '关', ['车站等你'])
        self.store.configure('global', {'style_learning': True}, 1)
        sid = self.delivery('我在车站')
        raw = '我在车站等你呀'
        chat, r = self.learn('PERSON_A', '开', [raw])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.assert_excluded(r)
        self.memory.feedback_record('PERSON_A', chat, sid, sent_reply=raw, result='edited', cards=[])
        self.assert_excluded(self.memory.style_update(chat, [raw]))

    def test_S17_a_only_original_delta_survives_two_off_periods(self):
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '关1', ['我在地铁站等你'])
        self.store.configure('global', {'style_learning': True}, 1)
        self.delivery('我去买票')
        raw = '我在地铁站等你我去买票到时联系'
        first, r = self.learn('PERSON_A', '二', [raw])
        self.assertEqual(self.states(r), ['ai-inferred'])
        self.store.configure('global', {'style_learning': False}, 2)
        self.chat('PERSON_A', '关2', ['到时联系'])
        self.store.configure('global', {'style_learning': True}, 3)
        r = self.memory.style_update(first, [raw])
        self.assert_excluded(r)

    def test_M9_wide_crop_first_keeps_original_events_and_evidence(self):
        own = [dict(speaker='我', text=t, id=t) for t in '甲乙丙丁戊']
        first = self.save('PERSON_A', 'A', own[:4])
        wide = self.save('PERSON_A', 'B', own)
        for order in ((wide, first), (first, wide)):
            self.memory.style_reset()
            for source in order:
                words = list('甲乙丙丁戊' if source == wide else '甲乙丙丁')
                self.memory.style_update(source, words, ops=[{'content': '[风格:句长] 短句'}])
            self.assertEqual(self.voice()['samples'], dict(chats=2, messages=5))
            self.assertEqual(self.voice()['global'], {'length': '短句'})
            self.assertEqual({row['event_group']: len(json.loads(row['content'])['messages'])
                              for row in self.samples()}, {'A': 4, 'B': 1})


if __name__ == '__main__':
    unittest.main()
