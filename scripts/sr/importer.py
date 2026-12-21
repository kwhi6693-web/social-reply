"""Preview and import explicitly selected local private conversations."""
import csv
from datetime import datetime, timedelta, timezone
import io
from itertools import groupby
import json
import os
import re
import sqlite3
import uuid

from .feedback import Match
from .integrity import Error, canonical, person_id, private_path, sha, text
from .memory import Memory
from .voice import classify_messages, normalized_words, user_runs


MAX_FILE = 256 * 1024**2
MAX_DIRECTORY = 4 * 1024**3
MAX_TEXT = 32 * 1024**2
# https://github.com/ChatLab/ChatLab/blob/main/docs/cn/standard/chatlab-format.md
CHATLAB_VERSION = '0.0.2'


def _timestamp(value):
    if value in (None, ''):
        return None
    try:
        if type(value) in (int, float):
            return datetime.fromtimestamp(value, timezone.utc)
        return datetime.fromisoformat(value)
    except (ValueError, TypeError, OverflowError, OSError):
        raise Error('invalid import timestamp') from None


def _sessions(raw, format, warnings):
    if format == 'json':
        data = json.loads(raw)
        sessions = data if isinstance(data, list) else [data]
    elif format == 'jsonl':
        sessions = []
        for line in raw.splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            row = json.loads(line)
            kind = row.pop('_type', None)
            if kind == 'header':
                sessions.append(dict(row, messages=[], members=[]))
            elif sessions and kind in {'member', 'message'}:
                sessions[-1][kind + 's'].append(row)
            elif not sessions:
                raise Error('ChatLab JSONL requires a header')
            else:
                warnings.add('unknown ChatLab row type skipped')
    else:
        rows = []
        if format == 'csv':
            entries = list(csv.reader(io.StringIO(raw), strict=True))
            if entries and entries[0] in (['时间', '说话人', '内容'], ['time', 'speaker', 'content']):
                entries.pop(0)
            if any(len(entry) != 3 for entry in entries):
                raise Error('CSV requires three columns: time, speaker, content')
            for i, (stamp, sender, words) in enumerate(entries, 1):
                if re.fullmatch(r'\d{4}/\d{2}/\d{2} \d{2}:\d{2}(?::\d{2})?', stamp):
                    stamp = stamp.replace('/', '-', 2)
                rows.append((i, text(sender, 120), _timestamp(stamp), words))
        elif format in {'text', 'txt', 'md', 'screenshot'}:
            blocks = []
            for line in raw.splitlines():
                match = re.fullmatch(r'\s*([^：:]+)[：:]\s*(.+)', line)
                if match:
                    blocks.append((text(match[1], 120), [match[2]]))
                elif blocks:
                    blocks[-1][1].append(line)
                else:
                    raise Error('label the first transcript line with its speaker')
            rows = [(i, speaker, None, '\n'.join(lines))
                    for i, (speaker, lines) in enumerate(blocks, 1)]
        else:
            raise Error('unsupported format; save xlsx as three-column CSV')
        if len({row[1] for row in rows}) > 2:
            warnings.add('group conversations skipped')
            return []
        return [(1, '私聊', None, rows)]

    private = []
    for i, session in enumerate(sessions, 1):
        version = session['chatlab']['version']
        if version == '0.0.1' and format == 'jsonl':
            raise Error('请用新版 ChatLab 重新导出为 0.0.2 JSONL')
        if version != CHATLAB_VERSION and not (format == 'json' and version == '0.0.1'):
            raise Error('unsupported ChatLab format version; 用新版 ChatLab 重新导出')
        meta = session['meta']
        if meta['type'] != 'private':
            warnings.add('group or unknown conversation type skipped')
            continue
        if set(session) - {'chatlab', 'meta', 'members', 'messages'}:
            warnings.add('unknown ChatLab fields skipped')
        rows = []
        for number, message in enumerate(session['messages'], 1):
            if set(message) - {'sender','accountName','groupNickname','timestamp','type','content',
                               'platformMessageId','replyToMessageId'}:
                warnings.add('unknown ChatLab fields skipped')
            if message['type'] in (80, 81, 99):
                continue
            value = message.get('content') if message['type'] == 0 else None
            rows.append((number, text(message['sender'], 120), _timestamp(message['timestamp']),
                         value if isinstance(value, str) else None))
        private.append((i, text(meta['name'], 120), meta.get('ownerId'), rows))
    return private


