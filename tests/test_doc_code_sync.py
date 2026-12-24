"""Check knowledge cards, documented topics, and commands against the bundled rules and CLI."""
import ast
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.knowledge import TOPICS  # noqa: E402
from sr.voice import VOICE_HEADER, VOICE_LIMIT, render_voice  # noqa: E402
from validate_skill import ALLOWED  # noqa: E402

COMMAND_DOCS = ('docs/commands.md', 'docs/commands.en.md')
COMMAND_INVOCATION = (
    r'\b(?:python3?|py)(?:[ \t]+-B)?[ \t]+scripts/social_reply\.py[ \t]+'
    r'''(?:(?:--data|--binding)(?:[ \t]+|=)(?:"[^"\r\n]+"|'[^'\r\n]+'|[^ \t\r\n]+)[ \t]+)*'''
    r'([^ \t\r\n`]+)'
)
COMMAND_TABLE = re.compile(
    r'^[ \t]*\|[ \t]*(?:Command|命令)[ \t]*\|[^\n]*\n'
    r'[ \t]*\|[ \t]*:?-+:?[ \t]*\|[^\n]*\n'
    r'((?:[ \t]*\|[^\n]+(?:\n|$))+)',
    re.MULTILINE,
)


KB_VOLUMES = re.compile(r'(?<![\w/])(?:references/|\./)?(kb/[\w-]+(?:/[\w-]+)*\.md)\b')
KB_CARD_HEADING = re.compile(r'^## (V[0-9]{2})(?= |$)', re.MULTILINE)
KB_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')


def strip_fenced_blocks(text):
    """Drop fenced code blocks, closing only on the same fence char with at least the opening length."""
    kept, fence = [], None
    for line in text.splitlines():
        match = KB_FENCE.match(line)
        if fence is None:
            if match and not (match.group(1)[0] == '`' and '`' in match.group(2)):
                fence = match.group(1)
                continue
            kept.append(line)
        elif match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                and not match.group(2).strip():
            fence = None
    return '\n'.join(kept)


class DocCodeSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cli = ast.parse((ROOT / 'scripts' / 'social_reply.py').read_text(encoding='utf-8'))
        # Only == branches in main() and dispatch() are recognized. Update this
        # test if the CLI changes to a command mapping or match.
        cls.commands = {
            node.comparators[0].value
            for node in ast.walk(cli)
            if isinstance(node, ast.Compare)
            and ast.unparse(node.left) in {'args.command', 'command'}
            and isinstance(node.ops[0], ast.Eq)
            and isinstance(node.comparators[0], ast.Constant)
            and isinstance(node.comparators[0].value, str)
        }

    def assert_knowledge_index_count(self, rules, index):
        rows = sum(line.startswith('| V') for line in index.splitlines())
        self.assertEqual(rows, len(rules), 'KB index and bundled theory rule counts differ')

    def test_knowledge_index_matches_bundled_rule_count(self):
        rules = json.loads((ROOT / 'assets/theory-core.json').read_text(encoding='utf-8'))['rules']
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        self.assert_knowledge_index_count(rules, index)

    def test_knowledge_index_preserves_invitation_guidance(self):
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        expected_phrases = {
            'V09': '只给一次',
            'V25': '隔几天再低成本约一次',
            'V36': '请对方自己挑日子',
            'V06': '问一句哪天方便',
        }
        for card_id, phrase in expected_phrases.items():
            with self.subTest(card_id=card_id):
                rows = [line for line in index.splitlines() if line.startswith(f'| {card_id} |')]
                self.assertEqual(len(rows), 1, f'Expected one KB index row for {card_id}')
                self.assertIn(phrase, rows[0].split('|')[2])

    def test_knowledge_index_rejects_a_missing_rule_row(self):
        rules = json.loads((ROOT / 'assets/theory-core.json').read_text(encoding='utf-8'))['rules']
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        lines = index.splitlines()
        lines.pop(next(i for i, line in enumerate(lines) if line.startswith('| V')))
        with self.assertRaisesRegex(AssertionError, 'counts differ'):
            self.assert_knowledge_index_count(rules, '\n'.join(lines))

    def test_knowledge_index_topics_match_bundled_rules(self):
        rules = json.loads((ROOT / 'assets/theory-core.json').read_text(encoding='utf-8'))['rules']
        expected = {rule['id']: rule['topic'] for rule in rules}
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        self.assertEqual(self.index_topics(index), expected)

    def test_knowledge_index_topics_reject_a_misplaced_rule(self):
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        topics = self.index_topics(index)
        rows = [line for line in index.splitlines() if line.startswith('| V')]
        moved = rows[0]
        lines = [line for line in index.splitlines() if line != moved]
        target = next(i for i, line in enumerate(lines) if line.startswith('## ') and 'kb/' in line
                      and f"kb/{topics[moved.split('|')[1].strip()]}.md" not in line)
        lines.insert(target + 1, moved)
        self.assertNotEqual(self.index_topics('\n'.join(lines)), topics)

    @staticmethod
    def index_topics(index):
        topics, current = {}, None
        for line in index.splitlines():
            heading = re.match(r'^## .*kb/([\w-]+)\.md', line)
            if heading:
                current = heading.group(1)
            elif line.startswith('| V'):
                topics[line.split('|')[1].strip()] = current
        return topics

    @staticmethod
    def load_knowledge_card_inputs():
        volumes = {
            path.stem: path.read_text(encoding='utf-8')
            for path in sorted((ROOT / 'references' / 'kb').glob('*.md'))
        }
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        rules = json.loads((ROOT / 'assets/theory-core.json').read_text(encoding='utf-8'))['rules']
        return volumes, index, rules

    def assert_knowledge_cards(self, volumes, index, rules):
        cards = [
            (card_id, volume)
            for volume, contents in volumes.items()
            for card_id in KB_CARD_HEADING.findall(strip_fenced_blocks(contents))
        ]
        self.assertCountEqual([card_id for card_id, _ in cards], [rule['id'] for rule in rules], 'Card IDs differ')
        card_topics = dict(cards)
        self.assertEqual(card_topics, self.index_topics(index), 'Card volumes differ from KB index')
        rule_topics = {rule['id']: rule['topic'] for rule in rules}
        self.assertEqual(card_topics, rule_topics, 'Card volumes differ from bundled theory topics')

    def remove_v01_from_boundary(self, volumes):
        boundary = volumes['boundary']
        match = re.search(r'^## V01(?![0-9]).*?(?=^## |\Z)', boundary, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(match, 'Expected card V01 in boundary.md')
        volumes['boundary'] = boundary[:match.start()] + boundary[match.end():]
        return match.group()

    def test_knowledge_cards_match_index_and_bundled_rules(self):
        self.assert_knowledge_cards(*self.load_knowledge_card_inputs())

    def test_knowledge_cards_reject_a_missing_card(self):
        volumes, index, rules = self.load_knowledge_card_inputs()
        self.remove_v01_from_boundary(volumes)
        with self.assertRaisesRegex(AssertionError, 'Card IDs differ'):
            self.assert_knowledge_cards(volumes, index, rules)

    def test_knowledge_cards_ignore_example_headings(self):
        volumes, index, rules = self.load_knowledge_card_inputs()
        self.remove_v01_from_boundary(volumes)
        volumes['boundary'] += '\n\n```markdown\n## V01 example only\n```\n\n## V01placeholder\n'
        with self.assertRaisesRegex(AssertionError, 'Card IDs differ'):
            self.assert_knowledge_cards(volumes, index, rules)

    def test_knowledge_cards_ignore_headings_in_long_fences(self):
        volumes, index, rules = self.load_knowledge_card_inputs()
        self.remove_v01_from_boundary(volumes)
        volumes['boundary'] += '\n\n````markdown\n```\n## V01 example only\n```\n````\n'
        with self.assertRaisesRegex(AssertionError, 'Card IDs differ'):
            self.assert_knowledge_cards(volumes, index, rules)

    def test_knowledge_cards_keep_cards_between_fences(self):
        volumes, index, rules = self.load_knowledge_card_inputs()
        card = self.remove_v01_from_boundary(volumes)
        volumes['boundary'] += '\n\n````text\nexample\n````\n\n' + card + '\n\n```text\nexample\n```\n'
        self.assert_knowledge_cards(volumes, index, rules)

    def test_knowledge_cards_reject_a_misplaced_card(self):
        volumes, index, rules = self.load_knowledge_card_inputs()
        card = self.remove_v01_from_boundary(volumes)
        volumes['invite'] += '\n\n' + card
        with self.assertRaisesRegex(AssertionError, 'Card volumes differ from KB index'):
            self.assert_knowledge_cards(volumes, index, rules)

    def assert_knowledge_volumes(self, index, root):
        paths = {f'references/{match}' for match in KB_VOLUMES.findall(index)}
        expected = {f'references/kb/{topic}.md' for topic in TOPICS - {'general'}}
        self.assertLessEqual(expected, paths, 'The KB index must mention all six volumes')
        for path in sorted(paths):
            self.assertIn(path, ALLOWED, f'Unlisted KB volume: {path}')
            self.assertTrue((root / path).is_file(), f'Missing KB volume: {path}')

    def test_knowledge_index_volumes_are_allowlisted_and_present(self):
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        self.assert_knowledge_volumes(index, ROOT)

    def test_knowledge_index_rejects_unlisted_volumes(self):
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        with self.assertRaisesRegex(AssertionError, 'Unlisted KB volume'):
            self.assert_knowledge_volumes(index + '\n- `kb/unknown.md`', ROOT)

    def test_knowledge_index_rejects_a_missing_volume(self):
        index = (ROOT / 'references/kb-index.md').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(AssertionError, 'Missing KB volume'):
                self.assert_knowledge_volumes(index, root)

    def test_skill_topic_list_matches_runtime_topics(self):
        text = (ROOT / 'references/profile-memory.md').read_text(encoding='utf-8')
        match = re.search(r'context的topic只能是([a-z、或]+)；', text)
        self.assertIsNotNone(match, 'profile-memory.md must state the allowed context topics')
        documented = set(re.split('[、或]', match.group(1)))
        self.assertEqual(documented, TOPICS)

    def test_voice_documentation_matches_rendered_limit_and_personas(self):
        card_format = (ROOT / 'references/card-format.md').read_text(encoding='utf-8')
        memory = (ROOT / 'references/profile-memory.md').read_text(encoding='utf-8')
        for document in (card_format, memory):
            limit = re.search(r'VOICE (?:整节)?至多 (\d+) 字', document)
            self.assertIsNotNone(limit, 'Expected the documented VOICE character limit')
            self.assertEqual(int(limit[1]), VOICE_LIMIT)

        rendered = render_voice('小林', {
            'style_learning': True,
            'style_learning_notice': True,
            'notice_shown': True,
            'samples': {'chats': 3, 'messages': 11},
            'ready': True,
            'global_persona': '说话干脆一点',
            'person_persona': '和小林说话温和一点',
            'global': {'length': '合成描述' * VOICE_LIMIT},
            'style_tuning': {},
        })
        self.assertEqual(len(rendered), VOICE_LIMIT)
        self.assertEqual(card_format.split(VOICE_HEADER, 1)[1].splitlines()[1:5], rendered.splitlines()[1:5])

    def test_a38_voice_guidance_and_ack(self):
        import hashlib
        voice = (ROOT / 'references/voice.md').read_text(encoding='utf-8')
        self.assertNotIn('指纹', voice)
        self.assertIn('style-notice-ack', (ROOT / 'references/profile-memory.md').read_text(encoding='utf-8'))
        guide = voice[voice.index('## 没有存储时的判断标准'):]
        self.assertEqual(hashlib.sha256(guide.encode()).hexdigest(),
                         'd411b80b6a1710b04078bd25de9fd5b274456a56bd4b5aac61cfa9270d9a325d')

    def test_skill_cli_subcommands_exist(self):
        text = (ROOT / 'references/profile-memory.md').read_text(encoding='utf-8')
        commands = set(re.findall(COMMAND_INVOCATION, text))
        self.assertTrue(commands, 'profile-memory.md must name at least one CLI invocation')
        self.assertEqual(commands - self.commands, set(), 'profile-memory.md mentions unknown commands')

    def test_command_docs_cli_subcommands_match(self):
        for name in COMMAND_DOCS:
            with self.subTest(document=name):
                self.assert_documented_commands_match((ROOT / name).read_text(encoding='utf-8'))

    def test_safety_comes_before_replying_and_names_real_commands(self):
        skill = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        safety = (ROOT / 'references/safety.md').read_text(encoding='utf-8')
        self.assertLess(skill.index('\n## 安全优先\n'), skill.index('\n## 回复方式\n'))
        section = skill.split('\n## 安全优先\n', 1)[1].split('\n## ', 1)[0]
        self.assertIn('](references/safety.md)', section)
        self.assertIn('不调用任何写入命令', section)
        named = set(re.findall(r'`([a-z]+(?:-[a-z]+)*)`', safety))
        self.assertLessEqual({'profile-update', 'feedback-record', 'suggestion-record', 'style-update'}, named)
        self.assertLessEqual(named, self.commands)
        self.assertIn('`source-delete`，并传 `delete_samples: true`', safety)
        for text in (section, safety):
            self.assertIn('两句都要明确说出', text)
            self.assertIn('完全可以不去见面', text)
            self.assertIn('也不必因此维持或恢复关系', text)
            self.assertNotIn('不单独赴约', text)

    def test_group_chats_get_one_fixed_line_without_exceptions(self):
        line = '「群聊这个没法处理，这里只支持一对一私聊」'
        for name in ('SKILL.md', 'references/input-reading.md', 'docs/design-baseline-v2.3.md'):
            with self.subTest(document=name):
                rules = [row for row in (ROOT / name).read_text(encoding='utf-8').splitlines() if line in row]
                self.assertEqual(len(rules), 1)
                self.assertIn(f'只回复{line}', rules[0])
                self.assertIn('没有例外', rules[0])
        for name in ('SKILL.md', 'references/input-reading.md', 'references/safety.md'):
            with self.subTest(document=name):
                self.assertNotIn('群里有明确的现实危险', (ROOT / name).read_text(encoding='utf-8'))

    @staticmethod
    def reading_size(text):
        """Count Chinese characters plus Latin words and numbers."""
        latin = re.sub(r'[\u4e00-\u9fff]', ' ', text)
        return len(re.findall(r'[\u4e00-\u9fff]', text)) + len(re.findall(r'[A-Za-z0-9_]+', latin))

    def test_daily_reading_stays_small(self):
        # A user without storage who sends a screenshot reads these files plus one or two cards.
        daily = ('SKILL.md', 'references/input-reading.md', 'references/profile-engine.md',
                 'references/voice.md', 'references/kb-index.md')
        rules = sum(self.reading_size((ROOT / name).read_text(encoding='utf-8')) for name in daily)
        cards = [self.reading_size(card)
                 for path in (ROOT / 'references/kb').glob('*.md')
                 for card in re.split(r'(?m)^(?=## V)', path.read_text(encoding='utf-8'))[1:]]
        self.assertLessEqual(rules + 2 * sum(cards) // len(cards), 15000)

    def test_skill_routes_to_every_situational_file(self):
        skill = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        table = skill.split('\n## 什么情况读哪个文件\n', 1)[1].split('\n## ', 1)[0]
        for name in ('kb-index', 'voice', 'input-reading', 'profile-engine', 'card-format', 'safety',
                     'profile-memory', 'chat-import', 'extensions', 'theory-core'):
            with self.subTest(file=name):
                self.assertIn(f'](references/{name}.md)', table)
        self.assertIn('只读命中的那几张', skill)

    def test_shortcuts_stay_in_the_same_round(self):
        skill = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        for shortcut in ('换个思路', '急', '为什么'):
            self.assertIn(f'\n| {shortcut}（', skill)
        for rule in ('仍算同一轮', '不重复更新画像', '不学进用户的说话风格', '聊天截图里出现这几个字不算'):
            self.assertIn(rule, skill)

    def test_quick_reply_postpones_what_is_due_and_writes_new_chats_once(self):
        texts = {name: (ROOT / name).read_text(encoding='utf-8') for name in
                 ('SKILL.md', 'references/card-format.md', 'references/profile-engine.md', 'references/profile-memory.md')}
        for name, rule in (('SKILL.md', '到期的完整卡和首次提示留到下一轮'),
                           ('SKILL.md', '画像照常更新一次，“急”只省掉展示'),
                           ('references/card-format.md', '说“急”就先不附卡，计数不归零'),
                           ('references/profile-engine.md', '交出后计数才归零'),
                           ('references/profile-memory.md', '用户对已写入的聊天说“换个思路”或“急”时'),
                           ('references/profile-memory.md', '也不调用 `style-notice-ack`')):
            with self.subTest(document=name, rule=rule):
                self.assertIn(rule, texts[name])

    def test_style_switches_alone_route_to_the_voice_rules(self):
        skill = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        table = skill.split('\n## 什么情况读哪个文件\n', 1)[1].split('\n## ', 1)[0]
        rows = [row for row in table.splitlines() if '首次提示的开关' in row and '重置说话风格' in row]
        self.assertEqual(len(rows), 1)
        self.assertIn('](references/voice.md#5-每轮积累用户的说话风格)', rows[0])
        voice = (ROOT / 'references/voice.md').read_text(encoding='utf-8')
        section = voice.split('\n## 5. 每轮积累用户的说话风格\n', 1)[1].split('\n## ', 1)[0]
        for phrase in ('关闭风格学习', '不再提示', '重置我的说话风格'):
            self.assertIn(phrase, section)

    def test_description_fits_the_store_limit_and_triggers_on_a_bare_request(self):
        skill = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        description = re.search(r'^description: (.+)$', skill, re.MULTILINE)[1]
        self.assertTrue(description.startswith('Use when'))
        self.assertLessEqual(len(description), 550)
        for phrase in ('帮我回', '怎么回', '没说明关系也用', '不用于邮件'):
            self.assertIn(phrase, description)
        # Hosts may shorten descriptions, so the trigger word has to come first.
        self.assertIn('出招', description[:60])
        for phrase in ('as a command', 'martial arts', 'customer support', 'copywriting', 'what does this mean',
                       '当口令', '武术', '客服', '文案', '复盘', '同学'):
            self.assertIn(phrase, description)
        self.assertIn('\n| 出招（口令） |', skill)

    def test_readmes_link_to_the_command_docs(self):
        # The CLI help sends users to README.md for the remaining command fields.
        for name, document in (('README.md', COMMAND_DOCS[1]), ('README.zh-CN.md', COMMAND_DOCS[0]),
                               ('README.zh-TW.md', COMMAND_DOCS[0])):
            with self.subTest(readme=name):
                self.assertIn(f']({document})', (ROOT / name).read_text(encoding='utf-8'))

    def assert_documented_commands_match(self, text):
        table = COMMAND_TABLE.search(text)
        self.assertIsNotNone(table, 'The document must have a command table')
        table_commands = {
            part.strip().strip('`')
            for row in table.group(1).splitlines()
            for part in row.split('|')[1].split('/')
        }
        self.assertEqual(table_commands - self.commands, set(), 'Unknown commands in the table')
        examples = set(re.findall(r'^[ \t]*(?:\$[ \t]+)?`?' + COMMAND_INVOCATION, text, re.MULTILINE))
        self.assertEqual(examples - self.commands, set(), 'Unknown commands in the examples')
        self.assertEqual(self.commands - (table_commands | examples), set(), 'Undocumented CLI commands')

    def test_command_docs_reject_misspelled_command_examples(self):
        text = (ROOT / COMMAND_DOCS[1]).read_text(encoding='utf-8')
        for command in ('person-ad', 'init!'):
            with self.subTest(command=command):
                invalid = text + f'\npy -B scripts/social_reply.py --data PRIVATE_DIR {command}\n'
                with self.assertRaisesRegex(AssertionError, 'Unknown commands in the examples'):
                    self.assert_documented_commands_match(invalid)

    def test_command_docs_accept_windows_launcher_for_init(self):
        text = (ROOT / COMMAND_DOCS[1]).read_text(encoding='utf-8')
        windows = text.replace('python3 -B scripts/social_reply.py --data PRIVATE_DIR init',
                               'py -B scripts/social_reply.py --data PRIVATE_DIR init')
        self.assertNotEqual(text, windows)
        self.assert_documented_commands_match(windows)


if __name__ == '__main__':
    unittest.main()
