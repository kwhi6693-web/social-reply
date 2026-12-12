"""Automatic voice learning from verified private chats."""
from contextlib import closing
import hashlib
import hmac
import json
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
        return self.memory.profile_update(
            person, {'kind': 'chat', 'bubbles': bubbles, 'event_group': group}, [],
            self.store.revision('person:' + person),
        )['source_id']

    def learn(self, person, event, messages, *, ops=None, tuning=None):
        chat = self.chat(person, event, messages)
        return chat, self.memory.style_update(chat, messages, ops=ops, tuning=tuning)

    def voice(self, person='PERSON_A'):
        return self.runtime.context(person)['voice_style']

    def samples(self):
        return self.store.query("SELECT id,content,event_group,sent,person_id FROM sources WHERE kind='style-sample'")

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
        self.assertEqual([item['kind'] for item in result['messages']], ['verbatim'] * 3 + ['edited', 'self'])
        self.assertEqual(result['messages'][3]['suggestion_version'], 2)
        sample = self.samples()[0]
        stored = json.loads(sample['content'])
        self.assertEqual((sample['person_id'], sample['sent'], sample['event_group']), ('SELF', 1, '跟进'))
        self.assertEqual(stored['chat_source_id'], chat)
        self.assertEqual([item['text'] for item in stored['messages']], own[3:])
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

    def test_overlap_and_independent_reuse_of_an_older_version_are_both_excluded(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '又加班？老板欠你一顿饭')
        self.suggest(origin, '一', '好呀')
        second = self.chat('PERSON_A', '二', ['又加班？老板欠你一顿饭'])
        self.suggest(second, '二', '周末去公园', 2)
        _, receipt = self.learn('PERSON_A', '三', ['又加班？老板欠你一顿饭', '好呀'])
        self.assertEqual([m['kind'] for m in receipt['messages']], ['verbatim', 'verbatim'])
        self.assertEqual(self.samples(), [])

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

    def test_same_text_with_distinct_stable_ids_counts_once(self):
        for n in (1, 2):
            own = ['好', '行' + '！' * n, '好']
            chat = self.save('PERSON_A', str(n), [
                {'speaker': '我', 'text': own[0], 'id': '固定'},
                {'speaker': '我', 'text': own[1]},
                {'speaker': '我', 'text': own[2], 'id': str(n)}])
            result = self.memory.style_update(chat, own)
        self.assertEqual(result['samples'], {'chats': 1, 'messages': 2})

    def test_partial_split_and_repair_of_stale_evidence(self):
        op = {'content': '[风格:句长] 短句'}
        origin, _ = self.learn('PERSON_A', '一', ['甲', '乙', '丙'], ops=[op])
        self.suggest(origin, '一', '又加班？老板欠你一顿饭')
        parts = ['又加班？', '老板欠你一顿饭']
        chat = self.chat('PERSON_A', '二', parts + ['丁'])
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
            sample['messages'].append(dict(line=1, text=parts[0], kind='self'))
            db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(sample), sample_id))
            self.memory._refresh_style_claims(db, samples)
        self.assertTrue(self.voice()['ready'])
        result = self.memory.style_update(chat, parts)
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 4})
        self.assertFalse(result['ready'])
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['status'], 'pending')
        self.assertEqual(self.voice()['global'], {})
        self.assertNotIn(parts[0], canonical(self.samples()))

    def test_retry_removes_entire_invalid_sample_and_orphaned_claim(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '明天见，晚安')
        chat = self.chat('PERSON_A', '二', ['明天见', '晚安'])
        with patch('sr.voice.StyleFilter.excluded', return_value=None):
            stale = self.memory.style_update(chat, ['晚安'], ops=[{'content': '[风格:句长] 短句'}])
        self.assertIsNotNone(stale['sample_source_id'])
        self.assertEqual(len(self.memory.profile('SELF')['claims']), 1)
        result = self.memory.style_update(chat, ['明天见', '晚安'])
        self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
        self.assertEqual(self.samples(), [])
        self.assertEqual(self.memory.profile('SELF')['claims'], [])

    def test_new_suggestion_prunes_prior_self_and_preserves_unrelated_edit(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '明天一起去散步')
        words = ['明天去散步吧', '收到']
        second, _ = self.learn('PERSON_A', '二', words)
        self.suggest(second, '二', '收到', 2)
        _, result = self.learn('PERSON_A', '三', words + ['另外一句'])
        self.assertEqual([m['kind'] for m in result['messages'][:2]], ['edited', 'verbatim'])
        self.assertTrue(result['messages'][0]['duplicate'])
        self.assertNotIn('收到', canonical(self.samples()))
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
        self.assertEqual([m['kind'] for m in before['messages']], ['verbatim'] * len(words))
        self.memory.delete_source(suggestion)
        self.memory.style_reset()
        self.assertIsNone(self.memory.last_suggestion('PERSON_A'))
        self.assertEqual(len(self.fingerprints()), 2)
        for row in self.fingerprints():
            self.assertEqual(row['sent'], 0)
            for value in [row['digest'], *json.loads(row['content'])]:
                self.assertRegex(value, r'^[0-9a-f]{64}$')
        after = self.memory.style_update(chat, words)
        self.assertEqual([m['kind'] for m in after['messages']], ['verbatim'] * len(words))
        self.assertEqual(after['samples'], {'chats': 0, 'messages': 0})

    def test_pre_fingerprint_delivery_backfilled_on_bound_chat_deletion(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', 'Ｆｉｎｅ, tomorrow morning!')
        with self.store.write('person:PERSON_A') as db:
            db.execute("DELETE FROM sources WHERE kind='style-fingerprint'")
        self.memory.delete_source(origin)
        self.assertEqual(len(self.fingerprints()), 1)
        _, result = self.learn('PERSON_A', '二', ['fine!', 'tomorrow MORNING', 'unrelated'])
        self.assertEqual([m['kind'] for m in result['messages']], ['verbatim', 'verbatim', 'self'])

    def test_pruning_rolls_back_on_invalid_request_then_commits_on_legacy_update(self):
        origin, _ = self.learn('PERSON_A', '一', ['收到'])
        self.suggest(origin, '一', '收到')
        with self.assertRaises(Error):
            self.memory.style_update(origin, ['不存在'])
        self.assertEqual(len(self.samples()), 1)
        legacy = self.memory.source('PERSON_A', 'chat', '我：其他话')['source_id']
        result = self.memory.style_update(legacy, ['其他话'])
        self.assertEqual(result['status'], 'legacy_transcript_not_sampled')
        self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
        self.assertEqual(self.samples(), [])

    def test_person_scoped_substring_exclusion_and_recreation(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '好的那就明天见')
        # Deliberate tradeoff: even an independently written substring is excluded.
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

    def test_unrelated_update_retracts_across_sources_and_invalidates_caches(self):
        op = {'content': '[风格:句长] 短句'}
        self.learn('PERSON_A', '甲', ['甲', '乙', '丙'], ops=[op])
        origin, _ = self.learn('PERSON_A', '乙', ['丁', '戊'], ops=[op])
        self.suggest(origin, '乙', '甲和丁')
        self.assertTrue(self.voice('PERSON_B')['ready'])
        chat = self.chat('PERSON_A', '丙', ['甲和丁'])
        result = self.memory.style_update(chat, ['甲和丁'])
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 3})
        self.assertFalse(result['ready'])
        ctx = self.runtime.context('PERSON_B')
        self.assertFalse(ctx['cache_hit'])
        self.assertEqual(ctx['voice_style']['global'], {})
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['status'], 'pending')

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
        self.assertEqual(result['samples']['messages'], 1)
        self.assertEqual(result['messages'][0]['kind'], 'learning_was_off')
        self.memory.delete_source(b)
        self.assertEqual(self.memory.style_update(chat, ['晚安'])['samples']['messages'], 2)
        self.memory.delete_person('PERSON_B', self.store.revision('person:PERSON_B'))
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

    def test_retracted_reference_is_reported_but_invalid_reference_rolls_back(self):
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
        self.assertEqual(result['removed_source_refs'], [sid])
        self.assertNotIn(sid, canonical(self.samples()))
        self.assertIn(result['sample_source_id'], canonical(self.samples()))
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 5})
        self.assertEqual(self.voice()['global'], {'length': '句子较短'})
        with self.assertRaisesRegex(Error, 'saved SELF'):
            self.memory.style_update(chat, ['来了'], ops=[dict(op, source_refs=[sid])])

    def test_hmac_scope_all_windows_and_hidden_interfaces(self):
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
        self.assertEqual(row['digest'], mac(normalized))
        pieces = {normalized[i:i+n] for n in (1, 2, 3) for i in range(len(normalized)-n+1)}
        pieces.update(['收到', '明天一起走'])
        self.assertEqual(set(json.loads(row['content'])), {mac(w) for w in pieces})
        records = self.store.query('SELECT * FROM sources')
        for w in pieces | {word, normalized, '关闭时发的'}:
            self.assertNotIn(sha(w), canonical(records))
        listing = self.command('memory-list', dict(identifier='PERSON_A'))['result']
        for r in records:
            if 'fingerprint' in r['kind']:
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


if __name__ == '__main__':
    unittest.main()
