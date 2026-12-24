"""Pages whose text runs sideways or upside down: turned upright, so Word, Excel and PowerPoint keep every word."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import convert  # noqa: E402

CELLS = [[f'R{r}C{c}' for c in range(3)] for r in range(8)]


def table(doc, rotation=0):
    page = doc.new_page(width=600, height=400)
    for r, row in enumerate(CELLS):
        for c, text in enumerate(row):
            box = pymupdf.Rect(50 + c * 150, 50 + r * 30, 200 + c * 150, 80 + r * 30)
            page.draw_rect(box, color=(0, 0, 0), width=.7)
            page.insert_text((box.x0 + 5, box.y0 + 19), text, fontsize=11)
    page.set_rotation(rotation)
    return page


def turns(draw, **kw):
    """The rotation of a page after turn_upright, for a page that draw(page) fills."""
    doc = pymupdf.open()
    page = doc.new_page()
    draw(page)
    doc = pymupdf.open('pdf', doc.tobytes())
    count = convert.turn_upright(doc, **kw)
    return count, doc[0].rotation


class SidewaysPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.src = os.path.join(cls.folder.name, 'in.pdf')
        doc = pymupdf.open()
        for rotation in (0, 90, 180, 270):
            table(doc, rotation)
        doc.save(cls.src)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def _convert(self, mode, name):
        out = os.path.join(self.folder.name, name)
        done = subprocess.run([sys.executable, 'convert.py', mode, self.src, out], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        return out

    def test_word_keeps_the_table_whichever_way_the_page_was_turned(self):
        import docx
        tables = docx.Document(self._convert('word', 'out.docx')).tables
        self.assertEqual([[[c.text for c in row.cells] for row in t.rows] for t in tables], [CELLS] * 4)

    def test_excel_keeps_the_table_whichever_way_the_page_was_turned(self):
        import openpyxl
        book = openpyxl.load_workbook(self._convert('excel', 'out.xlsx'))
        self.assertEqual([[list(row) for row in sheet.iter_rows(max_row=8, values_only=True)] for sheet in book], [CELLS] * 4)

    def test_powerpoint_text_can_be_edited_whichever_way_the_page_was_turned(self):
        from pptx import Presentation
        want = sorted(text for row in CELLS for text in row)
        for slide in Presentation(self._convert('pptx', 'out.pptx')).slides:
            self.assertEqual(sorted(s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text), want)

    def test_a_normal_page_with_a_few_sideways_labels_is_left_alone(self):
        def draw(page):
            for i in range(10):
                page.insert_text((72, 72 + i * 20), 'An ordinary line of text')
            page.insert_text((40, 300), 'A label', rotate=90)
            page.insert_text((560, 300), 'A label', rotate=270)
        self.assertEqual(turns(draw), (0, 0))

    def test_word_is_not_turned_when_that_would_lose_more_than_it_saves(self):
        def draw(page):                                    # Word reads both of these already
            for i in range(6):
                page.insert_text((300 + i * 20, 700), 'Text that runs up the page', rotate=90)
            page.insert_text((72, 72), 'Page 1 of 4')
        self.assertEqual(turns(draw, keeps_upward=True), (0, 0))
        self.assertEqual(turns(draw), (1, 90))

    def test_true_vertical_writing_and_pages_without_text_are_left_alone(self):
        self.assertEqual(turns(lambda page: page.draw_rect((50, 50, 90, 90))), (0, 0))
        page = mock.Mock(rotation_matrix=pymupdf.Matrix(1, 1), number=0, rotation=0)
        page.get_text.return_value = {'blocks': [{'lines': [{'dir': (0.0, 1.0), 'wmode': 1, 'spans': [{'text': '日本語の縦書き'}]}]}]}
        self.assertEqual(convert.turn_upright([page]), 0)
        page.set_rotation.assert_not_called()

    def test_a_page_that_cannot_be_read_is_left_alone(self):
        page = mock.Mock(number=0)
        page.get_text.side_effect = RuntimeError('broken')
        self.assertEqual(convert.turn_upright([page]), 0)


if __name__ == '__main__':
    unittest.main()
