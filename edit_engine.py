"""
edit_engine.py: the Edit PDF engine behind /edit-pdf/lines and /edit-pdf/apply.

Finds editable text lines, chooses a font for edited text, fits it, and applies
text edits and then redactions with true content removal. No I/O beyond the
paths it is given.
"""
import atexit
import functools
import os
import re
import sys
import tempfile
import unicodedata
from typing import NamedTuple, Optional

FONT_DIRS = ('/usr/share/fonts/truetype/liberation', '/usr/share/fonts/truetype/crosextra', '/usr/share/fonts/truetype/dejavu')


class Substitute(NamedTuple):
    path: str
    display: str


# family key -> (display name, file names for regular, bold, italic, bold italic)
_FAMILIES = {
    'liberation-sans':  ('Liberation Sans',  ('LiberationSans-Regular.ttf', 'LiberationSans-Bold.ttf', 'LiberationSans-Italic.ttf', 'LiberationSans-BoldItalic.ttf')),
    'liberation-serif': ('Liberation Serif', ('LiberationSerif-Regular.ttf', 'LiberationSerif-Bold.ttf', 'LiberationSerif-Italic.ttf', 'LiberationSerif-BoldItalic.ttf')),
    'liberation-mono':  ('Liberation Mono',  ('LiberationMono-Regular.ttf', 'LiberationMono-Bold.ttf', 'LiberationMono-Italic.ttf', 'LiberationMono-BoldItalic.ttf')),
    'carlito':          ('Carlito',          ('Carlito-Regular.ttf', 'Carlito-Bold.ttf', 'Carlito-Italic.ttf', 'Carlito-BoldItalic.ttf')),
    'caladea':          ('Caladea',          ('Caladea-Regular.ttf', 'Caladea-Bold.ttf', 'Caladea-Italic.ttf', 'Caladea-BoldItalic.ttf')),
    'dejavu-sans':      ('DejaVu Sans',      ('DejaVuSans.ttf', 'DejaVuSans-Bold.ttf', 'DejaVuSans-Oblique.ttf', 'DejaVuSans-BoldOblique.ttf')),
    'dejavu-serif':     ('DejaVu Serif',     ('DejaVuSerif.ttf', 'DejaVuSerif-Bold.ttf', 'DejaVuSerif-Italic.ttf', 'DejaVuSerif-BoldItalic.ttf')),
    'dejavu-mono':      ('DejaVu Sans Mono', ('DejaVuSansMono.ttf', 'DejaVuSansMono-Bold.ttf', 'DejaVuSansMono-Oblique.ttf', 'DejaVuSansMono-BoldOblique.ttf')),
}
# the open font to try for a font class, then the wide-coverage one
_CLASS_FONTS = {'sans': ('liberation-sans', 'dejavu-sans'), 'serif': ('liberation-serif', 'dejavu-serif'), 'mono': ('liberation-mono', 'dejavu-mono')}

# What a page font name contains -> which open font is its metric match
_MATCHES = (
    ('liberationsans', 'liberation-sans'),
    ('liberationserif', 'liberation-serif'),
    ('liberationmono', 'liberation-mono'),
    ('carlito', 'carlito'),
    ('caladea', 'caladea'),
    ('calibri', 'carlito'),
    ('cambria', 'caladea'),
    ('couriernew', 'liberation-mono'),
    ('timesnewroman', 'liberation-serif'),
    ('arial', 'liberation-sans'),
    ('helvetica', 'liberation-sans'),
    ('times', 'liberation-serif'),
    ('courier', 'liberation-mono'),
)

_SUBSET_PREFIX = re.compile(r'^[A-Z]{6}\+')


def _clean(name):
    """Lowercase family text with any subset prefix and spaces, hyphens and underscores removed."""
    return re.sub(r'[\s_\-]', '', _SUBSET_PREFIX.sub('', name or '')).lower()


def _same_font(a, b):
    """Two cleaned font names that mean the same font. The text extractor cuts long names at 24 characters
    (FranklinGothic-BookItali for FranklinGothic-BookItalic), so a long enough prefix counts as a match."""
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 20 and long_.startswith(short)


def _font_info(fonts, name):
    """The page-font table entry for a name from the text extractor, tolerating cut-off long names."""
    key = _clean(name)
    if key in fonts:
        return fonts[key]
    hits = [v for k, v in fonts.items() if _same_font(k, key)]
    return hits[0] if len(hits) == 1 else {'embedded': False, 'subset': False}


def _find_font_file(filename):
    for folder in FONT_DIRS:
        path = os.path.join(folder, filename)
        if os.path.exists(path):
            return path
    return None


def _family_font(key, bold, italic):
    display, files = _FAMILIES[key]
    path = _find_font_file(files[(1 if bold else 0) + (2 if italic else 0)])
    return Substitute(path, display) if path else None


def substitute_for(font_name: str, bold: bool, italic: bool) -> Optional[Substitute]:
    """The metric-compatible open font for a page font, or None when there is no match."""
    name = _clean(font_name)
    key = next((fam for needle, fam in _MATCHES if needle in name), None)
    return _family_font(key, bold, italic) if key else None


def _family_class(font_name):
    """'mono', 'serif' or 'sans', judged from the font's name."""
    name = _clean(font_name)
    if 'courier' in name or 'mono' in name:
        return 'mono'
    if 'sans' in name or 'gothic' in name:          # checked first: 'Microsoft Sans Serif' is a sans font
        return 'sans'
    if 'times' in name or 'georgia' in name or 'serif' in name or 'roman' in name:
        return 'serif'
    return 'sans'


def builtin_code(font_name: str, bold: bool, italic: bool) -> str:
    """PyMuPDF's built-in base-14 code (helv, tiro, cour and their styles) closest to a font name."""
    kind = _family_class(font_name)
    row = {'mono': ('cour', 'cobo', 'coit', 'cobi'), 'serif': ('tiro', 'tibo', 'tiit', 'tibi')}.get(kind, ('helv', 'hebo', 'heit', 'hebi'))
    return row[(1 if bold else 0) + (2 if italic else 0)]


