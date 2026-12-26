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
LIBERATION_NARROW = '/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Regular.ttf'
LIBERATION_SANS = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
_narrow_cache = []


def narrow_font():
    """A narrow sans font file, for pages whose font is narrower than any substitute.
    Liberation 1.x (Debian 12, the server image) ships Liberation Sans Narrow; Liberation 2.x
    (Debian 13 and later) dropped it. Without it, build one: Liberation Sans squeezed to 82%
    width, under its own name, so these tests do not depend on which font package is installed."""
    if os.path.exists(LIBERATION_NARROW):
        return LIBERATION_NARROW
    if _narrow_cache:
        return _narrow_cache[0]
    from fontTools.ttLib import TTFont
    k = 0.82
    font = TTFont(LIBERATION_SANS)
    glyf = font['glyf']
    for name in font.getGlyphOrder():
        g = glyf[name]
        if g.isComposite():
            for c in g.components:
                c.x = round(c.x * k)
        elif g.numberOfContours > 0:
            g.coordinates.scale((k, 1))
            g.coordinates.toInt()
        g.recalcBounds(glyf)
    font['hmtx'].metrics = {n: (round(w * k), round(lsb * k)) for n, (w, lsb) in font['hmtx'].metrics.items()}
    for rec in font['name'].names:
        if rec.nameID in (1, 3, 4, 6, 16):
            rec.string = 'TestSansNarrow' if rec.nameID == 6 else 'Test Sans Narrow'
    path = os.path.join(tempfile.mkdtemp(), 'TestSansNarrow.ttf')
    font.save(path)
    _narrow_cache.append(path)
    return path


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

    def test_unembedded_helvetica_uses_liberation_sans(self):
        doc, line = self.setup_line(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='helv'))
        choice = edit_engine.choose_font(doc, 0, line, 'Hello', False, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertIn('Liberation Sans', choice.name)
        self.assertTrue(choice.fontfile.endswith('LiberationSans-Regular.ttf'))

    def test_bold_request_on_page_font_uses_substitute_bold_variant(self):
        doc, line = self.setup_line(self.embed(CARLITO))
        choice = edit_engine.choose_font(doc, 0, line, 'Hello', True, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertTrue(choice.fontfile.endswith('Carlito-Bold.ttf'))
        self.assertIn('bold', choice.note.lower())

    def test_letter_no_font_has_is_listed_and_the_rest_still_use_a_real_font(self):
        doc, line = self.setup_line(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='helv'))
        choice = edit_engine.choose_font(doc, 0, line, 'Hello \u6f22', False, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertEqual(choice.missing, ['\u6f22'])

    def test_unlisted_family_falls_back_to_an_open_font_that_has_the_letters(self):
        doc, line = self.setup_line(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='helv'), font='Verdana')
        choice = edit_engine.choose_font(doc, 0, line, 'Gr\u00f6\u00dfe \u0416 \u03ac', False, False)
        self.assertEqual(choice.source, 'substitute')
        self.assertEqual(choice.missing, [])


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


class ApplyJobTests(unittest.TestCase):
    def build(self, draw, **kw):
        return make_pdf(draw, **kw)

    def edit_for(self, path, index=0, page=0, **over):
        line = edit_engine.extract_lines(path)['pages'][page]['lines'][index]
        edit = {'id': line['id'], 'page': page, 'bbox': line['bbox'], 'origin': line['origin'],
                'newText': 'Replaced', 'size': line['size'], 'color': line['color'],
                'bold': line['bold'], 'italic': line['italic'], 'font': line['font'],
                'embedded': line['embedded'], 'subset': line['subset'], 'editable': line['editable']}
        edit.update(over)
        return edit

    def run_job(self, path, edits=(), redactions=()):
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        report = edit_engine.apply_edit_job(path, out, list(edits), list(redactions))
        doc = pymupdf.open(out)
        self.addCleanup(doc.close)
        return doc, report

    def three_lines(self, p, i):
        p.insert_text((72, 100), 'Original headline', fontsize=14, fontname='helv')
        p.insert_text((72, 114), 'Line right below', fontsize=14, fontname='helv')
        p.insert_text((72, 300), 'Far away text', fontsize=11, fontname='helv')

    def test_old_text_is_gone_and_new_text_is_present(self):
        path = self.build(self.three_lines)
        doc, report = self.run_job(path, [self.edit_for(path, 0)])
        text = doc[0].get_text()
        self.assertNotIn('Original headline', text)
        self.assertIn('Replaced', text)
        self.assertEqual((report[0]['status'], report[0]['fontSource'], report[0]['scale']), ('applied', 'substitute', 1.0))

    def test_new_text_baseline_is_within_one_point_of_original(self):
        path = self.build(self.three_lines)
        doc, _ = self.run_job(path, [self.edit_for(path, 2)])
        spans = [sp for b in doc[0].get_text('dict')['blocks'] for l in b['lines'] for sp in l['spans'] if 'Replaced' in sp['text']]
        self.assertAlmostEqual(spans[0]['origin'][1], 300.0, delta=1.0)
        self.assertAlmostEqual(spans[0]['origin'][0], 72.0, delta=1.0)

    def test_neighbour_lines_are_untouched(self):
        path = self.build(self.three_lines)
        doc, _ = self.run_job(path, [self.edit_for(path, 0)])
        text = doc[0].get_text()
        self.assertIn('Line right below', text)
        self.assertIn('Far away text', text)

    def test_skipped_edit_leaves_old_text_and_reports_too_wide(self):
        def draw(p, i):
            p.insert_text((72, 100), 'Short', fontsize=12, fontname='helv')
            p.insert_text((140, 100), 'BLOCK', fontsize=12, fontname='helv')
        path = self.build(draw)
        doc, report = self.run_job(path, [self.edit_for(path, 0, newText='A very long replacement that cannot fit here')])
        self.assertIn('Short', doc[0].get_text())
        self.assertEqual((report[0]['status'], report[0]['reason']), ('skipped', 'too-wide'))

    def test_punctuation_and_descenders_are_removed_too(self):
        def draw(p, i):
            p.insert_text((72, 100), 'Total: 12.50, gypsy -', fontsize=14, fontname='helv')
            p.insert_text((72, 114), 'Line right below', fontsize=14, fontname='helv')
        path = self.build(draw)
        doc, _ = self.run_job(path, [self.edit_for(path, 0, newText='X')])
        text = doc[0].get_text()
        for left_over in ('Total', '12', '.50', 'gypsy', ' -'):
            self.assertNotIn(left_over, text)
        self.assertIn('Line right below', text)

    def test_empty_new_text_removes_the_line(self):
        path = self.build(self.three_lines)
        doc, report = self.run_job(path, [self.edit_for(path, 2, newText='   ')])
        self.assertNotIn('Far away text', doc[0].get_text())
        self.assertEqual((report[0]['status'], report[0]['removed']), ('applied', True))

    def test_edit_on_a_different_page_does_not_touch_others(self):
        def draw(p, i):
            p.insert_text((72, 100), f'Page {i} heading', fontsize=12, fontname='helv')
        path = self.build(draw, pages=2)
        doc, _ = self.run_job(path, [self.edit_for(path, 0, page=1)])
        self.assertIn('Page 0 heading', doc[0].get_text())
        self.assertNotIn('Page 1 heading', doc[1].get_text())
        self.assertIn('Replaced', doc[1].get_text())

    def test_redaction_removes_text_and_keeps_other_text_selectable(self):
        path = self.build(self.three_lines)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        doc, report = self.run_job(path, redactions=[{'id': 'r1', 'page': 0, 'bbox': line['bbox'], 'color': '#000000'}])
        text = doc[0].get_text()
        self.assertNotIn('Original headline', text)
        self.assertIn('Far away text', text)
        self.assertEqual(len(doc[0].get_images()), 0)
        self.assertEqual(report, [])

    def test_redaction_blanks_pixels_of_an_image_under_the_box(self):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), False)
        pix.set_rect(pix.irect, (255, 0, 0))
        def draw(p, i):
            p.insert_image(pymupdf.Rect(100, 100, 300, 300), pixmap=pix)
            p.insert_text((72, 60), 'Caption stays', fontsize=12, fontname='helv')
        path = self.build(draw)
        doc, _ = self.run_job(path, redactions=[{'id': 'r1', 'page': 0, 'bbox': [100, 100, 200, 300], 'color': '#000000'}])
        self.assertEqual(len(doc[0].get_images()), 1)
        shot = doc[0].get_pixmap(clip=pymupdf.Rect(110, 120, 190, 280), dpi=72)
        self.assertEqual(shot.pixel(40, 80), (0, 0, 0))
        right = doc[0].get_pixmap(clip=pymupdf.Rect(210, 120, 290, 280), dpi=72)
        self.assertEqual(right.pixel(40, 80), (255, 0, 0))
        self.assertIn('Caption stays', doc[0].get_text())

    def test_redaction_over_an_edited_line_removes_the_new_text_too(self):
        path = self.build(self.three_lines)
        edit = self.edit_for(path, 2)
        doc, _ = self.run_job(path, [edit], [{'id': 'r1', 'page': 0, 'bbox': edit['bbox'], 'color': '#000000'}])
        self.assertNotIn('Replaced', doc[0].get_text())
        self.assertNotIn('Far away text', doc[0].get_text())

    def test_vector_graphics_under_an_edit_box_survive(self):
        def draw(p, i):
            p.draw_rect(pymupdf.Rect(60, 80, 400, 110), color=None, fill=(0.9, 0.9, 0.2))
            p.insert_text((72, 100), 'On yellow', fontsize=12, fontname='helv')
        path = self.build(draw)
        doc, _ = self.run_job(path, [self.edit_for(path, 0)])
        self.assertGreaterEqual(len(doc[0].get_drawings()), 1)
        shot = doc[0].get_pixmap(clip=pymupdf.Rect(350, 85, 390, 105), dpi=72)
        for got, want in zip(shot.pixel(5, 5), (230, 230, 51)):
            self.assertAlmostEqual(got, want, delta=1)

    def test_backgrounds_are_sampled_before_removal(self):
        def draw(p, i):
            p.draw_rect(pymupdf.Rect(60, 80, 400, 110), color=None, fill=(0.8, 0.9, 1.0))
            p.insert_text((72, 100), 'Tinted line', fontsize=12, fontname='helv')
        path = self.build(draw)
        doc, _ = self.run_job(path, [self.edit_for(path, 0, newText='X')])
        shot = doc[0].get_pixmap(clip=pymupdf.Rect(150, 85, 160, 105), dpi=72)
        for got, want in zip(shot.pixel(5, 5), (204, 230, 255)):
            self.assertAlmostEqual(got, want, delta=1)

    def test_edit_with_unsupported_line_is_skipped_with_reason_unsupported(self):
        def draw(p, i):
            p.insert_text((72, 100), 'Rotated page', fontsize=12, fontname='helv')
            p.set_rotation(90)
        path = self.build(draw)
        doc, report = self.run_job(path, [self.edit_for(path, 0)])
        self.assertEqual((report[0]['status'], report[0]['reason']), ('skipped', 'unsupported'))
        self.assertIn('Rotated page', doc[0].get_text())

    def test_unknown_page_is_skipped_not_a_crash(self):
        path = self.build(self.three_lines)
        edit = self.edit_for(path, 0)
        edit['page'] = 7
        doc, report = self.run_job(path, [edit])
        self.assertEqual((report[0]['status'], report[0]['reason']), ('skipped', 'unsupported'))


