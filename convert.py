#!/usr/bin/env python3
"""
convert.py — PDF conversion helper
Usage:
  python3 convert.py word            input.pdf output.docx
  python3 convert.py excel           input.pdf output.xlsx
  python3 convert.py pptx            input.pdf output.pptx
  python3 convert.py encrypt         input.pdf output.pdf   (stdin: {"user": "...", "owner": "..."}; owner may be left out)
  python3 convert.py decrypt         input.pdf output.pdf   (stdin: {"password": "..."})
  python3 convert.py extract-text    input.pdf output.json
  python3 convert.py apply-text-edits input.pdf output.pdf edits.json
  python3 convert.py redact          input.pdf output.pdf redactions.json
  python3 convert.py edit-lines      input.pdf output.json
  python3 convert.py edit-apply      input.pdf output.pdf job.json   (job.json: {"edits": [...], "redactions": [...]}; the report goes to output.pdf.report.json)

Passwords come through stdin, never as arguments, which anyone on the machine could read in the process list.
"""
import sys
import contextlib
import io
import os
import json
import re
import math


FOR_PEOPLE = 'PDFSTUDIO_MESSAGE: '      # friendly-error.js passes on only the lines that start with this


class UserMessage(Exception):
    """A message written for the person using the app. Any other exception is technical: it goes to the server log only."""


UNREADABLE = "This file could not be read as a PDF. It may be damaged, so please try another copy."
LOCKED = {
    'encrypt': "This PDF already has a password. Unlock it first, then add a new one.",
    'redact': "This PDF is locked. Unlock it first, then redact it.",
    **dict.fromkeys(('extract-text', 'apply-text-edits', 'edit-lines', 'edit-apply'), "This PDF is locked. Unlock it first, then edit it."),
}
LOCKED_DEFAULT = "This PDF is locked. Unlock it first, then convert it."


def explain_failure(input_pdf, mode):
    """After a job failed: the message for a file that is locked or damaged, or None when the file looks fine."""
    import pymupdf
    pymupdf.TOOLS.mupdf_display_errors(False)
    try:
        doc = pymupdf.open(input_pdf, filetype='pdf')
    except Exception:
        return UNREADABLE
    with doc:
        if doc.needs_pass:
            return None if mode == 'decrypt' else LOCKED.get(mode, LOCKED_DEFAULT)
        return UNREADABLE if not doc.is_pdf or doc.page_count == 0 else None


# How far to turn a page, clockwise, so that text running this way (as seen on screen) reads normally
UPRIGHT_TURN = {(0, 1): 270, (0, -1): 90, (-1, 0): 180}


def _letters_by_direction(page):
    """How many letters run each way on the page as it is shown: (1, 0) normal, (0, 1) down, (0, -1) up, (-1, 0) upside down.
    Slanted text and true vertical writing (Japanese, for example) count under None."""
    import pymupdf
    m = page.rotation_matrix
    turn = pymupdf.Matrix(m.a, m.b, m.c, m.d, 0, 0)
    found = {}
    for block in page.get_text('dict', flags=0)['blocks']:
        for line in block.get('lines', ()):
            shown = pymupdf.Point(*line['dir']) * turn
            way = (round(shown.x), round(shown.y))
            if line.get('wmode') or abs(shown.x - way[0]) + abs(shown.y - way[1]) > 0.01:
                way = None
            count = sum(len(''.join(span['text'].split())) for span in line['spans'])
            found[way] = found.get(way, 0) + count
    return found


def turn_upright(doc, keeps_upward=False):
    """Turn each page whose text mostly runs sideways or upside down, because the converters lose or scramble such text.
    keeps_upward: the converter also reads text that runs up the page, so a page is left alone when turning it would lose more
    letters than it saves. Returns how many pages were turned."""
    turned = 0
    for page in doc:
        try:
            found = _letters_by_direction(page)
            way = max(UPRIGHT_TURN, key=lambda w: found.get(w, 0))
            if found.get(way, 0) * 2 <= sum(found.values()):
                continue
            if keeps_upward:
                rises_after = {(0, 1): (1, 0), (0, -1): (-1, 0), (-1, 0): (0, 1)}[way]       # what will run up the page once turned
                now = found.get((1, 0), 0) + found.get((0, -1), 0)
                if found[way] + found.get(rises_after, 0) < now:
                    continue
            page.set_rotation((page.rotation + UPRIGHT_TURN[way]) % 360)
            turned += 1
        except Exception as err:
            print(f"[upright] page {page.number + 1}: left as it is ({err})", file=sys.stderr)
    return turned


