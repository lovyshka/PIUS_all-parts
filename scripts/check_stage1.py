"""Проверка комплекта этапа 1. Запуск из любого каталога на Python 3."""
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'specs/001-sales/spec.md'
PLAN = 'specs/001-sales/plan.md'
TASKS = 'specs/001-sales/tasks.md'
TRACE = 'specs/001-sales/traceability.md'
MODULES = ['Доступ', 'Ввод', 'Проверка', 'Остатки', 'Спрос',
           'Заказы', 'Приоритет', 'Документы', 'Отчеты']
TEMPLATES = {'Общее', 'Опция', 'Ошибка', 'Событие', 'Состояние'}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def coverage(actual, prefix, count):
    expected = Counter(f'{prefix}{i:02}' for i in range(1, count + 1))
    found = Counter(actual)
    check(found == expected, f'{prefix}: отсутствуют {list(expected - found)}, '
          f'лишние или повторные {list(found - expected)}')


def rows(doc, prefix, count, width):
    result = []
    for line in doc.splitlines():
        if not re.match(r'^\s*\|\s*' + prefix + r'\d', line):
            continue
        row = [v.strip() for v in line.strip().strip('|').split('|')]
        check(len(row) == width and all(row), f'Некорректная строка {line}')
        result.append(row)
    coverage([r[0] for r in result], prefix, count)
    return {r[0]: r[1:] for r in result}


def activity(name, svg, edges):
    nodes = {
        group.findtext('{*}title'): ' '.join(
            ' '.join(t.text.split()) for t in group.findall('{*}text'))
        for group in svg.findall('.//{*}g[@class="node"]')
    }
    text = ' '.join(nodes.values())
    check(not re.search(r'\bP\d+\b|[Ёё—–]', text), f'{name}: проверьте подписи')
    _, _, w, h = map(float, svg.attrib['viewBox'].split())
    size = min(float(t.attrib['font-size']) for t in svg.findall('.//{*}text'))
    check(w < h and 165 * h / w <= 230 and size * 165 * 72 / (25.4 * w) >= 9,
          f'{name}: размер или шрифт не подходит для А4')

    # Допустимые пути для полной доступности, частичного и полного отказа.
    if name == 'as-is':
        prefix = 'start request input stock all '
        success = 'merge order priority docs send delivery received finish'
        paths = [prefix + success, prefix + 'missing any ' + success,
                 prefix + 'missing any refused stop']
    else:
        prefix = 'start request input parse stock summary confirm record any '
        # Если доступны все позиции, действие record не создает записей.
        paths = [prefix + 'order priority notify send delivery received finish',
                 prefix + 'refused stop']
    expected = set()
    for path in paths:
        steps = path.split()
        expected.update(zip(steps, steps[1:]))
    check(edges == Counter(expected), f'{name}: нарушен путь заказа или отказа')
    check(nodes.get('anyYes') == 'Да' and nodes.get('anyNo', '').startswith('Нет'),
          f'{name}: проверьте условия отгрузки')
    if name == 'as-is':
        check(nodes.get('allYes') == 'Да' and nodes.get('allNo') == 'Нет',
              'AS-IS: проверьте условия наличия')
    return set(nodes.values())


def diagrams():
    base = ROOT / 'diagrams'
    stages = {'as-is': 'stage1', 'to-be': 'stage1',
              'context': 'stage2', 'containers': 'stage2',
              'er': 'stage2', 'functional': 'stage2', 'deployment': 'stage2'}
    files = {base / 'sources' / f'{name}.dot' for name in stages}
    files.update(base / stage / f'{name}.svg' for name, stage in stages.items())
    actual = {p for p in base.rglob('*') if p.is_file() and not p.name.startswith('.')}
    check(actual == files, f'Проверьте состав diagrams: {actual ^ files}')
    for name, stage in stages.items():
        dot = (base / 'sources' / f'{name}.dot').read_text(encoding='utf-8')
        svg = ET.parse(base / stage / f'{name}.svg').getroot()
        check('digraph' in dot and svg.tag.endswith('}svg'), name)
        # В исходниках с фиксированными координатами каждая дуга задана явно.
        edges = Counter(re.findall(r'(\w+)\s*->\s*(\w+)', dot))
        rendered = Counter()
        for edge in svg.findall('.//{*}g[@class="edge"]'):
            title = edge.findtext('{*}title', '')
            check(edge.find('{*}polygon') is not None, f'{name}: нет стрелки {title}')
            rendered[tuple(title.split('->'))] += 1
        check(edges and edges == rendered, f'{name}: переходы DOT и SVG различаются')
        labels = Counter(" ".join(line.split()) for label in re.findall(r'label="([^"]*)"', dot)
                         for line in label.split(r'\n') if line.strip())
        texts = Counter(" ".join((item.text or '').split()) for item in svg.findall('.//{*}text'))
        check(labels == texts, f'{name}: подписи DOT и SVG различаются')

        if stage == 'stage1':
            actions = activity(name, svg, edges)
            if name == 'to-be':
                target_actions = actions
    return target_actions