class FixPassTests(unittest.TestCase):
    def run_job(self, path, edits=(), redactions=()):
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        report = edit_engine.apply_edit_job(path, out, list(edits), list(redactions))
        doc = pymupdf.open(out)
        self.addCleanup(doc.close)
        return doc, report

    def edit(self, path, text, index=0):
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][index]
        return {'id': line['id'], 'page': 0, 'newText': text}

    def test_helvetica_line_edited_with_symbols_renders_every_letter(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Price list', fontsize=12, fontname='helv'))
        wanted = 'Price 5 \u20ac \u2013 \u201cok\u201d'
        doc, report = self.run_job(path, [self.edit(path, wanted)])
        self.assertEqual(doc[0].get_text().strip(), wanted)
        self.assertEqual((report[0]['fontSource'], report[0]['missing']), ('substitute', []))

    def test_only_letters_no_font_can_draw_are_reported_missing(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=12, fontname='dj', fontfile=DEJAVU), subset=True)
        wanted = 'Gr\u00f6\u00dfe 5\u20ac \u0416 \u03ac \u4e2d'
        doc, report = self.run_job(path, [self.edit(path, wanted)])
        text = doc[0].get_text()
        for ch in 'Gr\u00f6\u00dfe5\u20ac\u0416\u03ac':
            self.assertIn(ch, text)
        self.assertEqual(report[0]['missing'], ['\u4e2d'])

    def test_tightly_spaced_next_line_survives_at_several_sizes(self):
        for size, pitch in ((12, 10), (24, 20), (9, 8)):
            with self.subTest(size=size):
                def draw(p, i, size=size, pitch=pitch):
                    p.insert_text((72, 100), 'First line here', fontsize=size, fontname='helv')
                    p.insert_text((72, 100 + pitch), 'Second line stays', fontsize=size, fontname='helv')
                    p.insert_text((72, 100 - pitch), 'Line above stays', fontsize=size, fontname='helv')
                path = make_pdf(draw)
                lines = edit_engine.extract_lines(path)['pages'][0]['lines']
                target = next(l for l in lines if l['text'] == 'First line here')
                doc, _ = self.run_job(path, [{'id': target['id'], 'page': 0, 'newText': 'Changed'}])
                text = doc[0].get_text()
                self.assertIn('Second line stays', text)
                self.assertIn('Line above stays', text)
                self.assertNotIn('First line here', text)

    def test_redaction_box_is_in_displayed_coordinates_on_a_rotated_page(self):
        def draw(p, i):
            p.insert_text((72, 100), 'Rotated secret', fontsize=12, fontname='helv')
            p.insert_text((72, 300), 'Other text stays', fontsize=12, fontname='helv')
            p.set_rotation(90)
        path = make_pdf(draw)
        doc = pymupdf.open(path)
        shown = pymupdf.Rect(72, 88, 160, 104) * doc[0].rotation_matrix        # where the secret appears on screen
        shown.normalize()
        doc.close()
        out, _ = self.run_job(path, redactions=[{'id': 'r1', 'page': 0, 'bbox': list(shown), 'color': '#000000'}])
        text = out[0].get_text()
        self.assertNotIn('Rotated secret', text)
        self.assertIn('Other text stays', text)

    def test_temporary_font_files_are_removed_when_the_process_ends(self):
        import subprocess
        folder = tempfile.mkdtemp()
        code = (
            "import sys, pymupdf, edit_engine\n"
            "doc = pymupdf.open(sys.argv[1]); line = edit_engine.extract_lines(sys.argv[1])['pages'][0]['lines'][0]\n"
            "c = edit_engine.choose_font(doc, 0, line, 'Hello again', False, False); print(c.source)\n")
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello', fontsize=14, fontname='cf', fontfile=CARLITO))
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.run([sys.executable, '-c', code, path], cwd=here, env={**os.environ, 'TMPDIR': folder}, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), 'page', out.stderr)
        self.assertEqual(os.listdir(folder), [])