def ink_hex(color_int: int) -> str:
    """A packed RGB integer as '#rrggbb'."""
    return '#%06x' % (int(color_int or 0) & 0xFFFFFF)


def _page_font_table(doc, page):
    """Page fonts by cleaned name (see _clean): {'embedded': bool, 'subset': bool}."""
    table = {}
    for item in page.get_fonts(full=True):
        raw, ext = item[3], item[1]
        table[_clean(raw)] = {'embedded': ext != 'n/a', 'subset': bool(_SUBSET_PREFIX.match(raw))}
    return table


def _is_right_to_left(text):
    return any(unicodedata.bidirectional(ch) in ('R', 'AL') for ch in text)


def _line_runs(spans, fonts):
    """A line's spans as runs, each with its own style. Whitespace only spans join the run before them (or after, at the start)."""
    runs = []
    for sp in spans:
        text = sp.get('text', '')
        if not text:
            continue
        if not text.strip() and runs:
            runs[-1]['text'] += text
            continue
        name = sp.get('font', '')
        low = name.lower()
        flags = sp.get('flags', 0)
        info = _font_info(fonts, name)                                           # names differ in spaces, hyphens and length between the two lists
        runs.append({'text': text, 'font': name, 'size': float(sp.get('size', 12)), 'color': ink_hex(sp.get('color', 0)),
                     'bold': bool(flags & 16) or 'bold' in low, 'italic': bool(flags & 2) or 'italic' in low or 'oblique' in low,
                     'embedded': info['embedded'], 'subset': info['subset']})
    if len(runs) > 1 and not runs[0]['text'].strip():
        runs[1]['text'] = runs[0]['text'] + runs[1]['text']
        runs.pop(0)
    return runs


def _dominant_run(runs):
    """The run with the most letters: the style most of the line is in (the first one on a tie)."""
    return max(runs, key=lambda r: len(r['text'].replace(' ', ''))) if runs else {}


def _open_bare(pdf_path):
    """The file without its form fields and notes, in memory only. PyMuPDF reads their words as if they were part of the page,
    but an edit cannot reach them: the new text would land on top of the old."""
    import pymupdf
    doc = pymupdf.open(pdf_path)
    if doc.is_pdf:
        for pno in range(len(doc)):
            doc.xref_set_key(doc.page_xref(pno), 'Annots', 'null')
    return doc


def extract_lines(pdf_path: str) -> dict:
    """Every text line of every page, with what the workspace needs to edit it. Blank lines are skipped. A page with a ruled
    table also has its cells, and in 'inCells' the lines those cells take the place of."""
    import pymupdf
    import table_cells
    doc, whole = _open_bare(pdf_path), pymupdf.open(pdf_path)
    pages = []
    for pno in range(len(doc)):
        page = doc[pno]
        fonts = _page_font_table(doc, page)
        lines = []
        index = 0
        for block in page.get_text('dict').get('blocks', []):
            if block.get('type') != 0:
                continue
            for line in block.get('lines', []):
                spans = [s for s in line.get('spans', []) if s.get('text', '').strip()]
                lid = f'p{pno}l{index}'
                index += 1
                if not spans:
                    continue
                first = spans[0]
                text = ''.join(s['text'] for s in line['spans'])
                runs = _line_runs(line['spans'], fonts)
                dom = _dominant_run(runs)
                name = dom['font']
                dx, dy = line.get('dir', (1, 0))
                reason = None
                if page.rotation != 0:
                    reason = 'rotated-page'
                elif abs(dy) > 0.01 or dx < 0.99:
                    reason = 'vertical-text'
                elif _is_right_to_left(text):
                    reason = 'right-to-left'
                entry = {
                    'id': lid,
                    'bbox': [float(v) for v in line['bbox']],
                    'origin': [float(v) for v in first['origin']],
                    'text': text,
                    'font': name,
                    'size': dom['size'],
                    'color': dom['color'],
                    'bold': dom['bold'],
                    'italic': dom['italic'],
                    'embedded': dom['embedded'],
                    'subset': dom['subset'],
                    'runs': runs,
                    'editable': reason is None,
                    'reason': reason,
                }
                entry['fit'] = 1.0            # how much smaller than 'size' an edit is drawn when a stand-in font is wider or taller
                if reason is None:
                    try:
                        entry['fit'] = round(_size_factor(doc, pno, entry, {}, entry['size'], reuse_subset=False), 3)
                    except Exception:
                        pass
                lines.append(entry)
        cells, taken = [], []
        try:
            cells, taken = table_cells.cells_of(page, pno, lines, lambda spans: _line_runs(spans, fonts))
        except Exception as err:                                  # the lines alone still let people edit
            print(f'[cells] page {pno + 1} has lines only ({err})', file=sys.stderr)
        fields = [w.rect for w in whole[pno].widgets() or []] if cells else []
        for cell in cells:                                        # words typed there would lie under the field
            if cell['empty'] and any(pymupdf.Rect(cell['box']).contains((f.tl + f.br) / 2) for f in fields):
                cell.update(editable=False, reason='form-field')
        pages.append({'pageIndex': pno, 'width': float(page.rect.width), 'height': float(page.rect.height),
                      'rotation': int(page.rotation), 'lines': lines, 'cells': cells, 'inCells': taken})
    doc.close()
    whole.close()
    return {'pages': pages}


class FontChoice(NamedTuple):
    source: str                 # 'page', 'substitute' or 'builtin'
    name: str                   # shown to the person, for example 'Carlito'
    fontfile: Optional[str]     # a font file to draw with, or None for a built-in code
    builtin: Optional[str]      # PyMuPDF base-14 code when there is no file
    missing: list               # letters the page's own font lacked, plus any no candidate has
    note: str                   # one sentence for the report


