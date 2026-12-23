"""Private suggestion storage, attributed outcomes, and profile feedback."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.feedback import best_match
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
        if cards == []:
            # Build a historical empty-card row while exercising the normal read paths.
            from sr.integrity import sha

            with self.store.write('person:' + person) as db:
                return self.memory._insert_source(db, person, 'suggestion', canonical({
                    'event_group': event, 'round': 1, 'chat_source_id': origin,
                    'versions': [{'replies': [reply], 'cards': [], 'topic': 'daily'}],
                }), sha(event), event, sent=False)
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

    def test_issue16_decimal_and_hyphen(self):
        for proposal, sent in [('我1.5小时后到', ['我1', '5小时后到']), ('re-sign', ['re', 'sign'])]:
            self.assertEqual(best_match([{'replies': [proposal]}], sent).result, 'unknown')
            self.assertEqual(best_match([{'replies': [proposal]}], ''.join(sent)).result, 'unknown')

    def test_issue17_question(self):
        proposal = self.suggestion('一', reply='明天见', cards=[])
        chat = self.chat('我：明天见\n我：？', '二')
        receipt = self.memory.feedback_record('PERSON_A', chat, proposal, sent_reply=['明天见', '？'])
        self.assertEqual((receipt['result'], receipt['adoption'], receipt['user_parts']), ('edited', 'restyled', ['？']))

    def test_repeated_boundary(self):
        self.assertEqual(best_match([{'replies': ['走，走，走']}], ['走', '走，走']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['好呀，那周六下午三点见']}], ['好呀', '那周六下午三点见']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['收到啦明天见']}], ['收到啦', '明天见']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['OK']}], 'ok').result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['ＯＫ']}], 'ok').result, 'verbatim')

    def test_a02_to_a05_no_style_sample(self):
        for index, (proposal, pieces) in enumerate([
                ('收到啦明天见', ['收到啦', '明天见']),
                ('好呀，那周六下午三点见', ['好呀', '那周六下午三点见']),
                ('走，走，走', ['走', '走，走']), ('OK', ['ok'])]):
            person = f'SPLIT_{index}'
            self.memory.person(person)
            sid = self.suggestion('上', person, proposal, [])
            source = dict(kind='chat', event_group='下', bubbles=[dict(speaker='我', text=w) for w in pieces])
            chat = self.memory.profile_update(person, source, [], self.store.revision('person:' + person))['source_id']
            receipt = self.memory.feedback_record(person, chat, sid, sent_reply=pieces)
            self.assertEqual(receipt['result'], 'verbatim')
            style = self.memory.style_update(chat, pieces, groups=[dict(bubbles=list(range(1, len(pieces)+1)), adoption='own')])
            self.assertIsNone(style['sample_source_id'])
            self.assertEqual([item['adoption'] for item in style['messages']], ['verbatim'] * len(pieces))

    def test_exhaustive_splits_and_particles(self):
        from itertools import combinations, product
        splits = [0, 0]
        standalone = particles = 0
        for proposal in ('那我们周六见', '收到啦明天见', '走，走，走', 'OK', '好的', '明天见', '好的呀'):
            for cuts in (1, 2):
                for points in combinations(range(1, len(proposal)), cuts):
                    edges = (0, *points, len(proposal))
                    pieces = [proposal[a:b] for a, b in zip(edges, edges[1:])]
                    for separators in product(('', '，', '。', '！', '？', '、', ' '), repeat=cuts):
                        candidate = ''.join(p + sep for p, sep in zip(pieces, (*separators, '')))
                        self.assertEqual(best_match([{'replies': [candidate]}], pieces).result, 'verbatim', (candidate, pieces))
                        splits[cuts - 1] += 1
                        standalone += int('，' in pieces)
            for i in range(len(proposal) + 1):
                for char in '呀啊啦吧呢哦嘛哈':
                    sent = proposal[:i] + char + proposal[i:]
                    self.assertEqual(best_match([{'replies': [proposal]}], sent).result, 'edited', (proposal, sent))
                    particles += 1
        self.assertEqual((splits, standalone, particles), ([140, 1372], 98, 272))

    def test_r1_original_mark_and_suffix_exhaustive(self):
        from itertools import product
        count = 0
        for pieces in (['走', '，', '走，走'], ['走，走', '，', '走']):
            for left, right in product(('', '，', '。', '！', '？', '、', ' '), repeat=2):
                proposal = pieces[0] + left + pieces[1] + right + pieces[2]
                for suffix in ('，', '。', '！', '？', '、', '😊', '👩‍💻', '❤️'):
                    sent = [*pieces[:-1], pieces[-1] + suffix]
                    self.assertEqual(best_match([{'replies': [proposal]}], sent).result, 'verbatim', (proposal, sent))
                    count += 1
        self.assertEqual(count, 784)

    def test_exhaustive_extra_bubbles(self):
        for proposal in ('那我们周六见', '收到啦明天见', '走，走，走', 'OK', '好的', '明天见', '好的呀'):
            for extra in ('，', '。', '！', '？', '、', '😊', '👩‍💻', '❤️'):
                self.assertEqual(best_match([{'replies': [proposal]}], [proposal, extra]).result, 'edited', (proposal, extra))

    def test_a01_a06_same_bubble(self):
        for n, (proposal, sent) in enumerate([('那我们周六见', '那我们周六见！'), ('好的', '好的😊')]):
            with self.subTest(sent=sent):
                sid = self.suggestion(f'上{n}', reply=proposal, cards=[])
                chat = self.memory.profile_update('PERSON_A', dict(kind='chat', event_group=f'下{n}',
                    bubbles=[dict(speaker='我', text=sent)]), [], self.store.revision('person:PERSON_A'))['source_id']
                data = self.command('feedback-record', dict(identifier='PERSON_A', chat_source_id=chat,
                    suggestion_source_id=sid, sent_reply=sent))['result']
                self.assertEqual((data['result'], data['judged_by'], data['learnable']), ('verbatim', 'code', False))
                self.assertIsNone(self.memory.style_update(chat, [sent])['sample_source_id'])

    def test_b3_keep_punctuation_away_from_cut(self):
        match = best_match([{'replies': ['好😊呀明天见']}], ['好呀', '明天见'])
        self.assertEqual(match.result, 'edited')
        self.assertEqual(match.fields()['user_parts'], ['😊'])

    def test_b3_boundary_and_extra_matrix(self):
        from itertools import product

        emoji = ('', '😊', '👩‍💻', '❤️', '1️⃣')
        punctuation = tuple('，。！？、')
        extras = (*punctuation, *emoji)
        count = 0
        for left, middle, right, original, split, extra in product(
                emoji, emoji, emoji, punctuation, (False, True), extras):
            pieces = ['走' + left, *([middle] if middle else []), right + '走']
            if split:
                pieces.append(original)
            else:
                pieces[-1] += original
            if extra:
                pieces.append(extra)
            match = best_match([{'replies': ['走，走' + original]}], pieces)
            expected = (('add', extra, len(pieces) - 1),) if extra else ()
            self.assertEqual((match.result, match.changes),
                             ('edited' if extra else 'verbatim', expected), pieces)
            count += 1
        self.assertEqual(count, 12500)

    def test_wave_and_ellipsis_positions_and_aliases(self):
        from itertools import product

        positions = {
            'start': ('{mark}明天见', ('{mark}', '明天见')),
            'middle': ('明天{mark}见', ('明天', '{mark}', '见')),
            'end': ('明天见{mark}', ('明天见', '{mark}')),
        }
        spellings = (('～', '～'), ('~', '～'), ('〜', '～'), ('…', '…'),
                     ('……', '…'), ('...', '…'), ('。。。', '…'))
        for (spelling, mark), (position, layouts), form, original in product(
                spellings, positions.items(), range(2), (False, True)):
            template = layouts[0]
            pieces = (template,) if form == 0 else layouts[1]
            proposal = template.format(mark=mark) if original else '明天见'
            sent = [piece.format(mark=spelling) for piece in pieces]
            with self.subTest(spelling=spelling, position=position, form=form, original=original):
                result = best_match([{'replies': [proposal]}], sent)
                added = position == 'end' and not original
                self.assertEqual(result.result, 'edited' if added else 'verbatim')
                self.assertEqual(result.fields()['user_parts'], [mark] if added else [])
                if added:
                    self.assertEqual(result.changes, (('add', mark, len(sent) - 1),))
        for mark in ('～', '…'):
            before = best_match([{'replies': [f'明天{mark}见']}], '明天见')
            self.assertEqual((before.result, before.changes), ('verbatim', ()))

    def test_b3_punctuation_and_emoji_position_matrix(self):
        from itertools import product
        from sr.voice import classify_messages

        # Each symbol uses the 12 combinations of position, bubble and origin.
        # Keep removals inside the corresponding original, attached-symbol case.
        layouts = (
            ('start', 'attached', ('{mark}明天见',), '{mark}明天见'),
            ('start', 'standalone', ('{mark}', '明天见'), '{mark}明天见'),
            ('middle', 'attached', ('明天{mark}', '见'), '明天{mark}见'),
            ('middle', 'standalone', ('明天', '{mark}', '见'), '明天{mark}见'),
            ('end', 'attached', ('明天见{mark}',), '明天见{mark}'),
            ('end', 'standalone', ('明天见', '{mark}'), '明天见{mark}'),
        )
        count = 0
        for mark, (position, bubble, pieces, original), in_suggestion in product(
                ('？', '！', '，', '😊'), layouts, (False, True)):
            proposal = original.format(mark=mark) if in_suggestion else '明天见'
            sent = [piece.format(mark=mark) for piece in pieces]
            with self.subTest(mark=mark, position=position, bubble=bubble,
                              in_suggestion=in_suggestion, proposal=proposal, sent=sent):
                added_tail = (position, bubble, in_suggestion) == ('end', 'standalone', False)
                expected = 'edited' if added_tail else 'verbatim'
                expected_changes = (('add', mark, len(sent) - 1),) if added_tail else ()
                delivery = {'replies': [proposal]}
                match = best_match([delivery], sent)
                self.assertEqual((match.result, match.judged_by, match.changes),
                                 (expected, 'code', expected_changes))
                self.assertEqual(match.fields()['user_parts'], [mark] if added_tail else [])

                bubbles = [{'speaker': '我', 'text': piece} for piece in sent]
                outcomes = [outcome for _, outcome in classify_messages(
                    bubbles, range(len(bubbles)), [('suggestion', 1, delivery)], {})]
                expected_parts = [[] for _ in sent]
                if added_tail:
                    expected_parts[-1] = [mark]
                self.assertEqual([(o['learnable'], o['user_parts']) for o in outcomes],
                                 [(bool(parts), parts) for parts in expected_parts])

                if in_suggestion and bubble == 'attached':
                    removed = best_match([delivery], ['明天见'])
                    expected_removal = (('remove', mark, 0),) if position == 'middle' else ()
                    self.assertEqual((removed.result, removed.judged_by, removed.changes),
                                     ('edited' if expected_removal else 'verbatim',
                                      'code', expected_removal))
                    self.assertEqual(removed.fields()['user_parts'], [mark] if expected_removal else [])
            count += 1
        self.assertEqual(count, 48)

    def test_exhaustive_suffix(self):
        count = 0
        for proposal in ('那我们周六见', '收到啦明天见', '走，走，走', 'OK', '好的', '明天见', '好的呀'):
            for extra in ('，', '。', '！', '？', '、', '😊', '👩‍💻', '❤️'):
                self.assertEqual(best_match([{'replies': [proposal]}], proposal + extra).result, 'verbatim')
                count += 1
        self.assertEqual(count, 56)

    def test_split_separator_on_either_side(self):
        for mark in '，。！？、 ':
            for left, right in ((mark, ''), ('', mark), (mark, mark)):
                self.assertEqual(best_match([{'replies': ['收到啦明天见']}], ['收到啦'+left, right+'明天见']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['走，走，走']}], ['走', '，', '走，走']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['走，走，走']}], ['走', '走', '，', '走']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['明天见？']}], ['明天见', '？']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['好的😊']}], ['好的', '😊']).result, 'verbatim')
        self.assertEqual(best_match([{'replies': ['走，走，走']}], ['走，走，走', '，']).result, 'edited')

    def check_restyles(self, versions, sent, parts):
        origin = self.chat('对方：出发吗', '上')
        for number, replies in enumerate(versions, 1):
            suggestion = self.command('suggestion-record', dict(identifier='PERSON_A',
                replies=replies, cards=[f'V{number:02}'], topic='daily', round=1,
                event_group='上', chat_source_id=origin))['result']
        source = dict(kind='chat', event_group='下', bubbles=[dict(speaker='我', text=sent)])
        chat = self.command('profile-update', dict(identifier='PERSON_A', source=source, ops=[],
            expected=self.store.revision('person:PERSON_A')))['result']['source_id']
        with self.subTest(command='feedback-record'):
            receipt = self.command('feedback-record', dict(identifier='PERSON_A', chat_source_id=chat,
                suggestion_source_id=suggestion['source_id'], sent_reply=sent,
                reaction='对方接着说', category='接住展开'))['result']
            self.assertEqual((receipt['recorded'], receipt['result'], receipt['adoption'], receipt['judged_by']),
                             (True, 'edited', 'restyled', 'code'))
            self.assertEqual(receipt['suggestion_version'], len(versions))
            self.assertEqual(receipt['cards'], [f'V{len(versions):02}'])
            saved = json.loads(self.store.query("SELECT content FROM sources WHERE kind='suggestion-result'")[0]['content'])
            for result in (receipt, saved):
                self.assertEqual((result['learnable'], result['user_parts']), (bool(parts), parts))
                self.assertEqual([e['text'] for e in result.get('edits', [])], parts)
        with self.subTest(command='style-update'):
            style = self.command('style-update', dict(chat_source_id=chat, messages=[sent],
                groups=[dict(bubbles=[1], adoption='own')]))['result']
            item = style['messages'][0]
            self.assertEqual((item['adoption'], item['suggestion_version']), ('restyled', len(versions)))
            self.assertEqual((item['learnable'], item['user_parts']), (bool(parts), parts))
            self.assertEqual(style['samples'], dict(chats=0, messages=0))
            self.assertEqual(style['show_notice'], bool(parts))
            samples = self.store.query("SELECT content FROM sources WHERE kind='style-sample'")
            self.assertEqual(len(samples), int(bool(parts)))
            if parts:
                messages = json.loads(samples[0]['content'])['messages']
                self.assertEqual([m['user_parts'] for m in messages], [parts])

    def test_restyles_different_versions_do_not_learn(self):
        self.check_restyles([['甲呀呀呀乙丙'], ['甲啊乙吧丙']], '甲乙丙', [])

    def test_restyles_different_alternatives_do_not_learn(self):
        self.check_restyles([['甲呀乙', '甲啊乙']], '甲乙', [])

    def test_restyles_identical_edits_learn_once(self):
        self.check_restyles([['甲呀乙'], ['甲呀乙']], '甲乙', ['呀'])

    def test_restyles_latest_version_even_when_older_has_one_edit(self):
        self.check_restyles([['甲呀乙丙'], ['甲啊乙吧丙']], '甲乙丙', [])

    def test_nontext_emoji(self):
        for sent in ('😊', '👩‍💻', '❤️', '1️⃣', '🇨🇳'):
            self.assertEqual(best_match([{'replies': ['明天见']}], sent).result, 'unused', sent)

    def test_feedback_followup_only_bridges_the_immediately_previous_question(self):
        sid = self.suggestion('生成', reply='周六见')
        self.memory.profile_update('PERSON_A', dict(kind='chat', event_group='追问',
            bubbles=[dict(speaker='对方', text='刚看到')], followup_pending=True), [],
            self.store.revision('person:PERSON_A'))
        host = self.chat('我：周六见', '补充')
        req = dict(identifier='PERSON_A', chat_source_id=host, suggestion_source_id=sid,
                   sent_reply='周六见', reaction='好', category='接住展开')
        self.assertFalse(self.memory.feedback_record(**req)['recorded'])
        self.assertTrue(self.memory.feedback_record(**req, followup=True)['recorded'])
        later = self.chat('我：周六见呀', '迟到')
        self.assertFalse(self.memory.feedback_record(**dict(req, chat_source_id=later),
                                                    followup=True)['recorded'])

    def test_a23_a24_empty_previous_turn(self):
        first = self.suggestion('一', reply='那就周六见', cards=[])
        self.chat('对方：嗯', '二')
        chat = self.memory.profile_update('PERSON_A', dict(kind='chat', event_group='三',
            bubbles=[dict(speaker='我', text='那就周六见')]), [], self.store.revision('person:PERSON_A'))['source_id']
        self.assertFalse(self.memory.feedback_record('PERSON_A', chat, first, sent_reply='那就周六见')['recorded'])
        self.assertFalse(self.store.query("SELECT 1 FROM sources WHERE kind='suggestion-result'"))
        hit = self.memory.style_update(chat, ['那就周六见'])['messages'][0]
        self.assertEqual((hit['adoption'], hit['learnable']), ('verbatim', False))

    def test_a09_to_a21_adoption(self):
        cases = [
            ('好的呀', ['好的'], None, [], 'restyled', 'edited', ['呀']),
            ('好呀，明天见', ['好', '明天见啦'], None, [], 'restyled', 'edited', ['呀', '啦']),
            ('哈哈哈', ['哦'], None, [], None, 'unknown', []),
            ('我1.5小时后到', ['我1', '5小时后到'], None, [], None, 'unknown', []),
            ('要不周六一起吃个饭', ['周六有空的话一起吃饭呀'], 'restyled', ['有空的话','呀'], 'restyled','edited',['有空的话','呀']),
            ('那你早点休息', ['那你早点休息吧，我也睡了'], 'added', ['我也睡了'], 'added', 'edited', ['我也睡了']),
            ('周六吃饭，顺便看电影', ['周六吃饭吧'], 'partial', [], 'partial', 'edited', []),
            ('那周六见', ['周日行吗'], 'own', [], 'own', 'unused', []),
            ('明天见', ['明天见'], 'own', [], 'verbatim', 'verbatim', []),
            ('好的', ['😊', '？！'], None, [], None, 'unused', []),
            ('问一下', ['？？'], None, [], None, 'unused', []),
            ('好的', ['好的', '😊'], None, [], 'restyled', 'edited', ['😊']),
        ]
        for n, (proposal, sent, model, parts, adoption, expected, fragments) in enumerate(cases):
            with self.subTest(proposal=proposal, sent=sent):
                person = f'CASE_{n}'
                self.memory.person(person)
                sid = self.suggestion('上', person, proposal, [])
                bubbles = [dict(speaker='我', text=w) for w in sent]
                chat = self.memory.profile_update(person, dict(kind='chat', event_group='下', bubbles=bubbles),
                                                  [], self.store.revision('person:' + person))['source_id']
                args = dict(groups=[dict(bubbles=list(range(1, len(sent)+1)), adoption=model,
                                         user_parts=parts, version=1)]) if model else {}
                receipt = self.memory.feedback_record(person, chat, sid, sent_reply=sent, **args)
                self.assertEqual(receipt['result'], expected)
                self.assertNotIn('similarity', receipt)
                if expected == 'unknown':
                    self.assertEqual((receipt['recorded'], receipt['reason']), (False, 'undecided'))
                elif expected == 'unused' and not model:
                    saved = self.store.query("SELECT content FROM sources WHERE kind='suggestion-result' AND person_id=?", (person,))
                    self.assertEqual(json.loads(saved[0]['content'])['sent_reply'], sent)
                else:
                    self.assertEqual(receipt['adoption'], adoption)
                    self.assertEqual(receipt['judged_by'], 'model' if model == adoption else 'code')
                    self.assertEqual(receipt['user_parts'], fragments)
                before = self.memory.voice_style(person)['samples']['messages']
                style = self.memory.style_update(chat, sent, **args)
                self.assertEqual(style['samples']['messages'] - before, int(adoption == 'own'))
                self.assertEqual(bool(style['sample_source_id']), bool(fragments or adoption == 'own'))
                if fragments:
                    sample = self.store.query('SELECT content FROM sources WHERE id=?', (style['sample_source_id'],))[0]
                    saved = json.loads(sample['content'])['messages']
                    self.assertEqual([p for m in saved for p in m['user_parts']], fragments)
                    self.assertFalse(any('text' in m for m in saved))

    def test_a13_a15_invalid_parts_atomic(self):
        for n, (proposal, sent, parts) in enumerate([
                ('我1.5小时后到', ['我1', '5小时后到'], []),
                ('要不周六一起吃个饭', ['周六有空的话一起吃饭呀'], ['呀', '下次'])]):
            sid = self.suggestion(str(n), reply=proposal, cards=[])
            chat = self.memory.profile_update('PERSON_A', dict(kind='chat', event_group='新'+str(n),
                bubbles=[dict(speaker='我', text=w) for w in sent]), [], self.store.revision('person:PERSON_A'))['source_id']
            groups = [dict(bubbles=list(range(1, len(sent)+1)), adoption='restyled', user_parts=parts)]
            before = list(self.store.db.iterdump())
            with self.assertRaises(Error):
                self.memory.feedback_record('PERSON_A', chat, sid, sent_reply=sent, groups=groups)
            with self.assertRaises(Error):
                self.memory.style_update(chat, sent, groups=groups)
            self.assertEqual(before, list(self.store.db.iterdump()))

    def test_a26_explicit_feedback(self):
        sid = self.suggestion('上', cards=[])
        chat = self.chat('我改了一下才发', '下')
        reply = self.command('feedback-record', dict(identifier='PERSON_A', chat_source_id=chat,
                             suggestion_source_id=sid, result='edited'))['result']
        self.assertEqual((reply['result'], reply['judged_by'], reply['learnable']), ('edited', 'user', False))

    def test_reply_cards_follow_the_matched_reply(self):
        origin = self.chat('对方：下周有空吗', '生成')
        request = dict(identifier='PERSON_A', replies=['周六见', '周日见'], topic='daily',
                       round=1, event_group='生成', chat_source_id=origin)
        cardless = self.command('suggestion-record', dict(request, cards=[]))['result']
        self.assertEqual((cardless['duplicate'], cardless['version']), (False, 1))
        suggestion = self.command('suggestion-record', dict(
            request, cards=['V09', 'V22'], reply_cards=[['V09'], ['V22']]))['result']
        sent = self.chat('我：周日见', '发出')
        result = self.command('feedback-record', dict(
            identifier='PERSON_A', chat_source_id=sent, suggestion_source_id=suggestion['source_id'],
            sent_reply='周日见', reaction='对方确认', category='接住展开'))['result']
        self.assertEqual((result['result'], result['cards']), ('verbatim', ['V22']))

    def test_cardless_suggestion_is_matched_but_never_learned(self):
        def save_chat(event, *bubbles):
            revision = self.command('profile-get', dict(identifier='PERSON_A'))['result']['revision']
            return self.command('profile-update', dict(
                identifier='PERSON_A', expected=revision, ops=[],
                source=dict(kind='chat', event_group=event,
                            bubbles=[dict(speaker=who, text=text) for who, text in bubbles])))['result']['source_id']

        reply = '收到 我傍晚过去拿'
        origin = save_chat('取钥匙', ('对方', '钥匙我放在前台了'))
        suggestion = self.command('suggestion-record', dict(
            identifier='PERSON_A', replies=[reply], cards=[], topic='daily',
            round=1, event_group='取钥匙', chat_source_id=origin))['result']
        saved = json.loads(self.command('source-get', dict(
            identifier='PERSON_A', source_id=suggestion['source_id']))['result']['content'])
        self.assertEqual((saved['versions'][0]['cards'], saved['versions'][0]['reply_cards']), ([], [[]]))

        sent = save_chat('拿到了', ('我', reply), ('对方', '好'))
        feedback = self.command('feedback-record', dict(
            identifier='PERSON_A', chat_source_id=sent, suggestion_source_id=suggestion['source_id'],
            sent_reply=reply))['result']
        self.assertEqual((feedback['recorded'], feedback['result'], feedback['adoption'], feedback['judged_by']),
                         (True, 'verbatim', 'verbatim', 'code'))
        self.assertIs(feedback['learnable'], False)
        self.assertEqual((feedback['cards'], feedback['changes'], feedback['skipped_cards']), ([], [], []))
        claims = self.command('profile-get', dict(identifier='PERSON_A'))['result']['claims']
        self.assertFalse([claim for claim in claims if '[反应]' in claim['content']])

        style = self.command('style-update', dict(chat_source_id=sent, messages=[reply]))['result']
        self.assertEqual([(row['adoption'], row['learnable']) for row in style['messages']], [('verbatim', False)])
        self.assertEqual(style['samples'], {'chats': 0, 'messages': 0})
        self.assertIsNone(style['sample_source_id'])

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
            'versions': [{'replies': request['replies'], 'cards': request['cards'],
                          'reply_cards': [request['cards']], 'topic': request['topic']}],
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
        match = best_match(versions, request['replies'][0])
        self.assertEqual((match.version, match.result), (1, 'verbatim'))
        match = best_match(versions, rewrite['replies'][0])
        self.assertEqual((match.version, match.result), (2, 'verbatim'))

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
        match = best_match([plain, question, comma], sent)
        self.assertEqual((match.version, match.result), (3, 'verbatim'))
        match = best_match([question, comma], sent)
        self.assertEqual((match.version, match.result), (2, 'verbatim'))
        match = best_match([plain, plain, question], sent)
        self.assertEqual((match.version, match.result), (3, 'verbatim'))

    def test_suggestion_rejects_cards_outside_the_bundled_range(self):
        for card in ('V00', 'V98'):
            with self.subTest(card=card), self.assertRaisesRegex(Error, 'knowledge card'):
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
        match = best_match(versions, '第9版' + '甲' * 1950)
        self.assertEqual((match.version, match.result), (10, 'verbatim'))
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
                    self.assertEqual((receipt['result'], receipt['recorded'], receipt['learnable']), ('unknown', False, False))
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