class MixedStyleTests(unittest.TestCase):
    """A line like 'Label: text' has a bold start and a regular end. Editing it must not turn all of it bold."""
    def mixed_line(self, p, i):
        p.insert_text((72, 100), 'Structural Works (RCP):', fontsize=11, fontname='hebo', color=(0.8, 0, 0))
        p.insert_text((72 + pymupdf.get_text_length('Structural Works (RCP):', 'hebo', 11), 100), ' 0% vs 100% plan; no progress recorded', fontsize=11, fontname='helv', color=(0, 0, 0))

    def edited(self, new_text):
        path = make_pdf(self.mixed_line)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        edit = {'id': line['id'], 'page': 0, 'newText': new_text, 'size': line['size'], 'color': line['color'],
                'bold': line['bold'], 'italic': line['italic']}
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        report = edit_engine.apply_edit_job(path, out, [edit], [])
        doc = pymupdf.open(out)
        self.addCleanup(doc.close)
        spans = [sp for b in doc[0].get_text('dict')['blocks'] for ln in b.get('lines', []) for sp in ln['spans'] if sp['text'].strip()]
        return line, spans, report

    def test_line_style_is_the_dominant_style_not_the_first_span(self):
        path = make_pdf(self.mixed_line)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        self.assertEqual(len(line['runs']), 2)
        self.assertTrue(line['runs'][0]['bold'])
        self.assertFalse(line['bold'])                      # most letters are regular
        self.assertEqual(line['color'], '#000000')

    def test_the_bold_label_stays_bold_when_the_rest_is_edited(self):
        line, spans, report = self.edited('Structural Works (RCP): 5% vs 100% plan; no progress recorded')
        self.assertEqual(report[0]['status'], 'applied')
        by_text = {sp['text']: sp for sp in spans}
        label = next(sp for sp in spans if sp['text'].startswith('Structural'))
        rest = next(sp for sp in spans if '5%' in sp['text'])
        self.assertTrue(label['flags'] & 16 or 'bold' in label['font'].lower())
        self.assertFalse(rest['flags'] & 16 or 'bold' in rest['font'].lower())
        self.assertEqual(label['color'], 0xCC0000)
        self.assertEqual(rest['color'], 0)

    def test_editing_the_label_itself_keeps_it_bold(self):
        _, spans, _ = self.edited('Structural Work (RCP): 0% vs 100% plan; no progress recorded')
        label = next(sp for sp in spans if sp['text'].startswith('Structural'))
        self.assertTrue(label['flags'] & 16 or 'bold' in label['font'].lower())

    def test_asking_for_a_style_applies_it_to_the_whole_line(self):
        path = make_pdf(self.mixed_line)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        edit = {'id': line['id'], 'page': 0, 'newText': 'All one style now', 'size': line['size'], 'color': '#0000ff',
                'bold': False, 'italic': False}
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        edit_engine.apply_edit_job(path, out, [edit], [])
        doc = pymupdf.open(out)
        self.addCleanup(doc.close)
        spans = [sp for b in doc[0].get_text('dict')['blocks'] for ln in b.get('lines', []) for sp in ln['spans'] if sp['text'].strip()]
        self.assertEqual({sp['color'] for sp in spans}, {0x0000FF})


