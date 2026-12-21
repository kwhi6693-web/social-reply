"""Preview and import explicitly selected local private conversations."""
from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from collections import Counter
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
from .memory import MAX_SOURCE_REFS, Memory, claim_label
from .voice import PENDING_NOTICE, classify_messages, normalized_words, sample_stats, style_ready, user_runs


MAX_FILE = 256 * 1024**2
MAX_DIRECTORY = 4 * 1024**3
MAX_TEXT = 32 * 1024**2
# https://github.com/ChatLab/ChatLab/blob/main/docs/cn/standard/chatlab-format.md
CHATLAB_VERSION = '0.0.2'
TEXT_FORMATS = {'text', 'txt', 'md', 'screenshot'}


DATE_TIME = r'\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2})?'
TIME_LABEL = rf'(?:\[(?P<bracket>{DATE_TIME})\]|(?P<stamp>{DATE_TIME}))'
INLINE_TIMED_HEADER = re.compile(rf'\s*{TIME_LABEL}\s+(?P<speaker>[^：:]+?)[：:][ \t]*(?P<body>.*)')
TIME_THEN_NAME = re.compile(rf'\s*{TIME_LABEL}\s+(?P<speaker>[^：:]+?)\s*')
NAME_THEN_TIME = re.compile(rf'\s*(?P<speaker>[^：:]+?)\s+{TIME_LABEL}\s*')
TIMED_HEADERS = (INLINE_TIMED_HEADER, TIME_THEN_NAME, NAME_THEN_TIME)
COLON_NAME = r'(?P<speaker>[^：:\s][^：:]*?[：:]\s*\S.*?)'
COLON_HEADERS = {
    TIME_THEN_NAME: re.compile(rf'\s*{TIME_LABEL}\s+{COLON_NAME}\s*'),
    NAME_THEN_TIME: re.compile(rf'\s*{COLON_NAME}\s+{TIME_LABEL}\s*'),
}
UNTIMED_HEADER = re.compile(r'\s*(?P<speaker>[^：:]+)(?:：|:(?!//))[ \t]*(?P<body>.*)')
PREAMBLE = re.compile(r'(?:[=\-—─]{3,}|(?:QQ|微信)?(?:聊天|消息)记录(?:导出)?'
                      r'(?:\s*(?:（[^）]*）|\([^)]*\)))?|'
                      r'(?:消息分组|消息对象|聊天对象|会话名称|导出时间)[：:].+)')
DATE_LIKE = re.compile(r'\d{4}[-/]\d')
QQ_NUMBER = re.compile(r'(.+?)\s*[(（]([0-9]+)[)）]')
QQ_EMAIL = re.compile(r'(.+?)\s*<([^<>\s@]+@[^<>\s@]+)>')


def _timestamp(value):
    if value in (None, ''):
        return None
    try:
        if type(value) in (int, float):
            return datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, str) and re.fullmatch(DATE_TIME, value):
            return datetime(*map(int, re.findall(r'\d+', value)))
        return datetime.fromisoformat(value)
    except (ValueError, TypeError, OverflowError, OSError):
        raise Error('时间无效，请使用 YYYY-MM-DD HH:MM[:SS] 或 ISO 时间') from None


def _file_error(line, advice):
    return Error(f'第 {line} 行无法读取，请{advice}。')


def _text_speaker(value, timed):
    name = value.strip()
    if timed:
        number = QQ_NUMBER.fullmatch(name)
        if number:
            return text(number[1], 120), f'qq:{number[2]}'
        email = QQ_EMAIL.fullmatch(name)
        if email:
            return text(email[1], 120), f'qq:email:{email[2].casefold()}'
    name = text(name, 120)
    return name, name


def _colon_nickname(match):
    value = match['speaker'].strip()
    account = QQ_NUMBER.fullmatch(value) or QQ_EMAIL.fullmatch(value)
    return account[1].strip() if account else value


def _opening_header(lines, index, known_nicknames, self_speaker):
    line = lines[index]
    header = next((pattern for pattern in (*TIMED_HEADERS, UNTIMED_HEADER)
                   if pattern.fullmatch(line)), None)
    if header is None:
        raise _file_error(index + 1, '按「名字：内容」或「时间 名字」后换行写正文')

    # A colon can also be the delimiter of an ordinary first message in layouts c and d.
    alternative = {INLINE_TIMED_HEADER: TIME_THEN_NAME, UNTIMED_HEADER: NAME_THEN_TIME}.get(header)
    candidate = COLON_HEADERS[alternative].fullmatch(line) if alternative else None
    if candidate:
        def known(value):
            name = value.strip()
            return (name == self_speaker or name in known_nicknames
                    or name.casefold() in GENERIC_SELF | GENERIC_OTHER)

        short_name = header.fullmatch(line)['speaker']
        long_name = _colon_nickname(candidate)
        if long_name in known_nicknames or not known(short_name):
            following = lines[index + 1:]
            matching = [match for later in following if (match := header.fullmatch(later)) and (
                header is INLINE_TIMED_HEADER or not any(pattern.fullmatch(later) for pattern in TIMED_HEADERS)
            )]
            competing = any(alternative.fullmatch(later) for later in following)
            if not matching or (competing and not any(known(match['speaker']) for match in matching)):
                raise _file_error(index + 1, '明确首条消息头的格式，当前无法确定冒号是否属于昵称')
    return header


