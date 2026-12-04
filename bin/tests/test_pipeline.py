"""Synthetic fixtures only: never compile or build any real book."""
import copy
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import logos
import pipeline as p
import publishing as pub


def fixture(unit='1', **extra):
    return dict(division='01-fixture', chapter='01', unit=unit, ot='धर्म & <source>',
                nt='English & <translation>', alignment='fixture-explicit-id', **extra)


def corpus(*records, complete=False):
    return dict(schema=1, book='fixture', complete=complete, sources=[], records=list(records))


class TextTests(unittest.TestCase):
    def test_cli_reports_failed_books_after_continuing(self):
        selected = [dict(id='broken'), dict(id='healthy')]
        errors = io.StringIO()
        with patch.object(logos, 'books', return_value=selected), \
                patch.object(logos, 'perform', side_effect=[ValueError('Explanation'), None]) as perform, \
                contextlib.redirect_stderr(errors):
            result = logos.main(['normalize', 'all'])
        self.assertEqual(result, 1)
        self.assertEqual(perform.call_count, 2)
        self.assertIn('Explanation', errors.getvalue())
        self.assertIn('normalize FAILED', errors.getvalue())
        self.assertIn('normalize: 1 succeeded; 1 failed: broken.', errors.getvalue())

    def test_overlap_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Overlapping'):
            p.validate(corpus(fixture('1-3'), fixture('3-4')))

    def test_no_guessed_pair(self):
        row = fixture()
        row['alignment'] = None
        with self.assertRaisesRegex(ValueError, 'alignment evidence'):
            p.validate(corpus(row))

    def test_partial_is_not_a_release(self):
        with self.assertRaisesRegex(ValueError, 'complete work'):
            p.validate(corpus(fixture()), require_ready=True)
        self.assertEqual(len(p.validate(corpus(fixture()), require_ready=True, allow_partial=True)), 1)

    def test_traversal_and_empty_text_rejected(self):
        row = fixture()
        row['division'] = '../bad'
        row['ot'] = ''
        with self.assertRaisesRegex(ValueError, 'Invalid hierarchy'):
            p.validate(corpus(row))

    def test_enuma_ignores_source_bibliography(self):
        parser = p.EnumaParser()
        parser.feed('<h2>Tablet 1</h2><ol start="7"><li>English<br/><strong>ak-ka</strong></li></ol><h2>Sources on CDLI</h2><ul><li>Not a verse</li></ul>')
        self.assertEqual([(r['unit'], r['ot'], r['nt']) for r in parser.records], [('7', 'ak-ka', 'English')])

    def test_gita_preserves_and_deduplicates_explicit_ranges(self):
        row = dict(chapter=1, verse='4-6', sanskrit='धर्म', translation='One combined translation')
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'data.json'
            p.write(path, [row, row, row])
            records, complete, note = p.gita(path)
            self.assertFalse(complete)
            self.assertEqual([r['unit'] for r in records], ['4-6'])
            self.assertIn('3 of 701', note)
            p.write(path, [row, {**row, 'translation':'Conflicting text'}])
            with self.assertRaisesRegex(ValueError, 'Conflicting duplicate'):
                p.gita(path)

    def test_gita_rejects_out_of_bounds(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'data.json'
            p.write(path, [dict(chapter=1, verse='48', sanskrit='धर्म', translation='English')])
            with self.assertRaisesRegex(ValueError, 'out of bounds'):
                p.gita(path)

    def test_export_is_repeatable_and_preserves_hand_edits(self):
        book = dict(id='fixture', title='Fixture')
        data = corpus(fixture('1-2'))
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)):
            directory = Path(td) / 'fixture'
            directory.mkdir()
            p.export(book, data)
            first = p.read_json(directory / 'generated.json')
            p.export(book, data)
            self.assertEqual(first, p.read_json(directory / 'generated.json'))
            original = directory / 'ot/01-fixture/01.md'
            original.write_text('Hand edit\n')
            with self.assertRaisesRegex(ValueError, 'protect changes'):
                p.export(book, data)
            self.assertEqual(original.read_text(), 'Hand edit\n')

    def test_unaligned_text_does_not_make_tex(self):
        book = dict(id='fixture', title='Fixture')
        row = fixture()
        row.update(nt=None, alignment=None)
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)):
            directory = Path(td) / 'fixture'
            directory.mkdir()
            p.export(book, corpus(row))
            self.assertTrue((directory / 'ot/01-fixture/01.md').exists())
            self.assertEqual(list((directory / 'tex').rglob('*.tex')), [])

    def test_tex_escapes_special_characters_once(self):
        self.assertEqual(p.tex('a&{b}\\c_#%$~^'), r'a\&\{b\}\textbackslash{}c\_\#\%\$\textasciitilde{}\textasciicircum{}')

    def test_independent_english_never_creates_pairs(self):
        data = corpus()
        data['english'] = [dict(division='01-fixture', chapter='01', unit='1', granularity='chapter', text='English only')]
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)):
            directory = Path(td) / 'fixture'
            directory.mkdir()
            p.export(dict(id='fixture', title='Fixture'), data)
            self.assertIn('English only', (directory / 'nt/01-fixture/01.md').read_text())
            self.assertEqual(list((directory / 'tex').rglob('*.tex')), [])
            with self.assertRaisesRegex(ValueError, 'Bilingual verse alignment'):
                p.validate(data, require_ready=True, allow_partial=True)

    def test_chinese_heading_conventions(self):
        self.assertEqual(p.chinese_number('一百二十'), 120)
        self.assertEqual(p.chinese_number('一二零'), 120)
        self.assertEqual(p.chinese_number(' 六 十 四 '), 64)
        self.assertEqual(p.roman_number('LVI'), 56)

    def test_readme_preserves_human_notes(self):
        book = {**p.books('beowulf')[0], 'id':'fixture'}
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)):
            directory = Path(td) / 'fixture'
            directory.mkdir()
            p.readme(book)
            readme = directory / 'README.md'
            readme.write_text(readme.read_text() + '\nHuman exception: keep this.\n')
            p.readme(book)
            self.assertTrue(readme.read_text().endswith('Human exception: keep this.\n'))
            self.assertEqual(readme.read_text().count('<!-- logos:status:start -->'), 1)

    def test_greek_anchor_ranges_keep_omissions_and_skip_note_paragraphs(self):
        book = dict(id='fixture', slug='fixture', cts='tlg0012.tlg001')
        opening = '<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body xml:base="urn:cts:tlg0012.tlg001.fixture"><div subtype="book" n="1">'
        closing = '</div></body></text></TEI>'
        original = opening + ''.join(f'<l n="{i}">Original {i}</l>' for i in range(1, 16) if i != 4) + closing
        english = opening + '<p><milestone unit="line" n="1"/>First. <milestone unit="line" n="5"/>Second. <milestone unit="line" n="5"/>Repeated. <milestone unit="line" n="999"/>Bad boundary. <milestone unit="line" n="10"/>Final.<note><p>Excluded note.</p></note></p>' + closing
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)):
            directory = Path(td) / 'fixture'
            directory.mkdir()
            a, b = directory / 'original.xml', directory / 'english.xml'
            a.write_text(original)
            b.write_text(english)
            data = p.greek(book, a, b)
            self.assertEqual([r['unit'] for r in data['records']], ['1-4', '5-9', '10-15'])
            self.assertEqual(data['records'][0]['source_lines'], [1, 2, 3])
            self.assertIn('Second. Repeated. Bad boundary.', data['records'][1]['nt'])
            self.assertNotIn('Excluded note', str(data['records']))
            self.assertEqual(len(data['alignment_notes']), 2)
            p.validate(data)