class FontClassTests(unittest.TestCase):
    def test_sans_serif_names_are_sans(self):
        for name in ('Microsoft Sans Serif', 'MS Reference Sans Serif', 'LucidaSansSerif', 'FranklinGothic-Book'):
            self.assertEqual(edit_engine._family_class(name), 'sans', name)
            self.assertEqual(edit_engine.builtin_code(name, False, False), 'helv', name)

    def test_real_serif_and_mono_names_are_unchanged(self):
        self.assertEqual(edit_engine._family_class('TimesNewRomanPSMT'), 'serif')
        self.assertEqual(edit_engine._family_class('Noto Serif'), 'serif')
        self.assertEqual(edit_engine._family_class('Courier New'), 'mono')


if __name__ == '__main__':
    unittest.main()


class WidthMatchTests(unittest.TestCase):
    """A substitute font that is wider than the page font made an edited line look bigger. The edited line must
    come out about as wide as the original, so it looks the same size."""

    def line_width(self, path):
        doc = pymupdf.open(path)
        self.addCleanup(doc.close)
        spans = [sp for b in doc[0].get_text('dict')['blocks'] for ln in b.get('lines', []) for sp in ln['spans'] if sp['text'].strip()]
        return sum(sp['bbox'][2] - sp['bbox'][0] for sp in spans), max(sp['size'] for sp in spans)

    def edited(self, text, new_text):
        def draw(p, i):
            p.insert_text((72, 100), text, fontsize=18, fontfile=narrow_font(), fontname='narrow')
        path = make_pdf(draw, subset=True)                      # a subset font: the page's own font cannot be reused
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        edit = {'id': line['id'], 'page': 0, 'newText': new_text, 'size': line['size'], 'color': line['color'],
                'bold': line['bold'], 'italic': line['italic']}
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        report = edit_engine.apply_edit_job(path, out, [edit], [])
        return path, out, report

    def test_edited_line_is_not_wider_than_the_original(self):
        src, out, report = self.edited('16 September 2024', '26 September 2024')
        self.assertEqual(report[0]['fontSource'], 'substitute')
        before, size_before = self.line_width(src)
        after, size_after = self.line_width(out)
        self.assertLessEqual(size_after, size_before + 0.01)
        self.assertLess(after, before * 1.06)

    def test_a_metric_match_is_left_at_the_original_size(self):
        def draw(p, i):
            p.insert_text((72, 100), '16 September 2024', fontsize=18, fontname='helv')
        path = make_pdf(draw)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        edit = {'id': line['id'], 'page': 0, 'newText': '26 September 2024', 'size': line['size'], 'color': line['color'],
                'bold': line['bold'], 'italic': line['italic']}
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        edit_engine.apply_edit_job(path, out, [edit], [])
        self.assertAlmostEqual(self.line_width(out)[1], 18.0, places=1)


class GlyphHeightTests(unittest.TestCase):
    """Width alone is not enough: a stand-in font can have taller letters than the page font at the same width."""
    LIBERATION = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'

    def test_a_font_with_smaller_letters_gives_a_ratio_below_one(self):
        with open(CARLITO, 'rb') as fh:
            ratio = edit_engine._glyph_height_ratio(fh.read(), self.LIBERATION, '16 September 2024')
        self.assertIsNotNone(ratio)
        self.assertLess(ratio, 0.96)

    def test_the_same_font_gives_one(self):
        with open(self.LIBERATION, 'rb') as fh:
            ratio = edit_engine._glyph_height_ratio(fh.read(), self.LIBERATION, '16 September 2024')
        self.assertAlmostEqual(ratio, 1.0, places=3)

    def test_unreadable_font_data_gives_none_not_a_crash(self):
        self.assertIsNone(edit_engine._glyph_height_ratio(b'not a font', self.LIBERATION, 'abc'))

    def test_shorter_page_letters_pull_the_size_below_the_width_match_alone(self):
        def draw(p, i):
            p.insert_text((72, 100), '16 September 2024', fontsize=18, fontfile=GlyphHeightTests.LIBERATION, fontname='lib')
        path = make_pdf(draw, subset=True)           # same widths as the stand-in, so only the height ratio can move the size
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        doc = pymupdf.open(path)
        self.addCleanup(doc.close)
        edit = {'id': line['id'], 'page': 0, 'newText': '26 September 2024', 'size': line['size'], 'color': line['color'],
                'bold': line['bold'], 'italic': line['italic']}
        original = edit_engine._glyph_height_ratio
        try:
            edit_engine._glyph_height_ratio = lambda *a: None          # width only
            width_only = edit_engine._size_factor(doc, 0, line, edit, line['size'])
            edit_engine._glyph_height_ratio = lambda *a: 0.90          # the page's letters are 10% shorter
            with_height = edit_engine._size_factor(doc, 0, line, edit, line['size'])
        finally:
            edit_engine._glyph_height_ratio = original
        self.assertAlmostEqual(width_only, 1.0, places=2)
        self.assertLess(with_height, 0.96)
        self.assertGreaterEqual(with_height, edit_engine.MIN_MATCH)