def _letters(text):
    return sorted({ch for ch in text if not ch.isspace()})


# A table is hundreds of short lines in the same one or two fonts, and opening a font is the slow part of looking at a line.
# So each font is opened once and remembered. Every job runs in its own process, so nothing here outlives the job.
@functools.lru_cache(maxsize=32)
def _open_font(path_or_code, is_file=True):
    import pymupdf
    return pymupdf.Font(fontfile=path_or_code) if is_file else pymupdf.Font(path_or_code)


def _lacking(font, letters):
    return [ch for ch in letters if not font.has_glyph(ord(ch))]


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _font_program(doc, xref):
    """(extension, font program) of a font in the document. Read once per font: its bytes never change during a job."""
    seen = doc.__dict__.setdefault('_font_programs', {})
    if xref not in seen:
        _name, ext, _type, buf = doc.extract_font(xref)
        seen[xref] = (ext, buf)
    return seen[xref]


@functools.lru_cache(maxsize=32)
def _font_on_disk(buf, ext):
    handle = tempfile.NamedTemporaryFile(suffix='.' + ext, delete=False)
    handle.write(buf)
    handle.close()
    atexit.register(_remove_quietly, handle.name)             # the server keeps running for days, so no file may outlive its request
    return handle.name


def _page_font_file(doc, page_no, font_name, allow_subset=False):
    """Write the page's own font to a temp file when it is a usable full font (or, with allow_subset, a subset); else None."""
    wanted = _clean(font_name)
    for item in doc[page_no].get_fonts(full=True):
        if not _same_font(_clean(item[3]), wanted):
            continue
        if _SUBSET_PREFIX.match(item[3]) and not allow_subset:
            return None
        try:
            ext, buf = _font_program(doc, item[0])
        except Exception:
            return None
        if not buf or ext not in ('ttf', 'otf'):
            return None
        return _font_on_disk(buf, ext)
    return None


def _lacking_in_subset(path, letters):
    """Letters a subset font cannot draw. A subset keeps only the shapes the page used, so a letter counts as present only
    when the font maps it to a glyph that has an outline. A font with no Unicode map lacks everything: it is not used."""
    try:
        from fontTools.ttLib import TTFont
        tt = TTFont(path, lazy=True)
        cmap = tt.getBestCmap() or {}
        glyf = tt['glyf'] if 'glyf' in tt else None
        if not cmap or glyf is None:
            return list(letters)
        lacking = []
        for ch in letters:
            name = cmap.get(ord(ch))
            if name is None or name not in glyf or glyf[name].numberOfContours == 0:
                lacking.append(ch)
        return lacking
    except Exception:
        return list(letters)


def choose_font(doc, page_no: int, line: dict, new_text: str, bold: bool, italic: bool, reuse_subset: bool = True) -> FontChoice:
    """One font for a whole edited line: the page's own full font, else its metric match, else a built-in."""
    import pymupdf
    letters = _letters(new_text)
    missing = []
    gap = []                  # letters a subset lacks: the stand-in can still draw them, so they are not reported as missing
    style_changed = bool(bold) != bool(line.get('bold')) or bool(italic) != bool(line.get('italic'))
    styled = ' bold' if bold else ''
    styled += ' italic' if italic else ''

    if line.get('embedded') and not line.get('subset') and not style_changed:
        path = _page_font_file(doc, page_no, line.get('font', ''))
        if path:
            lacking = _lacking(_open_font(path), letters)
            if not lacking:
                return FontChoice('page', line.get('font', ''), path, None, [], 'Used the font from this page')
            missing = lacking

    if reuse_subset and line.get('embedded') and line.get('subset') and not style_changed:
        path = _page_font_file(doc, page_no, line.get('font', ''), allow_subset=True)
        if path:
            lacking = _lacking_in_subset(path, letters)
            if not lacking:
                return FontChoice('page', line.get('font', ''), path, None, [], 'Used the font from this page')
            gap = lacking

    # Open fonts, best match first: the named metric match, then the open font for the font's class,
    # then DejaVu, which covers the most letters. The first one that has every letter wins.
    candidates = []
    named = substitute_for(line.get('font', ''), bool(bold), bool(italic))
    if named:
        candidates.append(named)
    for key in _CLASS_FONTS[_family_class(line.get('font', ''))]:
        cand = _family_font(key, bool(bold), bool(italic))
        if cand and all(cand.path != c.path for c in candidates):
            candidates.append(cand)
    best = None
    for cand in candidates:
        lacking = _lacking(_open_font(cand.path), letters)
        if not lacking:
            best = (cand, lacking)
            break
        if best is None or len(lacking) < len(best[1]):
            best = (cand, lacking)
    if best:
        cand, lacking = best
        gone = sorted(set(missing) | set(lacking))
        shown = _SUBSET_PREFIX.sub('', line.get('font', '')) or 'the page font'
        if style_changed:
            note = f'Used {cand.display}{styled}, because the page font has no such variant'
        elif missing or gap:
            note = f'Used {cand.display} because the page font does not include {len(missing or gap)} of the letters'
        elif _clean(cand.display) in _clean(shown):
            note = f'Used {cand.display}'
        else:
            note = f'Used {cand.display}, a close match for {shown}'
        if lacking:
            note += f'; {len(lacking)} letter{"s" if len(lacking) != 1 else ""} could not be drawn in any available font'
        return FontChoice('substitute', cand.display, cand.path, None, gone, note)

    # No font files on this machine at all: the built-in fonts, which only draw Latin-1 letters
    code = builtin_code(line.get('font', ''), bool(bold), bool(italic))
    lacking = [ch for ch in letters if ord(ch) > 255 or not _open_font(code, False).has_glyph(ord(ch))]
    gone = sorted(set(missing) | set(lacking))
    names = {'helv': 'Helvetica', 'hebo': 'Helvetica', 'heit': 'Helvetica', 'hebi': 'Helvetica',
             'tiro': 'Times', 'tibo': 'Times', 'tiit': 'Times', 'tibi': 'Times',
             'cour': 'Courier', 'cobo': 'Courier', 'coit': 'Courier', 'cobi': 'Courier'}
    note = f'Used {names[code]}{styled}'
    if gone:
        note += f'; {len(gone)} letter{"s" if len(gone) != 1 else ""} could not be drawn in any available font'
    return FontChoice('builtin', names[code], None, code, gone, note)


