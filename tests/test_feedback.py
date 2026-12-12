"""Private suggestion storage, attributed outcomes, and profile feedback."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.feedback import classify_reply, match_suggestion
from sr.integrity import Error, Store, canonical
from sr.knowledge import Knowledge
from sr.memory import Memory
from sr.runtime import Runtime


class SuggestionFeedbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name).resolve() / 'private', create=True)
        self.addCleanup(self.store.close)
        Knowledge(self.store).initialize()
        self.memory = Memory(self.store)
        self.runtime = Runtime(self.store)
        self.memory.person('PERSON_A')
        self.memory.person('PERSON_B')

    def command(self, name, request, expected_code=0):
        result = subprocess.run(
            [sys.executable, '-B', str(ROOT / 'scripts' / 'social_reply.py'),
             '--data', str(self.store.root), name],
            input=canonical(request), capture_output=True, encoding='utf-8',
        )
        self.assertEqual(result.returncode, expected_code, result.stdout + result.stderr)
        return result.stdout if name == 'profile-card' else json.loads(result.stdout)

    def suggestion(self, event, person='PERSON_A', reply='等你忙完再聊', cards=None):
        origin = self.chat(f'生成建议的私聊 {event}', event, person=person)
        return self.memory.suggestion_record(person, [reply], ['V20'] if cards is None else cards,
                                             'daily', 1, event, origin)['source_id']

    def chat(self, content, event, person='PERSON_A', sent=True):
        return self.memory.source(person, 'chat', content, event_group=event, sent=sent)['source_id']

    def outcome(self, index, result='verbatim', event=None, reaction='轻松调侃加班 → 对方只回“嗯”',
                category='冷淡单字', cards=None):
        suggestion = self.suggestion(f'proposal-{index}', cards=cards)
        chat = self.chat(f'我：等你忙完再聊\n对方：嗯\n本轮 {index}', event or f'chat-{index}')
        receipt = self.memory.feedback_record('PERSON_A', chat, suggestion, result=result,
                                              reaction=reaction, category=category)
        return suggestion, chat, receipt

    def test_suggestion_is_unsent_and_same_event_retry_is_idempotent(self):
        request = {'identifier': 'PERSON_A', 'replies': ['等你忙完再聊'], 'cards': ['V20'],
                   'topic': 'daily', 'round': 2, 'event_group': '先聊加班',
                   'chat_source_id': self.chat('对方：今天加班', '先聊加班')}
        first = self.command('suggestion-record', request)['result']
        revision = self.store.revision('person:PERSON_A')
        retry = self.command('suggestion-record', request)['result']
        self.assertEqual(retry, dict(first, duplicate=True))
        self.assertEqual(self.store.revision('person:PERSON_A'), revision)
        row = self.store.query('SELECT kind,sent,content FROM sources WHERE id=?', (first['source_id'],))[0]
        self.assertEqual((row['kind'], row['sent']), ('suggestion', 0))
        self.assertEqual(json.loads(row['content']), {
            'event_group': request['event_group'], 'round': request['round'], 'chat_source_id': request['chat_source_id'],
            'versions': [{'replies': request['replies'], 'cards': request['cards'], 'topic': request['topic']}],
        })
        second = dict(request, event_group='另一轮', chat_source_id=self.chat('对方：今天有空', '另一轮'))
        second.pop('identifier')
        other_id = self.memory.source('PERSON_A', 'suggestion', canonical(second), sent=True)['source_id']
        self.assertEqual(self.store.query('SELECT sent FROM sources WHERE id=?', (other_id,)), [{'sent': 0}])
        with self.assertRaisesRegex(Error, 'draft'):
            self.memory.claim('PERSON_A', '不应晋升', [first['source_id']], 'fact', 'medium',
                              'stable_fact', self.store.revision('person:PERSON_A'))

    def test_same_turn_rewrite_matches_the_delivered_version_and_its_cards(self):
        origin = self.chat('对方：今天有点累', '加班')
        request = {'identifier': 'PERSON_A', 'chat_source_id': origin, 'round': 1, 'topic': 'daily',
                   'event_group': '加班', 'replies': ['你有空再说吧'], 'cards': ['V20']}
        first = self.command('suggestion-record', request)['result']
        rewrite = dict(request, replies=['你慢慢来，等你忙完我们再聊'], cards=['V21'])
        second = self.command('suggestion-record', rewrite)['result']
        self.assertEqual(second, dict(first, version=2))
        self.assertEqual(self.command('suggestion-record', request)['result'], dict(first, duplicate=True))
        versions = self.runtime.context('PERSON_A')['last_suggestion']['versions']
        self.assertEqual(match_suggestion(versions, request['replies'][0]), (1, 'verbatim'))
        self.assertEqual(match_suggestion(versions, rewrite['replies'][0]), (2, 'verbatim'))

        chat = self.chat('我：你慢慢来，等你忙完我们再聊\n对方：好呀', '下一轮')
        feedback = {'identifier': 'PERSON_A', 'chat_source_id': chat, 'suggestion_source_id': first['source_id'],
                    'sent_reply': rewrite['replies'][0], 'category': '接住展开', 'reaction': '对方接住并继续聊'}
        with self.assertRaisesRegex(Error, 'matching delivery'):
            self.memory.feedback_record(**feedback, cards=['V20'])
        result = self.command('feedback-record', feedback)['result']
        self.assertEqual((result['result'], result['suggestion_version'], result['cards']), ('verbatim', 2, ['V21']))

    def test_suggestion_rejects_cards_outside_the_bundled_range(self):
        for card in ('V00', 'V40'):
            with self.subTest(card=card), self.assertRaisesRegex(Error, 'V01–V39'):
                self.suggestion('无效选卡', cards=[card])
        self.assertEqual(self.store.query("SELECT id FROM sources WHERE kind='suggestion'"), [])

    def test_large_delivery_history_keeps_the_profile_and_a_scoped_source_pointer(self):
        origin = self.chat('对方：今天聊得很开心', '多次改写')
        base = dict(identifier='PERSON_A', cards=['V20'], topic='daily', round=1,
                    event_group='多次改写', chat_source_id=origin)
        for number in range(12):
            delivery = self.memory.suggestion_record(**base, replies=[str(number) + '甲' * 1950])
        for expected_hit in (False, True):
            context = self.runtime.context('PERSON_A')
            self.assertEqual(context['path'], 'FAST')
            self.assertEqual(context['cache_hit'], expected_hit)
            suggestion = context['last_suggestion']
            self.assertEqual(suggestion['source_id'], delivery['source_id'])
            self.assertTrue(suggestion['suggestion_versions_omitted'])
            self.assertNotIn('versions', suggestion)
        source = self.command('source-get', dict(identifier='PERSON_A', source_id=delivery['source_id']))['result']
        versions = json.loads(source['content'])['versions']
        self.assertEqual(len(versions), 12)
        self.assertEqual(match_suggestion(versions, '11' + '甲' * 1950), (12, 'verbatim'))

    def test_person_deletion_cascades_and_prevents_new_suggestions(self):
        self.outcome(1)
        self.memory.delete_person('PERSON_A', self.store.revision('person:PERSON_A'))
        self.assertEqual(self.store.query('SELECT id FROM sources WHERE person_id=?', ('PERSON_A',)), [])
        with self.assertRaisesRegex(Error, 'deleted'):
            self.memory.suggestion_record('PERSON_A', ['你好'], ['V20'], 'daily', 1, '删除后', 'OLD_CHAT')

    def test_context_feedback_and_latest_suggestion_are_person_scoped(self):
        self.outcome(1)
        last_a = self.suggestion('第二条建议', reply='只给小林的成稿')
        last_b = self.suggestion('另一人的建议', person='PERSON_B', reply='只给阿哲的成稿')
        context_a = self.runtime.context('PERSON_A')
        self.assertEqual(context_a['last_suggestion']['source_id'], last_a)
        self.assertEqual(context_a['card_feedback_summary'][0]['card'], 'V20')
        for _ in range(2):
            context_b = self.runtime.context('PERSON_B')
            self.assertEqual(context_b['last_suggestion']['source_id'], last_b)
            self.assertEqual(context_b['card_feedback_summary'], [])
            self.assertNotIn(last_a, canonical(context_b))
            self.assertNotIn('只给小林的成稿', canonical(context_b))
        self.assertTrue(context_b['cache_hit'])
        payload = dict(context_b)
        del payload['last_suggestion']
        del payload['card_feedback_summary']
        self.store.db.execute('UPDATE cache SET payload=? WHERE person_id=?', (canonical(payload), 'PERSON_B'))
        self.assertFalse(self.runtime.context('PERSON_B')['cache_hit'])

    def test_classifier_four_results_and_chinese_short_reply_boundaries(self):
        cases = (
            (['好的'], ' 好 的！ ', 'verbatim'),
            (['行', '好的'], '行。', 'verbatim'),
            (['好的'], '好', 'edited'),
            (['好的'], '行', 'unused'),
            (['好的'], None, 'unknown'),
            (['好的'], ['好', None], 'unknown'),
            (['好啊走吧'], ['好啊！！', '走吧。'], 'verbatim'),
            (['……'], '行', 'unknown'),
            (['甲' * 20], '甲' * 17 + '乙' * 3, 'verbatim'),
            (['甲' * 20], '甲' * 7 + '乙' * 13, 'edited'),
            (['甲' * 20], '甲' * 6 + '乙' * 14, 'unused'),
        )
        for replies, sent_reply, expected in cases:
            with self.subTest(replies=replies, sent_reply=sent_reply):
                self.assertEqual(classify_reply(replies, sent_reply), expected)

    def test_multiple_observations_merge_but_only_independent_events_affect_selection(self):
        for index, kind, group, count in ((1, 'verbatim', '同一事件', 1),
                                          (2, 'edited', '同一事件', 1),
                                          (3, 'edited', '不同事件', 2)):
            with self.subTest(index=index):
                self.outcome(index, result=kind, event=group)
                context = self.runtime.context('PERSON_A')
                claims = context['profile']['claims']
                self.assertEqual(len(claims), 1)
                self.assertTrue(claims[0]['content'].startswith('[反应] [V20] 冷淡单字：'))
                self.assertEqual(claims[0]['event_group_count'], count)
                self.assertEqual(context['card_feedback_summary'], [{
                    'card': 'V20', 'category': '冷淡单字', 'claim_id': claims[0]['id'], 'event_group_count': count,
                    'selection_eligible': count >= 2,
                }])
                self.assertIn(f'×{count}', self.memory.profile_card('PERSON_A'))

    def test_card_reaction_rejects_missing_or_unrecognized_categories(self):
        suggestion = self.suggestion('待回流')
        chat = self.chat('我：等你忙完再聊\n对方：嗯', '已发送')
        revision = self.store.revision('person:PERSON_A')
        for category in (None, '没接话'):
            with self.subTest(category=category), self.assertRaisesRegex(Error, 'valid reaction category'):
                self.memory.feedback_record('PERSON_A', chat, suggestion, result='verbatim',
                                            reaction='对方只回“嗯”', category=category)
        self.assertEqual(self.store.revision('person:PERSON_A'), revision)
        self.assertEqual(self.store.query("SELECT id FROM sources WHERE kind='suggestion-result'"), [])

    def test_thirteen_different_descriptions_merge_under_one_card_and_category(self):
        for index in range(1, 14):
            with self.subTest(index=index):
                receipt = self.outcome(index, result='edited' if index % 2 else 'verbatim',
                                       reaction=f'第 {index} 次见到对方只回一个字')[2]
                self.assertTrue(receipt['recorded'])
                self.assertEqual(receipt['warnings'], [])
        context = self.runtime.context('PERSON_A')
        self.assertEqual(len(context['profile']['claims']), 1)
        self.assertIn('第 13 次见到对方只回一个字', context['profile']['claims'][0]['content'])
        self.assertEqual(context['card_feedback_summary'][0]['event_group_count'], 13)
        self.assertIn('（×13）', self.memory.profile_card('PERSON_A'))

    def test_full_reaction_lane_reuses_same_card_or_keeps_feedback_without_a_claim(self):
        _, chat, _ = self.outcome(1)
        prior = self.memory.profile('PERSON_A')['claims'][0]['id']
        for number in range(11):
            self.memory.claim('PERSON_A', f'[反应] 已有反应 {number}', [chat], 'fact', 'medium', 'reaction',
                              self.store.revision('person:PERSON_A'))
        replacement = self.outcome(2, category='主动推进', reaction='对方主动提出新时间')[2]
        self.assertEqual(replacement['warnings'], [])
        profile = self.memory.profile('PERSON_A')
        self.assertIn('[反应] [V20] 主动推进：对方主动提出新时间',
                      next(claim['content'] for claim in profile['claims'] if claim['id'] == prior))
        suggestion, chat, receipt = self.outcome(3, cards=['V21'])
        self.assertTrue(receipt['recorded'])
        self.assertEqual(receipt['changes'], [])
        self.assertIn('反应栏已满，未新增条目', receipt['warnings'])
        retry = self.memory.feedback_record('PERSON_A', chat, suggestion, result='verbatim',
                                            reaction='轻松调侃加班 → 对方只回“嗯”', category='冷淡单字')
        self.assertEqual(retry['warnings'], receipt['warnings'])
        context = self.runtime.context('PERSON_A')
        self.assertEqual(len(context['profile']['claims']), 12)
        observation = next(item for item in context['card_feedback_summary'] if item['card'] == 'V21')
        self.assertIsNone(observation['claim_id'])
        self.assertEqual(observation['event_group_count'], 1)
        self.assertEqual(len(self.store.query("SELECT id FROM sources WHERE kind='suggestion-result'")), 3)

    def test_unknown_skips_writes_and_interrupts_consecutive_unused(self):
        for index, result in enumerate(('unused', 'unknown', 'unused', 'unused', 'unused'), 1):
            with self.subTest(index=index):
                suggestion = self.suggestion(f'proposal-{index}')
                chat = self.chat(f'我：这一轮另写 {index}', f'chat-{index}')
                revision = self.store.revision('person:PERSON_A')
                receipt = self.memory.feedback_record('PERSON_A', chat, suggestion, result=result)
                if result == 'unknown':
                    self.assertEqual(receipt, {'result': 'unknown', 'recorded': False})
                    self.assertEqual(self.store.revision('person:PERSON_A'), revision)
                claims = self.memory.profile('PERSON_A')['claims']
                self.assertEqual(len(claims), int(index >= 4))
        self.assertEqual((claims[0]['dimension'], claims[0]['status']), ('待核实', 'pending'))
        self.assertEqual(self.runtime.context('PERSON_A')['card_feedback_summary'], [])

    def test_feedback_binds_an_owned_chat_to_the_correct_preceding_suggestion(self):
        old = self.suggestion('较早的建议')
        latest = self.suggestion('最新的建议')
        chat = self.chat('我：等你忙完再聊', '本轮')
        other_chat = self.chat('我：别人的私聊', '别人的本轮', person='PERSON_B')
        other_suggestion = self.suggestion('别人的建议', person='PERSON_B')
        draft = self.chat('我：未发送的文本', '草稿', sent=False)
        for candidate, suggestion, error in ((other_chat, latest, 'owned, sent'),
                                               (draft, latest, 'owned, sent'),
                                               (chat, old, 'latest suggestion'),
                                               (chat, other_suggestion, 'latest suggestion')):
            with self.subTest(chat=candidate, suggestion=suggestion), self.assertRaisesRegex(Error, error):
                self.memory.feedback_record('PERSON_A', candidate, suggestion, result='unused')
        self.assertEqual(self.store.query("SELECT id FROM sources WHERE kind='suggestion-result'"), [])

    def test_out_of_order_suggestion_cannot_bind_to_its_own_evaluation_chat(self):
        old = self.suggestion('上一轮')
        origin = self.runtime.context('PERSON_A')['last_suggestion']['chat_source_id']
        request = {'identifier': 'PERSON_A', 'chat_source_id': origin, 'round': 2, 'topic': 'daily',
                   'event_group': '本轮', 'replies': ['今晚早点睡'], 'cards': ['V20']}
        rejected = self.command('suggestion-record', request, expected_code=1)
        self.assertIn('same event_group', rejected['message'])
        now = self.chat('我：等你忙完再聊\n对方：好', '本轮')
        current = self.command('suggestion-record', dict(request, chat_source_id=now))['result']
        with self.assertRaisesRegex(Error, 'earlier chat'):
            self.memory.feedback_record('PERSON_A', now, current['source_id'], result='unused')
        result = self.memory.feedback_record('PERSON_A', now, old, result='unused')
        self.assertTrue(result['recorded'])

    def test_card_header_lists_pending_suggestion_and_clears_after_feedback(self):
        suggestion = self.suggestion('上轮', reply='等你忙完再聊。')
        card = self.command('profile-card', {'identifier': 'PERSON_A'})
        self.assertEqual(card.splitlines()[0], '[SOCIAL-REPLY PROFILE v2.3]')
        self.assertEqual(card.splitlines()[3], '上轮建议: V20 | "等你忙完再聊。"')
        chat = self.chat('我：等你忙完再聊\n对方：好', '本轮')
        request = {'identifier': 'PERSON_A', 'chat_source_id': chat, 'suggestion_source_id': suggestion,
                   'sent_reply': ['等你忙完！', '再聊！'], 'reaction': '等忙完再聊 → 对方答好',
                   'category': '平淡回应'}
        result = self.command('feedback-record', request)['result']
        self.assertEqual(result['result'], 'verbatim')
        self.assertTrue(self.command('feedback-record', request)['result']['duplicate'])
        self.assertTrue(self.runtime.context('PERSON_A')['last_suggestion']['feedback_recorded'])
        self.assertNotIn('上轮建议:', self.memory.profile_card('PERSON_A'))

    def test_removing_suggestion_or_chat_stops_its_selection_signal(self):
        suggestion_1, _, _ = self.outcome(1)
        _, chat_2, _ = self.outcome(2)
        self.assertTrue(self.runtime.context('PERSON_A')['card_feedback_summary'][0]['selection_eligible'])
        self.memory.delete_source(suggestion_1)
        summary = self.runtime.context('PERSON_A')['card_feedback_summary']
        self.assertEqual(summary[0]['event_group_count'], 1)
        self.assertFalse(summary[0]['selection_eligible'])
        self.memory.delete_source(chat_2)
        self.assertEqual(self.runtime.context('PERSON_A')['card_feedback_summary'], [])
        self.assertEqual(self.store.query("SELECT id FROM sources WHERE kind='suggestion-result'"), [])
