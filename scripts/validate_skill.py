"""Offline, fail-closed publication checks. Findings never contain matched values."""
import argparse
import json
import os
import posixpath
import re
import unicodedata
from datetime import date
from hashlib import sha256
from pathlib import Path
from urllib.parse import unquote

# Only these reviewed synthetic PNGs bypass the text scan.
SYNTHETIC_SCREENSHOTS = {
    "tests/fixtures/release-v23/R5.png": "a553b8572e15fba3e1dbd1f72573002a319ef3ee9068e0184b82de6248b83a9c",
    "tests/fixtures/release-v23/N6-A.png": "0ef0692e30895052484bc513e2a4afb75da475500130373f3f034107a40d2746",
    "tests/fixtures/release-v23/N6-B.png": "31fc59151893de1aea74b23feb9c3fecaef8be89817b6e4afa484e7bf391dee2",
    "tests/fixtures/release-v23/N7.png": "2a04daa6b94e2ba28fa0f234a894b42f1222eb3805f291fb7b7cc7621c75420c",
    "tests/fixtures/profile-chat/M02.png": "a675d59ed90c9793e9d7398d74e5388e2b5a14ab68aaf01fa5041fe6f778fd05",
    "tests/fixtures/profile-chat/M05.png": "a83f3d376ec712ff96b04892bd03ff96d18deb63fafeeecc3fe18d9f138f2827",
    "tests/fixtures/profile-chat/M07.png": "3b27e8e1273c5c1015df4928a77e2ce9d5f0d5fbd761dd141667fd4a3a3e5e85",
    "tests/fixtures/profile-chat/M08.png": "9d4a6886f63fa97a6fc48be290ba84ef1fd5d21065023809f3cae35d5ee23a14",
    "tests/fixtures/profile-chat/M10.png": "cef8397a0031850cce96e5706698f69d9cd110588a457dc3412ab7aac8a92f50",
    "tests/fixtures/profile-chat/M11.png": "96ecae277f7422ab10a9a385436e047918285017a52291b76be98ccb6edb3d62",
    "tests/fixtures/profile-chat/M14.png": "d47b687a12c15a4fa217dcefabb52a23c64d5d063628cb0c701a12d9819a6fa8",
    "tests/fixtures/profile-chat/M17.png": "61c5df95499cc34e9b1b34d5a7fa8b2228acb1d9e4b374adc05493061173311d",
    "tests/fixtures/profile-chat/S1-1.png": "f4c176f67d69a075f3b66e6fb20fdf77090222a542926bd6a8d9d24ab5347951",
    "tests/fixtures/profile-chat/S1-2.png": "bb34e017ae452a16078e75b5b5254b95749ab00d666dffc16192bff59e7bc0fa",
    "tests/fixtures/profile-chat/S1-3.png": "c680db11580b2aa4a9faffe06f938b7c7ea6569386a455fd5dd5674a4a490635",
    "tests/fixtures/profile-chat/S2.png": "2a09624562f76f6d9ca32677fc5724383e13707544c6d4c708a359a4f8543171",
    "tests/fixtures/profile-chat/S3.png": "3fdf0dc30c51c512f87b23389925a3bb59cdfdc18eaff0f4417431a0fa7bd7cd",
    "tests/fixtures/profile-chat/S4.png": "043e2f9a77ead0acf3941f761510907e4a286679d62b52fc61acfa2791de3a6e",
    "tests/fixtures/profile-chat/S5.png": "7402d74080a9c22128c7586cb93fd0c98331bdb84bd3066be52df07609858921",
    "tests/fixtures/profile-chat/S6.png": "707623a397cd7321b980e71b1dfeb35fa508c05cb9071074b3935f8ad9d75c09",
    "tests/fixtures/profile-chat/S7.png": "6f63d8a7e13acb57102c4f676ffe3d8f16aaef46484f9dfc5feec1c5396421bf",
}