def to_word(input_pdf, output_docx):
    from pdf2docx import Converter
    import faster_word
    import tidy_word
    faster_word.apply()
    tidy_word.apply()

    cv = Converter(input_pdf)
    try:
        if not cv.fitz_doc.needs_pass:
            turn_upright(cv.fitz_doc, keeps_upward=True)
        # start=0, end=None converts every page.
        # multi_processing=True speeds up longer documents on multi-core hosts.
        cv.convert(output_docx, start=0, end=None)
    finally:
        cv.close()
    print(f"OK: {output_docx}")


@contextlib.contextmanager
def _seen_pages(source):
    """The same PDF opened with PyMuPDF, which can tell what is in sight. None when it cannot be opened."""
    import pymupdf
    try:
        doc = pymupdf.open(source) if isinstance(source, str) else pymupdf.open(stream=source.getvalue(), filetype='pdf')
        if doc.needs_pass:
            doc.close()
            doc = None
    except Exception:
        doc = None
    try:
        yield doc
    finally:
        if doc:
            doc.close()


def to_excel(input_pdf, output_xlsx):
    # Use pdfplumber to extract tables, write to xlsx with openpyxl
    import pdfplumber
    import openpyxl
    import pymupdf
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter
    from in_sight import show_only_visible
    from tidy_excel import tables_of
    source = input_pdf
    try:
        with pymupdf.open(input_pdf) as doc:
            if doc.is_pdf and not doc.needs_pass and turn_upright(doc):
                source = io.BytesIO(doc.tobytes())
    except Exception as err:                                  # pdfplumber may still manage with the file as it is
        print(f"[upright] pages left as they are ({err})", file=sys.stderr)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)  # remove default sheet
    with pdfplumber.open(source) as pdf, _seen_pages(source) as seen:
        for i, page in enumerate(pdf.pages):
            try:
                if seen:
                    page = show_only_visible(page, seen[i])
            except Exception as err:
                print(f"[excel] page {i+1} may include hidden text ({err})", file=sys.stderr)
            try:
                tables = tables_of(page)
            except Exception as err:                          # a plainer sheet is better than none
                print(f"[excel] page {i+1} read the plain way ({err})", file=sys.stderr)
                tables = [([], [[cell or '' for cell in row] for row in table]) for table in page.extract_tables()]
            ws = wb.create_sheet(title=f"Page {i+1}")
            if tables:
                at = 0
                for widths, rows in tables:
                    for row in rows:
                        at += 1
                        for k, text in enumerate(row, 1):
                            if text:
                                cell = ws.cell(at, k, xml_safe(text))
                                cell.data_type = 's'          # text such as "=5" stays text
                                if '\n' in text:
                                    cell.alignment = Alignment(wrap_text=True, vertical='top')
                    at += 1                                   # blank row between tables
                    for k, width in enumerate(widths, 1):     # columns as wide as on the page, about 5.5 points a character
                        column = ws.column_dimensions[get_column_letter(k)]
                        column.width = max(column.width if column.customWidth else 0, min(80, max(9, width / 5.5 + 1)))
            else:
                # No tables — extract raw text into column A
                text = page.extract_text() or ''
                for at, line in enumerate(text.split('\n'), 1):
                    if line:
                        ws.cell(at, 1, xml_safe(line)).data_type = 's'
    if not wb.sheetnames:
        wb.create_sheet("Sheet1")
    wb.save(output_xlsx)
    print(f"OK: {output_xlsx}")


