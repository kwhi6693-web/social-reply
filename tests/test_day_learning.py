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
    setUp = old.VoiceLearningTests.setUp
    samples = old.VoiceLearningTests.samples
    _legacy_writer = old.VoiceLearningTests._legacy_writer

    def save(self, group, bubbles, **options):
        return self.memory.profile_update(P, dict(kind='chat', event_group=group, bubbles=bubbles, **options),
                                          [], self.store.revision('person:' + P))['source_id']

    def delivered(self, word):
        self.anchor = dict(speaker='对方', text='今晚忙不忙呀')
        sid = self.save('base', [self.anchor])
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
                self.assertEqual(self.bodies(), ['买票带伞'] if result == 'unused' else [])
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
                a = self.save('a', [own('我去买票')], submitted_on=day, new_start=1)
                self.memory.style_update(a, ['我去买票'])
                for suggestion in ('我去买票', '喝咖啡'):
                    self.memory.suggestion_record(P, [suggestion], [], 'daily', 1, 'a', a)
                anchor = dict(speaker='对方', text='请问明早有空吗')
                b = self.save('b', [anchor], submitted_on=day)
                self.memory.suggestion_record(P, ['游泳比赛'], [], 'daily', 2, 'b', b)
                words = ['买票带伞', '喝咖啡', '游泳健身', '风和日丽']
                c = self.save('c', [anchor, *map(own, words)], submitted_on=DAY)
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
                self.assertEqual(r.get('question'), '新对话从哪句开始')
                self.assertFalse(self.memory.style_update(a, ['新消息']).get('question'))
                self.assertFalse(self.bodies())
                r = self.memory.style_update(a, ['新消息'], new_start=1, chat_date=DAY)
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
                self.assertEqual(self.memory.voice_style(P)['samples'], dict(messages=6, chats=2))
                self.memory.delete_source(ids['c'])
                self.assertEqual(self.memory.voice_style(P)['samples'], dict(messages=4, chats=1))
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
                        m.style_update(ids[g], list('甲乙丙丁戊'), new_start=1, chat_date=DAY, ops=OP)
                    result = Runtime(store).context(P)['voice_style']
                    self.assertLessEqual(result['samples']['chats'], 1)
                    self.assertFalse(result['global'])
                    self.assertLessEqual(result['samples']['messages'], 3 if blocked else 5)
                    if not blocked:
                        self.assertEqual(result['samples'], dict(messages=5, chats=1))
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
        last = self.save('c', [left, own('去看电影呀')], submitted_on='2026-12-11')
        self.memory.style_update(last, ['去看电影呀'])
        self.assertFalse(self.bodies())

    def test_auto_edited_never_supplies_partial_evidence(self):
        ref = self.delivered('甲乙')
        sid = self.save('s', [self.anchor, own('甲丙')])
        r = self.memory.feedback_record(P, sid, ref, sent_reply='甲丙', cards=[])
        self.assertEqual(r['result'], 'edited')
        self.memory.style_update(sid, ['甲丙'])
        self.assertFalse(self.bodies())