class FitInExtractionTests(unittest.TestCase):
    def test_every_line_reports_how_much_smaller_an_edit_is_drawn(self):
        def draw(p, i):
            p.insert_text((72, 100), '16 September 2024', fontsize=18, fontfile=narrow_font(), fontname='narrow')
            p.insert_text((72, 140), 'Plain Helvetica line', fontsize=12, fontname='helv')
        lines = edit_engine.extract_lines(make_pdf(draw, subset=True))['pages'][0]['lines']
        fits = {ln['text'].split()[0]: ln['fit'] for ln in lines}
        self.assertLess(fits['16'], 0.95)
        self.assertAlmostEqual(fits['Plain'], 1.0, places=2)


class WeightMatchTests(unittest.TestCase):
    REG = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
    BOLD = '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'

    def stroke_for(self, page_font):
        import pymupdf
        def draw(p, i):
            p.insert_text((72, 100), 'Weight matching sample line', fontsize=14, fontfile=page_font, fontname='pf')
        path = make_pdf(draw, subset=False)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        choice = edit_engine.FontChoice('substitute', 'Liberation Sans', self.REG, None, [], '')
        drawn = [(line['text'], choice, line['size'], line['color'])]
        doc = pymupdf.open(path)
        return edit_engine._weight_boost(doc, 0, line, drawn)

    def test_a_heavier_original_gets_a_stroke(self):
        s = self.stroke_for(self.BOLD)
        self.assertGreater(s, 0.0)
        self.assertLessEqual(s, edit_engine.MAX_STROKE)

    def test_matching_weight_gets_no_stroke(self):
        self.assertEqual(self.stroke_for(self.REG), 0.0)

    def test_a_measured_stroke_is_drawn_and_reported(self):
        import pymupdf
        from unittest import mock
        def draw(p, i):
            p.insert_text((72, 100), 'Weight matching sample line', fontsize=14, fontname='helv')
        path = make_pdf(draw, subset=False)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        edit = {'id': line['id'], 'page': 0, 'newText': 'Weight matching sample', 'size': line['size'], 'color': line['color'],
                'bold': line['bold'], 'italic': line['italic']}
        with mock.patch.object(edit_engine, '_weight_boost', return_value=0.02):
            report = edit_engine.apply_edit_job(path, out, [edit], [])
        self.assertEqual(report[0]['status'], 'applied')
        self.assertIn('Thickened', report[0]['note'])
        stream = pymupdf.open(out)[0].read_contents()
        self.assertIn(b'2 Tr', stream)


def make_subset_font(text, name='ABCDEE+TestSans'):
    """A real subset of DejaVu Sans that keeps its Unicode map, like the subsets Word and Office write into PDFs."""
    from fontTools import subset
    from fontTools.ttLib import TTFont
    font = TTFont(DEJAVU)
    opts = subset.Options()
    opts.notdef_outline = True
    opts.name_IDs = ['*']
    sub = subset.Subsetter(opts)
    sub.populate(text=text)
    sub.subset(font)
    for rec in font['name'].names:
        if rec.nameID in (1, 4, 6, 16):
            rec.string = name
        elif rec.nameID in (2, 17):
            rec.string = ''
    path = os.path.join(tempfile.mkdtemp(), 'sub.ttf')
    font.save(path)
    return path


class SubsetReuseTests(unittest.TestCase):
    def setUp(self):
        self.font = make_subset_font('Hello World')
        self.path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello World', fontsize=14, fontname='sub', fontfile=self.font))
        self.line = edit_engine.extract_lines(self.path)['pages'][0]['lines'][0]

    def run_edit(self, text):
        out = os.path.join(tempfile.mkdtemp(), 'out.pdf')
        edit = {'id': self.line['id'], 'page': 0, 'newText': text, 'size': self.line['size'], 'color': self.line['color'],
                'bold': self.line['bold'], 'italic': self.line['italic']}
        report = edit_engine.apply_edit_job(self.path, out, [edit], [])
        doc = pymupdf.open(out)
        self.addCleanup(doc.close)
        return doc, report[0]

    def test_the_line_is_a_subset(self):
        self.assertTrue(self.line['subset'])

    def test_letters_the_subset_has_are_drawn_in_the_page_font(self):
        doc, rep = self.run_edit('World Hello')
        self.assertEqual((rep['status'], rep['fontSource']), ('applied', 'page'))
        self.assertEqual(rep['scale'], 1.0)
        self.assertNotIn('Sized', rep['note'])
        self.assertEqual(doc[0].get_text().strip(), 'World Hello')

    def test_a_letter_the_subset_lacks_falls_back_to_a_stand_in_without_reporting_it_missing(self):
        doc, rep = self.run_edit('Hello Zebra')
        self.assertEqual(rep['fontSource'], 'substitute')
        self.assertEqual(rep['missing'], [])
        self.assertEqual(doc[0].get_text().strip(), 'Hello Zebra')

    def test_the_editor_preview_factor_ignores_the_subset(self):
        # extraction must not report 1.0 just because the subset could draw the old words: the browser previews in Arial
        doc = pymupdf.open(self.path)
        self.addCleanup(doc.close)
        self.assertEqual(edit_engine._size_factor(doc, 0, self.line, {}, self.line['size']), 1.0)
        self.assertEqual(edit_engine._size_factor(doc, 0, self.line, {}, self.line['size'], reuse_subset=False), self.line['fit'])

    def test_a_subset_without_a_unicode_map_is_not_used(self):
        path = make_pdf(lambda p, i: p.insert_text((72, 100), 'Hello World', fontsize=14, fontname='dj', fontfile=DEJAVU), subset=True)
        line = edit_engine.extract_lines(path)['pages'][0]['lines'][0]
        doc = pymupdf.open(path)
        self.addCleanup(doc.close)
        self.assertEqual(edit_engine.choose_font(doc, 0, line, 'Hello', False, False).source, 'substitute')