def _trim_blank_lines(body):
    lines = body.split('\n')
    first = next((i for i, line in enumerate(lines) if line.strip()), len(lines))
    end = len(lines) - next((i for i, line in enumerate(reversed(lines)) if line.strip()), len(lines))
    return '\n'.join(lines[first:end])


def _text_rows(raw, warnings, known_nicknames, self_speaker):
    blocks = []
    header = None
    skipped = 0
    suspects = {}
    counts = Counter()
    original = raw.splitlines()
    for line_no, line in enumerate(original, 1):
        if header is None:
            if not line.strip() or PREAMBLE.fullmatch(line.strip()):
                skipped += 1
                continue
            header = _opening_header(original, line_no - 1, known_nicknames, self_speaker)
            if header in COLON_HEADERS:
                colon_header = COLON_HEADERS[header]
                suspects = {n: match for n, later in enumerate(original[line_no:], line_no + 1)
                            if (match := colon_header.fullmatch(later))}
                counts.update(_colon_nickname(match) for match in suspects.values())
        elif header is UNTIMED_HEADER and any(pattern.fullmatch(line) for pattern in TIMED_HEADERS):
            raise _file_error(line_no, '整份记录使用同一种消息头，不要在无时间消息中混用带时间消息头')
        match = header.fullmatch(line)
        if match is None and line_no in suspects:
            suspect = suspects[line_no]
            name = _colon_nickname(suspect)
            if name in known_nicknames or counts[name] >= 2:
                match = suspect
            else:
                warnings.add(f'第 {line_no} 行像消息头，已当正文，请核对')
        if match is None:
            blocks[-1][4].append(line)
            continue
        if header is UNTIMED_HEADER and not blocks and DATE_LIKE.search(match['speaker']):
            raise _file_error(line_no, '修正时间、说话人和正文格式')
        values = match.groupdict()
        try:
            name, speaker = _text_speaker(match['speaker'], header is not UNTIMED_HEADER)
            stamp = _timestamp(values.get('bracket') or values.get('stamp'))
        except Error:
            raise _file_error(line_no, '检查说话人和时间（YYYY-MM-DD HH:MM[:SS]）') from None
        body = values.get('body')
        blocks.append((line_no, speaker, stamp, name, [body] if body else []))
    if skipped:
        warnings.add(f'开头已略过 {skipped} 行非聊天内容')
    rows, labels, literals, empty = [], {}, {}, []
    for i, (line_no, speaker, stamp, name, lines) in enumerate(blocks, 1):
        body = '\n'.join(lines)
        if not body.strip():
            empty.append(line_no)
            continue
        rows.append((i, speaker, stamp, body))
        labels.setdefault(speaker, set()).add(name)
        end = blocks[i][0] - 1 if i < len(blocks) else len(original)
        literals[i] = '\n'.join(original[line_no - 1:end])
    if empty:
        locations = '、'.join(f'第 {n} 行' for n in empty)
        warnings.add(f'已略过 {len(empty)} 条没有正文的消息（{locations}）')
    return rows, labels, literals


def _csv_rows(raw):
    reader = csv.reader(io.StringIO(raw), strict=True)
    rows = []
    line_no = 1
    try:
        for entry in reader:
            if line_no == 1 and entry in (['时间', '说话人', '内容'], ['time', 'speaker', 'content']):
                line_no = reader.line_num + 1
                continue
            if len(entry) != 3:
                raise _file_error(line_no, '将 CSV 整理成三列「时间、说话人、内容」')
            stamp, sender, words = entry
            try:
                rows.append((len(rows) + 1, text(sender.strip(), 120), _timestamp(stamp.strip()), words))
            except Error:
                raise _file_error(line_no, '检查说话人和时间（YYYY-MM-DD HH:MM[:SS]）') from None
            line_no = reader.line_num + 1
    except csv.Error:
        raise _file_error(line_no, '检查 CSV 引号和三列分隔') from None
    return rows


