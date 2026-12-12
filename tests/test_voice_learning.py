"""Automatic voice learning from verified private chats."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.integrity import Error, Store, STYLE_FIELDS, canonical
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
        body = '\n'.join(['对方：这句只能留在私聊', *(f'我：{message}' for message in own)])
        return self.memory.profile_update(
            person, {'kind': 'chat', 'content': body, 'event_group': group}, [],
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

    def test_reset_preserves_profiles_switches_and_per_person_deltas(self):
        self.memory.profile_update('PERSON_A', {'kind': 'chat', 'content': '对方：我喜欢散步', 'event_group': '偏好'},
                                   [{'content': '[偏好] 喜欢散步', 'evidence_type': 'statement',
                                     'confidence': 'high', 'reason': 'preference'}], 1)
        self.learn('PERSON_A', '积累', ['好'], ops=[{'content': '[风格:表情] 少用表情'}],
                   tuning={'emoji': '有时加笑脸'})
        self.store.configure('global', {'style_learning': False, 'style_learning_notice': False}, 0)
        previous = self.memory.profile('PERSON_A')
        reply = self.command('style-reset', {})['result']
        self.assertEqual((reply['claims_removed'], reply['samples_removed']), (1, 1))
        self.assertEqual(self.memory.profile('PERSON_A'), previous)
        self.assertEqual(self.voice()['style_tuning'], {'emoji': '有时加笑脸'})
        self.assertFalse(self.voice()['style_learning'])
        self.assertFalse(self.voice()['style_learning_notice'])
        self.assertEqual(self.samples(), [])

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