class Fit(NamedTuple):
    status: str                 # 'fits', 'shrunk' or 'skipped'
    size: float                 # the size to draw at
    scale: float                # size relative to the original
    reason: Optional[str]       # 'too-wide' when skipped


PAGE_MARGIN = 18.0       # points kept free at the right page edge
OBSTACLE_GAP = 2.0       # points kept free before the next text or picture
MIN_SCALE = 0.8          # never shrink below 80% of the original size
MIN_MATCH = 0.85         # a substitute font is never drawn smaller than 85% of the original size to match widths


def _room_to_the_right(page, bbox, origin_x):
    """Points available from the line's origin to the next thing on its row, or the page margin."""
    limit = page.rect.x1 - PAGE_MARGIN
    top, bottom, right = bbox[1], bbox[3], bbox[2]
    for x0, y0, x1, y1, *_ in page.get_text('words'):
        if x0 >= right - 0.5 and y0 < bottom and y1 > top:
            limit = min(limit, x0 - OBSTACLE_GAP)
    for info in page.get_image_info():
        x0, y0, x1, y1 = info['bbox']
        if x0 >= right - 0.5 and y0 < bottom and y1 > top:
            limit = min(limit, x0 - OBSTACLE_GAP)
    return limit - origin_x


def _measure(font, text, size):
    f = _open_font(font.fontfile) if font.fontfile else _open_font(font.builtin, False)
    return f.text_length(text, fontsize=size)


def fit_new_text(page, bbox: list, origin: list, new_text: str, font: FontChoice, size: float) -> Fit:
    """Does the new text fit on its row? Grow into free space, else shrink to at most 80%, else skip."""
    return _fit_width(page, bbox, origin, _measure(font, new_text, size), size)


def _fit_width(page, bbox, origin, width, size):
    room = _room_to_the_right(page, bbox, origin[0])
    if width <= room:
        return Fit('fits', size, 1.0, None)
    scale = room / width if width > 0 else 1.0
    if room > 0 and scale >= MIN_SCALE:
        shrunk = int(size * scale * 10) / 10.0          # round down to 0.1 pt so it surely fits
        return Fit('shrunk', shrunk, round(shrunk / size, 3), None)
    return Fit('skipped', size, 1.0, 'too-wide')


def _hex_rgb01(hex_str):
    h = (hex_str or '#000000').lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    n = int(h, 16)
    return ((n >> 16 & 255) / 255.0, (n >> 8 & 255) / 255.0, (n & 255) / 255.0)


def _report(edit_id, status, **over):
    base = {'id': edit_id, 'status': status, 'removed': False, 'fontSource': None, 'fontName': None,
            'missing': [], 'scale': 1.0, 'reason': None, 'note': ''}
    base.update(over)
    return base


def _same_style(e, line):
    """True when the edit asks for the line's own style, so each part of the line may keep its own."""
    return (bool(e.get('bold', line['bold'])) == line['bold'] and bool(e.get('italic', line['italic'])) == line['italic']
            and abs(float(e.get('size') or line['size']) - line['size']) < 0.05
            and str(e.get('color') or line['color']).lower() == line['color'].lower())


def _per_letter_styles(line):
    """(font, size, color, bold, italic, embedded, subset) for every letter of the line's text, whitespace collapsed like new text is."""
    letters, last_space = [], True
    for r in line['runs']:
        style = (r['font'], r['size'], r['color'], r['bold'], r['italic'], r['embedded'], r['subset'])
        for ch in r['text']:
            if ch.isspace():
                if not last_space:
                    letters.append((' ', style))
                last_space = True
            else:
                letters.append((ch, style))
                last_space = False
    if letters and letters[-1][0] == ' ':
        letters.pop()
    return letters


def styled_runs(line, new_text):
    """New text split into [(text, style)] so letters that were kept stay in their own style: the unchanged start and end
    of the line keep theirs, and what was typed in between takes the style of the letter before it. A line with one style,
    or text with nothing in common, is a single run in the line's own style."""
    dominant = tuple(line[k] for k in ('font', 'size', 'color', 'bold', 'italic', 'embedded', 'subset'))
    old = _per_letter_styles(line) if line.get('runs') else []
    old_text = ''.join(c for c, _ in old)
    if not old:
        return [(new_text, dominant)]
    if len({st for _, st in old}) == 1:
        return [(new_text, old[0][1])]
    p = 0
    while p < min(len(old_text), len(new_text)) and old_text[p] == new_text[p]:
        p += 1
    s = 0
    while s < min(len(old_text), len(new_text)) - p and old_text[len(old_text) - 1 - s] == new_text[len(new_text) - 1 - s]:
        s += 1
    if p + s == 0:
        return [(new_text, dominant)]
    middle = old[p - 1][1] if p else old[len(old_text) - s][1]
    out = []
    for i, ch in enumerate(new_text):
        if i < p:
            st = old[i][1]
        elif i >= len(new_text) - s:
            st = old[len(old_text) - (len(new_text) - i)][1]
        else:
            st = middle
        if out and out[-1][1] == st:
            out[-1] = (out[-1][0] + ch, st)
        else:
            out.append((ch, st))
    return out


