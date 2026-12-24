"""Edit PDF, table by table: every cell can be read, changed, filled and cleared on its own."""
import os
import sys
import tempfile
import unittest

import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from edit_engine import apply_edit_job, extract_lines  # noqa: E402
from tests.test_tidy_word import ACROSS, ROWS, sheet  # noqa: E402

PLAIN = [[words.replace('- 30', '-30') for words in row] for row in ROWS]


def table(page):
    rows = {}
    for cell in page['cells']:
        rows.setdefault(cell['row'], []).append(cell['text'])
    return list(rows.values())


class TableCells(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source, self.target = (os.path.join(folder.name, name) for name in ('in.pdf', 'out.pdf'))
        sheet(self.source)
        self.page = extract_lines(self.source)['pages'][0]

    def cell(self, row, col):
        return next(c for c in self.page['cells'] if (c['row'], c['col']) == (row, col))

    def edit(self, *changes, **style):
        edits = [{'id': self.cell(row, col)['id'], 'page': 0, 'newText': text, **style} for row, col, text in changes]
        report = apply_edit_job(self.source, self.target, edits, [])
        wanted = [row[:] for row in PLAIN]
        for (row, col, text), entry in zip(changes, report):
            if entry['status'] == 'applied':
                wanted[row][col] = text
        self.assertEqual(table(extract_lines(self.target)['pages'][0]), wanted)        # these cells changed, and no others
        return report

    def test_cells_hold_their_own_words_and_empty_ones_count(self):
        self.assertEqual(table(self.page), PLAIN)
        empty = self.cell(2, 0)
        self.assertTrue(empty['empty'] and empty['editable'])
        self.assertAlmostEqual(empty['size'], 8, delta=.1)
        for col, left in enumerate(ACROSS[:-1]):
            self.assertAlmostEqual(self.cell(0, col)['box'][0], left, delta=1)

    def test_lines_outside_the_table_stay_lines(self):
        left = [ln['text'] for ln in self.page['lines'] if ln['id'] not in self.page['inCells']]
        self.assertTrue(left)
        self.assertTrue(all('Paint' not in text for text in left))

    def test_change_fill_and_clear(self):
        report = self.edit((0, 1, 'Paint the south door'), (2, 0, '10000077'), (6, 1, ''))
        self.assertEqual([r['status'] for r in report], ['applied'] * 3)
        self.assertTrue(report[2]['removed'])

    def test_a_number_that_leans_out_of_its_cell_and_the_cell_beside_it(self):
        self.edit((3, 0, '99999999999'))
        self.edit((3, 1, 'Wash the doors'))                             # the hidden end of the number beside it is not lost

    def test_text_that_hangs_over_its_row_is_replaced_whole(self):
        self.edit((5, 3, 'Thu 03-01-30'))

    def test_long_text_is_drawn_smaller_and_far_too_long_text_is_refused(self):
        report = self.edit((0, 2, 'East and west'), (1, 2, 'Far too many words for a cell as small as this one is'))
        self.assertEqual(report[0]['status'], 'applied')
        self.assertLess(report[0]['scale'], 1)
        self.assertEqual((report[1]['status'], report[1]['reason']), ('skipped', 'too-wide'))

    def test_new_text_stays_inside_its_cell(self):
        self.edit((0, 1, 'Paint the south door'), (2, 0, '10000077'), (0, 2, 'East and west'))
        with pymupdf.open(self.target) as doc:
            for row, col, word in ((0, 1, 'south'), (2, 0, '10000077'), (0, 2, 'East and')):
                x0, y0, x1, y1 = self.cell(row, col)['box']
                hit = doc[0].search_for(word)[0]
                self.assertTrue(x0 <= hit.x0 and hit.x1 <= x1 and y0 - 2 <= hit.y0 and hit.y1 <= y1 + 2, (word, hit))

    def test_typed_hyphens_and_blanks_can_be_searched_for(self):
        self.edit((0, 3, '2031-05-06'), (0, 1, 'Paint a door'), bold=True)
        with pymupdf.open(self.target) as doc:
            text = doc[0].get_text()
        self.assertIn('2031-05-06', text)
        self.assertNotIn('\u2010', text)
        self.assertNotIn('\u00a0', text)

    def test_a_cell_that_is_not_there_is_reported(self):
        report = apply_edit_job(self.source, self.target, [{'id': 'p0c999', 'page': 0, 'newText': 'x'}], [])
        self.assertEqual((report[0]['status'], report[0]['reason']), ('skipped', 'unsupported'))

    def test_a_page_without_a_table_has_no_cells(self):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 72), 'Only a line')
            page.draw_rect((60, 50, 300, 100))
            doc.save(self.target)
        self.assertEqual(extract_lines(self.target)['pages'][0]['cells'], [])


if __name__ == '__main__':
    unittest.main()