def operation_map(doc, spec, matrix, actions):
    mapping = rows(doc, 'P', 9, 3)
    for code, (description, refs) in mapping.items():
        check(code in spec, f'{code}: нет описания в спецификации')
        required = {e for e, row in matrix.items() if row[0] == code}
        check(Counter(refs.split(', ')) == Counter(required),
              f'{code}: требования не совпадают с матрицей')
        if code in ('P01', 'P09'):
            check(description.startswith('Только в тексте.'), f'{code}: нет описания')
        else:
            for label in description.split(' / '):
                check(label in actions, f'{code}: нет действия «{label}» в TO-BE')


def main():
    docs = {}
    stage2 = ['docs/stage2/' + name + '.md' for name in
              ('demo', 'architecture', 'integrations', 'harness', 'alternatives', 'threat-model')]
    for name in ('README.md', 'constitution.md', SPEC, TRACE, PLAN, TASKS, 'logs/ai-log.md', *stage2):
        path = ROOT / name
        doc = docs[name] = path.read_text(encoding='utf-8')
        check(doc.strip(), f'Пустой файл {name}')
        for link in re.findall(r'\]\(([^)]+)\)', doc):
            if not re.match(r'\w+:|#', link):
                target = (path.parent / link.split('#')[0]).resolve()
                check(ROOT in target.parents and target.is_file(), f'{name}: {link}')

    actions = diagrams()
    rows(docs['constitution.md'], 'C', 7, 2)
    spec = docs[SPEC]
    rows(spec, 'N', 5, 4)
    rows(spec, 'K', 6, 4)
    req = rows(spec, 'E', 18, 5)
    coverage([r[2] for r in req.values()], 'AC', 18)
    check({r[0] for r in req.values()} == TEMPLATES, 'Нужны пять шаблонов EARS')
    stories = rows(spec, 'US', 9, 6)
    pairs = []
    for uid, (story, _, _, _, refs) in stories.items():
        check(re.match(r'Как .+ хочу .+ чтобы .+', story), uid)
        pairs.extend((ref.strip(), uid) for ref in refs.split(','))
    coverage([e for e, _ in pairs], 'E', 18)
    owners = dict(pairs)
    matrix = rows(docs[TRACE], 'E', 18, 6)
    tasks = re.findall(r'^- \[[ x]\] (T\d{2})\. (.+)$', docs[TASKS], re.M)
    coverage([code for code, _ in tasks], 'T', 8)
    links = [(e, t) for t, line in tasks[:6] for e in re.findall(r'\bE\d{2}\b', line)]
    coverage([e for e, _ in links], 'E', 18)
    task_by_requirement = dict(links)
    check(set(req) <= set(re.findall(r'\bE\d{2}\b', docs[PLAN])), 'Неполный план')
    operations = [1, 2, 2, 3, 3, 4, 4, 5, 6, 7, 8, 9, 9, 9, 9, 6, 6, 7]
    for i, p in enumerate(operations, 1):
        e = f'E{i:02}'
        ac = f'AC{i:02}'
        check(req[e][2] == ac, f'{e}: ожидается {ac}')
        expected = [f'P{p:02}', MODULES[p - 1], ac, owners[e], task_by_requirement[e]]
        check(matrix[e] == expected, f'{e}: ожидается {expected}')
    operation_map(docs[TRACE], spec, matrix, actions)
    print('Этап 1: план, 8 задач, диаграммы, ссылки, 6 KPI, 5 шаблонов и 18 связей проверены.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ET.ParseError) as error:
        sys.exit(f'Ошибка этапа 1: {error}')