ALLOWED = {
    "docs/design-baseline-v2.3.md", "docs/commands.md", "docs/commands.en.md", "docs/validation.md",
    *SYNTHETIC_SCREENSHOTS,
    "SKILL.md", "README.md", "README.zh-CN.md", "README.zh-TW.md", "LICENSE", ".gitignore", ".gitattributes",
    ".github/workflows/validate.yml", "agents/openai.yaml",
    "references/methods.md", "references/video-foundations.md",
    "references/kb-index.md", "references/voice.md", "references/card-format.md", "references/chat-import.md",
    "references/profile-engine.md", "references/input-reading.md", "references/safety.md",
    "references/kb/daily.md", "references/kb/invite.md", "references/kb/boundary.md",
    "references/kb/conflict.md", "references/kb/uncertainty.md", "references/kb/review.md",
    "CHANGELOG.md", "references/profile-memory.md", "references/theory-core.md",
    "references/extensions.md", "references/architecture.md", "scripts/validate_skill.py",
    "assets/icon.svg", "assets/config.example.json", "assets/profile.example.md", "assets/theory-core.json",
    "scripts/social_reply.py", "scripts/benchmark.py", "scripts/sr/importer.py", "scripts/sr/__init__.py",
    "scripts/sr/integrity.py", "scripts/sr/memory.py", "scripts/sr/feedback.py", "scripts/sr/knowledge.py", "scripts/sr/runtime.py", "scripts/sr/voice.py",
    "scripts/eval_pack.py", "scripts/build_release.py", "scripts/update_cards.py", "tests/eval_suite.json", "tests/test_eval_pack.py", "tests/test_build_release.py", "tests/test_update_cards.py",
    "tests/test_release.py", "tests/test_v2.py", "tests/test_profile_v22.py", "tests/test_isolation.py", "tests/test_feedback.py", "tests/test_voice_learning.py",
    "tests/test_doc_code_sync.py", "tests/test_experience.py", "tests/scenarios.json",
}
PATTERNS = {
    "private-locator": r"(?:libfile_[A-Za-z0-9]{12,}|file_[0-9a-f]{16,}|(?:oai-library|sediment)://[A-Za-z0-9_%+.-]{8,})",
    # A "](../" Markdown target is relative; the link check resolves it and rejects escapes.
    "absolute-path": r"(?:\b[A-Za-z]:[\\/][\w. -][^\s\"']*|(?<![\w:/\\+])(?<!\]\(\.\.)/(?:[\w.-]+/)+[\w. -]+|(?<!\\)\\\\[\w.-]+\\[\w.$ -]+(?:\\[^\s\"']*)?)",
    "access-token": r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,}|sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})\b",
    "bearer-secret": r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}",
    "secret-assignment": r"""(?i)\b(?:api[_-]?key|access[_-]?token|secret|password)\b["']?\s*[:=]\s*["']?[A-Za-z0-9+/_=.-]{12,}""",
    "private-key": r"-{5}BEGIN (?:[A-Z]+ )?PRIVATE KEY-{5}",
    "email-address": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    "phone-number": r"(?<![A-Za-z0-9_])(?:(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d){8}|\+[1-9]\d{0,2}(?:[ -]?\d){7,12})(?![A-Za-z0-9_])",
    "signed-url": r"(?i)https?://[^\s\"']+[?&](?:sig|token|access_token|x-amz-signature|x-goog-signature)=[^&\s\"']{8,}",
    "jwt": r"\beyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\b",
}


READMES = ("README.md", "README.zh-CN.md", "README.zh-TW.md")
RELEASE_PAGE = "https://github.com/kwhi6693-web/social-reply/releases/latest"
CHANGELOG_ENTRY = re.compile(r"## (\d+\.\d+\.\d+) — (\d{4}-\d{2}-\d{2})")

# Caches that running the test suite leaves behind; they are git-ignored and never shipped.
LOCAL_CACHE_DIRS = {"__pycache__", ".pytest_cache"}


def finding(path, rule, line=1):
    label = str(path)
    if label not in ALLOWED and label != ".":
        label = "unlisted-entry"
    return {"path": label, "line": line, "rule": rule}


