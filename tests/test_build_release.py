"""Release packages are built from the committed tree, so commit changes before running these."""
import hashlib
import io
import json
import posixpath
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import unquote

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import build_release  # noqa: E402

LEFT_OUT = {'scripts/eval_pack.py', 'scripts/benchmark.py', 'scripts/validate_skill.py', 'scripts/build_release.py',
            'scripts/update_cards.py'}


@unittest.skipUnless((ROOT / '.git').exists(), 'requires a Git checkout')
class BuildReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outputs = build_release.build(ROOT)
        cls.manifest = json.loads(cls.outputs['manifest.json'])
        base = f"social-reply-v{cls.manifest['version']}"
        cls.general_name, cls.gemini_name = base + '.zip', base + '-gemini.zip'
        cls.general = cls.contents(cls.general_name)
        cls.gemini = cls.contents(cls.gemini_name)
        listed = subprocess.run(['git', '-c', 'core.quotepath=false', 'ls-tree', '-r', '--name-only', 'HEAD'],
                                cwd=ROOT, capture_output=True, check=True, encoding='utf-8').stdout.splitlines()
        cls.shipped = {path for path in listed if path not in LEFT_OUT and not path.startswith('tests/')}

    @classmethod
    def contents(cls, name):
        with zipfile.ZipFile(io.BytesIO(cls.outputs[name])) as bundle:
            return {item.filename: bundle.read(item) for item in bundle.infolist() if not item.is_dir()}

    def test_general_package_file_list(self):
        self.assertEqual(set(self.general), {'social-reply/' + path for path in self.shipped})
        self.assertIn('social-reply/SKILL.md', self.general)
        self.assertIn('social-reply/references/safety.md', self.general)

    def test_gemini_package_file_list_and_contents(self):
        expected = {path for path in self.shipped
                    if not path.startswith(('.git', 'agents/')) and not path.endswith('.svg')}
        self.assertEqual(set(self.gemini), expected - {'LICENSE'} | {'LICENSE.txt'})
        self.assertIn('SKILL.md', self.gemini)
        changed = set()
        for path, data in self.gemini.items():
            original = self.general['social-reply/' + ('LICENSE' if path == 'LICENSE.txt' else path)]
            if data != original:
                changed.add(path)
                self.assertEqual(data.replace(b'(LICENSE.txt)', b'(LICENSE)'), original)
        self.assertEqual(changed, {'README.md', 'README.zh-CN.md', 'README.zh-TW.md'})

    def test_relative_links_open_in_both_packages(self):
        for name, files in ((self.general_name, self.general), (self.gemini_name, self.gemini)):
            checked = 0
            for path, data in files.items():
                if not path.endswith('.md'):
                    continue
                for link in re.findall(r'\]\(([^)]+)\)', data.decode('utf-8')):
                    target = unquote(link).split('#', 1)[0]
                    if not target or target.startswith(('https://', 'http://')):
                        continue
                    checked += 1
                    with self.subTest(package=name, path=path, link=link):
                        self.assertIn(posixpath.normpath(posixpath.join(posixpath.dirname(path), target)), files)
            self.assertGreater(checked, 50)

    def test_rebuilding_is_byte_identical_and_uses_the_changelog_date(self):
        self.assertEqual(build_release.build(ROOT), self.outputs)
        heading = re.search(r'^## (\S+) — (\d{4})-(\d{2})-(\d{2})$',
                            self.general['social-reply/CHANGELOG.md'].decode('utf-8'), re.MULTILINE)
        self.assertEqual(self.manifest['version'], heading[1])
        for name in (self.general_name, self.gemini_name):
            with zipfile.ZipFile(io.BytesIO(self.outputs[name])) as bundle:
                self.assertEqual({item.date_time for item in bundle.infolist()},
                                 {(*map(int, heading.groups()[1:]), 0, 0, 0)})
                self.assertEqual({item.create_system for item in bundle.infolist()}, {3})

    def test_checksums_and_manifest_cover_both_packages(self):
        self.assertEqual(set(self.outputs), {self.general_name, self.gemini_name, 'SHA256SUMS.txt', 'manifest.json'})
        sums = {name: hashlib.sha256(self.outputs[name]).hexdigest() for name in (self.general_name, self.gemini_name)}
        self.assertEqual(self.outputs['SHA256SUMS.txt'].decode(),
                         ''.join(f'{digest}  {name}\n' for name, digest in sums.items()))
        self.assertEqual([item['file'] for item in self.manifest['packages']], list(sums))
        for item, files in zip(self.manifest['packages'], (self.general, self.gemini)):
            self.assertEqual((item['zip_sha256'], item['zip_bytes'], item['file_count']),
                             (sums[item['file']], len(self.outputs[item['file']]), len(files)))
            self.assertEqual({item['root'] + row['path']: (row['bytes'], row['sha256']) for row in item['files']},
                             {path: (len(data), hashlib.sha256(data).hexdigest()) for path, data in files.items()})

    def test_no_machine_information_is_stored(self):
        for name, data in self.outputs.items():
            with self.subTest(name=name):
                self.assertNotIn(str(ROOT).encode(), data)
                self.assertNotIn(str(Path.home()).encode() + b'/', data)

    def test_unpacked_packages_run_init_and_health(self):
        for name, folder in ((self.general_name, 'social-reply'), (self.gemini_name, '.')):
            with self.subTest(package=name), tempfile.TemporaryDirectory() as directory:
                base = Path(directory).resolve()
                with zipfile.ZipFile(io.BytesIO(self.outputs[name])) as bundle:
                    bundle.extractall(base / 'unpacked')
                for command in ('init', 'health'):
                    result = subprocess.run(
                        [sys.executable, '-B', 'scripts/social_reply.py', '--data', str(base / 'private'), command],
                        input='{}', cwd=base / 'unpacked' / folder, capture_output=True, encoding='utf-8')
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)['result']['integrity'], 'ok')

    def test_command_writes_outside_the_repository_only(self):
        command = [sys.executable, '-B', str(ROOT / 'scripts/build_release.py'), '--output']
        refused = subprocess.run([*command, str(ROOT / 'dist')], capture_output=True, encoding='utf-8')
        self.assertEqual(refused.returncode, 1)
        self.assertFalse((ROOT / 'dist').exists())
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'release'
            done = subprocess.run([*command, str(output)], capture_output=True, encoding='utf-8')
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual({path.name: path.read_bytes() for path in output.iterdir()}, self.outputs)
            again = subprocess.run([*command, str(output)], capture_output=True, encoding='utf-8')
            self.assertEqual(again.returncode, 1)


if __name__ == '__main__':
    unittest.main()
