"""Configuration & Integrity: transactions, private boundaries, safe ZIP handling."""
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import tempfile
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

PUBLIC_ROOT = Path(__file__).resolve().parents[2]
SCHEMA = 2
STYLE_DEFAULTS = {'style_learning': True, 'style_learning_notice': True}
STYLE_FIELDS = {'length': '句长', 'punctuation': '标点', 'catchphrases': '口头禅', 'emoji': '表情', 'humor': '幽默'}
STYLE_DESCRIPTION_LIMIT = 120
STYLE_REASON = 'voice_pattern'
CONFIG_KEYS = {'language', 'tone', 'max_chars', 'nickname', 'avoid', 'relationship_goal',
               'output_mode', 'extension_enabled', 'extension_generate', 'extension_auto_lowrisk',
               *STYLE_DEFAULTS, 'style_tuning'}
REQUIRED = {
    'people':{'id','aliases'}, 'aliases':{'alias','person_id'}, 'tombstones':{'id','deleted_at'},
    'revisions':{'scope','value'}, 'sources':{'id','person_id','kind','content','digest','event_group','sent','created_at'},
    'claims':{'id','person_id','content','evidence_type','confidence','status','reason','updated_at'},
    'claim_sources':{'claim_id','source_id'}, 'config':{'scope','data'},
    'core_versions':{'version','reason','created_at'}, 'core_rules':{'version','id','topic','data'},
    'core_active':{'singleton','version'}, 'theory_proposals':{'id','data','state'},
    'extensions':{'id','scope','version','data','state'}, 'extension_history':{'id','version','scope','data'},
    'cache':{'person_id','topic','fingerprint','payload'},
}
_SCHEMA_SIGNATURE=None

class Error(Exception):
    pass

class Conflict(Error):
    pass

# SQLite BLOB keys are disjoint from all public (TEXT) configuration scopes.
# This reserved slot travels in the SQLite snapshot, never in JSON configuration.
VOICE_KEY_SLOT = b'social-reply/voice-hmac/v1'


def voice_key(db, *, create=False):
    row = db.execute('SELECT data FROM config WHERE scope=?', (VOICE_KEY_SLOT,)).fetchone()
    if row:
        if not isinstance(row[0], bytes) or len(row[0]) != 32:
            raise Error('invalid voice fingerprint key; restore a complete private snapshot')
        return row[0]
    if db.execute("SELECT 1 FROM sources WHERE kind IN ('style-fingerprint','style-off-fingerprint','style-origin') "
                  "OR digest LIKE 'hmac:%' OR digest LIKE 'bubbles:hmac:%' LIMIT 1").fetchone():
        raise Error('missing voice fingerprint key; restore a complete private snapshot')
    if create:
        key = secrets.token_bytes(32)
        db.execute('INSERT INTO config(scope,data) VALUES(?,?)', (VOICE_KEY_SLOT, key))
        return key


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

