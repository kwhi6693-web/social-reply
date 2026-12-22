"""Build the reproducible release packages from one Git commit (standard library plus the git command)."""
import argparse
import io
import json
import re
import subprocess
import sys
import tarfile
import zipfile
from datetime import date
from hashlib import sha256
from pathlib import Path, PurePosixPath

NAME = 'social-reply'
RELEASE_HEADING = re.compile(r'^## (\d+\.\d+\.\d+) — (\d{4}-\d{2}-\d{2})$')
LICENSE_LINK = re.compile(r'(\]\((?:\.\./)*)LICENSE(?=[)#])')


class BuildError(ValueError):
    """The commit cannot produce a trustworthy package."""


def git(repository, *arguments):
    result = subprocess.run(['git', '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', *arguments],
                            cwd=repository, capture_output=True)
    if result.returncode:
        raise BuildError(result.stderr.decode('utf-8', 'replace').strip() or 'git failed')
    return result.stdout


def committed_files(repository, commit):
    """Read regular files as committed, leaving out paths marked export-ignore."""
    files = {}
    with tarfile.open(fileobj=io.BytesIO(git(repository, 'archive', '--format=tar', commit))) as archive:
        for member in archive:
            if member.isdir():
                continue
            if not member.isfile():
                raise BuildError(f'unsupported entry: {member.name}')
            files[member.name] = archive.extractfile(member).read()
    return files


def release_info(files):
    """The changelog's first entry supplies the date, and must name the packaged version."""
    match = re.search(r"^__version__ = '([^']+)'$", files['scripts/sr/__init__.py'].decode('utf-8'), re.MULTILINE)
    heading = next((line for line in files['CHANGELOG.md'].decode('utf-8').splitlines() if line.startswith('## ')), '')
    entry = RELEASE_HEADING.match(heading)
    if not match or not entry or match[1] != entry[1]:
        raise BuildError('the first changelog entry must be "## <package version> — YYYY-MM-DD"')
    try:
        return match[1], date.fromisoformat(entry[2])
    except ValueError as error:
        raise BuildError('the first changelog entry needs a real date') from error


def gemini_files(files):
    """Drop host-specific files and rename the license. Only links to it change."""
    output = {}
    for path, data in files.items():
        parts = PurePosixPath(path).parts
        if parts[0] == 'agents' or path.endswith('.svg') or any(part.startswith('.git') for part in parts):
            continue
        if path.endswith('.md'):
            data = LICENSE_LINK.sub(r'\1LICENSE.txt', data.decode('utf-8')).encode('utf-8')
        output['LICENSE.txt' if path == 'LICENSE' else path] = data
    return output


def zip_bytes(files, released, root=''):
    """Store entries in a fixed order with fixed metadata, so equal input gives equal bytes."""
    stamp = (released.year, released.month, released.day, 0, 0, 0)
    entries = {root + path: data for path, data in files.items()}
    folders = set()
    if root:
        folders = {f'{parent}/' for path in entries for parent in PurePosixPath(path).parents if str(parent) != '.'}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_STORED) as archive:
        for path in [*sorted(folders), *sorted(entries)]:
            info = zipfile.ZipInfo(path, stamp)
            info.create_system = 3
            info.external_attr = (0o40755 << 16 | 0x10) if path in folders else 0o100644 << 16
            archive.writestr(info, entries.get(path, b''))
    return buffer.getvalue()


def build(repository, commit='HEAD'):
    """Return the release files by name."""
    commit = git(repository, 'rev-parse', '--verify', '--end-of-options', f'{commit}^{{commit}}').decode().strip()
    files = committed_files(repository, commit)
    version, released = release_info(files)
    outputs, packages = {}, []
    for suffix, root, content in (('', f'{NAME}/', files), ('-gemini', '', gemini_files(files))):
        filename = f'{NAME}-v{version}{suffix}.zip'
        data = zip_bytes(content, released, root)
        outputs[filename] = data
        packages.append({
            'file': filename, 'root': root, 'file_count': len(content),
            'zip_bytes': len(data), 'zip_sha256': sha256(data).hexdigest(),
            'files': [{'path': path, 'bytes': len(content[path]), 'sha256': sha256(content[path]).hexdigest()}
                      for path in sorted(content)],
        })
    outputs['SHA256SUMS.txt'] = ''.join(f"{item['zip_sha256']}  {item['file']}\n" for item in packages).encode()
    manifest = {'name': NAME, 'version': version, 'date': released.isoformat(), 'commit': commit, 'packages': packages}
    outputs['manifest.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', default='HEAD', help='commit or tag to package; uncommitted changes are ignored')
    parser.add_argument('--output', type=Path, required=True, help='empty or new directory outside the repository')
    args = parser.parse_args()
    repository = Path(__file__).resolve().parents[1]
    try:
        output = args.output.resolve()
        if output == repository or repository in output.parents:
            raise BuildError('choose an output directory outside the repository')
        if output.exists() and (not output.is_dir() or any(output.iterdir())):
            raise BuildError('the output directory must be empty')
        outputs = build(repository, args.commit)
        output.mkdir(parents=True, exist_ok=True)
        for name, data in outputs.items():
            (output / name).write_bytes(data)
    except (BuildError, KeyError, OSError) as error:
        print(json.dumps({'status': 'failed', 'message': str(error)}, ensure_ascii=False))
        return 1
    sys.stdout.write(outputs['SHA256SUMS.txt'].decode())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
