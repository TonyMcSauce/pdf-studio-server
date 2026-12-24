"""A PDF whose rows were moved by placing the page again and clipping it: only what can be seen may reach Word and Excel."""
import os
import subprocess
import sys
import tempfile
import unittest

import docx
import openpyxl
import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from in_sight import drawings  # noqa: E402
from tests.test_tidy_word import ACROSS, HEADINGS, HIGH, ROWS, TOP, sheet  # noqa: E402

BEFORE = 2                                      # the new row goes in after this many
NEW = ['10000009', 'Water the plants', 'East', '2030-01-09']


def moved(path):
    plain = path + '.plain.pdf'
    sheet(plain)
    cut, step = TOP + BEFORE * HIGH, HIGH
    with pymupdf.open(plain) as old, pymupdf.open() as new:
        page = new.new_page(width=480, height=400)
        above, below = pymupdf.Rect(0, 0, 480, cut), pymupdf.Rect(0, cut, 480, 400 - step)
        page.show_pdf_page(above, old, 0, clip=above)
        page.show_pdf_page(below + (0, step, 0, step), old, 0, clip=below)
        for left, right, text in zip(ACROSS, ACROSS[1:], NEW):
            page.draw_rect((left, cut, right, cut + step), width=.9)
            page.insert_text((left + 2, cut + step - 4), text, fontsize=8)
        new.save(path)


class InSight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.source = os.path.join(cls.folder.name, 'in.pdf')
        moved(cls.source)
        rows = [[words.replace('- 30', '-30') for words in row] for row in ROWS]
        # The hidden copy lies right over this cut off number, so its hidden digits could be either one's: show what the page shows
        rows[3][0] = '123456789'
        cls.wanted = [HEADINGS] + rows[:BEFORE] + [NEW] + rows[BEFORE:]

    def convert(self, mode, name):
        target = os.path.join(self.folder.name, name)
        done = subprocess.run([sys.executable, os.path.join(ROOT, 'convert.py'), mode, self.source, target], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        for trouble in ('tidy_word:', '[excel]'):
            self.assertNotIn(trouble, done.stderr)
        return target

    def test_the_sample_really_hides_a_second_copy(self):
        with pymupdf.open(self.source) as doc:
            self.assertTrue(drawings(doc[0])[1])
            self.assertEqual(doc[0].get_text(flags=0).count('Paint'), 2)
            self.assertEqual(doc[0].get_text(flags=pymupdf.TEXT_MEDIABOX_CLIP).count('Paint'), 1)

    def test_word_holds_only_what_is_seen(self):
        tables = docx.Document(self.convert('word', 'out.docx')).tables
        self.assertEqual([[cell.text.strip() for cell in row.cells] for table in tables for row in table.rows], self.wanted)

    def test_excel_holds_only_what_is_seen(self):
        page = openpyxl.load_workbook(self.convert('excel', 'out.xlsx')).active
        self.assertEqual([[cell or '' for cell in row] for row in page.iter_rows(values_only=True)], self.wanted)

    def test_a_page_with_nothing_clipped_is_left_alone(self):
        path = os.path.join(self.folder.name, 'plain.pdf')
        sheet(path)
        with pymupdf.open(path) as doc:
            paths, hidden = drawings(doc[0])
            self.assertFalse(hidden)
            self.assertEqual(len(paths), len(doc[0].get_cdrawings()))


if __name__ == '__main__':
    unittest.main()
