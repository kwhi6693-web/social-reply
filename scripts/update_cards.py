"""Check the knowledge cards and rebuild the files derived from them (maintainers only)."""
import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from sr.integrity import Error, text as storable
from sr.knowledge import TOPIC_RULE_LIMIT, TOPICS

ROOT = Path(__file__).resolve().parents[1]
INDEX = 'references/kb-index.md'
RULES = 'assets/theory-core.json'
CARD_HEADING = re.compile(r'^## (V(?:0[1-9]|[1-9][0-9]))(?= |$)')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
REQUIRED = ('来源', '情境线索', '回复方向', '不要这样', '改写示范')
VOLUMES = TOPICS - {'general'}
CONDITIONS = '仅当本轮语境命中该情境时采用；明确拒绝与被攻击两种情况按委婉规则处理；本轮事实与边界优先。'
LIMITS = '一位讲解人的经验，不是科学研究；讲解人观点只作参考，以对方实际言行为准。'
COUNTS = {
    'README.zh-CN.md': r'(?<=\*\*有方法可依\*\*：)\d+(?= 张方法卡)',
    'README.zh-TW.md': r'(?<=\*\*有方法可依\*\*：)\d+(?= 張方法卡)',
    'README.md': r'(?<=\*\*Work from real methods:\*\* )\d+(?= method cards)',
}


def unfenced(text):
    """Yield lines outside fenced code blocks."""
    fence = None
    for line in text.splitlines():
        match = FENCE.match(line)
        if fence is None and match and not (match[1][0] == '`' and '`' in match[2]):
            fence = match[1]
        elif fence is None:
            yield line
        elif match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
            fence = None


def read_volumes(root, errors):
    """Return each card's volume, checking its required parts."""
    cards = {}
    for path in sorted((root / 'references/kb').glob('*.md')):
        found, current = {}, None
        for line in unfenced(path.read_text(encoding='utf-8')):
            heading = CARD_HEADING.match(line)
            if heading:
                current = heading[1]
                if current in cards or current in found:
                    errors.append(f'{current} 出现了不止一次')
                found[current] = set()
            elif line.startswith('## '):
                current = None
            elif current and (part := re.match(r'- \*\*(.+?)\*\*', line)):
                found[current].add(part[1])
        for card, parts in found.items():
            missing = [part for part in REQUIRED if part not in parts]
            if missing:
                errors.append(f'{card}（{path.name}）缺少：{"、".join(missing)}')
            cards.setdefault(card, path.stem)
    return cards


def read_index(root, errors):
    """Return each index row as (topic, direction)."""
    rows, topic = {}, None
    for line in (root / INDEX).read_text(encoding='utf-8').splitlines():
        if line.startswith('## '):
            heading = re.search(r'kb/([\w-]+)\.md', line)
            topic = heading[1] if heading else None
        elif re.match(r'\| *V\d', line):
            cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
            if len(cells) != 3 or not all(cells):
                errors.append(f'目录里 {cells[0]} 这一行要有编号、一句话方向和情境线索三格')
                continue
            if cells[0] in rows:
                errors.append(f'目录里 {cells[0]} 出现了不止一次')
            rows[cells[0]] = topic, cells[1]
    return rows


def expected_files(root=ROOT):
    """Return (errors, derived files). The volumes and the index are the only hand-written sources."""
    errors = []
    cards, rows = read_volumes(root, errors), read_index(root, errors)
    for card in sorted(cards.keys() - rows.keys()):
        errors.append(f'{card} 有完整卡片，但目录里没有')
    for card in sorted(rows.keys() - cards.keys()):
        errors.append(f'{card} 在目录里，但没有完整卡片')
    for card in sorted(cards.keys() & rows.keys()):
        if rows[card][0] != cards[card]:
            errors.append(f'{card} 的完整卡片在 {cards[card]}.md，目录却放在 {rows[card][0]}')
    for topic in sorted(set(cards.values())):
        count = list(cards.values()).count(topic)
        if count > TOPIC_RULE_LIMIT:
            errors.append(f'{topic}.md 有 {count} 张卡，一个分卷最多 {TOPIC_RULE_LIMIT} 张，请合并或换分卷')
        if topic not in VOLUMES:
            errors.append(f'{topic}.md 不是可用的分卷，卡片只能放在：' + '、'.join(f'{name}.md' for name in sorted(VOLUMES)))
    current = json.loads((root / RULES).read_text(encoding='utf-8'))
    for card in sorted(cards.keys() & set(current.get('retired_ids', []))):
        errors.append(f'{card} 已经停用过，请换一个没用过的编号。如果是误停用，先恢复 {RULES} 再运行')
    for path in (root / 'SKILL.md', *sorted((root / 'references').rglob('*.md'))):
        for card in sorted(set(re.findall(r'(?<![A-Za-z0-9])V\d\d(?!\d)', path.read_text(encoding='utf-8'))) - cards.keys()):
            errors.append(f'{path.name} 提到了不存在的 {card}')
    if errors:
        return errors, {}
    previous = {rule['id']: rule for rule in current['rules']}
    # Numbers are never reused: old suggestions and reactions still point to them.
    current['retired_ids'] = sorted({*current.get('retired_ids', []), *(previous.keys() - cards.keys())})
    current['rules'] = [{
        'id': card, 'topic': cards[card], 'content': rows[card][1],
        'conditions': previous.get(card, {}).get('conditions', CONDITIONS),
        'limits': previous.get(card, {}).get('limits', LIMITS),
        'source_refs': [f'builtin:{card}'],
    } for card in sorted(cards)]
    # init stores these fields, so reject here whatever it would reject.
    for rule in current['rules']:
        for field in ('content', 'conditions', 'limits'):
            try:
                storable(rule[field], 1200)
            except Error:
                errors.append(f'{rule["id"]} 的一句话方向太长，或含有不能保存的字符')
                break
    if errors:
        return errors, {}
    files = {RULES: json.dumps(current, ensure_ascii=False, indent=2) + '\n'}
    for name, pattern in COUNTS.items():
        files[name], found = re.subn(pattern, str(len(cards)), (root / name).read_text(encoding='utf-8'))
        if found != 1:
            errors.append(f'{name} 里没找到卡片数量那一句')
    return errors, {} if errors else files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='report problems without writing files')
    args = parser.parse_args()
    errors, files = expected_files()
    stale = [name for name, text in files.items() if (ROOT / name).read_text(encoding='utf-8') != text]
    if args.check and stale and not errors:
        errors = ['这些文件还没同步，请运行 python3 -B scripts/update_cards.py：' + '、'.join(stale)]
    if not errors and not args.check:
        for name in stale:
            (ROOT / name).write_text(files[name], encoding='utf-8', newline='\n')
    print(json.dumps({'status': 'failed' if errors else 'passed', 'problems': errors,
                      'updated': [] if errors or args.check else stale}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
