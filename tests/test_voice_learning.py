"""Automatic voice learning from verified private chats."""
from contextlib import closing
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.integrity import Error, Store, STYLE_FIELDS, canonical, sha
from social_reply import recover_bundle, restore
from sr.knowledge import Knowledge
from sr.memory import Memory
from sr.runtime import Runtime
from sr.voice import VOICE_END, VOICE_HEADER, render_voice, style_metrics, style_warnings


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
        return chat, self.own_style(chat, messages, ops=ops, tuning=tuning)

    def voice(self, person='PERSON_A'):
        return self.runtime.context(person)['voice_style']

    def samples(self):
        return self.store.query("SELECT id,content,event_group,sent,person_id FROM sources WHERE kind='style-sample'")

    def own_style(self, chat, messages, **kwargs):
        from itertools import groupby
        row = self.store.db.execute('SELECT digest,content FROM sources WHERE id=?', (chat,)).fetchone()
        groups = []
        if row and row['digest'].startswith('bubbles:'):
            bubbles = json.loads(row['content'])['bubbles']
            for speaker, rows in groupby(enumerate(bubbles, 1), lambda item: item[1]['speaker']):
                if speaker == '我':
                    groups.append(dict(bubbles=[n for n, _ in rows], adoption='own'))
        return self.memory.style_update(chat, messages, groups=groups, **kwargs)

    def test_edited_style_excludes_length_and_activates_after_own_text(self):
        self.suggest(self.chat('PERSON_A', '上', []), '上', '好的呀')
        chat = self.chat('PERSON_A', '下', ['好的'])
        result = self.command('style-update', dict(chat_source_id=chat, messages=['好的'],
            ops=[dict(content='[风格:句长] 短句'), dict(content='[风格:口头禅] 不加语气词')]))['result']
        self.assertEqual(result['messages'][0]['edits'], [dict(action='remove', text='呀')])
        self.assertEqual(result['samples'], dict(chats=0, messages=0))
        self.assertEqual(self.voice()['global'], {})
        self.learn('PERSON_A', '三', ['甲', '乙', '丙'])
        self.learn('PERSON_A', '四', ['丁', '戊'])
        self.assertEqual(self.voice()['global'], {'catchphrases': '不加语气词'})

    def test_a27_repeated_off_chat(self):
        first = self.chat('PERSON_A', '一', ['今天下雨'])
        raw = self.memory.source('PERSON_A', 'chat', '我：没带伞')
        self.store.configure('global', {'style_learning': False}, 0)
        for _ in range(2):
            self.assertEqual(first, self.chat('PERSON_A', '二', ['今天下雨']))
            self.assertEqual(raw['source_id'], self.memory.source('PERSON_A', 'chat', '我：没带伞')['source_id'])
        self.store.configure('global', {'style_learning': True}, 1)
        self.assertEqual(len(self.store.query("SELECT id FROM sources WHERE kind='style-off'")), 2)
        self.assertIsNone(self.own_style(first, ['今天下雨'])['sample_source_id'])
        self.assertIsNone(self.learn('PERSON_A', '三', ['今天下雨', '没带伞'])[1]['sample_source_id'])

    def test_a28_normalized_off(self):
        self.check_off_text_overlap('source-add', '我：我先睡啦！\n我：ＯＫ😊', ['我先睡啦', 'ok'])

    def test_a29_indented(self):
        self.check_off_text_overlap('profile-update', '我：今天下雨\n  对方：带把伞', ['今天下雨'])

    def test_a30_exhaustive_labels(self):
        from itertools import product
        from sr.memory import _off_text_bodies
        labels = [''.join(indent) + '{}' + colon for n in range(5)
                  for indent in product(' \t', repeat=n) for colon in ':：']
        for first, last in product(labels, repeat=2):
            content = '我：甲\n' + first.format('对方') + '乙\n' + last.format('我') + '丙'
            self.assertEqual(list(_off_text_bodies(content)), ['甲', '丙'], content)

    def test_a20_individual_and_group(self):
        self.suggest(self.chat('PERSON_A', '一', []), '一', '好的')
        chat = self.chat('PERSON_A', '二', ['好的', '没空'])
        items = self.memory.style_update(chat, ['好的', '没空'])['messages']
        self.assertEqual(items[0]['adoption'], 'verbatim')
        self.assertFalse(any(item['learnable'] for item in items))

        result = self.command('style-update', dict(chat_source_id=chat, messages=['好的', '没空'],
            groups=[dict(bubbles=[2, 3], adoption='own', version=1)]))['result']
        self.assertEqual([m['adoption'] for m in result['messages']], ['verbatim', 'own'])
        self.assertEqual(result['samples'], dict(messages=1, chats=1))
        self.assertEqual([m['text'] for m in json.loads(self.samples()[0]['content'])['messages']], ['没空'])

    def judge_run(self, proposal, sent, **decision):
        sid = self.suggest(self.chat('PERSON_A', '上', []), '上', proposal)['source_id']
        chat = self.save('PERSON_A', '下', [dict(speaker='我', text=w) for w in sent])
        request = dict(chat_source_id=chat, groups=[dict(bubbles=list(range(1, len(sent)+1)), **decision)])
        feedback = self.command('feedback-record', dict(request, identifier='PERSON_A',
                                suggestion_source_id=sid, cards=[]))['result']
        return feedback, self.command('style-update', request)['result']

    def check_trailing_edit(self, sent, line, mark):
        feedback, style = self.judge_run('明天见？', sent)
        self.assertEqual(feedback['result'], 'edited')
        self.assertEqual(feedback['user_parts'], [mark])
        self.assertEqual([m['user_parts'] for m in style['messages']],
                         [[mark] if i == line else [] for i in range(len(sent))])
        self.assertEqual(style['samples'], dict(messages=0, chats=0))
        saved = json.loads(self.samples()[0]['content'])['messages']
        self.assertEqual([(m['line'], m['edits']) for m in saved],
                         [(line, [dict(action='add', text=mark)])])

    def test_b1_original_then_new(self):
        self.check_trailing_edit(['明天见', '？', '！'], 2, '！')

    def test_b1_repeat(self):
        self.check_trailing_edit(['明天见', '？', '？'], 2, '？')

    def test_b1_reversed(self):
        self.check_trailing_edit(['明天见', '！', '？'], 1, '！')

    def test_b1_combined(self):
        self.check_trailing_edit(['明天见', '？！'], 1, '！')

    def test_b2_repeated_boundary(self):
        feedback, style = self.judge_run('走，走，走', ['走', '，', '走😊', '走'])
        self.assertEqual(feedback['result'], 'verbatim')
        self.assertTrue(all(m['adoption'] == 'verbatim' for m in style['messages']))
        self.assertFalse(self.samples())

    def test_b2_internal_emoji(self):
        feedback, style = self.judge_run('明天见', ['明天', '😊', '见'])
        self.assertEqual(feedback['result'], 'verbatim')
        self.assertFalse(any(m['learnable'] for m in style['messages']))
        self.assertFalse(self.samples())

    def test_r1_split_mark_with_suffix(self):
        feedback, style = self.judge_run('走，走，走', ['走', '，', '走，走！'])
        self.assertEqual(feedback['result'], 'verbatim')
        self.assertEqual([item['adoption'] for item in style['messages']], ['verbatim'] * 3)
        self.assertFalse(self.samples())

    def test_r1_standalone_mark_position(self):
        feedback, style = self.judge_run('为什么？还没到', ['为什么？还没到', '？'])
        self.assertEqual(feedback['result'], 'edited')
        self.assertEqual([item['user_parts'] for item in style['messages']], [[], ['？']])
        saved = json.loads(self.samples()[0]['content'])['messages']
        self.assertEqual([(m['line'], m['user_parts']) for m in saved], [(1, ['？'])])

    def test_r1_standalone_emoji_position(self):
        _, style = self.judge_run('今天😊见', ['今天😊见', '😊', '😊'])
        self.assertEqual([item['user_parts'] for item in style['messages']], [[], ['😊'], ['😊']])
        saved = json.loads(self.samples()[0]['content'])['messages']
        self.assertEqual([m['line'] for m in saved], [1, 2])

    def test_r1_a13_a15_unselected_group_is_validated(self):
        chat = self.save('PERSON_A', '下', [dict(speaker='我', text='我刚到'),
                         dict(speaker='对方', text='嗯'), dict(speaker='我', text='我先走')])
        for adoption, parts in [('restyled', []), ('restyled', ['稍等']), ('added', ['我刚到']),
                                ('own', ['稍等'])]:
            with self.subTest(adoption=adoption, parts=parts):
                groups = [dict(bubbles=[1], adoption='own'),
                          dict(bubbles=[3], adoption=adoption, user_parts=parts)]
                before = list(self.store.db.iterdump())
                error = self.command('style-update', dict(chat_source_id=chat, messages=['我刚到'],
                                                           groups=groups), code=1)
                self.assertIn('user_parts', error['message'])
                self.assertEqual(list(self.store.db.iterdump()), before)

    def test_r1_invalid_fragment_even_when_code_matches(self):
        sid = self.suggest(self.chat('PERSON_A', '上', []), '上', '明天见')['source_id']
        chat = self.chat('PERSON_A', '下', ['明天见'])
        request = dict(chat_source_id=chat, groups=[dict(bubbles=[2], adoption='added', user_parts=['下次'])])
        for command, args in [('feedback-record', dict(request, identifier='PERSON_A',
                               suggestion_source_id=sid, cards=[])), ('style-update', request)]:
            with self.subTest(command=command):
                before = list(self.store.db.iterdump())
                error = self.command(command, args, code=1)
                self.assertIn('user_parts', error['message'])
                self.assertEqual(list(self.store.db.iterdump()), before)

    def test_r1_code_restyle_overrides_model_partial(self):
        feedback, style = self.judge_run('好的呀', ['好的'], adoption='partial')
        self.assertEqual(feedback['result'], 'edited')
        for item in (feedback, style['messages'][0]):
            self.assertEqual((item['judged_by'], item['adoption']), ('code', 'restyled'))
            self.assertEqual(item['edits'], [dict(action='remove', text='呀')])
        saved = json.loads(self.samples()[0]['content'])['messages']
        self.assertEqual(saved[0]['edits'], [dict(action='remove', text='呀')])
        self.assertEqual(style['samples'], dict(messages=0, chats=0))

    def test_groups_split_priority_and_atomicity(self):
        self.suggest(self.chat('PERSON_A', '一', []), '一', '好的呀')
        chat = self.save('PERSON_A', '二', [dict(speaker=person, text=words) for person, words in
                         [('我','好的'), ('我','明天'), ('对方','嗯'), ('我','周日行吗'), ('对方','行'), ('我','那我先走')]])
        groups = [dict(bubbles=[1, 2], adoption='partial', version=1), dict(bubbles=[4], adoption='own'),
                  dict(bubbles=[6], adoption='added', user_parts=['先走'])]
        messages = ['好的', '明天', '周日行吗', '那我先走']
        before = list(self.store.db.iterdump())
        for bad in ([groups[0], groups[0]], [dict(groups[0], bubbles=[1])],
                    [dict(groups[0], bubbles=[1, 2, 4])], [dict(groups[0], bubbles=[3])],
                    [dict(groups[0], version=2)], [*groups[:2], dict(groups[2], user_parts=['周日'])]):
            with self.subTest(bad=bad), self.assertRaises(Error):
                self.memory.style_update(chat, messages, groups=bad)
            self.assertEqual(before, list(self.store.db.iterdump()))
        result = self.memory.style_update(chat, messages, groups=groups)
        self.assertEqual([m['adoption'] for m in result['messages']], ['restyled', 'partial', 'own', 'added'])
        self.assertEqual(result['samples'], dict(chats=1, messages=1))
        self.assertEqual(result['messages'][0]['edits'], [dict(action='remove', text='呀')])
        self.assertEqual(result['messages'][-1]['user_parts'], ['先走'])

    def test_a22_sticker_round_trip(self):
        for n, sticker in enumerate([dict(type='sticker'), dict(type='sticker', caption='我自己打的吗')]):
            with self.subTest(sticker=sticker):
                sid = self.suggest(self.chat('PERSON_A', f'上{n}', [f'来源{n}']), f'上{n}', '建议')
                chat = self.save('PERSON_A', f'下{n}', [dict(speaker='我', **sticker)])
                data = self.command('feedback-record', dict(identifier='PERSON_A', chat_source_id=chat,
                    suggestion_source_id=sid['source_id'], sent_reply=sticker))['result']
                self.assertEqual((data['result'], data['learnable']), ('unused', False))
                stored = self.store.db.execute("SELECT content FROM sources WHERE kind='suggestion-result' ORDER BY rowid DESC").fetchone()
                self.assertEqual(json.loads(stored[0])['sent_reply'], sticker)
                result = self.command('style-update', dict(chat_source_id=chat, messages=[sticker],
                    groups=[dict(bubbles=[1], adoption='own')]))['result']
                self.assertEqual(result['samples'], dict(chats=0, messages=0))
                self.assertFalse(result['show_notice'])
                self.assertIsNone(result['sample_source_id'])
        self.assertEqual(self.learn('PERSON_A', '文字', ['[表情包]'])[1]['samples']['messages'], 1)

    def test_group_feedback_version_and_binding(self):
        first = self.chat('PERSON_A', '上', [])
        sid = self.suggest(first, '上', '吃饭')
        self.suggest(first, '上', '散步')
        chat = self.chat('PERSON_A', '下', ['我想慢慢走'])
        req = dict(identifier='PERSON_A', chat_source_id=chat, suggestion_source_id=sid['source_id'], cards=[],
                   groups=[dict(bubbles=[2], adoption='restyled', user_parts=['慢慢'], version=2)])
        with self.assertRaises(Error):
            self.memory.feedback_record(**req, sent_reply='别人的慢慢')
        reply = self.command('feedback-record', req)['result']
        self.assertEqual((reply['judged_by'], reply['suggestion_version'], reply['user_parts']), ('model', 2, ['慢慢']))

    def test_a25_no_model_unresolved(self):
        chat = self.chat('PERSON_A', '一', ['今天下雨'])
        self.assertIsNone(self.memory.style_update(chat, ['今天下雨'])['sample_source_id'])

    def test_issue19_delivery_ack(self):
        _, first = self.learn('PERSON_A', '一', ['先走咯'])
        self.assertTrue(first['show_notice'])
        self.assertFalse(self.voice()['notice_shown'])
        _, retry = self.learn('PERSON_A', '二', ['好呀'])
        self.assertTrue(retry['show_notice'])
        self.command('style-notice-ack', {})
        self.assertTrue(self.voice()['notice_shown'])
        before = self.store.db.total_changes, self.store.revision('person:SELF')
        self.command('style-notice-ack', {})
        self.assertEqual(before, (self.store.db.total_changes, self.store.revision('person:SELF')))
        _, later = self.learn('PERSON_A', '三', ['回家了'])
        self.assertFalse(later['show_notice'])

    def test_issue20_id_selects_second_identical_bubble(self):
        chat = self.save('PERSON_A', '一', [dict(speaker='我', text='哈哈', id=i) for i in ('a', 'b')])
        request = dict(chat_source_id=chat, groups=[dict(bubbles=[1, 2], adoption='own')], messages=[dict(id='b', text='哈哈')])
        result = self.command('style-update', request)['result']
        self.assertEqual([m['line'] for m in result['messages']], [2])
        legacy = self.command('style-update', dict(chat_source_id=chat, messages=['哈哈']))['result']
        self.assertEqual([m['line'] for m in legacy['messages']], [1])
        self.assertEqual(json.loads(self.samples()[0]['content'])['messages'][0]['line'], 1)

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
                self.own_style(chat, messages)
        self.assertEqual(self.samples(), [])
        with self.assertRaisesRegex(Error, 'private chat'):
            self.own_style(self.memory.source('PERSON_A', 'chat', '我：好呀', sent=False)['source_id'],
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
        own = ['等你忙完我们再聊', '又加班？', '请你奶茶', '忙完了请你喝杯奶茶吧', '收到']
        bubbles = []
        for i, word in enumerate(own):
            if i != 2:
                bubbles.append(dict(speaker='对方', text='嗯'))
            bubbles.append(dict(speaker='我', text=word))
        chat = self.save('PERSON_A', '跟进', bubbles)
        result = self.command('style-update', {'chat_source_id': chat, 'messages': own, 'groups': [dict(bubbles=[7], adoption='own'), dict(bubbles=[9], adoption='own')]})['result']
        self.assertEqual(result['suggestion_source_id'], suggestion['source_id'])
        self.assertEqual([item['kind'] for item in result['messages']], ['verbatim'] * 3 + ['self', 'self'])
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
        receipt = self.own_style(chat, ['等你忙完再聊'], ops=[{'content': '[风格:句长] 常用短句'}],
                                           tuning={'length': '短一点'})
        self.assertEqual(receipt['messages'][0]['kind'], 'verbatim')
        self.assertIsNone(receipt['sample_source_id'])
        self.assertFalse(receipt['show_notice'])
        self.assertFalse(self.voice()['notice_shown'])
        self.assertEqual(self.store.get_config('PERSON_A'), {})
        self.assertEqual(self.samples(), [])

    def test_punctuation_only_never_starts_learning(self):
        words = ['？？', '…！']
        chat = self.chat('PERSON_A', '一', words)
        result = self.command('style-update', dict(chat_source_id=chat, groups=[dict(bubbles=[2, 3], adoption='own')],
                              messages=words, ops=[dict(content='[风格:标点] 连用问号')]))['result']
        self.assertEqual(result['samples'], {'chats': 0, 'messages': 0})
        self.assertFalse(any(m['learnable'] for m in result['messages']))
        self.assertFalse(result['show_notice'])
        self.assertIsNone(result['sample_source_id'])
        self.assertEqual(self.samples(), [])

    def test_punctuation_does_not_unlock_style_but_attached_marks_survive(self):
        op = dict(content='[风格:标点] 句末连用问号')
        self.learn('PERSON_A', '一', ['甲', '乙', '丙', '丁'], ops=[op])
        _, standalone = self.learn('PERSON_A', '二', ['？？'], ops=[op])
        self.assertEqual(standalone['samples'], {'chats': 1, 'messages': 4})
        self.assertFalse(standalone['ready'])
        self.assertEqual(self.voice()['global'], {})
        _, mixed = self.learn('PERSON_A', '三', ['到了吗？？', '！'], ops=[op])
        self.assertEqual([m['learnable'] for m in mixed['messages']], [True, True])
        self.assertEqual(mixed['samples'], {'chats': 2, 'messages': 5})
        self.assertTrue(mixed['ready'])
        self.assertEqual(self.voice()['global'], {'punctuation': '句末连用问号'})
        sample = next(s for s in self.samples() if s['id'] == mixed['sample_source_id'])
        self.assertEqual([m.get('text') for m in json.loads(sample['content'])['messages']], ['到了吗？？', None])

    def test_punctuation_in_existing_samples_does_not_count(self):
        self.learn('PERSON_A', '一', ['甲', '乙', '丙', '丁'])
        chat = self.chat('PERSON_A', '二', ['？？'])
        old = dict(person_id='PERSON_A', chat_source_id=chat, messages=[dict(line=1, text='？？', kind='self')])
        with self.store.write('person:SELF') as db:
            self.memory._insert_source(db, 'SELF', 'style-sample', canonical(old), sha(chat), '二')
        self.assertEqual(self.voice()['samples'], {'chats': 1, 'messages': 4})
        self.assertFalse(self.voice()['ready'])

    def test_independent_chats_and_message_threshold_and_notice(self):
        op = {'content': '[风格:句长] 喜用短句'}
        first, receipt = self.learn('PERSON_A', '第一轮', ['好啊', '明白', '可以'], ops=[op])
        self.assertTrue(receipt['show_notice'])
        self.command('style-notice-ack', {})
        self.assertFalse(self.own_style(first, ['好啊'])['show_notice'])
        self.assertFalse(self.voice()['ready'])
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['confidence'], 'low')
        more = self.chat('PERSON_A', '第二轮', ['没事', '在呢'])
        self.own_style(more, ['没事'], ops=[op])
        self.assertEqual(self.voice()['samples'], {'chats': 2, 'messages': 4})
        self.assertFalse(self.voice()['ready'])
        self.assertEqual(self.voice()['global'], {})
        self.own_style(more, ['没事', '在呢'], ops=[op])
        self.assertEqual(self.voice()['samples'], {'chats': 2, 'messages': 5})
        self.assertTrue(self.voice()['ready'])
        self.assertEqual(self.voice()['global'], {'length': '喜用短句'})
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['status'], 'active')
        self.assertTrue(self.voice()['notice_shown'])
        self.assertFalse(self.own_style(more, ['在呢'])['show_notice'])
        self.assertEqual(self.voice()['samples']['messages'], 5)

    def test_one_event_with_five_messages_stays_inactive_and_overlaps_are_deduplicated(self):
        own = ['一', '二', '三', '四', '五']
        self.learn('PERSON_A', '同一聊天', own, ops=[{'content': '[风格:标点] 常省略句号'}])
        self.learn('PERSON_A', '同一聊天', own[1:], ops=[{'content': '[风格:标点] 常省略句号'}])
        self.assertEqual(self.voice()['samples'], {'chats': 1, 'messages': 5})
        self.assertFalse(self.voice()['ready'])
        self.assertEqual(self.voice()['global'], {})

    def test_one_topic_across_rounds_and_explicit_tuning(self):
        for number, words in enumerate((['一呀', '二呀'], ['三呀', '四呀', '五呀'])):
            source = self.memory.profile_update('PERSON_A',
                dict(kind='chat', event_group=f'轮{number}',
                     bubbles=[dict(speaker='我', text=w, chat_id='同一话题') for w in words]),
                [], self.store.revision('person:PERSON_A'))['source_id']
            self.own_style(source, words)
        context = self.runtime.context('PERSON_A')
        self.assertEqual(context['chat_id'], '同一话题')
        self.assertEqual(context['voice_style']['tuning_samples'], {'chats': 1, 'messages': 5})
        self.assertFalse(context['voice_style']['tuning_ready'])
        self.store.configure('PERSON_A', {'style_tuning_explicit': {'length': '对这人短一点'}}, 0)
        self.assertEqual(self.voice('PERSON_A')['style_tuning'], {'length': '对这人短一点'})

    def test_persona_round_trip_and_wrong_target_filter(self):
        from sr.memory import check_card

        self.store.configure('SELF', {'persona': '从容一点'}, 0)
        self.store.configure('PERSON_A', {'persona': '简洁一点', 'tone': '自然'}, 0)
        expected = {'global': {'text': '从容一点', 'source': 'SELF'},
                    'person': {'text': '简洁一点', 'source': 'PERSON_A'}}
        self.assertEqual(self.runtime.context('PERSON_A')['personas'], expected)
        self.assertEqual(self.runtime.status('PERSON_A')['personas'], expected)
        card = self.memory.profile_card('PERSON_A')
        self.assertIn('简洁一点', check_card('PERSON_A', card)['voice'])
        mixed = card.replace('单人形象 [PERSON_A]', '单人形象 [PERSON_B]')
        checked = check_card('PERSON_A', mixed)
        self.assertIn('从容一点', checked['voice'])
        self.assertNotIn('简洁一点', checked['voice'])
        self.memory.style_reset()
        self.assertEqual(self.store.get_config('PERSON_A')['persona'], '简洁一点')
        self.store.configure('PERSON_A', {'persona': None}, self.store.revision('config:PERSON_A'))
        self.assertEqual(self.store.get_config('PERSON_A')['tone'], '自然')
        self.assertNotIn('persona', self.store.get_config('PERSON_A'))
        with self.assertRaises(Error):
            self.store.configure('global', {'persona': '很轻松'}, 0)

    def test_other_style_requires_two_topics_and_downgrades_after_delete(self):
        def source(topic):
            return self.memory.profile_update('PERSON_A', dict(kind='chat', event_group=topic,
                bubbles=[dict(speaker='对方', text=topic + '我今天很好', chat_id=topic)]),
                [], self.store.revision('person:PERSON_A'))['source_id']

        first, second = source('早餐'), source('午餐')
        def claim(identifier, title, sources):
            return self.memory.claim(identifier, '[对方说话风格] ' + title, sources, 'fact',
                                     'medium', 'stable_pattern', self.store.revision('person:' + identifier))

        with self.assertRaises(Error):
            claim('PERSON_A', '常用短句', [first])
        with self.assertRaises(Error):
            claim('SELF', '常用短句', [first, second])
        for title in ('常用短句', '爱用逗号', '较少用表情'):
            claim('PERSON_A', title, [first, second])
        with self.assertRaises(Error):
            claim('PERSON_A', '不加句号', [first, second])
        self.memory.delete_source(first)
        self.assertEqual([c['status'] for c in self.memory.profile('PERSON_A')['claims']], ['pending'] * 3)
        self.assertEqual(self.runtime.context('PERSON_A')['profile']['claims'], [])
        self.assertIn('待核实', self.memory.profile_card('PERSON_A'))

    def test_tuning_is_isolated_and_does_not_duplicate_global_style(self):
        op = {'content': '[风格:句长] 多数是短句'}
        self.learn('PERSON_A', '甲', ['甲一', '甲二', '甲三'], ops=[op],
                   tuning={'length': '多数是短句', 'emoji': '小林专属表情'})
        self.learn('PERSON_B', '乙', ['乙一', '乙二'], ops=[op], tuning={'humor': '阿哲专属语气'})
        self.assertEqual(self.store.get_config('PERSON_A')['style_tuning'], {'emoji': '小林专属表情'})
        self.assertNotIn('style_tuning', self.store.get_config('SELF'))
        self.assertEqual(self.voice('PERSON_B')['style_tuning'], {})
        self.assertFalse(self.voice('PERSON_B')['tuning_ready'])
        self.learn('PERSON_B', '乙第二次', ['乙三', '乙四', '乙五'])
        self.assertEqual(self.voice('PERSON_B')['style_tuning'], {'humor': '阿哲专属语气'})
        for output in (canonical(self.runtime.context('PERSON_B')), self.memory.profile_card('PERSON_B'),
                       canonical(self.runtime.status('PERSON_B'))):
            self.assertNotIn('小林专属表情', output)
        self.learn('PERSON_A', '甲第二次', ['甲四', '甲五'])
        self.assertIn('小林专属表情', self.memory.profile_card('PERSON_A'))
        self.assertEqual(self.runtime.context('PERSON_A')['profile']['claims'], [])
        self.assertEqual(self.runtime.context('PERSON_A')['user_profile']['claims'], [])

    def test_partial_archive_ignores_restyled_samples_for_topic_counts(self):
        for order, expected in (
                (('own', 'edit'), [1, 1, 1]),
                (('edit', 'own'), [1, 1, 1]),
                (('edit',), [0, 0])):
            with self.subTest(order=order):
                self.memory.style_reset()
                topic = '合成话题' + '-'.join(order)
                first_group = topic + '上轮'
                first = self.save('PERSON_A', first_group, [
                    {'speaker': '对方', 'text': first_group},
                    {'speaker': '我', 'text': '我先去买菜'},
                ])
                if 'own' in order:
                    self.own_style(first, ['我先去买菜'], chat_id=topic)
                self.suggest(first, first_group, '好的呀')
                second_group = topic + '下轮'
                second = self.save('PERSON_A', second_group, [
                    {'speaker': '对方', 'text': second_group},
                    {'speaker': '我', 'text': '好的'},
                ])
                restyled = self.memory.style_update(second, ['好的'], chat_id=topic)
                self.assertEqual(restyled['messages'][0]['edits'], [{'action': 'remove', 'text': '呀'}])
                sources = {'own': first, 'edit': second}
                counts = [self.voice()['samples']]
                for kind in order:
                    self.memory.delete_source(sources[kind])
                    counts.append(self.voice()['samples'])
                self.assertEqual(counts, [{'chats': count, 'messages': int('own' in order)}
                                          for count in expected])

    def test_partial_topic_archive_counts_messages_without_a_live_link(self):
        for keep in (True, False):
            with self.subTest(keep_remaining_sample=keep):
                self.memory.style_reset()
                topic = f'同一个话题{keep}'
                first, a = self.learn('PERSON_A', topic, [f'第一条原创消息{keep}'])
                second, b = self.learn('PERSON_A', topic, [f'第二条原创消息{keep}'])
                expected = {'chats': 1, 'messages': 2}
                self.assertEqual(self.voice()['samples'], expected)
                live = self.samples()
                self.memory.delete_source(first)
                self.assertEqual(self.voice()['samples'], expected)
                row = self.store.query("SELECT * FROM sources WHERE kind='style-archive'")[0]
                archive = json.loads(row['content'])
                serialized = json.dumps(row, ensure_ascii=False)
                self.assertEqual(row['person_id'], None)
                for value in ('PERSON_A', first, second, topic, a['sample_source_id'], b['sample_source_id']):
                    self.assertNotIn(value, serialized)
                for live_row in live:
                    self.assertNotEqual(row['event_group'], live_row['event_group'])
                self.assertFalse(archive['messages'][0]['count_chat'])
                self.memory.delete_source(second, delete_samples=not keep)
                self.assertEqual(self.voice()['samples'],
                                 expected if keep else {'chats': 0, 'messages': 1})

    def test_archives_preserve_global_counts_without_person_or_source_links(self):
        first, first_receipt = self.learn('PERSON_A', '甲事件', ['第一条原创', '第二条原创'])
        second, second_receipt = self.learn('PERSON_B', '乙事件', ['第三条原创'])
        self.memory.delete_source(first)
        self.memory.delete_person('PERSON_B', self.store.revision('person:PERSON_B'))
        rows = self.store.query("SELECT * FROM sources WHERE kind='style-archive'")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['person_id'] is None for row in rows))
        payload = repr(rows)
        for value in ('PERSON_A', 'PERSON_B', first, second, '甲事件', '乙事件',
                      first_receipt['sample_source_id'], second_receipt['sample_source_id']):
            self.assertNotIn(value, payload)
        self.assertEqual(self.voice()['samples'], {'chats': 2, 'messages': 3})
        self.assertEqual(self.voice('PERSON_A')['tuning_samples'], {'chats': 0, 'messages': 0})
        self.memory.style_reset()
        self.assertEqual(self.voice()['samples'], {'chats': 0, 'messages': 0})
        self.assertFalse(self.store.query("SELECT 1 FROM sources WHERE kind='style-archive'"))

    def test_source_and_person_deletion_rebuild_style_and_invalidate_other_caches(self):
        op = {'content': '[风格:标点] 句尾少加标点'}
        a, first = self.learn('PERSON_A', '甲一', ['甲回一', '甲回二', '甲回三'], ops=[op],
                              tuning={'punctuation': '对甲用问号'})
        self.learn('PERSON_B', '乙一', ['乙回一', '乙回二'], ops=[op])
        self.assertTrue(self.voice('PERSON_B')['ready'])
        self.memory.delete_source(a, delete_samples=True)
        result = self.runtime.context('PERSON_B')
        self.assertFalse(result['cache_hit'])
        self.assertEqual(result['voice_style']['samples'], {'chats': 1, 'messages': 2})
        self.assertFalse(result['voice_style']['ready'])
        self.assertEqual(self.memory.profile('SELF')['claims'][0]['confidence'], 'low')
        self.assertNotIn(first['sample_source_id'], [sample['id'] for sample in self.samples()])
        _, remaining_a = self.learn('PERSON_A', '甲二', ['甲补一'], ops=[op])
        self.learn('PERSON_B', '乙二', ['乙回三', '乙回四', '乙回五'], ops=[op])
        self.memory.delete_person('PERSON_A', self.store.revision('person:PERSON_A'), delete_samples=True)
        current = self.voice('PERSON_B')
        self.assertEqual(current['samples'], {'chats': 2, 'messages': 5})
        self.assertEqual(current['global'], {'punctuation': '句尾少加标点'})
        self.assertNotIn(remaining_a['sample_source_id'], [sample['id'] for sample in self.samples()])
        self.assertEqual(self.store.get_config('PERSON_A'), {})
        for sample in self.samples():
            self.memory.delete_source(sample['id'])
        self.assertEqual(self.memory.profile('SELF')['claims'], [])

    def test_metrics_need_the_threshold_prefer_this_person_and_hold_no_text(self):
        self.learn('PERSON_A', '甲一', ['在忙 晚点说', '好 我看看', '行'])
        self.assertIsNone(self.voice('PERSON_A')['metrics'])
        self.learn('PERSON_A', '甲二', ['到了 你下来', '嗯嗯 可以'])
        self.learn('PERSON_B', '乙一', ['今天真的好累呀😄。', '那我们下次再约吧。', '我先去洗澡啦。'])
        self.learn('PERSON_B', '乙二', ['你到家了没有呢。', '早点休息哦😄。'])
        first, second = (self.voice(person)['metrics'] for person in ('PERSON_A', 'PERSON_B'))
        self.assertEqual(first, {'messages': 5, 'median_chars': 4, 'p75_chars': 5, 'end_period_rate': 0,
                                 'space_break_rate': 0.8, 'particle_rate': 0, 'emoji_rate': 0})
        self.assertEqual((second['end_period_rate'], second['particle_rate'], second['emoji_rate']), (1, 0.8, 0.4))
        # A person without enough samples falls back to how the user writes overall.
        self.memory.person('PERSON_C')
        self.assertEqual(self.voice('PERSON_C')['metrics']['messages'], 10)

    def test_metrics_from_context_always_pass_the_reply_check(self):
        # NFKC turns this one character into four, so a stored message can measure far longer than it was sent.
        self.learn('PERSON_A', '一', ['甲' + '㍿' * 250_000, '好呀'])
        self.learn('PERSON_A', '二', ['乙' + '㍿' * 250_000, '我到了'])
        self.learn('PERSON_A', '三', ['马上走'])
        metrics = self.command('context', {'identifier': 'PERSON_A'})['result']['voice_style']['metrics']
        self.assertEqual(metrics['p75_chars'], 1_000_001)
        checked = self.command('check-reply', {'reply': '好', 'config': {}, 'style_metrics': metrics}, storage=False)
        self.assertEqual(checked['result'], {'violations': [], 'style_warnings': []})

    def test_style_warnings_only_flag_clear_departures(self):
        quiet = style_metrics([{'event_group': 'a', 'messages': [
            {'text': words} for words in ('在忙 晚点说', '好 我看看', '行', '到了 你下来', '嗯嗯 可以')]}])
        self.assertEqual(style_warnings('周六 三点看展', quiet), [])
        self.assertEqual(style_warnings('好的呀。', quiet),
                         ['the user rarely ends with a full stop', 'the user rarely uses these particles'])
        self.assertEqual(style_warnings('哈哈[偷笑]', quiet), ['more emoji than the user usually sends'])
        # Ellipses are not full stops, and habits from Chinese do not apply to other languages.
        self.assertEqual(style_warnings('行吧。。。', quiet), [])
        self.assertEqual(style_warnings('Sounds good, see you at the station on Saturday afternoon.', quiet), [])
        self.assertIsNone(style_metrics([{'event_group': 'a', 'messages': [{'text': 'ok'}] * 9}]))
        for edge in ({'p75_chars': 0}, {'p75_chars': 2 ** 53}, {'emoji_rate': 0}, {'emoji_rate': 1}):
            self.assertIsInstance(style_warnings('好', {**quiet, **edge}), list)
        out_of_range = [{**quiet, key: value} for key in ('p75_chars', 'emoji_rate')
                        for value in (-1, 2 ** 53 + 1, 10 ** 400, float('inf'), float('nan'), True)]
        for broken in ({}, [], {'p75_chars': '5'}, {**quiet, 'particle_rate': 1.01}, *out_of_range):
            with self.assertRaises(Error):
                style_warnings('好', broken)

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
        return self.memory.suggestion_record('PERSON_A', [message], ['V20'], 'daily', number, group, chat)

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
        result = self.own_style(chat, own)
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
            result = self.own_style(chat, own)
        self.assertEqual(result['samples'], {'chats': 1, 'messages': 2})

    def test_full_saved_group_before_selection(self):
        self.suggest(self.chat('PERSON_A', '一', []), '一', '收到啦明天见')
        chat = self.chat('PERSON_A', '二', ['收到啦', '明天见'])
        self.assertIsNone(self.own_style(chat, ['收到啦'])['sample_source_id'])
        split = self.save('PERSON_A', '三', [dict(speaker='我', text='收到啦'),
                                             dict(speaker='对方', text='好'), dict(speaker='我', text='明天见')])
        self.assertEqual(self.own_style(split, ['收到啦', '明天见'])['samples']['messages'], 2)

    def test_a25_round_window_counts_only_deliveries(self):
        phrase = '雪山脚下'
        self.suggest(self.chat('PERSON_A', '一', []), '一', phrase)
        for i in range(31):
            self.chat('PERSON_A', f'空{i}', [f'无建议{i}'])
        for i in range(1, 31):
            group = f'组{i}'
            self.suggest(self.chat('PERSON_A', group, [group]), group, '走吧', i + 1)
            if i >= 29:
                chat = self.chat('PERSON_A', f'回{i}', [phrase, f'补{i}'])
                item = self.memory.style_update(chat, [phrase])['messages'][0]
                self.assertEqual(item['adoption'], 'verbatim' if i == 29 else None)
                self.assertFalse(item['learnable'])
                result = self.own_style(chat, [phrase])
                self.assertEqual(result['messages'][0]['learnable'], i == 30)

    def test_a25_version_age_at_processing(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        chat = self.chat('PERSON_A', '一', [])
        with patch('sr.memory.now', return_value=(now - timedelta(days=31)).isoformat()):
            self.suggest(chat, '一', '雪山脚下')
        with patch('sr.memory.now', return_value=(now - timedelta(days=30)).isoformat()):
            self.suggest(chat, '一', '江南水乡')
        with patch('sr.memory.now', return_value=now.isoformat()):
            words = ['雪山脚下', '江南水乡']
            sent = self.chat('PERSON_A', '二', words)
            items = self.memory.style_update(sent, words)['messages']
            self.assertEqual([item['adoption'] for item in items], [None, 'verbatim'])
            self.assertFalse(any(item['learnable'] for item in items))
            result = self.own_style(sent, words)
        self.assertEqual([m['learnable'] for m in result['messages']], [True, False])

    def test_options_and_versions(self):
        options = ['冬天', '夏日', '春风', '秋雨', '晴朗']
        chat = self.chat('PERSON_A', '选', [])
        for replies in [options[:3], options[3:4], options[4:]]:
            self.memory.suggestion_record('PERSON_A', replies, ['V20'], 'daily', 1, '选', chat)
        _, receipt = self.learn('PERSON_A', '发', options)
        self.assertEqual([m['suggestion_version'] for m in receipt['messages']], [1, 1, 1, 2, 3])
        self.assertEqual(self.samples(), [])

    def test_cross_version_punctuation_and_no_provenance_records(self):
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '明天去吗？公园见')
        self.suggest(origin, '一', '明天去吗，公园见')
        _, result = self.learn('PERSON_A', '二', ['明天去吗', '公园见'])
        self.assertFalse(any(m['learnable'] for m in result['messages']))
        self.assertIsNone(result['sample_source_id'])
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '三', ['先睡啦'])
        kinds = self.store.query('SELECT DISTINCT kind FROM sources ORDER BY kind')
        self.assertEqual([r['kind'] for r in kinds], ['chat', 'style-off', 'suggestion'])
        self.assertEqual(self.store.query("SELECT content FROM sources WHERE kind='style-off'"), [{'content': ''}])
        self.assertFalse(self.store.query("SELECT 1 FROM config WHERE typeof(scope)='blob'"))

    def test_reset_and_delete_suggestion(self):
        text = '小河边散步'
        self.suggest(self.chat('PERSON_A', '一', []), '一', text)
        row = self.store.query("SELECT id,digest FROM sources WHERE kind='suggestion'")[0]
        self.assertEqual(row['digest'], sha('一'))
        self.assertTrue(self.learn('PERSON_B', '二', [text])[1]['sample_source_id'])
        self.memory.style_reset()
        chat, receipt = self.learn('PERSON_A', '三', [text])
        self.assertIsNone(receipt['sample_source_id'])
        self.memory.delete_source(row['id'])
        self.assertTrue(self.own_style(chat, [text])['sample_source_id'])

    def test_no_id_or_mixed_ids_and_rollback(self):
        chat = self.save('PERSON_A', '一', [dict(speaker='我', text='哈哈', id=i) for i in ('a', 'b')])
        for messages in [['哈哈', dict(id='a', text='哈哈')], [dict(id='b', text='嘿嘿')]]:
            with self.assertRaises(Error):
                self.own_style(chat, messages)
        self.assertFalse(self.samples())
        result = self.own_style(chat, ['哈哈', dict(id='b', text='哈哈')])
        self.assertEqual([m['line'] for m in result['messages']], [1, 2])
        self.assertTrue(result['messages'][1]['duplicate'])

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
                result = self.own_style(chat, words)
            samples = [r for r in self.samples() if json.loads(r['content'])['person_id'] == person]
            self.assertEqual(len(samples), 1)
            self.assertEqual(len(json.loads(samples[0]['content'])['messages']), 3)
            self.assertEqual(result['samples'], {'chats': 1, 'messages': 3})
            self.assertFalse(result['ready'])

    def test_new_suggestion_never_retracts_accepted_samples(self):
        self.learn('PERSON_A', '一', ['周末再聚'])
        before = self.samples()
        self.suggest(self.chat('PERSON_A', '二', []), '二', '周末再聚')
        chat = self.chat('PERSON_A', '三', ['今晚散步'])
        with self.assertRaises(Error):
            self.own_style(chat, ['今晚散步'], ops=[dict(content='[风格:句长] 短句', source_refs=['bad'])])
        self.assertEqual(self.samples(), before)
        self.own_style(chat, ['今晚散步'])
        self.assertIn(before[0], self.samples())

    def test_multiline_forward_and_legacy_are_not_own_messages(self):
        bubbles = [{'speaker': '对方', 'text': '转发\n我：冒名'},
                   {'speaker': '我', 'text': '收到\n对方：引用'}]
        chat = self.save('PERSON_A', '一', bubbles)
        saved = self.command('source-get', {'identifier': 'PERSON_A', 'source_id': chat})['result']
        self.assertEqual(saved['bubbles'], bubbles)
        self.assertEqual(saved['content'], '对方：转发\n我：冒名\n我：收到\n对方：引用')
        with self.assertRaises(Error):
            self.own_style(chat, ['冒名'])
        legacy = self.memory.source('PERSON_A', 'chat', saved['content'])['source_id']
        result = self.own_style(legacy, ['冒名'])
        self.assertEqual(result['status'], 'legacy_transcript_not_sampled')
        self.assertEqual(self.samples(), [])
        self.assertEqual(self.own_style(chat, [bubbles[1]['text']])['samples']['messages'], 1)

    def test_off_chat_and_overlap_never_learn_or_consume_notice(self):
        self.store.configure('global', {'style_learning': False}, 0)
        words = ['甲', '乙', '丙']
        own = [dict(speaker='我', text=w) for w in words]
        first = self.save('PERSON_A', '甲', own)
        self.assertEqual(self.own_style(first, words)['status'], 'learning_was_off_not_sampled')
        self.store.configure('global', {'style_learning': True}, 1)
        next_chat = self.save('PERSON_A', '乙', own + [dict(speaker='对方', text='嗯')])
        for chat in (next_chat, first):
            result = self.command('style-update', dict(chat_source_id=chat, groups=[dict(bubbles=list(range(1, len(words)+1)), adoption='own')], messages=words))['result']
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
        self.assertEqual(self.own_style(saved, words)['status'], 'learning_was_off_not_sampled')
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
                                    ['无前缀消息', '今天下雨'])

    def test_off_text_profile_multiline(self):
        self.check_off_text_overlap('profile-update', '我：明天见\n记得带伞\n对方：好', ['明天见\n记得带伞'])

    def test_off_text_source_multiline(self):
        self.check_off_text_overlap('source-add', '我：明天见\n记得带伞\n对方：好', ['明天见\n记得带伞'])

    def test_off_text_middle_line_only(self):
        self.check_off_text_overlap('profile-update', '明天见\n记得带伞\n别迟到', ['记得带伞'])

    def test_off_text_initial_and_final_blocks(self):
        self.check_off_text_overlap('source-add', '第一行\r\n第二行\r\n对方: 好\n我: 甲\n\n乙',
                                    ['第一行\n第二行', '甲\n\n乙'])

    def test_a28_only_exact_off_text_until_source_deletion(self):
        self.store.configure('global', {'style_learning': False}, 0)
        first = self.chat('PERSON_A', '关', ['我先睡啦'])
        second = self.memory.source('PERSON_A', 'chat', '对方：好啊\n我：我先睡啦！')['source_id']
        self.store.configure('global', {'style_learning': True}, 1)
        words = ['我先睡啦', '我先睡啦晚安', '好啊']
        chat, receipt = self.learn('PERSON_A', '开', words)
        self.assertEqual([m['learnable'] for m in receipt['messages']], [False, True, True])
        self.memory.style_reset()
        self.assertIsNone(self.own_style(chat, words[:1])['sample_source_id'])
        self.memory.delete_source(first)
        self.assertIsNone(self.own_style(chat, words[:1])['sample_source_id'])
        self.memory.delete_source(second)
        self.assertTrue(self.own_style(chat, words[:1])['sample_source_id'])

    def test_off_overlap_does_not_revoke_previously_authorized_samples(self):
        self.learn('PERSON_A', '一', ['原有'])
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '二', ['原有', '停学'])
        self.store.configure('global', {'style_learning': True}, 1)
        _, result = self.learn('PERSON_A', '三', ['原有', '停学', '新话'])
        self.assertEqual(result['samples'], {'chats': 2, 'messages': 2})
        self.assertNotIn('停学', canonical(self.samples()))
        self.assertIn('原有', canonical(self.samples()))

    def test_a34_hidden_legacy_rows_no_key_required(self):
        db = self.store.db
        with self.store.write('person:PERSON_A'):
            for kind in ('style-fingerprint', 'style-off-fingerprint'):
                self.memory._insert_source(db, 'PERSON_A', kind, 'obsolete', sha(kind), '旧', sent=False)
        self.assertEqual(self.command('health', {})['result']['warnings'], ['旧版风格记录可清理'])
        self.assertNotIn('fingerprint', canonical(self.command('memory-list', dict(identifier='PERSON_A'))))
        self.assertTrue(self.learn('PERSON_A', '新', ['obsolete'])[1]['sample_source_id'])
        self.assertFalse(self.store.query("SELECT 1 FROM config WHERE typeof(scope)='blob'"))
        self.assertEqual(len(self.store.query("SELECT id FROM sources WHERE kind LIKE '%fingerprint'")), 2)

    def test_both_snapshot_paths_restore_off_markers_and_deleted_suggestion(self):
        root = self.store.root.parent
        origin = self.chat('PERSON_A', '一', [])
        self.suggest(origin, '一', '收到，今晚一起散步')
        self.memory.delete_source(self.memory.last_suggestion('PERSON_A')['source_id'])
        self.store.configure('global', {'style_learning': False}, 0)
        self.chat('PERSON_A', '二', ['关了再聊'])
        self.store.configure('global', {'style_learning': True}, 1)
        words = ['收到', '今晚一起', '关了再聊']
        chat = self.chat('PERSON_A', '三', words)
        self.command('export', dict(destination=str(root / 'copy.db')))
        self.command('storage-backup', dict(destination=str(root / 'bundle')))
        manifest = root / 'bundle' / 'recovery.json'
        restore(root / 'copy.db', root / 'restored')
        recover_bundle(manifest, root / 'recovered', confirmed=True)
        for name in ('restored', 'recovered'):
            with closing(Store(root / name)) as restored:
                result = Memory(restored).style_update(chat, words, groups=[dict(bubbles=[2, 3, 4], adoption='own')])
                self.assertEqual(result['samples'], {'chats': 1, 'messages': 2})
                self.assertEqual(result['messages'][-1]['kind'], 'learning_was_off')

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
        self.command('style-notice-ack', {})
        card = self.command('profile-card', {'identifier': 'PERSON_A'})
        profile, voice = card.strip().split('\n\n' + VOICE_HEADER, 1)
        voice = VOICE_HEADER + voice
        self.assertTrue(profile.endswith('[/SOCIAL-REPLY PROFILE]'))
        self.assertTrue(voice.endswith(VOICE_END))
        self.assertLessEqual(len(voice), 280)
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
        self.assertLessEqual(len(render_voice('A' * 32, large_style)), 280)


if __name__ == '__main__':
    unittest.main()
