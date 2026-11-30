"""Tests for PDF to PowerPoint (convert.py pptx mode)."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import convert  # noqa: E402
import pymupdf  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.enum.shapes import MSO_SHAPE_TYPE  # noqa: E402
from pptx.util import Pt  # noqa: E402

PT = 12700   # EMU per point


def make_pdf(path, pages):
    """Build a PDF at `path`. `pages` is a list of (width, height, fn) where fn(page) draws on the page."""
    import pymupdf
    doc = pymupdf.open()
    for width, height, fn in pages:
        page = doc.new_page(width=width, height=height)
        if fn:
            fn(page)
    doc.save(path)
    doc.close()
    return path


def convert_pdf(pages):
    """Build a PDF from `pages`, convert it, and open the resulting deck."""
    folder = tempfile.mkdtemp()
    src = make_pdf(os.path.join(folder, 'in.pdf'), pages)
    out = os.path.join(folder, 'out.pptx')
    convert.to_pptx(src, out)
    return Presentation(out)


def text_shapes(slide):
    return [sh for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()]


def pictures(slide):
    return [sh for sh in slide.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]


def pixmap_of(shape):
    return pymupdf.Pixmap(shape.image.blob)


def count_pixels(pix, test):
    """How many pixels satisfy test(r, g, b)."""
    data, n, total = pix.samples, pix.n, 0
    for i in range(0, len(data), n):
        if test(data[i], data[i + 1], data[i + 2]):
            total += 1
    return total


def count_in(pix, x0, y0, x1, y1, test):
    """How many pixels inside the box (in pixels) satisfy test(r, g, b)."""
    total = 0
    for y in range(max(0, y0), min(pix.height, y1)):
        for x in range(max(0, x0), min(pix.width, x1)):
            r, g, b = pix.pixel(x, y)[:3]
            if test(r, g, b):
                total += 1
    return total


def is_dark(r, g, b):
    return r < 90 and g < 90 and b < 90


def run_cli(mode, src, out):
    """Run convert.py the way the server does."""
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'convert.py')
    return subprocess.run([sys.executable, script, mode, src, out], capture_output=True, text=True)


def solid_png(rgb, size=50):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, size, size))
    pix.set_rect(pix.irect, rgb)
    return pix.tobytes('png')


class HelperTests(unittest.TestCase):
    def test_clean_font_name(self):
        rows = [
            ('ABCDEF+Arial-BoldMT', 'Arial'), ('Helvetica-Bold', 'Arial'), ('Times-Roman', 'Times New Roman'),
            ('Courier', 'Courier New'), ('Calibri', 'Calibri'), ('', 'Arial'),
            ('ArialMT', 'Arial'), ('ABCDEF+LiberationSerif', 'Liberation Serif'), ('SegoeUI-Semibold', 'Segoe UI'),
            ('CourierNewPSMT', 'Courier New'), ('Weird\x01Name\x7fX', 'Weird Name X'),
        ]
        for name, want in rows:
            self.assertEqual(convert.clean_font_name(name), want, name)

    def test_rgb_from_int(self):
        self.assertEqual(convert.rgb_from_int(16711680), (255, 0, 0))
        self.assertEqual(convert.rgb_from_int(0), (0, 0, 0))
        self.assertEqual(convert.rgb_from_int(0x336699), (51, 102, 153))

    def test_is_horizontal(self):
        for dx, dy, want in [(1, 0, True), (0.9999, 0.01, True), (0, 1, False), (-1, 0, False), (0.9, 0.4, False)]:
            self.assertEqual(convert.is_horizontal(dx, dy), want, (dx, dy))

    def test_font_points_stay_in_range(self):
        for size, fit, want in [(0.5, 1, 1), (1.5, 0.1, 1), (10, 2, 20), (5000, 1, 4000), (12, 1, 12)]:
            self.assertEqual(convert.font_points(size, fit), want, (size, fit))

    def test_render_scale_respects_the_pixel_budget(self):
        self.assertEqual(convert.render_scale(400, 300), 2.0)
        big = convert.render_scale(6000, 6000)
        self.assertLess(big, 2.0)
        self.assertLessEqual(6000 * big * 6000 * big, convert.MAX_PIXELS * 1.01)

    def test_xml_safe(self):
        self.assertEqual(convert.xml_safe('a\x00b'), 'ab')
        self.assertEqual(convert.xml_safe('tab\there'), 'tab\there')
        self.assertEqual(convert.xml_safe('x\x0by'), 'xy')
        self.assertEqual(convert.xml_safe('café 日本'), 'café 日本')


class ConvertTests(unittest.TestCase):
    def test_one_slide_per_page_with_page_size(self):
        prs = convert_pdf([(400, 300, None), (400, 300, None)])
        self.assertEqual(len(prs.slides), 2)
        self.assertEqual((prs.slide_width, prs.slide_height), (400 * PT, 300 * PT))

    @staticmethod
    def _sample(page):
        page.draw_rect(pymupdf.Rect(20, 20, 380, 60), color=(0, 0, 1), fill=(0.8, 0.9, 1))
        page.insert_text((30, 45), 'Hello World', fontsize=20, fontname='helv', color=(1, 0, 0))
        page.insert_text((30, 120), 'Second line bold', fontsize=14, fontname='hebo')

    def test_text_becomes_editable_text_boxes(self):
        slide = convert_pdf([(400, 300, self._sample)]).slides[0]
        boxes = {sh.text_frame.text: sh for sh in text_shapes(slide)}
        hello = boxes['Hello World']
        run = hello.text_frame.paragraphs[0].runs[0]
        self.assertLessEqual(abs(hello.left - 30 * PT), PT)
        self.assertEqual(run.font.size, Pt(20))
        self.assertEqual(run.font.color.rgb, RGBColor(255, 0, 0))
        self.assertEqual(run.font.name, 'Arial')
        self.assertFalse(hello.text_frame.word_wrap)
        second = boxes['Second line bold'].text_frame.paragraphs[0].runs[0]
        self.assertTrue(second.font.bold)
        self.assertEqual(second.font.size, Pt(14))

    def test_background_picture_has_no_text_but_keeps_graphics(self):
        slide = convert_pdf([(400, 300, self._sample)]).slides[0]
        pics = pictures(slide)
        self.assertEqual(len(pics), 1)
        pic = pics[0]
        self.assertEqual((pic.left, pic.top, pic.width, pic.height), (0, 0, 400 * PT, 300 * PT))
        pix = pixmap_of(pic)
        self.assertEqual((pix.width, pix.height), (800, 600))
        r, g, b = pix.pixel(200, 80)[:3]
        self.assertTrue(abs(r - 204) <= 3 and abs(g - 229) <= 3 and abs(b - 255) <= 3, (r, g, b))
        self.assertEqual(count_pixels(pix, lambda r, g, b: r > 200 and g < 60 and b < 60), 0)

    def test_removing_text_keeps_a_photo_underneath(self):
        def draw(page):
            page.insert_image(pymupdf.Rect(0, 0, 400, 300), stream=solid_png((0, 0, 255)))
            page.insert_text((100, 150), 'White text', fontsize=30, color=(1, 1, 1))
        slide = convert_pdf([(400, 300, draw)]).slides[0]
        self.assertEqual([sh.text_frame.text for sh in text_shapes(slide)], ['White text'])
        r, g, b = pixmap_of(pictures(slide)[0]).pixel(2 * 130, 2 * 142)[:3]
        self.assertTrue(b > 200 and r < 60 and g < 60, (r, g, b))

    def test_odd_characters_do_not_crash(self):
        slide = convert_pdf([(400, 300, lambda page: page.insert_text((30, 45), 'a\x0bb ok', fontsize=20))]).slides[0]
        self.assertTrue(text_shapes(slide))


class EdgeCaseTests(unittest.TestCase):
    def test_scanned_page_is_one_picture(self):
        slide = convert_pdf([(400, 300, lambda page: page.insert_image(pymupdf.Rect(0, 0, 400, 300), stream=solid_png((0, 200, 0))))]).slides[0]
        self.assertEqual(len(pictures(slide)), 1)
        self.assertEqual(text_shapes(slide), [])
        self.assertGreater(count_pixels(pixmap_of(pictures(slide)[0]), lambda r, g, b: g > 150 and r < 60), 0)

    def test_vertical_text_stays_in_the_picture(self):
        def draw(page):
            page.insert_text((30, 60), 'across', fontsize=20)
            page.insert_text((300, 250), 'upward', fontsize=20, rotate=90)
        slide = convert_pdf([(400, 300, draw)]).slides[0]
        self.assertEqual([sh.text_frame.text for sh in text_shapes(slide)], ['across'])
        pix = pixmap_of(pictures(slide)[0])
        self.assertEqual(count_in(pix, 2 * 25, 2 * 40, 2 * 100, 2 * 70, is_dark), 0)          # 'across' is gone
        self.assertGreater(count_in(pix, 2 * 280, 2 * 160, 2 * 305, 2 * 255, is_dark), 0)      # 'upward' is still drawn

    def test_rotated_page_with_readable_text_gets_text_boxes(self):
        def draw(page):
            page.insert_text((60, 350), 'vert90', fontsize=20, rotate=90)
            page.set_rotation(90)
        prs = convert_pdf([(300, 400, draw)])
        self.assertEqual((prs.slide_width, prs.slide_height), (400 * PT, 300 * PT))
        box = [sh for sh in text_shapes(prs.slides[0]) if sh.text_frame.text == 'vert90'][0]
        self.assertLessEqual(abs(box.left - 50 * PT), 2 * PT)
        self.assertLessEqual(abs(box.top - 38 * PT), 2 * PT)

    def test_mixed_page_sizes_fit_the_first_page(self):
        prs = convert_pdf([(400, 300, None), (200, 150, lambda page: page.insert_text((20, 40), 'small', fontsize=12))])
        self.assertEqual((prs.slide_width, prs.slide_height), (400 * PT, 300 * PT))
        box = text_shapes(prs.slides[1])[0]
        self.assertEqual(box.text_frame.paragraphs[0].runs[0].font.size, Pt(24))
        self.assertTrue(box.left >= 0 and box.left + box.width <= prs.slide_width)

    def test_big_noisy_page_uses_jpeg(self):
        noise = pymupdf.Pixmap(pymupdf.csRGB, 1200, 900, os.urandom(1200 * 900 * 3), False).tobytes('png')
        noisy = convert_pdf([(400, 300, lambda page: page.insert_image(pymupdf.Rect(0, 0, 400, 300), stream=noise))]).slides[0]
        self.assertEqual(pictures(noisy)[0].image.blob[:2], b'\xff\xd8')
        plain = convert_pdf([(400, 300, lambda page: page.insert_text((30, 45), 'plain', fontsize=20))]).slides[0]
        self.assertEqual(pictures(plain)[0].image.blob[:8], b'\x89PNG\r\n\x1a\n')

    def test_falls_back_to_a_full_page_picture(self):
        with mock.patch('convert.render_page_without_text', side_effect=RuntimeError('boom')):
            slide = convert_pdf([(400, 300, lambda page: page.insert_text((30, 45), 'Red words', fontsize=20, color=(1, 0, 0)))]).slides[0]
        self.assertEqual(len(pictures(slide)), 1)
        self.assertEqual(text_shapes(slide), [])
        self.assertGreater(count_pixels(pixmap_of(pictures(slide)[0]), lambda r, g, b: r > 200 and g < 60 and b < 60), 0)

    def test_blank_page_gives_a_blank_slide(self):
        slide = convert_pdf([(400, 300, None)]).slides[0]
        self.assertEqual(len(pictures(slide)), 1)
        self.assertEqual(text_shapes(slide), [])

    def test_locked_pdf_gives_a_clear_error(self):
        import pikepdf
        folder = tempfile.mkdtemp()
        plain = make_pdf(os.path.join(folder, 'plain.pdf'), [(400, 300, None)])
        locked = os.path.join(folder, 'locked.pdf')
        with pikepdf.open(plain) as pdf:
            pdf.save(locked, encryption=pikepdf.Encryption(user='secret', owner='secret', R=6))
        result = run_cli('pptx', locked, os.path.join(folder, 'out.pptx'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('This PDF is locked', result.stderr)

    def test_corrupt_file_gives_a_clear_error(self):
        folder = tempfile.mkdtemp()
        bad = os.path.join(folder, 'bad.pdf')
        with open(bad, 'wb') as f:
            f.write(b'not a pdf')
        result = run_cli('pptx', bad, os.path.join(folder, 'out.pptx'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('could not be read', result.stderr)

    def test_an_image_pretending_to_be_a_pdf_is_refused(self):
        folder = tempfile.mkdtemp()
        fake = os.path.join(folder, 'fake.pdf')
        with open(fake, 'wb') as f:
            f.write(solid_png((10, 20, 30)))
        result = run_cli('pptx', fake, os.path.join(folder, 'out.pptx'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('could not be read', result.stderr)

    def test_forty_pages_convert(self):
        def lines(page):
            for i in range(30):
                page.insert_text((40, 40 + i * 20), f'Line {i} of this page', fontsize=11)
        self.assertEqual(len(convert_pdf([(595, 842, lines)] * 40).slides), 40)


class ReviewFixTests(unittest.TestCase):
    def test_invisible_ocr_text_is_not_added(self):
        def draw(page):
            page.insert_image(pymupdf.Rect(0, 0, 400, 300), stream=solid_png((200, 200, 200)))
            page.insert_text((40, 100), 'OCR hidden words', fontsize=20, render_mode=3)
        slide = convert_pdf([(400, 300, draw)]).slides[0]
        self.assertEqual(text_shapes(slide), [])
        self.assertEqual(len(pictures(slide)), 1)

    def test_a_tiny_font_does_not_fail_the_deck(self):
        slide = convert_pdf([(400, 300, lambda page: (page.insert_text((30, 45), 'tiny', fontsize=0.5), page.insert_text((30, 90), 'normal', fontsize=12)))]).slides[0]
        self.assertTrue(text_shapes(slide))

    def test_odd_page_sizes_get_a_slide_size_in_range(self):
        small = convert_pdf([(50, 50, lambda page: page.insert_text((5, 20), 'hi', fontsize=8))])
        self.assertGreaterEqual(small.slide_width, 72 * PT)
        banner = convert_pdf([(5000, 300, lambda page: page.insert_text((50, 150), 'banner', fontsize=60))])
        self.assertLessEqual(banner.slide_width, 4032 * PT)
        self.assertTrue(text_shapes(banner.slides[0]))

    def test_one_bad_page_does_not_fail_the_deck(self):
        pages = [(400, 300, lambda page: page.insert_text((30, 45), 'Red words', fontsize=20, color=(1, 0, 0)))] * 2
        with mock.patch('convert.horizontal_lines', side_effect=RuntimeError('extract failed')):
            prs = convert_pdf(pages)
        self.assertEqual(len(prs.slides), 2)
        for slide in prs.slides:
            self.assertEqual((len(pictures(slide)), text_shapes(slide)), (1, []))
            self.assertGreater(count_pixels(pixmap_of(pictures(slide)[0]), lambda r, g, b: r > 200 and g < 60 and b < 60), 0)
        with mock.patch('convert.horizontal_lines', side_effect=RuntimeError('x')), \
             mock.patch('convert.render_page', side_effect=RuntimeError('y')):
            blank = convert_pdf(pages)
        self.assertEqual(len(blank.slides), 2)
        self.assertEqual([len(pictures(sl)) for sl in blank.slides], [0, 0])

    def test_text_box_failure_falls_back_to_the_page_picture(self):
        draw = lambda page: page.insert_text((30, 45), 'Red words', fontsize=20, color=(1, 0, 0))
        with mock.patch('convert.clean_font_name', side_effect=RuntimeError('font')):
            slide = convert_pdf([(400, 300, draw)]).slides[0]
        self.assertEqual((len(pictures(slide)), text_shapes(slide)), (1, []))
        self.assertGreater(count_pixels(pixmap_of(pictures(slide)[0]), lambda r, g, b: r > 200 and g < 60 and b < 60), 0)

    def test_filled_form_fields_are_not_duplicated(self):
        def draw(page):
            page.insert_text((30, 40), 'Name:', fontsize=14)
            widget = pymupdf.Widget()
            widget.rect = pymupdf.Rect(100, 20, 300, 50)
            widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
            widget.field_name = 'name'
            widget.field_value = 'Filled value'
            widget.text_color = (1, 0, 0)
            widget.text_fontsize = 14
            page.add_widget(widget)
        slide = convert_pdf([(400, 300, draw)]).slides[0]
        self.assertEqual([sh.text_frame.text for sh in text_shapes(slide)], ['Name:'])
        self.assertGreater(count_pixels(pixmap_of(pictures(slide)[0]), lambda r, g, b: r > 200 and g < 80 and b < 80), 0)

    def test_hidden_layers_stay_hidden(self):
        def draw(page):
            hidden = page.parent.add_ocg('Hidden', on=False)
            page.draw_rect(pymupdf.Rect(100, 100, 300, 200), color=None, fill=(1, 0, 0), oc=hidden)
            page.insert_text((30, 45), 'Visible text', fontsize=20)
        slide = convert_pdf([(400, 300, draw)]).slides[0]
        r, g, b = pixmap_of(pictures(slide)[0]).pixel(400, 300)[:3]
        self.assertGreater(min(r, g, b), 240, (r, g, b))     # still white, the red box is in a hidden layer

    def test_a_watermark_keeps_all_its_letters(self):
        def draw(page):
            page.insert_text((20, 20), 'Header text', fontsize=12)
            for y in (150, 190, 230):
                page.insert_text((60, y), 'Body line under the mark', fontsize=14)
            origin = pymupdf.Point(60, 260)
            page.insert_text(origin, 'CONFIDENTIAL', fontsize=60, color=(1, 0.78, 0.78), morph=(origin, pymupdf.Matrix(-30)))
        folder = tempfile.mkdtemp()
        src = make_pdf(os.path.join(folder, 'w.pdf'), [(400, 300, draw)])
        out = os.path.join(folder, 'w.pptx')
        convert.to_pptx(src, out)
        slide = Presentation(out).slides[0]
        pink = lambda r, g, b: r > 240 and 170 < g < 235 and 170 < b < 235
        original = count_pixels(pymupdf.open(src)[0].get_pixmap(matrix=pymupdf.Matrix(2, 2)), pink)
        kept = count_pixels(pixmap_of(pictures(slide)[0]), pink)
        self.assertGreater(original, 1000)
        self.assertGreaterEqual(kept, original * 0.95, (kept, original))
        self.assertIn('Header text', [sh.text_frame.text for sh in text_shapes(slide)])

    def test_a_huge_page_stays_within_the_pixel_budget(self):
        slide = convert_pdf([(4000, 4000, lambda page: page.insert_text((100, 200), 'poster', fontsize=100))]).slides[0]
        pix = pixmap_of(pictures(slide)[0])
        self.assertLessEqual(pix.width * pix.height, convert.MAX_PIXELS * 1.02)

    def test_very_long_files_are_refused_with_advice(self):
        folder = tempfile.mkdtemp()
        src = make_pdf(os.path.join(folder, 'long.pdf'), [(200, 200, None)] * 151)
        result = run_cli('pptx', src, os.path.join(folder, 'out.pptx'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('150 pages', result.stderr)
        self.assertIn('split', result.stderr.lower())


DEJAVU = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
HEBREW = '\u05e9\u05dc\u05d5\u05dd'     # shin lamed vav mem, in reading order


def deck_xml(prs_path_pdf_pages):
    """All the XML text of a converted deck, to prove a word is nowhere in the file."""
    import zipfile
    folder = tempfile.mkdtemp()
    src = make_pdf(os.path.join(folder, 'in.pdf'), prs_path_pdf_pages)
    out = os.path.join(folder, 'out.pptx')
    convert.to_pptx(src, out)
    with zipfile.ZipFile(out) as z:
        return ''.join(z.read(n).decode('utf-8', 'ignore') for n in z.namelist() if n.endswith('.xml')), Presentation(out)


class FakeRedactionTests(unittest.TestCase):
    """A black box drawn over text hides it on the page but leaves it in the file. The slide must not bring it back."""

    @staticmethod
    def _box_over_text(page):
        page.insert_text((50, 60), 'Secret under box', fontsize=14, fontname='helv')
        page.draw_rect(pymupdf.Rect(45, 45, 200, 68), color=None, fill=(0, 0, 0))
        page.insert_text((50, 200), 'Visible text', fontsize=14, fontname='helv')

    def test_text_under_a_black_box_drawn_over_it_is_not_added(self):
        xml, prs = deck_xml([(400, 300, self._box_over_text)])
        self.assertNotIn('Secret', xml)
        texts = [sh.text_frame.text for sh in text_shapes(prs.slides[0])]
        self.assertIn('Visible text', texts)

    def test_the_black_box_stays_visible_in_the_picture(self):
        _, prs = deck_xml([(400, 300, self._box_over_text)])
        pix = pixmap_of(pictures(prs.slides[0])[0])
        scale = pix.width / 400
        dark = count_in(pix, int(60 * scale), int(48 * scale), int(190 * scale), int(66 * scale), lambda r, g, b: r < 40 and g < 40 and b < 40)
        self.assertGreater(dark, 0.9 * (130 * scale) * (18 * scale))

    def test_white_text_on_a_dark_banner_is_kept(self):
        def draw(page):
            page.draw_rect(pymupdf.Rect(45, 100, 300, 130), color=None, fill=(0, 0, 0))
            page.insert_text((50, 120), 'White on banner', fontsize=14, fontname='helv', color=(1, 1, 1))
        _, prs = deck_xml([(400, 300, draw)])
        self.assertIn('White on banner', [sh.text_frame.text for sh in text_shapes(prs.slides[0])])

    def test_only_the_covered_words_are_dropped(self):
        def draw(page):
            page.insert_text((50, 60), 'Public SECRETWORD Other', fontsize=14, fontname='helv')
            start = 50 + pymupdf.get_text_length('Public ', fontname='helv', fontsize=14)
            end = start + pymupdf.get_text_length('SECRETWORD', fontname='helv', fontsize=14)
            page.draw_rect(pymupdf.Rect(start - 1, 45, end + 1, 68), color=None, fill=(0, 0, 0))
        xml, prs = deck_xml([(400, 300, draw)])
        self.assertNotIn('SECRETWORD', xml)
        joined = ' '.join(sh.text_frame.text for sh in text_shapes(prs.slides[0]))
        self.assertIn('Public', joined)
        self.assertIn('Other', joined)

    def test_a_dark_box_that_is_not_black_or_not_opaque_does_not_hide_text(self):
        def draw(page):
            page.insert_text((50, 60), 'Navy box text', fontsize=14, fontname='helv')
            page.draw_rect(pymupdf.Rect(45, 45, 200, 68), color=None, fill=(0, 0, 0.5))
            page.insert_text((50, 160), 'Faint box text', fontsize=14, fontname='helv')
            page.draw_rect(pymupdf.Rect(45, 145, 200, 168), color=None, fill=(0, 0, 0), fill_opacity=0.4)
        _, prs = deck_xml([(400, 300, draw)])
        texts = [sh.text_frame.text for sh in text_shapes(prs.slides[0])]
        self.assertIn('Navy box text', texts)
        self.assertIn('Faint box text', texts)

    def test_a_black_box_drawn_before_the_text_does_not_hide_it(self):
        def draw(page):
            page.draw_rect(pymupdf.Rect(45, 45, 200, 68), color=None, fill=(0, 0, 0))
            page.insert_text((50, 60), 'Text on top', fontsize=14, fontname='helv', color=(0.9, 0.9, 0.9))
        _, prs = deck_xml([(400, 300, draw)])
        self.assertIn('Text on top', [sh.text_frame.text for sh in text_shapes(prs.slides[0])])


class MixedDirectionTests(unittest.TestCase):
    """The page's own order is kept. MuPDF returns each right to left run in reading order and leaves the runs in their
    on-screen left to right order, and PowerPoint's own bidi display then shows the line as the page did."""

    @staticmethod
    def _draw(parts):
        def draw(page):
            x = 50
            for text in parts:
                page.insert_text((x, 80), text, fontsize=14, fontname='dj', fontfile=DEJAVU)
                x += pymupdf.Font(fontfile=DEJAVU).text_length(text, fontsize=14)
        return draw

    def boxes(self, parts):
        prs = convert_pdf([(500, 300, self._draw(parts))])
        return [sh for sh in text_shapes(prs.slides[0])]

    def test_a_left_to_right_line_with_a_hebrew_word_keeps_its_order(self):
        boxes = self.boxes(['Hello ', HEBREW[::-1], ' world'])               # a producer draws the Hebrew run reversed
        self.assertEqual([b.text_frame.text for b in boxes], ['Hello ' + HEBREW + ' world'])
        self.assertIsNone(boxes[0].text_frame.paragraphs[0]._p.get_or_add_pPr().get('rtl'))

    def test_a_line_that_shows_english_first_keeps_english_first(self):
        boxes = self.boxes(['hello ', HEBREW[::-1]])
        self.assertEqual([b.text_frame.text for b in boxes], ['hello ' + HEBREW])

    def test_a_hebrew_only_line_comes_out_in_reading_order(self):
        boxes = self.boxes([HEBREW[::-1]])
        self.assertEqual([b.text_frame.text for b in boxes], [HEBREW])


if __name__ == '__main__':
    unittest.main()
