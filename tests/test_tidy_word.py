"""PDF to Word: tables printed from a spreadsheet come out with each word in its own cell, once, and at the right width."""
import os
import subprocess
import sys
import tempfile
import unittest

import docx
import pymupdf
from docx.enum.table import WD_ROW_HEIGHT
from docx.oxml.ns import qn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACROSS = [60, 98, 300, 350, 420]                 # the ruled column lines
TOP, HIGH, SIZE = 100, 14, 8
HEADINGS = ['Number', 'Job', 'Site', 'Finish']
ROWS = [
    ['10000001', 'Paint the north door', 'East', '2030-01-02'],
    ['10000002', 'Oil the hinges', 'East', '2030-01-03'],
    ['', 'Sweep the yard', 'West', '2030-01-04'],
    ['12345678901', 'Wash the windows', 'West', '2030-01-05'],       # wider than its column, so its end is hidden
    ['12345678902', 'Mend the fence', 'West', '2030-01-06'],
    ['10000003', 'Fill the tank', 'East', 'Wed 02-01- 30'],         # wraps in a row too low for two lines
    ['10000004', 'Check the lamps', 'East', '2030-01-08'],
]


def sheet(path):
    doc = pymupdf.open()
    page = doc.new_page(width=480, height=400)
    foot = TOP + HIGH * len(ROWS)
    page.draw_rect((ACROSS[0], TOP - HIGH, ACROSS[-1], TOP), color=None, fill=(.18, .33, .6))
    for width in (.14, .96):                                            # Excel draws each ruling twice
        for i in range(len(ROWS) + 1):
            page.draw_line((ACROSS[0], TOP + i * HIGH), (ACROSS[-1], TOP + i * HIGH), width=width)
        for x in ACROSS:
            page.draw_line((x, TOP), (x, foot), width=width)
    for x, word in zip(ACROSS, HEADINGS):
        page.insert_text((x + 2, TOP - 4), word, fontsize=SIZE, color=(1, 1, 1))
    clipped = []
    for i, row in enumerate(ROWS):
        base = TOP + (i + 1) * HIGH - 4
        for k, words in enumerate(row):
            if len(words) == 11:
                clipped.append((words, ACROSS[k] + 2, base, ACROSS[k + 1] + 2))
            elif words.startswith('Wed'):
                page.insert_text((ACROSS[k] + 2, base - 5), words[:10], fontsize=SIZE)
                page.insert_text((ACROSS[k] + 2, base + 5), words[11:], fontsize=SIZE)
            elif words:
                page.insert_text((ACROSS[k] + 2, base), words, fontsize=SIZE)
    for words, x, base, edge in clipped:
        page.insert_font('helv')
        y = 400 - base
        code = f'q {x - 2} {y - 4} {edge - x + 2} 14 re W n BT /helv {SIZE} Tf {x} {y} Td ({words}) Tj ET Q'
        page.clean_contents()
        xref = page.get_contents()[0]
        doc.update_stream(xref, page.read_contents() + b'\n' + code.encode())
    doc.save(path)


class TidyWord(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        source, target = (os.path.join(cls.folder.name, name) for name in ('in.pdf', 'out.docx'))
        sheet(source)
        done = subprocess.run([sys.executable, os.path.join(ROOT, 'convert.py'), 'word', source, target], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        cls.said = done.stderr + done.stdout
        cls.tables = docx.Document(target).tables
        cls.table = cls.tables[0]

    def cells(self):
        return [[cell.text.strip() for cell in row.cells] for row in self.table.rows]

    def test_the_sample_really_has_the_trouble(self):
        with pymupdf.open(os.path.join(self.folder.name, 'in.pdf')) as doc:
            words = doc[0].get_text('text', flags=pymupdf.TEXT_MEDIABOX_CLIP)
            self.assertNotIn('12345678901', words)                          # the end of the long number is out of sight
            lines = [''.join(s['text'] for s in line['spans']) for b in doc[0].get_text('dict')['blocks'] for line in b.get('lines', ())]
            self.assertTrue(any('10000001' in line and 'Paint' in line for line in lines), lines)

    def test_every_cell_holds_its_own_words_once(self):
        self.assertNotIn('tidy_word:', self.said)
        self.assertEqual(self.cells()[1:], [[words.replace('- 30', '-30') for words in row] for row in ROWS])

    def test_headings_are_the_first_row_of_the_table(self):
        self.assertEqual(len(self.tables), 1)
        self.assertEqual(self.cells()[0], HEADINGS)

    def test_columns_have_the_widths_of_the_page(self):
        for column, left, right in zip(self.table.columns, ACROSS, ACROSS[1:]):
            self.assertAlmostEqual(column.width.pt, right - left, delta=1.5)

    def test_rows_keep_their_height_but_may_grow(self):
        for row in self.table.rows:
            self.assertEqual(row.height_rule, WD_ROW_HEIGHT.AT_LEAST)
            self.assertAlmostEqual(row.height.pt, HIGH, delta=1.5)

    def test_an_empty_cell_is_ready_to_type_in(self):
        cell = self.table.rows[3].cells[0]
        size = cell.paragraphs[0]._p.pPr.find(qn('w:rPr')).find(qn('w:sz'))
        self.assertAlmostEqual(int(size.get(qn('w:val'))) / 2, SIZE, delta=.6)

    def test_a_number_wider_than_its_column_is_drawn_narrower(self):
        run = self.table.rows[4].cells[0].paragraphs[0].runs[0]
        self.assertLess(int(run._r.rPr.find(qn('w:w')).get(qn('w:val'))), 100)

    def test_borders_are_written_as_word_expects(self):
        sides = [side for borders in self.table._tbl.iter(qn('w:tcBorders')) for side in borders]
        self.assertTrue(sides)
        for side in sides:
            self.assertRegex(side.get(qn('w:sz')), r'^\d+$')
            self.assertRegex(side.get(qn('w:color')), r'^([0-9A-Fa-f]{6}|auto)$')


if __name__ == '__main__':
    unittest.main()
