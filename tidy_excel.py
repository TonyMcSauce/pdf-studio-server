"""
tidy_excel.py: the tables of a PDF page as rows of text for a spreadsheet, each word whole and in its own cell.

pdfplumber finds the ruled cells well, but shares out the text letter by letter, by where the middle of each letter falls. A
number wider than its column then loses its end to the next cell, a date that wraps in a low row is split over two rows, and a
band of headings without column lines ends up in one cell. Here whole words are shared out instead.
"""
import re
from collections import Counter

NEAR = 6             # points: how close to its column's left edge a heading has to start


def _kind(ch):
    return 'digit' if ch.isdigit() else 'upper' if ch.isupper() else 'lower' if ch.isalpha() else ch


def words_of(chars, edges):
    """The letters in the order the file stores them, as words. A step back, a gap or a blank starts another word, and so does
    a column line that falls between letters of different kinds, as in 100|Paint or done|Next."""
    words, word, last = [], [], None
    lined_up = Counter(round(c['x0'], 1) for c in chars)
    for c in chars:
        if not c['text'].strip():
            if word:
                word[-1] = {**word[-1], 'blank_after': True}
            last, word = None, []
            continue
        apart = last is None or abs(c['top'] - last['top']) > 1 or not -1 < c['x0'] - last['x1'] < 1
        if not apart and _kind(c['text'][0]) != _kind(last['text'][0]):
            column = lined_up[round(c['x0'], 1)] >= 3                       # where the text of this column starts, row after row
            apart = any(x - 1 <= c['x0'] and (last['x1'] <= x + 1 or column and c['x0'] <= x + NEAR) for x in edges)
        if apart:
            word = []
            words.append(word)
        word.append(c)
        last = c
    return [w for w in words if w]


def _cell_at(cells, x, y):
    return next((i for i, (x0, top, x1, bottom) in enumerate(cells) if x0 <= x < x1 and top <= y < bottom), None)


def _lines(words):
    """Words as lines from top to bottom, each from left to right."""
    lines = []
    for word in sorted(words, key=lambda w: (w[0]['top'] + w[0]['bottom']) / 2):
        middle = (word[0]['top'] + word[0]['bottom']) / 2
        if lines and middle - lines[-1][0] < (word[0]['bottom'] - word[0]['top']) * .5:
            lines[-1][1].append(word)
        else:
            lines.append((middle, [word]))
    return [sorted(line, key=lambda w: w[0]['x0']) for _, line in lines]


def _said(word):
    return ''.join(c['text'] for c in word)


def _line_text(line):
    out = _said(line[0])
    for before, word in zip(line, line[1:]):
        near = word[0]['x0'] - before[-1]['x1'] < 1 and not before[-1].get('blank_after')
        out += ('' if near else ' ') + _said(word)
    return out


def _cell_text(words, right):
    """The text of a cell. A line that ended only because the cell was full runs on, any other line break is kept."""
    lines = _lines(words)
    out = ''
    for i, line in enumerate(lines):
        if i:
            end, first = lines[i - 1][-1], line[0]
            full = end[-1]['x1'] + first[-1]['x1'] - first[0]['x0'] > right - 2
            joined = full and re.search(r'[-/]$', out) and not end[-1].get('blank_after')
            date = re.search(r'\d[-/]$', out) and first[0]['text'].isdigit()
            out += '' if joined or date else ' ' if full else '\n'
        out += _line_text(line)
    return out


def _put_back_spilled(places, words, cells):
    """Text that wraps in a row too low for it hangs over the top and the bottom of its row. The row's upper edge runs through
    the first half and its lower edge through the second: both belong to that row."""
    lines = {}
    for i, word in enumerate(words):
        if places[i] is not None:
            key = (round(cells[places[i]][0]), round(word[0]['top']))
            lines.setdefault(key, []).append(i)
    for (left, _), first in lines.items():
        a = words[first[0]][0]
        high = a['bottom'] - a['top']
        for (other, _), second in lines.items():
            b = words[second[0]][0]
            if other != left or not high * .8 < b['top'] - a['top'] < high * 1.7:
                continue
            if abs(min(words[i][0]['x0'] for i in first) - min(words[i][0]['x0'] for i in second)) > 1:
                continue
            inset = high * .15
            row = next((n for n, (x0, top, _, bottom) in enumerate(cells) if round(x0) == left
                        and a['top'] + inset < top < a['bottom'] - inset and b['top'] + inset < bottom < b['bottom'] - inset), None)
            if row is not None:
                for i in first + second:
                    places[i] = row


def _headings(words, lefts):
    """A band of headings with no column lines: the text of each column, when every column has its own piece starting there."""
    lines = _lines(words)
    if len(lines) != 1 or len(lefts) < 2:
        return None
    found = [[] for _ in lefts]
    at = -1
    for word in lines[0]:
        x = word[0]['x0']
        begins = next((i for i, left in enumerate(lefts) if i > at and -1 <= x - left <= NEAR), None)
        if begins is not None and begins == at + 1:
            at = begins
        if at < 0 or (at + 1 < len(lefts) and x > lefts[at + 1] + NEAR):
            return None
        found[at].append(word)
    return [_line_text(words) for words in found] if at == len(lefts) - 1 else None


def tables_of(page):
    """The page's tables as (column widths in points, rows of text)."""
    out = []
    for table in page.find_tables():
        left, top, right, bottom = table.bbox
        cells = [tuple(cell) for cell in table.cells]
        chars = [c for c in page.chars if top - 20 < (c['top'] + c['bottom']) / 2 < bottom + 20 and left - 20 < c['x0'] < right + 20]
        rows = [row.cells for row in table.rows]
        lefts = sorted({cell[0] for cell in cells})
        widths = [b - a for a, b in zip(lefts, lefts[1:] + [right])]
        if any(not c.get('upright', True) for c in chars):                 # sideways text keeps the plain way
            out.append((widths, [[text or '' for text in row] for row in table.extract()]))
            continue
        words = words_of(chars, lefts[1:])
        places = [_cell_at(cells, (w[0]['x0'] + w[0]['x1']) / 2, (w[0]['top'] + w[0]['bottom']) / 2) for w in words]
        _put_back_spilled(places, words, cells)
        held = {}
        for place, word in zip(places, words):
            if place is not None:
                held.setdefault(cells[place], []).append(word)
        text = []
        for row in rows:
            line = [_cell_text(held[tuple(cell)], cell[2]) if cell and tuple(cell) in held else '' for cell in row]
            real = [cell for cell in row if cell]
            if len(real) == 1 and tuple(real[0]) in held and len(row) == len(lefts) and real[0][2] - real[0][0] > (right - left) * .95:
                line = _headings(held[tuple(real[0])], lefts) or line
            text.append(line)
        out.append((widths, text))
    return out