def _json_path(obj, path):
    for part in path.split('.'):
        obj = obj[part]
    return obj


def _json_timestamp(value):
    if isinstance(value, str) and re.fullmatch(r'[+-]?\d+(?:\.\d+)?', value.strip()):
        value = float(value)
    if type(value) in (int, float) and abs(value) >= 100_000_000_000:
        value /= 1000
    return _timestamp(value)


def _custom_rows(data, fields):
    keys = {'messages', 'time', 'speaker', 'content'}
    if (not isinstance(fields, dict) or set(fields) != keys or
            any(not isinstance(value, str) or not all(value.split('.')) for value in fields.values())):
        raise Error('请用 fields 指定 messages、time、speaker、content 四个字段路径')
    try:
        records = data if fields['messages'] == '$' else _json_path(data, fields['messages'])
    except (KeyError, TypeError):
        raise Error('找不到消息列表字段，请检查 fields.messages') from None
    if not isinstance(records, list):
        raise Error('消息列表字段必须指向数组，请检查 fields.messages')
    rows = []
    for i, record in enumerate(records, 1):
        try:
            stamp = _json_timestamp(_json_path(record, fields['time']))
            speaker = text(_json_path(record, fields['speaker']), 120)
            if stamp is None:
                raise Error('missing JSON timestamp')
        except (Error, KeyError, TypeError):
            raise Error(f'第 {i} 条 JSON 消息无法读取，请核对时间和说话人字段') from None
        try:
            words = _json_path(record, fields['content'])
        except (KeyError, TypeError):
            words = None
        rows.append((i, speaker, stamp, words if isinstance(words, str) and words.strip() else None))
    if not any(row[3] is not None for row in rows):
        if rows:
            raise Error('第 1 条至末条 JSON 消息均未取得文字，请检查 fields.content 对应的字段')
        raise Error('JSON 消息列表为空，请检查 fields.messages 和 fields.content')
    return rows


def _sessions(raw, format, warnings, fields, known_nicknames, self_speaker):
    if format == 'json':
        data = json.loads(raw)
        sessions = data if isinstance(data, list) else [data]
        if not (sessions and all(isinstance(item, dict) and 'chatlab' in item for item in sessions)):
            return [(1, '私聊', None, _custom_rows(data, fields), {}, {}, False)]
    elif format == 'jsonl':
        sessions = []
        for line_no, line in enumerate(raw.splitlines(), 1):
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            try:
                row = json.loads(line)
                kind = row.pop('_type', None)
            except (ValueError, AttributeError, TypeError):
                raise _file_error(line_no, '检查这一行是否是合法的 ChatLab JSON 对象') from None
            if kind == 'header':
                sessions.append(dict(row, messages=[], members=[]))
            elif sessions and kind in {'member', 'message'}:
                sessions[-1][kind + 's'].append(row)
            elif not sessions:
                raise Error('ChatLab JSONL requires a header')
            else:
                warnings.add('unknown ChatLab row type skipped')
    else:
        labels, literals = {}, {}
        if format == 'csv':
            rows = _csv_rows(raw)
        elif format in TEXT_FORMATS:
            rows, labels, literals = _text_rows(raw, warnings, known_nicknames, self_speaker)
        else:
            raise Error('unsupported format; save xlsx as three-column CSV')
        return [(1, '私聊', None, rows, labels, literals, False)]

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
        labels = {}
        for number, message in enumerate(session['messages'], 1):
            if set(message) - {'sender','accountName','groupNickname','timestamp','type','content',
                               'platformMessageId','replyToMessageId'}:
                warnings.add('unknown ChatLab fields skipped')
            if message['type'] in (80, 81, 99):
                continue
            value = message.get('content') if message['type'] == 0 else None
            speaker = text(message['sender'], 120)
            name = message.get('accountName')
            if isinstance(name, str) and name.strip():
                labels.setdefault(speaker, set()).add(name.strip())
            rows.append((number, speaker, _timestamp(message['timestamp']),
                         value if isinstance(value, str) else None))
        private.append((i, text(meta['name'], 120), meta.get('ownerId'), rows, labels, {}, True))
    return private


GENERIC_SELF = {'我', '本人', '自己', 'self', 'me'}
GENERIC_OTHER = {'对方', '他', '她', '它', 'other'}


def _aliases(db, person):
    row = db.execute('SELECT aliases FROM people WHERE id=?', (person,)).fetchone()
    return json.loads(row[0]) if row is not None else []


