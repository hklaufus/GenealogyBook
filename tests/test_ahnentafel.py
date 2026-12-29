import pathlib
import tempfile
import unittest

import ahnentafel_chapter
import language

from tests.fake_gramps import FakeGramps, make_family


class AhnentafelTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(language.set_language, language.gLanguage)
        language.set_language('en')

    def test_generations_include_siblings(self):
        v_gramps = make_family()
        self.addCleanup(v_gramps.close)
        v_ahnentafel = ahnentafel_chapter.Ahnentafel('I9001', v_gramps.cursor)
        self.assertEqual(dict(v_ahnentafel.__generation_list__),
                         {'I9001': 1, 'I9002': 1, 'I9003': 2, 'I9007': 2, 'I9004': 2, 'I9005': 3, 'I9006': 3})

    def test_shared_ancestor_is_listed_once_in_the_nearest_generation(self):
        # I9012 is both the mother's father and the father's grandfather
        v_gramps = FakeGramps()
        self.addCleanup(v_gramps.close)
        v_gramps.add_person('I9010', p_parents=['F9010'])
        v_gramps.add_person('I9011', p_families=['F9010'], p_parents=['F9011'])
        v_gramps.add_person('I9012', p_families=['F9012', 'F9013'])
        v_gramps.add_person('I9013', p_families=['F9010'], p_parents=['F9013'])
        v_gramps.add_person('I9014', p_families=['F9011'], p_parents=['F9012'])
        v_gramps.add_family('F9010', 'I9011', 'I9013', ['I9010'])
        v_gramps.add_family('F9011', 'I9014', None, ['I9011'])
        v_gramps.add_family('F9012', 'I9012', None, ['I9014'])
        v_gramps.add_family('F9013', 'I9012', None, ['I9013'])

        v_list = ahnentafel_chapter.Ahnentafel('I9010', v_gramps.cursor).__generation_list__
        self.assertEqual([v_generation for v_handle, v_generation in v_list if v_handle == 'I9012'], [3])

    def test_written_chapter(self):
        v_gramps = make_family()
        self.addCleanup(v_gramps.close)
        with tempfile.TemporaryDirectory() as v_folder:
            ahnentafel_chapter.Ahnentafel('I9001', v_gramps.cursor, v_folder + '/').create_ahnentafel_chapter()
            v_text = pathlib.Path(v_folder, 'Ahnentafel.tex').read_text(encoding='utf-8')

        self.assertIn('Pedigree of Jan Test Voorbeeld', v_text.replace('%\n', ''))
        for v_line in (r'\personref[chap:I9001]{Jan Test Voorbeeld} & X\\',
                       r'\personref[chap:I9003]{Piet Voorbeeld} & XM\\',
                       r'\personref[chap:I9004]{Maria Proefman} & XF\\',
                       r'\personref[chap:I9006]{Truus Fictief} & XMF\\'):
            self.assertIn(v_line, v_text)


if __name__ == '__main__':
    unittest.main()
