"""Each collection resolves its books and publication dependencies locally."""
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pipeline
from storage import read_json


class CollectionTests(unittest.TestCase):
    def test_catalog_matches_local_directories_and_corpora(self):
        for book in pipeline.CATALOG:
            with self.subTest(book=book['id']):
                directory = pipeline.HERE / book['id']
                self.assertTrue((directory / 'Makefile').is_file())
                self.assertEqual(read_json(directory / 'corpus.json')['book'], book['id'])
                pipeline.check_generated(book)

    def test_publication_dependencies_are_local(self):
        self.assertEqual(pipeline.ROOT, pipeline.HERE)
        for name in ('ld-logo.tex', 'bin/kdp_cover_geometry.py', 'bin/lulu_cover_geometry.py'):
            self.assertTrue((pipeline.HERE / name).is_file(), name)
        for name in ('interior.tex', 'front.tex', 'wrap.tex'):
            source = (pipeline.HERE / 'bin/shared' / name).read_text()
            self.assertIn(r'\input{../ld-logo.tex}', source)

    def test_collection_and_book_format_targets_resolve(self):
        for book in pipeline.CATALOG:
            with self.subTest(book=book['id']):
                targets = [book['slug'] + suffix for suffix in
                           ('', '-ebook', '-kdp', '-lulu', '-kdp-hardcover', '-lulu-hardcover')]
                subprocess.run(['make', '-n', *targets], cwd=pipeline.HERE,
                               check=True, capture_output=True)
                subprocess.run(['make', '-n', 'pdf', 'ebook', 'kdp', 'lulu',
                                'kdp-hardcover', 'lulu-hardcover'],
                               cwd=pipeline.HERE / book['id'], check=True, capture_output=True)