def _speakers(rows, labels, stable):
    participants = {}
    for _, speaker, _, words in rows:
        if speaker not in participants:
            number = len(participants) + 1
            names = sorted(labels.get(speaker, ())) if stable or speaker.startswith('qq:') else [speaker]
            participants[speaker] = dict(name=' / '.join(names) or f'发言方 {number}',
                                         names=names, choice=number, count=0, example='')
        entry = participants[speaker]
        entry['count'] += 1
        if not entry['example'] and words:
            entry['example'] = words.splitlines()[0][:100]
    return participants


def _speaker_key(value, participants):
    if value in participants:
        return value
    matches = [key for key, entry in participants.items()
               if value in entry['names'] or value == str(entry['choice'])]
    return matches[0] if len(matches) == 1 else None


def _identity_prompt(participants, field, question):
    return dict(applied=False, **{field: True}, question=question,
                participants=list(participants.values()), speakers=[p['name'] for p in participants.values()])


def _speaker_roles(db, identifier, participants, *, owner, selection, assignments, stable, timed):
    if (stable or timed) and len(participants) > (2 if stable else 3):
        raise Error('群聊这个没法处理，这里只支持一对一私聊')
    if timed and len(participants) == 3 and not assignments:
        return None, _identity_prompt(participants, 'needs_speaker_confirmation',
                                      '本人或对方改过昵称，还是这是群聊？')
    roles = {}
    for value, role in assignments.items():
        key = _speaker_key(value, participants)
        if key is None or key in roles:
            raise Error('请用预览中可明确区分的发言方对应昵称或正文')
        roles[key] = role
    self_key = _speaker_key(selection, participants) if selection is not None else (
        owner if isinstance(owner, str) and owner in participants else None)
    if selection is not None and self_key is None:
        return None, _identity_prompt(participants, 'needs_self_speaker', '哪一方是你？')
    if self_key:
        if roles.get(self_key, '我') != '我':
            raise Error('所选本人和说话人归属不一致')
        roles[self_key] = '我'

    my_aliases, other_aliases = set(_aliases(db, 'SELF')), set(_aliases(db, identifier))
    known = {'我': [], '对方': []}
    for key, entry in participants.items():
        if key in roles:
            continue
        names = set(entry['names'])
        mine, other = names & my_aliases, names & other_aliases
        if not stable:
            generic = {n.casefold() for n in names}
            mine = mine or generic & GENERIC_SELF
            other = other or generic & GENERIC_OTHER
        if bool(mine) != bool(other):
            known['我' if mine else '对方'].append(key)
    for role, keys in known.items():
        if len(keys) == 1 and (role not in roles.values() or assignments):
            roles[keys[0]] = role

    remaining = [key for key in participants if key not in roles]
    sides = {'我', '对方'}.intersection(roles.values())
    if len(remaining) == 1 and len(sides) == 1 and len(participants) <= 2:
        roles[remaining.pop()] = next(iter({'我', '对方'} - sides))
    if not timed and not stable and sides == {'我', '对方'}:
        for key in remaining[:]:
            if participants[key]['count'] <= 2:
                roles[key] = '正文'
                remaining.remove(key)
    if remaining and (len(participants) > 2 or assignments):
        return None, _identity_prompt(participants, 'needs_speaker_confirmation',
                                      '请确认哪些名字属于本人或对方，哪些是正文，还是这是群聊。')
    if remaining or '我' not in roles.values():
        return None, _identity_prompt(participants, 'needs_self_speaker', '哪一方是你？')
    return roles, None


def _role_rows(rows, roles, literals, participants):
    selected, body_names = [], set()
    for index, speaker, stamp, words in rows:
        role = roles[speaker]
        if role != '正文':
            selected.append((index, role, stamp, words))
            continue
        if not selected or selected[-1][3] is None:
            raise Error('正文标签前没有可以接续的文字消息，请确认标签归属或补上前一条消息')
        prev_index, prev_role, prev_stamp, previous = selected[-1]
        literal = literals.get(index, f"{participants[speaker]['name']}：{words or ''}")
        selected[-1] = (prev_index, prev_role, prev_stamp, previous + '\n' + literal)
        body_names.update(participants[speaker]['names'])
    return selected, sorted(body_names)


def _nickname_candidates(identifier, participants, roles):
    candidates = {'SELF': [], identifier: []}
    for key, entry in participants.items():
        if roles[key] == '正文':
            continue
        person = 'SELF' if roles[key] == '我' else identifier
        for name in entry['names']:
            if (len(name) <= 80 and len(name.splitlines()) == 1
                    and name.casefold() not in GENERIC_SELF | GENERIC_OTHER and name not in candidates[person]):
                candidates[person].append(name)
    return candidates