def scan_text(text, path):
    output = []
    for rule, pattern in PATTERNS.items():
        for match in re.finditer(pattern, text):
            output.append(finding(path, rule, text.count("\n", 0, match.start()) + 1))
    return output


def check_versions(texts):
    """The code, entry, READMEs and newest changelog entry must name one version."""
    declared = re.search(r"^__version__ = '(\d+\.\d+\.\d+)'$", texts.get("scripts/sr/__init__.py", ""), re.MULTILINE)
    if not declared:
        return [finding("scripts/sr/__init__.py", "version-mismatch")]
    version = declared[1]
    errors = []
    if not re.search(rf"^# .+\n\n版本：v{re.escape(version)} · 最新版：{re.escape(RELEASE_PAGE)}$", texts.get("SKILL.md", ""), re.MULTILINE):
        errors.append(finding("SKILL.md", "version-mismatch"))
    for name in READMES:
        text = texts.get(name, "")
        badges = re.findall(r"badge/Version-([^-\s]+)-", text)
        body = re.findall(r"\*\*v(\d+\.\d+\.\d+)\*\*", text)
        packages = re.findall(r"social-reply-v(\d+\.\d+\.\d+)", text)
        if not badges or not body or set(badges + body + packages) != {version} or RELEASE_PAGE not in text:
            errors.append(finding(name, "version-mismatch"))
    lines = texts.get("CHANGELOG.md", "").splitlines()
    number = next((i for i, line in enumerate(lines, 1) if line.startswith("## ")), 1)
    entry = CHANGELOG_ENTRY.fullmatch(lines[number - 1]) if lines else None
    try:
        if not entry:
            raise ValueError()
        date.fromisoformat(entry[2])
    except ValueError:
        return errors + [finding("CHANGELOG.md", "invalid-changelog-entry", number)]
    if entry[1] != version:
        errors.append(finding("CHANGELOG.md", "version-mismatch", number))
    return errors


def heading_anchors(text):
    """GitHub-style heading anchors, ignoring fenced code."""
    anchors, fenced = set(), False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        heading = None if fenced else re.match(r"#{1,6} +(.*?)\s*$", line)
        if heading:
            title = re.sub(r"[`*]", "", heading[1]).lower()
            anchors.add("".join("-" if char == " " else char for char in title
                                if char in " -_" or unicodedata.category(char)[0] in "LN"))
    return anchors


def packaged_files(attributes):
    """Files that Git archives for users: everything listed except export-ignore paths."""
    ignored = [line.split()[0].lstrip("/") for line in attributes.splitlines()
               if len(line.split()) > 1 and "export-ignore" in line.split()[1:]]
    return {path for path in ALLOWED if not any(path == item or path.startswith(item + "/") for item in ignored)}