def _plan(doc, pno, line, pieces, reuse_subset=True):
    """[(text, FontChoice, size, color)] for each piece of a line: the font each piece is drawn in."""
    drawn = []
    for text, (font, psize, color, pbold, pitalic, embedded, subset) in pieces:
        part = dict(line, font=font, size=psize, bold=pbold, italic=pitalic, embedded=embedded, subset=subset)
        drawn.append((text, choose_font(doc, pno, part, text, pbold, pitalic, reuse_subset), psize, color))
    return drawn


def _page_font_bytes(doc, page_no, font_name):
    """The page's own font program (a subset is fine here: only its letter shapes are read), or None."""
    wanted = _clean(font_name)
    for item in doc[page_no].get_fonts(full=True):
        if not _same_font(_clean(item[3]), wanted):
            continue
        try:
            ext, buf = _font_program(doc, item[0])
        except Exception:
            return None
        return buf if buf and ext in ('ttf', 'otf') else None
    return None


class _LetterShapes:
    """How far each letter of one font reaches below and above the line, as a fraction of the font size."""

    def __init__(self, source):
        from fontTools.ttLib import TTFont
        font = TTFont(source, lazy=True)
        self.cmap, self.glyphs, self.upm = font.getBestCmap(), font.getGlyphSet(), font['head'].unitsPerEm
        self.known = {}

    def reach(self, ch):
        if ch not in self.known:
            from fontTools.pens.boundsPen import BoundsPen
            name = self.cmap.get(ord(ch))
            bounds = None
            if name is not None:
                pen = BoundsPen(self.glyphs)
                self.glyphs[name].draw(pen)
                bounds = pen.bounds
            self.known[ch] = (bounds[1] / self.upm, bounds[3] / self.upm) if bounds else None
        return self.known[ch]


@functools.lru_cache(maxsize=32)
def _letter_shapes(font):
    """The shapes in a font file (a path) or font program (bytes), or None when it cannot be read."""
    try:
        import io
        return _LetterShapes(io.BytesIO(font) if isinstance(font, bytes) else font)
    except Exception:
        return None


def _glyph_height_ratio(page_font: bytes, substitute_path: str, text: str):
    """How tall the page font's letters in `text` are compared with the same letters in the substitute (1.0 = same height).
    Height is the whole letter extent, from the lowest descender to the tallest ascender, because that is what the eye reads as
    the size of a line. Only letters and digits both fonts have are counted. None when either font cannot be read."""
    try:
        page, sub = _letter_shapes(page_font), _letter_shapes(substitute_path)
        if not page or not sub:
            return None
        pairs = [(page.reach(ch), sub.reach(ch)) for ch in set(text) if ch.isalnum()]
        pairs = [(p, q) for p, q in pairs if p and q]
        if not pairs:
            return None
        extent_page = max(p[1] for p, _ in pairs) - min(p[0] for p, _ in pairs)
        extent_sub = max(q[1] for _, q in pairs) - min(q[0] for _, q in pairs)
        return extent_page / extent_sub if extent_sub > 0 else None
    except Exception:
        return None


def _size_factor(doc, pno, line, edit, size, font_name_on_page=None, reuse_subset=True):
    """How much smaller than the page's size a stand-in font must be drawn so the new text looks as big as the old.
    A page font like Franklin Gothic Book is narrower than, and has shorter letters than, the Arial-sized font that stands in
    for it, so at the same point size the edit looks bigger. This compares the line's own words in both fonts, by width (from the
    line's box) and by letter height (from the page's font program) and follows the height, within a limit on squeezing. 1.0 when the stand-in is already as small (a metric match, or the page's own font)."""
    old_text = re.sub(r'\s+', ' ', line['text']).strip()
    box_width = line['bbox'][2] - line['bbox'][0]
    if not old_text or box_width <= 0:
        return 1.0
    if _same_style(edit, line):
        pieces = styled_runs(line, old_text)
    else:
        pieces = [(old_text, (line['font'], size, line['color'], bool(edit.get('bold', line['bold'])), bool(edit.get('italic', line['italic'])),
                              line['embedded'], line['subset']))]
    drawn = _plan(doc, pno, line, pieces, reuse_subset)
    if any(c.source == 'page' for _, c, _, _ in drawn):
        return 1.0
    measured = sum(_measure(c, t, sz) for t, c, sz, _ in drawn)
    if measured <= 0:
        return 1.0
    width_ratio = box_width / measured
    height_ratio = None
    page_font = _page_font_bytes(doc, pno, font_name_on_page or line['font']) if line.get('embedded') else None
    stand_in = next((c.fontfile for _, c, _, _ in drawn if c.fontfile), None)
    if page_font and stand_in:
        height_ratio = _glyph_height_ratio(page_font, stand_in, old_text)
    # Match the height the eye reads, but never squeeze the letters narrower than 92% of the width the page gave them.
    factor = max(height_ratio, width_ratio * 0.92) if height_ratio else width_ratio
    return 1.0 if factor >= 0.99 else max(MIN_MATCH, factor)


MAX_STROKE = 0.025        # the most a stand-in font is thickened, as a fraction of its size (about 0.28 pt at 11 pt)
MIN_WEIGHT_GAP = 1.07     # only thicken a clear gap: the old line carries at least 7% more ink than the new one would


def _ink(page, rect):
    """Dark ink in a clip of a page, as area in square points, against the clip's own background. Colour independent."""
    import numpy as np
    import pymupdf
    pm = page.get_pixmap(dpi=300, clip=rect, colorspace=pymupdf.csGRAY)
    a = np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.w).astype(float)
    if a.size == 0:
        return 0.0
    bg = max(np.percentile(a, 95), 1.0)
    return float(np.clip(bg - a, 0, None).sum() / bg) / (300 / 72) ** 2


