"""Reproducible A/10x/100x local context benchmark, never model latency."""
import argparse
from contextlib import closing
import json
import math
import platform
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode=True
from sr.integrity import Store, canonical, now, sha
from sr.memory import Memory
from sr.knowledge import Knowledge

ROOT=Path(__file__).resolve().parents[1]

def percentile(values,q):
    return sorted(values)[max(0,math.ceil(q*len(values))-1)]

def dataset(root,scale):
    with closing(Store(root,create=True)) as store:
        Knowledge(store).initialize();m=Memory(store)
        m.person('SELF',[]);m.person('PERSON_A',['示例'])
        sid=m.source('PERSON_A','chat','明确喜欢散步')['source_id']
        m.claim('PERSON_A','喜欢散步',[sid],'statement','high','preference',store.revision('person:PERSON_A'))
        stamp=now()
        # Bulk fixture creation is outside the timed path. Only irrelevant data grows.
        with store.write('fixture') as db:
            for i in range(20*scale):
                pid='OTHER_'+str(i);db.execute('INSERT INTO people VALUES(?,?)',(pid,'[]'))
                for j in range(5):
                    value='无关资料'+str(i)+'_'+str(j)
                    db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?,?)',('F'+str(i)+'_'+str(j),pid,'document',value,sha(value),sha(value),1,stamp))
                rule={'id':'UNRELATED_'+str(i),'topic':'review','content':'无关复盘参考'+str(i),'conditions':'仅复盘','limits':'示例','source_refs':['builtin:V01']}
                db.execute('INSERT INTO core_rules VALUES(?,?,?,?)',(1,rule['id'],'review',canonical(rule)))

CONTEXT = {'identifier': 'PERSON_A', 'topic': 'daily'}
DB_NAME = 'social-reply.sqlite3'
STYLE_DESCRIPTION = '合成描述：短句表达'
SCALES = (1, 10, 100)
STYLE_COUNTS = (5, 50, 500)

# This runs in a separate process only for diagnostic samples. The release
# threshold always uses the native, uninstrumented CLI.
OBSERVE = r"""
import json, os, runpy, sqlite3, sys, time
entry, launched, *arguments = sys.argv[1:]
entry_path = os.path.normcase(os.path.normpath(entry))
elapsed = {}
reads = {'open': 0, 'dispatch': 0}
statements = dict.fromkeys(reads, 0)
stage = None
starts = {}

class Connection(sqlite3.Connection):
    def set_trace_callback(self, native):
        def count(statement):
            if stage in statements:
                statements[stage] += 1
                if statement.lstrip().upper().startswith(('SELECT', 'WITH')):
                    reads[stage] += 1
            if native:
                native(statement)
        super().set_trace_callback(count)

connect_native = sqlite3.connect
def connect(*args, **kwargs):
    connection = connect_native(*args, factory=Connection, **kwargs)
    connection.set_trace_callback(None)
    return connection
sqlite3.connect = connect

def profile(frame, event, _):
    global stage
    name, source = frame.f_code.co_name, frame.f_code.co_filename
    phase = None
    is_entry = name in {'<module>', 'dispatch'} and os.path.normcase(os.path.normpath(source)) == entry_path
    if name == '<module>' and is_entry and event == 'call':
        elapsed['startup_ms'] = (time.perf_counter_ns() - int(launched)) / 1e6
    elif name == '__init__' and type(frame.f_locals.get('self')).__name__ == 'Store':
        phase = 'open'
    elif name == 'dispatch' and is_entry:
        phase = 'dispatch'
    if phase is not None:
        if event == 'call':
            stage = phase
            starts[phase] = time.perf_counter_ns()
        elif event == 'return':
            elapsed[phase + '_ms'] = (time.perf_counter_ns() - starts[phase]) / 1e6
            stage = None

sys.argv = [entry, *arguments]
sys.path.insert(0, entry.rsplit('/', 1)[0])
sys.setprofile(profile)
try:
    runpy.run_path(entry, run_name='__main__')
finally:
    sys.setprofile(None)
    print(json.dumps(dict(elapsed=elapsed, reads=reads, statements=statements)), file=sys.stderr)
"""