def _nickname_review(db, candidates):
    changes, conflicts = {}, []
    for person, names in candidates.items():
        current = _aliases(db, person)
        fresh = [name for name in names if name not in current]
        if not fresh:
            continue
        for name in fresh:
            if (any(name in candidates[other] for other in candidates if other != person)
                    or db.execute('SELECT 1 FROM aliases WHERE alias=? AND person_id<>?', (name, person)).fetchone()):
                conflicts.append(name)
        if current:
            changes[person] = fresh
    return changes, sorted(set(conflicts))


def _nickname_question(db, identifier, display_name, candidates, changes, conflicts):
    asks = []
    mine = changes.get('SELF') or [name for name in candidates['SELF'] if name in conflicts]
    if mine:
        names = '、'.join(mine)
        asks.append(f'「{names}」是你的新昵称吗？')
    if changes.get(identifier) or set(candidates[identifier]).intersection(conflicts):
        old = _aliases(db, identifier)
        name = old[0] if old else (display_name or identifier)
        asks.append(f'这还是 {name} 吗？')
    return ''.join(asks)


def _append_nicknames(store, db, candidates):
    for person, names in candidates.items():
        if not names or db.execute('SELECT 1 FROM tombstones WHERE id=?', (person,)).fetchone():
            continue
        old = _aliases(db, person)
        combined = list(dict.fromkeys([*old, *names]))[:16]
        if combined == old:
            continue
        db.execute("INSERT OR IGNORE INTO people VALUES(?, '[]')", (person,))
        db.execute('UPDATE people SET aliases=? WHERE id=?', (canonical(combined), person))
        db.executemany('INSERT INTO aliases VALUES(?,?)', [(name, person) for name in combined[len(old):]])
        if person == 'SELF':
            store.advance_revision('person:SELF')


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


def _prior_imports(db, identifier):
    prior = {}
    for row in db.execute("SELECT id,content FROM sources WHERE person_id=? "
                          "AND kind='chat' AND digest LIKE 'bubbles:import:%'", (identifier,)):
        prior.update(dict.fromkeys(json.loads(row['content']).get('import_keys', []), row['id']))
    return prior


def _import_day(local):
    return (local.replace(tzinfo=None) - timedelta(hours=4)).date().isoformat() if local else 'undated'


def _import_plans(selected, local_times, files, selection_digest):
    plans = {}
    for i, role, stamp, words in selected:
        local = local_times.get(i)
        day = _import_day(local)
        group = f'import:undated:{selection_digest}' if day == 'undated' else 'import:' + day
        date = local.astimezone(timezone.utc).isoformat() if local else None
        key = sha(canonical(['dated-v2', role, _source_stamp(stamp), words]
                            if stamp else [selection_digest, i, role, words]))
        if isinstance(words, str) and words.strip():
            text(words, 2000000)
            bubble = dict(speaker=role, text=words, chat_id=group)
        elif str(i) in files:
            bubble = dict(speaker=role, type='sticker', chat_id=group)
        else:
            continue
        if date:
            bubble['timestamp'] = date
        plans.setdefault(day, (group, []))[1].append((key, bubble, i))
    return plans


def _sample_words(memory, db, identifier):
    return {normalized_words(m['text']) for sample in memory._style_samples(db).values()
            if sample.get('person_id') == identifier for m in sample['messages'] if 'text' in m}


def _learnable_messages(memory, db, identifier, group, bubbles, seen):
    deliveries = memory._style_deliveries(db, identifier, group)
    decisions = {run: (Match('own', judged_by='code'), None) for run in user_runs(bubbles)}
    blocked = memory._off_words(db, identifier)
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
    return messages


def _import_style_policy(memory, db, updates, samples):
    grounded = [sample for sample in samples if any('text' in msg for msg in sample['messages'])]
    sufficient = style_ready(sample_stats(grounded))
    active = {claim_label(row['content']) for row in memory._style_claims(db) if row['status'] == 'active'}
    preserve = set(updates) & active if not sufficient else set()
    writable = {label: op for label, op in updates.items() if label not in preserve
                and (label != '风格:句长' or grounded)}
    return writable, preserve, sufficient


def _text_count(sample):
    return sum('text' in message for message in sample['messages'])


