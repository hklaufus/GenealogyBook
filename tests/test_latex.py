import unittest

import latex


class LatexTest(unittest.TestCase):
    def test_escape_text_keeps_line_breaks(self):
        self.assertEqual(latex.escape_text('50% & more\nsecond_line'), '50\\% \\& more\nsecond\\_line')

    def test_person_reference(self):
        self.assertEqual(latex.get_person_name_with_reference('Jan & Co', 'Voorbeeld', 'I9999'),
                         r'\personref[chap:I9999]{Jan \& Co Voorbeeld}')

    def test_sub_levels_go_down_one_at_a_time(self):
        v_levels = [latex.Part, latex.Chapter, latex.Section, latex.Subsection, latex.Subsubsection,
                    latex.Paragraph, latex.Subparagraph]
        for v_level, v_next in zip(v_levels, v_levels[1:]):
            with self.subTest(v_level.__name__):
                with latex.create_sub_level(v_level('Parent'), 'Child') as v_sub_level:
                    self.assertIs(type(v_sub_level), v_next)

    def test_no_level_below_subparagraph(self):
        self.assertIsNone(latex.create_sub_level(latex.Subparagraph('Lowest')))

    def test_unknown_level_is_reported(self):
        with self.assertLogs(level='ERROR'):
            self.assertIsNone(latex.create_sub_level('not a level'))


if __name__ == '__main__':
    unittest.main()
