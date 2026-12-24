"""
tidy_word.py: tables from pdf2docx that look like the page they came from.

Spreadsheets printed to PDF often store a whole row, or two cells of it, as one line of text. pdf2docx then writes the line into
one cell and part of it into another as well. It also gives every column of the Word table the same width, writes line widths
and colours in a form Word does not know, and fixes each row's height, which hides any words that wrap.

apply() corrects these. The library stays on the version in the Dockerfile, and tests/test_tidy_word.py checks the results.
"""
import functools
import sys

THIN = 3              # points: a shape at most this wide is a ruled line
SLIVER = .3           # points: the width given to a letter the page hides
START = 6             # points: how close to its column's left edge a heading has to start
CELL_ORDER = ('cnfStyle', 'tcW', 'gridSpan', 'hMerge', 'vMerge', 'tcBorders', 'shd', 'noWrap', 'tcMar', 'textDirection', 'tcFitText', 'vAlign', 'hideMark')
TABLE_ORDER = ('tblStyle', 'tblpPr', 'tblOverlap', 'bidiVisual', 'tblStyleRowBandSize', 'tblStyleColBandSize', 'tblW', 'jc',
               'tblCellSpacing', 'tblInd', 'tblBorders', 'shd', 'tblLayout', 'tblCellMar', 'tblLook')
SIDES = ('top', 'left', 'bottom', 'right')

_applied = False


# ── Words the page cuts off ──

def finish_words(blocks, page):
    """Give back the end of each word the page cuts off. A number wider than its spreadsheet column is stored in full, but its
    last digits are hidden, so 12345678901 reads as 1234567890. Only the word itself is completed: other hidden text stays out."""
    import pymupdf
    full = page.get_text('rawdict', flags=pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE)
    at = lambda c: (round(c['origin'][0], 1), round(c['origin'][1], 1), c['c'])
    spans = [span for block in blocks for line in block.get('lines', ()) for span in line['spans']]
    seen = {at(c) for span in spans for c in span['chars']}
    rest = {}                                                               # a letter in sight -> the hidden letters right after it
    for block in full['blocks']:
        for line in block.get('lines', ()):
            for span in line['spans']:
                chars = span['chars']
                for i in range(1, len(chars)):
                    if at(chars[i - 1]) in seen and at(chars[i]) not in seen and chars[i - 1]['c'].strip():
                        end = i
                        while end < len(chars) and chars[end]['c'].strip() and at(chars[end]) not in seen:
                            end += 1
                        if end > i:
                            rest[at(chars[i - 1])] = chars[i:end]
    if not rest:
        return blocks
    for span in spans:
        chars = []
        for c in span['chars']:
            chars.append(c)
            x0, y0, x1, y1 = c['bbox']
            for hidden in rest.get(at(c), ()):                              # takes no room, so it stays in the cell of its word
                chars.append({**hidden, 'bbox': (x1 - SLIVER, y0, x1, y1), 'origin': c['origin']})
        span['chars'] = chars
    return blocks


# ── Lines of text that run through more than one cell ──

def _letters(line):
    return [c for span in line.spans for c in getattr(span, 'chars', ()) if c.c.strip()]


def _kind(ch):
    return 'digit' if ch.isdigit() else 'upper' if ch.isupper() else 'lower' if ch.isalpha() else ch


def _parting(letters, x, starts):
    """Where to part the letters at a ruling: the x of the next cell's first letter, or None when the text just runs across."""
    letters = [c for c in letters if c.bbox.width > SLIVER * 2]             # hidden letters go with the one before them
    letters.sort(key=lambda c: c.bbox.x0)
    lined_up = lambda c: sum(abs(c.bbox.x0 - start) < .6 for start in starts) >= 3
    pairs = list(zip(letters, letters[1:]))
    # A long number can lean over the ruling. Then the next cell begins at the letter that starts where the column's text
    # starts and is of another kind, as in 1234567890|Paint.
    for last, first in pairs:
        if x - 1 <= first.bbox.x0 <= x + START and last.bbox.x1 <= x + START and lined_up(first) and _kind(first.c) != _kind(last.c):
            return first.bbox.x0
    # Otherwise the ruling has to pass between two words, not just happen to fall between two letters of one.
    for last, first in pairs:
        if last.bbox.x1 <= x + 1 and first.bbox.x0 >= x - 1 and (first.bbox.x0 - last.bbox.x1 >= 1 or lined_up(first)):
            return first.bbox.x0
    return None


