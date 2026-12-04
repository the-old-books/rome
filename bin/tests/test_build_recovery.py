"""Build recovery, cache integrity and cleanup, with temporary editions only."""
import contextlib
import copy
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cleanup
import logos
import pipeline as p
import publishing as pub
import storage
import verses
from test_pipeline import corpus, fixture


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'fixture'
        self.root.mkdir()
        self.book = dict(id='fixture', title='Fixture')
        other = fixture()
        other['chapter'] = '02'
        self.data = corpus(fixture(), other, complete=True)
        for module in (p, pub):
            patcher = patch.object(module, 'HERE', self.base)
            patcher.start()
            self.addCleanup(patcher.stop)
        p.export(self.book, self.data)
        self.chapter = self.root / 'tex/01-fixture/01.tex'

    def note(self):
        self.chapter.write_text(self.chapter.read_text().replace('{\n\n}\n\n', '{A note with \\textbf{braces}.}\n\n'))

    def test_text_edit_requires_corpus_correction_and_preserves_commentary(self):
        self.note()
        self.chapter.write_text(self.chapter.read_text().replace(r'\eP{English', r'\eP{Reviewed English'))
        previous = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with self.assertRaisesRegex(ValueError, 'third .*commentary'):
            pub.ready(self.book)
        self.assertTrue(all(path.read_bytes() == data for path, data in previous.items()))
        corrected = copy.deepcopy(self.data)
        corrected['records'][0]['nt'] = corrected['records'][0]['nt'].replace('English', 'Reviewed English')
        p.export(self.book, corrected)
        self.assertIn('Reviewed English', self.chapter.read_text())
        self.assertEqual(verses.comments(self.root)[('01-fixture', '01', '1')], 'A note with \\textbf{braces}.')
        p.check_generated(self.book)

    def test_missing_chapter_and_markers_regenerate_without_losing_other_notes(self):
        self.note()
        (self.root / 'tex/01-fixture/02.tex').unlink()
        for name in ('normalized-corpus.sha256', 'normalized-recipe.sha256'):
            (self.root / name).unlink()
        pub.ready(self.book)
        self.assertTrue((self.root / 'tex/01-fixture/02.tex').is_file())
        self.assertIn('A note', self.chapter.read_text())
        p.check_generated(self.book)

    def test_missing_generated_manifest_recovers_notes_using_exact_corpus_body(self):
        self.note()
        storage.stored_path(self.root / 'generated.json').unlink()
        storage.stored_path(self.root / 'editable-tex.json').unlink()
        pub.ready(self.book)
        self.assertIn('A note', self.chapter.read_text())
        p.check_generated(self.book)

    def test_stale_checksum_recovers_only_exact_corpus_body(self):
        self.note()
        editable = p.read_json(self.root / 'editable-tex.json')
        editable['tex/01-fixture/01.tex']['body_sha256'] = 'stale old recipe'
        p.write(self.root / 'editable-tex.json', editable)
        p.export(self.book, self.data)
        self.assertIn('A note', self.chapter.read_text())
        p.check_generated(self.book)

    def test_code_change_repair_and_read_only_check(self):
        (self.root / 'normalized-recipe.sha256').write_text('older code')
        with self.assertRaises(p.NormalizationRequired):
            pub.ready(self.book, repair=False)
        self.assertEqual((self.root / 'normalized-recipe.sha256').read_text(), 'older code')
        pub.ready(self.book)
        p.check_generated(self.book)

    def test_changed_capture_is_not_hidden_by_auto_normalization(self):
        source = self.root / 'sources/captured.txt'
        p.write(source, 'Captured source')
        self.data['sources'] = [dict(path='sources/captured.txt', sha256=p.digest(source))]
        p.export(self.book, self.data)
        p.write(source, 'Changed upstream')
        (self.root / 'normalized-corpus.sha256').unlink()
        with patch.object(pub, 'export', side_effect=AssertionError('must not normalize')):
            with self.assertRaisesRegex(ValueError, 'Captured source changed'):
                pub.ready(self.book)

    def test_identical_gzip_and_plain_are_readable_but_conflicts_are_not(self):
        path = self.root / 'corpus.json'
        path.write_bytes(storage.read_bytes(path))
        p.check_generated(self.book)
        path.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'different text'):
            storage.read_json(path)

    def test_clean_and_clean_all_keep_editorial_layers(self):
        self.note()
        preserved = {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()}
        for name in ('build/work/output.pdf', 'master.pdf', 'cover-bw.pdf', 'pub/kdp/a.pdf',
                     'pub/lulu/a-report.json.gz', 'ebook/a.epub', 'ebook/cover.jpg', 'pdf/a.pdf',
                     'build-report.json.gz', 'pub/kdp/.gitkeep', 'pub/kdp/README.md'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('Fixture')
        cleanup.clean(self.root)
        self.assertFalse((self.root / 'build').exists())
        self.assertTrue((self.root / 'master.pdf').exists())
        cleanup.clean(self.root, all_outputs=True)
        self.assertFalse((self.root / 'master.pdf').exists())
        self.assertFalse((self.root / 'ebook/a.epub').exists())
        self.assertFalse((self.root / 'pub/lulu/a-report.json.gz').exists())
        self.assertTrue((self.root / 'pub/kdp/.gitkeep').exists())
        self.assertTrue((self.root / 'pub/kdp/README.md').exists())
        self.assertTrue(all(path.read_bytes() == data for path, data in preserved.items()))
        pub.ready(self.book)

    def test_unexpected_cli_failure_reports_traceback_and_continues(self):
        errors = io.StringIO()
        with patch.object(logos, 'books', return_value=[dict(id='broken'), dict(id='healthy')]), \
                patch.object(logos, 'perform', side_effect=[RuntimeError('Unexpected fixture failure'), None]) as perform, \
                contextlib.redirect_stderr(errors):
            self.assertEqual(logos.main(['pdf', 'all']), 1)
        self.assertEqual(perform.call_count, 2)
        self.assertIn('Traceback', errors.getvalue())
        self.assertIn('1 succeeded; 1 failed: broken', errors.getvalue())

    def test_make_all_and_cleanup_aliases_route_to_the_cli(self):
        directory = Path(logos.__file__).resolve().parents[1]
        for args, command in ((['all'], 'bin/logos.py pdf all'),
                              (['gilgamesh-clean-all'], 'bin/logos.py route gilgamesh-clean-all'),
                              (['-C', 'babylon-gilgamesh', 'clean-all'], '../bin/logos.py clean-all babylon-gilgamesh')):
            result = subprocess.run(['make', '-n', *args], cwd=directory, capture_output=True, text=True, check=True)
            self.assertIn(command, result.stdout)


class CacheTests(unittest.TestCase):
    def test_framing_text_styles_fonts_and_images_invalidate_edition_identity(self):
        with tempfile.TemporaryDirectory() as td, patch.object(pub, 'HERE', Path(td)), patch.object(p, 'HERE', Path(td)):
            root = Path(td) / 'fixture'
            root.mkdir()
            book = dict(id='fixture')
            def identities():
                return pub.latex_base(book), p.edition_identity(book)
            previous = identities()
            preface = root / 'preface.tex'
            afterword = root / 'afterword.tex'
            style = root / 'preface/style.tex'
            font = root / 'preface/fonts/wordmark.ttf'
            image = root / 'preface/images/map.png'
            image.parent.mkdir(parents=True)
            font.parent.mkdir(parents=True)
            for path, content in ((preface, 'First preface'), (preface, 'Revised preface'),
                                  (afterword, 'First afterword'), (afterword, 'Revised afterword'),
                                  (style, 'First style'), (style, 'Revised style'),
                                  (font, 'First font'), (font, 'Revised font'),
                                  (image, 'First image'), (image, 'Revised image')):
                path.write_text(content)
                current = identities()
                self.assertTrue(all(a != b for a, b in zip(previous, current)))
                previous = current
            for path in (preface, afterword, style, font, image):
                path.unlink()
                current = identities()
                self.assertTrue(all(a != b for a, b in zip(previous, current)))
                previous = current

    def test_render_cache_detects_nested_inputs_corrupt_pdfs_and_corrupt_metadata(self):
        from pypdf import PdfWriter
        with tempfile.TemporaryDirectory() as td, patch.object(pub, 'HERE', Path(td)):
            root = Path(td) / 'fixture'
            root.mkdir()
            work = root / 'build/render'
            nested = root / 'nested.tex'
            nested.write_text('First')
            (root / 'master.tex').write_text('Fixture')
            book = dict(id='fixture')
            calls = []
            messages = []
            def engine(args, **kwargs):
                if args[0] == 'lualatex':
                    calls.append(args)
                    self.assertFalse((work / 'output.aux').exists())
                    writer = PdfWriter();writer.add_blank_page(width=504, height=720)
                    with (work / 'output.pdf').open('wb') as output:
                        writer.write(output)
                    (work / 'output.log').write_text(messages.pop(0) if messages else 'Output written on output.pdf')
                    (work / 'output.fls').write_text('INPUT ' + str(nested) + '\n')
                    kwargs['stdout'].write('Fixture rendered\n')
                return subprocess.CompletedProcess(args, 0)
            with patch.object(pub.subprocess, 'run', side_effect=engine):
                prefix = r'\def\LogosIncludeCover{0}'
                pub.latex(book, 'master.tex', work, prefix)
                pub.latex(book, 'master.tex', work, prefix)
                self.assertEqual(len(calls), 1)
                nested.write_text('Nested dependency changed')
                (work / 'output.aux').write_text('Stale auxiliary data')
                pub.latex(book, 'master.tex', work, prefix)
                self.assertEqual(len(calls), 2)
                (work / 'output.pdf').write_bytes(b'Corrupted PDF')
                pub.latex(book, 'master.tex', work, prefix)
                self.assertEqual(len(calls), 3)
                storage.stored_path(work / 'inputs.json').write_bytes(b'Corrupted gzip')
                pub.latex(book, 'master.tex', work, prefix)
                self.assertEqual(len(calls), 4)
                (root / 'master.tex').write_text('New bookmark')
                messages.extend(['Rerun to get outlines right', 'Output written on output.pdf'])
                pub.latex(book, 'master.tex', work, prefix)
                self.assertEqual(len(calls), 6)
                (root / 'master.tex').write_text('Unstable references')
                messages.extend(['Rerun to get outlines right'] * 4)
                with self.assertRaisesRegex(ValueError, 'did not stabilize'):
                    pub.latex(book, 'master.tex', work, prefix)
                self.assertEqual(len(calls), 10)
                self.assertFalse(storage.data_exists(work / 'identity.txt'))

    @unittest.skipUnless(__import__('shutil').which('pdfinfo'), 'pdfinfo unavailable')
    def test_physical_page_padding_keeps_metadata_and_bookmarks(self):
        from pypdf import PdfReader, PdfWriter
        with tempfile.TemporaryDirectory() as td, patch.object(pub, 'HERE', Path(td)):
            work = Path(td) / 'fixture/build/interiors/7x10/color/volume-01'
            work.mkdir(parents=True)
            source = work / 'output.pdf'
            writer = PdfWriter()
            writer.add_blank_page(width=504, height=720)
            writer.add_metadata({'/Title': 'Fixture title'})
            writer.add_outline_item('Chapter 1', 0)
            with source.open('wb') as stream:
                writer.write(stream)
            volume = dict(number=1, content='content.tex', title='')
            with patch.object(pub, 'latex', return_value=source):
                for minimum, expected in ((0, 2), (5, 6)):
                    result = pub.interior(dict(id='fixture'), volume, minimum=minimum)
                    pdf = PdfReader(result)
                    self.assertEqual(len(pdf.pages), expected)
                    self.assertEqual(pdf.metadata.title, 'Fixture title')
                    self.assertEqual(len(pdf.outline), 1)


if __name__ == '__main__':
    unittest.main()
