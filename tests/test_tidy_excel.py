"""PDF to Excel: tables printed from a spreadsheet come back with each word whole and in its own cell."""
import os
import subprocess
import sys
import tempfile
import unittest

import openpyxl
import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tests.test_tidy_word import ACROSS, HEADINGS, ROWS, sheet  # noqa: E402


def boxes(path):
    """A title over the whole width, a real line break, a wrapped line, a sum that is only text, and a second table."""
    doc = pymupdf.open()
    page = doc.new_page(width=480, height=400)
    write = lambda x, y, text: page.insert_text((x, y), text, fontsize=8)
    for x0, y0, x1, y1 in [(60, 60, 300, 80), (60, 80, 140, 110), (140, 80, 300, 110), (60, 110, 140, 130), (140, 110, 300, 130),
                           (60, 200, 140, 220), (140, 200, 300, 220)]:
        page.draw_rect((x0, y0, x1, y1), width=.7)
    write(62, 73, 'Work planned for the week')
    write(62, 90, 'First')
    write(62, 101, 'Second')
    write(142, 90, 'These words go on and fill the cell to its')
    write(142, 101, 'edge')
    write(62, 123, '=1+1')
    write(142, 123, 'Plain')
    write(62, 213, 'Next')
    write(142, 213, 'Table')
    doc.save(path)


def touching(path):
    """Text that fills its cell and touches the first letter of the next one."""
    doc = pymupdf.open()
    page = doc.new_page(width=480, height=400)
    wide = pymupdf.get_text_length('Row full', fontsize=8)
    for i in range(5):
        for x0, x1 in ((60, 60 + wide), (60 + wide, 200)):
            page.draw_rect((x0, 60 + i * 14, x1, 74 + i * 14), width=.7)
        page.insert_text((62, 70 + i * 14), 'Row full', fontsize=8)
        page.insert_text((62 + wide, 70 + i * 14), 'Next', fontsize=8)
    doc.save(path)


class TidyExcel(unittest.TestCase):
    def convert(self, make):
        with tempfile.TemporaryDirectory() as folder:
            source, target = os.path.join(folder, 'in.pdf'), os.path.join(folder, 'out.xlsx')
            make(source)
            done = subprocess.run([sys.executable, os.path.join(ROOT, 'convert.py'), 'excel', source, target], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertNotIn('plain way', done.stderr)
            return openpyxl.load_workbook(target).active

    def test_every_cell_holds_its_own_words(self):
        page = self.convert(sheet)
        rows = [[cell or '' for cell in row] for row in page.iter_rows(values_only=True)]
        self.assertEqual(rows, [HEADINGS] + [[words.replace('- 30', '-30') for words in row] for row in ROWS])

    def test_words_that_touch_stay_in_their_own_cells(self):
        self.assertEqual(list(self.convert(touching).iter_rows(values_only=True)), [('Row full', 'Next')] * 5)

    def test_columns_are_as_wide_as_on_the_page(self):
        page = self.convert(sheet)
        self.assertAlmostEqual(page.column_dimensions['B'].width, (ACROSS[2] - ACROSS[1]) / 5.5 + 1, delta=1)

    def test_titles_line_breaks_and_text_that_looks_like_a_sum(self):
        page = self.convert(boxes)
        rows = [[cell or '' for cell in row] for row in page.iter_rows(values_only=True)]
        self.assertEqual(rows, [['Work planned for the week', ''], ['First\nSecond', 'These words go on and fill the cell to its edge'],
                                ['=1+1', 'Plain'], ['', ''], ['Next', 'Table']])
        self.assertEqual(page['A3'].data_type, 's')

    def test_a_page_without_a_table_keeps_text_as_text(self):
        def draw(path):
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text((72, 72), 'Total cost')
            page.insert_text((72, 92), '=1+1 is two')
            page.insert_text((72, 112), 'NextX step')
            # Some programs note a letter as a control character, which a spreadsheet cannot hold
            font = next(x for x in range(1, doc.xref_length()) if doc.xref_get_key(x, 'Type')[1] == '/Font')
            note = doc.get_new_xref()
            doc.update_object(note, '<<>>')
            doc.update_stream(note, b'begincmap 1 begincodespacerange <00> <FF> endcodespacerange 2 beginbfrange <20> <57> <0020> <59> <7E> <0059> '
                                    b'endbfrange 1 beginbfchar <58> <0002> endbfchar endcmap')
            doc.xref_set_key(font, 'ToUnicode', f'{note} 0 R')
            doc.save(path)
            doc.close()
        page = self.convert(draw)
        self.assertEqual([(cell.value, cell.data_type) for cell in page['A']], [('Total cost', 's'), ('=1+1 is two', 's'), ('Next step', 's')])


if __name__ == '__main__':
    unittest.main()
