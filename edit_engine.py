"""
edit_engine.py: the Edit PDF engine behind /edit-pdf/lines and /edit-pdf/apply.

Finds editable text lines, chooses a font for edited text, fits it, and applies
text edits and then redactions with true content removal. No I/O beyond the
paths it is given.
"""
import os
import re
import tempfile
import unicodedata
from typing import NamedTuple, Optional

FONT_DIRS = ('/usr/share/fonts/truetype/liberation', '/usr/share/fonts/truetype/crosextra')


class Substitute(NamedTuple):
    path: str
    display: str


# family key -> (file stem, display name, regular/bold/italic/bolditalic suffixes)
_FAMILIES = {
    'liberation-sans':  ('LiberationSans',  'Liberation Sans',  ('Regular', 'Bold', 'Italic', 'BoldItalic')),
    'liberation-serif': ('LiberationSerif', 'Liberation Serif', ('Regular', 'Bold', 'Italic', 'BoldItalic')),
    'liberation-mono':  ('LiberationMono',  'Liberation Mono',  ('Regular', 'Bold', 'Italic', 'BoldItalic')),
    'carlito':          ('Carlito',         'Carlito',          ('Regular', 'Bold', 'Italic', 'BoldItalic')),
    'caladea':          ('Caladea',         'Caladea',          ('Regular', 'Bold', 'Italic', 'BoldItalic')),
}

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
)

_SUBSET_PREFIX = re.compile(r'^[A-Z]{6}\+')


def _clean(name):
    """Lowercase family text with any subset prefix and spaces, hyphens and underscores removed."""
    return re.sub(r'[\s_\-]', '', _SUBSET_PREFIX.sub('', name or '')).lower()


def _find_font_file(stem, style):
    for folder in FONT_DIRS:
        path = os.path.join(folder, f'{stem}-{style}.ttf')
        if os.path.exists(path):
            return path
    return None


def substitute_for(font_name: str, bold: bool, italic: bool) -> Optional[Substitute]:
    """The metric-compatible open font for a page font, or None when there is no match."""
    name = _clean(font_name)
    key = next((fam for needle, fam in _MATCHES if needle in name), None)
    if key is None:
        return None
    stem, display, styles = _FAMILIES[key]
    style = styles[(1 if bold else 0) + (2 if italic else 0)]
    path = _find_font_file(stem, style)
    return Substitute(path, display) if path else None


def builtin_code(font_name: str, bold: bool, italic: bool) -> str:
    """PyMuPDF's built-in base-14 code (helv, tiro, cour and their styles) closest to a font name."""
    name = _clean(font_name)
    if 'courier' in name or 'mono' in name:
        row = ('cour', 'cobo', 'coit', 'cobi')
    elif 'times' in name or 'georgia' in name or 'serif' in name or 'roman' in name:
        row = ('tiro', 'tibo', 'tiit', 'tibi')
    else:
        row = ('helv', 'hebo', 'heit', 'hebi')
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


def extract_lines(pdf_path: str) -> dict:
    """Every text line of every page, with what the workspace needs to edit it. Blank lines are skipped."""
    import pymupdf
    doc = pymupdf.open(pdf_path)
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
                name = first.get('font', '')
                low = name.lower()
                info = fonts.get(_clean(name), {'embedded': False, 'subset': False})   # names differ in spaces and hyphens between the two lists
                dx, dy = line.get('dir', (1, 0))
                reason = None
                if page.rotation != 0:
                    reason = 'rotated-page'
                elif abs(dy) > 0.01 or dx < 0.99:
                    reason = 'vertical-text'
                elif _is_right_to_left(text):
                    reason = 'right-to-left'
                lines.append({
                    'id': lid,
                    'bbox': [float(v) for v in line['bbox']],
                    'origin': [float(v) for v in first['origin']],
                    'text': text,
                    'font': name,
                    'size': float(first.get('size', 12)),
                    'color': ink_hex(first.get('color', 0)),
                    'bold': bool(first.get('flags', 0) & 16) or 'bold' in low,
                    'italic': bool(first.get('flags', 0) & 2) or 'italic' in low or 'oblique' in low,
                    'embedded': info['embedded'],
                    'subset': info['subset'],
                    'editable': reason is None,
                    'reason': reason,
                })
        pages.append({'pageIndex': pno, 'width': float(page.rect.width), 'height': float(page.rect.height),
                      'rotation': int(page.rotation), 'lines': lines})
    doc.close()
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


def _lacking(font, letters):
    return [ch for ch in letters if not font.has_glyph(ord(ch))]


def _page_font_file(doc, page_no, font_name):
    """Write the page's own font to a temp file when it is a usable full font; else None."""
    wanted = _clean(font_name)
    for item in doc[page_no].get_fonts(full=True):
        if _clean(item[3]) != wanted:
            continue
        if _SUBSET_PREFIX.match(item[3]):
            return None
        try:
            _name, ext, _type, buf = doc.extract_font(item[0])
        except Exception:
            return None
        if not buf or ext not in ('ttf', 'otf'):
            return None
        handle = tempfile.NamedTemporaryFile(suffix='.' + ext, delete=False)
        handle.write(buf)
        handle.close()
        return handle.name
    return None


def choose_font(doc, page_no: int, line: dict, new_text: str, bold: bool, italic: bool) -> FontChoice:
    """One font for a whole edited line: the page's own full font, else its metric match, else a built-in."""
    import pymupdf
    letters = _letters(new_text)
    missing = []
    style_changed = bool(bold) != bool(line.get('bold')) or bool(italic) != bool(line.get('italic'))
    styled = ' bold' if bold else ''
    styled += ' italic' if italic else ''

    if line.get('embedded') and not line.get('subset') and not style_changed:
        path = _page_font_file(doc, page_no, line.get('font', ''))
        if path:
            lacking = _lacking(pymupdf.Font(fontfile=path), letters)
            if not lacking:
                return FontChoice('page', line.get('font', ''), path, None, [], 'Used the font from this page')
            missing = lacking

    sub = substitute_for(line.get('font', ''), bool(bold), bool(italic))
    if sub:
        lacking = _lacking(pymupdf.Font(fontfile=sub.path), letters)
        if not lacking:
            if style_changed:
                note = f'Used {sub.display}{styled}, because the page font has no such variant'
            elif missing:
                note = f'Used {sub.display} because the page font does not include {len(missing)} of the letters'
            else:
                note = f'Used {sub.display}, a close match for {_SUBSET_PREFIX.sub("", line.get("font", "")) or "the page font"}'
            return FontChoice('substitute', sub.display, sub.path, None, missing, note)

    code = builtin_code(line.get('font', ''), bool(bold), bool(italic))
    lacking = _lacking(pymupdf.Font(code), letters)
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
    import pymupdf
    f = pymupdf.Font(fontfile=font.fontfile) if font.fontfile else pymupdf.Font(font.builtin)
    return f.text_length(text, fontsize=size)


def fit_new_text(page, bbox: list, origin: list, new_text: str, font: FontChoice, size: float) -> Fit:
    """Does the new text fit on its row? Grow into free space, else shrink to at most 80%, else skip."""
    room = _room_to_the_right(page, bbox, origin[0])
    width = _measure(font, new_text, size)
    if width <= room:
        return Fit('fits', size, 1.0, None)
    scale = room / width if width > 0 else 1.0
    if room > 0 and scale >= MIN_SCALE:
        shrunk = int(size * scale * 10) / 10.0          # round down to 0.1 pt so it surely fits
        return Fit('shrunk', shrunk, round(shrunk / size, 3), None)
    return Fit('skipped', size, 1.0, 'too-wide')
