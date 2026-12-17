"""Behavior checks for storage continuity, scoped settings and dated context.

All data is synthetic; subprocess checks exercise the installed CLI and real SQLite.
"""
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

    def test_a27_health_preserves_legacy_binary_slot(self):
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