def encrypt_pdf(input_pdf, output_pdf, user_pwd, owner_pwd):
    import pikepdf
    if max(len(user_pwd.encode()), len(owner_pwd.encode())) > 127:          # the most a PDF can hold: a longer one would lock the file for good
        raise UserMessage("This password is too long for a PDF. Please choose a shorter one.")
    with pikepdf.open(input_pdf) as pdf:
        pdf.save(output_pdf, encryption=pikepdf.Encryption(
            user=user_pwd, owner=owner_pwd, R=6
        ))
    print(f"OK: {output_pdf}")


def decrypt_pdf(input_pdf, output_pdf, current_pwd):
    import pikepdf
    try:
        # password="" also works here if the PDF only has owner-level
        # restrictions with no open password set.
        with pikepdf.open(input_pdf, password=current_pwd) as pdf:
            # Saving without an `encryption=` argument strips protection entirely.
            pdf.save(output_pdf)
    except pikepdf.PasswordError:
        raise UserMessage("Incorrect password.")
    print(f"OK: {output_pdf}")


# ══════════════════════════════════════════════════════════════
# EDIT TEXT + REDACT — both built on PyMuPDF (fitz), because its
# redaction API (add_redact_annot + apply_redactions) genuinely strips
# content from the page's data. This is the fix for the old client-side
# Redact tool, which only ever painted a box over content — the text
# was still there underneath, extractable by anyone who knew to look.
# ══════════════════════════════════════════════════════════════

def extract_text_spans(input_pdf, output_json):
    """Flatten every text span on every page into a simple list the
    frontend can turn into clickable overlay boxes. Span-level (not
    block/paragraph-level) granularity matches "click a line to edit it"
    better than a whole paragraph at once."""
    import fitz
    doc = fitz.open(input_pdf)
    pages_out = []
    for pno in range(len(doc)):
        page = doc[pno]
        raw = page.get_text("dict")
        spans_out = []
        for block in raw.get("blocks", []):
            if block.get("type") != 0:  # skip image blocks
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = span.get("text", "")
                    if not text.strip():
                        continue
                    spans_out.append({
                        "bbox":  list(span["bbox"]),  # [x0, y0, x1, y1], top-down, same convention pdf.js uses
                        "text":  text,
                        "font":  span.get("font", ""),
                        "size":  span.get("size", 12),
                        "color": span.get("color", 0),  # packed int RGB
                    })
        pages_out.append({
            "pageIndex": pno,
            "width":  page.rect.width,
            "height": page.rect.height,
            "spans":  spans_out,
        })
    doc.close()
    with open(output_json, "w", encoding="utf-8") as f:
        json.dump({"pages": pages_out}, f)
    print(f"OK: {output_json}")


def _map_font(font_name):
    """PyMuPDF's built-in fonts only cover Helvetica/Times/Courier
    families (keywords: helv/hebo/heit/hebi, tiro/tibo/tiit/tibi,
    cour/cobo/coit/cobi). Anything else (embedded/subset fonts, Calibri,
    Verdana, etc.) maps to its closest match by weight/style — same
    honest limitation as the client-side vector engine's font handling."""
    fn = (font_name or "").lower()
    bold   = "bold" in fn
    italic = "italic" in fn or "oblique" in fn

    if "courier" in fn or "mono" in fn:
        if bold and italic: return "cobi"
        if bold:             return "cobo"
        if italic:           return "coit"
        return "cour"
    if "times" in fn or "georgia" in fn or "serif" in fn or "roman" in fn:
        if bold and italic: return "tibi"
        if bold:             return "tibo"
        if italic:           return "tiit"
        return "tiro"
    # Default: Helvetica family — closest match for Arial/Calibri/Verdana/unknown
    if bold and italic: return "hebi"
    if bold:             return "hebo"
    if italic:           return "heit"
    return "helv"


def _color_int_to_rgb01(c):
    c = int(c or 0)
    return ((c >> 16 & 255) / 255.0, (c >> 8 & 255) / 255.0, (c & 255) / 255.0)


def _hex_to_rgb01(hex_str):
    hex_str = (hex_str or "#000000").lstrip("#")
    if len(hex_str) == 3:
        hex_str = "".join(ch * 2 for ch in hex_str)
    return _color_int_to_rgb01(int(hex_str, 16))


