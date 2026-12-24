"""
table_cells.py: the cells of ruled tables, so the Edit PDF workspace can change a table cell by cell.

A text line is a poor unit in a table: a spreadsheet printed to PDF often stores two cells as one line, wraps one cell over two
lines, and has no line at all in an empty cell. Here the ruled lines of a page give the cells, and each word goes to its cell.
"""
import re
from collections import Counter

from in_sight import drawings, finish_words
from tidy_excel import _cell_at, _cell_text, _lines, _put_back_spilled, words_of

THIN = 3             # points: a shape at most this wide is a ruled line
SNAP = 1.5           # points: ruled lines this close together are one
MIN_SCALE = 0.6      # the smallest a cell's new text is drawn, as a share of its size
MOST_LINES = 20000   # a page with more ruled lines than this is a drawing, not a table


def _ruled(page):
    """(across, down): the page's ruled lines as (position, start, end)."""
    across, down = [], []

    def add(x0, y0, x1, y1):
        if y1 - y0 <= THIN < x1 - x0:
            across.append(((y0 + y1) / 2, x0, x1))
        elif x1 - x0 <= THIN < y1 - y0:
            down.append(((x0 + x1) / 2, y0, y1))

    for path in drawings(page)[0]:
        for item in path['items']:
            if item[0] == 're':
                x0, y0, x1, y1 = item[1]
                if min(x1 - x0, y1 - y0) <= THIN:
                    add(x0, y0, x1, y1)
                elif 's' in path['type']:
                    for side in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)):
                        add(*side)
            elif item[0] == 'l':
                (ax, ay), (bx, by) = item[1], item[2]
                add(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
        if len(across) + len(down) > MOST_LINES:
            return [], []
    return across, down


def _snapped(lines):
    """Lines grouped by position: [(position, [(start, end)...])], in order."""
    groups = []
    for at, a, b in sorted(lines):
        if groups and at - groups[-1][0][-1] <= SNAP:
            groups[-1][0].append(at)
            groups[-1][1].append((a, b))
        else:
            groups.append(([at], [(a, b)]))
    return [(sum(ats) / len(ats), parts) for ats, parts in groups]


def _covers(parts, a, b):
    """Whether the pieces of a line together run from a to b."""
    at = a + SNAP
    for start, end in sorted(parts):
        if start <= at + SNAP:
            at = max(at, end)
    return at >= b - SNAP


def boxes_of(page):
    """The cells of every ruled table on the page as (x0, y0, x1, y1), row by row. Boxes on their own are not a table."""
    across, down = _ruled(page)
    ys, xs = _snapped(across), _snapped(down)
    out = []
    for i, (top, tops) in enumerate(ys[:-1]):
        below = ys[i + 1][0]
        sides = [(x, parts) for x, parts in xs if _covers(parts, top, below)]
        for (x0, left), (x1, right) in zip(sides, sides[1:]):
            if x1 - x0 < 6 or not _covers(tops, x0, x1):
                continue
            bottom = next((y for y, parts in ys[i + 1:] if _covers(parts, x0, x1)), None)
            if bottom is not None and bottom - top >= 5 and _covers(left, top, bottom) and _covers(right, top, bottom):
                out.append((x0, top, x1, bottom))
    enough = len({b[0] for b in out}) >= 2 and len({b[1] for b in out}) >= 2
    return out if enough else []


def _chars(page):
    import pymupdf
    blocks = page.get_text('rawdict', flags=pymupdf.TEXT_MEDIABOX_CLIP | pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE)['blocks']
    out = []
    for block in finish_words(blocks, page):
        for line in block.get('lines', ()):
            level = abs(line['dir'][1]) < .01 and line['dir'][0] > .99
            for span in line['spans']:
                for c in span['chars']:
                    x0, top, x1, bottom = c['bbox']
                    out.append({'text': c['c'], 'x0': x0, 'x1': x1, 'top': top, 'bottom': bottom, 'end': c.get('real', c['bbox'])[2],
                                'start': c.get('real', c['bbox'])[0], 'base': c['origin'][1], 'level': level, 'span': span})
    return out


def cells_of(page, pno, lines, runs_for):
    """The page's cells, each with what the workspace needs to edit it, and the ids of the lines they take the place of.
    runs_for(spans) gives the style runs of some text, as for a line."""
    if page.rotation:
        return [], []
    boxes = boxes_of(page)
    if not boxes:
        return [], []
    edges = sorted({b[0] for b in boxes})
    words = words_of(_chars(page), edges[1:])
    places = [_cell_at(boxes, (w[0]['x0'] + w[0]['x1']) / 2, (w[0]['top'] + w[0]['bottom']) / 2) for w in words]
    _put_back_spilled(places, words, boxes)
    held, taken = {}, set()
    for place, word in zip(places, words):
        if place is not None:
            held.setdefault(place, []).append(word)
            for ln in lines:
                x0, y0, x1, y1 = ln['bbox']
                if x0 - 1 <= word[0]['x0'] <= x1 + 1 and y0 - 1 <= word[0]['base'] <= y1 + 1:
                    taken.add(ln['id'])
    heads = sorted({b[1] for b in boxes})
    fits = {ln['font']: ln['fit'] for ln in lines}
    cells = []
    for n, box in enumerate(boxes):
        x0, y0, x1, y1 = box
        cell = {'id': f'p{pno}c{n}', 'row': heads.index(y0), 'col': edges.index(x0), 'box': list(box), 'text': '', 'empty': True, 'editable': True, 'reason': None}
        if n in held:
            rows = _lines(held[n])
            first = [w[0]['span'] for w in held[n]]
            size, dominant = Counter(s['size'] for s in first).most_common(1)[0][0], Counter(id(s) for s in first).most_common(1)[0][0]
            span = next(s for s in first if id(s) == dominant)
            run = runs_for([{**span, 'text': 'x'}])[0]
            text = re.sub(r'\s+', ' ', _cell_text(held[n], x1)).strip()
            reason = None if all(c['level'] for w in held[n] for c in w) else 'vertical-text'
            cell.update({k: run[k] for k in ('font', 'color', 'bold', 'italic', 'embedded', 'subset')}, size=size, text=text, empty=False,
                        fit=fits.get(run['font'], 1.0), editable=reason is None, reason=reason, bases=[row[0][0]['base'] for row in rows],
                        left=min(w[0]['x0'] for w in held[n]), right=max(c['end'] for w in held[n] for c in w),
                        row_text=' '.join(''.join(c['text'] for c in w) for w in rows[0]),
                        row_right=max(c['x1'] for w in rows[0] for c in w), row_left=rows[0][0][0]['x0'])
            cell['align'] = _alignment(cell)
        cells.append(cell)
    filled = [c for c in cells if not c['empty'] and c['editable']]
    for cell in cells:
        if cell['empty']:
            if filled:
                _dress(cell, filled)
            else:
                cell.update(editable=False, reason='no-style')
    return cells, sorted(taken)


def _alignment(cell):
    x0, _, x1, _ = cell['box']
    before, after = cell['left'] - x0, x1 - cell['right']
    if before > 5 and abs(before - after) < 3:
        return 'center'
    return 'right' if before > 8 and after < 4 else 'left'


def _dress(cell, filled):
    """An empty cell takes the look and the place of the text in the cell nearest to it, from its own column if it can."""
    x0, y0, x1, y1 = cell['box']
    high = y1 - y0

    def far(other):
        ox0, oy0, _, oy1 = other['box']
        column = 0 if other['col'] == cell['col'] else 1 if abs(oy0 - y0) < 1 else 2
        return column, abs((oy1 - oy0) - high) > 2, abs(oy0 - y0) - (.5 if oy0 > y0 else 0), abs(ox0 - x0)

    like = min(filled, key=far)
    hang = like['box'][3] - like['bases'][-1]
    base = y1 - (hang if .15 * like['size'] < hang < high - .6 * like['size'] else .3 * like['size'])
    inset = like['left'] - like['box'][0]
    left = x0 + (inset if like['align'] == 'left' and 0 < inset < 6 else 2)
    cell.update({k: like[k] for k in ('font', 'color', 'bold', 'italic', 'embedded', 'subset', 'size', 'fit')}, align=like['align'], bases=[base],
                left=left, right=left, like=like['id'])


def bands(page, cells):
    """(thin boxes that cross every letter of these cells, numbers of the cells beside them that lose letters as well).
    The second is rare: the hidden end of a long number can lie right under the words of the next cell. Draw those cells again."""
    boxes = boxes_of(page)
    words = words_of(_chars(page), sorted({b[0] for b in boxes})[1:])
    places = [_cell_at(boxes, (w[0]['x0'] + w[0]['x1']) / 2, (w[0]['top'] + w[0]['bottom']) / 2) for w in words]
    _put_back_spilled(places, words, boxes)
    wanted = {int(c['id'].split('c')[1]) for c in cells}
    out, hurt = [], set()
    for place, word in zip(places, words):
        if place not in wanted:
            continue
        base, size, start = word[0]['base'], word[0]['span']['size'], word[0]['x0']
        near = [(w, p) for w, p in zip(words, places) if p != place and abs(w[0]['base'] - base) < size * .4]
        others = [w for w, _ in near]
        # A letter goes once about .8 points of it are covered, so a band may just touch the cell beside it
        end = min([max(c['end'] for c in word)] + [w[0]['x0'] + .4 for w in others if w[0]['x0'] > start + .5])
        # The end of a number may reach in from the cell before, out of sight. A band that still touches the first letter is enough.
        reach = max([c['end'] for w in others if w[0]['x0'] < start for c in w] + [start])
        if start < reach < word[0]['x1'] - .5:
            start = reach + .15
        out.append((start, base - .26 * size, end, base - .14 * size))
        hurt.update(p for w, p in near if p is not None and p not in wanted and any(min(end, c['end']) - max(start, c['start']) > .5 for c in w))
    return out, hurt


def _wrapped(text, width, measure):
    """The text over as many rows as it needs. It may break at a blank, or after a hyphen or a slash. None when a piece is too wide."""
    rows = ['']
    for piece in re.findall(r'\s*[^\s/-]*[/-]+|\s*[^\s/-]+', text):
        if not rows[-1] or measure(rows[-1] + piece) <= width:
            rows[-1] += piece if rows[-1] else piece.lstrip()
        else:
            rows.append(piece.lstrip())
    return rows if all(measure(row) <= width for row in rows) else None


def lay_out(cell, text, size, measure):
    """Where the new text of a cell goes: (scale, [(x, baseline, words)]), or None when it cannot fit. measure(text, size) is its width."""
    x0, y0, x1, y1 = cell['box']
    inset = max(1, min(3, cell['left'] - x0)) if cell['align'] == 'left' else 2
    left = cell['left'] if cell['align'] == 'left' and cell['left'] - x0 < 12 else x0 + inset
    room = x1 - left - 1
    bases = cell['bases']
    step = (bases[-1] - bases[0]) / (len(bases) - 1) if len(bases) > 1 else size * 1.22
    for percent in range(100, int(MIN_SCALE * 100) - 1, -2):
        scale = percent / 100
        shown, pitch = size * scale, step * scale
        rows = _wrapped(text, room, lambda t: measure(t, shown))
        if rows is None or len(rows) > max(1, int((y1 - y0 + 1) / pitch)):
            continue
        block = (len(rows) - 1) * pitch
        above, under = bases[0] - .75 * size - y0, y1 - bases[-1] - .2 * size
        if len(rows) == len(bases):
            last = bases[-1]
        elif abs(above - under) < 4 or min(above, under) < 0:              # the old text sat in the middle, or hung over the edges
            last = (y0 + y1 + block) / 2 + .27 * shown
        else:
            last = bases[0] + block if above < under else bases[-1]
        last = max(min(last, y1 - .22 * shown), y0 + .8 * shown + block)
        out = []
        for i, row in enumerate(rows):
            wide = measure(row, shown)
            x = left if cell['align'] == 'left' else x1 - inset - wide if cell['align'] == 'right' else (x0 + x1 - wide) / 2
            out.append((x, last - (len(rows) - 1 - i) * pitch, row))
        return scale, out
    return None