def _offset(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r'[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]', value):
        raise Error('utc_offset 应为 +08:00 这样的时区偏移')
    minutes = int(value[1:3]) * 60 + int(value[4:])
    return timezone(timedelta(minutes=minutes if value[0] == '+' else -minutes))


def _local_stamp(stamp, zone):
    if stamp.tzinfo is None and zone is not None:
        return stamp.replace(tzinfo=zone)
    return stamp.astimezone(zone)


def _source_stamp(stamp):
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc)
    return stamp.isoformat()


def _bounded(rows, local_times):
    dated = [stamp.astimezone(timezone.utc) for stamp in local_times.values()]
    oldest = max(dated) - timedelta(days=90) if dated else None
    def instant(row):
        stamp = local_times.get(row[0])
        return stamp.astimezone(timezone.utc) if stamp is not None else None

    ordered = sorted(rows, key=lambda row: (row[2] is not None, instant(row), row[0]))
    selected = []
    seen = set()
    for key, group in groupby(ordered, key=lambda row: row[1:]):
        batch = list(group)
        stamp = key[1]
        if stamp is not None:
            if instant(batch[0]) >= oldest and key not in seen:
                selected.append(batch[0])
                seen.add(key)
        else:
            selected.extend(batch[:1] if len(batch) >= 3 else batch)
    return selected[-1000:]


def _files(root, selections, retained):
    if not selections:
        return {}, []
    total = sum(p.stat().st_size for p in root.rglob('*') if not p.is_symlink() and p.is_file())
    files, skipped = {}, []
    for index, value in selections.items():
        try:
            path = private_path(value)
            if index not in retained or not path.is_file():
                raise OSError
            size = path.stat().st_size
            if size > MAX_FILE or total + size > MAX_DIRECTORY:
                raise OSError
        except (Error, OSError):
            skipped.append(index)
            continue
        total += size
        files[index] = (path, size)
    return files, sorted(skipped)


def _copy(root, source, path, size, written):
    directory = private_path(root / 'import-attachments' / source)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = directory / uuid.uuid4().hex
    with private_path(path).open('rb') as reader:
        if os.fstat(reader.fileno()).st_size != size:
            raise Error('attachment changed since validation')
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        written.append(destination)
        with os.fdopen(fd, 'wb') as output:
            remaining = size
            while remaining:
                block = reader.read(min(1024**2, remaining))
                if not block:
                    raise Error('attachment changed while copying')
                output.write(block)
                remaining -= len(block)
            if reader.read(1):
                raise Error('attachment changed while copying')
    return destination.name


def _learn(memory, db, identifier, source, group, bubbles):
    deliveries = memory._style_deliveries(db, identifier, group)
    decisions = {run: (Match('own', judged_by='code'), None) for run in user_runs(bubbles)}
    blocked = memory._off_words(db, identifier)
    seen = {normalized_words(m['text']) for sample in memory._style_samples(db).values()
            if sample.get('person_id') == identifier for m in sample['messages'] if 'text' in m}
    messages = []
    for i, result in classify_messages(bubbles, range(len(bubbles)), deliveries, decisions):
        bubble = bubbles[i]
        if 'text' not in bubble or not result['learnable']:
            continue
        words = normalized_words(bubble['text'])
        if not words or words in blocked:
            continue
        item = dict(line=i, chat_id=group, kind=result['kind'])
        if result['user_parts']:
            item.update(user_parts=result['user_parts'], adoption=result['adoption'])
            if result.get('edits'):
                item['edits'] = result['edits']
        elif words not in seen:
            item['text'] = words
            seen.add(words)
        else:
            continue
        messages.append(item)
    if messages and not db.execute("SELECT 1 FROM tombstones WHERE id='SELF'").fetchone():
        db.execute("INSERT OR IGNORE INTO people VALUES('SELF','[]')")
        sample = dict(chat_source_id=source, person_id=identifier, messages=messages)
        memory._insert_source(db, 'SELF', 'style-sample', canonical(sample), sha(source), group)
        memory.s.advance_revision('person:SELF')
        return len(messages)
    return 0