def _weight_boost(doc, pno, line, drawn):
    """Stroke width, as a fraction of the font size, that makes the stand-in font carry as much ink as the old line did.
    Stand-ins often have thinner strokes than the page's font, so an edited line looks lighter. This renders the old words
    from the page, and again in the stand-in at several stroke widths, and takes the smallest that matches. 0 when the
    weights already agree, when the page's own font is used, or when anything cannot be measured."""
    try:
        import pymupdf
        old_text = re.sub(r'\s+', ' ', line['text']).strip()
        if not old_text or any(c.source == 'page' for _, c, _, _ in drawn):
            return 0.0
        size = line['size']
        main = max(drawn, key=lambda d: len(d[0]))
        choice, psize = main[1], main[2]
        ox, oy = line['origin']
        x0, _y0, x1, _y1 = line['bbox']
        old = _ink(doc[pno], pymupdf.Rect(x0 + 0.5, oy - 0.75 * size, x1 - 0.5, oy + 0.2 * size))
        if old <= 0:
            return 0.0
        width = _measure(choice, old_text, psize)

        def candidate(stroke):
            scratch = pymupdf.open()
            pg = scratch.new_page(width=width + 40, height=size * 3)
            kw = {'fontname': choice.builtin or 'wt', 'fontfile': choice.fontfile}
            if stroke > 0:
                kw.update(render_mode=2, border_width=stroke, fill=_hex_rgb01(main[3]))
            pg.insert_text((20, size * 2), old_text, fontsize=psize, color=_hex_rgb01(main[3]), **kw)
            ink = _ink(pg, pymupdf.Rect(20.5, size * 2 - 0.75 * psize, 20 + width - 0.5, size * 2 + 0.2 * psize))
            scratch.close()
            return ink

        base = candidate(0)
        if base <= 0 or old / base < MIN_WEIGHT_GAP:
            return 0.0
        steps = 25
        for k in range(1, steps + 1):                     # fine steps: a hairline stroke adds ink quickly
            stroke = k * MAX_STROKE / steps
            if candidate(stroke) >= old * 0.97:        # aim a little under, so it never reads bolder than the original
                return stroke
        return MAX_STROKE
    except Exception:
        return 0.0


_PLAIN = {b'00a0': b'0020', b'2010': b'002d', b'00ad': b'002d', b'2011': b'002d'}
_SINGLE = re.compile(rb'^((<[0-9a-f]+>) (?:\2 )?<)(00a0|2010|00ad|2011)>', re.I | re.M)


def _first_font_number(doc):
    """A number no font name in the file uses yet. A file edited before still has the fonts of that edit, and PyMuPDF draws
    with the old font when a name comes back, whatever font it is given."""
    names = (f[4] for page in doc for f in page.get_fonts())
    used = [int(m.group(1)) for m in (re.match(r'^e[cd](\d+)x', name or '') for name in names) if m]
    return max(used, default=-1) + 1


def _plain_letters(doc):
    """Fonts often draw a hyphen and a blank with the same shape as their typographic cousins, and MuPDF then notes the cousin.
    Make the text we drew read back as what was typed, so searching and copying find it."""
    done = set()
    for page in doc:
        for xref, *_ , name, _encoding in (f[:6] for f in page.get_fonts()):
            if xref in done or not re.match(r'^(ed\d+x\d+r\d+|ec\d+x\d+)$', name or ''):
                continue
            done.add(xref)
            kind, value = doc.xref_get_key(xref, 'ToUnicode')
            if kind != 'xref':
                continue
            note = int(value.split()[0])
            old = doc.xref_stream(note)
            new = _SINGLE.sub(lambda m: m.group(1) + _PLAIN[m.group(3).lower()] + b'>', old)
            if new != old:
                doc.update_stream(note, new)


def _plan_cell(doc, pno, cells, cell, e, new_text):
    """How a table cell's new text is drawn: (report entry, [(x, baseline, words, font, size, color, stroke)] or None)."""
    import table_cells
    like = cells[cell['like']] if cell['empty'] else cell            # an empty cell is measured against the text it takes after
    top = like['bases'][0]
    line = dict(like, text=like['row_text'], bbox=[like['row_left'], top - like['size'], like['row_right'], top + .25 * like['size']],
                origin=[like['row_left'], top], runs=[])
    bold, italic = bool(e.get('bold', cell['bold'])), bool(e.get('italic', cell['italic']))
    size, color = float(e.get('size') or cell['size']), e.get('color') or cell['color']
    drawn = _plan(doc, pno, line, [(new_text, (cell['font'], size, color, bold, italic, cell['embedded'], cell['subset']))])
    choice = drawn[0][1]
    factor = _size_factor(doc, pno, line, e, size)
    size *= min(1.0, factor)
    stroke = _weight_boost(doc, pno, line, [(new_text, choice, size, color)])
    spot = table_cells.lay_out(cell, new_text, size, lambda text, shown: _measure(choice, text, shown))
    if spot is None:
        return _report(cell['id'], 'skipped', reason='too-wide', fontSource=choice.source, fontName=choice.name, missing=choice.missing,
                       note='The new text is too long for this cell; the cell was left unchanged'), None
    scale, rows = spot
    note = choice.note + ('' if scale == 1 else f'. Shrunk to {round(scale * 100)}% to fit the cell')
    return (_report(cell['id'], 'applied', fontSource=choice.source, fontName=choice.name, missing=choice.missing, scale=scale, note=note),
            [(x, y, words, choice, size * scale, color, stroke) for x, y, words in rows])


def put_back_links(page, before, cleared):
    """Removing old words also removes the links on them. The new words keep the link, unless the text was cleared."""
    left = {link['xref'] for link in page.get_links()}
    for link in before:
        spot = link['from']
        if link['xref'] in left or any(box.contains((spot.tl + spot.br) / 2) for box in cleared):
            continue
        try:
            page.insert_link(link)
        except Exception as err:                              # an unusual link: the words matter more
            print(f'[edit] page {page.number + 1}: a link was lost ({err})', file=sys.stderr)


