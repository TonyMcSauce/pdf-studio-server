"""
in_sight.py: what can really be seen on a PDF page.

Some programs move part of a page by placing the whole page again and clipping away what they do not want. The clipped lines and
letters are still in the file, and pdf2docx and pdfplumber both read clipped lines as if they were on show; pdfplumber reads
clipped letters too. The helpers here leave out what is clipped, and keep one thing on purpose: the end of a word the page cuts off.
"""
from collections import Counter

SLIVER = .3           # points: the width given to a letter the page hides
SLACK = 1             # points: how far a shape may pass the edge of its clip before it is trimmed


def drawings(page):
    """The page's drawings as page.get_cdrawings() gives them, without what is clipped away. Also says whether any was."""
    from pymupdf import Rect
    clips, out, hidden = [], [], False
    for path in page.get_cdrawings(extended=True):
        level = path.get('level', 0)
        while clips and clips[-1][0] >= level:
            clips.pop()
        if path['type'] == 'clip':
            clips.append((level, Rect(path['scissor'])))                    # the scissor already counts the clips around it
            continue
        if path['type'] not in ('f', 's', 'fs'):
            continue
        if clips:
            clip, rect = clips[-1][1], Rect(path['rect'])
            wide = Rect(clip.x0 - SLACK, clip.y0 - SLACK, clip.x1 + SLACK, clip.y1 + SLACK)
            if not wide.contains(rect):
                hidden = True
                items = [kept for item in path['items'] for kept in [_trimmed(item, clip, wide)] if kept]
                if not items:
                    continue
                path = {**path, 'items': items, 'rect': tuple(_meet(rect, clip))}
        out.append(path)
    return out, hidden


def _meet(rect, clip):
    from pymupdf import Rect
    x0, x1 = (min(max(x, clip.x0), clip.x1) for x in (rect.x0, rect.x1))
    y0, y1 = (min(max(y, clip.y0), clip.y1) for y in (rect.y0, rect.y1))
    return Rect(x0, y0, x1, y1)


def _apart(box, clip):
    return box.x1 < clip.x0 or box.x0 > clip.x1 or box.y1 < clip.y0 or box.y0 > clip.y1


def _trimmed(item, clip, wide):
    """A piece of a drawing cut to its clip, or None when all of it is out of sight. Slanted and curved pieces stay whole."""
    from pymupdf import Rect
    if item[0] == 're':
        box = Rect(item[1])
        return None if _apart(box, wide) else ('re', tuple(_meet(box, clip)), *item[2:])
    points = [p for p in item[1:] if isinstance(p, (tuple, list)) and len(p) == 2]
    if item[0] != 'l' or len(points) != 2:
        return item
    (ax, ay), (bx, by) = points
    box = Rect(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
    if _apart(box, wide):
        return None
    if abs(ax - bx) > .1 and abs(ay - by) > .1:
        return item
    put = lambda x, y: (min(max(x, clip.x0), clip.x1), min(max(y, clip.y0), clip.y1))
    return ('l', put(ax, ay), put(bx, by), *item[3:])


def _at(c):
    return round(c['origin'][0], 1), round(c['origin'][1], 1), c['c']


def finish_words(blocks, page):
    """Give back the end of each word the page cuts off. A number wider than its spreadsheet column is stored in full, but its
    last digits are hidden, so 12345678901 reads as 1234567890. Only the word itself is completed: other hidden text stays out.

    A letter that was drawn more than once in the same place proves nothing, as the hidden letters may follow the copy that is
    out of sight. Nor does a letter with another one in sight right after it: that word is whole."""
    import pymupdf
    full = page.get_text('rawdict', flags=pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE)
    spans = [span for block in blocks for line in block.get('lines', ()) for span in line['spans']]
    seen, whole = set(), set()
    for block in blocks:
        for line in block.get('lines', ()):
            chars = [c for span in line['spans'] for c in span['chars']]
            seen.update(_at(c) for c in chars)
            whole.update(_at(c) for c, after in zip(chars, chars[1:])
                         if after['c'].strip() and abs(after['origin'][0] - c['bbox'][2]) < .5 and abs(after['origin'][1] - c['origin'][1]) < .5)
    drawn = Counter((round(c[2][0], 1), round(c[2][1], 1), chr(c[0])) for span in page.get_texttrace() for c in span['chars'] if c[0] > 0)
    rest = {}                                                               # a letter in sight -> the hidden letters right after it
    for block in full['blocks']:
        for line in block.get('lines', ()):
            for span in line['spans']:
                chars = span['chars']
                for i in range(1, len(chars)):
                    key = _at(chars[i - 1])
                    if (key not in seen or key in whole or drawn[key] > 1 or not chars[i - 1]['c'].strip() or _at(chars[i]) in seen
                            or abs(chars[i]['origin'][0] - chars[i - 1]['bbox'][2]) > .5):
                        continue
                    end = i
                    while end < len(chars) and chars[end]['c'].strip() and _at(chars[end]) not in seen:
                        end += 1
                    if end > i:
                        rest[key] = chars[i:end]
    if not rest:
        return blocks
    for span in spans:
        chars = []
        for c in span['chars']:
            chars.append(c)
            x0, y0, x1, y1 = c['bbox']
            for hidden in rest.get(_at(c), ()):                             # takes no room, so it stays in the cell of its word
                chars.append({**hidden, 'real': hidden['bbox'], 'bbox': (x1 - SLIVER, y0, x1, y1), 'origin': c['origin']})
        span['chars'] = chars
    return blocks


def show_only_visible(plumber_page, page):
    """Give a pdfplumber page just the letters and ruled lines in sight, for a page where lines are clipped away."""
    paths, hidden = drawings(page)
    if not hidden:
        return plumber_page
    import pymupdf
    high = float(plumber_page.height)
    top_of = float(plumber_page.initial_doctop)

    def thing(kind, box, **more):
        x0, top, x1, bottom = (float(v) for v in box)
        return {'object_type': kind, 'page_number': plumber_page.page_number, 'x0': x0, 'x1': x1, 'top': top, 'bottom': bottom,
                'y0': high - bottom, 'y1': high - top, 'doctop': top_of + top, 'width': x1 - x0, 'height': bottom - top, **more}

    rects = []
    for path in paths:
        for item in path['items']:
            if item[0] == 're':
                rects.append(thing('rect', item[1], fill='f' in path['type'], stroke='s' in path['type']))
            elif item[0] == 'l':
                (ax, ay), (bx, by) = item[1], item[2]
                if abs(ax - bx) < .1 or abs(ay - by) < .1:
                    rects.append(thing('rect', (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)), fill=False, stroke=True))
    blocks = page.get_text('rawdict', flags=pymupdf.TEXT_MEDIABOX_CLIP | pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE)['blocks']
    chars = [thing('char', c['bbox'], text=c['c'], fontname=span['font'], size=span['size'], upright=abs(line['dir'][1]) < .1)
             for block in finish_words(blocks, page) for line in block.get('lines', ()) for span in line['spans'] for c in span['chars']]
    plumber_page.flush_cache()
    plumber_page._objects = {'char': chars, 'rect': rects}
    return plumber_page
