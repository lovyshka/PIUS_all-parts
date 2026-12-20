"""Проверка комплекта G1. Запуск из любого каталога на Python 3."""
import re
import struct
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'specs/001-sales/spec.md'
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


def diagrams():
    # Два узла P06 - сверка плана и выпуск единого заказа.
    operations = {'as-is': [], 'to-be': [1, 2, 3, 4, 5, 6, 6],
                  'fulfillment': [7, 8], 'management': [9],
                  'context': [], 'containers': []}
    for name, ids in operations.items():
        base = ROOT / 'diagrams' / name
        dot = base.with_suffix('.dot').read_text(encoding='utf-8')
        svg = ET.parse(base.with_suffix('.svg')).getroot()
        check('digraph' in dot and svg.tag.endswith('}svg'), name)
        expected = Counter(f'P{i:02}' for i in ids)
        for source in (dot, ' '.join(svg.itertext())):
            check(Counter(re.findall(r'\bP\d+\b', source)) == expected,
                  f'{name}: нарушен состав операций')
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
        with base.with_suffix('.png').open('rb') as image:
            header = image.read(24)
            check(header.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
                  and len(header) == 24, f'{name}: неверный заголовок PNG')
            width, height = struct.unpack('>II', header[16:])
            _, _, w, h = map(float, svg.attrib['viewBox'].split())
            check(width >= 2600 and abs(height - width * h / w) < 5,
                  f'{name}: проверьте размер и пропорции PNG')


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
    matrix = rows(docs[TRACE], 'E', 18, 5)
    operations = [1, 2, 2, 3, 3, 4, 4, 5, 6, 7, 8, 9, 9, 9, 9, 6, 6, 7]
    for i, p in enumerate(operations, 1):
        e = f'E{i:02}'
        ac = f'AC{i:02}'
        check(req[e][2] == ac, f'{e}: ожидается {ac}')
        expected = [f'P{p:02}', MODULES[p - 1], ac, owners[e]]
        check(matrix[e] == expected, f'{e}: ожидается {expected}')
    print('G1: комплект, диаграммы, ссылки, 6 KPI, 5 шаблонов и 18 связей проверены.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ET.ParseError) as error:
        sys.exit(f'Ошибка G1: {error}')