class EditedBeforeTests(unittest.TestCase):
    """A saved file is opened and edited again. The fonts of the first edit are still in it."""

    def test_a_second_edit_is_drawn_in_its_own_font(self):
        def draw(page, _i):
            page.insert_text((72, 100), 'First line', fontsize=14, fontname='helv')
            page.insert_text((72, 200), 'Second line', fontsize=14, fontname='cour')
        path = make_pdf(draw)
        again, last = path + '.1.pdf', path + '.2.pdf'
        self.addCleanup(lambda: [os.remove(p) for p in (again, last) if os.path.exists(p)])
        edit_engine.apply_edit_job(path, again, [{'id': 'p0l0', 'page': 0, 'newText': 'First change'}], [])
        line = next(ln for ln in edit_engine.extract_lines(again)['pages'][0]['lines'] if 'Second' in ln['text'])
        edit_engine.apply_edit_job(again, last, [{'id': line['id'], 'page': 0, 'newText': 'Second change'}], [])
        fonts = {ln['text']: ln['font'] for ln in edit_engine.extract_lines(last)['pages'][0]['lines']}
        self.assertEqual(fonts, {'First change': 'LiberationSans', 'Second change': 'LiberationMono'})


class FormFieldTests(unittest.TestCase):
    """What was typed into a form field or a note is not part of the page, so an edit cannot replace it."""

    def test_a_filled_field_and_a_note_are_not_offered_as_lines(self):
        def draw(page, _i):
            page.insert_text((72, 60), 'Name', fontsize=11)
            field = pymupdf.Widget()
            field.field_type, field.field_name, field.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, 'name', 'Made Up'
            field.rect = pymupdf.Rect(72, 85, 250, 105)
            page.add_widget(field)
            page.add_freetext_annot((72, 285, 250, 305), 'A typed note')
        self.assertEqual([ln['text'] for ln in edit_engine.extract_lines(make_pdf(draw))['pages'][0]['lines']], ['Name'])

    def test_an_empty_cell_with_a_field_in_it_is_left_to_the_field(self):
        def draw(page, _i):
            for x in (50, 150, 250):
                page.draw_line((x, 50), (x, 90))
            for y in (50, 70, 90):
                page.draw_line((50, y), (250, y))
            page.insert_text((54, 64), 'Name')
            field = pymupdf.Widget()
            field.field_type, field.field_name, field.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, 'name', 'Made Up'
            field.rect = pymupdf.Rect(152, 52, 248, 68)
            page.add_widget(field)
        cells = edit_engine.extract_lines(make_pdf(draw))['pages'][0]['cells']
        self.assertEqual([(c['text'], c['editable'], c['reason']) for c in cells],
                         [('Name', True, None), ('', False, 'form-field'), ('', True, None), ('', True, None)])


def words_left_in(path, words):
    """Whether any object of the file, in use or not, still holds the words."""
    with pymupdf.open(path) as doc:
        for xref in range(1, doc.xref_length()):
            held = doc.xref_object(xref).encode() + (doc.xref_stream(xref) or b'' if doc.xref_is_stream(xref) else b'')
            if words.encode() in held or words.encode().hex().encode() in held.lower():
                return True
    return False


