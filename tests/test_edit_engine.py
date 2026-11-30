"""Tests for the Edit PDF engine (edit_engine.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import edit_engine  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