def _sample_background_color(page, rect, margin=2):
    """Best-effort background color for a text box, sampled BEFORE that
    box is redacted (once redacted, the pixels are already blank, so this
    has to run first). Renders a small region around the box and picks
    the most common pixel color rather than a single point sample, since
    the background dominates the box and a single sampled pixel could
    easily land on a stray bit of ink. Falls back to white on any
    failure — a wrong-but-plausible guess beats a crash."""
    import fitz  # local import — this file scopes fitz per-function so CLI
                 # modes that don't need it (word/excel/encrypt/decrypt) stay light
    try:
        clip = fitz.Rect(rect.x0 - margin, rect.y0 - margin, rect.x1 + margin, rect.y1 + margin) & page.rect
        if clip.is_empty:
            return (1, 1, 1)
        pix = page.get_pixmap(clip=clip, dpi=72)
        samples, n = pix.samples, pix.n
        total_px = pix.width * pix.height
        if total_px == 0:
            return (1, 1, 1)
        step = max(1, total_px // 400)  # cap sampling cost on larger boxes
        from collections import Counter
        counts = Counter()
        for i in range(0, len(samples) - n + 1, n * step):
            counts[(samples[i], samples[i + 1], samples[i + 2])] += 1
        if not counts:
            return (1, 1, 1)
        (r, g, b), _ = counts.most_common(1)[0]
        return (r / 255.0, g / 255.0, b / 255.0)
    except Exception:
        return (1, 1, 1)


def _font_descender_fraction(fontname):
    """Real per-font descender (fraction of 1 em, e.g. Helvetica ≈ -0.207)
    for accurate baseline placement, instead of one guessed constant that
    doesn't account for how fonts actually differ."""
    import fitz
    try:
        return abs(fitz.Font(fontname).descender)
    except Exception:
        return 0.2  # reasonable generic fallback if metrics aren't available


def apply_text_edits(input_pdf, output_pdf, edits_json_path):
    """Each edit genuinely removes the old text (via real redaction, not
    a box painted on top) and draws the replacement in its place. No
    reflow: if the new text is wider than the original box, font size
    auto-shrinks down to a floor of 60% of the original size, then clips
    — the same documented behavior as every other "quick edit" PDF tool.
    The redacted area is filled with the page's own sampled background
    color (not hardcoded white), and the replacement's baseline uses the
    actual font's descender metric rather than a flat approximation."""
    import fitz
    with open(edits_json_path, "r", encoding="utf-8") as f:
        edits = json.load(f)

    doc = fitz.open(input_pdf)
    by_page = {}
    for e in edits:
        by_page.setdefault(int(e["page"]), []).append(e)

    for pno, page_edits in by_page.items():
        page = doc[pno]

        # Sample every edit's background BEFORE any redaction touches this
        # page — order matters, once apply_redactions() runs, the "before"
        # pixels are gone for every box on the page, not just the one that
        # triggered it.
        bg_fills = []
        for e in page_edits:
            rect = fitz.Rect(*e["bbox"])
            bg_fills.append(_sample_background_color(page, rect))
            page.add_redact_annot(rect, fill=bg_fills[-1])
        page.apply_redactions()

        for e, bg in zip(page_edits, bg_fills):
            new_text = (e.get("newText") or "").strip()
            if not new_text:
                continue
            rect     = fitz.Rect(*e["bbox"])
            fontname = _map_font(e.get("font", ""))
            color    = _color_int_to_rgb01(e.get("color", 0))
            size     = float(e.get("size", 12)) or 12.0
            min_size = max(4.0, size * 0.6)

            fit_size = size
            while fit_size > min_size:
                tw = fitz.get_text_length(new_text, fontname=fontname, fontsize=fit_size)
                if tw <= rect.width:
                    break
                fit_size -= 0.5

            # insert_text() draws at an exact baseline point rather than
            # trying to "fit" into a box — insert_textbox() was used here
            # originally, but it silently draws NOTHING when it judges the
            # text won't cleanly fit, which is exactly what was happening:
            # PyMuPDF's span bboxes are cropped tight to the glyph ink with
            # no line-height padding, so insert_textbox kept rejecting
            # perfectly reasonable single-line replacements.
            baseline_y = rect.y1 - _font_descender_fraction(fontname) * fit_size
            page.insert_text((rect.x0, baseline_y), new_text, fontsize=fit_size, fontname=fontname, color=color)

    doc.save(output_pdf, garbage=3, deflate=True)        # garbage: the old words would otherwise stay in the file, out of use but readable
    doc.close()
    print(f"OK: {output_pdf}")


def redact_apply(input_pdf, output_pdf, redactions_json_path):
    """TRUE redaction — genuinely strips content in each box, then fills
    it with the requested solid color. This replaces the old client-side
    Redact tool, which only ever painted a box over content on a canvas;
    the original text was still present in the exported PDF underneath
    it, extractable by anyone who selected it. This does not have that
    problem — apply_redactions() removes the underlying content stream
    data in the box, not just its visual appearance."""
    import fitz
    from edit_engine import clear_descriptions, clear_overlays, clear_spoken_text
    with open(redactions_json_path, "r", encoding="utf-8") as f:
        redactions = json.load(f)

    doc = fitz.open(input_pdf)
    by_page = {}
    for r in redactions:
        by_page.setdefault(int(r["page"]), []).append(r)

    for pno, page_reds in by_page.items():
        page = doc[pno]
        for r in page_reds:
            fill = _hex_to_rgb01(r.get("color", "#000000"))
            page.add_redact_annot(fitz.Rect(*r["bbox"]), fill=fill)
        clear_overlays(page, [fitz.Rect(*r["bbox"]) for r in page_reds])
        page.apply_redactions()
        clear_spoken_text(page)
    clear_descriptions(doc, by_page)

    doc.save(output_pdf, garbage=3, deflate=True)        # garbage: the page as it was would otherwise stay in the file, out of use but readable
    doc.close()
    print(f"OK: {output_pdf}")


# ── PDF to PowerPoint ───────────────────────────────────────────────────────
EMU_PER_PT = 12700
MAX_PNG_BYTES = 800000          # bigger page pictures are saved as JPEG
MAX_PIXELS = 20000000           # picture size budget per page (about 60 MB of RGB), keeps big pages within memory
MAX_PAGES = 150                 # keeps a whole deck under Render's 512 MB
MIN_SLIDE_PT, MAX_SLIDE_PT = 72, 4032    # PowerPoint accepts slides from 1 to 56 inches

_CONTROL = re.compile('[\x00-\x1f\x7f]')
_XML_BAD = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]')

