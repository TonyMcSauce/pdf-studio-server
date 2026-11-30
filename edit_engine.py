"""
edit_engine.py: the Edit PDF engine behind /edit-pdf/lines and /edit-pdf/apply.

Finds editable text lines, chooses a font for edited text, fits it, and applies
text edits and then redactions with true content removal. No I/O beyond the
paths it is given.
"""
import os
import re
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