def sha(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()

def file_sha(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()

def private_path(value):
    path = Path(value).expanduser().absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise Error('symlink storage is not supported')
    path = path.resolve()
    if path == PUBLIC_ROOT or PUBLIC_ROOT in path.parents:
        raise Error('private data must be outside the skill directory')
    return path

class StorageBinding:
    """A private, explicitly approved locator; never scans for user databases."""
    def __init__(self, path=None):
        self.legacy_paths = []
        if path is None:
            xdg_state = os.environ.get('XDG_STATE_HOME')
            if sys.platform == 'win32':
                base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
                home_state = Path.home() / '.local' / 'state'
                legacy_bases = (Path(xdg_state), home_state) if xdg_state else (home_state,)
                self.legacy_paths = [directory / 'social-reply' / 'binding.json' for directory in legacy_bases]
            else:
                base = Path(xdg_state) if xdg_state else Path.home() / '.local' / 'state'
            path = base / 'social-reply' / 'binding.json'
        self.path = private_path(path)

    def read(self):
        value = self._read_path(self.path)
        if value is not None:
            return value
        for candidate in self.legacy_paths:
            try:
                value = self._read_path(private_path(candidate))
            except Error:
                # An invalid old locator cannot override a newly published valid one.
                with contextlib.suppress(Error, OSError):
                    published = self._read_path(self.path)
                    if published is not None:
                        return published
                raise
            # A writer publishes the new locator before archiving the old one.
            published = self._read_path(self.path)
            if published is not None:
                return published
            if value is not None:
                return value
        return {'revision': 0}

    @staticmethod
    def _read_path(path):
        try:
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
                raise Error('private storage binding invalid; supply an authorized directory explicitly')
            value = json.loads(path.read_text(encoding='utf-8'))
            if (not isinstance(value, dict) or set(value) != {'format', 'revision', 'data_directory'}
                    or value['format'] != 1 or type(value['revision']) is not int or value['revision'] < 1
                    or not isinstance(value['data_directory'], str) or not Path(value['data_directory']).is_absolute()):
                raise ValueError()
            private_path(value['data_directory'])
            return value
        except FileNotFoundError:
            return None
        except (ValueError, TypeError):
            raise Error('private storage binding invalid; no data loaded') from None

    def directory(self):
        value = self.read()
        if 'data_directory' not in value:
            raise Error('private storage not bound; use current context or explicitly configure storage')
        return private_path(value['data_directory'])

    def status(self):
        value = self.read()
        configured = 'data_directory' in value
        available = configured and (private_path(value['data_directory']) / 'social-reply.sqlite3').is_file()
        return {'configured': configured, 'available': bool(available), 'revision': value['revision'],
                'recovery_needed': configured and not available, 'checked': 'locator and file presence only',
                'durability': 'local binding; cross-host recovery requires an independently retained private backup'}

    def bind(self, directory, expected, confirmed=False):
        expected_version(expected)
        if confirmed is not True:
            raise Error('explicit private storage binding confirmation required')
        root = private_path(directory)
        check = Store(root)
        check.close()
        if self.path == root / 'social-reply.sqlite3':
            raise Error('binding must not replace a database')
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = self.path.with_name(self.path.name + '.lock')
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise Conflict('storage binding busy; inspect an interrupted operation before retrying') from None
        temporary = None
        try:
            os.close(descriptor)
            current = self.read()
            if current['revision'] != expected:
                raise Conflict('storage binding revision changed; reread before switching')
            value = {'format': 1, 'revision': expected + 1, 'data_directory': str(root)}
            descriptor, temporary = tempfile.mkstemp(prefix='.binding-', dir=self.path.parent)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                stream.write(canonical(value))
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
            if self.read() != value:
                raise Error('binding write could not be verified')
            result = {'bound': True, 'revision': value['revision'], 'cross_host_durability': False}
            for candidate in self.legacy_paths:
                try:
                    legacy = private_path(candidate)
                    if legacy == self.path or self._read_path(legacy) is None:
                        continue
                    os.replace(legacy, legacy.with_name('binding.json.migrated'))
                except (Error, OSError):
                    result['legacy_archived'] = False
                else:
                    result.setdefault('legacy_archived', True)
            return result
        finally:
            if temporary and Path(temporary).exists():
                Path(temporary).unlink()
            lock.unlink()

def backup_bundle(store, destination):
    """An unencrypted, self-checking snapshot in a new directory, never the public tree."""
    root = private_path(destination)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.mkdir(mode=0o700)  # Exclusive: existing user files are never replaced.
    try:
        snapshot = root / 'snapshot.sqlite3'
        store.export(snapshot)
        with contextlib.closing(sqlite3.connect(snapshot.as_uri()+'?mode=ro', uri=True)) as db:
            validate_schema(db, full=True)
        manifest = {'format': 1, 'schema': SCHEMA, 'snapshot': snapshot.name, 'created_at': now(),
                    'sha256': file_sha(snapshot), 'bytes': snapshot.stat().st_size, 'encrypted': False}
        manifest_path = root / 'recovery.json'
        with manifest_path.open('x', encoding='utf-8') as stream:
            stream.write(canonical(manifest))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(manifest_path, 0o600)
        return {'exported': True, 'verified': True, 'sha256': manifest['sha256'], 'bytes': manifest['bytes'],
                'encrypted': False, 'durability': 'local snapshot only; external persistence requires a verified host receipt'}
    except Exception:
        # Only this newly-created directory is removed; never a pre-existing user directory.
        shutil.rmtree(root)
        raise

def person_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Z][A-Z0-9_-]{0,31}', value):
        raise Error('invalid stable person ID')
    return value

def expected_version(value):
    if type(value) is not int or value<0:
        raise Error('nonnegative expected version required')
    return value

def validate_schema(db, full=False):
    global _SCHEMA_SIGNATURE
    if db.execute('PRAGMA user_version').fetchone()[0]!=SCHEMA:
        raise Error('unsupported schema; migrate explicitly')
    objects=db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    def signature(rows):return sorted((r[0],r[1],' '.join((r[2] or '').split()).casefold()) for r in rows)
    if _SCHEMA_SIGNATURE is None:
        reference=object.__new__(Store)
        reference.db=sqlite3.connect(':memory:',isolation_level=None)
        try:
            reference._schema()
            _SCHEMA_SIGNATURE=signature(reference.db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall())
        finally:reference.db.close()
    if signature(objects)!=_SCHEMA_SIGNATURE:raise Error('schema constraints or indexes differ from this version')
    tables={r[1] for r in objects if r[0]=='table'}
    if tables!=set(REQUIRED) or any(r[0] in {'trigger','view'} or 'VIRTUAL' in (r[2] or '').upper() for r in objects):
        raise Error('invalid private schema')
    for table,columns in REQUIRED.items():
        if {r[1] for r in db.execute('PRAGMA table_info('+table+')')}!=columns:
            raise Error('incompatible private schema')
    if full and (db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchall()):
        raise Error('private integrity check failed')
    if full:
        voice_key(db)
        active=db.execute('SELECT version FROM core_active WHERE singleton=1').fetchall()
        if len(active)!=1 or not db.execute('SELECT 1 FROM core_versions WHERE version=?',(active[0][0],)).fetchone():
            raise Error('core initialization incomplete')
        expected_fks={'aliases':{'people'},'sources':{'people'},'claims':{'people'},'claim_sources':{'claims','sources'},'core_rules':{'core_versions'}}
        for table,parents in expected_fks.items():
            if {r[2] for r in db.execute('PRAGMA foreign_key_list('+table+')')}!=parents:
                raise Error('foreign key schema invalid')

def text(value, limit=4096):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\x00' in value:
        raise Error('invalid or excessive text')
    return value.strip()

def validate_configuration(data, *, scope=None):
    if not isinstance(data,dict) or set(data)-CONFIG_KEYS:raise Error('unsupported configuration field')
    for key,value in data.items():
        if key in STYLE_DEFAULTS:
            if scope != 'global' or type(value) is not bool:
                raise Error('style learning switches require booleans in global configuration')
        elif key == 'style_tuning':
            if scope in (None, 'global', 'SELF'):
                raise Error('style_tuning is only allowed in an individual person configuration')
            if not isinstance(value, dict) or set(value) - STYLE_FIELDS.keys():
                raise Error('invalid style tuning fields')
            for description in value.values():
                text(description, STYLE_DESCRIPTION_LIMIT)
        elif key.startswith('extension_'):
            if type(value) is not bool:raise Error('extension flags require booleans')
        elif key=='max_chars':
            if type(value) is not int or not 1<=value<=2000:raise Error('invalid reply length')
        elif key=='avoid':
            if not isinstance(value,list) or len(value)>32 or any(not isinstance(x,str) or not x or len(x)>80 for x in value):raise Error('invalid avoid list')
        else:text(value,500)
    if data.get('extension_auto_lowrisk') is True:raise Error('automatic activation is not available; confirm each reviewed branch')
    if 'output_mode' in data and data['output_mode'] not in {'reply','analysis','review'}:raise Error('invalid output mode')
    return data

S2_CHECK = 'migration:style-s2-v1'


class StorageBusy(Error, sqlite3.OperationalError):
    """Expose a retryable CLI error while retaining SQLite caller compatibility."""


def check_busy(exc):
    # Python 3.10 lacks sqlite_errorcode.
    if (getattr(exc, 'sqlite_errorcode', 0) & 255 in (5, 6)
            or 'locked' in str(exc).lower() or 'busy' in str(exc).lower()):
        raise StorageBusy('storage is busy; retry after the other transaction finishes') from exc


class Store:
    def __init__(self, root, create=False, *, read_only=False):
        if create and read_only:
            raise Error('read-only storage cannot be created')
        self.root = private_path(root)
        self.path = self.root / 'social-reply.sqlite3'
        self.reads = 0
        self.bytes_loaded = 0
        if create:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not create and not self.path.is_file():
            raise Error('private storage unavailable; nothing was loaded')
        if self.path.is_symlink():
            raise Error('symlink database rejected')
        existed=self.path.exists()
        try:
            target = self.path.as_uri() + '?mode=ro' if read_only else self.path
            self.db = sqlite3.connect(target, uri=read_only, timeout=2, isolation_level=None)
            self.db.row_factory = sqlite3.Row
            if existed:validate_schema(self.db)
            self.db.execute('PRAGMA foreign_keys=ON')
            if not read_only:
                self.db.execute('PRAGMA secure_delete=ON')
                self.db.execute('PRAGMA journal_mode=DELETE')
            if create and not existed:
                self._schema()
                os.chmod(self.path, 0o600)
            version = self.db.execute('PRAGMA user_version').fetchone()[0]
            if version != SCHEMA:
                raise Error('unsupported schema; restore or migrate explicitly')
            self.db.set_trace_callback(self._trace)
            if not read_only and not self.revision(S2_CHECK):
                self._check_s2_once()
        except sqlite3.DatabaseError as exc:
            if hasattr(self,'db'):self.db.close()
            check_busy(exc)
            raise Error('storage is corrupt or inaccessible; restore an explicit export') from exc
        except (Error, OSError):
            if hasattr(self,'db'):self.db.close()
            raise

    def _check_s2_once(self):
        # Commit the marker with the demotions, never on a failed open.
        from .memory import Memory
        from .voice import sample_stats, style_ready
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if not self.revision(S2_CHECK):
                memory = Memory(self)
                active = [c for c in memory._style_claims(self.db) if c['status'] == 'active']
                if active:
                    samples = memory._style_samples(self.db)
                    for claim in active:
                        evidence = memory._style_evidence(self.db, samples, claim['id'])
                        if not style_ready(sample_stats(evidence)):
                            self.db.execute("UPDATE claims SET status='pending',confidence='low' WHERE id=?",
                                            (claim['id'],))
                            self.advance_revision('person:SELF')
                self.db.execute("INSERT INTO revisions(scope,value) VALUES(?,1)", (S2_CHECK,))
            self.db.execute('COMMIT')
        except Exception:
            if self.db.in_transaction:
                self.db.execute('ROLLBACK')
            raise

    def _schema(self):
        self.db.executescript('''
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS people(id TEXT PRIMARY KEY, aliases TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS aliases(alias TEXT NOT NULL, person_id TEXT REFERENCES people(id) ON DELETE CASCADE,
          PRIMARY KEY(alias,person_id));
        CREATE TABLE IF NOT EXISTS tombstones(id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS revisions(scope TEXT PRIMARY KEY, value INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, person_id TEXT REFERENCES people(id) ON DELETE CASCADE,
          kind TEXT NOT NULL, content TEXT NOT NULL, digest TEXT NOT NULL, event_group TEXT NOT NULL,
          sent INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS source_dedup ON sources(COALESCE(person_id,''),kind,digest);
        CREATE INDEX IF NOT EXISTS source_person ON sources(person_id);
        CREATE TABLE IF NOT EXISTS claims(id TEXT PRIMARY KEY, person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
          content TEXT NOT NULL, evidence_type TEXT NOT NULL, confidence TEXT NOT NULL, status TEXT NOT NULL,
          reason TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(person_id,content));
        CREATE INDEX IF NOT EXISTS claim_person ON claims(person_id,status);
        CREATE TABLE IF NOT EXISTS claim_sources(claim_id TEXT REFERENCES claims(id) ON DELETE CASCADE,
          source_id TEXT REFERENCES sources(id) ON DELETE CASCADE, PRIMARY KEY(claim_id,source_id));
        CREATE INDEX IF NOT EXISTS by_source ON claim_sources(source_id);
        CREATE TABLE IF NOT EXISTS config(scope TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS core_versions(version INTEGER PRIMARY KEY, reason TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS core_rules(version INTEGER REFERENCES core_versions(version) ON DELETE CASCADE,
          id TEXT NOT NULL, topic TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(version,id));
        CREATE INDEX IF NOT EXISTS core_topic ON core_rules(version,topic,id);
        CREATE TABLE IF NOT EXISTS core_active(singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS theory_proposals(id TEXT PRIMARY KEY, data TEXT NOT NULL, state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS extensions(id TEXT PRIMARY KEY, scope TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'proposed');
        CREATE INDEX IF NOT EXISTS extension_scope ON extensions(scope,state);
        CREATE TABLE IF NOT EXISTS extension_history(id TEXT NOT NULL, version INTEGER NOT NULL, scope TEXT NOT NULL,
          data TEXT NOT NULL, PRIMARY KEY(id,version));
        CREATE TABLE IF NOT EXISTS cache(person_id TEXT NOT NULL, topic TEXT NOT NULL, fingerprint TEXT NOT NULL,
          payload TEXT NOT NULL, PRIMARY KEY(person_id,topic));
        PRAGMA user_version=2;
        COMMIT;
        ''')

    def close(self):
        self.db.close()

    def _trace(self, statement):
        if statement.lstrip().upper().startswith(('SELECT','WITH')):
            self.reads += 1

    def query(self, sql, args=()):
        try:
            rows = self.db.execute(sql, args).fetchall()
        except sqlite3.DatabaseError as exc:
            check_busy(exc)
            raise Error('private read failed') from exc
        self.bytes_loaded += sum(len(canonical(dict(r)).encode('utf-8')) for r in rows)
        return [dict(row) for row in rows]

    def revision(self, scope):
        row = self.db.execute('SELECT value FROM revisions WHERE scope=?', (scope,)).fetchone()
        return row[0] if row else 0

    @contextlib.contextmanager
    def write(self, scope, expected=None):
        try:
            self.db.execute('BEGIN IMMEDIATE')
            if expected is not None and self.revision(scope) != expected:
                raise Conflict('version changed; reread and merge')
            yield self.db
            self.advance_revision(scope)
            self.db.execute('COMMIT')
        except Exception as exc:
            if self.db.in_transaction:
                self.db.execute('ROLLBACK')
            if isinstance(exc, sqlite3.DatabaseError):
                check_busy(exc)
            raise

    def advance_revision(self, scope):
        """Record another affected scope inside the active write transaction."""
        self.db.execute('INSERT INTO revisions VALUES(?,1) ON CONFLICT(scope) DO UPDATE SET value=value+1', (scope,))
        affected = scope.split(':', 1)[-1]
        if affected == 'SELF' or scope in {'core', 'config:global', 'extension:global'}:
            self.db.execute('DELETE FROM cache')
        elif scope.startswith(('person:', 'config:', 'extension:')) and affected != 'global':
            self.db.execute('DELETE FROM cache WHERE person_id=?', (affected,))

    def get_config(self, scope):
        if not isinstance(scope, str):
            raise Error('invalid configuration scope')
        rows = self.query('SELECT data FROM config WHERE scope=?', (scope,))
        return json.loads(rows[0]['data']) if rows else {}

    def configure(self, scope, data, expected):
        expected_version(expected)
        if scope != 'global':
            person_id(scope)
        validate_configuration(data, scope=scope)
        revision_scope = 'config:' + scope
        with self.write(revision_scope, expected) as db:
            if scope != 'global' and not db.execute('SELECT 1 FROM people WHERE id=?', (scope,)).fetchone():
                raise Error('unknown configuration person')
            merged = self.patch_configuration(db, scope, data)
        return {'revision': self.revision(revision_scope), 'config': merged}

    @staticmethod
    def patch_configuration(db, scope, data):
        row = db.execute('SELECT data FROM config WHERE scope=?', (scope,)).fetchone()
        previous = json.loads(row[0]) if row else {}
        merged = dict(previous, **data)
        if 'style_tuning' in data:
            descriptions = {}
            for claim in db.execute(
                "SELECT content FROM claims WHERE person_id='SELF' AND reason=?", (STYLE_REASON,),
            ):
                heading, _, description = claim[0].partition(']')
                descriptions[heading] = description.strip()
            deltas = {key: ' '.join(value.split()) for key, value in data['style_tuning'].items()}
            merged['style_tuning'] = {key: value for key, value in deltas.items()
                                     if value != descriptions.get(f'[风格:{STYLE_FIELDS[key]}')}
        if merged != previous:
            db.execute('INSERT INTO config VALUES(?,?) ON CONFLICT(scope) DO UPDATE SET data=excluded.data',
                       (scope, canonical(merged)))
        return merged

    def export(self, destination):
        target = private_path(destination)
        if target.exists():
            raise Error('export target exists; choose a new filename')
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix='.sr-export-', dir=target.parent)
        os.close(handle)
        try:
            with contextlib.closing(sqlite3.connect(temporary)) as copy:
                # sqlite3.backup otherwise retries BUSY/LOCKED indefinitely.
                def progress(status, remaining, total):
                    if status & 255 in (5, 6):
                        raise StorageBusy('storage is busy; retry after the other transaction finishes')
                self.db.backup(copy, progress=progress)
                voice_key(copy)
                copy.execute('PRAGMA secure_delete=ON')
                with copy:
                    copy.execute('DELETE FROM cache')
                if copy.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise Error('export integrity failure')
            os.chmod(temporary, 0o600)
            os.link(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return {'exported': True, 'sha256': file_sha(target), 'bytes': target.stat().st_size,
                'scope': 'all effective private data and retained local histories; unencrypted'}

def _archive_member_path(name):
    path = PurePosixPath(name)
    if (not path.parts or name.startswith('/') or '\\' in name or ':' in name or
        any(ord(c) < 32 or unicodedata.category(c) == 'Cf' for c in name) or
        any(p == '..' or p.endswith((' ', '.')) or
            re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', p) for p in path.parts)):
        raise Error('unsafe archive member')
    return path

def safe_extract(archive, destination, max_total=4*1024**3, max_file=256*1024**2, max_entries=2048, max_ratio=200):
    target = private_path(destination)
    if target.exists():
        raise Error('extraction destination must not exist')
    target.parent.mkdir(parents=True, exist_ok=True)
    seen, total = set(), 0
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        if len(entries) > max_entries:
            raise Error('archive entry limit exceeded')
        validated = []
        for item in entries:
            path = _archive_member_path(item.filename)
            # zipfile can normalize separators or use the Unicode Path extra field.
            if item.orig_filename != item.filename:
                _archive_member_path(item.orig_filename)
            mode = item.external_attr >> 16
            if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR} or item.flag_bits & 1:
                raise Error('unsafe archive member')
            key = unicodedata.normalize('NFC', path.as_posix()).casefold()
            if key in seen:
                raise Error('duplicate archive destination')
            seen.add(key)
            total += item.file_size
            if item.file_size > max_file or total > max_total or item.file_size/max(1,item.compress_size) > max_ratio:
                raise Error('archive expansion limit exceeded')
            validated.append((item, path))
        staging = Path(tempfile.mkdtemp(prefix='.sr-extract-', dir=target.parent))
        try:
            actual = 0
            for item, path in validated:
                out = staging.joinpath(*path.parts)
                if item.is_dir():
                    out.mkdir(parents=True, exist_ok=True)
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with z.open(item) as inp, out.open('xb') as stream:
                    for block in iter(lambda: inp.read(1024*1024), b''):
                        actual += len(block)
                        written += len(block)
                        if written > max_file or actual > max_total:
                            raise Error('stream expansion limit exceeded')
                        stream.write(block)
                os.chmod(out, 0o600)
            os.replace(staging, target)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    return {'entries': len(entries), 'uncompressed_bytes': total}
