"""Independent R1 oracle, dated transcripts and pinned S2 upgrades."""
import itertools
import json
import random
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import test_voice_learning as old
from sr.integrity import Store
from sr.memory import Memory
from sr.runtime import Runtime

P = 'PERSON_A'
DAY = '2026-12-13'
OP = [dict(content='[风格:句长] 短句')]


def own(word, **kw):
    return dict(speaker='我', text=word, **kw)


def label(value):
    return dict(time=value)


class Days(unittest.TestCase):
    def setUp(self):
        old.VoiceLearningTests.setUp(self)
        self.memory._delivery_day = lambda: DAY


    samples = old.VoiceLearningTests.samples
    _legacy_writer = old.VoiceLearningTests._legacy_writer

    def save(self, group, bubbles, **options):
        options.setdefault('submitted_on', DAY)
        return self.memory.profile_update(P, dict(kind='chat', event_group=group, bubbles=bubbles, **options),
                                          [], self.store.revision('person:' + P))['source_id']

    def delivered(self, word):
        self.anchor = dict(speaker='对方', text='今晚忙不忙呀')
        sid = self.save('base', [self.anchor], submitted_on=DAY)
        return self.memory.suggestion_record(P, [word], [], 'daily', 1, 'base', sid)['source_id']

    def bodies(self):
        return [m['text'] for s in self.samples() for m in json.loads(s['content'])['messages']]

    def reset_case(self):
        self.doCleanups()
        self.setUp()

    def test_Gaps_and_one_character(self):
        for gap in ('gap', 'speaker', 'joined'):
            with self.subTest(gap=gap):
                self.delivered('今晚去看电影')
                a, b = own('请看'), own('电台')
                seq = [self.anchor, a]
                if gap == 'speaker':
                    seq.append(dict(speaker='对方', text='什么'))
                if gap == 'gap':
                    b['gap_before'] = True
                sid = self.save('s', seq+[b])
                self.memory.style_update(sid, ['请看', '电台'])
                self.assertEqual(self.bodies(), [] if gap == 'joined' else ['请看', '电台'])
            self.reset_case()

    def test_P6_missing_origin(self):
        for g, words in enumerate(('甲乙丙', '丁戊')):
            sid = self.save(str(g), list(map(own, words)), new_start=1, submitted_on=f'2026-12-1{g}')
            self.memory.style_update(sid, list(words), ops=OP)
        self.assertTrue(self.memory.voice_style(P)['ready'])
        with self.store.write('person:SELF') as db:
            db.execute("DELETE FROM sources WHERE kind='style-origin'")
        self.assertFalse(self.memory.voice_style(P)['global'])
        self.assertEqual(self.memory.voice_style(P)['samples'], dict(messages=0, chats=0))

    def test_P3_relative_days_and_midnight(self):
        for date_label in ('星期三 11:15', '昨天 18:30', '23:59'):
            with self.subTest(date_label=date_label):
                a = self.save('a', [label(date_label), own('过去'), label('00:01'), own('现在')],
                              submitted_on=DAY)
                r = self.memory.style_update(a, ['过去', '现在'])
                self.assertEqual(self.bodies(), ['现在'])
                self.assertEqual(r['samples'], dict(messages=1, chats=1))
            self.reset_case()

    def test_C2_edited_and_unused(self):
        for result in ('edited', 'unused'):
            with self.subTest(result=result):
                ref = self.delivered('我去买票')
                sid = self.save('s', [self.anchor, own('买票带伞')])
                self.memory.style_update(sid, ['买票带伞'])
                self.assertFalse(self.bodies())
                self.memory.feedback_record(P, sid, ref, sent_reply='买票带伞', result=result, cards=[])
                self.assertFalse(self.bodies())
                if result == 'unused':
                    self.memory.feedback_record(P, sid, ref, sent_reply='买票带伞', result=result,
                                                authored=True, cards=[])
                    self.assertEqual(self.bodies(), ['买票带伞'])
            self.reset_case()

    def test_R1_seed(self):
        rng = random.Random(407213)
        ai = '我们一起去看电影然后吃饭'
        pairs = set(zip(ai, ai[1:]))
        for n in range(60):
            j = rng.randrange(len(ai))
            k = [0, len(ai)-1, j][n % 3]
            raw = [ai[:k]+ai[k+1:], ai[:j]+'桃'+ai[j+1:], ai[:j]+'猫'+ai[j:],
                   '蓝天白云与茶香夜色', ai, '我 们，🍵一起去 看电影然后吃饭'][n // 10]
            count = 2 + n % 5
            cuts = [0, *sorted(rng.sample(range(1, len(raw)), count-1)), len(raw)]
            parts = [raw[a:b] for a, b in zip(cuts, cuts[1:])]
            chars = [(c, i) for i, s in enumerate(parts) for c in s if c not in ' ，']
            hit = {idx for (a, i), (b, j) in zip(chars, chars[1:]) if (a, b) in pairs for idx in (i, j)}
            with self.subTest(n=n):
                self.delivered(ai)
                bubbles = [self.anchor] + [own(s, id=str(i)) for i, s in enumerate(parts)]
                if n % 2:
                    crop = self.save('crop', bubbles[:-1])
                    self.memory.style_update(crop, parts[:-1])
                sid = self.save('wide', bubbles)
                self.memory.style_update(sid, parts)
                stored = self.bodies()
                for i in hit:
                    self.assertNotIn(parts[i], stored)
                for s in stored:
                    self.assertFalse(pairs.intersection(zip(s, s[1:])))
                if n // 10 == 3:
                    self.assertCountEqual(stored, parts)
            self.reset_case()

    def test_H6_R1_R2_P2(self):
        for ai, parts, allowed in [
                ('我们一起去看电影然后吃饭', ['我们一起', '看', '电影然后吃饭'], []),
                ('我们一起去看电影然后吃饭', ['我们一起', '先看吧', '电影然后吃饭'], ['先看吧']),
                ('我们一起去看电影', ['我们一起', '去呀', '看电影'], []),
                ('明天早上九点到北门集合，记得带上学生证和雨伞', ['明天早', '上九点到北门集合，记得带上学生证和雨伞'], [])]:
            with self.subTest(parts=parts):
                self.delivered(ai)
                a = self.save('a', [self.anchor, own(parts[0])])
                self.memory.style_update(a, parts[:1])
                self.assertFalse(self.bodies())
                self.memory.suggestion_record(P, ['早安'], [], 'daily', 2, 'a', a)
                b = self.save('b', [self.anchor, *map(own, parts)])
                self.memory.style_update(b, parts)
                self.assertEqual(self.bodies(), allowed)
                self.memory.style_update(a, parts[:1])
                self.assertEqual(self.bodies(), allowed)
            self.reset_case()

    def test_R1_boundaries(self):
        for word, allowed in [('我去买票带伞', False), ('我带伞', True), ('买票呀', False),
                              ('好', False), ('明早见', True), ('我， 去😺', False), ('我去买票！', False)]:
            with self.subTest(word=word):
                self.delivered('好' if word == '好' else '我去买票')
                s = self.save('s', [self.anchor, own(word)])
                result = self.memory.style_update(s, [word])
                self.assertEqual(self.bodies(), [word] if allowed else [])
                self.assertEqual(result['messages'][0]['state'], 'self' if allowed else 'ai-inferred')
            self.reset_case()

    def test_P1_C1(self):
        for day in (DAY, '2026-12-12'):
            with self.subTest(day=day):
                self.memory._delivery_day = lambda: day
                a = self.save('a', [own('我去买票')], submitted_on=day, new_start=1)
                self.memory.style_update(a, ['我去买票'])
                for suggestion in ('我去买票', '喝咖啡'):
                    self.memory.suggestion_record(P, [suggestion], [], 'daily', 1, 'a', a)
                anchor = dict(speaker='对方', text='请问明早有空吗')
                b = self.save('b', [anchor], submitted_on=day)
                self.memory.suggestion_record(P, ['游泳比赛'], [], 'daily', 2, 'b', b)
                words = ['买票带伞', '喝咖啡', '游泳健身', '风和日丽']
                c = self.save('c', [anchor, *map(own, words)], submitted_on=DAY, chat_date=DAY)
                self.memory.style_update(c, words)
                self.memory.style_update(a, ['我去买票'])
                self.assertCountEqual(self.bodies(), ['我去买票', '风和日丽'] + (['买票带伞'] if day != DAY else []))
            self.reset_case()

    def test_R2_P3_P5(self):
        for time in (None, '星期三 10:00', '不存在 99:00'):
            with self.subTest(time=time):
                args = {} if not time else dict(submitted_on='2026-12-09')
                a = self.save('a', ([label(time)] if time else []) + [own('新消息')], **args)
                r = self.memory.style_update(a, ['新消息'])
                self.assertEqual(r.get('question'), '新对话是哪一天、从哪句开始' if time else '新对话从哪句开始')
                self.assertFalse(self.memory.style_update(a, ['新消息']).get('question'))
                self.assertFalse(self.bodies())
                r = self.memory.style_update(a, ['新消息'], new_start=1, chat_date=args.get('submitted_on', DAY))
                self.assertEqual(r['samples'], dict(chats=1, messages=1))
            self.reset_case()

    def test_R2_dates(self):
        for segments, overlap, fmt in itertools.product(range(1, 4), (False, True), ('bubbles', 'txt', 'json')):
            with self.subTest(segments=segments, overlap=overlap, fmt=fmt):
                anchor = dict(speaker='对方', text='这是一条历史定位')
                if overlap:
                    self.save('base', [anchor], submitted_on=DAY)
                seq = [label('星期三 12:00'), own('早就说过'), label('昨天 23:59'), own('昨晚说过'),
                       label('00:01'), own('日出'), label('10:15'), own('早餐')][6-2*segments:]
                if overlap:
                    seq.insert(0, anchor)
                if fmt == 'txt':
                    seq = '\n'.join(b['time'] if 'time' in b else b['speaker']+'：'+b['text'] for b in seq)
                if fmt == 'json':
                    seq = json.dumps(seq)
                if fmt != 'bubbles':
                    from sr.voice import import_bubbles
                    seq = import_bubbles(seq, fmt)
                a = self.save('s', seq, submitted_on=DAY)
                r = self.memory.style_update(a, ['日出', '早餐'] if segments == 1 else ['昨晚说过', '日出', '早餐'])
                expected = [] if not overlap and segments == 1 else ['日出', '早餐']
                self.assertEqual(self.bodies(), expected)
                self.assertEqual(r['samples'], dict(messages=len(expected), chats=int(bool(expected))))
            self.reset_case()

    def test_P4_day_order_delete(self):
        for order, retry in itertools.product(('abc', 'cba', 'bac'), ('abc', 'cba')):
            with self.subTest(order=order, retry=retry):
                ids = {}
                for g in order:
                    words = dict(a='甲乙', b='乙丙丁', c='戊己')[g]
                    ids[g] = self.save(g, [own(w, id=w) for w in words], new_start=1,
                                       submitted_on=DAY if g != 'c' else '2026-12-12')
                for g in retry*2:
                    self.memory.style_update(ids[g], list(dict(a='甲乙', b='乙丙丁', c='戊己')[g]), ops=OP)
                # When B came first, 甲 precedes the saved anchor 乙 in A.
                eligible = 4 if order.index('a') < order.index('b') else 3
                self.assertEqual('甲' in self.bodies(), eligible == 4)
                self.assertEqual(self.memory.voice_style(P)['samples'], dict(messages=eligible+2, chats=2))
                self.memory.delete_source(ids['c'])
                self.assertEqual(self.memory.voice_style(P)['samples'], dict(messages=eligible, chats=1))
                self.assertFalse(self.memory.voice_style(P)['global'])
            self.reset_case()

    def test_off(self):
        self.delivered('我去买票')
        self.store.configure('global', {'style_learning': False}, 0)
        self.save('a', [self.anchor, own('关机期间')])
        self.store.configure('global', {'style_learning': True}, 1)
        b = self.save('b', [self.anchor, own('关机期间'), own('买票回家')])
        self.memory.style_update(b, ['关机期间', '买票回家'])
        self.assertFalse(self.bodies())

    def test_S2_H7_R1_R2_P6_P7_P8(self):
        writer = self._legacy_writer()
        if not writer:
            self.skipTest('local archive uses test_H7 fixture')
        count = 0
        for wide, sampled, same, reverse, blocked in itertools.product((False, True), repeat=5):
            with self.subTest(wide=wide, sampled=sampled, same=same, reverse=reverse, blocked=blocked):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                root = Path(tmp.name).resolve() / 'data'
                script = """
from sr.memory import Memory
from sr.integrity import Store
from contextlib import closing
from pathlib import Path
import sys,json
wide,sampled,same,blocked=json.loads(sys.argv[2])
with closing(Store(Path(sys.argv[1]),create=True)) as store:
    from sr.knowledge import Knowledge
    Knowledge(store).initialize()
    m=Memory(store)
    p='PERSON_A'
    m.person(p)
    def save(g, words):
        return m.profile_update(p,dict(kind='chat',event_group=g,bubbles=[dict(speaker='我',text=w,id=w)
                                for w in words]),[],store.revision('person:'+p))['source_id']
    op=[dict(content='[风格:句长] 短句')]
    words=list('甲乙丙丁戊')
    a,b=[save(g, words+(['己'] if flag else [])) for g,flag in [('a',wide),('b',not wide)]]
    if sampled:
        m.style_update(a,words[:3],ops=op)
    m.style_update(b,words[3:] if sampled else words,ops=op)
    store.db.execute("UPDATE sources SET created_at='2026-12-13T01:00:00+00:00' WHERE kind='chat'")
    if not same:
        store.db.execute("UPDATE sources SET created_at='2026-12-13T01:00:01+00:00' WHERE id=?",(b,))
    if blocked:
        m.suggestion_record(p,['甲'],[],'daily',1,'b',b)
        store.configure('global',{'style_learning':False},0)
        save('off',['丁'])
        store.configure('global',{'style_learning':True},1)
"""
                subprocess.run([sys.executable, '-B', '-c', script, str(root),
                                json.dumps([wide, sampled, same, blocked])], cwd=writer, check=True)
                count += 1
                with closing(Store(root)) as store:
                    m = Memory(store)
                    ids = dict(store.db.execute("SELECT event_group,id FROM sources WHERE kind='chat'"))
                    self.assertEqual(m.voice_style(P)['samples'], dict(messages=0, chats=0))
                    self.assertFalse(m.voice_style(P)['global'])
                    self.assertFalse(any(c['status']=='active' for c in m._style_claims(store.db)))
                    for g in ('ba' if reverse else 'ab'):
                        r = m.style_update(ids[g], list('甲乙丙丁戊'), new_start=1, chat_date=DAY, ops=OP)
                        self.assertEqual(r['status'], 'legacy_transcript_not_sampled')
                        self.assertEqual(r['samples'], dict(messages=0, chats=0))
                    # Retrying a single line, even with a different or missing
                    # date, cannot upgrade old evidence or repeat migration.
                    from sr.integrity import S2_CHECK
                    with closing(Store(root)) as reopened:
                        self.assertEqual(reopened.revision(S2_CHECK), 1)
                        for g in ('ab' if reverse else 'ba'):
                            receipt = Memory(reopened).style_update(
                                ids[g], ['甲'], chat_date=None if same else '2026-12-12')
                            self.assertEqual(receipt['status'], 'legacy_transcript_not_sampled')
                            self.assertEqual(receipt['samples'], dict(messages=0, chats=0))
                    result = Runtime(store).context(P)['voice_style']
                    self.assertEqual(result['samples'], dict(messages=0, chats=0))
                    self.assertFalse(result['global'])
                    # A new submission still respects the old AI and disabled intervals.
                    fresh = m.profile_update(P, dict(kind='chat', event_group='fresh', new_start=1,
                        submitted_on=DAY, bubbles=list(map(own, '甲乙丙丁戊'))), [], store.revision('person:'+P))['source_id']
                    r = m.style_update(fresh, list('甲乙丙丁戊'), ops=OP)
                    if blocked:
                        self.assertLessEqual(r['samples']['messages'], 3)
                        self.assertFalse({'甲', '丁'} & {x['text'] for sample in m._style_samples(store.db).values()
                                                         for x in sample['messages'] if x.get('day')})
                    else:
                        self.assertEqual(r['samples'], dict(messages=5, chats=1))
                    m.delete_source(fresh)
                    for g in ('ba' if reverse else 'ab'):
                        m.delete_source(ids[g])
                        self.assertFalse(m.voice_style(P)['ready'])
                    self.assertEqual(m.voice_style(P)['samples'], dict(messages=0, chats=0))
        print('S2_REAL_WRITER_CASES=' + str(count), flush=True)

    def test_R2_old_overlap_cannot_supply_new_support(self):
        a = self.save('a', [own('学过的内容', id='a')], new_start=1)
        self.memory.style_update(a, ['学过的内容'])
        b = self.save('b', [own('学过的内容', id='a'), own('后续')])
        self.memory.style_update(b, ['学过的内容'], ops=OP, tuning={'length': '短句'})
        self.assertEqual(self.memory._style_claims(self.store.db), [])
        self.assertNotIn('style_tuning', self.store.get_config(P))

    def test_C1_cross_day_fragment_after_intervening_delivery(self):
        anchor = dict(speaker='对方', text='这是聊天起点')
        base = self.save('a', [anchor], submitted_on='2026-12-10')
        self.memory.suggestion_record(P, ['明天一起去看电影'], [], 'daily', 1, 'a', base)
        left = own('明天一起', id='first')
        first = self.save('b', [anchor, left], submitted_on='2026-12-10')
        self.memory.style_update(first, ['明天一起'])
        self.memory.suggestion_record(P, ['早安'], [], 'daily', 2, 'b', first)
        last = self.save('c', [left, own('去看电影呀')], submitted_on='2026-12-11', chat_date='2026-12-11')
        self.memory.style_update(last, ['去看电影呀'])
        self.assertFalse(self.bodies())

    def test_auto_edited_never_supplies_partial_evidence(self):
        ref = self.delivered('甲乙')
        sid = self.save('s', [self.anchor, own('甲丙')])
        r = self.memory.feedback_record(P, sid, ref, sent_reply='甲丙', cards=[])
        self.assertEqual(r['result'], 'edited')
        self.memory.style_update(sid, ['甲丙'])
        self.assertFalse(self.bodies())

    def next_round(self):
        anchor = dict(speaker='对方', text='下一步打算呢')
        b = self.save('b', [anchor])
        return anchor, self.memory.suggestion_record(P, ['早点休息'], [], 'daily', 2, 'b', b)['source_id']

    def test_H1_unused_scope(self):
        ai = '一起去看电影'
        for path in ('round', 'deleted', 'previous_day', 'version'):
            with self.subTest(path=path):
                self.anchor = dict(speaker='对方', text='还能去哪玩')
                a = self.save('a', [self.anchor])
                first = self.memory.suggestion_record(P, [ai], [], 'daily', 1, 'a', a)['source_id']
                if path == 'version':
                    self.memory.suggestion_record(P, ['早点休息'], [], 'daily', 1, 'a', a)
                    anchor, ref = self.anchor, first
                else:
                    anchor, ref = self.next_round()
                if path == 'deleted':
                    self.memory.delete_source(first)
                day = '2026-12-14' if path == 'previous_day' else DAY
                c = self.save('c', [anchor, own(ai)], chat_date=day, submitted_on=day)
                self.memory.style_update(c, [ai])
                self.assertFalse(self.bodies())
                result = self.memory.feedback_record(P, c, ref, result='unused', cards=[], sent_reply=ai,
                                                     suggestion_version=2 if path == 'version' else 1)
                self.assertEqual(result['suggestion_version'], 2 if path == 'version' else 1)
                self.assertFalse(self.bodies())
                self.memory.style_update(c, [ai])
                self.assertFalse(self.bodies())
            self.reset_case()

    def test_H2_M1_overlap(self):
        for gap, advance in itertools.product((False, True), repeat=2):
            with self.subTest(gap=gap, advance=advance):
                self.delivered('今晚去看电影')
                left, right = own('请看', id='x'), own('电台', id='y')
                first = [self.anchor, left] + ([dict(right, gap_before=True)] if gap else [])
                a = self.save('a', first)
                words = ['请看', '电台']
                self.memory.style_update(a, words if gap else words[:1], ops=OP)
                self.assertIn('请看', self.bodies())
                if advance:
                    self.memory.suggestion_record(P, ['早点休息'], [], 'daily', 2, 'a', a)
                b = self.save('b2', [self.anchor, left, right, dict(speaker='对方', text='然后呢')])
                for sid in [b, a, b]:
                    self.memory.style_update(sid, words if sid == b or gap else words[:1])
                    self.assertCountEqual(self.bodies(), words if gap else [])
                    if not gap:
                        self.assertFalse(self.memory._style_claims(self.store.db))
            self.reset_case()

    def test_H3_history_and_plain_delivery(self):
        for plain, split, remove in itertools.product((True, False), repeat=3):
            with self.subTest(plain=plain, split=split, remove=remove):
                a = (self.memory.source(P, 'chat', '对方：你现在忙不忙', 'a')['source_id'] if plain else
                     self.save('a', [own('睡不着呀')]))
                first = self.memory.suggestion_record(P, ['一起去看电影'], [], 'daily', 1, 'a', a)['source_id']
                anchor, ref = self.next_round()
                if remove:
                    self.memory.delete_source(first)
                day = DAY if plain else '2026-12-14'
                words = ['一起去', '看电影'] if split else ['看电影呀']
                c = self.save('c', [anchor, *map(own, words)], chat_date=day, submitted_on=day)
                self.memory.style_update(c, words)
                self.assertEqual(self.bodies(), [] if split or plain else words)
            self.reset_case()

    def test_H5_M2_date_and_floor(self):
        words = list('甲乙丙丁')
        a = self.save('a', [own(w, id=w) for w in words], submitted_on='2026-12-12', new_start=1)
        self.memory.style_update(a, words, ops=OP)
        b = self.save('b', [own('旧段'), own('丁', id='丁'), own('戊')], submitted_on=DAY)
        r = self.memory.style_update(b, ['戊'], ops=OP)
        self.assertEqual(r.get('status'), 'unknown_start')
        self.assertIn('question', r)
        self.assertNotIn('question', self.memory.style_update(b, ['戊']))
        self.assertCountEqual(self.bodies(), words)
        r = self.memory.style_update(b, ['旧段', '戊'], new_start=2, chat_date='2026-12-12', ops=OP)
        self.assertEqual(r['samples'], dict(chats=1, messages=5))
        self.assertFalse(self.memory.voice_style(P)['global'])
        self.assertNotIn('旧段', self.bodies())
        c = self.save('c', [own('更早'), own('丁', id='丁'), own('己')], chat_date=DAY, new_start=1)
        self.assertTrue(self.memory.style_update(c, ['更早', '己'])['rejected_start'])
        self.assertNotIn('更早', self.bodies())

    def test_M4_once_trace_scale_and_busy(self):
        from sr.integrity import Error, S2_CHECK
        from unittest.mock import patch
        for size in range(32):
            words = [f'独立原创{size}号', f'补充第{size}句', f'其他表达{size}']
            source = self.save(str(size), list(map(own, words)), new_start=1,
                               submitted_on='2026-12-12' if size == 0 else DAY)
            self.memory.style_update(source, words, ops=OP)
            if size in (1, 31):
                self.assertTrue(self.memory.voice_style(P)['global'])
                with closing(Store(self.store.root)) as other:
                    self.assertEqual(other.reads, 1)
        db = self.store.db
        db.execute('DELETE FROM revisions WHERE scope=?', (S2_CHECK,))
        with closing(Store(self.store.root, read_only=True)) as view:
            self.assertFalse(view.revision(S2_CHECK))
        with closing(Store(self.store.root)) as first:
            self.assertGreater(first.reads, 32)
            self.assertEqual(first.revision(S2_CHECK), 1)
        db.execute('BEGIN IMMEDIATE')
        try:
            with patch.object(Memory, '_style_samples', side_effect=AssertionError('second S2 scan')):
                with closing(Store(self.store.root)) as other:
                    other.db.execute('PRAGMA busy_timeout=1')
                    with self.assertRaisesRegex(Error, 'busy.*retry'):
                        with other.write('person:SELF'):
                            self.fail('writer entered while locked')
        finally:
            db.execute('ROLLBACK')
        db.execute('DELETE FROM revisions WHERE scope=?', (S2_CHECK,))
        db.execute('BEGIN IMMEDIATE')
        try:
            with self.assertRaisesRegex(Error, 'busy.*retry'):
                Store(self.store.root)
        finally:
            db.execute('ROLLBACK')
        self.assertFalse(self.store.revision(S2_CHECK))

    def test_round6_H1_sol_threshold(self):
        prior = dict.fromkeys('甲乙丙丁', '2026-12-12')
        base = self.save('prior', list(map(own, prior)), submitted_on='2026-12-12', new_start=1)
        self.memory.style_update(base, list(prior), ops=OP)
        ref = self.delivered('一起去看电影')
        words = ['一起去看电影', '一起去呀']
        sid = self.save('sent', [self.anchor, *map(own, words)])
        self.memory.style_update(sid, words, ops=OP)
        self._check_days(prior)
        with self.assertRaises(old.Error):
            self.memory.feedback_record(P, sid, ref, result='unused', authored=True, sent_reply=words, cards=[])
        self._check_days(prior)
        self.memory.style_update(sid, words, ops=OP)
        self._check_days(prior)

    def test_round6_H1_single_instance(self):
        for words, gap, lines in [
                (['今晚去看电影', '今晚去看电影'], False, None),
                (['今晚去看电影呀', '请看电影吧'], False, [2, 3]),
                (['今晚去看电影', '请看电影吧'], True, [2, 3]),
                (['今晚去看电影', '今晚去看电影'], False, [2, 3])]:
            with self.subTest(words=words, gap=gap, lines=lines):
                ref = self.delivered('今晚去看电影')
                sid = self.save('s', [self.anchor, own(words[0], id='a'),
                                      own(words[1], id='b', gap_before=gap)])
                self.memory.style_update(sid, words)
                def confirm(reply, positions):
                    return self.memory.feedback_record(P, sid, ref, sent_reply=reply, sent_lines=positions,
                                                       result='unused', authored=True, cards=[])
                before = list(self.store.db.iterdump())
                with self.assertRaises(old.Error):
                    confirm(words, lines)
                self.assertEqual(list(self.store.db.iterdump()), before)
                with self.assertRaises(old.Error):
                    confirm(words[0], [2, 3])
                if words[0] == words[1]:
                    with self.assertRaises(old.Error):
                        confirm(words[0], None)
                self.assertEqual(self.bodies(), [])
                if words[0] != words[1] and not gap:
                    for line in (3, 3, 2):
                        confirm(words[line-2], [line])
                        self.assertCountEqual(self.bodies(), words[line-2:])
            self.reset_case()

    def _check_days(self, expected):
        voice = self.memory.voice_style(P)
        self.assertCountEqual(self.bodies(), expected.keys())
        self.assertEqual(voice['samples'], dict(messages=len(expected), chats=len(set(expected.values()))))
        active = len(expected) >= 5 and len(set(expected.values())) >= 2
        self.assertEqual(voice['global'], {'length': '短句'} if active else {})
        self.assertEqual([r['status'] for r in self.memory._style_claims(self.store.db)],
                         ['active' if active else 'pending'] if expected else [])

    def _dated_crop(self, mode, same, gap=False, reverse=False):
        yesterday = '2026-12-12'
        prior = dict.fromkeys('甲乙丙丁', '2026-12-11')
        base = self.save('prior', list(map(own, prior)), submitted_on='2026-12-11', new_start=1)
        self.memory.style_update(base, list(prior), ops=OP)
        self._check_days(prior)
        self.memory._delivery_day = lambda: yesterday
        self.anchor = dict(speaker='对方', text='今晚忙不忙呀')
        a = self.save('base', [self.anchor], submitted_on=yesterday)
        ref = self.memory.suggestion_record(P, ['今晚去看电影'], [], 'daily', 1, 'base', a)['source_id']
        left, right = own('请看', id='x'), own('电台', id='y', gap_before=gap)
        crop = self.save('crop', [self.anchor, left], submitted_on=yesterday)
        self.memory.style_update(crop, ['请看'], ops=OP)
        before = dict(prior, 请看=yesterday)
        self._check_days(before)
        day = yesterday if same else DAY
        rows = [self.anchor, left, right]
        if mode == 'labels':
            rows = [label(yesterday), self.anchor, left, label(day), right]
        options = {'date': dict(chat_date=day), 'submission': dict(submitted_on=day)}
        wide = self.save('wide', rows, **options.get(mode, {}))
        after_save = prior if same and not gap else before
        self._check_days(before if mode == 'ask' else after_save)
        if mode == 'ask':
            for ask in (True, False):
                r = self.memory.style_update(wide, ['电台'], ops=OP)
                self.assertEqual(r['status'], 'unknown_start')
                self.assertEqual('question' in r, ask)
                self._check_days(before)
            self.memory.feedback_record(P, wide, ref, result='unused', sent_reply='电台', cards=[])
            self._check_days(before)
            self.memory.style_update(crop, ['请看'], ops=OP)
            self._check_days(before)
        final = prior if same and not gap else dict(before, 电台=day)
        self.memory.style_update(wide, ['电台'], ops=OP, **({'chat_date': day} if mode == 'ask' else {}))
        self._check_days(final)
        for sid in ([wide, crop] if reverse else [crop, wide]):
            self.memory.style_update(sid, ['电台'] if sid == wide else ['请看'], ops=OP)
            self._check_days(final)
        self.memory.delete_source(wide)
        self._check_days(after_save)
        self.memory.delete_source(crop)
        self._check_days(prior)

    def test_round6_H2_six_crops(self):
        for mode, same in itertools.product(('labels', 'date', 'ask'), (False, True)):
            with self.subTest(mode=mode, same=same):
                self._dated_crop(mode, same)
            self.reset_case()

    def test_round6_H2_submission_gap_and_reopen(self):
        for mode, same, gap in [('submission', True, False), ('submission', True, True),
                                ('labels', False, True), ('date', True, True), ('ask', False, True)]:
            with self.subTest(mode=mode, same=same, gap=gap):
                self._dated_crop(mode, same, gap, reverse=True)
                with closing(Store(self.store.root)) as reopened:
                    voice = Runtime(reopened).context(P)['voice_style']
                    self.assertEqual(voice['samples'], dict(messages=4, chats=1))
                    self.assertFalse(voice['global'])
            self.reset_case()

    def test_round6_M1_cli_context_contention(self):
        db = self.store.db
        for lock in ('IMMEDIATE', 'EXCLUSIVE'):
            with self.subTest(lock=lock):
                before = list(db.iterdump())
                db.execute('BEGIN ' + lock)
                try:
                    result = old.VoiceLearningTests.command(self, 'context', dict(identifier=P), code=1)
                    self.assertRegex(result['message'], 'busy.*retry')
                    self.assertNotRegex(json.dumps(result), 'restore|corrupt')
                finally:
                    db.execute('ROLLBACK')
                self.assertEqual(before, list(db.iterdump()))
                result = old.VoiceLearningTests.command(self, 'context', dict(identifier=P))
                self.assertEqual(result['status'], 'succeeded')

    def test_round6_import_and_deferred_confirmations(self):
        from sr.voice import import_bubbles
        for fmt in ('txt', 'json'):
            with self.subTest(fmt=fmt):
                ref = self.delivered('今晚去看电影')
                words = ['今晚去看电影呀', '请看电影吧']
                data = ('对方：今晚忙不忙呀\n我：今晚去看电影呀\n我：请看电影吧' if fmt == 'txt'
                        else json.dumps([self.anchor, *map(own, words)]))
                sid = self.save('late', import_bubbles(data, fmt), submitted_on='2026-12-14')
                for word in words:
                    self.memory.feedback_record(P, sid, ref, result='unused', authored=True, sent_reply=word, cards=[])
                    self._check_days({})
                self.assertEqual(self.memory.style_update(sid, words)['status'], 'unknown_start')
                self._check_days({})
                self.memory.style_update(sid, words, chat_date=DAY)
                self.assertCountEqual(self.bodies(), words)
                self.memory.delete_source(sid)
                self._check_days({})
            self.reset_case()

    def test_round6_M1_cache_commit_rollback(self):
        # A reader allows BEGIN IMMEDIATE and cache population, but blocks COMMIT.
        db = self.store.db
        db.execute('PRAGMA busy_timeout=1')
        before = list(db.iterdump())
        with closing(Store(self.store.root, read_only=True)) as reader:
            reader.db.execute('BEGIN')
            reader.db.execute('SELECT * FROM cache').fetchall()
            with self.assertRaisesRegex(old.Error, 'busy.*retry'):
                Runtime(self.store).context(P)
            self.assertFalse(db.in_transaction)
            self.assertEqual(before, list(db.iterdump()))
        Runtime(self.store).context(P)
        self.assertTrue(db.execute('SELECT count(*) FROM cache').fetchone()[0])

    def test_round6_M1_cli_busy_routes(self):
        import io
        import sqlite3
        import social_reply
        from unittest.mock import patch
        commands = """init context user-status storage-backup person-add aliases-set person-resolve
            profile-get profile-update profile-card suggestion-record feedback-record style-update
            style-reset claim-upsert source-add source-get memory-list source-delete person-delete
            config-get config-set config-reset export core-propose core-adopt core-rollback
            extension-propose extension-transition extension-rollback extension-delete extension-list
            core-get migrate health""".split()
        requests = {name: {} for name in commands}
        requests['storage-bind'] = dict(directory=str(self.store.root), expected=0, confirmed=True)
        requests['card-check'] = dict(identifier=P, content=self.memory.profile_card(P).replace(P, '小林'))
        requests.update({'restore': {}, 'storage-recover': {}})
        for command, request in requests.items():
            with self.subTest(command=command):
                target = {'restore': 'social_reply.restore', 'storage-recover': 'social_reply.recover_bundle'
                          }.get(command, 'sqlite3.connect')
                with patch(target, side_effect=sqlite3.OperationalError('database table is locked')), \
                     patch.object(sys, 'argv', ['sr', '--data', str(self.store.root), command]), \
                     patch.object(sys, 'stdin', io.StringIO(json.dumps(request))), \
                     patch.object(sys, 'stdout', io.StringIO()) as output:
                    self.assertEqual(social_reply.main(), 1)
                    result = json.loads(output.getvalue())
                self.assertRegex(result['message'], 'busy.*retry')
                self.assertNotRegex(json.dumps(result), 'restore|corrupt')

    def _generated_authorship(self, day, batch, gap, reverse):
        ref = self.delivered('明天一起去看电影')
        words = ['明天一起去看电影', '明天一起散步呀']
        if reverse:
            words.reverse()
        sid = self.save('sent', [self.anchor, own(words[0]), own(words[1], gap_before=gap)],
                        submitted_on=day, chat_date=day)
        self._check_days({})
        self.memory.style_update(sid, words)
        self._check_days({})
        for _ in range(2):
            if batch:
                with self.assertRaises(old.Error):
                    self.memory.feedback_record(P, sid, ref, sent_reply=words, cards=[],
                                                result='unused', authored=True)
                self._check_days({})
            else:
                self.memory.feedback_record(P, sid, ref, sent_reply='明天一起散步呀', cards=[],
                                            result='unused', authored=True)
                self.assertEqual(self.bodies(), ['明天一起散步呀'])
                voice = self.memory.voice_style(P)
                self.assertEqual(voice['samples'], dict(messages=1, chats=1))
                self.assertFalse(voice['global'])
        self.memory.delete_source(sid)
        self._check_days({})

    def _instance_check(self, stable, state, count):
        from sr.voice import scoped_mac
        tag = scoped_mac(self.store.db, P)('id/' + stable)
        rows = [it for row in self.store.db.execute("SELECT content FROM sources WHERE kind='style-origin'")
                for it in json.loads(row[0])['items'] if it.get('stable') == tag]
        self.assertEqual({it.get('state') for it in rows}, {state})
        keys = {it['key'] for it in rows}
        self.assertEqual(len(keys), 1)
        self.assertEqual(len({it['home'] for it in rows}), 1)
        self.assertLessEqual(sum('exclusion' in it for it in rows), 1)
        physical = [msg for sample in self.samples() for msg in json.loads(sample['content'])['messages']
                    if msg['instance'] in keys]
        self.assertEqual(len(physical), count)

    def _round7_overlap(self, reverse, delete_first, remove_delivery=False):
        prior = dict.fromkeys('甲乙丙丁', '2026-12-11')
        p = self.save('p', list(map(own, prior)), submitted_on='2026-12-11', new_start=1)
        self.memory.style_update(p, list(prior), ops=OP)
        day = '2026-12-12'
        self.memory._delivery_day = lambda: day
        anchor = dict(speaker='对方', text='明天什么安排', id='start')
        a = self.save('a', [anchor], submitted_on=day)
        ref = self.memory.suggestion_record(P, ['今晚去看电影'], [], 'daily', 1, 'a', a)['source_id']
        x, y = own('请看', id='x'), own('电台', id='y')
        self._check_days(prior)
        for key in ('cb' if reverse else 'bc'):
            if key == 'b':
                b = self.save('b', [anchor, x])
                result = self.memory.style_update(b, ['请看'], ops=OP)
                if not reverse:
                    self.assertEqual(result['status'], 'unknown_start')
            else:
                c = self.save('c', [anchor, x, y], chat_date=day)
                self.memory.style_update(c, ['请看', '电台'], ops=OP)
            self._check_days(prior)
        if remove_delivery:
            self.memory.suggestion_record(P, ['早安'], [], 'daily', 2, 'b' if reverse else 'c', b if reverse else c)
            extra = self.save('extra', [x, dict(speaker='对方', text='什么')], chat_date=day)
            self.memory.style_update(extra, ['请看'], ops=OP)
            self._check_days(prior)
            self._instance_check('x', 'ai-inferred', 0)
            self.memory.delete_source(ref)
            self._check_days(prior)
        for sid in (b, c, b):
            self.memory.style_update(sid, ['请看'] if sid == b else ['请看', '电台'],
                                     chat_date=day if sid == b and not reverse else None, ops=OP)
            self._check_days(prior)
            self._instance_check('x', 'ai-inferred', 0)
            self._instance_check('y', 'ai-inferred', 0)
        first, other = (b, c) if delete_first else (c, b)
        self.memory.delete_source(first)
        self.memory.style_update(other, ['请看'], ops=OP)
        self._check_days(prior)
        self._instance_check('x', 'ai-inferred', 0)
        self.memory.delete_source(other)
        self._check_days(prior)

    def test_round7_H1_delayed_overlap(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self._round7_overlap(reverse, reverse)
            self.reset_case()

    def test_round7_H1_one_physical_sample(self):
        for day, reverse in itertools.product((DAY, '2026-12-12'), (False, True)):
            with self.subTest(day=day, reverse=reverse):
                x, y = own('请看', id='x'), own('电台', id='y')
                a = self.save('a', [x], submitted_on='2026-12-12', new_start=1)
                self.memory.style_update(a, ['请看'])
                for key in ('cb' if reverse else 'bc'):
                    if key == 'b':
                        b = self.save('b', [x, y])
                        result = self.memory.style_update(b, ['电台'])
                        if not reverse:
                            self.assertEqual(result['status'], 'unknown_start')
                    else:
                        c = self.save('c', [x, y, dict(speaker='对方', text='什么')], chat_date=day)
                        self.memory.style_update(c, ['电台'])
                self.memory.style_update(b, ['电台'], chat_date=day if not reverse else None)
                for sid in (c, b):
                    self.memory.style_update(sid, ['电台'])
                    self.assertCountEqual(self.bodies(), ['请看', '电台'])
                    self._instance_check('y', 'self', 1)
                self.memory.delete_source(b)
                self._instance_check('y', 'self', 1)
                self.memory.delete_source(c)
                self.assertEqual(self.bodies(), ['请看'])
            self.reset_case()

    def _round7_history(self, text, prefix='明天一起', ai='明天一起去看电影', stop=None,
                        original=False, action='delete', reverse=False):
        day = '2026-12-10'
        self.memory._delivery_day = lambda: day
        anchor = dict(speaker='对方', text='这是聊天起点')
        a = self.save('a', [anchor], submitted_on=day)
        old_ref = self.memory.suggestion_record(P, [ai], [], 'daily', 1, 'a', a)['source_id']
        left = own(prefix, id='first')
        b = self.save('b', [anchor, left], submitted_on=day)
        self.memory.style_update(b, [prefix])
        ref = self.memory.suggestion_record(P, ['早安'], [], 'daily', 2, 'b', b)['source_id']
        right = own(text, id='second', gap_before=stop == 'gap')
        middle = [dict(speaker='对方', text='换个话题吧')] if stop == 'speaker' else []
        args = dict(submitted_on='2026-12-11', chat_date='2026-12-11')
        def narrow():
            return self.save('narrow', [right, dict(speaker='对方', text='哦')], **args)
        if reverse:
            n = narrow()
            self.memory.style_update(n, [text], new_start=1)
            self.assertFalse(self.bodies())
        delayed = action == 'before_answer'
        c = self.save('c', [left, *middle, right], **({} if delayed else args))
        state = 'self' if original else 'pending'
        if delayed:
            self.assertEqual(self.memory.style_update(c, [text])['status'], 'unknown_start')
            self.assertFalse(self.bodies())
            self.memory.delete_source(old_ref)
            self.assertFalse(self.bodies())
        r = self.memory.style_update(c, [text], chat_date=args['chat_date'] if delayed else None)
        self.assertEqual(r['messages'][0]['state'], state)
        self.assertEqual(self.bodies(), [text] if original else [])
        self._instance_check('second', state, int(original))
        if original:
            return
        if action == 'delete':
            self.memory.delete_source(old_ref)
        if not reverse and action == 'narrow':
            n = narrow()
        for sid in ([n, c] if reverse or action == 'narrow' else [c, c]):
            self.assertEqual(self.bodies(), [])
            self.memory.style_update(sid, [text])
            self._instance_check('second', 'pending', 0)
        if reverse or action == 'narrow':
            self.memory.delete_source(n if reverse else c)
            c = c if reverse else n
            self.memory.style_update(c, [text])
            self._instance_check('second', 'pending', 0)
        self.memory.feedback_record(P, c, ref, result='unused', authored=True, sent_reply=text, cards=[])
        self.memory.style_update(c, [text])
        self._instance_check('second', 'self', 1)
        self.assertEqual(self.bodies(), [text])

    def test_round7_H2_remainder_survives(self):
        for (text, prefix), action in itertools.product(
                [('去看电影呀', '明天一起'), ('去看电影', '明天一起'), ('电影', '明天一起去看')],
                ('delete', 'narrow', 'before_answer')):
            with self.subTest(text=text, action=action):
                self._round7_history(text, prefix, action=action)
            self.reset_case()

    def test_round7_H2_independent_originals(self):
        for ai, prefix, text in [('明天一起去看电影', '明天一起', '我爸看电影从来不戴眼镜'),
                                 ('下班记得早点休息', '下班记得', '医生让我多休息，早点休息这话我听了一周'),
                                 ('那就周末再说吧', '那就周末', '我问他要不要改签，他只回了句再说吧')]:
            with self.subTest(ai=ai):
                self._round7_history(text, prefix, ai, stop='speaker', original=True)
            self.reset_case()
        for stop in ('speaker', 'gap'):
            with self.subTest(stop=stop):
                self._round7_history('去看电影呀', stop=stop, original=True)
            self.reset_case()
        self._round7_history('我爸看电影从来不戴眼镜', original=True)
        self.reset_case()
        self._round7_history('去看电影呀', prefix='天一起', original=True)

    @staticmethod
    def _round8_input(rows, fmt):
        from sr.voice import import_bubbles
        if fmt == 'txt':
            return import_bubbles('\n'.join(b['speaker']+'：'+b['text'] for b in rows), fmt)
        if fmt == 'json':
            return import_bubbles(json.dumps(rows), fmt)
        return rows

    def _round8_check(self, stable, state='pending', reason=None):
        count = int(state == 'self')
        self._instance_check(stable, state, count)
        self.assertEqual(self.memory.voice_style(P)['samples'], dict(messages=count, chats=count))
        if reason:
            from sr.voice import scoped_mac
            tag = scoped_mac(self.store.db, P)('id/' + stable)
            proofs = [item['exclusion']['reason'] for row in self.store.db.execute(
                "SELECT content FROM sources WHERE kind='style-origin'")
                for item in json.loads(row[0])['items'] if item.get('stable') == tag and 'exclusion' in item]
            self.assertEqual(proofs, [reason])

    def _round8_edit(self, fmt, crop, reverse=False, remove=False):
        ref = self.delivered('今晚去看电影')
        word = '今儿去逛街'
        x = own(word, id='edited')
        rows = [self.anchor, x, dict(speaker='对方', text='可以')]
        b = self.save('b', rows)
        result = self.memory.feedback_record(P, b, ref, sent_reply=word, cards=[])
        self.assertEqual(result['result'], 'edited')
        self.memory.style_update(b, [word])
        self._round8_check('edited')
        extra = [x] if crop == 'narrow' else rows + [dict(speaker='对方', text='在哪儿')]
        delayed = crop == 'delay'
        c = self.save('c', self._round8_input(extra, fmt), submitted_on='2026-12-14' if delayed else DAY)
        self._round8_check('edited')
        if delayed:
            self.assertEqual(self.memory.style_update(c, [word])['status'], 'unknown_start')
            self._round8_check('edited')
            self.memory.style_update(c, [word], chat_date=DAY)
            self._round8_check('edited')
        for sid in ((b, c) if reverse else (c, b))*2:
            self.memory.style_update(sid, [word])
            self._round8_check('edited', reason='edited')
        if remove:
            self.memory.delete_source(ref)
            self._round8_check('edited')
            self.memory.delete_source(b)
            self.memory.style_update(c, [word])
            self._round8_check('edited', reason='edited')
            return
        self.memory.feedback_record(P, b, ref, result='unused', authored=True, sent_reply=word, cards=[])
        for sid in (c, b):
            self.memory.style_update(sid, [word])
            self._round8_check('edited', 'self')
            self.assertEqual(self.bodies(), [word])

    def _round8_tail(self, variant, tail, fmt='bubbles', delete=False):
        day = '2026-12-10'
        self.memory._delivery_day = lambda: day
        anchor = dict(speaker='对方', text='这是聊天起点')
        a = self.save('a', [anchor], submitted_on=day)
        prefix = '明天一起'
        replies = ['明天一起去看电影'] + ([prefix] if variant == 'both' else [])
        ref = self.memory.suggestion_record(P, replies, [], 'daily', 1, 'a', a)['source_id']
        if variant == 'versions':
            self.memory.suggestion_record(P, [prefix], [], 'daily', 1, 'a', a)
        left = own(prefix, id='left')
        b = self.save('b', [anchor, left], submitted_on=day)
        self.memory.style_update(b, [prefix])
        confirmed = variant != 'deleted'
        if confirmed:
            self.memory.feedback_record(P, b, ref, result='verbatim', sent_reply=prefix, cards=[])
        prior = 'ai-confirmed' if confirmed else 'ai-inferred'
        self._round8_check('left', prior)
        self.memory.suggestion_record(P, ['早安'], [], 'daily', 2, 'b', b)
        if delete or not confirmed:
            self.memory.delete_source(ref)
            self._round8_check('left', prior)
        right = own(tail, id='right')
        args = dict(submitted_on='2026-12-11', chat_date='2026-12-11')
        c = self.save('c', [left, right], **args)
        self.memory.style_update(c, [tail])
        self._round8_check('right', reason='remainder')
        narrow = self._round8_input([right, dict(speaker='对方', text='好啊')], fmt)
        n = self.save('n', narrow, **args)
        self._round8_check('right', reason='remainder')
        for sid in (n, c, n):
            self.memory.style_update(sid, [tail])
            self._round8_check('left', prior)
            self._round8_check('right', reason='remainder')

    def test_round8_H1_auto_edited(self):
        for crop, fmt in [('wide','bubbles'), ('narrow','bubbles'), ('delay','bubbles'),
                          ('wide','txt'), ('wide','json')]:
            with self.subTest(crop=crop, fmt=fmt):
                self._round8_edit(fmt, crop)
            self.reset_case()

    def test_round8_H1_prior_feedback_and_suspended_sample(self):
        ref = self.delivered('今晚去看电影')
        word = '今儿去逛街'
        x = own(word, id='edited')
        b = self.save('b', [self.anchor, x])
        self.memory.style_update(b, [word], ops=OP)
        self._round8_check('edited', 'self')
        self.memory.feedback_record(P, b, ref, sent_reply=word, cards=[])
        self._round8_check('edited')
        # Model a 7dce128 origin with only the located feedback and no proof field.
        from sr.integrity import canonical
        with self.store.write('person:' + P) as db:
            row = db.execute("SELECT id,content FROM sources WHERE kind='style-origin' "
                             "AND content LIKE '%feedback%'").fetchone()
            screen = json.loads(row['content'])
            self.assertEqual(screen['feedback']['result'], 'edited')
            screen['items'][-1].pop('exclusion', None)
            db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(screen), row['id']))
        c = self.save('crop', [x])
        self._round8_check('edited', reason='edited')
        self.memory.style_update(c, [word])
        self._round8_check('edited')
        self.memory.style_reset()
        self.memory.style_update(b, [word])
        self._round8_check('edited', reason='edited')
        self.memory.feedback_record(P, b, ref, result='unused', authored=True, sent_reply=word, cards=[])
        self.memory.style_update(b, [word])
        self._round8_check('edited', 'self')
        self.memory.delete_source(b)
        self._round8_check('edited', 'self')

    def test_round8_H1_write_guard(self):
        from unittest.mock import patch
        from sr.integrity import canonical
        word = '周五下午出去走走'
        self.delivered(word)
        chat = self.save('chat', [self.anchor, own(word, id='guard')])
        with self.store.write('person:' + P) as db:
            row = db.execute("SELECT id,content FROM sources WHERE kind='style-origin' "
                             "AND content LIKE '%ai-inferred%'").fetchone()
            screen = json.loads(row['content'])
            item = screen['items'][1]
            self.assertEqual(item['exclusion']['reason'], 'ai-inferred')
            item['state'] = 'self'
            db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(screen), row['id']))
        fake = dict(line=1, text=word, kind='self', instance=item['key'], day=item['day'])
        with patch.object(self.memory, '_classify_screen', return_value=(
                {1: (dict(line=2, kind='self', state='self'), fake)}, False)):
            self.memory.style_update(chat, [word], ops=OP)
        self.assertFalse(self.samples())
        self.assertFalse(self.memory.voice_style(P)['global'])

    def test_round8_H2_deleted_before_overlap(self):
        for tail in ('去看电影', '去看电影呀'):
            with self.subTest(tail=tail):
                self._round8_tail('deleted', tail)
            self.reset_case()

    def test_round8_H3_confirmed_prefix(self):
        for variant in ('versions', 'both'):
            with self.subTest(variant=variant):
                self._round8_tail(variant, '去看电影')
            self.reset_case()

    def test_round5_seeded_five_rules(self):
        rng = random.Random(8038960)
        for seed in range(16):
            ai = rng.choice(['明天一起去看电影', '放学以后去吃火锅', '下班记得去买水果'])
            cuts = sorted(rng.sample(range(1, len(ai)), rng.randint(1, 4)))
            pieces = [ai[a:b] for a, b in zip([0]+cuts, cuts+[len(ai)])]
            advance, remove, early = [rng.choice([True, False]) for _ in range(3)]
            reference = None
            for reverse in (False, True):
                with self.subTest(seed=seed, reverse=reverse):
                    def check(expected):
                        # Independent oracle from live inputs, including per-claim readiness.
                        self.assertCountEqual(self.bodies(), expected)
                        self.assertFalse(set(self.bodies()) & (set(pieces) | {ai, '禁用私语'}))
                        voice = self.memory.voice_style(P)
                        self.assertEqual(voice['samples'], dict(messages=len(set(expected)),
                                         chats=int('甲' in expected)+int('晴空万里' in expected)))
                        self.assertEqual(voice['global'], {'length':'短句'} if len(expected) == 5 else {})
                        return voice['samples'], voice['global'], sorted(self.bodies())

                    prior = list('甲乙丙丁')
                    a = self.save('A', list(map(own, prior)), submitted_on='2026-12-12', new_start=1)
                    self.memory.style_update(a, prior, ops=OP)
                    check(prior)
                    self.store.configure('global', {'style_learning': False}, 0)
                    off = self.save('off', [own('甲'), own('禁用私语')], new_start=1)
                    self.store.configure('global', {'style_learning': True}, 1)
                    self.memory.style_update(off, ['甲', '禁用私语'])
                    check(prior)
                    ref = self.delivered(ai)
                    hidden = self.save('hidden', [own('不确定位置')], new_start=1)
                    r = self.memory.style_update(hidden, ['不确定位置'])
                    self.assertEqual(r['messages'][0]['state'], 'pending')
                    check(prior)
                    rows = [own(w, id=str(i)) for i, w in enumerate(pieces)]
                    crop = self.save('crop', [self.anchor, rows[0]])
                    if early:
                        self.memory.style_update(crop, pieces[:1])
                        check(prior)
                    if advance:
                        later = self.memory.suggestion_record(P, ['早点休息'], [], 'daily', 2, 'crop', crop)
                        if remove:
                            self.memory.delete_source(ref)
                        ref = later['source_id']
                    wide = self.save('wide', [self.anchor, *rows, own('晴空万里')])
                    expected = prior[:]
                    for sid in ([wide, crop] if reverse else [crop, wide])*2:
                        words = pieces + ['晴空万里'] if sid == wide else pieces[:1]
                        self.memory.style_update(sid, words, ops=OP)
                        if sid == wide:
                            expected = prior + ['晴空万里']
                        check(expected)
                    self.memory.feedback_record(P, wide, ref, result='unused', sent_reply=pieces[-1], cards=[])
                    check(expected)
                    self.memory.delete_source(crop)
                    check(expected)
                    self.memory.delete_source(a)
                    result = check(['晴空万里'])
                    if reverse:
                        self.assertEqual(reference, result)
                    reference = result
                self.reset_case()

        # Continue the same seeded stream without changing any of the original draws.
        variants = list(itertools.product((False, True), repeat=4))
        rng.shuffle(variants)
        for same, gap, reverse, batch in variants:
            with self.subTest(same=same, gap=gap, reverse=reverse, batch=batch):
                self._dated_crop('ask' if not batch else rng.choice(['date', 'labels']), same, gap, reverse)
            self.reset_case()
            with self.subTest(authored_batch=batch, same=same, gap=gap, reverse=reverse):
                self._generated_authorship(DAY if same else '2026-12-14', batch, gap, reverse)
            self.reset_case()

        # Continue the fixed stream. Check raw physical rows as well as public counts.
        cases = list(itertools.product(('H1', 'H2'), (False, True), (False, True)))
        rng.shuffle(cases)
        for rule, reverse, remove in cases:
            with self.subTest(round7=rule, reverse=reverse, remove=remove):
                if rule == 'H1':
                    self._round7_overlap(reverse, rng.choice([True, False]), remove)
                else:
                    self._round7_history(rng.choice(['去看电影', '去看电影呀']), reverse=reverse,
                                         action='delete' if remove else 'narrow')
            self.reset_case()

        # Exercise each proof type on both import paths, with seeded retries and deletion.
        more = list(itertools.product(('H1', 'H2', 'H3'), ('txt', 'json'), (False, True)))
        rng.shuffle(more)
        for rule, fmt, remove in more:
            with self.subTest(round8=rule, fmt=fmt, remove=remove):
                if rule == 'H1':
                    self._round8_edit(fmt, rng.choice(['wide', 'narrow', 'delay']),
                                      rng.choice([True, False]), remove)
                else:
                    variant = 'deleted' if rule == 'H2' else rng.choice(['versions', 'both'])
                    self._round8_tail(variant, rng.choice(['去看电影', '去看电影呀']), fmt, remove)
            self.reset_case()

    def test_H3_delivery_clock_and_history_boundaries(self):
        for boundary in ('gap', 'speaker', 'none', 'undated'):
            with self.subTest(boundary=boundary):
                anchor = dict(speaker='对方', text='很久以前发的消息')
                a = self.save('a', [anchor], submitted_on='2026-12-10')
                self.memory.suggestion_record(P, ['一起去看电影'], [], 'daily', 1, 'a', a)
                self.memory._delivery_day = lambda: None if boundary == 'undated' else '2026-12-12'
                self.memory.suggestion_record(P, ['另外喝杯热茶'], [], 'daily', 1, 'a', a)
                self.memory._delivery_day = lambda: DAY
                anchor, _ = self.next_round()
                rows = list(map(own, '另外喝杯热茶'))
                if boundary == 'gap':
                    rows[3]['gap_before'] = True
                if boundary == 'speaker':
                    rows.insert(3, dict(speaker='对方', text='继续说'))
                c = self.save('c', [anchor, *rows, own('热茶加糖'), own('看电影呀')])
                self.memory.style_update(c, list('另外喝杯热茶') + ['热茶加糖', '看电影呀'])
                expected = list('另外喝杯热茶') if boundary in ('gap', 'speaker') else []
                if boundary != 'undated':
                    expected.append('热茶加糖')
                self.assertCountEqual(self.bodies(), expected)
            self.reset_case()

    def test_H5_date_conflicts(self):
        from sr.integrity import Error
        a = self.save('a', [label('昨天 20:00'), own('原话')], new_start=1)
        with self.assertRaisesRegex(Error, 'chat_date'):
            self.memory.style_update(a, ['原话'], chat_date=DAY)
        with self.assertRaisesRegex(Error, 'chat_date'):
            self.save('b', [label('昨天 20:00'), own('原话')], new_start=1, chat_date=DAY)
        self.assertFalse(self.bodies())