def _cuts(line, rulings, heading, starts):
    """Where a line has to be parted: at each ruled line that passes between its letters."""
    letters = _letters(line)
    middle = (line.bbox.y0 + line.bbox.y1) / 2
    cuts = set()
    for x, top, bottom in rulings:
        below = heading and middle < top <= line.bbox.y1 + START          # a row of headings right above the ruled rows
        if line.bbox.x0 + 1 < x < line.bbox.x1 - 1 and (top <= middle <= bottom or below):
            at = _parting(letters, x, starts)
            if at is not None:
                cuts.add(at)
    return sorted(cuts)


def _is_heading(line, lines, rulings):
    """A row of column headings above the ruled rows: several pieces of text side by side, each starting where a column starts."""
    edges = [x for x, top, _ in rulings if (line.bbox.y0 + line.bbox.y1) / 2 < top <= line.bbox.y1 + START]
    if not edges:
        return False
    row = [other for other in lines if other.is_horizontal_text and abs(other.bbox.y0 - line.bbox.y0) < 2]
    return len(row) > 1 and all(any(-1 <= other.bbox.x0 - x <= START for x in edges) for other in row)


def _trim(line):
    """Drop the blanks left at either end of a line that was parted."""
    for at in (0, -1):
        while line.spans:
            span = line.spans[at]
            chars = getattr(span, 'chars', None)
            if chars is None or (chars and chars[at].c.strip()):
                break
            if chars:
                chars.pop(at)
            if not chars:
                line.spans._instances.pop(at)
    for span in line.spans:
        if getattr(span, 'chars', None):
            span.update_bbox(_around(span.chars))
    line.update_bbox(_around(line.spans))


def _around(items):
    boxes = [item.bbox for item in items]
    return (min(b.x0 for b in boxes), min(b.y0 for b in boxes), max(b.x1 for b in boxes), max(b.y1 for b in boxes))


def _tuck(line, rulings):
    """Text that leans a little over the right edge of its cell belongs to that cell alone, so it is kept left of the ruling."""
    middle = (line.bbox.y0 + line.bbox.y1) / 2
    for x, top, bottom in rulings:
        if top <= middle <= bottom and line.bbox.x0 < x - START and 0 < line.bbox.x1 - x <= START:
            edge = x - .5
            for span in line.spans:
                for c in getattr(span, 'chars', ()):
                    b = c.bbox
                    if b.x1 > edge:
                        c.full = getattr(c, 'full', b.width)               # its real width, for _narrow
                        c.update_bbox((min(b.x0, edge - SLIVER), b.y0, edge, b.y1))
                if getattr(span, 'chars', None):
                    span.update_bbox(_around(span.chars))
            line.update_bbox(_around(line.spans))


def join_spilled(lines, shapes):
    """Text that wraps in a row too low for it spills over both edges of the row, so its second half would be read as part of the
    row below. Put the two halves back on one line. Such a pair is easy to know: the ruling above the row runs through the
    first half and the ruling below it through the second."""
    rows = [((s.bbox.y0 + s.bbox.y1) / 2, s.bbox.x0, s.bbox.x1) for s in shapes
            if s.bbox.y1 - s.bbox.y0 <= THIN and s.bbox.x1 - s.bbox.x0 > THIN]

    def struck(line):
        edge = line.bbox.height * .15
        found = [y for y, x0, x1 in rows if line.bbox.y0 + edge < y < line.bbox.y1 - edge and x0 <= line.bbox.x0 + 1 and x1 >= line.bbox.x1 - 1]
        return min(found) if found else None

    through = [(line, y) for line in lines if line.is_horizontal_text and _letters(line) for y in [struck(line)] if y is not None]
    gone = set()
    for first, above in through:
        for second, below in through:
            step = second.bbox.y0 - first.bbox.y0
            if (id(first) in gone or id(second) in gone or not first.bbox.height * .8 < step < first.bbox.height * 1.7
                    or abs(first.bbox.x0 - second.bbox.x0) > 1 or not THIN < below - above):
                continue
            tail = _letters(first)[-1]
            if tail.c not in '-/':
                tail.c += ' '
            dx, dy = first.bbox.x1 - second.bbox.x0, first.bbox.y0 - second.bbox.y0
            down = (above + below) / 2 - (first.bbox.y0 + first.bbox.y1) / 2       # to the middle of its row
            first.add([span for span in second.spans])
            for span in first.spans:
                moved = any(span is other for other in second.spans)
                for item in [span, *getattr(span, 'chars', ())]:
                    b = item.bbox
                    x, y = (dx, dy + down) if moved else (0, down)
                    item.update_bbox((b.x0 + x, b.y0 + y, b.x1 + x, b.y1 + y))
            first.update_bbox(_around(first.spans))
            gone.add(id(second))
    return [line for line in lines if id(line) not in gone]


