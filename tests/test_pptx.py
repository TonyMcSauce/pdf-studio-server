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

    def test_forty_pages_convert(self):
        def lines(page):
            for i in range(30):
                page.insert_text((40, 40 + i * 20), f'Line {i} of this page', fontsize=11)
        self.assertEqual(len(convert_pdf([(595, 842, lines)] * 40).slides), 40)


if __name__ == '__main__':
    unittest.main()