def clear_overlays(page, boxes):
    """Remove the form fields and notes that touch a redaction. apply_redactions only cleans the page itself, so a filled field
    would keep its words in the file and even show them on top of the box, and a highlight would keep its comment."""
    from pymupdf import PDF_ANNOT_REDACT
    touched = lambda thing: any(box.intersects(thing.rect) for box in boxes)
    for field in [w for w in page.widgets() or [] if touched(w)]:
        page.delete_widget(field)
    for note in [a for a in page.annots() or [] if a.type[0] != PDF_ANNOT_REDACT and touched(a)]:
        page.delete_annot(note)


_SPOKEN = re.compile(rb'/ActualText\s*(?:<[0-9a-f\s]*>|\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\))', re.I | re.S)


def clear_spoken_text(page):
    """A page can carry the words of a passage a second time, for copying and reading aloud. apply_redactions takes the letters
    and leaves that copy, so it goes from every page that was redacted."""
    doc = page.parent
    for xref in {*page.get_contents(), *(x[0] for x in page.get_xobjects())}:
        old = doc.xref_stream(xref) or b''
        new = _SPOKEN.sub(b'', old)
        if new != old:
            doc.update_stream(xref, new)


def clear_descriptions(doc, pages):
    """The words of a redacted page can also sit in the document's structure, or in a list the page points to. Alternative
    texts on other pages stay."""
    here = {doc.page_xref(pno) for pno in pages}
    for xref in range(1, doc.xref_length()):
        try:
            text = doc.xref_object(xref, compressed=True)
            if re.search(r'/S\s*/', text) and re.search(r'/P \d+ 0 R', text) and doc.xref_get_key(xref, 'S')[0] == 'name':
                kind, page = doc.xref_get_key(xref, 'Pg')
                if kind != 'xref' or int(page.split()[0]) in here:
                    for key in ('ActualText', 'Alt', 'E'):
                        if doc.xref_get_key(xref, key)[0] != 'null':
                            doc.xref_set_key(xref, key, 'null')
            elif '/ActualText' in text:
                doc.update_object(xref, _SPOKEN.sub(b'', text.encode('utf-8', 'surrogateescape')).decode('utf-8', 'surrogateescape'))
        except Exception as err:                                  # a broken object nobody can read either
            print(f'[redact] object {xref} was left as it is ({err})', file=sys.stderr)


def _art_says_something(drawings, box):
    """Whether line art under this box may be content, such as letters drawn as shapes, a signature or a chart, and not just the
    ground behind it: a coloured page, a card or the lines of a table, whose pieces run on past the box."""
    from pymupdf import Rect
    for path in drawings:
        if box.contains(path['rect']) or not box.intersects(Rect(path['rect']) + (-.1, -.1, .1, .1)):
            continue                                              # goes with the box anyway, or is nowhere near it
        for kind, *shape in path['items']:
            points = Rect(shape[0]).quad if kind == 're' else shape[0] if kind == 'qu' else [p for p in shape if isinstance(p, tuple)]
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            around = Rect(min(xs) - .1, min(ys) - .1, max(xs) + .1, max(ys) + .1)
            if box.intersects(around) if kind == 'c' else box.contains(around):
                return True
    return False


