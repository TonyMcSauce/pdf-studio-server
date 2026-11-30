"""Tests for the Edit PDF engine (edit_engine.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymupdf  # noqa: E402
import tempfile  # noqa: E402
import edit_engine  # noqa: E402

CARLITO = '/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf'
DEJAVU = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'


def make_pdf(draw, pages=1, width=612, height=792, subset=False):
    """Build a PDF in a temp folder. draw(page, index) puts content on each page. Returns its path."""
    doc = pymupdf.open()
    for i in range(pages):
        draw(doc.new_page(width=width, height=height), i)
    if subset:
        doc.subset_fonts()
    path = os.path.join(tempfile.mkdtemp(), 'in.pdf')
    doc.save(path)
    doc.close()
    return path


class SubstituteTests(unittest.TestCase):
    def test_arial_maps_to_liberation_sans_regular_and_bold(self):
        reg = edit_engine.substitute_for('Arial', False, False)
        bold = edit_engine.substitute_for('Arial-BoldMT', True, False)
        self.assertTrue(reg.path.endswith('LiberationSans-Regular.ttf'))
        self.assertTrue(bold.path.endswith('LiberationSans-Bold.ttf'))
        self.assertIn('Liberation Sans', reg.display)

    def test_times_new_roman_maps_to_liberation_serif(self):
        sub = edit_engine.substitute_for('TimesNewRomanPSMT', False, False)
        self.assertTrue(sub.path.endswith('LiberationSerif-Regular.ttf'))

    def test_courier_new_maps_to_liberation_mono(self):
        sub = edit_engine.substitute_for('CourierNewPSMT', False, False)
        self.assertTrue(sub.path.endswith('LiberationMono-Regular.ttf'))

    def test_calibri_maps_to_carlito_and_cambria_to_caladea(self):
        self.assertTrue(edit_engine.substitute_for('Calibri', False, False).path.endswith('Carlito-Regular.ttf'))
        self.assertTrue(edit_engine.substitute_for('Cambria', False, False).path.endswith('Caladea-Regular.ttf'))

    def test_italic_and_bold_pick_the_matching_variant_file(self):
        sub = edit_engine.substitute_for('Arial', True, True)
        self.assertTrue(sub.path.endswith('-BoldItalic.ttf'))
        self.assertTrue(os.path.exists(sub.path))
        self.assertTrue(edit_engine.substitute_for('Calibri', False, True).path.endswith('Carlito-Italic.ttf'))

    def test_open_fonts_map_to_themselves(self):
        self.assertTrue(edit_engine.substitute_for('Carlito-Regular', False, False).path.endswith('Carlito-Regular.ttf'))
        self.assertTrue(edit_engine.substitute_for('LiberationSerif-Bold', True, False).path.endswith('LiberationSerif-Bold.ttf'))

    def test_unknown_family_returns_none(self):
        self.assertIsNone(edit_engine.substitute_for('Papyrus', False, False))

    def test_subset_prefix_is_ignored(self):
        sub = edit_engine.substitute_for('ABCDEF+Calibri-Bold', True, False)
        self.assertTrue(sub.path.endswith('Carlito-Bold.ttf'))

    def test_builtin_code_helvetica_bold_italic_is_hebi(self):
        self.assertEqual(edit_engine.builtin_code('Helvetica-BoldOblique', True, True), 'hebi')
        self.assertEqual(edit_engine.builtin_code('Times-Roman', False, False), 'tiro')
        self.assertEqual(edit_engine.builtin_code('Courier', True, False), 'cobo')
        self.assertEqual(edit_engine.builtin_code('SomethingElse', False, False), 'helv')

    def test_ink_hex_formats_a_packed_color(self):
        self.assertEqual(edit_engine.ink_hex(0xff0000), '#ff0000')
        self.assertEqual(edit_engine.ink_hex(0), '#000000')


class ExtractLinesTests(unittest.TestCase):
    def first_line(self, path, page=0):
        return edit_engine.extract_lines(path)['pages'][page]['lines'][0]

    def test_returns_one_line_with_font_size_color_and_origin(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello world', fontsize=11, fontname='helv', color=(1, 0, 0)))
        out = edit_engine.extract_lines(path)
        page = out['pages'][0]
        self.assertEqual((page['pageIndex'], page['width'], page['height'], page['rotation']), (0, 612, 792, 0))
        self.assertEqual(len(page['lines']), 1)
        line = page['lines'][0]
        self.assertEqual(line['origin'], [72.0, 100.0])
        self.assertEqual(line['size'], 11)
        self.assertEqual(line['color'], '#ff0000')
        self.assertEqual(line['text'], 'Hello world')
        self.assertEqual(line['font'], 'Helvetica')
        self.assertTrue(line['editable'])
        self.assertIsNone(line['reason'])
        self.assertEqual(len(line['bbox']), 4)

    def test_bold_and_italic_flags_come_from_the_font(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Strong', fontsize=12, fontname='hebi'))
        line = self.first_line(path)
        self.assertTrue(line['bold'])
        self.assertTrue(line['italic'])
        plain = self.first_line(make_pdf(lambda p, i: p.insert_text((72, 100), 'Plain', fontsize=12, fontname='helv')))
        self.assertFalse(plain['bold'])
        self.assertFalse(plain['italic'])

    def test_subset_embedded_font_is_marked_subset_and_embedded(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=14, fontname='cf', fontfile=CARLITO), subset=True)
        line = self.first_line(path)
        self.assertTrue(line['embedded'])
        self.assertTrue(line['subset'])
        self.assertIn('Carlito', line['font'])

    def test_full_embedded_font_is_not_subset(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=14, fontname='cf', fontfile=CARLITO))
        line = self.first_line(path)
        self.assertTrue(line['embedded'])
        self.assertFalse(line['subset'])

    def test_unembedded_base14_is_not_embedded(self):
        line = self.first_line(make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='helv')))
        self.assertFalse(line['embedded'])
        self.assertFalse(line['subset'])

    def test_rotated_page_lines_are_not_editable(self):
        def draw(p, i):
            p.insert_text((72, 100), 'Rotated page', fontsize=12, fontname='helv')
            p.set_rotation(90)
        out = edit_engine.extract_lines(make_pdf(draw))
        self.assertEqual(out['pages'][0]['rotation'], 90)
        line = out['pages'][0]['lines'][0]
        self.assertFalse(line['editable'])
        self.assertEqual(line['reason'], 'rotated-page')

    def test_vertical_line_is_not_editable(self):
        path = make_pdf(lambda p, i: p.insert_text((300, 400), 'Sideways', fontsize=12, fontname='helv', rotate=90))
        line = self.first_line(path)
        self.assertFalse(line['editable'])
        self.assertEqual(line['reason'], 'vertical-text')

    def test_arabic_line_is_not_editable(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), '\u0645\u0631\u062d\u0628\u0627', fontsize=14, fontname='dj', fontfile=DEJAVU))
        line = self.first_line(path)
        self.assertFalse(line['editable'])
        self.assertEqual(line['reason'], 'right-to-left')

    def test_line_ids_are_unique_and_stable_between_calls(self):
        def draw(p, i):
            for n in range(3):
                p.insert_text((72, 100 + 30 * n), f'Line {n} on page {i}', fontsize=12, fontname='helv')
        path = make_pdf(draw, pages=2)
        first = [l['id'] for pg in edit_engine.extract_lines(path)['pages'] for l in pg['lines']]
        second = [l['id'] for pg in edit_engine.extract_lines(path)['pages'] for l in pg['lines']]
        self.assertEqual(first, second)
        self.assertEqual(len(set(first)), 6)
        self.assertEqual(first[0], 'p0l0')


def small_font(chars):
    """A real TrueType file with only `chars` in it (Carlito cut down), not a PDF subset: the page embeds it whole."""
    from fontTools import subset
    opts = subset.Options()
    opts.layout_features = []
    font = subset.load_font(CARLITO, opts)
    sub = subset.Subsetter(opts)
    sub.populate(text=chars)
    sub.subset(font)
    path = os.path.join(tempfile.mkdtemp(), 'Small.ttf')
    subset.save_font(font, path, opts)
    return path


class ChooseFontTests(unittest.TestCase):
    ASCII = ''.join(chr(c) for c in range(32, 127))

    def setup_line(self, draw, subset=False, **over):
        path = make_pdf(draw, subset=subset)
        doc = pymupdf.open(path)
        self.addCleanup(doc.close)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        line.update(over)
        return doc, line

    def embed(self, fontfile):
        return lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=14, fontname='cf', fontfile=fontfile)

    def test_full_embedded_font_with_all_letters_is_reused(self):
        doc, line = self.setup_line(self.embed(CARLITO))
        choice = edit_engine.choose_font(doc, 0, line, 'Hello again', False, False)
        self.assertEqual(choice.source, 'page')
        self.assertTrue(os.path.exists(choice.fontfile))
        self.assertEqual(choice.missing, [])

    def test_full_embedded_font_missing_a_letter_falls_back_to_substitute_and_lists_it(self):
        doc, line = self.setup_line(self.embed(small_font(self.ASCII)))
        choice = edit_engine.choose_font(doc, 0, line, 'Price 5\u20ac', False, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertEqual(choice.missing, ['\u20ac'])
        self.assertIn('Carlito', choice.name)

    def test_subset_font_is_replaced_by_its_metric_match(self):
        doc, line = self.setup_line(self.embed(CARLITO), subset=True)
        choice = edit_engine.choose_font(doc, 0, line, 'Hello', False, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertIn('Carlito', choice.name)
        self.assertTrue(choice.fontfile.endswith('Carlito-Regular.ttf'))

    def test_arial_named_font_uses_liberation_sans(self):
        doc, line = self.setup_line(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='helv'), font='ArialMT')
        choice = edit_engine.choose_font(doc, 0, line, 'Hello', False, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertIn('Liberation Sans', choice.name)

    def test_unembedded_helvetica_uses_builtin_code(self):
        doc, line = self.setup_line(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='helv'))
        choice = edit_engine.choose_font(doc, 0, line, 'Hello', False, False)
        self.assertEqual((choice.source, choice.builtin, choice.fontfile), ('builtin', 'helv', None))

    def test_bold_request_on_page_font_uses_substitute_bold_variant(self):
        doc, line = self.setup_line(self.embed(CARLITO))
        choice = edit_engine.choose_font(doc, 0, line, 'Hello', True, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertTrue(choice.fontfile.endswith('Carlito-Bold.ttf'))
        self.assertIn('bold', choice.note.lower())

    def test_letter_no_font_has_returns_builtin_and_lists_it(self):
        doc, line = self.setup_line(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='helv'))
        choice = edit_engine.choose_font(doc, 0, line, 'Hello \u6f22', False, False)
        self.assertEqual(choice.source, 'builtin')
        self.assertEqual(choice.missing, ['\u6f22'])


HELV = edit_engine.FontChoice('builtin', 'Helvetica', None, 'helv', [], '')


def width_of(text, size=12):
    return pymupdf.Font('helv').text_length(text, fontsize=size)


def text_of_width(target, size=12):
    """Some Helvetica text that is just over `target` points wide at `size`."""
    text = 'n'
    while width_of(text, size) < target:
        text += 'n'
    return text


class FitTests(unittest.TestCase):
    def page_with(self, *others):
        def draw(p, i):
            p.insert_text((72, 100), 'Hello world', fontsize=12, fontname='helv')
            for x, y, word in others:
                p.insert_text((x, y), word, fontsize=12, fontname='helv')
        doc = pymupdf.open(make_pdf(draw))
        self.addCleanup(doc.close)
        line = edit_engine.extract_lines(doc.name)['pages'][0]['lines'][0]
        return doc[0], line

    def fit(self, page, line, text, size=12):
        return edit_engine.fit_new_text(page, line['bbox'], line['origin'], text, HELV, size)

    def test_shorter_text_fits_at_full_size(self):
        page, line = self.page_with()
        fit = self.fit(page, line, 'Hi')
        self.assertEqual((fit.status, fit.size, fit.scale, fit.reason), ('fits', 12, 1.0, None))

    def test_longer_text_runs_into_free_space_to_the_right(self):
        page, line = self.page_with()
        old_width = line['bbox'][2] - line['bbox'][0]
        fit = self.fit(page, line, text_of_width(old_width * 1.3))
        self.assertEqual((fit.status, fit.scale), ('fits', 1.0))

    def test_text_stops_at_the_next_text_block(self):
        page, line = self.page_with((272, 100, 'BLOCK'))
        room = 272 - 2 - 72
        fit = self.fit(page, line, text_of_width(room * 1.1))
        self.assertEqual(fit.status, 'shrunk')
        self.assertGreaterEqual(fit.scale, 0.8)
        self.assertLess(fit.scale, 1.0)
        self.assertLess(fit.size, 12)
        self.assertLessEqual(width_of(text_of_width(room * 1.1), fit.size), room + 0.01)

    def test_text_needing_far_more_room_is_skipped(self):
        page, line = self.page_with((272, 100, 'BLOCK'))
        room = 272 - 2 - 72
        fit = self.fit(page, line, text_of_width(room * 1.3))
        self.assertEqual((fit.status, fit.reason), ('skipped', 'too-wide'))

    def test_text_on_other_lines_does_not_limit_the_room(self):
        page, line = self.page_with((272, 160, 'BELOW'))
        old_width = line['bbox'][2] - line['bbox'][0]
        self.assertEqual(self.fit(page, line, text_of_width(old_width * 2)).status, 'fits')

    def test_page_margin_of_18pt_is_respected(self):
        page, line = self.page_with()
        room = 612 - 18 - 72
        fit = self.fit(page, line, text_of_width(room * 1.1))
        self.assertEqual(fit.status, 'shrunk')
        self.assertLessEqual(width_of(text_of_width(room * 1.1), fit.size), room + 0.01)


if __name__ == '__main__':
    unittest.main()
