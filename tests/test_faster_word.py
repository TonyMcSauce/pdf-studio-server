"""PDF to Word with the quicker table code: the same document as the library makes on its own, and much sooner."""
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import faster_word  # noqa: E402

PLAIN = "import sys, time\nfrom pdf2docx import Converter\n"
QUICK = PLAIN + "import faster_word\nassert len(faster_word.apply()) == len(faster_word.WRITTEN_FOR)\n"
CONVERT = "t = time.process_time()\nfor a, b in zip(sys.argv[1::2], sys.argv[2::2]):\n    c = Converter(a); c.convert(b); c.close()\nprint('took', time.process_time() - t)\n"


def table(path, rows, spans):
    """A grid of 6 columns. spans(row) lists (first column, last column + 1, rows down) for the boxes that start in that row."""
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    across = [40, 100, 400, 480, 560, 660, 760]
    for row in range(rows):
        for first, end, down in spans(row):
            box = pymupdf.Rect(across[first], 40 + row * 12.5, across[end], 40 + (row + down) * 12.5)
            page.draw_rect(box, color=(0, 0, 0), fill=(1, 1, 0) if row % 7 == 3 else None, width=.7)
            page.insert_text((box.x0 + 2, box.y0 + 9.5), f'R{row}C{first} item', fontsize=8)
    doc.save(path)


def running_text(path):
    doc = pymupdf.open()
    page = doc.new_page()
    words = 'The quick brown fox jumps over the lazy dog and keeps going. ' * 9
    page.insert_textbox((72, 80, 290, 420), words, fontsize=11)
    page.insert_textbox((310, 80, 540, 420), words, fontsize=11)
    for i in range(12):
        page.insert_text((72, 450 + i * 20), f'Underlined line {i}', fontsize=12)
        page.insert_text((72.3, 450 + i * 20), f'Underlined line {i}', fontsize=12)        # printed twice, as fake bold is
        page.draw_line((72, 453 + i * 20), (180, 453 + i * 20))
    page.insert_link({'kind': pymupdf.LINK_URI, 'from': pymupdf.Rect(72, 440, 200, 455), 'uri': 'https://example.com'})
    doc.save(path)


def merged(row):
    if row % 6 == 0:
        return [(0, 6, 1)]
    if row % 6 == 1:
        return [(0, 1, 2), (1, 3, 1), (3, 4, 1), (4, 6, 1)]           # the first box is two rows tall
    if row % 6 == 2:
        return [(i, i + 1, 1) for i in range(1, 6)]
    return [(i, i + 1, 1) for i in range(6)]


class FasterWord(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        at = lambda name: os.path.join(cls.folder.name, name)
        table(at('dense.pdf'), 40, lambda row: [(i, i + 1, 1) for i in range(6)])
        table(at('merged.pdf'), 36, merged)
        running_text(at('text.pdf'))
        cls.names = ('dense', 'merged', 'text')
        cls.jobs = {}
        for way, code in (('plain', PLAIN), ('quick', QUICK)):                 # both at once: they do not share anything
            files = [at(name) for n in cls.names for name in (f'{n}.pdf', f'{n}.{way}.docx')]
            cls.jobs[way] = subprocess.Popen([sys.executable, '-c', code + CONVERT, *files], cwd=ROOT, text=True,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cls.took = {}
        for way, job in cls.jobs.items():
            out, err = job.communicate(timeout=170)
            if job.returncode:
                raise AssertionError(err[-2000:])
            cls.took[way] = float(out.split('took')[-1])

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_the_documents_are_the_same(self):
        for name in self.names:
            with self.subTest(name):
                plain, quick = (zipfile.ZipFile(os.path.join(self.folder.name, f'{name}.{way}.docx')) for way in ('plain', 'quick'))
                with plain, quick:
                    self.assertEqual(plain.namelist(), quick.namelist())
                    for part in plain.namelist():
                        self.assertEqual(plain.read(part), quick.read(part), part)

    def test_every_cell_and_the_yellow_rows_arrive(self):
        import docx
        found = docx.Document(os.path.join(self.folder.name, 'dense.quick.docx')).tables[0]
        self.assertEqual([[c.text for c in row.cells] for row in found.rows], [[f'R{r}C{c} item' for c in range(6)] for r in range(40)])
        self.assertIn('FFFF00', found.rows[3]._tr.xml.upper())
        self.assertNotIn('FFFF00', found.rows[4]._tr.xml.upper())

    def test_it_is_much_quicker(self):
        self.assertLess(self.took['quick'], self.took['plain'] / 2)

    def test_changed_library_code_is_left_alone(self):
        code = "import faster_word as f\nf.WRITTEN_FOR = {}\nfrom pdf2docx.common.Collection import Collection as C\nbefore = C.group_by_rows\nassert f.apply() == [] and C.group_by_rows is before\n"
        done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-1000:])
        self.assertIn('slower', done.stderr)


if __name__ == '__main__':
    unittest.main()