def apply_edit_job(input_pdf: str, output_pdf: str, edits: list, redactions: list) -> list:
    """Text edits first (old text removed from the page, new text drawn at the same baseline), then
    redactions with true removal. Returns one report entry per edit, plus one per redaction that failed.
    The server trusts its own extraction: a line is found by its id, so a client cannot aim at other
    coordinates than the ones the server reported."""
    import pymupdf
    import table_cells
    lines, cells = {}, {}
    for pg in extract_lines(input_pdf)['pages']:
        for ln in pg['lines']:
            lines[ln['id']] = ln
        for cell in pg['cells']:
            cells[cell['id']] = cell
    doc, bare = pymupdf.open(input_pdf), _open_bare(input_pdf)
    report = []
    work = {}                                            # page number -> planned edits
    cell_work = {}                                       # page number -> planned cells
    for n, e in enumerate(edits):
        eid = e.get('id', f'edit{n}')
        cell_match = re.match(r'^p(\d+)c\d+$', str(eid))
        if cell_match:
            cell, pno = cells.get(eid), int(cell_match.group(1))
            if not cell or pno != e.get('page') or not cell['editable']:
                report.append(_report(eid, 'skipped', reason='unsupported', note='This cell cannot be edited'))
                continue
            new_text = re.sub(r'\s+', ' ', str(e.get('newText') or '')).strip()
            entry, rows = _plan_cell(doc, pno, cells, cell, e, new_text) if new_text else (_report(eid, 'applied', removed=True, note='Cell cleared'), [])
            report.append(entry)
            if rows is not None:
                cell_work.setdefault(pno, []).append((cell, rows))
            continue
        line = lines.get(eid)
        match = re.match(r'^p(\d+)l\d+$', str(eid))
        if not line or not match or int(match.group(1)) != e.get('page') or not line['editable']:
            report.append(_report(eid, 'skipped', reason='unsupported', note='This line cannot be edited'))
            continue
        pno = int(match.group(1))
        new_text = re.sub(r'\s+', ' ', str(e.get('newText') or '')).strip()
        if not new_text:
            work.setdefault(pno, []).append((eid, line, None, None, 1.0, 0.0))
            report.append(_report(eid, 'applied', removed=True, note='Line removed'))
            continue
        bold = bool(e.get('bold', line['bold']))
        italic = bool(e.get('italic', line['italic']))
        size = float(e.get('size') or line['size'])
        if _same_style(e, line):
            pieces = styled_runs(line, new_text)              # keep each part of the line in its own style
        else:
            pieces = [(new_text, (line['font'], size, e.get('color') or line['color'], bold, italic, line['embedded'], line['subset']))]
        drawn = _plan(doc, pno, line, pieces)
        factor = _size_factor(doc, pno, line, e, size)
        if factor < 1.0:                                  # a wider substitute font: draw smaller so the line looks the same size
            drawn = [(t, c, psz * factor, col) for t, c, psz, col in drawn]
        stroke = _weight_boost(doc, pno, line, drawn)     # measured on the page as it is now, before the old text is removed
        width = sum(_measure(c, t, sz) for t, c, sz, _ in drawn)
        fit = _fit_width(doc[pno], line['bbox'], line['origin'], width, size)
        main = max(drawn, key=lambda d: len(d[0]))[1]
        missing = sorted({ch for _, c, _, _ in drawn for ch in c.missing})
        if fit.status == 'skipped':
            report.append(_report(eid, 'skipped', reason=fit.reason, fontSource=main.source, fontName=main.name,
                                  missing=missing, note='The new text is too wide to fit; the line was left unchanged'))
            continue
        work.setdefault(pno, []).append((eid, line, new_text, drawn, fit.scale, stroke))
        notes = list(dict.fromkeys(c.note for _, c, _, _ in drawn))
        if factor < 1.0:
            notes.append(f'Sized to {round(factor * 100)}% so the line looks as big as the original')
        if stroke > 0:
            notes.append('Thickened slightly so it is as bold as the original')
        note = '. '.join(notes) + ('' if fit.status == 'fits' else f'. Shrunk to {round(fit.scale * 100)}% to fit')
        report.append(_report(eid, 'applied', fontSource=main.source, fontName=main.name,
                              missing=missing, scale=fit.scale, note=note))

    first = _first_font_number(doc)
    for pno in sorted({*work, *cell_work}):
        page, items, in_cells = doc[pno], work.get(pno, []), cell_work.get(pno, [])
        full = [cell for cell, _rows in in_cells if not cell['empty']]
        bands = []
        while full:
            bands, hurt = table_cells.bands(bare[pno], full)
            beside = [cells[f'p{pno}c{n}'] for n in sorted(hurt)]
            again = [(cell, _plan_cell(doc, pno, cells, cell, {}, cell['text'])[1]) for cell in beside if cell['editable']]
            again = [(cell, rows) for cell, rows in again if rows]
            if not again:
                break
            in_cells += again                             # each round adds cells, so this ends
            full += [cell for cell, _rows in again]
        for band in bands:
            page.add_redact_annot(pymupdf.Rect(*band), fill=False)
        for _eid, line, _text, _drawn, _scale, _stroke in items:
            x0, _y0, x1, _y1 = line['bbox']
            oy, size = line['origin'][1], line['size']
            # A thin band through the lower middle of the letters. Every old letter's box crosses it, but the lines above and
            # below, whose boxes overlap this one when text is set tightly (10 pt apart at 12 pt), do not.
            page.add_redact_annot(pymupdf.Rect(x0, oy - 0.26 * size, x1, oy - 0.14 * size), fill=False)     # no fill: the page keeps its own background
        links = page.get_links()
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        cleared = [line['bbox'] for _eid, line, text, *_ in items if text is None] + [cell['box'] for cell, rows in in_cells if not rows]
        put_back_links(page, links, [pymupdf.Rect(box) for box in cleared])
        for k, (_eid, line, text, drawn, scale, stroke) in enumerate(items):
            if text is None:
                continue
            x = line['origin'][0]
            for j, (piece, choice, psize, color) in enumerate(drawn):
                shown = psize * scale if scale == 1.0 else int(psize * scale * 10) / 10.0      # same rounding down as the fit
                extra = {'render_mode': 2, 'border_width': stroke, 'fill': _hex_rgb01(color)} if stroke > 0 else {}
                page.insert_text((x, line['origin'][1]), piece, fontsize=shown, color=_hex_rgb01(color),
                                 fontname=choice.builtin or f'ed{first + pno}x{k}r{j}', fontfile=choice.fontfile, **extra)
                x += _measure(choice, piece, shown)

        for k, (_cell, rows) in enumerate(in_cells):
            for x, y, words, choice, psize, color, stroke in rows:
                extra = {'render_mode': 2, 'border_width': stroke, 'fill': _hex_rgb01(color)} if stroke > 0 else {}
                page.insert_text((x, y), words, fontsize=psize, color=_hex_rgb01(color), fontname=choice.builtin or f'ec{first + pno}x{k}',
                                 fontfile=choice.fontfile, **extra)

    by_page = {}
    for r in redactions:
        pno = r.get('page')
        if not isinstance(pno, int) or not 0 <= pno < len(doc):
            report.append(_report(r.get('id', ''), 'skipped', reason='unsupported', note='This redaction is on a page that does not exist'))
            continue
        by_page.setdefault(pno, []).append(r)
    for pno, items in by_page.items():
        page, boxes = doc[pno], []
        turn, back = page.rotation, page.derotation_matrix
        page.set_rotation(0)                                      # PyMuPDF paints the box in the wrong place on a page that is both turned and cropped
        art = page.get_cdrawings()
        ground, content = pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
        for r in items:
            box = pymupdf.Rect(*r['bbox']) * back                     # the box is where it shows on screen; the page content is unrotated
            box.normalize()
            boxes.append((box, _hex_rgb01(r.get('color', '#000000')), content if _art_says_something(art, box) else ground))
        clear_overlays(page, [box for box, *_ in boxes])
        for kind in sorted({kind for *_, kind in boxes}, reverse=True):      # a removed drawing goes whole, so the ground is only taken when it must be
            for box, fill, which in boxes:
                if which == kind:
                    page.add_redact_annot(box, fill=fill)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=kind)
        clear_spoken_text(page)
        page.set_rotation(turn)
    if by_page:
        clear_descriptions(doc, by_page)

    try:
        _plain_letters(doc)
    except Exception as err:                              # only searching and copying would notice
        print(f'[edit] hyphens left as the font notes them ({err})', file=sys.stderr)
    doc.save(output_pdf, garbage=3, deflate=True)
    doc.close()
    return report
