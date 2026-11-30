"""Tests for PDF to PowerPoint (convert.py pptx mode)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import convert  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