def part_lines(lines, shapes):
    """The lines of a page, each one that runs through several cells parted into one line per cell."""
    from pymupdf import Rect
    rulings = sorted(((s.bbox.x0 + s.bbox.x1) / 2, s.bbox.y0, s.bbox.y1) for s in shapes
                     if s.bbox.x1 - s.bbox.x0 <= THIN and s.bbox.y1 - s.bbox.y0 > THIN)
    if not rulings:
        return list(lines)
    starts = [line.bbox.x0 for line in lines]
    out = []
    for line in lines:
        cuts = _cuts(line, rulings, _is_heading(line, lines, rulings), starts) if line.is_horizontal_text else []
        if not cuts:
            out.append(line)
            continue
        edges = [line.bbox.x0 - 9, *cuts, line.bbox.x1 + 9]
        parts = [line.intersects(Rect(a, line.bbox.y0 - 9, b, line.bbox.y1 + 9)) for a, b in zip(edges, edges[1:])]
        parts = [part for part in parts if _letters(part)]
        for part in parts:
            _trim(part)
        # Keep the line whole unless every letter arrived in exactly one part
        if ''.join(c.c for part in parts for c in _letters(part)) == ''.join(c.c for c in _letters(line)):
            for part in parts:
                part.parent = line.parent
            out.extend(parts)
        else:
            out.append(line)
    for line in out:
        if line.is_horizontal_text and _letters(line):
            _tuck(line, rulings)
    return out


def heading_rulings(lines, shapes):
    """Column lines for a coloured row of headings above a ruled table, in the band's own colour, so that the headings become
    the first row of that table instead of a separate one whose columns do not match."""
    from pdf2docx.shape.Shape import Fill, Stroke
    rulings = sorted(((s.bbox.x0 + s.bbox.x1) / 2, s.bbox.y0, s.bbox.y1) for s in shapes
                     if s.bbox.x1 - s.bbox.x0 <= THIN and s.bbox.y1 - s.bbox.y0 > THIN)
    out, done = [], set()
    for line in lines:
        if not line.is_horizontal_text or not _is_heading(line, lines, rulings):
            continue
        middle = (line.bbox.y0 + line.bbox.y1) / 2
        band = next((s for s in shapes if isinstance(s, Fill) and s.bbox.height > line.bbox.height * .8 and s.bbox.height < line.bbox.height * 4
                     and s.bbox.y0 < middle < s.bbox.y1 and s.bbox.x0 <= line.bbox.x0 + 1 and s.bbox.x1 >= line.bbox.x1 - 1), None)
        if band is None or id(band) in done:
            continue
        done.add(id(band))
        color = band.color ^ 1                                              # a shade no eye can tell, so it is not merged into the band
        tops = [top for x, top, _ in rulings if middle < top <= line.bbox.y1 + START]
        foot, seen = min(tops), []
        for x, top, _ in rulings:
            if middle < top <= line.bbox.y1 + START and (not seen or x - seen[-1] > THIN):
                seen.append(x)
                out.append(Stroke({'width': .5, 'color': color}).update_bbox((x - .3, band.bbox.y0, x + .3, foot)))
        out.append(Stroke({'width': .5, 'color': color}).update_bbox((seen[0], band.bbox.y0 - .3, seen[-1], band.bbox.y0 + .3)))
    return out


def drop_doubled_rulings(shapes):
    """Excel draws a ruling twice, as a hairline and as a thin box over it. Keep the one that is seen."""
    from pdf2docx.shape.Shape import Stroke
    strokes = [s for s in shapes if isinstance(s, Stroke)]
    wide = sorted((s for s in strokes if s.width and s.width > .3), key=lambda s: s.bbox.y0)
    hidden = set()
    for s in strokes:
        if s.width and s.width <= .3:
            for w in wide:
                if w.bbox.y0 - 1 > s.bbox.y0:
                    break
                b = w.bbox
                if (w.color == s.color and b.x0 - 1 <= s.bbox.x0 and s.bbox.x1 <= b.x1 + 1 and s.bbox.y1 <= b.y1 + 1
                        and (s.bbox.width > s.bbox.height) == (b.width > b.height)):
                    hidden.add(id(s))
                    break
    return [s for s in shapes if id(s) not in hidden]