def _preview_style(memory, db, identifier, available, updates):
    seen = _sample_words(memory, db, identifier)
    samples = []
    if not db.execute("SELECT 1 FROM tombstones WHERE id='SELF'").fetchone():
        for group, bubbles in available:
            messages = _learnable_messages(memory, db, identifier, group, bubbles, seen)
            if messages:
                samples.append(dict(person_id=identifier, event_group=group, messages=messages))
    writable, preserve, _ = _import_style_policy(memory, db, updates, samples)
    refs = sorted(samples, key=_text_count, reverse=True)[:MAX_SOURCE_REFS]
    previous = {claim_label(row['content']): row for row in memory._style_claims(db)}
    historical = memory._style_samples(db) if refs else {}
    descriptions = []
    for label, (content, _) in updates.items():
        if label in preserve:
            continue
        supporting = list(refs) if label in writable else []
        prior = previous.get(label)
        if supporting and prior and prior['content'] == content:
            old_refs = db.execute('SELECT source_id FROM claim_sources WHERE claim_id=?', (prior['id'],))
            supporting.extend(historical[row[0]] for row in old_refs if row[0] in historical)
        description = content.partition(']')[2].strip()
        if not style_ready(sample_stats(supporting)):
            description += '（样本还不够，暂不生效）'
        descriptions.append(description)
    return descriptions, preserve


def _apply_style(memory, db, updates, samples, imported):
    if not imported or not updates:
        return
    writable, _, sufficient = _import_style_policy(memory, db, updates, [samples[i] for i in imported])
    if not writable:
        return
    # Prefer sources with original text so the evidence cap still covers the threshold.
    refs = sorted(imported, key=lambda i: _text_count(samples[i]), reverse=True)
    refs = refs[:MAX_SOURCE_REFS]
    updates = {label: (content, refs[1:]) for label, (content, _) in writable.items()}
    if memory._write_style_ops(db, updates, refs[0], samples):
        memory._refresh_style_claims(db, samples)
        if not sufficient:
            for row in memory._style_claims(db):
                if claim_label(row['content']) not in updates or row['status'] != 'active':
                    continue
                refs = db.execute('SELECT source_id FROM claim_sources WHERE claim_id=?', (row['id'],))
                supported = [samples[ref[0]] for ref in refs if ref[0] in samples]
                if not style_ready(sample_stats(supported)):
                    db.execute("UPDATE claims SET confidence='low',status='pending' WHERE id=?", (row['id'],))


def _read_import_file(path, format):
    legacy_text = format in {'txt', 'md', 'csv'}
    try:
        raw = path.read_bytes()
    except OSError:
        raise Error('无法读取所选文件，请检查文件是否仍在原位置') from None
    if len(raw) > MAX_TEXT:
        raise Error('choose a readable local file within the import size limit')
    try:
        if legacy_text and raw.startswith((BOM_UTF16_LE, BOM_UTF16_BE)):
            return raw.decode('utf-16')
        try:
            return raw.decode('utf-8-sig')
        except UnicodeError:
            if legacy_text:
                return raw.decode('gbk')
            raise
    except UnicodeError:
        encodings = 'UTF-8、GBK 或带 BOM 的 UTF-16' if legacy_text else 'UTF-8'
        raise Error(f'无法读取文件，请另存为 {encodings}') from None


def _time_summary(local_times):
    dates = [stamp.date().isoformat() for stamp in local_times]
    offsets = sorted({stamp.utcoffset() for stamp in local_times})
    zones = []
    for offset in offsets:
        minutes = int(offset.total_seconds() / 60)
        hours, remainder = divmod(abs(minutes), 60)
        zones.append(f"UTC{'-' if minutes < 0 else '+'}{hours:02d}:{remainder:02d}")
    return f"时间：{min(dates)} 至 {max(dates)}（{' / '.join(zones)}）"