class RedactionLeavesNothingTests(unittest.TestCase):
    BOX = {'page': 0, 'bbox': [60, 80, 300, 110], 'color': '#000000'}

    def redact(self, draw):
        """The file after both ways of redacting: the workspace's, and the older route's."""
        return self.redact_file(make_pdf(draw))

    def redact_file(self, path):
        import json
        import convert
        self.assertTrue(words_left_in(path, 'SECRETWORD'))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        new, old, boxes = (os.path.join(folder.name, name) for name in ('new.pdf', 'old.pdf', 'boxes.json'))
        edit_engine.apply_edit_job(path, new, [], [self.BOX])
        with open(boxes, 'w') as f:
            json.dump([self.BOX], f)
        convert.redact_apply(path, old, boxes)
        return new, old

    def test_the_words_are_nowhere_in_the_file(self):
        for path in self.redact(lambda p, i: p.insert_text((72, 100), 'SECRETWORD')):
            self.assertFalse(words_left_in(path, 'SECRETWORD'), path)

    def test_a_filled_form_field_goes_and_other_fields_stay(self):
        def draw(page, _i):
            for name, value, y in (('a', 'SECRETWORD', 85), ('b', 'Stays', 185)):
                field = pymupdf.Widget()
                field.field_type, field.field_name, field.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, name, value
                field.rect = pymupdf.Rect(72, y, 250, y + 20)
                page.add_widget(field)
        for path in self.redact(draw):
            self.assertFalse(words_left_in(path, 'SECRETWORD'), path)
            with pymupdf.open(path) as doc:
                self.assertEqual([w.field_value for w in doc[0].widgets()], ['Stays'])

    def test_the_comment_of_a_highlight_goes(self):
        def draw(page, _i):
            page.insert_text((72, 100), 'hello there')
            mark = page.add_highlight_annot((72, 85, 150, 105))
            mark.set_info(content='SECRETWORD')
            mark.update()
        for path in self.redact(draw):
            self.assertFalse(words_left_in(path, 'SECRETWORD'), path)

    def test_the_copy_kept_for_reading_aloud_goes(self):
        def draw(page, _i):
            page.insert_text((72, 100), 'abc')
            page.insert_text((72, 300), 'stays')
            xref = page.get_contents()[0]
            page.parent.update_stream(xref, b'/Span <</ActualText (SECRETWORD \\(two\\))>> BDC\n' + page.parent.xref_stream(xref) + b'\nEMC')
        for path in self.redact(draw):
            self.assertFalse(words_left_in(path, 'SECRETWORD'), path)
            with pymupdf.open(path) as doc:
                self.assertEqual(doc[0].get_text().strip(), 'stays')


    def test_a_value_kept_above_the_field_goes(self):
        def draw(page, _i):
            field = pymupdf.Widget()
            field.field_type, field.field_name, field.field_value, field.rect = pymupdf.PDF_WIDGET_TYPE_TEXT, 'a', 'x', pymupdf.Rect(72, 85, 250, 105)
            page.add_widget(field)
            doc, xref = page.parent, next(page.widgets()).xref
            parent = doc.get_new_xref()
            doc.update_object(parent, f'<</FT/Tx/T(a)/V(SECRETWORD)/DV(SECRETWORD)/Kids[{xref} 0 R]>>')
            for key, value in (('Parent', f'{parent} 0 R'), ('V', 'null'), ('T', 'null')):
                doc.xref_set_key(xref, key, value)
            doc.xref_set_key(doc.pdf_catalog(), 'AcroForm/Fields', f'[{parent} 0 R]')
        for path in self.redact(draw):
            self.assertFalse(words_left_in(path, 'SECRETWORD'), path)

    def test_descriptions_of_the_page_go_and_those_of_other_pages_stay(self):
        def draw(page, i):
            page.insert_text((72, 100), 'abc')
            if i == 0:
                return
            doc = page.parent
            top, first, second, listed = (doc.get_new_xref() for _ in range(4))
            doc.update_object(first, f'<</Type/StructElem/S/Span/P {top} 0 R/Pg {doc.page_xref(0)} 0 R/ActualText(SECRETWORD)/Alt(SECRETWORD)/K 0>>')
            doc.update_object(second, f'<</Type/StructElem/S/Figure/P {top} 0 R/Pg {doc.page_xref(1)} 0 R/Alt(A photo of the yard)/K 0>>')
            doc.update_object(top, f'<</Type/StructTreeRoot/K[{first} 0 R {second} 0 R]>>')
            doc.xref_set_key(doc.pdf_catalog(), 'StructTreeRoot', f'{top} 0 R')
            doc.update_object(listed, '<</ActualText(SECRETWORD)>>')
            doc.xref_set_key(int(doc.xref_get_key(doc.page_xref(0), 'Resources')[1].split()[0]), 'Properties', f'<</MC0 {listed} 0 R>>')
        path = make_pdf(draw, pages=2)
        for new in self.redact_file(path):
            self.assertFalse(words_left_in(new, 'SECRETWORD'), new)
            self.assertTrue(words_left_in(new, 'A photo of the yard'), new)


class RedactTurnedPageTests(unittest.TestCase):
    def test_the_box_covers_the_words_on_a_turned_and_cropped_page(self):
        for turn in (0, 90, 180, 270):
            def draw(page, _i):
                page.insert_text((200, 300), 'hidden', fontsize=20)
                page.set_cropbox(pymupdf.Rect(100, 150, 500, 650))
                page.set_rotation(turn)
            path = make_pdf(draw)
            with pymupdf.open(path) as doc:
                box = (pymupdf.Rect(doc[0].get_text('words')[0][:4]) * doc[0].rotation_matrix).normalize()
            out = path.replace('in.pdf', 'out.pdf')
            edit_engine.apply_edit_job(path, out, [], [{'page': 0, 'bbox': list(box), 'color': '#ff0000'}])
            with pymupdf.open(out) as doc, self.subTest(turn=turn):
                middle = (box.tl + box.br) / 2
                self.assertEqual(doc[0].get_pixmap().pixel(int(middle.x), int(middle.y))[:3], (255, 0, 0))
                self.assertEqual((doc[0].rotation, doc[0].get_text().strip()), (turn, ''))


class LinkTests(unittest.TestCase):
    def test_changed_words_keep_their_link_and_cleared_words_lose_it(self):
        def draw(page, i):
            for n, y in enumerate((100, 200, 300)):
                page.insert_text((72, y), f'Line {n} of page {i}', fontsize=12)
                box = pymupdf.Rect(72, y - 12, 160, y + 4)
                page.insert_link({'kind': pymupdf.LINK_URI, 'uri': f'https://example.test/{n}', 'from': box} if n != 1 else
                                 {'kind': pymupdf.LINK_GOTO, 'page': 0, 'to': pymupdf.Point(0, 50), 'from': box})
            page.set_cropbox(pymupdf.Rect(20, 30, 600, 700))
        path = make_pdf(draw, pages=2)
        out = path + '.out.pdf'
        self.addCleanup(lambda: os.remove(out))
        with pymupdf.open(path) as doc:
            before = [(link['kind'], link.get('uri'), link['from'].round()) for link in doc[1].get_links()]
        edits = [{'id': f'p1l{n}', 'page': 1, 'newText': text} for n, text in enumerate(('Other words', 'More words', ''))]
        edit_engine.apply_edit_job(path, out, edits, [])
        with pymupdf.open(out) as doc:
            links = doc[1].get_links()
            self.assertEqual([(link['kind'], link.get('uri'), link['from'].round()) for link in links], before[:2])
            self.assertEqual(links[1]['page'], 0)


