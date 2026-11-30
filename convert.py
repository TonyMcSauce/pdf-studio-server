#!/usr/bin/env python3
"""
convert.py — PDF conversion helper
Usage:
  python3 convert.py word    input.pdf output.docx
  python3 convert.py excel   input.pdf output.xlsx
  python3 convert.py encrypt input.pdf output.pdf user_pwd [owner_pwd]
"""
import sys
import os
import re
import math

def to_word(input_pdf, output_docx):
    import fitz  # pymupdf
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc_in = fitz.open(input_pdf)
    doc_out = Document()

    # Set narrow margins
    from docx.shared import Inches
    for section in doc_out.sections:
        section.top_margin    = Inches(0.75)
        section.bottom_margin = Inches(0.75)
        section.left_margin   = Inches(1.0)
        section.right_margin  = Inches(1.0)

    for page_num, page in enumerate(doc_in):
        if page_num > 0:
            doc_out.add_page_break()

        blocks = page.get_text("dict")["blocks"]
        for block in blocks:
            if block["type"] != 0:  # skip image blocks
                continue
            for line in block["lines"]:
                line_text = ""
                is_bold = False
                is_large = False
                for span in line["spans"]:
                    line_text += span["text"]
                    if "bold" in span["font"].lower() or span["flags"] & 2**4:
                        is_bold = True
                    if span["size"] > 13:
                        is_large = True

                line_text = line_text.strip()
                if not line_text:
                    continue

                para = doc_out.add_paragraph()
                run = para.add_run(line_text)
                run.bold = is_bold
                run.font.size = Pt(12 if is_large else 10)

    doc_in.close()
    doc_out.save(output_docx)
    print(f"OK: {output_docx}")

def to_excel(input_pdf, output_xlsx):
    # Use pdfplumber to extract tables, write to xlsx with openpyxl
    import pdfplumber
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)  # remove default sheet

    with pdfplumber.open(input_pdf) as pdf:
        for i, page in enumerate(pdf.pages):
            tables = page.extract_tables()
            ws = wb.create_sheet(title=f"Page {i+1}")
            if tables:
                for table in tables:
                    for row in table:
                        ws.append([cell or '' for cell in row])
                    ws.append([])  # blank row between tables
            else:
                # No tables — extract raw text into column A
                text = page.extract_text() or ''
                for line in text.split('\n'):
                    ws.append([line])

    if not wb.sheetnames:
        wb.create_sheet("Sheet1")

    wb.save(output_xlsx)
    print(f"OK: {output_xlsx}")

def encrypt_pdf(input_pdf, output_pdf, user_pwd, owner_pwd):
    import pikepdf
    with pikepdf.open(input_pdf) as pdf:
        pdf.save(output_pdf, encryption=pikepdf.Encryption(
            user=user_pwd, owner=owner_pwd, R=6
        ))
    print(f"OK: {output_pdf}")

def decrypt_pdf(input_pdf, output_pdf, pwd):
    import pikepdf
    try:
        pdf = pikepdf.open(input_pdf, password=pwd)
    except pikepdf.PasswordError:
        raise Exception("Incorrect password")
    with pdf:
        pdf.save(output_pdf)   # saved without encryption, so it opens with no password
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

    candidates, slanted = [], False
    for block in page.get_text('dict')['blocks']:
        if block.get('type') != 0:
            continue
        for line in block['lines']:
            if horizontal(line):
                candidates.append(line)
            else:
                slanted = True

    blockers = []
    if slanted:
        for block in page.get_text('rawdict')['blocks']:
            if block.get('type') != 0:
                continue
            for line in block['lines']:
                if not horizontal(line):
                    blockers += [pymupdf.Rect(ch['bbox']) for sp in line['spans'] for ch in sp['chars']]

    lines = []
    for line in candidates:
        spans = [dict(sp, text=xml_safe(sp['text'])) for sp in line['spans']
                 if sp.get('alpha', 255) != 0 and xml_safe(sp['text'])]            # alpha 0 is invisible OCR text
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
        raise Exception("This file could not be read as a PDF.")
    if doc.needs_pass:
        raise Exception("This PDF is locked. Unlock it first, then convert it.")
    if not doc.is_pdf or doc.page_count == 0:                # PyMuPDF also opens images and other formats
        raise Exception("This file could not be read as a PDF.")
    if doc.page_count > MAX_PAGES:
        raise Exception(f"This PDF has {doc.page_count} pages. Please split it into parts of {MAX_PAGES} pages or fewer, then convert each part.")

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
        print("Usage: convert.py <word|excel|pptx|encrypt|decrypt> <input.pdf> <out> [user_pwd [owner_pwd]]  (decrypt takes the current password)", file=sys.stderr)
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
            u = sys.argv[4] if len(sys.argv) > 4 else ''
            o = sys.argv[5] if len(sys.argv) > 5 else u
            encrypt_pdf(inp, out, u, o)
        elif mode == 'decrypt':
            decrypt_pdf(inp, out, sys.argv[4] if len(sys.argv) > 4 else '')
        else:
            print(f"Unknown mode: {mode}", file=sys.stderr)
            sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