def style_fixture(root, count):
    dataset(root, 1)
    with closing(Store(root)) as store, store.write('person:SELF') as db:
        memory = Memory(store)
        samples = {}
        for topic in range(2):
            group = f'fixture-style-{topic}'
            messages = [{'line': i, 'chat_id': group, 'kind': 'own', 'text': f'合成原话{topic}-{i}'}
                        for i in range((count + 1 - topic) // 2)]
            chat = canonical({'bubbles': [dict(speaker='我', text=m['text']) for m in messages]})
            parent = memory._insert_source(db, 'PERSON_A', 'chat', chat, 'bubbles:' + sha(chat), group)
            sample = dict(chat_source_id=parent, person_id='PERSON_A', messages=messages)
            source = memory._insert_source(db, 'SELF', 'style-sample', canonical(sample), sha(parent), group)
            samples[source] = dict(sample, event_group=group)
        first, second = samples
        operations = memory._style_ops([{'content': f'[风格:句长] {STYLE_DESCRIPTION}', 'source_refs': [second]}])
        memory._write_style_ops(db, operations, first, samples)
        memory._refresh_style_claims(db, samples)
        assert db.execute("SELECT status FROM claims WHERE person_id='SELF'").fetchone()[0] == 'active'


def history_fixture(root):
    dataset(root, 1)
    with closing(Store(root)) as store, store.write('person:PERSON_A') as db:
        memory = Memory(store)
        for number in range(1, 2001):
            group = f'fixture-history-{number}'
            chat = canonical({'bubbles': [dict(speaker='我', text=f'合成关闭期话语{number}', chat_id=group)]})
            source = memory._insert_source(db, 'PERSON_A', 'chat', chat, 'bubbles:' + sha(chat), group)
            memory._mark_learning_off(db, 'PERSON_A', source, force=True)
            delivery = dict(replies=[f'合成建议{number}'], cards=['V01'], reply_cards=[['V01']], topic='daily')
            suggestion = canonical(dict(chat_source_id=source, event_group=group, round=number, versions=[delivery]))
            memory._insert_source(db, 'PERSON_A', 'suggestion', suggestion, sha(group), group, sent=False)
        for kind in ('style-off', 'suggestion'):
            assert db.execute("SELECT COUNT(*) FROM sources WHERE person_id='PERSON_A' AND kind=?",
                              (kind,)).fetchone()[0] == 2000
        group = 'fixture-fresh'
        # One fresh line goes through the full path; one reappearing off-period line must still stay excluded.
        words = ['新的合成回复，晚点到', '合成关闭期话语2000']
        chat = canonical({'bubbles': [dict(speaker='我', text=value, chat_id=group) for value in words]})
        source = memory._insert_source(db, 'PERSON_A', 'chat', chat, 'bubbles:' + sha(chat), group)
        return {'chat_source_id': source, 'messages': words,
                'groups': [{'bubbles': [1, 2], 'adoption': 'own'}]}


def invoke(checkout, root, command, request, observed=False):
    entry = (checkout / 'scripts/social_reply.py').as_posix()
    arguments = ['--data', str(root), command]
    payload = canonical(request)
    start = time.perf_counter_ns()
    if observed:
        argv = [sys.executable, '-B', '-c', OBSERVE, entry, str(start), *arguments]
    else:
        argv = [sys.executable, '-B', entry, *arguments]
    proc = subprocess.run(argv, input=payload, capture_output=True, encoding='utf-8', check=True)
    end = time.perf_counter_ns()
    reply = json.loads(proc.stdout)
    if reply['status'] != 'succeeded':
        raise RuntimeError(f"benchmark CLI did not complete {command}")
    evidence = json.loads(proc.stderr.splitlines()[-1]) if observed else None
    if observed and set(evidence['elapsed']) != {'startup_ms', 'open_ms', 'dispatch_ms'}:
        raise RuntimeError(f"benchmark could not observe all {command} phases")
    return (end - start) / 1e6, reply['result'], evidence


def execute(root, checkout=ROOT):
    elapsed, result, _ = invoke(checkout, root, 'context', CONTEXT)
    check_context(result, 'plain', 0)
    return elapsed, result


def check_context(result, scenario, count):
    assert result['path'] == 'FAST' and result['person_id'] == 'PERSON_A'
    assert result['profile']['claims'][0]['content'] == '喜欢散步'
    assert len(result['theory']) <= 32
    assert '无关资料' not in canonical(result)
    if scenario == 'style':
        assert result['voice_style']['global']['length'] == STYLE_DESCRIPTION
        assert result['voice_style']['samples'] == {'chats': 2, 'messages': count}


def trial(checkout, root, fixture, scenario, count, states, request, observed=False):
    if scenario == 'history-style-update':
        shutil.copyfile(fixture / DB_NAME, root / DB_NAME)
        elapsed, result, phases = invoke(checkout, root, 'style-update', request, observed)
        assert result['samples'] == {'chats': 1, 'messages': 1}
        assert any(item['kind'] == 'learning_was_off' for item in result['messages'])
        return {'write': {'process_ms': elapsed, 'observed': phases}}

    with closing(sqlite3.connect(root / DB_NAME)) as db, db:
        db.execute('DELETE FROM cache')
    measurements = {}
    # Warm-only retests still prime the context with an unmeasured cold process.
    for state in ('cold', 'warm'):
        if state == 'warm' and state not in states:
            continue
        elapsed, result, phases = invoke(checkout, root, 'context', CONTEXT, observed and state in states)
        check_context(result, scenario, count)
        assert bool(result['cache_hit']) == (state == 'warm')
        if state in states:
            diagnostics = result['diagnostics']
            measurements[state] = {
                'process_ms': elapsed, 'context_reads': diagnostics['sql_reads'],
                'open_ms': diagnostics['data_open_ms'], 'generation_ms': diagnostics['context_prepare_ms'],
                'observed': phases,
            }
    return measurements


def batches(checkouts, roots, fixture, scenario, count, states, request, samples, seed, observed=False):
    rng = random.Random(seed)
    sequence = []
    outcomes = [{state: [] for state in states} for _ in checkouts]
    for _ in range(samples):
        order = list(range(len(checkouts)))
        rng.shuffle(order)
        sequence.append(order)
        for n in order:
            sample = trial(checkouts[n], roots[n], fixture, scenario, count, states, request, observed)
            for state in states:
                outcomes[n][state].append(sample[state])
    return {'seed': seed, 'order': sequence, 'versions': outcomes}


def summarize(batch, states):
    return [{state: {
        'median_ms': statistics.median(point['process_ms'] for point in row[state]),
        'p95_ms': percentile([point['process_ms'] for point in row[state]], .95),
        'max_context_reads': max((point['context_reads'] for point in row[state]
                                  if 'context_reads' in point), default=None),
    } for state in states} for row in batch['versions']]


def delta(summary, state):
    before, after = (version[state]['median_ms'] for version in summary)
    return 100 * (after / before - 1)


def run(samples, checkouts=(ROOT,), seed=41027, observations=2, legacy_reference=False, history=False):
    specs = [(f'plain-{scale}x', 'plain', scale) for scale in SCALES]
    unavailable = []
    if legacy_reference:
        unavailable = ['style-5', 'style-50', 'style-500', 'history-2000-context', 'history-2000-style-update']
    else:
        specs.extend((f'style-{count}', 'style', count) for count in STYLE_COUNTS)
    if history:
        specs.extend((('history-2000-context', 'history-context', 2000),
                      ('history-2000-style-update', 'history-style-update', 2000)))
    paired = len(checkouts) == 2
    gated = paired and not legacy_reference
    rows, alerts, stop = [], [], []
    with tempfile.TemporaryDirectory(prefix='social-reply-bench-') as temporary:
        root = Path(temporary).resolve()
        for index, (name, scenario, count) in enumerate(specs):
            work = root / name
            fixture = work / 'template'
            request = None
            if scenario == 'plain':
                dataset(fixture, count)
            elif scenario == 'style':
                style_fixture(fixture, count)
            else:
                request = history_fixture(fixture)
            roots = [work / f'target-{n}' for n in range(len(checkouts))]
            for target in roots:
                shutil.copytree(fixture, target)
            states = ('write',) if scenario == 'history-style-update' else ('cold', 'warm')
            trial_seed = seed + index
            native = batches(checkouts, roots, fixture, scenario, count, states, request, samples, trial_seed)
            summary = summarize(native, states)
            row = {'name': name, 'summary': summary, 'native': native, 'retests': {}}
            if paired:
                row['delta_percent'] = {state: delta(summary, state) for state in states}
            if gated and scenario in {'plain', 'style'}:
                for state in states:
                    if delta(summary, state) > 10:
                        retry = batches(checkouts, roots, fixture, scenario, count, (state,), request, 31,
                                        trial_seed + 10000)
                        retry_summary = summarize(retry, (state,))
                        retry_delta = delta(retry_summary, state)
                        row['retests'][state] = {'native': retry, 'summary': retry_summary, 'delta_percent': retry_delta}
                        if retry_delta > 10:
                            stop.append({'case': name, 'state': state, 'reason': 'both native medians exceeded +10%'})
                    if summary[1][state]['max_context_reads'] > summary[0][state]['max_context_reads']:
                        stop.append({'case': name, 'state': state, 'reason': 'context SQL reads increased'})
            row['observed'] = batches(checkouts, roots, fixture, scenario, count, states, request,
                                      observations, trial_seed + 20000, observed=True)
            if gated and scenario in {'plain', 'style'}:
                before, after = row['observed']['versions']
                for state in states:
                    counts = [max(sample['observed']['reads']['open'] for sample in version[state])
                              for version in (before, after)]
                    if counts[1] > counts[0]:
                        stop.append({'case': name, 'state': state, 'reason': 'opening SQL reads increased'})
            rows.append(row)

    for n, checkout in enumerate(checkouts):
        for i, scale in enumerate(SCALES[1:], 1):
            if rows[i]['summary'][n]['warm']['p95_ms'] > 1.2 * rows[0]['summary'][n]['warm']['p95_ms']:
                alerts.append({'scale': scale, 'checkout': checkout.name,
                               'reason': 'warm helper p95 exceeded 20%; investigate environment and query counts, not a model-speed claim'})
    return {
        'environment': {'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version,
                        'system': platform.system(), 'machine': platform.machine()},
        'versions': [str(path) for path in checkouts], 'native_samples': samples, 'observer_samples': observations,
        'percentile_method': 'nearest rank',
        'measurement': 'native CLI process wall time for the threshold; separate observer estimates startup '
                       '(including observer setup), Store open and CLI dispatch, and counts per-phase SQL',
        'cold_warm': 'cold clears SQLite application context cache; warm uses a primed cache in a new process',
        'unavailable': unavailable, 'rows': rows, 'alerts': alerts, 'stop': stop,
        'unverified': ['actual host tool-read telemetry', 'host tokenizer and billable tokens',
                       'first effective model reply latency', 'complete model generation latency',
                       'broad model quality regression'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=int, default=30)
    parser.add_argument('--observations', type=int, default=2, help='separate observer samples per phase and version')
    parser.add_argument('--seed', type=int, default=41027)
    parser.add_argument('--compare', type=Path, nargs=2, metavar=('REFERENCE', 'CURRENT'))
    parser.add_argument('--legacy-reference', action='store_true', help='record common context cases without a gate')
    parser.add_argument('--history-2000', action='store_true', help='also measure the opt-in 2000-round scenarios')
    args = parser.parse_args()
    if not (5 <= args.samples <= 200 and 2 <= args.observations <= 200):
        parser.error('samples must be 5–200 and observations must be 2–200')
    if args.compare and args.samples < 15:
        parser.error('paired release comparisons require at least 15 samples per version')
    if args.legacy_reference and (not args.compare or args.history_2000):
        parser.error('legacy comparisons support only the common context cases')
    roots = tuple(path.resolve() for path in args.compare) if args.compare else (ROOT,)
    if any(not (path / 'scripts/social_reply.py').is_file() for path in roots):
        parser.error('each checkout must contain scripts/social_reply.py')
    result = run(args.samples, roots, args.seed, args.observations, args.legacy_reference, args.history_2000)
    print(canonical(result))
    return 1 if result['stop'] else 0


if __name__ == '__main__':
    sys.exit(main())
