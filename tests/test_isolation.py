"""Profile ownership and portable card checks across entry points."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.integrity import Error, StorageBinding, Store, canonical, now
from sr.knowledge import Knowledge
from sr.memory import DIMENSIONS, MAX_CLAIMS, STYLE_DIMENSIONS, Memory
from sr.runtime import Runtime


class IsolationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.store = Store(self.root / 'private', create=True)
        self.addCleanup(self.store.close)
        Knowledge(self.store).initialize()
        self.memory = Memory(self.store)
        self.runtime = Runtime(self.store)
        self.memory.person('PERSON_A', ['小林'])
        self.memory.person('PERSON_B', ['阿哲'])
        self.memory.person('SELF')

    def revision(self, person):
        return self.store.revision('person:' + person)

    @staticmethod
    def op(content, **fields):
        return dict({'content': content, 'evidence_type': 'statement', 'confidence': 'high',
                     'reason': 'preference'}, **fields)

    def update(self, person, event, *ops):
        return self.memory.profile_update(
            identifier=person, expected=self.revision(person), ops=list(ops),
            source={'kind': 'chat', 'content': event, 'event_group': event},
        )

    def claim_request(self, person, content, source_id):
        return dict(self.op(content), identifier=person, expected=self.revision(person),
                    source_refs=[source_id])

    def cache(self, person):
        return self.store.query('SELECT * FROM cache WHERE person_id=? ORDER BY topic', (person,))

    def command(self, name, request, *, with_storage=True, binding=None, expected_code=0):
        option = ('--data', str(self.store.root)) if with_storage else (
            '--binding', str(binding or self.root / 'missing-binding.json'))
        result = subprocess.run(
            [sys.executable, '-B', str(ROOT / 'scripts' / 'social_reply.py'), *option, name],
            input=canonical(request), capture_output=True, encoding='utf-8',
        )
        self.assertEqual(result.returncode, expected_code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_explicit_foreign_evidence_rolls_back_both_writers(self):
        source_a = self.update('PERSON_A', '小林的事件')['source_id']
        self.update('PERSON_B', '阿哲的事件', self.op('[偏好] 喜欢散步'))
        profile_b = self.memory.profile('PERSON_B')
        card_b = self.memory.profile_card('PERSON_B')
        self.runtime.context('PERSON_B')
        cache_b = self.cache('PERSON_B')
        with self.assertRaisesRegex(Error, 'cross-person evidence'):
            self.memory.claim(**self.claim_request('PERSON_B', '未经归属核验', source_a))
        with self.assertRaisesRegex(Error, 'cross-person evidence'):
            self.update('PERSON_B', '尝试借用其他人物的证据', self.op('[偏好] 喜欢跑步', source_refs=[source_a]))
        self.assertEqual(self.memory.profile('PERSON_B'), profile_b)
        self.assertEqual(self.memory.profile_card('PERSON_B'), card_b)
        self.assertEqual(self.cache('PERSON_B'), cache_b)

    def test_a_writes_and_deletions_leave_b_profile_and_warm_cache_alone(self):
        self.update('PERSON_B', '阿哲聊散步', self.op('[偏好] 喜欢散步'))
        self.runtime.context('PERSON_B')
        profile_b = self.memory.profile('PERSON_B')
        card_b = self.memory.profile_card('PERSON_B')
        cache_b = self.cache('PERSON_B')

        update_a = self.update('PERSON_A', '小林聊骑车', self.op('[偏好] 喜欢骑车'))
        self.assertEqual(self.cache('PERSON_B'), cache_b)
        self.memory.delete_source(update_a['source_id'])
        self.memory.delete_person('PERSON_A', self.revision('PERSON_A'))

        self.assertEqual(self.memory.profile('PERSON_B'), profile_b)
        self.assertEqual(self.memory.profile_card('PERSON_B'), card_b)
        self.assertEqual(self.cache('PERSON_B'), cache_b)
        self.assertTrue(self.runtime.context('PERSON_B')['cache_hit'])

    def test_legacy_foreign_or_draft_evidence_is_hidden_and_cannot_be_inherited(self):
        source_a = self.update('PERSON_A', '小林的来源')['source_id']
        self.update('PERSON_B', '阿哲说喜欢散步', self.op('[偏好] 喜欢散步'))
        draft_b = self.memory.source('PERSON_B', 'chat', '阿哲的草稿', sent=False)['source_id']
        claim = self.memory.profile('PERSON_B')['claims'][0]
        with self.store.write('person:PERSON_B') as db:
            db.executemany('INSERT INTO claim_sources VALUES(?,?)',
                           [(claim['id'], source_a), (claim['id'], draft_b)])
        for result in (self.runtime.context('PERSON_B'), self.runtime.status('PERSON_B')):
            loaded = result['profile']['claims'][0]
            self.assertEqual(loaded['source_refs'], claim['source_refs'])
            self.assertEqual(loaded['event_group_count'], 1)
        result = self.update('PERSON_B', '阿哲再次说喜欢散步', self.op(claim['content']))
        loaded = self.memory.profile('PERSON_B')['claims'][0]
        self.assertEqual(result['legacy_cleaned'], 0)
        self.assertEqual(loaded['id'], claim['id'])
        self.assertCountEqual(loaded['source_refs'], [*claim['source_refs'], result['source_id']])
        self.assertEqual(loaded['event_group_count'], 2)

    def seed_foreign_only_claims(self, contents=('[偏好] 无本人证据的旧结论',)):
        source = self.memory.source('PERSON_A', 'chat', '旧库小林的来源')['source_id']
        with self.store.write('person:PERSON_B') as db:
            for index, content in enumerate(contents):
                claim_id = f'FOREIGN_ONLY_{index}'
                db.execute('INSERT INTO claims VALUES(?,?,?,?,?,?,?,?)',
                           (claim_id, 'PERSON_B', content, 'statement', 'high', 'active', 'preference', now()))
                db.execute('INSERT INTO claim_sources VALUES(?,?)', (claim_id, source))
        return source

    def assert_foreign_claim_deleted(self, previous_revision):
        self.assertEqual(self.store.query('SELECT id FROM claims WHERE id=?', ('FOREIGN_ONLY_0',)), [])
        self.assertEqual(self.revision('PERSON_B'), previous_revision + 1)
        self.assertEqual(self.cache('PERSON_B'), [])

    def test_source_delete_clears_hidden_foreign_only_claim_and_cache(self):
        source = self.seed_foreign_only_claims()
        for result in (self.runtime.context('PERSON_B'), self.runtime.status('PERSON_B')):
            self.assertEqual(result['profile']['claims'], [])
        self.assertNotIn('无本人证据的旧结论', self.memory.profile_card('PERSON_B'))
        self.assertTrue(self.runtime.context('PERSON_B')['cache_hit'])
        revision = self.revision('PERSON_B')
        self.memory.delete_source(source)
        self.assert_foreign_claim_deleted(revision)

    def test_person_delete_clears_foreign_only_claim_and_keeps_own_evidence(self):
        self.update('PERSON_B', '阿哲自己的证据', self.op('[偏好] 喜欢散步'))
        source = self.seed_foreign_only_claims()
        valid_claim = self.memory.profile('PERSON_B')['claims'][0]
        with self.store.write('person:PERSON_B') as db:
            db.execute('INSERT INTO claim_sources VALUES(?,?)', (valid_claim['id'], source))
        self.runtime.context('PERSON_B')
        self.assertTrue(self.cache('PERSON_B'))
        revision = self.revision('PERSON_B')
        self.memory.delete_person('PERSON_A', self.revision('PERSON_A'))
        self.assert_foreign_claim_deleted(revision)
        self.assertEqual(self.memory.profile('PERSON_B')['claims'], [valid_claim])

    def test_read_paths_hide_legacy_claims_without_deleting_them(self):
        source = self.seed_foreign_only_claims()
        revision = self.revision('PERSON_B')
        self.assertEqual(self.memory.profile('PERSON_B')['claims'], [])
        self.assertEqual(self.runtime.status('PERSON_B')['profile_capacity']['used'], 0)
        self.assertEqual(self.runtime.context('PERSON_B')['profile']['claims'], [])
        self.assertNotIn('无本人证据的旧结论', self.memory.profile_card('PERSON_B'))
        self.assertEqual(self.store.query('SELECT id FROM claims WHERE person_id=?', ('PERSON_B',)),
                         [{'id': 'FOREIGN_ONLY_0'}])
        self.assertEqual(self.store.query('SELECT source_id FROM claim_sources WHERE claim_id=?',
                                          ('FOREIGN_ONLY_0',)), [{'source_id': source}])
        self.assertEqual(self.revision('PERSON_B'), revision)

    def test_hidden_preferences_do_not_consume_the_field_limit(self):
        self.seed_foreign_only_claims([f'[偏好] 旧偏好 {index}' for index in range(6)])
        self.assertEqual(self.runtime.status('PERSON_B')['profile_capacity']['used'], 0)
        result = self.update('PERSON_B', '阿哲聊新偏好', self.op('[偏好] 喜欢散步'))
        self.assertEqual(result['legacy_cleaned'], 6)
        self.assertEqual(self.runtime.status('PERSON_B')['profile_capacity']['used'], 1)
        self.assertEqual(self.store.query('SELECT content FROM claims WHERE person_id=?', ('PERSON_B',)),
                         [{'content': '[偏好] 喜欢散步'}])

    def test_hidden_claims_do_not_consume_the_profile_update_total_limit(self):
        self.seed_foreign_only_claims([f'旧结论 {index}' for index in range(MAX_CLAIMS)])
        result = self.update('PERSON_B', '阿哲的新证据', self.op('[偏好] 喜欢散步'))
        self.assertEqual(result['legacy_cleaned'], MAX_CLAIMS)
        self.assertEqual(self.runtime.status('PERSON_B')['profile_capacity']['used'], 1)

    def test_hidden_claims_do_not_consume_the_claim_upsert_total_limit(self):
        self.seed_foreign_only_claims([f'旧结论 {index}' for index in range(MAX_CLAIMS)])
        source = self.memory.source('PERSON_B', 'chat', '阿哲的新证据')['source_id']
        request = self.claim_request('PERSON_B', '喜欢散步', source)
        result = self.command('claim-upsert', request)['result']
        self.assertEqual(result['legacy_cleaned'], MAX_CLAIMS)
        self.assertEqual(self.runtime.status('PERSON_B')['profile_capacity']['used'], 1)

    def test_new_owned_evidence_rebuilds_a_matching_hidden_claim(self):
        content = '[偏好] 喜欢散步'
        self.seed_foreign_only_claims([content])
        result = self.update('PERSON_B', '阿哲说喜欢散步', self.op(content))
        claim = self.memory.profile('PERSON_B')['claims'][0]
        self.assertEqual(result['legacy_cleaned'], 1)
        self.assertNotEqual(claim['id'], 'FOREIGN_ONLY_0')
        self.assertEqual(claim['content'], content)
        self.assertEqual(claim['source_refs'], [result['source_id']])

    def test_approved_summary_replaces_a_matching_ineligible_legacy_record(self):
        content = '[偏好] 喜欢室外活动'
        source = self.update('PERSON_B', '阿哲的历史记录', self.op('[偏好] 喜欢散步'))['source_id']
        self.seed_foreign_only_claims([content])
        # Pending legacy claims with evidence are distinct from approved source-less summaries.
        with self.store.write('person:PERSON_B') as db:
            db.execute("UPDATE claims SET evidence_type='unknown',confidence='unknown',status='pending' WHERE id=?",
                       ('FOREIGN_ONLY_0',))
        self.assertEqual(len(self.memory.profile('PERSON_B')['claims']), 1)
        result = self.memory.delete_source(source, retain_anonymized=content)
        summary = self.memory.profile('PERSON_B')['claims'][0]
        self.assertEqual(result['legacy_cleaned'], 1)
        self.assertEqual(result['claims_retained'], [summary['id']])
        self.assertNotEqual(summary['id'], 'FOREIGN_ONLY_0')
        self.assertEqual(summary['content'], content)
        self.assertEqual(summary['source_refs'], [])
        self.assertEqual(summary['status'], 'pending')
        self.assertEqual(self.update('PERSON_B', '阿哲的新聊天')['legacy_cleaned'], 0)
        self.assertEqual(self.memory.profile('PERSON_B')['claims'], [summary])

    def test_duplicate_chat_commits_legacy_cleanup_once(self):
        self.update('PERSON_B', '阿哲的已记录聊天')
        self.seed_foreign_only_claims()
        self.runtime.context('PERSON_B')
        revision = self.revision('PERSON_B')
        receipt = self.update('PERSON_B', '阿哲的已记录聊天')
        self.assertTrue(receipt['duplicate'])
        self.assertEqual(receipt['round'], 1)
        self.assertEqual(receipt['legacy_cleaned'], 1)
        self.assertEqual(receipt['revision'], revision + 1)
        self.assert_foreign_claim_deleted(revision)
        repeated = self.update('PERSON_B', '阿哲的已记录聊天')
        self.assertEqual(repeated['legacy_cleaned'], 0)
        self.assertEqual(repeated['revision'], revision + 1)
        self.assertEqual(self.revision('PERSON_B'), revision + 1)

    def test_export_and_backup_keep_empty_cache_and_can_restore(self):
        self.update('PERSON_A', '小林喜欢散步', self.op('[偏好] 喜欢散步'))
        self.runtime.context('PERSON_A')
        live_cache = self.cache('PERSON_A')
        self.assertTrue(live_cache)
        snapshot = self.root / 'export.sqlite3'
        backup = self.root / 'backup'
        self.command('export', {'destination': str(snapshot)})
        self.command('storage-backup', {'destination': str(backup)})
        for path in (snapshot, backup / 'snapshot.sqlite3'):
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM cache').fetchone()[0], 0)
        self.assertEqual(self.cache('PERSON_A'), live_cache)

        restored = self.root / 'restored'
        recovered = self.root / 'recovered'
        self.command('restore', {'source': str(snapshot), 'destination': str(restored)})
        receipt = self.command('storage-recover', {'manifest': str(backup / 'recovery.json'),
                                                   'destination': str(recovered), 'confirmed': True})
        self.assertTrue(receipt['result']['manifest_verified'])
        for path in (restored, recovered):
            with closing(Store(path)) as store:
                result = Runtime(store).context('PERSON_A')
                self.assertFalse(result['cache_hit'])
                self.assertEqual(result['profile']['claims'][0]['content'], '[偏好] 喜欢散步')

    def test_cache_payload_must_belong_to_current_target(self):
        self.update('PERSON_A', '小林说喜欢骑车', self.op('[偏好] 喜欢骑车'))
        self.update('PERSON_B', '阿哲说喜欢散步', self.op('[偏好] 喜欢散步'))
        for identifier in ('PERSON_A', 'PERSON_B'):
            self.runtime.context(identifier)
        payload_a = self.cache('PERSON_A')[0]['payload']
        self.store.db.execute('UPDATE cache SET payload=? WHERE person_id=?', (payload_a, 'PERSON_B'))
        result = self.runtime.context('PERSON_B')
        self.assertFalse(result['cache_hit'])
        self.assertNotIn('喜欢骑车', canonical(result))
        self.assertEqual(result['profile']['claims'][0]['content'], '[偏好] 喜欢散步')

    def test_claim_labels_cannot_cross_self_and_person_scopes(self):
        cases = (
            ('SELF', DIMENSIONS, 'person field labels cannot be written to SELF'),
            ('PERSON_A', STYLE_DIMENSIONS, 'style labels can only be written to SELF'),
        )
        for person, labels, message in cases:
            source_id = self.memory.source(person, 'chat', '来源')['source_id']
            revision = self.revision(person)
            for label in labels:
                with self.subTest(person=person, label=label):
                    content = f'[{label}] 测试结论'
                    request = self.claim_request(person, content, source_id)
                    for writer in (self.memory.claim, self.memory.claim_upsert):
                        with self.assertRaisesRegex(Error, message):
                            writer(**request)
                    with self.assertRaisesRegex(Error, message):
                        self.update(person, '尝试写入错误的标签域', self.op(content))
            self.assertEqual(self.revision(person), revision)
            self.assertEqual(self.memory.profile(person)['claims'], [])
        self.update('SELF', '我的表达样本', self.op('[风格:句长] 常用短句'))
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['content'], '[风格:句长] 常用短句')

    def test_legacy_self_claim_remains_readable_and_deletable(self):
        source_id = self.memory.source('SELF', 'legacy', '旧版 SELF 来源')['source_id']
        content = '[节奏] 旧版 SELF 条目'
        with self.store.write('person:SELF') as db:
            db.execute('INSERT INTO claims VALUES(?,?,?,?,?,?,?,?)',
                       ('OLD_SELF', 'SELF', content, 'statement', 'high', 'active', 'preference', now()))
            db.execute('INSERT INTO claim_sources VALUES(?,?)', ('OLD_SELF', source_id))
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['content'], content)
        with self.assertRaisesRegex(Error, 'person field labels cannot be written to SELF'):
            self.memory.delete_source(source_id, retain_anonymized='[偏好] 越域替换')
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['source_refs'], [source_id])
        self.memory.delete_source(source_id)
        self.assertEqual(self.memory.profile('SELF')['claims'], [])

    def test_personal_config_is_private_and_deleted_with_its_owner(self):
        self.store.configure('SELF', {'language': 'zh'}, 0)
        self.store.configure('PERSON_A', {'tone': '小林专属配置'}, 0)
        self.store.configure('PERSON_B', {'tone': '阿哲专属配置'}, 0)
        # Seed the reserved key with the shape a future config writer would persist.
        config_a = dict(self.store.get_config('PERSON_A'), style_tuning={'句长': '小林专属微调'})
        with self.store.write('config:PERSON_A') as db:
            db.execute('UPDATE config SET data=? WHERE scope=?', (canonical(config_a), 'PERSON_A'))
        self.assertEqual(self.runtime.context('PERSON_A')['config'], dict(config_a, language='zh'))
        for _ in range(2):
            for result in (self.runtime.context('PERSON_B'), self.runtime.status('PERSON_B')):
                self.assertEqual(result['config'], {'language': 'zh', 'tone': '阿哲专属配置'})
                self.assertNotIn('小林专属', canonical(result))
                self.assertNotIn('style_tuning', result['config'])
        cache_b = self.cache('PERSON_B')
        self.memory.delete_person('PERSON_A', self.revision('PERSON_A'))
        self.assertEqual(self.store.get_config('PERSON_A'), {})
        self.assertEqual(self.store.revision('config:PERSON_A'), 0)
        self.assertEqual(self.cache('PERSON_A'), [])
        self.assertEqual(self.cache('PERSON_B'), cache_b)

    @staticmethod
    def card(target, version='2.2'):
        return f'[SOCIAL-REPLY PROFILE v{version}]\n对象: {target} | 轮次: 2\n[/SOCIAL-REPLY PROFILE]'

    def test_card_check_accepts_target_code_without_storage(self):
        request = {'identifier': 'PERSON_A', 'content': self.card('PERSON_A')}
        self.assertEqual(self.command('card-check', request, with_storage=False)['result'],
                         {'matched_by': 'identifier'})

    def test_card_check_rejects_mismatching_object(self):
        request = {'identifier': 'PERSON_B', 'content': self.card('PERSON_A')}
        self.assertEqual(self.command('card-check', request, expected_code=1)['error'], 'target_mismatch')

    def test_card_check_verifies_registered_alias_read_only(self):
        request = {'identifier': 'PERSON_A', 'content': self.card('小林', version='2.3')}
        before = self.store.path.read_bytes()
        self.assertEqual(self.command('card-check', request)['result'], {'matched_by': 'alias'})
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.command('card-check', request, with_storage=False, expected_code=1)['error'],
                         'target_mismatch')
        self.memory.update_aliases('PERSON_B', ['小林'], self.revision('PERSON_B'))
        self.assertEqual(self.command('card-check', request, expected_code=1)['error'], 'target_mismatch')

    def test_card_check_skips_voice_section_in_combined_copy_block(self):
        voice = '[SOCIAL-REPLY VOICE v2.3]\n' + self.card('PERSON_B') + '\n[/SOCIAL-REPLY VOICE]'
        profile = self.card('PERSON_A')
        for body in (f'{voice}\n{profile}', f'{profile}\n{voice}'):
            request = {'identifier': 'PERSON_A', 'content': f'```text\n{body}\n```'}
            self.assertEqual(self.command('card-check', request)['result'], {'matched_by': 'identifier'})

    def test_card_check_identifies_a_voice_only_card(self):
        voice = '[SOCIAL-REPLY VOICE v2.3]\n对象: PERSON_A\n[/SOCIAL-REPLY VOICE]'
        request = {'identifier': 'PERSON_A', 'content': voice}
        self.assertEqual(self.command('card-check', request, expected_code=1)['error'], 'voice_card_only')

    def test_card_check_reports_unverifiable_alias_when_bound_database_is_unreadable(self):
        with closing(Store(self.root / 'unavailable', create=True)) as store:
            unavailable = store.path
        binding = StorageBinding(self.root / 'binding.json')
        binding.bind(directory=str(unavailable.parent), expected=0, confirmed=True)
        unavailable.write_text('unreadable SQLite content', encoding='utf-8')
        request = {'identifier': 'PERSON_A', 'content': self.card('小林')}
        result = self.command('card-check', request, with_storage=False, binding=binding.path, expected_code=1)
        self.assertEqual(result['error'], 'alias_unverifiable')
        request['content'] = self.card('PERSON_A')
        result = self.command('card-check', request, with_storage=False, binding=binding.path)
        self.assertEqual(result['result'], {'matched_by': 'identifier'})

    def group_source(self):
        return {
            'kind': 'chat', 'chat_type': 'group', 'event_group': '群聊一',
            'messages': [
                {'speaker': 'A', 'content': '我周末常去散步'},
                {'speaker': 'B', 'content': '可以叫我宝宝'},
                {'speaker': 'A', 'content': '我更喜欢室外活动'},
            ],
        }

    def test_group_chat_requires_a_confirmed_target_even_without_ops(self):
        revision = self.revision('PERSON_A')
        source = self.group_source()
        request = {'identifier': 'PERSON_A', 'expected': revision, 'source': source, 'ops': []}
        result = self.command('profile-update', request, expected_code=1)
        self.assertIn('source.target_speaker', result['message'])
        source['target_speaker'] = 'UNKNOWN'
        result = self.command('profile-update', request, expected_code=1)
        self.assertIn('must match at least one group message', result['message'])
        self.assertEqual(self.revision('PERSON_A'), revision)
        self.assertEqual(self.store.query('SELECT id FROM sources'), [])

    def test_confirmed_group_chat_stores_only_target_messages_and_evidence(self):
        source = dict(self.group_source(), target_speaker='A')
        request = {'identifier': 'PERSON_A', 'expected': self.revision('PERSON_A'), 'source': source}
        for fields in ({}, {'message_indices': [0, 1]}):
            with self.subTest(fields=fields):
                wrong_preference = self.op('[偏好] 喜欢被叫宝宝', **fields)
                result = self.command('profile-update', dict(request, ops=[wrong_preference]), expected_code=1)
                self.assertIn('message_indices must refer only to confirmed target messages', result['message'])
        wrong_boundary = self.op('[边界] 可以叫宝宝', reason='boundary', boundary_statement='可以叫我宝宝',
                                 message_indices=[0])
        result = self.command('profile-update', dict(request, ops=[wrong_boundary]), expected_code=1)
        self.assertIn('must match the confirmed speaker', result['message'])
        self.assertEqual(self.store.query('SELECT id FROM sources'), [])
        preference = self.op('[偏好] 喜欢室外活动', message_indices=[2])
        result = self.command('profile-update', dict(request, ops=[preference]))['result']
        stored = self.store.query('SELECT person_id,content FROM sources WHERE id=?', (result['source_id'],))
        self.assertEqual(stored, [{'person_id': 'PERSON_A', 'content': '对方：我周末常去散步\n对方：我更喜欢室外活动'}])
        claims = self.memory.profile('PERSON_A')['claims']
        self.assertEqual([(claim['content'], claim['source_refs']) for claim in claims],
                         [('[偏好] 喜欢室外活动', [result['source_id']])])
        self.assertEqual(self.memory.profile('PERSON_B')['claims'], [])

    def test_group_boundary_stores_the_verified_quote_and_rejects_mismatched_content(self):
        quote = '请别再用这个称呼'
        source = dict(self.group_source(), target_speaker='A')
        source['messages'].append({'speaker': 'A', 'content': quote})
        fields = {'reason': 'boundary', 'message_indices': [3], 'boundary_statement': quote}
        wrong = self.op('[边界] 不喜欢在群里被提问', **fields)
        request = {'identifier': 'PERSON_A', 'expected': self.revision('PERSON_A'), 'source': source}
        result = self.command('profile-update', dict(request, ops=[wrong]), expected_code=1)
        self.assertIn('must equal the verified boundary_statement', result['message'])
        self.assertEqual(self.store.query('SELECT id FROM sources'), [])

        boundary = self.op(f'[边界]{quote}', **fields)
        written = self.command('profile-update', dict(request, ops=[boundary]))['result']
        claim = self.memory.profile('PERSON_A')['claims'][0]
        self.assertEqual(claim['content'], f'[边界] {quote}')
        self.assertEqual(claim['source_refs'], [written['source_id']])

    def test_group_chat_deduplicates_only_within_the_same_event(self):
        source = {'kind': 'chat', 'chat_type': 'group', 'target_speaker': 'A',
                  'messages': [{'speaker': 'A', 'content': '谢谢'}]}
        results = []
        for event in ('群聊事件一', '群聊事件二', '群聊事件二'):
            results.append(self.memory.profile_update(
                'PERSON_A', dict(source, event_group=event), [], self.revision('PERSON_A'),
            ))
        self.assertEqual([result['duplicate'] for result in results], [False, False, True])
        self.assertEqual([result['round'] for result in results], [1, 2, 2])
        self.assertNotEqual(results[0]['source_id'], results[1]['source_id'])
        self.assertEqual(results[1]['source_id'], results[2]['source_id'])
        self.assertEqual(results[1]['revision'], results[2]['revision'])
