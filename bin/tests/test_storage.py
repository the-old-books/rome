"""Exercise gzip migration and publication inputs without building any book."""
import gzip
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pipeline as p
import publishing as pub
import storage as s
from test_pipeline import corpus, fixture


class StorageTests(unittest.TestCase):
    def test_atomic_deterministic_write_and_logical_content_hash(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'source.json'
            data = '{"text":"धर्म"}\r\n'.encode()
            path.write_bytes(data)
            checksum = s.digest(path)
            s.compress_file(path)
            compressed = Path(str(path) + '.gz')
            self.assertFalse(path.exists())
            self.assertEqual(s.digest(compressed), checksum)
            self.assertEqual(s.read_bytes(path), data)
            self.assertEqual(s.read_json(path), {'text': 'धर्म'})
            s.write(path, {'text': '漢字'})
            previous = compressed.read_bytes()
            s.write(compressed, {'text': '漢字'})
            self.assertEqual(previous, compressed.read_bytes())
            with patch.object(s.os, 'replace', side_effect=OSError('fixture failure')):
                with self.assertRaises(OSError):
                    s.write(path, {'text': 'replacement'})
            self.assertEqual(compressed.read_bytes(), previous)
            self.assertEqual(list(Path(td).glob('.*')), [])

    def test_csv_json_and_html_adapters_accept_explicit_gzip_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            row = dict(chapter=1, verse='1', sanskrit='धर्म', translation='English')
            json_path = s.write(root / 'gita.json', [row])
            csv_path = s.write(root / 'gita.csv', 'chapter,verse,sanskrit,translation\n1,1,धर्म,English\n')
            self.assertEqual(p.gita(json_path), p.gita(csv_path))
            html_path = s.write(root / 'source.html', '<h2>Tablet 1</h2><ol><li>English<br/>ak-ka</li></ol>')
            self.assertEqual(p.enuma(html_path)[0][0]['ot'], 'ak-ka')
            self.assertEqual(s.data_glob(root, '*.json'), [root / 'gita.json'])
            # Mixed storage must not silently select an obsolete copy.
            (root / 'gita.json').write_text('[]')
            with self.assertRaisesRegex(ValueError, 'Ambiguous'):
                s.read_json(root / 'gita.json')

    def test_legacy_normalization_and_render_cache_survive_gzip_migration(self):
        with tempfile.TemporaryDirectory() as td, patch.object(p, 'HERE', Path(td)), patch.object(pub, 'HERE', Path(td)):
            book = dict(id='fixture', title='Fixture')
            directory = Path(td) / 'fixture'
            directory.mkdir()
            source = directory / 'sources/original.txt'
            s.write(source, 'Captured source')
            data = corpus(fixture())
            data['sources'] = [dict(path='sources/original.txt', sha256=s.digest(source))]
            p.export(book, data)
            expected = p.read_json(directory / 'generated.json')
            # Recreate the pre-migration layout, including old logical manifest names.
            for path in directory.rglob('*.gz'):
                raw = gzip.decompress(path.read_bytes())
                path.with_suffix('').write_bytes(raw)
                path.unlink()
            for name in ('master.tex', 'book.tex', 'edition.tex', 'cover.tex'):
                (directory / name).write_text('% Fixture')
            identity = p.edition_identity(book)
            render_base = pub.latex_base(book, legacy=True)
            for path in list(directory.rglob('*')):
                s.compress_file(path)
            p.check_generated(book)
            self.assertEqual(p.edition_identity(book), identity)
            self.assertEqual(pub.latex_base(book, legacy=True), render_base)
            p.export(book, data)
            self.assertEqual(p.read_json(directory / 'generated.json'), expected)
            self.assertTrue((directory / 'alignment-review.csv.gz').is_file())
            p.check_generated(book)
            s.write(source, 'Changed source')
            with self.assertRaisesRegex(ValueError, 'Captured source changed'):
                p.check_generated(book)

    def test_failed_external_render_compresses_diagnostics(self):
        with tempfile.TemporaryDirectory() as td, patch.object(pub, 'HERE', Path(td)):
            root = Path(td) / 'fixture'
            root.mkdir()
            work = root / 'build/test'
            def fail(args, **kwargs):
                kwargs['stdout'].write('Fixture engine failure\n')
                (work / 'output.log').write_text('Fixture log')
                (work / 'output.fls').write_text('Fixture recorder')
                return subprocess.CompletedProcess(args, 1)
            with patch.object(pub.subprocess, 'run', side_effect=fail):
                with self.assertRaisesRegex(ValueError, 'Fixture engine failure'):
                    pub.latex(dict(id='fixture'), 'master.tex', work)
            for name in ('engine.txt', 'output.log', 'output.fls'):
                self.assertFalse((work / name).exists())
                self.assertTrue((work / (name + '.gz')).is_file())

    @unittest.skipUnless(shutil.which('pigz'), 'pigz unavailable')
    def test_pigz_migration_is_lossless_idempotent_and_preserves_checkouts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ('corpus.json', 'sources/table.csv', 'sources/capture.md', 'build/output.log', 'src/upstream/data.json'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(('Original bytes: ' + name + '\n').encode())
            paths = list(s.migration_files(root))
            expected = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
            result = s.migrate(root)
            self.assertEqual(result['files'], 4)
            for path, checksum in expected.items():
                self.assertFalse(path.exists())
                self.assertEqual(s.digest(path), checksum)
            self.assertTrue((root / 'src/upstream/data.json').exists())
            self.assertEqual(s.migrate(root)['files'], 0)
            # Resume after a crash that left both forms, but reject conflicting data.
            path = root / 'corpus.json'
            path.write_bytes(s.read_bytes(path))
            self.assertEqual(s.migrate(root)['files'], 1)
            path.write_text('Conflicting human edit')
            with self.assertRaisesRegex(ValueError, 'original preserved'):
                s.migrate(root)
            self.assertEqual(path.read_text(), 'Conflicting human edit')


if __name__ == '__main__':
    unittest.main()