def import_chat(store, identifier, *, content=None, path=None, format=None, session=None,
                self_speaker=None, apply=False, preview=None, attachments=None, claims=None,
                display_name=None, utc_offset=None, fields=None, speaker_roles=None,
                group_chat=False, nickname_confirmed=False, include_messages=False, style_ops=None):
    identifier = person_id(identifier)
    if display_name is not None:
        display_name = text(display_name, 80)
        if len(display_name.splitlines()) != 1:
            raise Error('display_name must be one line')
    if identifier == 'SELF' or type(apply) is not bool or (content is None) == (path is None):
        raise Error('choose a private contact and exactly one input')
    if (type(group_chat) is not bool or type(nickname_confirmed) is not bool
            or (self_speaker is not None and not isinstance(self_speaker, str))
            or (speaker_roles is not None and (not isinstance(speaker_roles, dict)
                or any(not isinstance(role, str) or role not in {'我', '对方', '正文'}
                       for role in speaker_roles.values())))):
        raise Error('请用 speaker_roles 明确标记「我」「对方」或「正文」，并提供布尔确认值')
    if type(include_messages) is not bool:
        raise Error('include_messages 必须是布尔值')
    if group_chat:
        raise Error('群聊这个没法处理，这里只支持一对一私聊')
    if path is not None:
        path = private_path(path)
        format = format or path.suffix.lstrip('.').lower()
        if format == 'xlsx':
            raise Error('save xlsx as three-column CSV')
        if not path.is_file() or path.stat().st_size > MAX_TEXT:
            raise Error('choose a readable local file within the import size limit')
        content = _read_import_file(path, format)
    normalized_content = text(content, MAX_TEXT)
    is_text = (format or 'text') in TEXT_FORMATS
    if not is_text:
        content = normalized_content
    warnings = set()
    try:
        known_nicknames = set(_aliases(store.db, 'SELF') + _aliases(store.db, identifier)) if is_text else set()
        options = _sessions(content, format or 'text', warnings, fields, known_nicknames, self_speaker)
    except (ValueError, KeyError, TypeError, AttributeError, csv.Error):
        raise Error('无法识别导入格式，请检查文件或对应字段') from None
    if not options or (session is None and len(options) > 1):
        return dict(applied=False, sessions=[{'number': n, 'name': label} for n, label, *_ in options],
                    warnings=sorted(warnings))
    picked = next((s for s in options if session in (None, s[0])), None)
    if picked is None:
        raise Error('choose a listed private session')
    number, _, owner, rows, labels, literals, stable = picked
    attachments = {} if attachments is None else attachments
    claims = {} if claims is None else claims
    if (not isinstance(attachments, dict) or any(not k.isdecimal() or not isinstance(v, str)
            for k, v in attachments.items()) or not isinstance(claims, dict)
            or any(not isinstance(v, list) or any(not isinstance(o, dict) for o in v) for v in claims.values())):
        raise Error('attachments map message numbers to paths and claims map days to operations')
    custom_json = format == 'json' and not stable
    omitted = 0
    if custom_json:
        retained = [row for row in rows if row[3] is not None or str(row[0]) in attachments]
        omitted = len(rows) - len(retained)
        rows = retained
    participants = _speakers(rows, labels, stable)
    if not participants:
        if is_text and not apply:
            return dict(applied=False, messages=0, warnings=sorted(warnings))
        raise Error('没有可导入的消息，请检查选中的会话')
    timed = format in {'csv', 'json', 'jsonl'} or any(row[2] is not None for row in rows)
    roles, pending = _speaker_roles(store.db, identifier, participants, owner=owner,
                                    selection=self_speaker, assignments=speaker_roles or {},
                                    stable=stable, timed=timed)
    if pending:
        if apply:
            raise Error(pending['question'])
        return dict(pending, warnings=sorted(warnings))
    candidates = _nickname_candidates(identifier, participants, roles)
    changes, conflicts = _nickname_review(store.db, candidates)
    if (changes or conflicts) and not nickname_confirmed:
        question = _nickname_question(store.db, identifier, display_name, candidates, changes, conflicts)
        pending = _identity_prompt(participants, 'needs_nickname_confirmation', question)
        return dict(pending, new_nicknames=changes, conflicts=conflicts, warnings=sorted(warnings))
    rows, body_labels = _role_rows(rows, roles, literals, participants)
    batch_input = normalized_content
    if is_text:
        rows = [(i, role, stamp, _trim_blank_lines(words)) for i, role, stamp, words in rows]
        if not timed:
            batch_input = rows
    if body_labels:
        warnings.add('以下标签保留为正文：' + '、'.join(body_labels))
    zone = _offset(utc_offset)
    local_times = {i: _local_stamp(stamp, zone) for i, _, stamp, _ in rows if stamp is not None}
    selected = _bounded(rows, local_times)
    if not selected:
        raise Error('no importable messages')
    updates = Memory._style_ops(style_ops)
    if any(refs for _, refs in updates.values()):
        raise Error('导入风格描述须由本批实际学到的样本支持，请省略 source_refs')
    selection_digest = sha(canonical([str(store.root), identifier, format, number, batch_input, fields, roles]))
    preview_fingerprint = sha(canonical([
        selection_digest, sha(content), display_name, utc_offset, attachments, claims, nickname_confirmed, style_ops,
        [local_times[i].isoformat() for i, _, _, _ in selected if i in local_times],
    ]))
    files, skipped = _files(store.root, attachments, {str(i) for i, _, _, _ in selected})
    memory = Memory(store)
    plans = _import_plans(selected, local_times, files, selection_digest)
    if custom_json:
        omitted += sum(words is None and str(i) not in files for i, _, _, words in selected)
        if omitted:
            warnings.add(f'已略过 {omitted} 条无文字且无可用附件的 JSON 消息')
    selected_days = {_import_day(local_times.get(i)) for i, _, _, _ in selected}
    if set(claims) - selected_days:
        raise Error('import claims require a selected day')
    if not apply:
        current = memory.style_switches()['style_learning']
        summary_times = [local_times[i] for i, _, _, _ in selected if i in local_times]
        existing = store.db.execute('SELECT aliases FROM people WHERE id=?', (identifier,)).fetchone()
        aliases = json.loads(existing['aliases']) if existing is not None else []
        label = (aliases[0] if aliases else identifier) if existing is not None else (display_name or identifier)
        prior = _prior_imports(store.db, identifier)
        available = {day: (group, [(bubble, i) for key, bubble, i in entries if key not in prior])
                     for day, (group, entries) in plans.items()}
        descriptions, preserve = [], set()
        if current and updates:
            descriptions, preserve = _preview_style(memory, store.db, identifier,
                [(group, [bubble for bubble, _ in entries]) for group, entries in available.values()], updates)
        claim_limit = 2 if preserve else 3
        summary = [f"对象：{label}（{'已有' if existing is not None else '新建'}）", f"消息：{len(selected)} 条",
                   *([_time_summary(summary_times)] if summary_times else []),
                   *[op.get('content', '') for ops in claims.values() for op in ops][:claim_limit],
                   '风格：' + ('；'.join(descriptions) or '暂无')]
        if preserve:
            summary.append('样本不够，风格描述这次不更新')
        summary.append('对的话回『确认』就存；不对直接说改哪；不存就回『取消』。')
        result = dict(applied=False, messages=len(selected), summary=summary, warnings=sorted(warnings),
                      body_labels=body_labels, skipped_attachments=skipped,
                      preview=dict(learning=current, token=sha(canonical([preview_fingerprint, current]))))
        if include_messages:
            result['preview_messages'] = [dict(bubble, index=i, day=day)
                                          for day, (_, entries) in available.items() for bubble, i in entries]
        return result
    if (not isinstance(preview, dict) or type(preview.get('learning')) is not bool
            or preview.get('token') != sha(canonical([preview_fingerprint, preview['learning']]))):
        raise Error('confirm the matching import preview first')

    written, source_ids = [], []
    count = 0
    show_notice = False
    try:
        with store.write('person:' + identifier) as db:
            if db.execute('SELECT 1 FROM tombstones WHERE id=?', (identifier,)).fetchone():
                raise Error('explicitly recreate a deleted contact before import')
            if not nickname_confirmed and any(_nickname_review(db, candidates)):
                raise Error('预览后昵称发生变化，请重新核对人物')
            db.execute("INSERT OR IGNORE INTO people VALUES(?, '[]')", (identifier,))
            _append_nicknames(store, db, candidates)
            switches = memory.style_switches()
            learning = preview['learning'] and switches['style_learning']
            prior = _prior_imports(db, identifier)
            seen = _sample_words(memory, db, identifier) if learning else set()
            can_learn = learning and not db.execute("SELECT 1 FROM tombstones WHERE id='SELF'").fetchone()
            sources_by_day, imported = {}, []
            for day, (group, entries) in plans.items():
                keys, bubbles, indexes = [], [], []
                for key, bubble, i in entries:
                    if key in prior:
                        if not learning:
                            memory._mark_learning_off(db, identifier, prior[key], force=True)
                        continue
                    keys.append(key)
                    bubbles.append(bubble)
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
                if can_learn:
                    messages = _learnable_messages(memory, db, identifier, group, bubbles, seen)
                    if messages:
                        db.execute("INSERT OR IGNORE INTO people VALUES('SELF','[]')")
                        sample = dict(chat_source_id=source, person_id=identifier, messages=messages)
                        imported.append(memory._insert_source(db, 'SELF', 'style-sample',
                                                              canonical(sample), sha(source), group))
                        count += len(messages)
                if not learning:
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
            if imported:
                if updates:
                    _apply_style(memory, db, updates, memory._style_samples(db), imported)
                store.advance_revision('person:SELF')
                show_notice = switches['style_learning_notice'] and not switches['notice_shown']
                if show_notice and not switches['notice_pending']:
                    store.advance_revision(PENDING_NOTICE)
            memory._check_profile_capacity(db, identifier)
    except (OSError, Error, TypeError, ValueError, sqlite3.Error) as exc:
        for file in reversed(written):
            file.unlink(missing_ok=True)
        for directory in {p.parent for p in written}:
            directory.rmdir()
        if isinstance(exc, Error):
            raise
        raise Error('could not apply the local import') from None
    return dict(applied=True, source_ids=source_ids, samples=count, show_notice=show_notice,
                skipped_attachments=skipped, warnings=sorted(warnings))