def import_chat(store, identifier, *, content=None, path=None, format=None, session=None,
                self_speaker=None, apply=False, preview=None, attachments=None, claims=None,
                display_name=None, utc_offset=None):
    identifier = person_id(identifier)
    if display_name is not None:
        display_name = text(display_name, 80)
        if len(display_name.splitlines()) != 1:
            raise Error('display_name must be one line')
    if identifier == 'SELF' or type(apply) is not bool or (content is None) == (path is None):
        raise Error('choose a private contact and exactly one input')
    if path is not None:
        path = private_path(path)
        format = format or path.suffix.lstrip('.').lower()
        if format == 'xlsx':
            raise Error('save xlsx as three-column CSV')
        if not path.is_file() or path.stat().st_size > MAX_TEXT:
            raise Error('choose a readable local file within the import size limit')
        try:
            content = path.read_text(encoding='utf-8-sig')
        except (UnicodeError, OSError):
            raise Error('could not read local UTF-8 input') from None
    content = text(content, MAX_TEXT)
    warnings = set()
    try:
        options = _sessions(content, format or 'text', warnings)
    except (ValueError, KeyError, TypeError, AttributeError, csv.Error):
        raise Error('invalid local import format') from None
    if not options or (session is None and len(options) > 1):
        return dict(applied=False, sessions=[{'number': n, 'name': label} for n, label, _, _ in options],
                    warnings=sorted(warnings))
    picked = next((s for s in options if session in (None, s[0])), None)
    if picked is None:
        raise Error('choose a listed private session')
    number, _, owner, rows = picked
    speakers = sorted({row[1] for row in rows})
    if len(speakers) > 2:
        raise Error('private conversation requires at most two speakers')
    owner = self_speaker if self_speaker is not None else owner
    if not isinstance(owner, str) or owner not in speakers:
        if apply:
            raise Error('confirm which speaker is you before importing')
        return dict(applied=False, needs_self_speaker=True, speakers=speakers, warnings=sorted(warnings))
    zone = _offset(utc_offset)
    local_times = {i: _local_stamp(stamp, zone) for i, _, stamp, _ in rows if stamp is not None}
    selected = _bounded(rows, local_times)
    if not selected:
        raise Error('no importable messages')
    attachments = {} if attachments is None else attachments
    claims = {} if claims is None else claims
    if (not isinstance(attachments, dict) or any(not k.isdecimal() or not isinstance(v, str)
            for k, v in attachments.items()) or not isinstance(claims, dict)
            or any(not isinstance(v, list) or any(not isinstance(o, dict) for o in v) for v in claims.values())):
        raise Error('attachments map message numbers to paths and claims map days to operations')
    selection_digest = sha(canonical([str(store.root), identifier, format, number, owner, content, attachments, claims]))
    preview_fingerprint = sha(canonical([
        selection_digest, display_name, utc_offset,
        [local_times[i].isoformat() for i, _, _, _ in selected if i in local_times],
    ]))
    files, skipped = _files(store.root, attachments, {str(i) for i, _, _, _ in selected})
    memory = Memory(store)
    if not apply:
        current = memory.style_switches()['style_learning']
        dates = [local_times[i].date().isoformat() for i, _, _, _ in selected if i in local_times]
        existing = store.db.execute('SELECT aliases FROM people WHERE id=?', (identifier,)).fetchone()
        aliases = json.loads(existing['aliases']) if existing is not None else []
        label = (aliases[0] if aliases else identifier) if existing is not None else (display_name or identifier)
        summary = [f"对象：{label}（{'已有' if existing is not None else '新建'}）", f"消息：{len(selected)} 条",
                   f"时间：{min(dates)} 至 {max(dates)}" if dates else '时间：未标注',
                   *[op.get('content', '') for ops in claims.values() for op in ops][:3],
                   '风格：按代码判定筛选用户原话。',
                   '对的话回『确认』就存；不对直接说改哪；不存就回『取消』。']
        return dict(applied=False, messages=len(selected), summary=summary, warnings=sorted(warnings),
                    skipped_attachments=skipped, preview=dict(learning=current,
                    token=sha(canonical([preview_fingerprint, current]))))
    if (not isinstance(preview, dict) or type(preview.get('learning')) is not bool
            or preview.get('token') != sha(canonical([preview_fingerprint, preview['learning']]))):
        raise Error('confirm the matching import preview first')

    groups = {}
    for row in selected:
        local = local_times.get(row[0])
        day = (local.replace(tzinfo=None) - timedelta(hours=4)).date().isoformat() if local else 'undated'
        groups.setdefault(day, []).append(row)
    if set(claims) - groups.keys():
        raise Error('import claims require a selected day')
    written, source_ids = [], []
    count = 0
    try:
        with store.write('person:' + identifier) as db:
            if db.execute('SELECT 1 FROM tombstones WHERE id=?', (identifier,)).fetchone():
                raise Error('explicitly recreate a deleted contact before import')
            db.execute("INSERT OR IGNORE INTO people VALUES(?, '[]')", (identifier,))
            learning = preview['learning'] and memory.style_switches()['style_learning']
            prior = {}
            for row in db.execute("SELECT id,content FROM sources WHERE person_id=? "
                                  "AND kind='chat' AND digest LIKE 'bubbles:import:%'", (identifier,)):
                prior.update(dict.fromkeys(json.loads(row['content']).get('import_keys', []), row['id']))
            sources_by_day = {}
            for day, messages in groups.items():
                group = f'import:undated:{selection_digest}' if day == 'undated' else 'import:' + day
                keys, bubbles, indexes = [], [], []
                for i, speaker, stamp, words in messages:
                    role = '我' if speaker == owner else '对方'
                    date = local_times[i].astimezone(timezone.utc).isoformat() if stamp else None
                    key = sha(canonical(['dated-v2', role, _source_stamp(stamp), words]
                                        if stamp else [selection_digest, i, role, words]))
                    if key in prior:
                        if not learning:
                            memory._mark_learning_off(db, identifier, prior[key], force=True)
                        continue
                    if isinstance(words, str) and words.strip():
                        item = dict(speaker=role, text=text(words, 2000000), chat_id=group)
                    elif str(i) in files:
                        item = dict(speaker=role, type='sticker', chat_id=group)
                    else:
                        continue
                    if date:
                        item['timestamp'] = date
                    keys.append(key)
                    bubbles.append(item)
                    indexes.append(i)
                if not keys:
                    continue
                statements = [b['text'] for b in bubbles if b['speaker'] == '对方' and 'text' in b]
                payload = dict(bubbles=bubbles, imported=True, day=day, import_keys=keys,
                               content='\n'.join(f"{b['speaker']}：{b.get('text', '')}" for b in bubbles))
                source = memory._insert_source(db, identifier, 'chat', canonical(payload),
                                               'bubbles:import:' + sha(canonical(keys)), group)
                source_ids.append(source)
                for bubble, i in zip(bubbles, indexes):
                    if str(i) in files:
                        bubble['attachment'] = _copy(store.root, source, *files[str(i)], written)
                db.execute('UPDATE sources SET content=? WHERE id=?', (canonical(payload), source))
                sources_by_day[day] = (source, statements)
                if learning:
                    count += _learn(memory, db, identifier, source, group, bubbles)
                else:
                    memory._mark_learning_off(db, identifier, source, force=True)
                prior.update(dict.fromkeys(keys, source))
            for day, ops in claims.items():
                if day not in sources_by_day:
                    continue
                source, statements = sources_by_day[day]
                for op in ops:
                    values = dict(op)
                    days = values.pop('evidence_days', [])
                    if not isinstance(days, list) or any(not isinstance(d, str) or d not in sources_by_day for d in days):
                        raise Error('evidence_days must identify newly imported days')
                    if days:
                        refs = values.get('source_refs', [])
                        if not isinstance(refs, list):
                            raise Error('source_refs must be a list')
                        values['source_refs'] = [*refs, *(sources_by_day[d][0] for d in days)]
                    memory._profile_op(db, identifier, source, statements, **values)
            memory._check_profile_capacity(db, identifier)
    except (OSError, Error, TypeError, ValueError, sqlite3.Error) as exc:
        for file in reversed(written):
            file.unlink(missing_ok=True)
        for directory in {p.parent for p in written}:
            directory.rmdir()
        if isinstance(exc, Error):
            raise
        raise Error('could not apply the local import') from None
    return dict(applied=True, source_ids=source_ids, samples=count,
                skipped_attachments=skipped, warnings=sorted(warnings))

