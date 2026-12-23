"""Behavior checks for storage continuity, scoped settings and dated context.

All data is synthetic; subprocess checks exercise the installed CLI and real SQLite.
"""
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from sr.integrity import Error, StorageBinding, Store
from sr.memory import Memory
from sr.knowledge import Knowledge
from sr.runtime import Runtime


class Experience(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.data = self.root / 'private'
        self.binding = self.root / 'state' / 'binding.json'
        self.store = Store(self.data, create=True)
        Knowledge(self.store).initialize()
        self.memory = Memory(self.store)
        self.memory.person('PERSON_A', ['甲'])
        self.memory.person('PERSON_B', ['乙'])

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def cli(self, command, request=None, data=False, binding=None):
        args = [sys.executable, '-B', str(ROOT / 'scripts' / 'social_reply.py'), '--binding', str(binding or self.binding)]
        if data:
            args += ['--data', str(self.data)]
        process = subprocess.run(args + [command], input=json.dumps(request or {}), encoding='utf-8', capture_output=True)
        self.assertTrue(process.stdout.strip(), process.stderr)
        return process.returncode, json.loads(process.stdout)

    def bind(self):
        code, value = self.cli('storage-bind', {'directory': str(self.data), 'confirmed': True, 'expected': 0})
        self.assertEqual(code, 0, value)
        return value['result']

    def claim(self, content, reason='preference', status='active'):
        source = self.memory.source('PERSON_A', 'chat', content)['source_id']
        result = self.memory.claim('PERSON_A', content, [source], 'statement', 'high', reason,
                                   self.store.revision('person:PERSON_A'), status=status)
        # Synthetic event time is deliberately fixed for reproducible calendar tests.
        self.store.db.execute('UPDATE claims SET updated_at=? WHERE id=?', ('2026-11-02T08:00:00+00:00', result['claim_id']))
        return result['claim_id']

    def test_import_preview_displays_confirmed_aliases_and_new_name(self):
        self.memory.person('PERSON_C')
        before = self.store.path.read_bytes()
        for person, request, expected in (
                ('PERSON_A', {}, '对象：甲（已有）'),
                ('PERSON_C', {}, '对象：PERSON_C（已有）'),
                ('PERSON_D', {'display_name': '虚构小林'}, '对象：虚构小林（新建）')):
            with self.subTest(person=person):
                req = dict(identifier=person, content='我：合成文本', self_speaker='我', **request)
                code, result = self.cli('import', req, data=True)
                self.assertEqual(code, 0, result)
                self.assertEqual(result['result']['summary'][0], expected)
                self.assertEqual(self.store.path.read_bytes(), before)
                if request:
                    preview = result['result']['preview']
                    code, changed = self.cli('import', dict(req, apply=True, preview=preview,
                                             display_name='另一个名字'), data=True)
                    self.assertEqual(code, 1, changed)
                    self.assertEqual(self.store.path.read_bytes(), before)
                    code, applied = self.cli('import', dict(req, apply=True, preview=preview), data=True)
                    self.assertEqual(code, 0, applied)

    def test_chatlab_legacy_json_keeps_identity_confirmation_and_refuses_legacy_jsonl(self):
        header = dict(chatlab={'version': '0.0.1', 'exportedAt': 1760000000},
                      meta={'name': '合成私聊', 'platform': 'qq', 'type': 'private'})
        messages = [
            dict(sender='A', accountName='我', timestamp=1760000000, type=0, content='对方的消息'),
            dict(sender='B', accountName='对方', timestamp=1760000001, type=0, content='用户的消息'),
        ]
        req = dict(identifier='PERSON_A', format='json', content=json.dumps(dict(header, messages=messages)))
        code, response = self.cli('import', req, data=True)
        self.assertEqual(code, 0, response)
        self.assertTrue(response['result']['needs_self_speaker'])
        req['self_speaker'] = 'B'
        code, response = self.cli('import', req, data=True)
        self.assertEqual(code, 0, response)
        code, imported = self.cli('import', dict(req, apply=True, preview=response['result']['preview']), data=True)
        self.assertEqual(code, 0, imported)
        self.assertEqual(imported['result']['samples'], 1)
        row = self.store.query('SELECT content FROM sources WHERE id=?',
                               (imported['result']['source_ids'][0],))[0]
        self.assertEqual([item['speaker'] for item in json.loads(row['content'])['bubbles']], ['对方', '我'])
        group = dict(header, meta=dict(header['meta'], type='group'), messages=messages)
        code, skipped = self.cli('import', dict(req, content=json.dumps(group)), data=True)
        self.assertEqual(code, 0, skipped)
        self.assertEqual(skipped['result']['sessions'], [])

    def test_chatlab_legacy_jsonl_requests_newer_reexport(self):
        header = dict(_type='header', chatlab={'version': '0.0.1'},
                      meta={'name': '合成私聊', 'type': 'private'})
        message = dict(_type='message', sender='A', timestamp=1760000000, type=0, content='合成消息')
        req = dict(identifier='PERSON_A', format='jsonl',
                   content=chr(10).join(map(json.dumps, [header, message])))
        before = self.store.path.read_bytes()
        code, response = self.cli('import', req, data=True)
        self.assertEqual(code, 1, response)
        self.assertIn('用新版 ChatLab 重新导出', response['message'])
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_import_chatlab_identity_preview_and_group_skip(self):
        stamp = 1760000000
        for format in ('json', 'jsonl'):
            for known in (False, True):
                with self.subTest(format=format, known=known):
                    meta = {'type': 'private', 'name': '虚构私聊'}
                    if known:
                        meta['ownerId'] = 'self-42'
                    header = {'chatlab': {'version': '0.0.2'}, 'meta': meta}
                    messages = [
                        {'sender': 'other-42', 'accountName': '我', 'timestamp': stamp,
                         'type': 0, 'content': '对方写的原创'},
                        {'sender': 'self-42', 'accountName': '对方', 'timestamp': stamp + 1,
                         'type': 0, 'content': '本人写的原创'},
                    ]
                    group = dict(header, meta={'type': 'group', 'name': '虚构群聊'})
                    if format == 'json':
                        content = json.dumps([dict(group, messages=messages), dict(header, messages=messages)])
                    else:
                        content = '\n'.join(map(json.dumps, [dict(group, _type='header'),
                            *[dict(x, _type='message') for x in messages],
                            dict(header, _type='header'), *[dict(x, _type='message') for x in messages]]))
                    identifier = 'LAB_' + format.upper() + ('_OWNER' if known else '_CONFIRMED')
                    req = dict(identifier=identifier, content=content, format=format)
                    before = self.store.path.read_bytes()
                    code, raw = self.cli('import', req, data=True)
                    self.assertEqual(code, 0, raw)
                    self.assertEqual(before, self.store.path.read_bytes())
                    if not known:
                        self.assertTrue(raw['result']['needs_self_speaker'])
                        code, rejected = self.cli('import', dict(req, apply=True), data=True)
                        self.assertEqual(code, 1, rejected)
                        self.assertEqual(before, self.store.path.read_bytes())
                        req['self_speaker'] = 'self-42'
                        code, raw = self.cli('import', req, data=True)
                        self.assertEqual(code, 0, raw)
                    self.assertEqual(raw['result']['messages'], 2)
                    self.assertTrue(raw['result']['warnings'])
                    code, outcome = self.cli('import', dict(req, apply=True, preview=raw['result']['preview']), data=True)
                    self.assertEqual(code, 0, outcome)
                    self.assertEqual(outcome['result']['samples'], 1)
                    source_id = outcome['result']['source_ids'][0]
                    payload = self.store.query('SELECT content FROM sources WHERE id=?', (source_id,))[0]['content']
                    self.assertEqual([bubble['speaker'] for bubble in json.loads(payload)['bubbles']], ['对方', '我'])

    def test_import_uses_stricter_learning_state_in_both_directions(self):
        for index, preview_open in enumerate((False, True)):
            with self.subTest(preview_open=preview_open):
                word = f'关闭期间说过的话{index}'
                req = dict(identifier='PERSON_A', content=f'我：{word}\n对方：了解', self_speaker='我')
                self.store.configure('global', {'style_learning': preview_open}, self.store.revision('config:global'))
                code, result = self.cli('import', req, data=True)
                self.assertEqual(code, 0, result)
                self.store.configure('global', {'style_learning': not preview_open}, self.store.revision('config:global'))
                code, applied = self.cli('import', dict(req, apply=True, preview=result['result']['preview']), data=True)
                self.assertEqual(code, 0, applied)
                self.assertEqual(applied['result']['samples'], 0)
                self.store.configure('global', {'style_learning': True}, self.store.revision('config:global'))
                self.memory.style_reset()
                self.assertIn(word, self.memory._off_words(self.store.db, 'PERSON_A'))
                cid = self.memory.profile_update('PERSON_A', dict(kind='chat', event_group=f'实时{index}',
                    bubbles=[dict(speaker='我', text=word)]), [], self.store.revision('person:PERSON_A'))['source_id']
                receipt = self.memory.style_update(cid, [word], groups=[{'bubbles': [1], 'adoption': 'own'}])
                self.assertFalse(receipt['messages'][0]['learnable'])

    def test_import_attachments_delete_only_managed_copies(self):
        small = self.root / 'synthetic.txt'
        small.write_text('合成附件', encoding='utf-8')
        large = self.root / 'oversize.dat'
        with large.open('wb') as fp:
            fp.truncate(300 * 1024**2)
        for index, person in enumerate(('PERSON_A', 'PERSON_B')):
            req = dict(identifier=person, content=f'我：虚构文本{index}\n对方：已收到', self_speaker='我',
                       attachments={'1': str(small), '2': str(large)})
            code, raw = self.cli('import', req, data=True)
            self.assertEqual(code, 0, raw)
            managed = self.data / 'import-attachments'
            self.assertFalse(managed.exists() and any(managed.iterdir()))
            code, hit = self.cli('import', dict(req, apply=True, preview=raw['result']['preview']), data=True)
            self.assertEqual(code, 0, hit)
            self.assertEqual(hit['result']['skipped_attachments'], ['2'])
            source = hit['result']['source_ids'][0]
            self.assertEqual([p.read_bytes() for p in (managed / source).iterdir()], [small.read_bytes()])
            self.memory.style_reset()
            self.assertTrue((managed / source).exists())
            if index == 0:
                self.memory.delete_source(source)
            else:
                self.memory.delete_person(person, self.store.revision('person:' + person))
            self.assertFalse((managed / source).exists())
            self.assertFalse(self.store.query('SELECT id FROM sources WHERE id=?', (source,)))
            self.assertTrue(small.is_file())
            self.assertEqual(large.stat().st_size, 300 * 1024**2)

    def test_import_keeps_live_feedback_and_accepts_more_than_five_claims(self):
        origin = self.memory.source('PERSON_A', 'chat', '对方：下午有空吗', event_group='实时上轮')['source_id']
        suggestion = self.memory.suggestion_record('PERSON_A', ['四点见'], ['V22'], 'daily', 1,
                                                   '实时上轮', origin)['source_id']
        ops = [dict(content=f'[偏好] 合成证据{i}', evidence_type='fact', confidence='medium',
                    reason='preference') for i in range(6)]
        req = dict(identifier='PERSON_A', content='我：四点见\n对方：那就四点',
                   self_speaker='我', claims={'undated': ops})
        code, before = self.cli('import', req, data=True)
        self.assertEqual(code, 0, before)
        code, applied = self.cli('import', dict(req, apply=True, preview=before['result']['preview']), data=True)
        self.assertEqual(code, 0, applied)
        self.assertEqual(applied['result']['samples'], 0)
        self.assertEqual(len(self.memory.profile('PERSON_A')['claims']), 6)
        sent = self.memory.source('PERSON_A', 'chat', '我：四点见', event_group='实时补充')['source_id']
        result = self.memory.feedback_record('PERSON_A', sent, suggestion, sent_reply='四点见',
                                             category='接住展开', reaction='对方确认')
        self.assertTrue(result['recorded'])
        self.assertEqual(result['cards'], ['V22'])

    def test_import_counts_distinct_undated_batches_and_keeps_retries_idempotent(self):
        def call(command, request):
            code, response = self.cli(command, request, data=True)
            self.assertEqual(code, 0, response)
            return response['result']

        identifier = 'PERSON_A'
        batches = ('我：先烤蛋糕\n我：晾凉蛋糕\n我：加上奶油',
                   '我：去山里走走\n我：带上登山杖')
        requests = [dict(identifier=identifier, self_speaker='我', content=batch) for batch in batches]
        confirms = []
        for request, expected_count in zip(requests, (3, 2)):
            preview = call('import', request)
            self.assertEqual(preview['messages'], expected_count)
            confirm = dict(request, apply=True, preview=preview['preview'])
            result = call('import', confirm)
            self.assertEqual(len(result['source_ids']), 1)
            self.assertEqual(result['samples'], expected_count)
            confirms.append(confirm)

        def assert_ready():
            style = call('context', {'identifier': identifier})['voice_style']
            expected = {'chats': 2, 'messages': 5}
            self.assertEqual(style['samples'], expected)
            self.assertEqual(style['tuning_samples'], expected)
            self.assertTrue(style['ready'])
            self.assertTrue(style['tuning_ready'])

        assert_ready()
        for request, confirm in zip(requests, confirms):
            for retry in (confirm, dict(request, apply=True, preview=call('import', request)['preview'])):
                result = call('import', retry)
                self.assertEqual(result['source_ids'], [])
                self.assertEqual(result['samples'], 0)
        assert_ready()

        repeated = dict(identifier='PERSON_B', self_speaker='我',
                        content='我：先读说明\n我：先读说明\n我：先读说明\n我：再做笔记')
        preview = call('import', repeated)
        self.assertEqual(preview['messages'], 2)
        result = call('import', dict(repeated, apply=True, preview=preview['preview']))
        self.assertEqual(result['samples'], 2)
        stats = call('context', {'identifier': 'PERSON_B'})['voice_style']['tuning_samples']
        self.assertEqual(stats, {'chats': 1, 'messages': 2})

    def test_import_text_continuations_share_parser_across_formats(self):
        for kind in ('text', 'txt', 'md'):
            with self.subTest(kind=kind):
                identifier = 'TEXT_' + kind.upper()
                raw = '我：先做蛋糕\n  加一层奶油\n\n最后放水果\n对方：我会带盘子\n晚些到'
                request = dict(identifier=identifier, self_speaker='我')
                if kind == 'text':
                    request['content'] = raw
                else:
                    local = self.root / ('synthetic.' + kind)
                    local.write_text(raw, encoding='utf-8')
                    request['path'] = str(local)
                code, preview = self.cli('import', request, data=True)
                self.assertEqual(code, 0, preview)
                self.assertEqual(preview['result']['messages'], 2)
                code, result = self.cli('import', dict(request, apply=True,
                                        preview=preview['result']['preview']), data=True)
                self.assertEqual(code, 0, result)
                source = result['result']['source_ids'][0]
                row = self.store.query('SELECT content FROM sources WHERE id=?', (source,))[0]
                bubbles = json.loads(row['content'])['bubbles']
                self.assertEqual([(b['speaker'], b['text']) for b in bubbles], [
                    ('我', '先做蛋糕\n  加一层奶油\n\n最后放水果'), ('对方', '我会带盘子\n晚些到'),
                ])
                invalid = '首行无标签\n我：下一条'
                if kind == 'text':
                    request['content'] = invalid
                else:
                    local.write_text(invalid, encoding='utf-8')
                code, error = self.cli('import', request, data=True)
                self.assertEqual(code, 1, error)

    def test_import_csv_accepts_common_dates_and_iso_timestamps(self):
        for index, (value, expected) in enumerate((
                ('2026/03/04 09:05', '2026-03-04T09:05:00+00:00'),
                ('2026/03/04 09:05:06', '2026-03-04T09:05:06+00:00'),
                ('2026-03-04 09:05', '2026-03-04T09:05:00+00:00'),
                ('2026-03-04 09:05:06', '2026-03-04T09:05:06+00:00'),
                ('2026-03-04T09:05:06+08:00', '2026-03-04T01:05:06+00:00'))):
            with self.subTest(value=value):
                req = dict(identifier=f'CSV_{index}', format='csv', self_speaker='我',
                           content=f'时间,说话人,内容\n{value},我,虚构记录', utc_offset='+00:00')
                code, preview = self.cli('import', req, data=True)
                self.assertEqual(code, 0, preview)
                code, result = self.cli('import', dict(req, apply=True, preview=preview['result']['preview']), data=True)
                self.assertEqual(code, 0, result)
                source = result['result']['source_ids'][0]
                row = self.store.query('SELECT content FROM sources WHERE id=?', (source,))[0]
                self.assertEqual(json.loads(row['content'])['bubbles'][0]['timestamp'], expected)

    def checked_cli(self, command, request):
        code, result = self.cli(command, request, data=True)
        self.assertEqual(code, 0, result)
        return result['result']

    def import_with_preview(self, request):
        result = self.checked_cli('import', request)
        applied = self.checked_cli('import', dict(request, apply=True, preview=result['preview']))
        return result, applied

    def test_import_local_04_boundary_and_summary(self):
        cases = (
            ('07:50', '08:10', ('2026-12-10',), '2026-12-10 至 2026-12-10'),
            ('23:50', '11 00:20', ('2026-12-10',), '2026-12-10 至 2026-12-11'),
            ('03:59', '04:00', ('2026-12-09', '2026-12-10'), '2026-12-10 至 2026-12-10'),
            ('20:00', '11 07:00', ('2026-12-10', '2026-12-11'), '2026-12-10 至 2026-12-11'),
        )
        with patch.dict(os.environ, {'TZ': 'UTC'}):
            for n, (start, end, days, summary) in enumerate(cases):
                with self.subTest(start=start, end=end):
                    times = [f'10 {start}', end if ' ' in end else f'10 {end}']
                    rows = [dict(sender='self', timestamp=datetime.fromisoformat(f'2026-12-{stamp}+08:00').timestamp(),
                                 type=0, content=f'原创合成消息{n}-{i}') for i, stamp in enumerate(times)]
                    document = dict(chatlab={'version': '0.0.2'}, messages=rows,
                                    meta={'name': '合成', 'type': 'private', 'ownerId': 'self'})
                    request = dict(identifier=f'DATE_{n}', format='json', content=json.dumps(document),
                                   utc_offset='+08:00')
                    preview, applied = self.import_with_preview(request)
                    self.assertIn(f'时间：{summary}（UTC+08:00）', preview['summary'])
                    groups = [self.store.db.execute('SELECT event_group FROM sources WHERE id=?', (source,)).fetchone()[0]
                              for source in applied['source_ids']]
                    self.assertEqual(groups, [f'import:{day}' for day in days])
                    code, bad = self.cli('import', dict(request, utc_offset='+00:00', apply=True,
                                                        preview=preview['preview']), data=True)
                    self.assertNotEqual(code, 0, bad)

    def test_import_changed_offset_keeps_original_message_and_chat_count(self):
        request = dict(identifier='PERSON_A', format='csv', self_speaker='我', utc_offset='+08:00',
                       content='2026-12-10 03:59,我,先整理合成记录\n2026-12-10 04:00,我,再填一条虚构记录')
        _, first = self.import_with_preview(request)
        self.assertEqual(len(first['source_ids']), 2)
        before = self.checked_cli('context', {'identifier': 'PERSON_A'})['voice_style']['samples']
        request['utc_offset'] = '+00:00'
        _, second = self.import_with_preview(request)
        self.assertEqual(second['source_ids'], [])
        self.assertEqual(self.checked_cli('context', {'identifier': 'PERSON_A'})['voice_style']['samples'], before)

    def test_import_text_layouts_and_header_reporting(self):
        cases = (
            ('小林 2026/12/1 9:05\n第一行\n保留后续\n小夏 2026/12/1 9:06\n回复', 'txt', True),
            ('2026-12-1 9:05 小林(10001)\n第一行\n保留后续\n2026-12-1 9:06 小夏(10002)\n回复', 'md', True),
            ('[2026-12-1 9:05] 小林：第一行\n保留后续\n2026-12-1 9:06 小夏：回复', 'text', True),
            ('小林：第一行\n保留后续\n小夏：回复', 'text', False),
        )
        for n, (body, format, timed) in enumerate(cases):
            with self.subTest(format=format, timed=timed):
                sender = 'qq:10001' if n == 1 else '小林'
                request = dict(identifier=f'FORMAT_{n}', format=format, self_speaker=sender, utc_offset='+00:00', nickname_confirmed=True)
                content = f'聊天记录\n====\n{body}'
                if n in (0, 1):
                    path = self.root / f'synthetic.{format}'
                    path.write_bytes(content.encode('gbk'))
                    request['path'] = str(path)
                else:
                    request['content'] = content
                preview, result = self.import_with_preview(request)
                self.assertTrue(any('2 行' in warning for warning in preview['warnings']))
                row = self.store.db.execute('SELECT content FROM sources WHERE id=?', (result['source_ids'][0],)).fetchone()
                messages = json.loads(row[0])['bubbles']
                self.assertEqual([(m['speaker'], m['text']) for m in messages],
                                 [('我', '第一行\n保留后续'), ('对方', '回复')])
                self.assertEqual(messages[0].get('timestamp'), '2026-12-01T09:05:00+00:00' if timed else None)
        request = dict(identifier='PERSON_A', content='聊天记录\n2026-12-40 9:05 小林：正文', self_speaker='小林')
        code, result = self.cli('import', request, data=True)
        self.assertEqual(code, 1, result)
        self.assertIn('第 2 行', result['message'])
        self.assertIn('请', result['message'])

    def test_import_custom_json_fields_and_gbk_csv(self):
        fields = dict(messages='payload.rows', time='when', speaker='who', content='body')
        document = {'payload': {'rows': [{'when': '2026/12/1 9:05', 'who': '我', 'body': '合成记录'}]}}
        request = dict(identifier='PERSON_A', content=json.dumps(document), format='json',
                       self_speaker='我', utc_offset='+00:00', fields=fields)
        _, out = self.import_with_preview(request)
        self.assertEqual(out['samples'], 1)
        code, bad = self.cli('import', dict(request, fields=dict(fields, content='不存在')), data=True)
        self.assertEqual(code, 1, bad)
        self.assertIn('第 1 条', bad['message'])
        self.assertIn('字段', bad['message'])
        path = self.root / 'synthetic.csv'
        path.write_bytes('时间,说话人,内容\n2026/12/1 9:05,我,另一条合成记录'.encode('gbk'))
        _, out = self.import_with_preview(dict(identifier='PERSON_B', path=str(path), self_speaker='我',
                                              utc_offset='+00:00'))
        row = self.store.db.execute('SELECT content FROM sources WHERE id=?', (out['source_ids'][0],)).fetchone()
        self.assertEqual(json.loads(row[0])['bubbles'][0]['timestamp'], '2026-12-01T09:05:00+00:00')

    def test_import_untimed_third_label_preserves_body_or_asks(self):
        request = dict(identifier='PERSON_A', self_speaker='我',
                       content='我：确认地点\n地点: 人民广场\n对方：好的')
        preview, applied = self.import_with_preview(request)
        self.assertEqual(preview['body_labels'], ['地点'])
        row = self.store.db.execute('SELECT content FROM sources WHERE id=?', (applied['source_ids'][0],)).fetchone()
        self.assertEqual(json.loads(row[0])['bubbles'][0]['text'], '确认地点\n地点: 人民广场')
        request['content'] = '我：确认地点\n地点：公园\n地点：广场\n地点：车站\n对方：好的'
        before = self.store.path.read_bytes()
        prompt = self.checked_cli('import', request)
        self.assertTrue(prompt['needs_speaker_confirmation'])
        self.assertEqual({s['name']: s['count'] for s in prompt['participants']}, {'我': 1, '地点': 3, '对方': 1})
        self.assertEqual(self.store.path.read_bytes(), before)
        _, applied = self.import_with_preview(dict(request, speaker_roles={'地点': '正文'}))
        self.assertEqual(len(applied['source_ids']), 1)

    def test_import_timed_group_confirmation_is_read_only(self):
        request = dict(identifier='PERSON_A', format='csv', self_speaker='我',
                       content='\n'.join(f'2026-12-10 09:0{i},{name},合成记录{i}'
                                         for i, name in enumerate(('我', '甲', '第三'))))
        before = self.store.path.read_bytes()
        prompt = self.checked_cli('import', request)
        self.assertTrue(prompt['needs_speaker_confirmation'])
        self.assertTrue(all(s['example'] for s in prompt['participants']))
        for invalid in (dict(request, group_chat=True),
                        dict(request, content=request['content']+'\n2026-12-10 09:09,第四,多一个人')):
            code, result = self.cli('import', invalid, data=True)
            self.assertEqual(code, 1, result)
            self.assertIn('群聊', result['message'])
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_import_same_person_rename_and_collision_confirmation(self):
        self.memory.person('CONTACT_1', ['小林'])
        self.memory.person('CONTACT_2', ['别名已用'])
        request = dict(identifier='CONTACT_1', self_speaker='我', content='我：先出发\n林林：现在见')
        before = self.store.path.read_bytes()
        prompt = self.checked_cli('import', request)
        self.assertTrue(prompt['needs_nickname_confirmation'])
        self.assertIn('还是', prompt['question'])
        self.assertEqual(self.store.path.read_bytes(), before)
        _, result = self.import_with_preview(dict(request, nickname_confirmed=True))
        self.assertEqual(len(result['source_ids']), 1)
        self.assertEqual(self.memory.profile('CONTACT_1')['aliases'], ['小林', '林林'])

        timed = dict(request, format='csv', content='2026-12-10 09:00,我,合成第一句\n'
                    '2026-12-10 09:01,小林,较早的昵称\n2026-12-10 09:02,林林,现在的昵称')
        before = self.store.path.read_bytes()
        self.assertTrue(self.checked_cli('import', timed)['needs_speaker_confirmation'])
        self.assertEqual(self.store.path.read_bytes(), before)
        _, result = self.import_with_preview(dict(timed, nickname_confirmed=True, speaker_roles={'林林': '对方'}))
        row = self.store.db.execute('SELECT content FROM sources WHERE id=?', (result['source_ids'][0],)).fetchone()
        self.assertEqual([m['speaker'] for m in json.loads(row[0])['bubbles']], ['我', '对方', '对方'])

        collision = dict(request, content='我：先出发\n别名已用：还在等')
        before = self.store.path.read_bytes()
        prompt = self.checked_cli('import', collision)
        self.assertTrue(prompt['needs_nickname_confirmation'])
        self.assertEqual(prompt['conflicts'], ['别名已用'])
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_import_generic_and_shared_nicknames_keep_contacts_separate(self):
        for identifier in ('PERSON_A', 'PERSON_B'):
            preview, _ = self.import_with_preview(dict(identifier=identifier, self_speaker='我',
                                                       content=f'我：合成消息{identifier}\n对方：虚构回复'))
            self.assertFalse(preview.get('needs_nickname_confirmation', False))
        self.assertEqual(self.memory.resolve('我')['matches'], [])
        self.assertEqual(self.memory.resolve('对方')['matches'], [])
        for identifier in ('CONTACT_1', 'CONTACT_2'):
            request = dict(identifier=identifier, self_speaker='我',
                           content=f'我：分别发的消息{identifier}\n小林：回复给{identifier}')
            if identifier == 'CONTACT_2':
                before = self.store.path.read_bytes()
                self.assertTrue(self.checked_cli('import', request)['needs_nickname_confirmation'])
                self.assertEqual(self.store.path.read_bytes(), before)
            _, result = self.import_with_preview(dict(request, nickname_confirmed=True))
            row = self.store.db.execute('SELECT person_id,content FROM sources WHERE id=?',
                                        (result['source_ids'][0],)).fetchone()
            self.assertEqual(row['person_id'], identifier)
            self.assertIn(f'回复给{identifier}', row['content'])
        self.assertEqual(self.memory.resolve('小林')['matches'], ['CONTACT_1', 'CONTACT_2'])

    def test_import_qq_account_rename_and_chatlab_nickname_picker(self):
        request = dict(identifier='CONTACT_1', self_speaker='小夏', content=(
            '2026-12-1 9:05 小夏(10001)\n本人一条\n2026-12-1 9:06 小林(10002)\n对方先发\n'
            '2026-12-1 9:07 林林(10002)\n对方改名再发'))
        _, result = self.import_with_preview(request)
        self.assertEqual(len(result['source_ids']), 1)
        self.assertEqual(set(self.memory.profile('CONTACT_1')['aliases']), {'小林', '林林'})
        self.assertEqual(self.memory.profile('SELF')['aliases'], ['小夏'])

        messages = [dict(sender=sender, accountName=name, timestamp=1797000000 + n, type=0,
                         content=f'虚构测试内容{n}')
                    for n, (sender, name) in enumerate((('internal-self', '小夏'), ('internal-peer', '小周')))]
        doc = dict(chatlab={'version': '0.0.2'}, messages=messages, meta={'name': '合成', 'type': 'private'})
        pending = self.checked_cli('import', dict(identifier='CONTACT_2', content=json.dumps(doc), format='json'))
        # SELF's confirmed nickname resolves which side is the user; another account with no match must ask.
        self.assertIn('preview', pending)
        doc['messages'][0]['accountName'] = '另一个名字'
        pending = self.checked_cli('import', dict(identifier='CONTACT_2', content=json.dumps(doc), format='json'))
        self.assertTrue(pending['needs_self_speaker'])
        self.assertNotIn('internal-', json.dumps(pending))
        self.assertEqual(set(pending['speakers']), {'另一个名字', '小周'})

    def test_import_immediately_uses_style_and_acks_first_notice(self):
        old_words = '2026-07-01 10:00,我,九十天外的合成文字'
        rows = [old_words] + [f'2026-12-{day} 09:0{i},我,本人虚构的消息 {day}-{i}'
                              for day in range(9, 12) for i in range(3)]
        request = dict(identifier='PERSON_A', format='csv', self_speaker='我', utc_offset='+08:00',
                       content='\n'.join(rows), include_messages=True,
                       style_ops=[{'content': '[风格:句长] 常用短句描述安排'}])
        before = self.store.path.read_bytes()
        preview = self.checked_cli('import', request)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(len(preview['preview_messages']), 9)
        self.assertNotIn(old_words, json.dumps(preview['preview_messages'], ensure_ascii=False))
        self.assertIn('风格：常用短句描述安排', preview['summary'])
        self.assertEqual([p['day'] for p in preview['preview_messages']], ['2026-12-09'] * 3 +
                         ['2026-12-10'] * 3 + ['2026-12-11'] * 3)
        applied = self.checked_cli('import', dict(request, apply=True, preview=preview['preview']))
        self.assertEqual(applied['samples'], 9)
        self.assertTrue(applied['show_notice'])
        style = self.checked_cli('context', {'identifier': 'PERSON_A'})['voice_style']
        self.assertEqual(style['samples'], {'chats': 3, 'messages': 9})
        self.assertEqual(style['global']['length'], '常用短句描述安排')
        self.assertTrue(self.checked_cli('style-notice-ack', {})['notice_shown'])
        repeated, retried = self.import_with_preview(request)
        self.assertEqual(repeated['preview_messages'], [])
        self.assertEqual(retried['samples'], 0)
        self.assertFalse(retried['show_notice'])
        self.assertEqual(self.checked_cli('context', {'identifier': 'PERSON_A'})['voice_style']['samples'],
                         {'chats': 3, 'messages': 9})

        small = dict(request, content='2026-12-12 09:05,我,只添一条本人原话', style_ops=[
            {'content': '[风格:句长] 全部改用长句'}])
        preview, applied = self.import_with_preview(small)
        self.assertIn('样本不够，风格描述这次不更新', preview['summary'])
        self.assertEqual(applied['samples'], 1)
        self.assertFalse(applied['show_notice'])
        self.assertEqual(self.checked_cli('context', {'identifier': 'PERSON_A'})['voice_style']['global']['length'],
                         '常用短句描述安排')

    def test_safety_cleanup_leaves_no_style_sample_or_archive(self):
        kinds = "SELECT kind FROM sources WHERE kind IN ('style-sample','style-archive')"
        cases = (({}, '合成原话甲', ['style-archive']), ({'delete_samples': True}, '合成原话乙', []))
        for options, words, left in cases:
            with self.subTest(options=options):
                bubbles = [{'speaker': '对方', 'text': '合成来话'}, {'speaker': '我', 'text': words}]
                chat = self.checked_cli('profile-update', dict(
                    identifier='PERSON_A', expected=self.store.revision('person:PERSON_A'), ops=[],
                    source=dict(kind='chat', event_group=words, bubbles=bubbles)))['source_id']
                self.checked_cli('style-update', {'chat_source_id': chat, 'messages': [words],
                                                  'groups': [{'bubbles': [2], 'adoption': 'own'}]})
                self.assertEqual([row['kind'] for row in self.store.query(kinds)], ['style-sample'])
                receipt = self.checked_cli('source-delete', dict(options, source_id=chat))
                self.assertIs(receipt['source_deleted'], True)
                self.assertEqual([row['kind'] for row in self.store.query(kinds)], left)
                self.checked_cli('style-reset', {})

    def test_import_learning_off_keeps_profile_without_style_or_notice(self):
        self.store.configure('global', {'style_learning': False}, self.store.revision('config:global'))
        claim = dict(content='[偏好] 合成记录中对方提到散步', evidence_type='fact', confidence='medium',
                     reason='preference')
        request = dict(identifier='PERSON_A', self_speaker='我', content='我：先做合成测试\n对方：我喜欢散步',
                       style_ops=[{'content': '[风格:句长] 合成的短句'}], claims={'undated': [claim]})
        preview, applied = self.import_with_preview(request)
        self.assertIn('风格：暂无', preview['summary'])
        self.assertEqual(applied['samples'], 0)
        self.assertFalse(applied['show_notice'])
        self.assertEqual(self.memory.profile('PERSON_A')['claims'][0]['content'], claim['content'])
        style = self.checked_cli('context', {'identifier': 'PERSON_A'})['voice_style']
        self.assertEqual(style['global'], {})
        self.assertFalse(style['notice_pending'])
        self.assertIn('先做合成测试', self.memory._off_words(self.store.db, 'PERSON_A'))

    def test_import_fixed_timed_text_format_preserves_body_matrix(self):
        def transcript(fmt, body):
            stamps = ('[2026/12/12 19:00]', '2026-12-12 19:05')
            if fmt == 'a':
                return f'我 {stamps[0]}\n{body}\n对方 {stamps[1]}\n收到'
            if fmt == 'b':
                return f'{stamps[0]} 我\n{body}\n{stamps[1]} 对方\n收到'
            return f'{stamps[0]} 我：{body}\n{stamps[1]} 对方：收到'

        examples = {
            'all': '地点：人民广场\n时间：八点\nhttps://example.invalid/path',
            'colon': '提醒：明天带伞',
            'link': 'https://example.invalid/path',
            'date': '2026-12-12 下午',
            'empty_line': '开头\n\n  保留缩进',
            'multiline': '开头\n  第二行\n第三行  ',
        }
        for fmt in 'abc':
            clock_line = '见面 2026/12/12 19:00' if fmt == 'c' else '见面 2026/12/12 19:00 再确认'
            for name, body in dict(examples, clock_in_body=f'开头\n{clock_line}').items():
                with self.subTest(format=fmt, body=name):
                    req = dict(identifier=f'BODY_{fmt.upper()}_{name.upper()}', self_speaker='我',
                               content=transcript(fmt, body), utc_offset='+08:00', include_messages=True)
                    preview, applied = self.import_with_preview(req)
                    self.assertEqual(preview['body_labels'], [])
                    expected = [('我', body), ('对方', '收到')]
                    self.assertEqual([(m['speaker'], m['text']) for m in preview['preview_messages']], expected)
                    self.assertEqual(len(applied['source_ids']), 1)
                    row = self.store.db.execute('SELECT content FROM sources WHERE id=?',
                                                (applied['source_ids'][0],)).fetchone()
                    self.assertEqual([(m['speaker'], m['text']) for m in json.loads(row[0])['bubbles']], expected)

    def test_import_text_real_group_with_colon_body_is_read_only(self):
        content = ('2026/12/12 19:00 我\n地点：人民广场\n'
                   '[2026-12-12 19:01] 小林\n时间：八点\n'
                   '2026-12-12 19:02 林林\n链接：https://example.invalid/')
        req = dict(identifier='PERSON_A', content=content, self_speaker='我')
        before = self.store.path.read_bytes()
        pending = self.checked_cli('import', req)
        self.assertTrue(pending['needs_speaker_confirmation'])
        self.assertEqual({p['name']: p['count'] for p in pending['participants']}, {'我': 1, '小林': 1, '林林': 1})
        for bad in (dict(req, group_chat=True),
                    dict(req, content=content+'\n2026-12-12 19:03 第四人\n备注：另一条')):
            code, result = self.cli('import', bad, data=True)
            self.assertEqual(code, 1, result)
            self.assertIn('群聊', result['message'])
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_import_text_empty_headers_and_untimed_format_boundaries(self):
        req = dict(identifier='PERSON_A', self_speaker='我', utc_offset='+08:00', include_messages=True,
                   content='我 2026-12-12 19:00\n虚构第一句\n空头 2026-12-12 19:01\n\n对方 2026-12-12 19:02\n收到')
        preview, applied = self.import_with_preview(req)
        self.assertTrue(any('1 条' in w and '第 3 行' in w for w in preview['warnings']), preview)
        self.assertEqual([m['index'] for m in preview['preview_messages']], [1, 3])
        self.assertEqual(len(applied['source_ids']), 1)
        req['content'] = '我：虚构第一句\n2026-12-12 下午\n对方：收到'
        preview, _ = self.import_with_preview(req)
        self.assertEqual(preview['preview_messages'][0]['text'], '虚构第一句\n2026-12-12 下午')
        self.assertFalse(any(line.startswith('时间：') for line in preview['summary']))
        empty = self.checked_cli('import', dict(req, content='我 2026-12-12 19:00\n对方 2026-12-12 19:01'))
        self.assertEqual(empty['messages'], 0)
        self.assertTrue(any('2 条' in w and '第 1 行' in w and '第 2 行' in w for w in empty['warnings']))
        req['content'] = '我：约在 2026-12-12 19:00\n对方：收到，正文保留空格  '
        before = self.store.path.read_bytes()
        preview = self.checked_cli('import', req)
        code, rejected = self.cli('import', dict(req, content=req['content'].rstrip(), apply=True,
                                               preview=preview['preview']), data=True)
        self.assertEqual(code, 1, rejected)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(preview['preview_messages'][0]['text'], '约在 2026-12-12 19:00')
        for transcript in (
            '我：虚构第一句\n2026-12-12 19:00 对方：收到',
            '我 2026-12-12 19:00\n虚构第一句\n对方 2026-12-40 9:05\n收到',
        ):
            code, result = self.cli('import', dict(req, content=transcript), data=True)
            self.assertEqual(code, 1, result)
            self.assertIn('第 3 行' if '12-40' in transcript else '第 2 行', result['message'])

    def test_import_other_json_root_and_unix_time_and_optional_content(self):
        attachment = self.root / 'synthetic.attachment'
        attachment.write_text('虚构附件内容', encoding='utf-8')
        fields = dict(messages='$', time='when', speaker='who', content='body')
        rows = [
            dict(when=1797073200, who='我', body='合成原话'),
            dict(when=1797073201000, who='对方', body=None),
            dict(when='1797073202', who='忽略标签', body=''),
            dict(when='1797073203000', who='也略过', body={'type': 'image'}),
            dict(when='1797073204', who='我', body='另一条原话'),
        ]
        req = dict(identifier='PERSON_A', self_speaker='我', format='json', utc_offset='+00:00',
                   fields=fields, include_messages=True, attachments={'2': str(attachment)},
                   content=json.dumps(rows))
        before = self.store.path.read_bytes()
        preview = self.checked_cli('import', req)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertTrue(any('2 条' in w and '无文字' in w for w in preview['warnings']), preview)
        self.assertEqual([(m['index'], m['type'] if 'type' in m else 'text') for m in preview['preview_messages']],
                         [(1, 'text'), (2, 'sticker'), (5, 'text')])
        applied = self.checked_cli('import', dict(req, apply=True, preview=preview['preview']))
        source = self.store.db.execute('SELECT content FROM sources WHERE id=?', (applied['source_ids'][0],)).fetchone()
        bubbles = json.loads(source[0])['bubbles']
        self.assertTrue(bubbles[1]['attachment'])
        self.assertEqual(bubbles[1]['timestamp'], datetime.fromtimestamp(1797073201, tz=timezone.utc).isoformat())
        self.assertEqual(bubbles[2]['timestamp'], datetime.fromtimestamp(1797073204, tz=timezone.utc).isoformat())
        changed = [dict(row, when=str(int(row['when']) * 1000) if int(row['when']) < 10**11 else
                        int(row['when']) // 1000) for row in rows]
        _, repeated = self.import_with_preview(dict(req, content=json.dumps(changed)))
        self.assertEqual(repeated['source_ids'], [])
        code, bad = self.cli('import', dict(req, content=json.dumps([dict(rows[0], body=None)])), data=True)
        self.assertEqual(code, 1, bad)
        self.assertIn('fields.content', bad['message'])
        for field in ('when', 'who'):
            missing = dict(rows[1])
            del missing[field]
            code, bad = self.cli('import', dict(req, content=json.dumps([rows[0], missing])), data=True)
            self.assertEqual(code, 1, bad)
            self.assertIn('第 2 条', bad['message'])

    def test_import_insufficient_new_style_is_labelled_and_inactive(self):
        req = dict(identifier='PERSON_A', content='我：虚构的第一条原话', self_speaker='我',
                   style_ops=[{'content': '[风格:标点] 不用句号'}])
        preview, applied = self.import_with_preview(req)
        self.assertIn('风格：不用句号（样本还不够，暂不生效）', preview['summary'])
        self.assertEqual(applied['samples'], 1)
        self.assertFalse(self.checked_cli('context', {'identifier': 'PERSON_A'})['voice_style']['global'])

    def test_import_utf16_qq_header_and_account_identification(self):
        email = '@'.join(('synthetic', 'example.invalid'))
        content = ('消息记录（虚构导出说明）\n====\n消息分组:朋友\n消息对象:示例\n'
                   '2026-12-12 19:00 小夏(10001)\n虚构本人原话\n'
                   f'2026-12-12 19:01 小林<{email}>\n最初昵称\n'
                   f'2026-12-12 19:02 林林<{email}>\n更新昵称')
        req = dict(identifier='QQ_BOM', self_speaker='小夏', utc_offset='+08:00', include_messages=True)
        for extension in ('txt', 'md'):
            with self.subTest(extension=extension):
                path = self.root / f'qq.{extension}'
                path.write_bytes(content.replace('虚构本人原话', f'虚构本人原话 {extension}').encode('utf-16'))
                preview, applied = self.import_with_preview(dict(req, path=str(path)))
                self.assertTrue(any('4 行' in w for w in preview['warnings']), preview)
                self.assertGreater(len(applied['source_ids']), 0)
                if extension == 'txt':
                    self.assertEqual([m['speaker'] for m in preview['preview_messages']], ['我', '对方', '对方'])
        self.assertEqual(set(self.memory.profile('QQ_BOM')['aliases']), {'小林', '林林'})
        path = self.root / 'synthetic-utf16.csv'
        path.write_bytes('时间,说话人,内容\n2026-12-12 19:04,我,虚构 CSV 内容'.encode('utf-16'))
        _, applied = self.import_with_preview(dict(req, path=str(path), self_speaker='我'))
        self.assertEqual(applied['samples'], 1)

    def test_import_nickname_questions_cover_each_side(self):
        self.memory.person('SELF', ['小夏'])
        self.memory.person('NICK_OTHER', ['小林'])
        before = self.store.path.read_bytes()
        for mine, other, question in (
                ('夏夏', '小林', '「夏夏」是你的新昵称吗？'),
                ('小夏', '林林', '这还是 小林 吗？'),
                ('夏夏', '林林', '「夏夏」是你的新昵称吗？这还是 小林 吗？')):
            with self.subTest(mine=mine, other=other):
                req = dict(identifier='NICK_OTHER', self_speaker=mine, content=f'{mine}：虚构原话\n{other}：收到')
                result = self.checked_cli('import', req)
                self.assertTrue(result['needs_nickname_confirmation'])
                self.assertEqual(result['question'], question)
                self.assertEqual(self.store.path.read_bytes(), before)

    @staticmethod
    def timed_head(layout, name, minute):
        stamp = f'2026-12-12 19:{minute:02d}'
        return f'{name} {stamp}' if layout == 'a' else f'{stamp} {name}'

    def test_import_colon_nickname_repeated_is_other_side(self):
        for layout in ('a', 'b'):
            with self.subTest(layout=layout):
                req = dict(identifier=f'COLON_REPEAT_{layout.upper()}', self_speaker='我', include_messages=True,
                           nickname_confirmed=True,
                           content='\n'.join((
                               self.timed_head(layout, '我', 0), '本人的虚构原话',
                               self.timed_head(layout, 'A:小林', 1), '对方的合成消息一',
                               self.timed_head(layout, 'A:小林', 2), '对方的合成消息二')))
                preview, applied = self.import_with_preview(req)
                self.assertEqual([(m['speaker'], m['text']) for m in preview['preview_messages']],
                                 [('我', '本人的虚构原话'), ('对方', '对方的合成消息一'),
                                  ('对方', '对方的合成消息二')])
                self.assertEqual(applied['samples'], 1)
                row = self.store.db.execute('SELECT content FROM sources WHERE id=?',
                                            (applied['source_ids'][0],)).fetchone()
                self.assertEqual([m['speaker'] for m in json.loads(row[0])['bubbles']], ['我', '对方', '对方'])

    def test_import_colon_nickname_single_warns_unless_saved(self):
        for layout in ('a', 'b'):
            with self.subTest(layout=layout):
                fake_body = '地点：人民广场\nhttps://example.invalid/\n时间：八点'
                candidate = self.timed_head(layout, 'A:小林', 1)
                content = '\n'.join((self.timed_head(layout, '我', 0), fake_body, candidate, '合成回应'))
                req = dict(identifier=f'COLON_SINGLE_{layout.upper()}', self_speaker='我',
                           include_messages=True, content=content)
                before = self.store.path.read_bytes()
                preview = self.checked_cli('import', req)
                self.assertEqual(self.store.path.read_bytes(), before)
                self.assertEqual(preview['warnings'], ['第 5 行像消息头，已当正文，请核对'])
                self.assertEqual(preview['preview_messages'][0]['text'], fake_body + '\n' + candidate + '\n合成回应')
                self.memory.person(req['identifier'], ['A:小林'])
                preview, out = self.import_with_preview(req)
                self.assertEqual(preview['warnings'], [])
                self.assertEqual([(m['speaker'], m['text']) for m in preview['preview_messages']],
                                 [('我', fake_body), ('对方', '合成回应')])
                self.assertEqual(out['samples'], 1)

    def test_import_text_blank_edges_do_not_split_or_duplicate_messages(self):
        for layout in ('a', 'b', 'c', 'd'):
            with self.subTest(layout=layout):
                bodies = ['  本人的合成原话一  \n\n  中间保留  ', '对方的合成回应一',
                          '本人的合成原话二', '对方的合成回应二']
                names = ('我', '对方', '我', '对方')
                if layout in ('a', 'b'):
                    heads = [self.timed_head(layout, name, i) for i, name in enumerate(names)]
                elif layout == 'c':
                    heads = [f'2026-12-12 19:{i:02d} {name}：' for i, name in enumerate(names)]
                else:
                    heads = [f'{name}：' for name in names]
                blocks = [head + '\n\n' + body for head, body in zip(heads, bodies)]
                req = dict(identifier=f'BLANK_{layout.upper()}', self_speaker='我', include_messages=True,
                           utc_offset='+00:00')
                first = dict(req, content='\n\n'.join(blocks[:2]) + '\n\n')
                preview, _ = self.import_with_preview(first)
                self.assertEqual([m['text'] for m in preview['preview_messages']], bodies[:2])
                same = dict(req, content='\n'.join(head + '\n' + body for head, body in zip(heads, bodies[:2])))
                _, repeated = self.import_with_preview(same)
                self.assertEqual(repeated['source_ids'], [])
                if layout != 'd':
                    preview, _ = self.import_with_preview(dict(req, content='\n\n\n'.join(blocks)))
                    self.assertEqual([m['text'] for m in preview['preview_messages']], bodies[2:])
                    rows = self.store.db.execute("SELECT content FROM sources WHERE person_id=? AND kind='chat'",
                                                 (req['identifier'],))
                    self.assertCountEqual([b['text'] for row in rows for b in json.loads(row[0])['bubbles']], bodies)

    def test_import_colon_nickname_at_ambiguous_opening_reports_first_line(self):
        for layout in ('a', 'b'):
            with self.subTest(layout=layout):
                before = self.store.path.read_bytes()
                req = dict(identifier='PERSON_A', self_speaker='我',
                           content='\n'.join(('聊天记录', '===', self.timed_head(layout, 'A:小林', 0),
                                              '合成回应', '地点：人民广场', self.timed_head(layout, '我', 1),
                                              '本人的合成原话')))
                code, result = self.cli('import', req, data=True)
                self.assertEqual(code, 1, result)
                self.assertIn('第 3 行', result['message'])
                self.assertIn('无法确定', result['message'])
                self.assertEqual(self.store.path.read_bytes(), before)

    def test_import_chatlab_bounds_dedup_and_xlsx(self):
        base = 1760000000
        messages = [{'sender': 'self' if n % 2 else 'other', 'timestamp': base + n * 8640,
                     'type': 0, 'content': f'合成记录{n}'} for n in range(1200)]
        doc = dict(chatlab={'version': '0.0.2'}, meta={'name': '合成', 'type': 'private', 'ownerId': 'self'},
                   messages=messages + messages[-10:])
        req = dict(identifier='PERSON_A', format='json', content=json.dumps(doc))
        before = self.store.path.read_bytes()
        code, out = self.cli('import', req, data=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(out['result']['messages'], 901)
        self.assertEqual(before, self.store.path.read_bytes())
        code, applied = self.cli('import', dict(req, apply=True, preview=out['result']['preview']), data=True)
        self.assertEqual(code, 0, applied)
        self.assertGreater(applied['result']['samples'], 0)
        code, retried = self.cli('import', dict(req, apply=True, preview=out['result']['preview']), data=True)
        self.assertEqual(code, 0, retried)
        self.assertEqual(retried['result']['source_ids'], [])
        dense = dict(doc, messages=[dict(row, timestamp=base + i) for i, row in enumerate(messages)])
        code, limited = self.cli('import', dict(req, content=json.dumps(dense)), data=True)
        self.assertEqual(code, 0, limited)
        self.assertEqual(limited['result']['messages'], 1000)
        code, rejected = self.cli('import', dict(req, format='xlsx'), data=True)
        self.assertEqual(code, 1, rejected)
        self.assertIn('CSV', rejected['message'])

    def test_a34_health_preserves_legacy_binary_slot(self):
        self.store.db.execute('INSERT INTO config VALUES(?,?)', (b'legacy', b'old'))
        for _ in range(2):
            code, output = self.cli('health', data=True)
            self.assertEqual(code, 0)
            self.assertTrue(output['result']['warnings'])
            stored = self.store.db.execute("SELECT data FROM config WHERE typeof(scope)='blob'").fetchone()
            self.assertEqual(stored[0], b'old')

    def test_bound_context_works_in_new_process_without_data_argument(self):
        self.claim('喜欢散步')
        self.bind()
        code, value = self.cli('context', {'identifier': 'PERSON_A'})
        self.assertEqual(code, 0, value)
        self.assertEqual(value['result']['profile']['claims'][0]['content'], '喜欢散步')

    def test_new_person_without_known_alias_can_be_created(self):
        code, value = self.cli('person-add', {'identifier': 'PERSON_C'}, data=True)
        self.assertEqual(code, 0, value)
        self.assertEqual(self.memory.profile('PERSON_C')['aliases'], [])

    def test_binding_requires_explicit_confirmation(self):
        code, value = self.cli('storage-bind', {'directory': str(self.data), 'expected': 0})
        self.assertNotEqual(code, 0)
        self.assertFalse(self.binding.exists())

    def test_binding_rejects_stale_revision(self):
        self.bind()
        code, value = self.cli('storage-bind', {'directory': str(self.data), 'confirmed': True, 'expected': 0})
        self.assertEqual(code, 2, value)
        self.assertEqual(json.loads(self.binding.read_text())['revision'], 1)

    def test_missing_bound_storage_is_not_silently_recreated(self):
        self.bind()
        self.store.close()
        self.data.rename(self.root / 'retained')
        code, value = self.cli('context', {'identifier': 'PERSON_A'})
        self.assertEqual(value['status'], 'degraded', value)
        self.assertFalse(self.data.exists())
        self.store = Store(self.root / 'retained')

    def test_unbound_context_is_degraded_without_creating_files(self):
        code, value = self.cli('context', {'identifier': 'PERSON_A'})
        self.assertEqual(value['status'], 'degraded', value)
        self.assertFalse(self.binding.exists())

    def test_corrupt_binding_does_not_load_other_storage(self):
        self.binding.parent.mkdir()
        self.binding.write_text('{bad', encoding='utf-8')
        code, value = self.cli('context', {'identifier': 'PERSON_A'})
        self.assertEqual(value['status'], 'degraded', value)
        self.assertNotIn('profile', value['result'])

    def test_binding_lock_refuses_parallel_overwrite(self):
        self.binding.parent.mkdir()
        self.binding.with_name(self.binding.name + '.lock').write_text('busy')
        code, value = self.cli('storage-bind', {'directory': str(self.data), 'confirmed': True, 'expected': 0})
        self.assertNotEqual(code, 0)
        self.assertFalse(self.binding.exists())

    def test_binding_file_with_lock_suffix_does_not_collide_with_its_lock(self):
        path = self.binding.with_suffix('.lock')
        code, value = self.cli('storage-bind', {'directory': str(self.data), 'confirmed': True, 'expected': 0}, binding=path)
        self.assertEqual(code, 0, value)
        self.assertEqual(json.loads(path.read_text())['revision'], 1)
        self.assertFalse(path.with_name(path.name + '.lock').exists())

    def test_storage_status_reports_missing_database(self):
        self.bind()
        self.store.close()
        self.data.rename(self.root / 'retained')
        code, value = self.cli('storage-status')
        self.assertEqual(code, 0, value)
        self.assertFalse(value['result']['available'])
        self.assertTrue(value['result']['recovery_needed'])
        self.store = Store(self.root / 'retained')

    def bundle(self):
        self.claim('历史总结尚待核实', status='pending')
        self.store.configure('PERSON_A', {'tone': '简洁'}, 0)
        self.bind()
        destination = self.root / 'backup'
        code, value = self.cli('storage-backup', {'destination': str(destination)})
        self.assertEqual(code, 0, value)
        return destination

    def test_backup_recovers_managed_attachments_and_excludes_deleted_person(self):
        first = self.root / 'synthetic-a.txt'
        second = self.root / 'synthetic-b.txt'
        first.write_bytes(b'photo A fixture')
        second.write_bytes(b'photo B fixture')
        req = dict(identifier='PERSON_A', content='我：合成照片甲\n对方：合成照片乙',
                   self_speaker='我', attachments={'1': str(first), '2': str(second)})
        code, preview = self.cli('import', req, data=True)
        self.assertEqual(code, 0, preview)
        code, imported = self.cli('import', dict(req, apply=True, preview=preview['result']['preview']), data=True)
        self.assertEqual(code, 0, imported)
        source = imported['result']['source_ids'][0]

        def backup(name):
            path = self.root / name
            code, result = self.cli('storage-backup', {'destination': str(path)}, data=True)
            self.assertEqual(code, 0, result)
            return path

        def recover(bundle, dest):
            code, result = self.cli('storage-recover', {'manifest': str(bundle / 'recovery.json'),
                                    'destination': str(dest), 'confirmed': True})
            self.assertEqual(code, 0, result)

        bundle = backup('bundle-attached')
        destination = self.root / 'restored-attachments'
        recover(bundle, destination)
        restored = Store(destination)
        try:
            row = restored.query('SELECT content FROM sources WHERE id=?', (source,))[0]
            bubbles = json.loads(row['content'])['bubbles']
            self.assertEqual([b['text'] for b in bubbles], ['合成照片甲', '合成照片乙'])
            folder = destination / 'import-attachments' / source
            self.assertEqual([(folder / b['attachment']).read_bytes() for b in bubbles],
                             [first.read_bytes(), second.read_bytes()])
        finally:
            restored.close()
        self.memory.delete_person('PERSON_A', self.store.revision('person:PERSON_A'))
        after = backup('bundle-after-deletion')
        self.assertFalse((after / 'import-attachments' / source).exists())
        recover(after, self.root / 'restored-after-deletion')
        self.assertFalse((self.root / 'restored-after-deletion' / 'import-attachments').exists())
        self.assertEqual(first.read_bytes(), b'photo A fixture')
        self.assertEqual(second.read_bytes(), b'photo B fixture')

    def test_format_one_backup_without_attachments_remains_recoverable(self):
        from sr.integrity import file_sha

        self.claim('合成旧版备份')
        bundle = self.root / 'legacy-bundle'
        bundle.mkdir()
        snapshot = bundle / 'snapshot.sqlite3'
        self.store.export(snapshot)
        manifest = dict(format=1, schema=2, snapshot=snapshot.name, sha256=file_sha(snapshot),
                        bytes=snapshot.stat().st_size, encrypted=False)
        path = bundle / 'recovery.json'
        path.write_text(json.dumps(manifest), encoding='utf-8')
        destination = self.root / 'legacy-restored'
        code, result = self.cli('storage-recover', dict(manifest=str(path), destination=str(destination), confirmed=True))
        self.assertEqual(code, 0, result)
        restored = Store(destination)
        try:
            self.assertEqual(Memory(restored).profile('PERSON_A')['claims'][0]['content'], '合成旧版备份')
        finally:
            restored.close()

    def test_cli_export_and_restore(self):
        self.claim('喜欢散步')
        snapshot = self.root / 'backup.sqlite3'
        code, value = self.cli('export', {'destination': str(snapshot)}, data=True)
        self.assertEqual(code, 0, value)
        destination = self.root / 'restored'
        code, value = self.cli('restore', {'source': str(snapshot), 'destination': str(destination)})
        self.assertEqual(code, 0, value)
        restored = Store(destination)
        try:
            self.assertEqual(Memory(restored).profile('PERSON_A')['claims'][0]['content'], '喜欢散步')
        finally:
            restored.close()

    def test_verified_recovery_preserves_claim_status_and_configuration(self):
        bundle = self.bundle()
        destination = self.root / 'recovered'
        code, value = self.cli('storage-recover', {'manifest': str(bundle / 'recovery.json'), 'destination': str(destination), 'confirmed': True})
        self.assertEqual(code, 0, value)
        restored = Store(destination)
        try:
            self.assertEqual(Memory(restored).profile('PERSON_A')['claims'][0]['status'], 'pending')
            self.assertEqual(restored.get_config('PERSON_A')['tone'], '简洁')
        finally:
            restored.close()
        self.assertEqual(json.loads(self.binding.read_text())['data_directory'], str(self.data))

    def test_tampered_backup_is_rejected_before_destination_creation(self):
        bundle = self.bundle()
        with (bundle / 'snapshot.sqlite3').open('ab') as stream:
            stream.write(b'changed')
        destination = self.root / 'recovered'
        code, value = self.cli('storage-recover', {'manifest': str(bundle / 'recovery.json'), 'destination': str(destination), 'confirmed': True})
        self.assertNotEqual(code, 0)
        self.assertFalse(destination.exists())

    def test_recovery_manifest_cannot_escape_bundle(self):
        bundle = self.bundle()
        manifest = bundle / 'recovery.json'
        content = json.loads(manifest.read_text())
        content['snapshot'] = '../outside.sqlite3'
        manifest.write_text(json.dumps(content))
        code, value = self.cli('storage-recover', {'manifest': str(manifest), 'destination': str(self.root / 'new'), 'confirmed': True})
        self.assertNotEqual(code, 0)
        self.assertFalse((self.root / 'new').exists())

    def test_backup_and_recovery_never_overwrite_existing_directory(self):
        bundle = self.bundle()
        before = (bundle / 'snapshot.sqlite3').read_bytes()
        self.assertNotEqual(self.cli('storage-backup', {'destination': str(bundle)})[0], 0)
        self.assertNotEqual(self.cli('storage-recover', {'manifest': str(bundle / 'recovery.json'), 'destination': str(self.data), 'confirmed': True})[0], 0)
        self.assertEqual((bundle / 'snapshot.sqlite3').read_bytes(), before)

    def test_backup_does_not_claim_verified_when_foreign_keys_are_broken(self):
        self.store.db.execute('PRAGMA foreign_keys=OFF')
        self.store.db.execute('INSERT INTO claim_sources VALUES(?,?)', ('missing-claim', 'missing-source'))
        self.store.db.execute('PRAGMA foreign_keys=ON')
        before = self.store.path.read_bytes()
        destination = self.root / 'invalid-backup'
        code, value = self.cli('storage-backup', {'destination': str(destination)}, data=True)
        self.assertNotEqual(code, 0, value)
        self.assertFalse(destination.exists())
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_settings_show_effective_values_and_origins_without_raw_chat(self):
        self.store.configure('global', {'tone': '温和', 'max_chars': 40}, 0)
        self.store.configure('PERSON_A', {'tone': '直接'}, 0)
        self.memory.source('PERSON_A', 'chat', '不应展示的完整原始聊天')
        code, value = self.cli('user-status', {'identifier': 'PERSON_A'}, data=True)
        self.assertEqual(code, 0, value)
        state = value['result']
        self.assertEqual(state['config']['tone'], '直接')
        self.assertEqual(state['origins']['tone'], 'PERSON_A')
        self.assertEqual(state['origins']['max_chars'], 'global')
        self.assertEqual(state['extensions']['apply'], False)
        self.assertNotIn('不应展示的完整原始聊天', json.dumps(state, ensure_ascii=False))

    def test_status_for_unknown_person_does_not_fallback_to_another_profile(self):
        code, value = self.cli('user-status', {'identifier': 'UNKNOWN'}, data=True)
        self.assertEqual(value['result']['needs_identity'], True, value)
        self.assertNotIn('profile', value['result'])

    def test_status_inspection_does_not_change_database(self):
        before = self.store.path.read_bytes()
        code, value = self.cli('user-status', {'identifier': 'PERSON_A'}, data=True)
        self.assertEqual(code, 0, value)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_relative_date_does_not_pretend_update_time_is_message_time(self):
        self.claim('今天不方便见面', reason='boundary')
        claim = Runtime(self.store).context('PERSON_A', as_of='2026-11-02')['profile']['claims'][0]
        self.assertTrue(claim['temporal']['needs_reconfirmation'])
        self.assertEqual(claim['temporal']['date_basis'], 'record_update_not_message_time')

    def test_dated_claim_is_rechecked_even_with_warm_cache(self):
        claim_id = self.claim('今天不想出门', reason='boundary')
        current = Runtime(self.store).context('PERSON_A', as_of='2026-11-02')
        self.assertEqual(current['profile']['claims'][0]['status'], 'active')
        later = Runtime(self.store).context('PERSON_A', as_of='2026-11-03')
        self.assertTrue(later['cache_hit'])
        self.assertTrue(later['profile']['claims'][0]['temporal']['needs_reconfirmation'])
        stored = self.store.db.execute('SELECT status,content FROM claims WHERE id=?', (claim_id,)).fetchone()
        self.assertEqual(tuple(stored), ('active', '今天不想出门'))
        self.assertTrue(later['profile']['claims'][0]['temporal']['boundary_requires_explicit_change'])

    def test_weekly_and_vague_time_have_different_review_semantics(self):
        self.claim('这周不约见面', reason='boundary')
        self.claim('最近喜欢安静一点')
        values = Runtime(self.store).context('PERSON_A', as_of='2026-11-09')['profile']['claims']
        claims = {c['content']: c for c in values}
        self.assertEqual(claims['这周不约见面']['temporal']['valid_through'], '2026-11-08')
        self.assertEqual(claims['最近喜欢安静一点']['temporal']['state'], 'context_check')
        self.assertNotIn('valid_through', claims['最近喜欢安静一点']['temporal'])

    def test_other_common_temporary_statements_require_review_without_invented_deadline(self):
        for content in ['明天可以见面', '下周有空', '周末不想出门', '本月先不约', '今年先忙工作', '这几天想独处']:
            self.claim(content)
        values = Runtime(self.store).context('PERSON_A', as_of='2027-12-02')['profile']['claims']
        self.assertEqual(len(values), 6)
        for claim in values:
            self.assertTrue(claim.get('temporal', {}).get('needs_reconfirmation'), claim['content'])
            self.assertNotIn('valid_through', claim['temporal'])

    def test_stable_facts_and_pending_claims_are_not_promoted_by_time_processing(self):
        self.claim('生日是十一月二日', status='pending')
        result = Runtime(self.store).context('PERSON_A', as_of='2026-11-10')
        self.assertNotIn('temporal', result['profile']['claims'][0])
        self.assertEqual(result['profile']['claims'][0]['status'], 'pending')

    def test_explicit_valid_through_is_reviewed_after_that_date(self):
        self.claim('有效至2026-11-04：先不安排出游', reason='boundary')
        result = Runtime(self.store).context('PERSON_A', as_of='2026-11-05')
        self.assertTrue(result['profile']['claims'][0]['temporal']['needs_reconfirmation'])

    def test_temporal_annotations_cannot_overflow_fast_context_budget(self):
        for i in range(48):
            self.claim('今天第'+str(i)+'条：'+'临时信息'*70)
        result = Runtime(self.store).context('PERSON_A', as_of='2026-11-02')
        self.assertEqual(result['path'], 'STANDARD')
        self.assertFalse(result['profile_loaded'])
        self.assertEqual(len(self.memory.profile('PERSON_A')['claims']), 48)


class WindowsStorageBindingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home = self.root / 'home'
        self.local = self.root / 'local-app-data'
        self.xdg = self.root / 'xdg'
        self.legacy = self.home / '.local' / 'state' / 'social-reply' / 'binding.json'
        self.current = self.local / 'social-reply' / 'binding.json'
        self.data = self.root / 'private'
        patches = (
            patch.object(sys, 'platform', 'win32'),
            patch.object(Path, 'home', return_value=self.home),
            patch.dict(os.environ, LOCALAPPDATA=str(self.local), XDG_STATE_HOME=str(self.xdg)),
        )
        for override in patches:
            override.start()
            self.addCleanup(override.stop)

    def write_binding(self, path, revision):
        value = {'format': 1, 'revision': revision, 'data_directory': str(self.data)}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')
        return value

    def test_new_location_takes_priority(self):
        self.write_binding(self.legacy, 8)
        current = self.write_binding(self.current, 2)
        self.assertEqual(StorageBinding().read(), current)

    def test_legacy_location_is_read_when_new_binding_is_missing(self):
        legacy = self.write_binding(self.legacy, 8)
        binding = StorageBinding()
        self.assertEqual(binding.read(), legacy)
        self.assertEqual(binding.path, self.current)
        self.assertFalse(self.current.exists())

    def test_xdg_legacy_location_takes_priority_over_home(self):
        Store(self.data, create=True).close()
        xdg = self.xdg / 'social-reply' / 'binding.json'
        self.write_binding(self.legacy, 3)
        previous = self.write_binding(xdg, 8)
        binding = StorageBinding()
        self.assertEqual(binding.read(), previous)

        result = binding.bind(self.data, expected=8, confirmed=True)
        self.assertEqual(result['revision'], 9)
        self.assertTrue(result['legacy_archived'])
        for legacy in (xdg, self.legacy):
            self.assertFalse(legacy.exists())
            self.assertTrue(legacy.with_suffix('.json.migrated').is_file())

    def test_read_rechecks_new_location_if_legacy_disappears(self):
        self.write_binding(self.legacy, 8)
        read_text = Path.read_text

        def read_during_migration(path, *args, **kwargs):
            if path == self.legacy:
                self.write_binding(self.current, 9)
                self.legacy.rename(self.legacy.with_suffix('.json.migrated'))
            return read_text(path, *args, **kwargs)

        with patch.object(Path, 'read_text', read_during_migration):
            self.assertEqual(StorageBinding().read()['revision'], 9)
        self.assertFalse(self.legacy.exists())

    def test_read_rechecks_new_location_if_legacy_is_invalid(self):
        self.write_binding(self.legacy, 8)
        read_text = Path.read_text

        def read_during_migration(path, *args, **kwargs):
            if path == self.legacy:
                self.write_binding(self.current, 9)
                return '{bad'
            return read_text(path, *args, **kwargs)

        with patch.object(Path, 'read_text', read_during_migration):
            self.assertEqual(StorageBinding().read()['revision'], 9)

    def test_read_keeps_legacy_error_if_new_location_is_not_valid(self):
        self.legacy.parent.mkdir(parents=True)
        self.legacy.write_text('{bad', encoding='utf-8')
        binding = StorageBinding()
        with self.assertRaisesRegex(Error, 'no data loaded'):
            binding.read()

        read_text = Path.read_text

        def read_during_migration(path, *args, **kwargs):
            if path == self.legacy:
                self.current.mkdir(parents=True)
            return read_text(path, *args, **kwargs)

        with patch.object(Path, 'read_text', read_during_migration):
            with self.assertRaisesRegex(Error, 'no data loaded'):
                binding.read()
        self.assertTrue(self.current.is_dir())

    def test_status_uses_one_binding_read(self):
        Store(self.data, create=True).close()
        value = self.write_binding(self.current, 9)
        binding = StorageBinding()
        with patch.object(binding, 'read', return_value=value) as read:
            status = binding.status()
        read.assert_called_once_with()
        self.assertTrue(status['configured'])
        self.assertTrue(status['available'])
        self.assertEqual(status['revision'], 9)

    def test_write_migrates_legacy_binding_and_preserves_revision(self):
        Store(self.data, create=True).close()
        self.write_binding(self.legacy, 8)
        previous = self.legacy.read_bytes()
        result = StorageBinding().bind(self.data, expected=8, confirmed=True)
        self.assertEqual(result['revision'], 9)
        self.assertEqual(StorageBinding().read()['revision'], 9)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(self.legacy.with_name('binding.json.migrated').read_bytes(), previous)
        self.current.unlink()
        self.assertEqual(StorageBinding().read(), {'revision': 0})

    def test_write_replaces_existing_migrated_binding(self):
        Store(self.data, create=True).close()
        migrated = self.legacy.with_name('binding.json.migrated')
        self.write_binding(migrated, 3)
        self.write_binding(self.current, 9)
        self.write_binding(self.legacy, 1)
        legacy_content = self.legacy.read_bytes()

        result = StorageBinding().bind(self.data, expected=9, confirmed=True)

        self.assertTrue(result['bound'])
        self.assertEqual(result['revision'], 10)
        self.assertEqual(StorageBinding().read()['revision'], 10)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(migrated.read_bytes(), legacy_content)

    def test_write_succeeds_if_legacy_archive_is_blocked(self):
        Store(self.data, create=True).close()
        self.write_binding(self.legacy, 8)
        legacy_content = self.legacy.read_bytes()
        migrated = self.legacy.with_suffix('.json.migrated')
        migrated.mkdir()

        result = StorageBinding().bind(self.data, expected=8, confirmed=True)

        self.assertTrue(result['bound'])
        self.assertEqual(result['revision'], 9)
        self.assertIs(result['legacy_archived'], False)
        self.assertEqual(self.legacy.read_bytes(), legacy_content)
        self.assertTrue(migrated.is_dir())
        self.assertEqual(StorageBinding().read()['revision'], 9)

    def test_write_does_not_archive_legacy_directory_used_as_data(self):
        Store(self.legacy, create=True).close()
        self.write_binding(self.current, 8)
        binding = StorageBinding()

        result = binding.bind(self.legacy, expected=8, confirmed=True)

        self.assertTrue(result['bound'])
        self.assertEqual(result['revision'], 9)
        self.assertTrue(self.legacy.is_dir())
        self.assertIs(result['legacy_archived'], False)
        self.assertTrue(binding.status()['available'])
        self.assertFalse(self.legacy.with_suffix('.json.migrated').exists())
        restored = Store(binding.directory())
        restored.close()

    def test_write_leaves_invalid_legacy_binding_at_original_path(self):
        Store(self.data, create=True).close()
        self.write_binding(self.current, 8)
        self.legacy.parent.mkdir(parents=True)
        self.legacy.write_text('{bad', encoding='utf-8')

        result = StorageBinding().bind(self.data, expected=8, confirmed=True)

        self.assertTrue(result['bound'])
        self.assertIs(result['legacy_archived'], False)
        self.assertEqual(self.legacy.read_text(encoding='utf-8'), '{bad')
        self.assertFalse(self.legacy.with_suffix('.json.migrated').exists())

    def test_empty_local_app_data_uses_home(self):
        with patch.dict(os.environ, LOCALAPPDATA=''):
            expected = self.home / 'AppData' / 'Local' / 'social-reply' / 'binding.json'
            self.assertEqual(StorageBinding().path, expected)

    def test_explicit_binding_does_not_use_or_migrate_defaults(self):
        Store(self.data, create=True).close()
        self.write_binding(self.legacy, 8)
        self.write_binding(self.current, 2)
        explicit = StorageBinding(self.root / 'custom' / 'binding.json')
        self.assertEqual(explicit.read(), {'revision': 0})
        self.assertEqual(explicit.bind(self.data, expected=0, confirmed=True)['revision'], 1)
        self.assertEqual(StorageBinding().read()['revision'], 2)
        self.assertTrue(self.legacy.is_file())


if __name__ == '__main__':
    unittest.main()