def xml_safe(text):
    """Drop characters XML 1.0 cannot hold, which python-pptx refuses."""
    return _XML_BAD.sub('', text)

def clean_font_name(name):
    """Font name as PowerPoint knows it: no subset prefix, style or MT/PS suffix, standard PDF fonts mapped to
    common ones, run-together names split into words (SegoeUI becomes Segoe UI)."""
    name = _CONTROL.sub('', name or '')
    base = re.split(r'[-,]', re.sub(r'^[A-Z]{6}\+', '', name), maxsplit=1)[0].strip()
    base = re.sub(r'(PSMT|MT|PS)$', '', base)
    low = base.lower()
    if not base or low == 'helvetica':
        return 'Arial'
    if low == 'times' or low.startswith('timesnewroman'):
        return 'Times New Roman'
    if low == 'courier':
        return 'Courier New'
    return re.sub(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', base)

def rgb_from_int(color):
    """PyMuPDF packs a colour as 0xRRGGBB."""
    return ((color >> 16) & 255, (color >> 8) & 255, color & 255)

def is_horizontal(dx, dy):
    """True when a text direction points left to right, within 1 degree."""
    return dx > 0 and abs(math.degrees(math.atan2(dy, dx))) <= 1.0

def font_points(size, fit):
    """Font size on the slide, kept inside what PowerPoint accepts (1 to 4000 pt)."""
    return min(max(size * fit, 1), 4000)

def render_scale(width, height):
    """2x (144 DPI), or less for a page so big that the picture would pass the pixel budget."""
    return min(2.0, math.sqrt(MAX_PIXELS / max(width * height, 1)))

def encode_background(pix):
    """Bytes and file type for a page picture: PNG, or JPEG when the PNG would be large (photos, scans)."""
    png = pix.tobytes('png')
    if len(png) <= MAX_PNG_BYTES:
        return png, 'png'
    return pix.tobytes('jpeg', jpg_quality=82), 'jpg'

def covered_chars(page):
    """Letters hidden under a solid black box that was drawn after them: a fake redaction, which hides text on the
    page but leaves it in the file. Keys are (letter, x, y) of each letter's origin, rounded to a tenth of a point.
    Only boxes that are nearly black and fully opaque count, and only for text drawn before the box, so white text on
    a dark banner (box first, text after) and decorative shapes are untouched."""
    import pymupdf
    try:
        boxes = []
        for d in page.get_drawings():
            fill = d.get('fill')
            if not fill or (d.get('fill_opacity') if d.get('fill_opacity') is not None else 1) < 0.95 or max(fill) > 0.15:
                continue
            if not all(item[0] in ('re', 'qu') for item in d['items']):           # a plain rectangle, not a shape
                continue
            boxes.append((d['seqno'], pymupdf.Rect(d['rect'])))
        if not boxes:
            return set()
        hidden = set()
        for span in page.get_texttrace():
            for letter, _glyph, origin, bbox in span['chars']:
                centre = pymupdf.Point((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
                if any(seq > span['seqno'] and rect.contains(centre) for seq, rect in boxes):
                    hidden.add((chr(letter), round(origin[0], 1), round(origin[1], 1)))
        return hidden
    except Exception as err:
        print(f"[pptx] page {page.number + 1}: could not look for covered text ({err})", file=sys.stderr)
        return set()

def horizontal_lines(page):
    """Text lines that can become text boxes: visible, reading left to right as displayed, not form-field values,
    and not touching any slanted or vertical text (a watermark, a rotated label). Those stay in the picture, because
    removing text from the picture also removes any glyph it overlaps."""
    import pymupdf
    to_view = page.rotation_matrix
    origin = pymupdf.Point(0, 0) * to_view

    def horizontal(line):
        shown = pymupdf.Point(*line['dir']) * to_view
        return is_horizontal(shown.x - origin.x, shown.y - origin.y)

    try:
        widgets = [w.rect for w in (page.widgets() or [])]
    except Exception:
        widgets = []

    hidden = covered_chars(page)
    raw_blocks = page.get_text('rawdict')['blocks']
    candidates, slanted = [], False
    for block in raw_blocks:
        if block.get('type') != 0:
            continue
        for line in block['lines']:
            if horizontal(line):
                candidates.append(line)
            else:
                slanted = True

    blockers = []
    if slanted:
        for block in raw_blocks:
            if block.get('type') != 0:
                continue
            for line in block['lines']:
                if not horizontal(line):
                    blockers += [pymupdf.Rect(ch['bbox']) for sp in line['spans'] for ch in sp['chars']]

    lines = []
    for line in candidates:
        def shown(sp):                                                             # the span's letters, minus any hidden under a black box
            return xml_safe(''.join(ch['c'] for ch in sp['chars']
                                    if (ch['c'], round(ch['origin'][0], 1), round(ch['origin'][1], 1)) not in hidden))
        spans = [dict(sp, text=shown(sp)) for sp in line['spans']
                 if sp.get('alpha', 255) != 0 and shown(sp)]                       # alpha 0 is invisible OCR text
        if not ''.join(sp['text'] for sp in spans).strip():
            continue
        raw = pymupdf.Rect(line['bbox'])
        if any(w.intersects(raw) for w in widgets) or any(b.intersects(raw) for b in blockers):
            continue
        lines.append({'raw_rect': raw, 'rect': raw * to_view, 'spans': spans})
    return lines

def _copy_layers(src, dst):
    """insert_pdf leaves out the catalog's layer settings, so layers that are switched off would show.
    Rebuild them on the copy, matching layers by name."""
    off_names = [info['name'] for _, info in sorted((src.get_ocgs() or {}).items()) if not info.get('on', True)]
    if not off_names:
        return
    copied = [x for x in range(1, dst.xref_length()) if dst.xref_get_key(x, 'Type') == ('name', '/OCG')]
    if not copied:
        return
    names = {x: dst.xref_get_key(x, 'Name')[1].strip('()') for x in copied}
    off = []
    for name in off_names:
        match = next((x for x in copied if names[x] == name and x not in off), None)
        if match:
            off.append(match)
    refs = lambda xs: ' '.join(f'{x} 0 R' for x in xs)
    dst.xref_set_key(dst.pdf_catalog(), 'OCProperties',
                     f'<< /OCGs [{refs(copied)}] /D << /Order [{refs(copied)}] /OFF [{refs(off)}] >> >>')

def render_page(page, scale=None):
    """The whole page as a picture."""
    import pymupdf
    if scale is None:
        scale = render_scale(page.rect.width, page.rect.height)
    return encode_background(page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)))

def render_page_without_text(page, lines, scale=None):
    """The page as a picture with the given text lines removed, photos and graphics untouched.
    Works on a one-page copy so `page` itself is never changed."""
    import pymupdf
    if scale is None:
        scale = render_scale(page.rect.width, page.rect.height)
    scratch = pymupdf.open()
    try:
        scratch.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        try:
            _copy_layers(page.parent, scratch)
        except Exception as err:
            print(f"[pptx] page {page.number + 1}: layer settings not copied ({err})", file=sys.stderr)
        copy = scratch[0]
        for line in lines:
            copy.add_redact_annot(line['raw_rect'], fill=False)
        copy.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        return render_page(copy, scale)
    finally:
        scratch.close()

def _clear_slide(slide):
    for shape in list(slide.shapes):
        shape._element.getparent().remove(shape._element)

def _fill_slide(slide, page, slide_w, slide_h, with_text):
    """Picture of the page, plus a text box per line when with_text. Raises if anything goes wrong."""
    from io import BytesIO
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
    from pptx.util import Emu, Pt

    pw, ph = page.rect.width, page.rect.height
    fit = min(slide_w / pw, slide_h / ph)
    ox, oy = (slide_w - pw * fit) / 2, (slide_h - ph * fit) / 2
    lines = horizontal_lines(page) if with_text else []
    data, _ = render_page_without_text(page, lines) if lines else render_page(page)
    slide.shapes.add_picture(BytesIO(data), Emu(round(ox * EMU_PER_PT)), Emu(round(oy * EMU_PER_PT)),
                             Emu(round(pw * fit * EMU_PER_PT)), Emu(round(ph * fit * EMU_PER_PT)))
    for line in lines:
        r = line['rect']
        x0, y0, x1, y1 = ox + r.x0 * fit, oy + r.y0 * fit, ox + r.x1 * fit, oy + r.y1 * fit
        if x1 < 0 or y1 < 0 or x0 > slide_w or y0 > slide_h:
            continue                                   # entirely off the slide
        box = slide.shapes.add_textbox(Emu(round(x0 * EMU_PER_PT)), Emu(round(y0 * EMU_PER_PT)),
                                       Emu(round((x1 - x0) * EMU_PER_PT)), Emu(round((y1 - y0) * EMU_PER_PT)))
        frame = box.text_frame
        frame.word_wrap = False
        frame.auto_size = MSO_AUTO_SIZE.NONE
        frame.vertical_anchor = MSO_ANCHOR.TOP
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        paragraph = frame.paragraphs[0]
        for span in line['spans']:
            run = paragraph.add_run()
            run.text = span['text']
            run.font.name = clean_font_name(span['font'])
            run.font.size = Pt(font_points(span['size'], fit))
            run.font.bold = bool(span['flags'] & 16)
            run.font.italic = bool(span['flags'] & 2)
            run.font.color.rgb = RGBColor(*rgb_from_int(span['color']))

def to_pptx(input_pdf, output_pptx):
    """One slide per page: a text-free picture of the page with each line of text on top as an editable text box.
    A page that cannot be converted that way falls back to a plain picture, and as a last resort to a blank slide,
    so one bad page never fails the deck."""
    import pymupdf
    from pptx import Presentation
    from pptx.util import Emu

    pymupdf.TOOLS.mupdf_display_errors(False)          # keep MuPDF's own messages out of our output
    try:
        doc = pymupdf.open(input_pdf)
    except Exception:
        raise UserMessage(UNREADABLE)
    if doc.needs_pass:
        raise UserMessage(LOCKED_DEFAULT)
    if not doc.is_pdf or doc.page_count == 0:                # PyMuPDF also opens images and other formats
        raise UserMessage(UNREADABLE)
    if doc.page_count > MAX_PAGES:
        raise UserMessage(f"This PDF has {doc.page_count} pages. Please split it into parts of {MAX_PAGES} pages or fewer, then convert each part.")

    turn_upright(doc)

    # A deck has one slide size: the first page's, kept inside what PowerPoint accepts.
    # Pages of other sizes are scaled to fit and centered.
    first = doc[0].rect
    slide_w = min(max(first.width, MIN_SLIDE_PT), MAX_SLIDE_PT)
    slide_h = min(max(first.height, MIN_SLIDE_PT), MAX_SLIDE_PT)
    prs = Presentation()
    prs.slide_width = Emu(round(slide_w * EMU_PER_PT))
    prs.slide_height = Emu(round(slide_h * EMU_PER_PT))
    blank = prs.slide_layouts[6]

    for page in doc:
        slide = prs.slides.add_slide(blank)
        try:
            _fill_slide(slide, page, slide_w, slide_h, with_text=True)
        except Exception as err:
            print(f"[pptx] page {page.number + 1}: using a full page picture ({err})", file=sys.stderr)
            _clear_slide(slide)
            try:
                _fill_slide(slide, page, slide_w, slide_h, with_text=False)
            except Exception as err2:
                print(f"[pptx] page {page.number + 1}: left blank ({err2})", file=sys.stderr)
                _clear_slide(slide)
        pymupdf.TOOLS.store_shrink(100)                # hand MuPDF's cache back, page by page

    prs.save(output_pptx)
    print(f"OK: {output_pptx}")

if __name__ == '__main__':
    if len(sys.argv) < 4:
        print("Usage: convert.py <mode> <input.pdf> <out> [extra args]", file=sys.stderr)
        sys.exit(1)
    mode, inp, out = sys.argv[1], sys.argv[2], sys.argv[3]
    if not os.path.exists(inp):
        print(f"Input file not found: {inp}", file=sys.stderr)
        sys.exit(1)
    try:
        if mode == 'word':
            to_word(inp, out)
        elif mode == 'excel':
            to_excel(inp, out)
        elif mode == 'pptx':
            to_pptx(inp, out)
        elif mode == 'encrypt':
            secrets = json.load(sys.stdin.buffer)
            encrypt_pdf(inp, out, secrets['user'], secrets.get('owner', secrets['user']))
        elif mode == 'decrypt':
            decrypt_pdf(inp, out, json.load(sys.stdin.buffer)['password'])
        elif mode == 'extract-text':
            extract_text_spans(inp, out)
        elif mode == 'apply-text-edits':
            edits_path = sys.argv[4]
            apply_text_edits(inp, out, edits_path)
        elif mode == 'redact':
            redactions_path = sys.argv[4]
            redact_apply(inp, out, redactions_path)
        elif mode == 'edit-lines':
            import edit_engine
            with open(out, 'w', encoding='utf-8') as f:
                json.dump(edit_engine.extract_lines(inp), f)
            print(f"OK: {out}")
        elif mode == 'edit-apply':
            import edit_engine
            with open(sys.argv[4], 'r', encoding='utf-8') as f:
                job = json.load(f)
            report = edit_engine.apply_edit_job(inp, out, job.get('edits') or [], job.get('redactions') or [])
            with open(out + '.report.json', 'w', encoding='utf-8') as f:
                json.dump(report, f)
            print(f"OK: {out}")
        else:
            print(f"Unknown mode: {mode}", file=sys.stderr)
            sys.exit(1)
    except UserMessage as message:
        print(f"{FOR_PEOPLE}{message}", file=sys.stderr)
        sys.exit(1)
    except Exception:
        import traceback
        traceback.print_exc()
        try:
            message = explain_failure(inp, mode)
        except Exception:
            message = None
        if message:
            print(f"{FOR_PEOPLE}{message}", file=sys.stderr)
        sys.exit(1)
