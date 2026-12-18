"""Storage compatibility and atomic writes for version 2.2 profile commands."""
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from social_reply import recover_bundle
from sr import __version__
from sr.integrity import Conflict, Error, Store, backup_bundle, canonical, sha
from sr.knowledge import Knowledge
from sr.memory import Memory
from sr.runtime import CONTEXT_BUDGET, Runtime


class ProfileStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.store = Store(self.root / 'private', create=True)
        self.addCleanup(self.store.close)
        Knowledge(self.store).initialize()
        self.memory = Memory(self.store)
        self.memory.person('PERSON_A')

    def revision(self):
        return self.store.revision('person:PERSON_A')

    def request(self, transcript, ops, group=None, expected=None):
        return {
            'identifier': 'PERSON_A',
            'expected': self.revision() if expected is None else expected,
            'source': {'kind': 'chat', 'event_group': group or transcript, 'content': transcript},
            'ops': ops,
        }

    def update(self, transcript, ops, **kwargs):
        return self.memory.profile_update(**self.request(transcript, ops, **kwargs))

    @staticmethod
    def op(content, **fields):
        return dict({'content': content, 'evidence_type': 'fact', 'confidence': 'medium',
                     'reason': 'reaction'}, **fields)

    def command(self, command, request):
        return subprocess.run(
            [sys.executable, '-B', str(ROOT / 'scripts' / 'social_reply.py'),
             '--data', str(self.store.root), command], input=canonical(request),
            capture_output=True, encoding='utf-8',
        )

    def snapshot(self):
        return {
            'profile': self.memory.profile('PERSON_A'),
            'sources': self.store.query('SELECT id,kind,event_group FROM sources ORDER BY id'),
            'cache': self.store.query('SELECT fingerprint,payload FROM cache ORDER BY person_id,topic'),
        }

    def test_a33_sha_transcript_reuse_and_feedback(self):
        source = self.memory.source('PERSON_A', 'chat', '上轮', event_group='一')
        self.assertEqual(self.memory.source('PERSON_A', 'chat', '上轮'), dict(source, duplicate=True))
        self.assertEqual(self.store.query("SELECT digest FROM sources WHERE id=?", (source['source_id'],))[0]['digest'],
                         sha('上轮'))
        record = self.memory.suggestion_record('PERSON_A', ['好呀'], ['V20'], 'daily', 1, '一', source['source_id'])
        sent = self.memory.source('PERSON_A', 'chat', '我：好呀', event_group='二')
        result = self.memory.feedback_record('PERSON_A', sent['source_id'], record['source_id'], sent_reply='好呀', cards=[])
        self.assertEqual(result['result'], 'verbatim')
        self.assertIn('PERSON_A', self.command('profile-card', {'identifier': 'PERSON_A'}).stdout)
        self.assertEqual(json.loads(self.command('health', {}).stdout)['result']['warnings'], [])

    def test_schema_2_legacy_claim_and_backup(self):
        source = self.memory.source('PERSON_A', 'chat', '旧版记录')['source_id']
        self.memory.claim('PERSON_A', '喜欢散步', [source], 'statement', 'high', 'preference', self.revision())
        # Model the shape of a v2.1.0 cache without the new derived fields.
        profile = self.memory.profile('PERSON_A')
        for claim in profile['claims']:
            for key in ('dimension', 'event_group_count', 'latest_source_date'):
                del claim[key]
        revisions = self.store.query('SELECT scope,value FROM revisions ORDER BY scope')
        legacy_fingerprint = sha(canonical([__version__, revisions, Knowledge(self.store).version()]))
        self.store.db.execute('INSERT INTO cache VALUES(?,?,?,?)',
                              ('PERSON_A', 'daily', legacy_fingerprint, canonical({'profile': profile})))
        backup = self.root / 'backup'
        backup_bundle(self.store, backup)
        restored = self.root / 'restored'
        recover_bundle(backup / 'recovery.json', restored, confirmed=True)
        with closing(Store(restored)) as reopened:
            self.assertEqual(reopened.db.execute('PRAGMA user_version').fetchone()[0], 2)
            result = Runtime(reopened).context('PERSON_A')
            self.assertFalse(result['cache_hit'])
            self.assertTrue(Runtime(reopened).context('PERSON_A')['cache_hit'])
            claim = result['profile']['claims'][0]
            self.assertEqual(claim['content'], '喜欢散步')
            self.assertEqual(claim['dimension'], '未分栏')
            self.assertEqual(claim['event_group_count'], 1)
            self.assertEqual(reopened.query('SELECT content FROM sources WHERE id=?', (source,))[0]['content'],
                             '旧版记录')

    def test_new_reasons_keep_evidence_constraints(self):
        reaction = self.op('[反应] 加班后只回一个字')
        self.update('第一段对话', [reaction], group='same-event')
        claim = self.memory.profile('PERSON_A')['claims'][0]
        self.assertEqual(claim['event_group_count'], 1)

        pattern = dict(reaction, reason='stable_pattern')
        with self.assertRaisesRegex(Error, 'independent contexts'):
            self.update('同一事件另一段对话', [pattern], group='same-event')
        result = self.update('另一事件的对话', [pattern], group='other-event')
        self.assertEqual(result['changes'], {'added': 0, 'merged': 1, 'corrected': 0})
        claim = self.memory.profile('PERSON_A')['claims'][0]
        self.assertEqual(claim['event_group_count'], 2)
        self.assertEqual(claim['dimension'], '反应')
        self.assertRegex(claim['latest_source_date'], r'^\d{4}-\d{2}-\d{2}$')

        hypothesis = self.op('[待核实] 加班时不想闲聊', reason='hypothesis',
                             evidence_type='inference', confidence='low')
        with self.assertRaisesRegex(Error, 'pending'):
            self.update('待验证', [hypothesis])
        with self.assertRaisesRegex(Error, 'high-confidence'):
            self.update('待验证', [dict(hypothesis, status='pending', confidence='high')])
        source = self.memory.source('PERSON_A', 'feedback', '历史证据')['source_id']
        with self.assertRaisesRegex(Error, 'pending'):
            self.memory.claim('PERSON_A', '无标签假设', [source], 'inference', 'low',
                              'hypothesis', self.revision())
        self.update('待验证', [dict(hypothesis, status='pending')])

    def test_invalid_ops_and_conflict_leave_source_claims_revision_and_cache_unchanged(self):
        self.update('首次对话', [self.op('[反应] 第一条')])
        Runtime(self.store).context('PERSON_A')
        original = self.snapshot()
        for ops, message in (
            ([self.op('[反应] 先写入'), self.op('缺少标签')], 'field label'),
            ([self.op(f'[偏好] 选项{n}') for n in range(6)], 'at most 5'),
            ([self.op('[基础]')], 'field label'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(Error, message):
                self.update('包含错误的对话', ops)
            self.assertEqual(self.snapshot(), original)

        with self.assertRaises(Conflict):
            self.update('过期请求', [self.op('[反应] 新记录')], expected=self.revision() - 1)
        request = self.request('过期请求', [], expected=self.revision() - 1)
        error = self.command('profile-update', request)
        self.assertEqual(error.returncode, 2)
        self.assertEqual(json.loads(error.stdout)['error'], 'version_conflict')
        self.assertEqual(self.snapshot(), original)

    def test_lane_budget_and_repeated_source_are_atomic(self):
        for first in (0, 3):
            previous = self.revision()
            result = self.update(f'聊天{first}', [self.op(f'[偏好] 活动{n}') for n in range(first, first + 3)])
            self.assertEqual(result['revision'], previous + 1)
            self.assertEqual(self.revision(), previous + 1)
        original = self.snapshot()
        with self.assertRaisesRegex(Error, r'归并 \[偏好\]'):
            self.update('超限回合', [self.op('[反应] 将回滚'), self.op('[偏好] 第七条')])
        self.assertEqual(self.snapshot(), original)
        duplicate = self.update('聊天3', [self.op('[反应] 重复时不写入')], group='different-group')
        self.assertEqual(duplicate['round'], 2)
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(duplicate['summary'], '重复聊天，无变化')
        self.assertEqual(self.snapshot(), original)
        with self.assertRaises(Conflict):
            self.update('聊天3', [], expected=self.revision() - 1)
        empty = self.command('profile-update', self.request('只同步轮次', []))
        self.assertEqual(empty.returncode, 0)
        self.assertEqual(json.loads(empty.stdout)['result']['summary'], '无变化')
        self.assertEqual(json.loads(empty.stdout)['result']['round'], 3)

    def test_budget_counts_all_claims_and_boundary_has_no_separate_cap(self):
        source = self.memory.source('PERSON_A', 'chat', '旧来源')['source_id']
        for number in range(41):
            self.memory.claim('PERSON_A', f'旧条目{number}', [source], 'fact', 'medium',
                              'stable_fact', self.revision())
        for first, stop in ((0, 5), (5, 7)):
            self.update(f'明确边界{first}', [
                self.op(f'[边界] 边界{number}', reason='boundary', evidence_type='statement', confidence='high')
                for number in range(first, stop)
            ])
        original = self.snapshot()
        with self.assertRaisesRegex(Error, r'48 条.*\[未分栏\]'):
            self.update('总额溢出', [self.op('[基础] 新结论')])
        self.assertEqual(self.snapshot(), original)
        self.memory.claim('PERSON_A', '旧条目0', [source], 'fact', 'medium',
                          'correction', self.revision(), status='revoked')
        before = self.snapshot()
        with self.assertRaisesRegex(Error, r'48 条.*可先清理已撤销条目（1 条）'):
            self.update('总额仍满', [self.op('[基础] 新结论')])
        self.assertEqual(self.snapshot(), before)

    def test_revoked_and_corrected_claims_free_slots_in_their_field(self):
        for first in (0, 3):
            self.update(f'基础{first}', [
                self.op(f'[基础] 条目{number}', status='pending' if number == 5 else 'active')
                for number in range(first, first + 3)
            ])
        with self.assertRaisesRegex(Error, r'\[基础\] 最多 6 条'):
            self.update('没有空位', [self.op('[基础] 新条目')])
        for number, status in enumerate(('revoked', 'corrected')):
            content = f'[基础] 条目{number}'
            self.update(f'调整{number}', [self.op(content, status=status, reason='correction')])
            self.update(f'补充{number}', [self.op(f'[基础] 新条目{number}')])
        claims = self.memory.profile('PERSON_A')['claims']
        self.assertEqual(len(claims), 8)
        self.assertEqual(sum(claim['status'] in {'active', 'pending'} for claim in claims), 6)

    def test_boundary_change_requires_attributed_direct_evidence(self):
        content = '[边界] 不喜欢被叫宝宝'
        boundary = self.op(content, reason='boundary', evidence_type='statement', confidence='high')
        self.update('对方：不要叫我宝宝', [boundary])
        claim_id = self.memory.profile('PERSON_A')['claims'][0]['id']
        before = self.snapshot()
        revoke = dict(boundary, claim_id=claim_id, status='revoked', reason='correction',
                      boundary_statement='以后可以这么叫我')
        with self.assertRaisesRegex(Error, 'direct statement'):
            self.update('对方：以后可以这么叫我', [dict(revoke, evidence_type='inference', confidence='low')])
        with self.assertRaisesRegex(Error, '对方-labelled'):
            self.update('我：以后可以这么叫我\n对方：别开玩笑了', [revoke])
        claim_source = self.memory.profile('PERSON_A')['claims'][0]['source_refs']
        with self.assertRaisesRegex(Error, 'use profile-update'):
            self.memory.claim('PERSON_A', content, claim_source, 'inference', 'low',
                              'correction', self.revision(), claim_id=claim_id, status='revoked')
        self.assertEqual(self.snapshot(), before)
        actual = self.update('对方：以后可以这么叫我', [revoke])
        self.assertEqual(actual['changes']['corrected'], 1)
        self.assertEqual(self.memory.profile('PERSON_A')['claims'][0]['status'], 'revoked')
        self.assertNotIn('不喜欢被叫宝宝', self.memory.profile_card('PERSON_A'))

    def test_claim_upsert_rejects_other_profile_fields_and_context_quarantines_unverified_boundaries(self):
        source = self.memory.source('PERSON_A', 'chat', '今天回复较慢')['source_id']
        request = dict(identifier='PERSON_A', expected=self.revision(), source_refs=[source],
                       evidence_type='inference', confidence='low', reason='stable_fact')
        for field in ('基础', '节奏', '投入', '偏好', '边界', '待核实'):
            with self.subTest(field=field):
                result = self.command('claim-upsert', dict(request, content=f'[{field}] 旧命令提交'))
                self.assertEqual(result.returncode, 1)
                self.assertIn('use profile-update', json.loads(result.stdout)['message'])
        self.assertEqual(self.revision(), request['expected'])
        legacy = self.command('claim-upsert', dict(request, content='无标签旧结论'))
        self.assertEqual(legacy.returncode, 0)

        # Existing data from the old writer can contain a bracket label without direct evidence.
        previous = '[边界] 推断对方不想被邀约'
        old_claim = self.memory.claim('PERSON_A', previous, [source], 'inference', 'low',
                                      'boundary', self.revision())['claim_id']
        migrated = self.command('migrate', {'apply': True, 'records': [{
            'person_id': 'PERSON_A', 'content': '旧资料', 'claims': ['[边界] 未核实的旧归档条目'],
        }]})
        self.assertEqual(migrated.returncode, 0)
        self.update('对方：不要喊我宝宝', [
            self.op('[边界] 不要叫宝宝', evidence_type='statement', confidence='high', reason='boundary'),
        ])
        runtime = Runtime(self.store)
        runtime.context('PERSON_A')
        cached = self.store.query('SELECT payload FROM cache WHERE person_id=?', ('PERSON_A',))[0]
        legacy_payload = json.loads(cached['payload'])
        for claim in legacy_payload['profile']['claims']:
            if claim['id'] == old_claim:
                claim['dimension'] = '边界'
        revisions = self.store.query('SELECT scope,value FROM revisions ORDER BY scope')
        # Only PERSON_A and core have revisions in this fixture, as in the runtime fingerprint.
        previous_fingerprint = sha(canonical([__version__, 2, revisions, Knowledge(self.store).version()]))
        self.store.db.execute('UPDATE cache SET fingerprint=?,payload=? WHERE person_id=?',
                              (previous_fingerprint, canonical(legacy_payload), 'PERSON_A'))

        context = runtime.context('PERSON_A')
        self.assertFalse(context['cache_hit'])
        profile = context['profile']
        claims_by_id = {claim['id']: claim for claim in profile['claims']}
        boundary_ids = profile['claim_groups'][0]['claim_ids']
        self.assertEqual([claims_by_id[cid]['content'] for cid in boundary_ids], ['[边界] 不要叫宝宝'])
        self.assertEqual(claims_by_id[old_claim]['dimension'], '未分栏')
        self.assertIn('无标签旧结论', [claim['content'] for claim in profile['claims']])

    def test_temporal_boundary_protection_requires_a_verified_field_or_no_label(self):
        source = self.memory.source('PERSON_A', 'chat', '旧聊天记录')['source_id']
        legacy = self.command('claim-upsert', {
            'identifier': 'PERSON_A', 'expected': self.revision(), 'source_refs': [source],
            'content': '最近不要打电话', 'evidence_type': 'statement', 'confidence': 'high',
            'reason': 'boundary',
        })
        self.assertEqual(legacy.returncode, 0)
        unverified = '[边界] 最近不想被邀约'
        self.memory.claim('PERSON_A', unverified, [source], 'inference', 'low', 'boundary', self.revision())
        other_field = '[偏好] 最近想多打字'
        self.update('对方：这周不要叫我宝宝', [
            self.op('[边界] 这周不要叫我宝宝', evidence_type='statement', confidence='high', reason='stable_fact'),
            self.op(other_field, reason='boundary'),
        ])

        runtime = Runtime(self.store)
        for cache_hit in (False, True):
            context = runtime.context('PERSON_A')
            self.assertEqual(context['cache_hit'], cache_hit)
            claims = {claim['content']: claim for claim in context['profile']['claims']}
            self.assertEqual(claims[unverified]['dimension'], '未分栏')
            self.assertNotIn('boundary_requires_explicit_change', claims[unverified]['temporal'])
            self.assertNotIn('boundary_requires_explicit_change', claims[other_field]['temporal'])
            self.assertTrue(claims['[边界] 这周不要叫我宝宝']['temporal']['boundary_requires_explicit_change'])
            self.assertTrue(claims['最近不要打电话']['temporal']['boundary_requires_explicit_change'])

    def test_rewrite_and_merge_preserve_independent_source_associations(self):
        first = self.update('一', [self.op('[反应] 不接梗')])
        second = self.update('二', [self.op('[反应] 工作压力大时只回单字')])
        claims = {c['content']: c['id'] for c in self.memory.profile('PERSON_A')['claims']}
        merged = self.op('[反应] 工作压力大时不接梗', claim_id=claims['[反应] 不接梗'],
                         merge_from=[claims['[反应] 工作压力大时只回单字']], source_refs=[],
                         reason='stable_pattern')
        result = self.update('三', [merged])
        self.assertEqual(result['changes']['merged'], 2)
        self.assertEqual(result['unlinked_source_ids'], [])
        [claim] = self.memory.profile('PERSON_A')['claims']
        self.assertCountEqual(claim['source_refs'], [first['source_id'], second['source_id'], result['source_id']])
        rewritten = self.op('[反应] 聊加班时不接梗，闲聊时会回梗', claim_id=claims['[反应] 不接梗'],
                            reason='correction')
        result = self.update('四', [rewritten])
        self.assertEqual(result['changes']['corrected'], 1)
        claims = self.memory.profile('PERSON_A')['claims']
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]['event_group_count'], 4)
        self.assertEqual(claims[0]['content'], rewritten['content'])

    def test_merge_caps_associations_at_eight_and_reports_unlinked_sources(self):
        history = []
        for number in range(10):
            source = self.memory.source('PERSON_A', 'feedback', f'来源{number}')['source_id']
            history.append(source)
            # Even the last historical records share a future timestamp; the new chat must survive.
            day = min(number + 1, 9)
            self.store.db.execute('UPDATE sources SET created_at=? WHERE id=?',
                                  (f'2099-01-{day:02d}T00:00:00+00:00', source))
        first = self.memory.claim('PERSON_A', '[反应] 原结论', history[:5], 'fact', 'medium',
                                  'reaction', self.revision())['claim_id']
        second = self.memory.claim('PERSON_A', '[反应] 被归并', history[5:9], 'fact', 'medium',
                                   'reaction', self.revision())['claim_id']
        result = self.update('本轮聊天', [self.op('[反应] 合并后的结论', claim_id=first,
                                                  merge_from=[second], source_refs=[history[-1]])])
        [claim] = self.memory.profile('PERSON_A')['claims']
        self.assertCountEqual(claim['source_refs'], [result['source_id'], *history[3:]])
        self.assertCountEqual(result['unlinked_source_ids'], history[:3])
        for number, source in enumerate(history[:3]):
            recorded = self.store.query('SELECT content FROM sources WHERE id=?', (source,))
            self.assertEqual(recorded, [{'content': f'来源{number}'}])

    def test_ninth_update_to_the_same_claim_keeps_eight_latest_source_associations(self):
        source_ids = []
        for number in range(1, 10):
            reason = 'reaction' if number == 1 else 'stable_pattern'
            result = self.update(f'聊天{number}', [self.op('[反应] 聊散步会接话', reason=reason)])
            source_ids.append(result['source_id'])
            self.assertEqual(result['round'], number)
        [claim] = self.memory.profile('PERSON_A')['claims']
        self.assertCountEqual(claim['source_refs'], source_ids[1:])
        self.assertEqual(claim['event_group_count'], 8)
        self.assertEqual(result['changes']['merged'], 1)
        self.assertEqual(result['unlinked_source_ids'], [source_ids[0]])
        self.assertIn('×8', self.memory.profile_card('PERSON_A'))
        self.assertEqual(self.store.query('SELECT content FROM sources WHERE id=?', (source_ids[0],)),
                         [{'content': '聊天1'}])

    def test_card_is_plain_text_with_fixed_sections_and_record_dates(self):
        local_path = '.' + '/' + 'source.txt'
        self.update(f'这是 raw-chat-marker {self.root}', [
            self.op('[反应] 接住了梗'),
            self.op(f'[偏好] 资料在 {local_path}，下周再看'),
        ], group='one')
        source = self.memory.source('PERSON_A', 'feedback', '原文不应导出')['source_id']
        self.memory.claim('PERSON_A', '旧条目', [source], 'statement', 'high', 'stable_fact', self.revision())
        self.store.db.execute("UPDATE sources SET created_at='2025-01-02T03:04:05+00:00' WHERE kind='chat'")
        self.store.db.execute("UPDATE sources SET created_at='2025-01-01T03:04:05+00:00' WHERE kind='feedback'")
        result = self.command('profile-card', {'identifier': 'PERSON_A'})
        self.assertEqual(result.returncode, 0)
        card = result.stdout
        self.assertEqual(card, self.memory.profile_card('PERSON_A') + '\n')
        self.assertEqual(card.splitlines()[:3], [
            '[SOCIAL-REPLY PROFILE v2.3]', '对象: PERSON_A | 更新: 2025-01-02 | 轮次: 1',
            '本轮变化: 未提供',
        ])
        profile, voice = card.split('\n\n[SOCIAL-REPLY VOICE v2.3]\n', 1)
        self.assertEqual([line for line in profile.splitlines()[1:-1] if line.startswith('[')], [
            '[边界]', '[基础]', '[节奏]', '[投入]', '[偏好]', '[反应]', '[对方说话风格]', '[待核实]', '[未分栏]',
        ])
        self.assertTrue(profile.endswith('[/SOCIAL-REPLY PROFILE]'))
        self.assertTrue(voice.endswith('[/SOCIAL-REPLY VOICE]\n'))
        self.assertIn('- (fact|medium) 接住了梗 [×1，最近 2025-01-02]', card)
        self.assertIn('- (statement|high) 旧条目 [×1，最近 2025-01-01]', card)
        self.assertIn('资料在 [路径已省略] [×1', card)
        for token in (str(self.root), 'source.txt', '下周再看', 'raw-chat-marker', '原文不应导出'):
            self.assertNotIn(token, card)

    def test_card_requires_a_path_prefix_and_keeps_everyday_slashes(self):
        posix = '/' + '/'.join(('home', 'x', 'y'))
        drive = '\\'.join(('C:', 'Users', 'a'))
        unc = '\\\\' + '\\'.join(('server', 'share', 'notes.txt'))
        slash_unc = '//' + '/'.join(('server', 'share', 'notes.txt'))
        local_paths = (posix, drive, './' + 'notes.txt', 'file:' + '//' + posix, unc, slash_unc, '../' + 'notes.txt')
        normal = ('喜欢咖啡/奶茶', '周末/假期常回老家', '看了 A/B 两场', '回复间隔 2/4 小时',
                  r'保留 A\B 写法')
        percentages = ('从 20%到50%/周', '完成度 50%/天')
        for field, texts in (('偏好', normal), ('基础', percentages),
                             ('反应', [f'资料在 {path}，后来移走了' for path in local_paths])):
            for first in range(0, len(texts), 5):
                self.update(f'显示{field}条目{first}', [
                    self.op(f'[{field}] {text}') for text in texts[first:first + 5]
                ])
        card = self.memory.profile_card('PERSON_A')
        for text in (*normal, *percentages):
            self.assertIn(f'{text} [×1', card)
        self.assertEqual(card.count('资料在 [路径已省略] [×1'), len(local_paths))
        self.assertNotIn('后来移走了', card)
        for path in local_paths:
            self.assertNotIn(path, card)

    def test_card_redacts_paths_to_the_end_of_the_conclusion(self):
        drive_c = 'C:' + '\\'
        drive_d = 'D:' + '\\'
        uri = 'file:' + '///Users/张三/My Docs/a.txt'
        unc = '\\\\' + r'server\share\我的文档\a.txt'
        examples = (
            ('路径:', drive_c + r'Users\My Name\notes.txt'),
            ('', drive_c + r'用户\张三\聊天记录.txt'),
            ('', drive_d + r'资料\a.txt'),
            ('', drive_c + r'Users\My Name。tmp\notes.txt'),
            ('', uri),
            ('', unc),
            ('备份：', drive_d + r'资料\a.txt'),
            ('文件在 ', drive_c + r'Users\My Name。tmp\notes.txt'),
            ('另有 ', uri + '\n下一行同样省略'),
            ('副本在「', unc + '」(后续说明)'),
        )
        for first in range(0, len(examples), 5):
            self.update(f'需要遮盖的路径{first}', [
                self.op(f'[反应] {prefix}{body}') for prefix, body in examples[first:first + 5]
            ])
        result = self.command('profile-card', {'identifier': 'PERSON_A'})
        self.assertEqual(result.returncode, 0)
        card = result.stdout
        for token in ('Users', 'My Name', 'tmp', 'notes.txt', '用户', '张三', '聊天记录.txt',
                      '资料', 'a.txt', 'My Docs', 'server', 'share', '我的文档', '下一行同样省略', '后续说明'):
            self.assertNotIn(token, card)
        self.assertEqual(card.count('[路径已省略]'), len(examples))
        for prefix, _ in examples:
            self.assertIn(f'- (fact|medium) {prefix}[路径已省略] [×1', card)

    def test_card_redacts_slash_after_delimiters_home_and_variables(self):
        slash = '/'
        examples = (
            ('', slash + 'Private Folder/notes.txt'),
            ('', slash + 'tmp,archive/report.txt'),
            ('', '~' + slash + 'Documents/a.txt'),
            ('', r'~\Desktop\a.txt'),
            ('', '$HOME' + slash + 'notes/a.txt'),
            ('', r'%USERPROFILE%\Desktop\a.txt'),
            ('安装位置 ', r'%ProgramFiles(x86)%\Vendor\private.txt'),
            ('共享位置 ', r'%CommonProgramFiles(x86)%\Vendor\shared.txt'),
            ('在 ', slash + 'tmp 里'),
            ('括号里（', r'\single_name）后续内容'),
            ('引号内“', '${CUSTOM_DIR}' + slash + 'subfolder/secret.txt”'),
            ('链接 https:', '//example.com/hidden'),
        )
        for first in range(0, len(examples), 5):
            self.update(f'路径前缀{first}', [
                self.op(f'[反应] {prefix}{body}') for prefix, body in examples[first:first + 5]
            ])
        result = self.command('profile-card', {'identifier': 'PERSON_A'})
        self.assertEqual(result.returncode, 0)
        card_entries = [line.partition(' [×1')[0] for line in result.stdout.splitlines() if line.startswith('- ')]
        self.assertCountEqual(card_entries, [f'- (fact|medium) {prefix}[路径已省略]' for prefix, _ in examples])

    def test_context_groups_share_claims_and_meet_budget_after_temporal_checks(self):
        self.update('示例对话', [
            self.op('[边界] 这周不要邀约', reason='boundary', evidence_type='statement', confidence='high'),
            self.op('[待核实] 近期在忙', reason='hypothesis', evidence_type='inference',
                    confidence='low', status='pending'),
        ])
        runtime = Runtime(self.store)
        runtime.context('PERSON_A', as_of='2026-01-01')
        result = runtime.context('PERSON_A', as_of='2026-12-01')
        self.assertTrue(result['cache_hit'])
        self.assertLessEqual(len(canonical(result).encode('utf-8')), CONTEXT_BUDGET)
        profile = result['profile']
        ids = {claim['dimension']: claim['id'] for claim in profile['claims']}
        self.assertEqual(profile['claim_groups'][0], {'dimension': '边界', 'claim_ids': [ids['边界']]})
        self.assertIn({'dimension': '待核实', 'claim_ids': [ids['待核实']]}, profile['claim_groups'])
        boundary = next(claim for claim in profile['claims'] if claim['dimension'] == '边界')
        self.assertTrue(boundary['temporal']['boundary_requires_explicit_change'])

        source = self.memory.source('PERSON_A', 'feedback', '用于溢出检查')['source_id']
        for index in range(25):
            self.memory.claim('PERSON_A', f'旧条目{index}' + '条' * 900, [source], 'fact', 'medium',
                              'stable_fact', self.revision())
        overflow = runtime.context('PERSON_A')
        self.assertEqual(overflow['path'], 'STANDARD')
        self.assertFalse(overflow['profile_loaded'])
        self.assertLessEqual(len(canonical(overflow).encode('utf-8')), CONTEXT_BUDGET)
        self.assertEqual(len(self.memory.profile('PERSON_A')['claims']), 27)