class RedactOverDrawingsTests(unittest.TestCase):
    def redact(self, draw, box, turn=0):
        path = make_pdf(draw)
        with pymupdf.open(path) as doc:
            doc[0].set_rotation(turn)
            shown = pymupdf.Rect(box) * doc[0].rotation_matrix
            shown.normalize()
            doc.save(path + '.in.pdf')
        out = path + '.out.pdf'
        self.addCleanup(lambda: [os.remove(p) for p in (path + '.in.pdf', out)])
        edit_engine.apply_edit_job(path + '.in.pdf', out, [], [{'page': 0, 'bbox': list(shown), 'color': '#000000'}])
        doc = pymupdf.open(out)
        self.addCleanup(doc.close)
        doc[0].set_rotation(0)
        return doc[0]

    def test_a_coloured_page_and_the_lines_of_a_table_stay(self):
        def draw(page, _i):
            page.draw_rect(page.rect, color=None, fill=(0, 0, .5))
            grid = page.new_shape()
            for k in range(4):
                grid.draw_line((50, 100 + k * 20), (350, 100 + k * 20))
                grid.draw_line((50 + k * 100, 100), (50 + k * 100, 160))
            grid.finish(color=(1, 1, 0))
            grid.commit()
            page.insert_text((154, 134), 'Secret', fontsize=11, color=(1, 1, 1))
        for turn in (0, 90):
            page = self.redact(draw, (145, 122, 200, 138), turn)
            picture = page.get_pixmap()
            self.assertEqual(picture.pixel(500, 700), (0, 0, 127), turn)          # the ground of the page
            self.assertGreater(picture.pixel(300, 120)[0], 100, turn)             # a line of the table
            self.assertEqual(picture.pixel(170, 130), (0, 0, 0), turn)
            self.assertNotIn('Secret', page.get_text())

    def test_a_signature_half_under_the_box_goes_whole(self):
        def draw(page, _i):
            page.draw_bezier((100, 100), (130, 60), (160, 140), (200, 100))
            page.draw_polyline([(100, 300), (110, 290), (120, 300), (130, 290), (200, 300)])
        for box, left in (((90, 80, 150, 120), 290), ((90, 280, 150, 310), 60)):
            kept = [d for d in self.redact(draw, box).get_drawings() if d['type'] == 's']
            self.assertEqual(len(kept), 1)
            self.assertAlmostEqual(kept[0]['rect'].y0, left, delta=10)


class LongFontNameTests(unittest.TestCase):
    def test_a_name_cut_at_24_characters_still_finds_its_page_font(self):
        self.assertTrue(edit_engine._same_font(edit_engine._clean('FranklinGothic-BookItali'),
                                               edit_engine._clean('BCDFEE+FranklinGothic-BookItalic')))
        self.assertFalse(edit_engine._same_font(edit_engine._clean('Arial'), edit_engine._clean('ArialNarrow')))   # short names must match exactly

    def test_the_table_lookup_survives_a_cut_name(self):
        table = {'franklingothicbookitalic': {'embedded': True, 'subset': True}, 'arial': {'embedded': False, 'subset': False}}
        self.assertEqual(edit_engine._font_info(table, 'FranklinGothic-BookItali'), {'embedded': True, 'subset': True})
        self.assertEqual(edit_engine._font_info(table, 'Unknown'), {'embedded': False, 'subset': False})


class DenseTables(unittest.TestCase):
    """A four page table has about a thousand short lines. Each font must be opened once, not once for every line."""

    FONT = '/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf'

    def _table(self, folder, subset):
        import pymupdf
        doc = pymupdf.open()
        for _ in range(4):
            page = doc.new_page(width=842, height=595)
            for row in range(40):
                for col in range(6):
                    page.insert_text((40 + col * 130, 40 + row * 13), f'R{row}C{col} Boilermaking 2026', fontname='cal', fontfile=self.FONT, fontsize=8)
        if subset:
            doc.subset_fonts()
        path = os.path.join(folder, f'table{int(subset)}.pdf')
        doc.save(path, garbage=3, deflate=True)
        return path

    def test_fonts_are_opened_once_however_many_lines_there_are(self):
        import tempfile
        from unittest import mock
        import pymupdf
        from fontTools import ttLib
        if not os.path.exists(self.FONT):
            self.skipTest('Carlito is not installed')
        with tempfile.TemporaryDirectory() as folder:
            for subset in (True, False):
                with self.subTest(subset=subset):
                    path = self._table(folder, subset)
                    for name in ('_open_font', '_letter_shapes', '_font_on_disk'):          # start from nothing remembered
                        if hasattr(edit_engine, name):
                            getattr(edit_engine, name).cache_clear()
                    with mock.patch.object(ttLib, 'TTFont', wraps=ttLib.TTFont) as shapes, mock.patch.object(pymupdf, 'Font', wraps=pymupdf.Font) as fonts:
                        pages = edit_engine.extract_lines(path)['pages']
                    self.assertEqual(sum(len(p['lines']) for p in pages), 960)
                    self.assertTrue(all(line['editable'] for p in pages for line in p['lines']))
                    self.assertLess(shapes.call_count + fonts.call_count, 10)
