"""SKILL.md tells the host which values the CLI accepts; keep that text equal to the code."""
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from sr.knowledge import TOPICS  # noqa: E402


class DocCodeSyncTests(unittest.TestCase):
    def test_skill_topic_list_matches_runtime_topics(self):
        text = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        match = re.search(r'context的topic只能是([a-z、或]+)；', text)
        self.assertIsNotNone(match, 'SKILL.md must state the allowed context topics')
        documented = set(re.split('[、或]', match.group(1)))
        self.assertEqual(documented, TOPICS)

    def test_skill_cli_subcommands_exist(self):
        text = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        cli = (ROOT / 'scripts' / 'social_reply.py').read_text(encoding='utf-8')
        for command in set(re.findall(r'python scripts/social_reply\.py ([a-z][a-z-]+)', text)):
            self.assertRegex(cli, rf"['\"]{re.escape(command)}['\"]", f'SKILL.md mentions unknown command {command}')


if __name__ == '__main__':
    unittest.main()
