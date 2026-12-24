"""Card maintenance and card upgrades for existing private storage. All data is synthetic."""
from contextlib import closing
from copy import deepcopy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import update_cards
from sr.integrity import Conflict, Error, Store
from sr.knowledge import TOPIC_RULE_LIMIT, Knowledge, bundled_rules
from sr.memory import Memory
from sr.runtime import Runtime

# Synthetic cards take numbers that were never shipped or retired, so real cards cannot collide with them.
_BUNDLE = json.loads((ROOT / update_cards.RULES).read_text(encoding='utf-8'))
FREE = sorted({f'V{n:02}' for n in range(1, 100)}
              - {rule['id'] for rule in _BUNDLE['rules']} - set(_BUNDLE.get('retired_ids', [])))
NEW = FREE[-1]
NEW_CARD = f'''
## {NEW} 合成卡片标题

- **来源**：合成示例
- **情境线索**：合成情境
- **回复方向**：
  1. 合成做法
- **不要这样**：合成反例
- **改写示范**：
  - 合成示范
'''
NEW_ROW = f'| {NEW} | 合成的一句话方向 | 合成情境线索 |\n'


class UpdateCardsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        for name in ('references', 'assets'):
            shutil.copytree(ROOT / name, self.root / name)
        for name in ('SKILL.md', *update_cards.COUNTS):
            shutil.copy(ROOT / name, self.root / name)

    def edit(self, name, old, new):
        path = self.root / name
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')

    def add_card(self, card=NEW_CARD, row=NEW_ROW):
        path = self.root / 'references/kb/daily.md'
        path.write_text(path.read_text(encoding='utf-8') + card, encoding='utf-8', newline='\n')
        self.edit(update_cards.INDEX, '| V34 |', row + '| V34 |')

    def problems(self):
        errors, files = update_cards.expected_files(self.root)
        self.assertEqual(files, {}, 'Nothing may be written when a problem was found')
        return '\n'.join(errors)

    def test_repository_files_are_in_sync(self):
        errors, files = update_cards.expected_files()
        self.assertEqual(errors, [])
        for name, text in files.items():
            with self.subTest(file=name):
                self.assertEqual((ROOT / name).read_text(encoding='utf-8'), text)

    def test_new_card_updates_rules_and_counts_only(self):
        before = json.loads((self.root / update_cards.RULES).read_text(encoding='utf-8'))['rules']
        self.add_card()
        errors, files = update_cards.expected_files(self.root)
        self.assertEqual(errors, [])
        rules = json.loads(files[update_cards.RULES])['rules']
        self.assertEqual([rule for rule in rules if rule['id'] != NEW], before)
        added = next(rule for rule in rules if rule['id'] == NEW)
        self.assertEqual((added['topic'], added['content'], added['source_refs']),
                         ('daily', '合成的一句话方向', [f'builtin:{NEW}']))
        for name in update_cards.COUNTS:
            self.assertRegex(files[name], rf'(?<!\d){len(rules)} (?:张方法卡|張方法卡|method cards)')

    def test_retired_card_leaves_a_gap(self):
        path = self.root / 'references/kb/review.md'
        text = path.read_text(encoding='utf-8')
        start = text.index('## V32 ')
        path.write_text(text[:start] + text[text.index('## V33 '):], encoding='utf-8', newline='\n')
        self.assertIn('V32 在目录里，但没有完整卡片', self.problems())
        index = self.root / update_cards.INDEX
        lines = index.read_text(encoding='utf-8').splitlines(keepends=True)
        index.write_text(''.join(line for line in lines if not line.startswith('| V32 |')), encoding='utf-8', newline='\n')
        self.assertIn('提到了不存在的 V32', self.problems())
        for path in (self.root / 'references').rglob('*.md'):
            path.write_text(path.read_text(encoding='utf-8').replace('V32', '旧卡'), encoding='utf-8', newline='\n')
        errors, files = update_cards.expected_files(self.root)
        self.assertEqual(errors, [])
        bundle = json.loads(files[update_cards.RULES])
        self.assertNotIn('V32', {rule['id'] for rule in bundle['rules']})
        self.assertEqual(bundle['retired_ids'], sorted({*_BUNDLE.get('retired_ids', []), 'V32'}))
        (self.root / update_cards.RULES).write_text(files[update_cards.RULES], encoding='utf-8', newline='\n')
        self.add_card(NEW_CARD.replace(NEW, 'V32'), NEW_ROW.replace(NEW, 'V32'))
        self.assertIn('V32 已经停用过', self.problems())

    def test_everything_init_rejects_is_reported_first(self):
        cases = {
            'personal.md 不是可用的分卷': ('personal', NEW_ROW),
            f'{NEW} 的一句话方向太长': ('daily', NEW_ROW.replace('合成的一句话方向', '长' * 1201)),
            f'{NEW} 的一句话方向太长，或含有不能保存的字符': ('daily', NEW_ROW.replace('合成的一句话方向', '合成\x00方向')),
        }
        for message, (volume, row) in cases.items():
            with self.subTest(message=message):
                self.setUp()
                if volume == 'daily':
                    self.add_card(row=row)
                else:
                    (self.root / f'references/kb/{volume}.md').write_text(NEW_CARD, encoding='utf-8')
                    index = self.root / update_cards.INDEX
                    index.write_text(index.read_text(encoding='utf-8') + f'\n## 新分卷（kb/{volume}.md）\n\n' + row,
                                     encoding='utf-8', newline='\n')
                self.assertIn(message, self.problems())

    def test_generated_rules_initialize_a_new_store(self):
        self.add_card()
        rules = json.loads(update_cards.expected_files(self.root)[1][update_cards.RULES])['rules']
        with patch('sr.knowledge.bundled_rules', lambda: tuple(rules)), \
                closing(Store(self.root / 'private', create=True)) as store:
            self.assertIs(Knowledge(store).initialize()['initialized'], True)

    def test_problems_name_the_card(self):
        cases = {
            '缺少：不要这样': lambda: self.add_card(NEW_CARD.replace('- **不要这样**：合成反例\n', '')),
            f'{NEW} 有完整卡片，但目录里没有': lambda: self.add_card(row=''),
            '有编号、一句话方向和情境线索三格': lambda: self.add_card(row=f'| {NEW} | 合成的一句话方向 |\n'),
            '一个分卷最多 32 张': lambda: [self.add_card(NEW_CARD.replace(NEW, card), NEW_ROW.replace(NEW, card))
                                    for card in FREE[-TOPIC_RULE_LIMIT:]],
            'V17 出现了不止一次': lambda: self.add_card(NEW_CARD.replace(NEW, 'V17'), ''),
        }
        for message, change in cases.items():
            with self.subTest(message=message):
                self.setUp()
                change()
                self.assertIn(message, self.problems())


class CardUpgradeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name).resolve() / 'private', create=True)
        self.addCleanup(self.store.close)
        self.knowledge = Knowledge(self.store)
        self.knowledge.initialize()
        self.memory = Memory(self.store)
        self.memory.person('PERSON_A', ['甲'])

    def ship(self, change):
        """Pretend a later package shipped changed cards."""
        rules = {rule['id']: deepcopy(rule) for rule in bundled_rules()}
        change(rules)
        patcher = patch('sr.knowledge.bundled_rules', lambda: tuple(rules.values()))
        patcher.start()
        self.addCleanup(patcher.stop)
        return rules

    @staticmethod
    def new_card(rules, card=NEW):
        rules[card] = dict(rules['V17'], id=card, content='合成的新方法', source_refs=[f'builtin:{card}'])

    def active(self):
        rows = self.store.query('SELECT data FROM core_rules WHERE version=?', (self.knowledge.version(),))
        return {rule['id']: rule for rule in (json.loads(row['data']) for row in rows)}

    def adopt(self, rules, replace=()):
        proposal = self.knowledge.propose_core(rules, '合成的本地调整', list(replace))['proposal_id']
        self.knowledge.commit_core(proposal, self.knowledge.version(), confirmed=True)

    def flag(self):
        return Runtime(self.store).context('PERSON_A').get('theory_update_available')

    def upgrade(self):
        return self.knowledge.update_cards(confirmed=True, expected_version=self.knowledge.version())

    def test_same_cards_change_nothing(self):
        self.assertIsNone(self.flag())
        self.assertIs(Runtime(self.store).status('PERSON_A')['theory_update_available'], False)
        self.assertEqual(self.knowledge.initialize(), {'initialized': False, 'core_version': 1})
        self.assertEqual(self.knowledge.update_cards(), {'core_version': 1, 'update_available': False})
        self.assertIs(self.upgrade()['updated'], False)
        self.assertEqual(self.store.query('SELECT count(*) AS n FROM core_versions')[0]['n'], 1)

    def test_nothing_is_written_until_the_user_agrees(self):
        self.ship(self.new_card)
        before = self.active()
        self.assertIs(self.flag(), True)
        self.assertIs(self.flag(), True, 'A cached context keeps the notice')
        self.assertIs(Runtime(self.store).status('PERSON_A')['theory_update_available'], True)
        self.assertEqual(self.knowledge.initialize(), {'initialized': False, 'core_version': 1})
        preview = self.knowledge.update_cards()
        self.assertEqual((preview['core_version'], preview['cards_added']), (1, [NEW]))
        with self.assertRaises(Conflict):
            self.knowledge.update_cards(confirmed=True, expected_version=2)
        with self.assertRaises(Error):
            self.knowledge.update_cards(confirmed=True)
        self.assertEqual(self.active(), before)
        self.assertEqual(self.store.query('SELECT count(*) AS n FROM core_versions')[0]['n'], 1)

    def test_untouched_store_takes_new_changed_and_retired_cards(self):
        def change(rules):
            self.new_card(rules)
            rules['V17']['content'] = '合成的改写方向'
            del rules['V32']
        rules = self.ship(change)
        self.assertIs(self.flag(), True)
        result = self.upgrade()
        self.assertEqual((result['cards_added'], result['cards_updated'], result['cards_retired'], result['local_changes_kept']),
                         ([NEW], ['V17'], ['V32'], []))
        self.assertEqual((result['previous_version'], result['core_version'], result['updated']), (1, 2, True))
        self.assertEqual(self.active(), rules)
        self.assertIsNone(self.flag())
        self.assertIs(self.upgrade()['updated'], False)

    def test_local_changes_survive_repeated_upgrades(self):
        mine = dict(self.active()['V17'], content='用户自己改的方向')
        added = dict(mine, id='MY_RULE', content='用户自己加的规则')
        self.adopt([mine, added], ['V17', 'V32'])
        rules = self.ship(lambda rules: (self.new_card(rules), rules['V17'].update(content='新版方向'),
                                         rules['V20'].update(content='新版调侃'), rules['V32'].update(content='新版相处')))
        result = self.upgrade()
        self.assertEqual((result['cards_added'], result['cards_updated'], result['local_changes_kept']),
                         ([NEW], ['V20'], ['V17', 'V32']))
        self.assertEqual(result['local_rules_kept'], ['MY_RULE'])
        active = self.active()
        self.assertEqual((active['V17'], active['MY_RULE'], active['V20']), (mine, added, rules['V20']))
        self.assertNotIn('V32', active)
        rules['V20']['content'] = '再下一版调侃'
        self.assertEqual(self.upgrade()['cards_updated'], ['V20'])
        self.assertEqual((self.active()['V17'], self.active()['MY_RULE']), (mine, added))
        self.assertIs(self.upgrade()['updated'], False)

    def test_a_changed_card_is_still_reported_as_changed_after_retirement(self):
        mine = dict(self.active()['V32'], content='用户自己改的相处方法')
        self.adopt([mine, dict(mine, id='MY_RULE', content='用户自己加的规则')], ['V32'])
        rules = self.ship(lambda rules: rules.pop('V32'))
        for number in range(2):
            with self.subTest(upgrade=number):
                rules['V20']['content'] = f'新版调侃{number}'
                result = self.upgrade()
                self.assertEqual((result['local_changes_kept'], result['local_rules_kept'], result['cards_retired']),
                                 (['V32'], ['MY_RULE'], []))
                self.assertEqual(self.active()['V32'], mine)

    def test_rollback_is_respected_until_newer_cards_ship(self):
        self.ship(lambda rules: rules['V17'].update(content='新版方向'))
        version = self.upgrade()['core_version']
        self.knowledge.rollback_core(1, version)
        self.assertFalse(self.knowledge.bundled_update_available())
        self.assertIs(self.upgrade()['updated'], False)
        self.assertEqual(self.knowledge.version(), 1)

    def test_every_standard_context_keeps_the_notice(self):
        extra = [dict(self.active()['V17'], id=f'MY_{n}', content=f'自己加的规则{n}') for n in range(TOPIC_RULE_LIMIT)]
        self.adopt(extra)
        self.ship(self.new_card)
        overflow = Runtime(self.store).context('PERSON_A')
        self.assertEqual((overflow['path'], overflow['needs_theory_consolidation'], overflow['theory_update_available']),
                         ('STANDARD', True, True))
        for topic, reason in (('invite', 'compact context'), ('review', 'dated context')):
            with self.subTest(reason=reason):
                sizes = iter([99, 1] if reason == 'compact context' else [1, 99])
                payload = Runtime._context_payload
                with patch.object(Runtime, '_context_payload', staticmethod(lambda result: payload(result) + ' ' * (next(sizes) * 1024))):
                    result = Runtime(self.store).context('PERSON_A', topic)
                self.assertIn(reason, result['reason'])
                self.assertIs(result['theory_update_available'], True)

    def test_shipped_reasons_are_reserved(self):
        with self.assertRaisesRegex(Error, 'reserved'):
            self.knowledge.propose_core([dict(self.active()['V17'], id='X1')], 'bundled update')

    def test_new_card_can_be_recorded_and_a_retired_one_still_gets_feedback(self):
        def chat(group, words):
            return self.memory.profile_update('PERSON_A', {'kind': 'chat', 'event_group': group, 'bubbles': [
                {'speaker': '对方', 'text': '合成来话' + group}, *({'speaker': '我', 'text': word} for word in words)]},
                [], self.store.revision('person:PERSON_A'))['source_id']
        with self.assertRaisesRegex(Error, 'unknown knowledge card'):
            self.memory.suggestion_record('PERSON_A', ['合成回复'], [NEW], 'daily', 1, '一', chat('一', []))
        first = chat('二', [])
        saved = self.memory.suggestion_record('PERSON_A', ['合成的一句回复'], ['V32'], 'daily', 2, '二', first)
        self.ship(lambda rules: (self.new_card(rules), rules.pop('V32')))
        second = chat('三', ['合成的一句回复'])
        receipt = self.memory.feedback_record('PERSON_A', second, saved['source_id'], sent_reply='合成的一句回复',
                                              category='接住展开', reaction='合成做法 → 对方接住')
        self.assertEqual(receipt['cards'], ['V32'])
        self.memory.suggestion_record('PERSON_A', ['合成新回复'], [NEW], 'daily', 3, '三', second)
        with self.assertRaisesRegex(Error, 'unknown knowledge card'):
            self.memory.suggestion_record('PERSON_A', ['另一句'], ['V32'], 'daily', 3, '三', second)


if __name__ == '__main__':
    unittest.main()