# ── The Word table ──

def _in_order(parent, order):
    from docx.oxml.ns import qn
    place = {qn('w:' + name): i for i, name in enumerate(order)}
    children = sorted(parent, key=lambda e: place.get(e.tag, len(order)))
    for child in children:
        parent.append(child)                                               # appending again moves it


def _sides(parent):
    """start and end by the names every version of Word reads, in the order it expects."""
    from docx.oxml.ns import qn
    for old, new in (('start', 'left'), ('end', 'right')):
        for e in parent.findall(qn('w:' + old)):
            e.tag = qn('w:' + new)
    _in_order(parent, SIDES)


def column_widths(block):
    """The width of each column in points, from the cells that span just one. None when a column has no such cell."""
    widths = [None] * block.num_cols
    for row in block._rows:
        for i, cell in enumerate(row):
            if cell and cell.merged_cells[1] == 1:
                widths[i] = max(widths[i] or 0, cell.bbox.x1 - cell.bbox.x0)
    return widths


def _narrow(paragraph, lines, width):
    """Text that only just fits its cell, or leans over its edge, would wrap in Word. Draw its letters slightly narrower."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    letters = [c for line in lines for c in _letters(line)]
    if not letters:
        return
    wide = [w for w in (getattr(c, 'full', c.bbox.width) for c in letters) if w > SLIVER * 2]
    long = sum(wide) * len(letters) / max(len(wide), 1)                     # hidden letters count as average ones
    if long <= width - 1.5:
        return
    paragraph.paragraph_format.left_indent = paragraph.paragraph_format.right_indent = Pt(0)
    scale = int(100 * (width - 2) / long)
    for run in paragraph.runs:
        props = run._r.get_or_add_rPr()
        e = OxmlElement('w:w')
        e.set(qn('w:val'), str(max(scale, 66)))
        after = [props.find(qn('w:' + name)) for name in ('kern', 'position', 'sz', 'szCs', 'highlight', 'u', 'effect', 'bdr', 'shd', 'vertAlign')]
        after = next((x for x in after if x is not None), None)
        props.append(e) if after is None else after.addprevious(e)


def _ready_to_type(paragraph, height, like):
    """An empty cell gets the letters of its row, small enough to fit, so it does not stretch the row and is ready to type in."""
    from copy import deepcopy
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    shape = paragraph.paragraph_format
    shape.space_before = shape.space_after = Pt(0)
    shape.line_spacing = 1.0
    size = min(like.font.size.pt if like is not None and like.font.size else 10, max(1, (height - 1) / 1.3))
    props = paragraph._p.get_or_add_pPr()
    for old in props.findall(qn('w:rPr')):
        props.remove(old)
    mark = OxmlElement('w:rPr')
    fonts = like._r.rPr.find(qn('w:rFonts')) if like is not None and like._r.rPr is not None else None
    if fonts is not None:
        mark.append(deepcopy(fonts))
    for name in ('w:sz', 'w:szCs'):
        e = OxmlElement(name)
        e.set(qn('w:val'), str(max(2, int(size * 2))))
        mark.append(e)
    props.append(mark)


def _fit_paragraphs(cell, height, source, like):
    """Let the text of a cell sit inside its row: space above the text gives way first."""
    from docx.shared import Pt
    paragraphs = cell.paragraphs
    if cell.tables:
        return
    if not cell.text.strip() and not cell._tc.xpath('.//w:drawing'):
        for p in paragraphs:
            _ready_to_type(p, height / len(paragraphs), like)
        return
    room = height - 1
    rows = [getattr(b, 'row_count', 1) for b in source.blocks] if source else []
    for i, p in enumerate(paragraphs):
        size = max([run.font.size.pt for run in p.runs if run.font.size] or [0])
        spacing = p.paragraph_format.line_spacing
        if not size or spacing is None:
            return
        if source and rows[i:i + 1] == [1] and source.blocks[i].is_text_block and source.blocks[i].is_horizontal_text:
            _narrow(p, source.blocks[i].lines, source.bbox.x1 - source.bbox.x0)
        lines = max(p.text.count('\n') + 1, rows[i] if i < len(rows) else 1)      # as many as it had on the page
        pitch = spacing.pt if hasattr(spacing, 'pt') else spacing * size * 1.22
        room -= lines * pitch
    above = sum(p.paragraph_format.space_before.pt for p in paragraphs if p.paragraph_format.space_before)
    if above > max(room, 0):
        for p in paragraphs:
            before = p.paragraph_format.space_before
            if before:
                p.paragraph_format.space_before = Pt(round(before.pt * max(room, 0) / above, 1))


def tidy_table(block, table):
    from docx.enum.table import WD_ROW_HEIGHT
    from docx.oxml.ns import qn
    from docx.shared import Pt
    from docx.table import _Cell
    for column, width in zip(table.columns, column_widths(block)):
        if width:
            column.width = Pt(width)
    for indent in table._tbl.tblPr.findall(qn('w:tblInd')):
        indent.set(qn('w:w'), str(round(float(indent.get(qn('w:w'))))))
    _in_order(table._tbl.tblPr, TABLE_ORDER)
    like = None                                                            # a piece of text from this row, or from the last one with any
    for row, source in zip(table.rows, block._rows):
        row.height_rule = WD_ROW_HEIGHT.AT_LEAST                           # a row may grow, so no words are ever hidden
        cells = [_Cell(tc, table) for tc in row._tr.tc_lst]
        like = next((run for cell in cells for p in cell.paragraphs for run in p.runs if run.text.strip()), like)
        for cell in cells:
            _fit_paragraphs(cell, source.height, source[cell._tc.grid_offset], like)
    for cell in table._tbl.iter_tcs():
        props = cell.tcPr
        if props is None:
            continue
        for borders in props.findall(qn('w:tcBorders')):
            for side in borders:
                side.set(qn('w:sz'), str(min(96, max(2, round(float(side.get(qn('w:sz'))))))))      # eighths of a point
                side.set(qn('w:color'), side.get(qn('w:color')).lstrip('#'))
            _sides(borders)
        for margins in props.findall(qn('w:tcMar')):
            _sides(margins)
        for shade in props.findall(qn('w:shd')):
            if shade.get(qn('w:val')) is None:
                shade.set(qn('w:val'), 'clear')
                shade.set(qn('w:color'), 'auto')
        _in_order(props, CELL_ORDER)


def apply():
    """Put the corrections in place, once."""
    global _applied
    if _applied:
        return
    _applied = True
    from pdf2docx.layout.Blocks import Blocks
    from pdf2docx.page.RawPageFitz import RawPageFitz
    from pdf2docx.shape.Shapes import Shapes
    from pdf2docx.table.TableBlock import TableBlock
    thin_lines, clean_shapes, fill = Blocks._identify_floating_images, Shapes.clean_up, TableBlock.make_docx

    read_text = RawPageFitz._preprocess_text

    @functools.wraps(read_text)
    def whole_words(self, **settings):
        blocks = read_text(self, **settings)
        try:
            return finish_words(blocks, self.page_engine)
        except Exception as err:
            print(f'tidy_word: hidden ends of words left out ({err})', file=sys.stderr)
            return blocks

    RawPageFitz._preprocess_text = whole_words

    @functools.wraps(thin_lines)
    def with_parted_lines(self, *args, **kwargs):                           # the first step once a page's text is plain lines
        shapes = getattr(self.parent, 'shapes', None)
        if shapes:
            try:
                lines = join_spilled(part_lines(list(self._instances), list(shapes)), list(shapes))
                rulings = heading_rulings(lines, list(shapes))
            except Exception as err:                                        # a plainer table is better than no document
                print(f'tidy_word: lines left as they were ({err})', file=sys.stderr)
            else:
                self.reset(lines)
                shapes.extend(rulings)
        return thin_lines(self, *args, **kwargs)

    @functools.wraps(clean_shapes)
    def without_doubles(self, *args, **kwargs):
        clean_shapes(self, *args, **kwargs)
        if self._instances:
            self.reset(drop_doubled_rulings(list(self._instances)))

    @functools.wraps(fill)
    def tidied(self, table):
        fill(self, table)
        try:
            tidy_table(self, table)
        except Exception as err:
            print(f'tidy_word: table left as it was ({err})', file=sys.stderr)

    Blocks._identify_floating_images, Shapes.clean_up, TableBlock.make_docx = with_parted_lines, without_doubles, tidied