class PublicationTests(unittest.TestCase):
    def test_epub_synthetic_structure_escaping_and_determinism(self):
        book = dict(id='fixture', title='A & B', language='sa-Deva', english={'translator':'Fixture only'})
        files = pub.epub_files(book, corpus(fixture('1-2')))
        for name, content in files.items():
            if name.endswith(('.xml', '.opf', '.xhtml')):
                ET.fromstring(content)
        self.assertIn('Incomplete source edition', files['EPUB/package.opf'])
        self.assertIn('id="v-1-2"', files['EPUB/chapter-0001.xhtml'])
        self.assertIn('&amp; &lt;translation&gt;', files['EPUB/chapter-0001.xhtml'])
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / 'a.epub', Path(td) / 'b.epub'
            pub.write_epub(files, a)
            pub.write_epub(files, b)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            with zipfile.ZipFile(a) as archive:
                self.assertEqual(archive.namelist()[0], 'mimetype')
                self.assertEqual(archive.getinfo('mimetype').compress_type, zipfile.ZIP_STORED)

    def test_epubcheck_on_synthetic_fixture(self):
        if not __import__('shutil').which('epubcheck'):
            self.skipTest('epubcheck unavailable')
        book = dict(id='fixture', title='Fixture', language='sa-Deva', english={'translator':'Fixture only'})
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / 'fixture.epub'
            pub.write_epub(pub.epub_files(book, corpus(fixture(), complete=True)), output)
            pub.check_epub(output)

    def test_print_profiles_and_aliases(self):
        self.assertEqual(logos.route('babylon-gilgamesh-kdp'), ('kdp','babylon-gilgamesh'))
        self.assertEqual(logos.route('babylon'), ('pdf','babylon'))
        self.assertEqual(pub.print_profile('kdp-hardcover')['trim'], '7x10')
        self.assertEqual(pub.print_profile('lulu-hardcover')['processing'], 'original')
        self.assertEqual(pub.print_profile('kdp-paperback-original-7x10')['binding'], 'paperback')
        with self.assertRaisesRegex(ValueError, 'Unknown make target'):
            logos.route('not-a-book')
        for suffix in pub.target_suffixes():
            pub.print_profile(suffix)

    def test_static_devanagari_font_subset(self):
        import io
        from fontTools.ttLib import TTFont
        name, media, content = pub.original_font({'font':'Noto Serif Devanagari'}, 'धर्मक्षेत्रे')
        font = TTFont(io.BytesIO(content))
        self.assertNotIn('fvar', font)
        self.assertTrue({ord(c) for c in 'धर्मक्षेत्रे'} <= set(font.getBestCmap()))
        self.assertEqual(media, 'font/ttf')

    def test_plan_does_not_build_or_write(self):
        book = p.books('bhagavad-gita')[0]
        with patch.object(pub, 'latex', side_effect=AssertionError('must not build')), patch.object(pub, 'write', side_effect=AssertionError('must not write')):
            profile = pub.plan(book, 'kdp')
            self.assertEqual(len(profile['outputs']), 4)

    def test_changed_corpus_is_safely_normalized_before_build(self):
        book = dict(id='fixture', title='Fixture')
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)), patch.object(pub, 'HERE', Path(td)):
            directory = Path(td) / 'fixture'
            directory.mkdir()
            p.export(dict(id='fixture', title='Fixture'), corpus(fixture(), complete=True))
            data = p.read_json(directory / 'corpus.json')
            data['records'][0]['nt'] = 'Changed after normalization'
            p.write(directory / 'corpus.json', data)
            self.assertEqual(pub.ready(book)['records'][0]['nt'], 'Changed after normalization')
            self.assertIn('Changed after normalization', (directory / 'tex/01-fixture/01.tex').read_text())
            p.check_generated(book)

    def test_changed_source_blocks_build(self):
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)), patch.object(pub, 'HERE', Path(td)):
            directory = Path(td) / 'fixture'
            directory.mkdir()
            source = directory / 'source.txt'
            source.write_text('Captured source')
            data = corpus(fixture(), complete=True)
            data['sources'] = [dict(path='source.txt', sha256=p.digest(source))]
            p.export(dict(id='fixture', title='Fixture'), data)
            source.write_text('New upstream text')
            with self.assertRaisesRegex(ValueError, 'Captured source changed'):
                pub.ready(dict(id='fixture'))


if __name__ == '__main__':
    unittest.main()