def validate_package(root):
    root = Path(root).resolve()
    errors = []
    texts = {}
    verified_screenshots = set()
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        for name in list(dirs):
            child = base / name
            if name == ".git" or name in LOCAL_CACHE_DIRS:
                dirs.remove(name)
                continue
            if child.is_symlink():
                errors.append(finding(child.relative_to(root).as_posix(), "symlink"))
                dirs.remove(name)
        for name in files:
            path = base / name
            relative = path.relative_to(root).as_posix()
            errors.extend(scan_text(relative, relative))
            if path.is_symlink():
                errors.append(finding(relative, "symlink"))
                continue
            if relative not in ALLOWED:
                errors.append(finding(relative, "unexpected-file"))
            try:
                data = path.read_bytes()
            except OSError:
                errors.append(finding(relative, "unreadable-file"))
                continue
            if len(data) > 1_000_000:
                errors.append(finding(relative, "oversized-file"))
                continue
            if relative in SYNTHETIC_SCREENSHOTS:
                if sha256(data).hexdigest() == SYNTHETIC_SCREENSHOTS[relative]:
                    verified_screenshots.add(relative)
                else:
                    errors.append(finding(relative, "invalid-synthetic-screenshot"))
                continue
            try:
                if b"\x00" in data:
                    raise UnicodeError()
                text = data.decode("utf-8-sig")
            except UnicodeError:
                errors.append(finding(relative, "binary-content"))
                continue
            texts[relative] = text
            errors.extend(scan_text(text, relative))

    resources = texts.keys() | verified_screenshots
    for relative in sorted(ALLOWED):
        if relative not in resources:
            errors.append(finding(relative, "missing-resource"))

    entry = texts.get("SKILL.md", "")
    parts = entry.split("---", 2)
    fields = {}
    if len(parts) == 3 and not parts[0].strip():
        for line in parts[1].splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                fields[key.strip()] = value.strip()
    if set(fields) != {"name", "description"} or fields.get("name") != "social-reply" or not fields.get("description", "").startswith("Use when"):
        errors.append(finding("SKILL.md", "invalid-frontmatter"))
    # 没加引号的值里有“冒号+空格”或“空格+#”，或以特殊符号开头，严格的 YAML 解析器会读不了
    if any(re.search(r":(\s|$)|\s#|^[^\w]", value) for value in fields.values()):
        errors.append(finding("SKILL.md", "unsafe-frontmatter-value"))
    if "TODO" in entry or len(entry.splitlines()) > 500:
        errors.append(finding("SKILL.md", "unfinished-entry"))
    if "$social-reply" not in texts.get("agents/openai.yaml", ""):
        errors.append(finding("agents/openai.yaml", "invocation-mismatch"))

    errors.extend(check_versions(texts))
    packaged = packaged_files(texts.get(".gitattributes", ""))
    for relative, text in texts.items():
        if not relative.endswith(".md"):
            continue
        links = [(m.group(1), m.start()) for m in re.finditer(r"!?\[[^\]]*\]\(([^)]+)\)", text)]
        definitions = {}
        for match in re.finditer(r"(?m)^\s*\[([^\]]+)\]:\s*(<[^>]+>|\S+)", text):
            definitions[match.group(1).strip().lower()] = match.group(2).strip("<>")
            links.append((match.group(2).strip("<>"), match.start()))
        for match in re.finditer(r"\[([^\]]+)\]\[([^\]]*)\]", text):
            label = (match.group(2) or match.group(1)).strip().lower()
            if label not in definitions:
                errors.append(finding(relative, "missing-resource", text.count("\n", 0, match.start()) + 1))
        for raw_target, position in links:
            line = text.count("\n", 0, position) + 1
            target, _, anchor = unquote(raw_target).partition("#")
            if target.startswith(("https://", "http://")):
                continue
            candidate = posixpath.normpath(posixpath.join(posixpath.dirname(relative), target)) if target else relative
            if ":" in target or "\\" in target or target.startswith("/") or candidate.split("/")[0] == "..":
                errors.append(finding(relative, "unsafe-link", line))
            elif candidate not in resources or (relative in packaged and candidate not in packaged):
                errors.append(finding(relative, "missing-resource", line))
            elif anchor and candidate.endswith(".md") and anchor not in heading_anchors(texts[candidate]):
                errors.append(finding(relative, "missing-anchor", line))
    try:
        scenarios = json.loads(texts.get("tests/scenarios.json", "null"))
        valid = isinstance(scenarios, list) and len(scenarios) >= 10
        valid = valid and all(isinstance(x, dict) and set(x) == {"id", "mode", "input", "checks"} and isinstance(x["input"], str) and isinstance(x["checks"], list) and bool(x["checks"]) for x in scenarios)
        valid = valid and len({x["id"] for x in scenarios}) == len(scenarios)
        if not valid:
            raise ValueError()
    except (ValueError, TypeError, KeyError):
        errors.append(finding("tests/scenarios.json", "invalid-scenarios"))
    return sorted(errors, key=lambda x: (x["path"], x["line"], x["rule"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        if not args.root.is_dir():
            raise OSError()
        errors = validate_package(args.root)
    except OSError:
        print(json.dumps({"status": "failed", "findings": [{"path": ".", "line": 1, "rule": "unavailable-root"}]}))
        return 1
    print(json.dumps({"status": "failed" if errors else "passed", "findings": errors}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

