"""The classics preserve received divisions and subdivide explicit bilingual pairs.

Inspect captured text, generated TeX and Make dry runs; never build a book.
"""
from collections import Counter
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import confucian
import editorial
import logos
import pipeline as p
import publishing
import verses


class ConfucianTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books = [b for b in p.CATALOG if b.get('source_adapter') == 'confucian']
        cls.sources = {b['slug']: confucian.acquire(b, verses=False) for b in cls.books}
        cls.corpora = {b['slug']: p.acquire_local(b) for b in cls.books}

    def test_all_eight_received_works_have_complete_frozen_bilingual_text(self):
        expected = {'great-learning': (11, 11), 'doctrine-of-the-mean': (33, 33),
                    'analects': (499, 20), 'mencius': (260, 14), 'classic-of-poetry': (1125, 305),
                    'book-of-documents': (368, 58), 'book-of-rites': (1884, 49),
                    'spring-and-autumn-annals': (1877, 245)}
        self.assertEqual(set(self.corpora), set(expected))
        for book in self.books:
            with self.subTest(book=book['id']):
                corpus = self.corpora[book['slug']]
                rows = p.validate(self.sources[book['slug']], require_ready=True)
                self.assertEqual((len(rows), len({(r['division'], r['chapter']) for r in rows})), expected[book['slug']])
                self.assertGreaterEqual(len(corpus['records']), len(rows))
                p.check_sources(book, corpus)
                with patch.object(editorial, 'Embeddings', side_effect=AssertionError('Published pairs need no alignment model')):
                    self.assertIs(editorial.refine(book, corpus), corpus)

    def test_reader_excludes_commentary_and_keeps_inline_chinese_unbroken(self):
        book = p.books('analects')[0]
        source = p.read_text(p.HERE / book['id'] / 'sources/reader-1.html')
        rows = confucian.reader_rows(source, 'analects', '1', 'https://example.invalid')
        self.assertIn('不亦君子乎', rows[0]['ot'])
        self.assertIn('Is it not pleasant to learn', rows[0]['nt'])
        self.assertNotIn('程子曰', ''.join(r['ot'] for r in rows))
        self.assertNotIn('Zhu Xi', ''.join(r['nt'] for r in rows))
        soup = BeautifulSoup(source, 'lxml')
        soup.find(id='1.2').decompose()
        with self.assertRaisesRegex(ValueError, 'passage coverage changed'):
            confucian.reader_rows(str(soup), 'analects', '1', 'https://example.invalid')

    def test_annals_ends_at_the_unicorn_and_retains_later_entries_separately(self):
        rows = self.sources['spring-and-autumn-annals']['records']
        main = [r for r in rows if r['division'] != '13-zuo-school-continuation']
        appendix = [r for r in rows if r['division'] == '13-zuo-school-continuation']
        self.assertEqual(len(main), 1851)
        self.assertEqual(len(appendix), 26)
        self.assertEqual(main[-1]['ot'], '十有四年，春，西狩獲麟。')
        self.assertEqual(main[-1]['source_references'][0]['label'], '12.14.1')
        self.assertTrue(appendix[-1]['ot'].endswith('孔丘卒。'))

    def test_poetry_has_every_poem_without_glosses_or_invented_lost_odes(self):
        corpus = self.corpora['classic-of-poetry']
        rows = corpus['records']
        self.assertEqual({int(r['chapter']) for r in rows}, set(range(1, 306)))
        self.assertTrue(rows[0]['ot'].startswith('關關雎鳩'))
        self.assertTrue(rows[0]['nt'].startswith('Guan-guan go the ospreys'))
        self.assertFalse(any('Nymphoides' in r['nt'] or 'Book of Odes' in r['nt'] for r in rows))
        self.assertEqual(len([a for a in corpus['source_apparatus'] if a['kind'] == 'lost-ode-title']), 3)

    def test_documents_preserves_translated_prefaces_and_repairs_the_missing_paragraph(self):
        corpus = self.sources['book-of-documents']
        rows = corpus['records']
        self.assertEqual(Counter(r['division'] for r in rows).keys(), {'01-yu', '02-xia', '03-shang', '04-zhou'})
        self.assertEqual([a['path'] for a in corpus['source_apparatus'] if a.get('kind') == 'noncanonical-source-addition'],
                         ['sources/shangshu/shangshu002.txt', 'sources/shangshu/shangshu008.txt'])
        final = next(r for r in rows if '三事暨大夫' in r['ot'])
        self.assertIn('secure the lasting happiness', final['nt'])
        self.assertTrue(any('太保乃作《旅獒》' in r['ot'] and 'Grand-Guardian' in r['nt'] for r in rows))
        self.assertFalse(any('[p.' in r['nt'] or 'English translation:' in r['nt'] for r in rows))
        first = [r for r in rows if r['division'] == '01-yu' and r['chapter'] == '01']
        old, _ = confucian.notes_pairs(p.read_text(p.HERE / 'china-book-of-documents/sources/shangshu/shangshu001.txt'))
        self.assertEqual(editorial.normalized_stream(first, 'ot'),
                         editorial.normalized_stream([dict(ot=ot) for ot, _ in old], 'ot'))
        self.assertFalse(any('inteUigent' in r['nt'] or '共 工' in r['ot'] for r in first))
        self.assertTrue(first[-1]['nt'].endswith("'Be reverent!'"))

    def test_unpaired_chinese_or_english_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'lacks English'):
            confucian.notes_pairs('原文。\nTranslation.\n另一段。')
        with self.assertRaisesRegex(ValueError, 'no preceding Chinese'):
            confucian.notes_pairs('Translation without an original.')

    def test_generated_tex_uses_three_arguments_with_blank_editable_commentary(self):
        for book in self.books:
            with self.subTest(book=book['id']):
                p.check_generated(book)
                count = 0
                for chapter in (p.HERE / book['id'] / 'tex').rglob('*.tex'):
                    text = chapter.read_text()
                    for original, english, comment in verses.parse(text):
                        self.assertIn(r'\hP{', text[slice(*original)])
                        self.assertIn(r'\eP{', text[slice(*english)])
                        self.assertEqual(text[slice(*comment)], '\n\n')
                        count += 1
                self.assertEqual(count, len(self.corpora[book['slug']]['records']))

    def test_bundled_fonts_cover_every_source_character(self):
        fonts = {}
        for book in self.books:
            path = (p.HERE / book['id'] / book['font_path']).resolve()
            if path not in fonts:
                with TTFont(path) as font:
                    fonts[path] = set(font.getBestCmap())
            required = {ord(c) for row in self.corpora[book['slug']]['records'] for c in row['ot'] if not c.isspace()}
            with self.subTest(book=book['id']):
                self.assertFalse(required - fonts[path])

    def test_top_level_and_local_targets_use_the_existing_publication_pipeline(self):
        suffixes = ('ebook', 'ebook-bw', 'kdp', 'kdp-hardcover', 'lulu', 'lulu-hardcover', 'suite', 'clean-all')
        for book in self.books:
            for suffix in suffixes:
                self.assertEqual(logos.route(book['slug'] + '-' + suffix), (suffix, book['slug']))
                self.assertEqual(logos.route(book['id'] + '-' + suffix), (suffix, book['id']))
        target = subprocess.check_output(['make', '-n', 'classic-of-poetry-kdp-hardcover'], cwd=p.HERE, text=True)
        self.assertIn('logos.py route classic-of-poetry-kdp-hardcover', target)
        target = subprocess.check_output(['make', '-n', 'ebook'], cwd=p.HERE / 'china-analects', text=True)
        self.assertIn('../bin/logos.py ebook china-analects', target)
        self.assertTrue(publishing.print_profile('kdp')['monochrome'])
        self.assertFalse(publishing.print_profile('lulu-hardcover')['monochrome'])


if __name__ == '__main__':
    unittest.main()
