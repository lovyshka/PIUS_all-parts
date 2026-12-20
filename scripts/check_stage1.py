"""Проверка комплекта G1. Запуск из любого каталога на Python 3."""
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'specs/001-sales/spec.md'
TRACE = 'specs/001-sales/traceability.md'
MODULES = ['Доступ', 'Ввод', 'Проверка', 'Остатки', 'Спрос',
           'Заказы', 'Заказы', 'Документы', 'Отчеты']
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


def diagrams():
    for name in ('as-is', 'to-be', 'context', 'containers'):
        base = ROOT / 'diagrams' / name
        dot = base.with_suffix('.dot').read_text(encoding='utf-8')
        svg = ET.parse(base.with_suffix('.svg')).getroot()
        check('digraph' in dot and svg.tag.endswith('}svg'), name)
        if name == 'to-be':
            # Два узла P06 обозначают сверку и передачу одного заказа.
            expected = Counter(f'P{i:02}' for i in range(1, 10))
            expected['P06'] += 1
            for source in (dot, ' '.join(svg.itertext())):
                check(Counter(re.findall(r'\bP\d+\b', source)) == expected,
                      'Нарушен состав операций TO-BE')


def main():
    docs = {}
    for name in ('README.md', 'constitution.md', SPEC, TRACE, 'logs/ai-log.md'):
        path = ROOT / name
        doc = docs[name] = path.read_text(encoding='utf-8')
        check(doc.strip(), f'Пустой файл {name}')
        for link in re.findall(r'\]\(([^)]+)\)', doc):
            if not re.match(r'\w+:|#', link):
                target = (path.parent / link.split('#')[0]).resolve()
                check(ROOT in target.parents and target.is_file(), f'{name}: {link}')

    diagrams()
    rows(docs['constitution.md'], 'C', 6, 2)
    spec = docs[SPEC]
    rows(spec, 'N', 5, 4)
    rows(spec, 'K', 5, 4)
    req = rows(spec, 'E', 15, 5)
    coverage([r[2] for r in req.values()], 'AC', 15)
    check({r[0] for r in req.values()} == TEMPLATES, 'Нужны пять шаблонов EARS')
    stories = rows(spec, 'US', 7, 6)
    pairs = []
    for uid, (story, _, _, _, refs) in stories.items():
        check(re.match(r'Как .+ хочу .+ чтобы .+', story), uid)
        pairs.extend((ref.strip(), uid) for ref in refs.split(','))
    coverage([e for e, _ in pairs], 'E', 15)
    owners = dict(pairs)
    matrix = rows(docs[TRACE], 'E', 15, 5)
    for i, operation in enumerate('122334456789999', 1):
        e = f'E{i:02}'
        p = int(operation)
        ac = f'AC{i:02}'
        check(req[e][2] == ac, f'{e}: ожидается {ac}')
        expected = [f'P{p:02}', MODULES[p - 1], ac, owners[e]]
        check(matrix[e] == expected, f'{e}: ожидается {expected}')
    print('G1: комплект, диаграммы, ссылки, 5 KPI, 5 шаблонов и 15 связей проверены.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ET.ParseError) as error:
        sys.exit(f'Ошибка G1: {error}')
