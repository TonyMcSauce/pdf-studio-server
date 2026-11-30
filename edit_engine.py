"""
edit_engine.py: the Edit PDF engine behind /edit-pdf/lines and /edit-pdf/apply.

Finds editable text lines, chooses a font for edited text, fits it, and applies
text edits and then redactions with true content removal. No I/O beyond the
paths it is given.
"""
import os
import re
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
