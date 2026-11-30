"""Tests for PDF to PowerPoint (convert.py pptx mode)."""
import io
import os
import sys
import tempfile
import unittest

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


if __name__ == '__main__':
    unittest.main()
