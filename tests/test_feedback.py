"""Private suggestion storage, attributed outcomes, and profile feedback."""
import json
from difflib import SequenceMatcher
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.feedback import best_match, classify_reply, match_suggestion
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
                                              sent_reply='等你忙完再聊' if result == 'verbatim' else None,
                                              reaction=reaction, category=category)
        return suggestion, chat, receipt

    def test_issue16_decimal_and_hyphen_at_real_split(self):
        for proposal, sent in [('我1.5小时后到', ['我1', '5小时后到']), ('re-sign', ['re', 'sign'])]:
            with self.subTest(proposal=proposal):
                self.assertEqual(classify_reply([proposal], sent), 'edited')

    def test_issue17_standalone_question(self):
        self.assertEqual(classify_reply(['明天见'], ['明天见', '？']), 'edited')

    def incoming(self, person, words):
        bubbles = [dict(speaker='我', text=w) for w in words]
        source = dict(kind='chat', bubbles=bubbles, event_group='实发')
        return self.memory.profile_update(person, source, [], self.store.revision('person:' + person))['source_id']

    def test_a01_to_a11_feedback_and_actual_sampling(self):
        cases = [
            ('那我们周六见', ['那我们周六见！'], 'verbatim', False, []),
            ('好呀，那周六下午三点见', ['好呀', '那周六下午三点见'], 'verbatim', False, []),
            ('那我们周六下午见吧', ['那我们周六下午见'], 'edited', False, []),
            ('明天一起去看电影或者逛街', ['明天一起去吃饭'], 'edited', False, []),
            ('要不周六一起吃个饭', ['周六有空的话一起吃饭呀'], 'edited', True, [0]),
            ('周末要不要一起去看展', ['刚下班，累死'], 'unused', True, [0]),
            ('好的', ['好的'], 'verbatim', False, []),
            ('好的呀', ['好的'], 'edited', True, [0]),
            ('明天见', ['明天见', '？'], 'edited', False, []),
            ('我1.5小时后到', ['我1', '5小时后到'], 'edited', False, []),
            ('好的', ['好的', '今天确实没空'], 'edited', True, [1]),
        ]
        for i, (proposal, words, expected, learnable, lines) in enumerate(cases, 1):
            with self.subTest(acceptance=i):
                person = f'CASE{i}'
                self.memory.person(person)
                suggestion = self.suggestion('建议', person, proposal, [])
                chat = self.incoming(person, words)
                def record():
                    return self.memory.feedback_record(person, chat, suggestion, sent_reply=words)
                outcome = record()
                self.assertEqual((outcome['result'], outcome['learnable']), (expected, learnable))
                sent = ''.join(words).rstrip('！？').replace('，', ',')
                score = SequenceMatcher(None, proposal.replace('，', ''), sent, autojunk=False).ratio()
                self.assertEqual(outcome['similarity'], score)
                self.assertEqual(record(), dict(outcome, duplicate=True))
                row = self.store.query("SELECT content FROM sources WHERE person_id=? AND kind='suggestion-result'",
                                       (person,))[0]
                stored = json.loads(row['content'])
                self.assertEqual((stored['similarity'], stored['learnable']), (score, learnable))
                receipt = self.memory.style_update(chat, words)
                samples = self.store.query('SELECT content FROM sources WHERE id=?', (receipt['sample_source_id'],))
                actual = [m['line'] for r in samples for m in json.loads(r['content'])['messages']]
                self.assertEqual(actual, lines)

    def test_a12_same_turn_and_cross_turn(self):
        large, small = '明晚一起去看电影吃饭吗', '明天一起去看电影或者逛街'
        sent = '明天一起去吃饭'
        for person, same in [('PERSON_A', True), ('PERSON_B', False)]:
            if not same:
                earlier = self.suggestion('旧', person, small, ['V19'])
            origin = self.chat('一起出去吗', '上轮', person)
            def deliver(reply, card):
                return self.memory.suggestion_record(person, [reply], [card], 'daily', 2, '上轮', origin)['source_id']
            suggestion = deliver(large, 'V20')
            if same:
                deliver(small, 'V21')
            chat = self.incoming(person, [sent])
            if not same:
                with self.assertRaises(Error):
                    self.memory.feedback_record(person, chat, earlier, sent_reply=sent, cards=[])
            result = self.memory.feedback_record(person, chat, suggestion, sent_reply=sent,
                                                 category='接住展开', reaction='好啊')
            self.assertEqual((result['suggestion_version'], result['cards'], result['learnable']),
                             (2, ['V21'], False) if same else (1, ['V20'], True))
            self.assertEqual(round(result['similarity'], 2), 0.53 if same else 0.67)
            style = self.memory.style_update(chat, [sent])
            self.assertEqual(style['suggestion_source_id'], suggestion if same else earlier)
            self.assertIsNone(style['sample_source_id'])

    def test_explicit_result_and_text_metrics_are_independent(self):
        for i, (result, sent) in enumerate([('edited', None), ('unused', None), ('unused', '等你忙完再聊'),
                                            ('edited', '等你忙完再聊'), ('verbatim', '天空')]):
            suggestion = self.suggestion(f'建议{i}', cards=[])
            chat = self.chat(f'记录{i}', f'新{i}')
            outcome = self.memory.feedback_record('PERSON_A', chat, suggestion, result=result, sent_reply=sent)
            self.assertEqual((outcome['result'], outcome['similarity'], outcome['learnable']),
                             (result, 0.0 if sent == '天空' else 1.0 if sent else None, sent == '天空'))

    def test_thresholds_and_candidate_order(self):
        for count in (6, 7, 8):
            match = best_match([dict(replies=['甲' * 20])], '甲' * count + '乙' * (20 - count))
            self.assertEqual(match.result, 'unused' if count < 7 else 'edited')
        for count in (13, 14, 15):
            proposal = 'abcdefghijklmnopqrst'
            sent = proposal[:7] + '乙' * (20 - count) + proposal[27 - count:]
            match = best_match([dict(replies=[proposal])], sent)
            self.assertEqual(match.similarity, count / 20)
            self.assertEqual(match.learnable, count < 14)
        for count in (5, 6, 7):
            sent = '甲' * count + '乙' * (10 - count)
            self.assertEqual(best_match([dict(replies=['甲' * 20])], sent).learnable, count < 6)
        self.assertEqual(best_match([dict(replies=['tide'])], 'diet').similarity, 0.25)
        self.assertEqual(match_suggestion([dict(replies=['甲乙丙丁戊']), dict(replies=['甲乙丙丁己庚'])],
                                          '甲乙丙丁'), (1, 'edited'))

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

    def test_feedback_uses_the_version_whose_internal_punctuation_matches(self):
        origin = self.chat('对方：今晚有空', '计划')
        first = '你今晚来？我等你'
        second = '你今晚来，我等你'
        base = dict(identifier='PERSON_A', chat_source_id=origin, round=1, topic='daily', event_group='计划')
        suggestion = self.command('suggestion-record', dict(base, replies=[first], cards=['V20']))['result']
        self.command('suggestion-record', dict(base, replies=[second], cards=['V21']))
        chat = self.chat(f'我：{first}\n对方：来', '下一轮')
        request = dict(identifier='PERSON_A', chat_source_id=chat, suggestion_source_id=suggestion['source_id'],
                       sent_reply=first, category='接住展开', reaction='对方答应要来')
        result = self.command('feedback-record', request)['result']
        self.assertEqual((result['result'], result['suggestion_version'], result['cards']), ('verbatim', 1, ['V20']))

    def test_suggestion_match_prefers_exact_versions_then_newest_within_the_same_tier(self):
        sent = ['你今晚来', '我等你']
        plain = {'replies': ['你今晚来我等你']}
        question = {'replies': ['你今晚来？我等你']}
        comma = {'replies': ['你今晚来，我等你']}
        self.assertEqual(match_suggestion([plain, question, comma], sent), (3, 'verbatim'))
        self.assertEqual(match_suggestion([question, comma], sent), (2, 'verbatim'))
        self.assertEqual(match_suggestion([plain, plain, question], sent), (3, 'verbatim'))

    def test_suggestion_rejects_cards_outside_the_bundled_range(self):
        for card in ('V00', 'V40'):
            with self.subTest(card=card), self.assertRaisesRegex(Error, 'V01–V39'):
                self.suggestion('无效选卡', cards=[card])
        self.assertEqual(self.store.query("SELECT id FROM sources WHERE kind='suggestion'"), [])

    def test_large_delivery_history_keeps_the_profile_and_a_scoped_source_pointer(self):
        origin = self.chat('对方：今天聊得很开心', '多次改写')
        base = dict(identifier='PERSON_A', cards=['V20'], topic='daily', round=1,
                    event_group='多次改写', chat_source_id=origin)
        for number in range(10):
            delivery = self.memory.suggestion_record(
                **base, replies=[f'第{number}版' + '甲' * 1950, f'可选{number}' + '乙' * 1900],
            )
        revision = self.store.revision('person:PERSON_A')
        with self.assertRaisesRegex(Error, '10 versions per event'):
            self.memory.suggestion_record(**base, replies=['第十一版'])
        duplicate = self.memory.suggestion_record(**base, replies=['第0版' + '甲' * 1950, '可选0' + '乙' * 1900])
        self.assertEqual(duplicate, dict(delivery, duplicate=True, version=1))
        self.assertEqual(self.store.revision('person:PERSON_A'), revision)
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
        self.assertEqual(len(versions), 10)
        self.assertEqual(match_suggestion(versions, '第9版' + '甲' * 1950), (10, 'verbatim'))
        header = self.memory.profile_card('PERSON_A').splitlines()[3]
        self.assertTrue(header.startswith('上轮建议: V20 | "第9版'))
        self.assertNotIn('第0版', header)
        self.assertTrue(header.endswith('…'))
        self.assertEqual(len(header), 120)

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
            (['好的。'], '好的！', 'verbatim'),
            (['行', '好的'], '行。', 'verbatim'),
            (['好的'], '好', 'edited'),
            (['好的'], '行', 'unused'),
            (['好的'], None, 'unknown'),
            (['好的'], ['好', None], 'unknown'),
            (['好啊走吧'], ['好啊！！', '走吧。'], 'verbatim'),
            (['又加班？请你奶茶'], ['又加班？', '请你奶茶'], 'verbatim'),
            (['又加班？请你奶茶'], ['又加班', '请你奶茶'], 'verbatim'),
            (['又加班？「请你」奶茶，明天见'], ['又加班', '「请你」奶茶', '明天见'], 'verbatim'),
            (['你今晚来？我等你，到了叫我'], ['你今晚来，我等你', '到了叫我'], 'edited'),
            (['我1.5小时后到'], '我15小时后到', 'edited'),
            (["I'll re-sign today."], "I'll resign today.", 'edited'),
            (['选 #️⃣ 吧'], '选 *️⃣ 吧', 'edited'),
            (['明天我会去'], ['明天', '我不会去'], 'edited'),
            (['行吧那就周六'], '行吧 那就周六！', 'verbatim'),
            (['I can go'], "I can't go", 'edited'),
            (['I can go'], ['I can!', 'go.'], 'verbatim'),
            (['nowhere'], ['now', 'here'], 'verbatim'),
            (['ありがとう'], 'あり がとう！', 'verbatim'),
            (['좋아요'], '좋아 요.', 'verbatim'),
            (['……'], '行', 'unknown'),
            (['甲……乙'], '甲丙丙', 'unused'),
            (['甲' * 20], '甲' * 17 + '乙' * 3, 'edited'),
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
        with self.assertRaisesRegex(Error, 'verbatim feedback requires sent_reply'):
            self.memory.feedback_record('PERSON_A', chat, suggestion, result='verbatim',
                                        sent_reply=None, reaction='对方只回“嗯”', category='冷淡单字')
        for category in (None, '没接话'):
            with self.subTest(category=category), self.assertRaisesRegex(Error, 'valid reaction category'):
                self.memory.feedback_record('PERSON_A', chat, suggestion, sent_reply='等你忙完再聊',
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

    def test_profile_and_claim_writers_reject_card_linked_reactions_but_allow_free_text(self):
        fake = '[反应] [V20] 自定义类别：补了一句'
        source = self.chat('对方：补了一句', '已发')
        op = dict(content=fake, evidence_type='fact', confidence='medium', reason='reaction')
        expected = self.store.revision('person:PERSON_A')
        claim = dict(identifier='PERSON_A', source_refs=[source], expected=expected, **op)
        update = dict(identifier='PERSON_A', expected=expected,
                      source=dict(kind='chat', content='对方：继续聊', event_group='继续聊'), ops=[op])
        for command, request in [('claim-upsert', claim), ('profile-update', update)]:
            error = self.command(command, request, expected_code=1)
            self.assertIn('feedback-record', error['message'])
        duplicate = dict(update, source=dict(kind='chat', content='对方：补了一句', event_group='已发'))
        self.assertIn('feedback-record', self.command('profile-update', duplicate, expected_code=1)['message'])
        self.assertEqual(self.store.revision('person:PERSON_A'), expected)
        self.assertEqual(self.store.query('SELECT count(*) AS count FROM sources'), [{'count': 1}])
        self.command('claim-upsert', dict(claim, content='[反应] 对方平静回了一句'))
        self.command('profile-update', dict(update, expected=self.store.revision('person:PERSON_A'),
                                            ops=[dict(op, content='[反应] 对方继续聊')]))
        self.outcome(1)
        self.outcome(2, reaction='后面只回了一个字')
        structured = [item for item in self.memory.profile('PERSON_A')['claims'] if item['content'].startswith('[反应] [V20]')]
        self.assertEqual(len(structured), 1)
        self.assertTrue(structured[0]['content'].endswith('后面只回了一个字'))
        claim = dict(claim, content='[反应] 绕过入口', claim_id=structured[0]['id'],
                     expected=self.store.revision('person:PERSON_A'))
        self.assertIn('feedback-record', self.command('claim-upsert', claim, expected_code=1)['message'])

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
        suggestion, chat, receipt = self.outcome(3, cards=['V20', 'V21'], category='主动推进')
        self.assertTrue(receipt['recorded'])
        self.assertEqual(receipt['changes'], ['[反应] [V20] 主动推进：轻松调侃加班 → 对方只回“嗯”'])
        self.assertEqual(receipt['skipped_cards'], ['V21'])
        self.assertIn('反应栏已满，未新增条目', receipt['warnings'])
        request = dict(identifier='PERSON_A', chat_source_id=chat, suggestion_source_id=suggestion,
                       sent_reply='等你忙完再聊', reaction='轻松调侃加班 → 对方只回“嗯”', category='主动推进')
        retry = self.memory.feedback_record(**request)
        self.assertEqual(retry['warnings'], receipt['warnings'])
        context = self.runtime.context('PERSON_A')
        self.assertEqual(len(context['profile']['claims']), 12)
        observation = next(item for item in context['card_feedback_summary'] if item['card'] == 'V21')
        self.assertIsNone(observation['claim_id'])
        self.assertEqual(observation['event_group_count'], 1)
        self.assertEqual(len(self.store.query("SELECT id FROM sources WHERE kind='suggestion-result'")), 3)
        filler = next(claim for claim in context['profile']['claims'] if claim['content'] == '[反应] 已有反应 0')
        self.memory.claim_upsert(identifier='PERSON_A', content=filler['content'], claim_id=filler['id'],
                                 source_refs=filler['source_refs'], evidence_type='fact', confidence='medium',
                                 reason='reaction', status='revoked', expected=self.store.revision('person:PERSON_A'))
        retry = self.memory.feedback_record(**request)
        self.assertTrue(retry['duplicate'])
        self.assertEqual(retry['changes'], ['[反应] [V21] 主动推进：轻松调侃加班 → 对方只回“嗯”'])
        self.assertEqual(retry['skipped_cards'], [])
        self.assertEqual(retry['warnings'], [])
        self.assertEqual(self.memory.feedback_record(**request)['changes'], [])
        self.assertEqual(len(self.store.query("SELECT id FROM sources WHERE kind='suggestion-result'")), 3)
        observations = {item['card']: item for item in self.runtime.context('PERSON_A')['card_feedback_summary']
                        if item['category'] == '主动推进'}
        self.assertEqual(observations['V20']['event_group_count'], 2)
        self.assertEqual(observations['V21']['event_group_count'], 1)
        self.assertIsNotNone(observations['V21']['claim_id'])

    def test_feedback_consolidates_duplicate_keys_before_updating_the_description(self):
        _, chat, _ = self.outcome(1, reaction='第一次')
        with self.store.write('person:PERSON_A') as db:
            self.memory._write_claim(db, 'PERSON_A', None, '[反应] [V20] 冷淡单字：另一条',
                                     [chat], 'fact', 'medium', 'reaction', 'active')
        rows = self.store.query('SELECT id,content FROM claims ORDER BY updated_at,id')
        description = rows[1]['content'].split('：', 1)[1]
        self.assertTrue(self.outcome(2, reaction=description)[2]['recorded'])
        claims = self.memory.profile('PERSON_A')['claims']
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]['content'], rows[1]['content'])
        self.assertEqual(claims[0]['event_group_count'], 2)

    def test_unknown_skips_writes_and_interrupts_consecutive_unused(self):
        for index, result in enumerate(('unused', 'unknown', 'unused', 'unused', 'unused'), 1):
            with self.subTest(index=index):
                suggestion = self.suggestion(f'proposal-{index}')
                chat = self.chat(f'我：这一轮另写 {index}', f'chat-{index}')
                revision = self.store.revision('person:PERSON_A')
                receipt = self.memory.feedback_record('PERSON_A', chat, suggestion, result=result)
                if result == 'unknown':
                    self.assertEqual(receipt, {'result': 'unknown', 'recorded': False, 'similarity': None, 'learnable': False})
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

    def test_feedback_rejects_another_transcript_of_the_suggestion_event(self):
        suggestion = self.suggestion('原事件')
        chat = self.chat('我：等你忙完再聊\n对方：补充同一段', '原事件')
        request = dict(identifier='PERSON_A', chat_source_id=chat, suggestion_source_id=suggestion, result='unused')
        revision = self.store.revision('person:PERSON_A')
        error = self.command('feedback-record', request, expected_code=1)
        self.assertIn('different event_group', error['message'])
        self.assertEqual(self.store.revision('person:PERSON_A'), revision)
        self.assertEqual(self.store.query("SELECT id FROM sources WHERE kind='suggestion-result'"), [])

    def test_card_header_lists_pending_suggestion_and_clears_after_feedback(self):
        suggestion = self.suggestion('上轮', reply='又加班？请你奶茶')
        card = self.command('profile-card', {'identifier': 'PERSON_A'})
        self.assertEqual(card.splitlines()[0], '[SOCIAL-REPLY PROFILE v2.3]')
        self.assertEqual(card.splitlines()[3], '上轮建议: V20 | "又加班？请你奶茶"')
        chat = self.chat('我：又加班？\n我：请你奶茶\n对方：好', '本轮')
        request = {'identifier': 'PERSON_A', 'chat_source_id': chat, 'suggestion_source_id': suggestion,
                   'sent_reply': ['又加班？', '请你奶茶'], 'reaction': '请喝奶茶 → 对方答好',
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
        self.assertEqual(self.memory.profile('PERSON_A')['claims'], [])

    def test_deleting_latest_chat_rebuilds_the_reaction_from_the_previous_event(self):
        _, first, _ = self.outcome(1, reaction='第一轮只回复一个字')
        suggestion, second, _ = self.outcome(2, reaction='第二轮只回复一个字')
        cached = self.runtime.context('PERSON_A')
        claim_id = cached['profile']['claims'][0]['id']
        self.assertIn('第二轮', cached['profile']['claims'][0]['content'])
        self.assertEqual(cached['card_feedback_summary'][0]['event_group_count'], 2)
        receipt = self.memory.delete_source(second)
        self.assertEqual(receipt['claims_retained'], [claim_id])
        rebuilt = self.runtime.context('PERSON_A')
        self.assertFalse(rebuilt['cache_hit'])
        self.assertEqual(rebuilt['card_feedback_summary'][0]['event_group_count'], 1)
        self.assertFalse(rebuilt['card_feedback_summary'][0]['selection_eligible'])
        self.assertEqual(rebuilt['profile']['claims'][0]['source_refs'], [first])
        self.assertIn('第一轮只回复一个字（×1）', self.memory.profile_card('PERSON_A'))
        self.assertNotIn('第二轮只回复一个字', canonical(rebuilt))
        self.memory.delete_source(suggestion)
        self.memory.delete_source(first)
        self.assertEqual(self.memory.profile('PERSON_A')['claims'], [])

    def test_deleting_bound_origin_removes_its_suggestion_and_reaction(self):
        _, evaluation, _ = self.outcome(1)
        context = self.runtime.context('PERSON_A')
        origin = context['last_suggestion']['chat_source_id']
        deleted = self.memory.delete_source(origin)
        self.assertEqual(deleted['claims_removed'], [context['profile']['claims'][0]['id']])
        self.assertEqual(self.store.query("SELECT id FROM sources"),
                         [{'id': evaluation}])
        context = self.runtime.context('PERSON_A')
        self.assertFalse(context['cache_hit'])
        self.assertIsNone(context['last_suggestion'])
        self.assertEqual(context['profile']['claims'], [])
        self.assertEqual(context['card_feedback_summary'], [])
