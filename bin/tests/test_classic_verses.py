"""Verse size, bilingual conservation and offline replay of the nine classics."""
import copy
from collections import defaultdict
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import classic_verses as v
import confucian
import pipeline as p


class ClassicVerseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books = [b for b in p.CATALOG if b.get('source_adapter') == 'confucian' or b['slug'] == 'i-ching']
        cls.sources = {b['id']: v.iching_source(b) if b['slug'] == 'i-ching' else confucian.acquire(b, verses=False)
                       for b in cls.books}

    def test_every_source_pair_is_partitioned_without_loss_or_crossing_a_chapter(self):
        for book in self.books:
            with self.subTest(book=book['id']), patch.object(v, 'Embeddings', side_effect=AssertionError('offline replay')):
                source = self.sources[book['id']]
                result = v.apply(book, source)
                groups = defaultdict(list)
                for row in result['records']:
                    groups[row['division'], row['chapter'], row['source_subspan']['source_unit']].append(row)
                self.assertEqual(set(groups), {tuple(v.identity(r)) for r in source['records']})
                for row in source['records']:
                    parts = groups[tuple(v.identity(row))]
                    for field in ('ot', 'nt'):
                        self.assertEqual(v.normalized_stream(parts, field), v.normalized_stream([row], field))
                    self.assertTrue(all(r['source_references'] == row['source_references'] for r in parts))
                chapters = defaultdict(list)
                for row in result['records']:
                    chapters[row['division'], row['chapter']].append(int(row['unit']))
                self.assertTrue(all(numbers == list(range(1, len(numbers)+1)) for numbers in chapters.values()))
                stats = result['editorial']['after']
                self.assertLessEqual(stats['p90_words'], 56)
                self.assertLessEqual(stats['mean_words'], 36)
                self.assertEqual(stats['over_100_words'], 0)
                self.assertEqual(result, p.read_json(p.HERE/book['id']/'corpus.json'))

    def test_long_dialogues_and_stanzas_have_multiple_verses(self):
        for slug, label, minimum in [('mencius', '1A.7', 50), ('great-learning', '10', 25),
                                     ('doctrine-of-the-mean', '20', 30),
                                     ('classic-of-poetry', 'Mao 290, stanza 1', 5)]:
            book = p.books(slug)[0]
            rows = v.apply(book, self.sources[book['id']])['records']
            parts = [r for r in rows if r['source_references'][0]['label'] == label]
            with self.subTest(book=slug):
                self.assertGreaterEqual(len(parts), minimum)

    def test_iching_keeps_received_anchors_and_both_halves_of_the_sequence(self):
        source = self.sources['china-i-ching']
        rows = source['records']
        for number in range(1, 65):
            core = [r for r in rows if r['division'] == '01-hexagrams' and r['chapter'] == f'{number:02}']
            labels = [r['source_references'][0]['label'] for r in core]
            self.assertEqual(labels[:7], ['Judgment'] + [f'Line {n}' for n in range(1, 7)])
        sequence = [r for r in rows if r['division'] == '02-appendices' and r['chapter'] == '04']
        self.assertEqual(len(sequence), 2)
        self.assertIn('then afterwards all things were produced', sequence[0]['nt'])
        self.assertIn('afterwards there came male and female', sequence[1]['nt'])
        trigrams = [r for r in rows if r['division'] == '02-appendices' and r['chapter'] == '03' and int(r['unit']) >= 11]
        self.assertEqual(len(trigrams), 8)
        self.assertIn('坤為地', trigrams[1]['ot'])
        self.assertIn('Khwăn suggests the idea of the earth', trigrams[1]['nt'])
        self.assertNotIn('K ăn suggests', trigrams[1]['nt'])
        sixth = next(r for r in rows if r['division'] == '02-appendices' and r['chapter'] == '01' and r['unit'] == '6')
        self.assertIn('廣大配天地，變通配四時', sixth['ot'])
        self.assertIn('corresponds to the four seasons', sixth['nt'])
        self.assertFalse(any('One rhyme runs through' in r['nt'] for r in rows))
        self.assertTrue(any('One rhyme runs through' in r['text'] for r in source['source_apparatus']))

    def test_great_learning_order_and_omission_are_explicit_capture_corrections(self):
        source = self.sources['china-great-learning']
        third = next(r for r in source['records'] if r['chapter'] == '03')
        self.assertIn('royal domain', third['nt'][:150])
        self.assertIn('capture_english_order', third)
        tenth = next(r for r in source['records'] if r['chapter'] == '10')
        self.assertIn('let him not therewith follow those who are before him', tenth['nt'])
        self.assertIn('what he hates to receive on the right', tenth['nt'])
        self.assertEqual(len(source['capture_corrections']), 1)

    def test_reviewed_boundaries_match_the_whole_bilingual_thought(self):
        examples = [
            ('great-learning', 'first ordered well their own states.', '先治其國。'),
            ('doctrine-of-the-mean', 'the state of Equilibrium.', '謂之中；'),
            ('analects', 'He hates the man who, being in a low station, slanders his superiors.', '惡居下流而訕上者，'),
        ]
        for slug, english, chinese in examples:
            book = p.books(slug)[0]
            rows = v.apply(book, self.sources[book['id']])['records']
            row = next(r for r in rows if english in r['nt'])
            with self.subTest(book=slug):
                self.assertIn(chinese, row['ot'])

    def test_source_omissions_remain_explicit_without_losing_the_chinese(self):
        book = p.books('book-of-rites')[0]
        result = v.apply(book, self.sources[book['id']])
        notes = [n for n in result['source_apparatus'] if n.get('kind') == 'translation-omission']
        for chapter, unit, phrase in [('01', '3', '憎而知其善'), ('22', '50', '禫而從御')]:
            with self.subTest(chapter=chapter):
                self.assertTrue(any(n['chapter'] == chapter and n['source_unit'] == unit for n in notes))
                parts = [r for r in result['records'] if r['chapter'] == chapter and r['source_subspan']['source_unit'] == unit]
                self.assertIn(phrase, ''.join(r['ot'] for r in parts))
                self.assertTrue(all(r.get('review_notes') for r in parts))

    def test_changed_source_missing_tail_repeated_or_empty_spans_fail_closed(self):
        book = p.books('great-learning')[0]
        source = self.sources[book['id']]
        original = p.read_json(p.HERE/book['id']/v.CONCORDANCE)
        for failure in ('source', 'tail', 'repeat', 'empty', 'coverage'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as td, patch.object(v, 'HERE', Path(td)):
                plan, changed = copy.deepcopy(original), copy.deepcopy(source)
                if failure == 'source':
                    changed['records'][0]['nt'] += ' Changed.'
                elif failure == 'tail':
                    plan['passages'][0]['ends'].pop()
                elif failure == 'repeat':
                    plan['passages'][0]['ends'].insert(1, plan['passages'][0]['ends'][0])
                elif failure == 'empty':
                    plan['passages'][0]['ends'][0][0] = 0
                else:
                    plan['passages'].pop()
                p.write(Path(td)/book['id']/v.CONCORDANCE, plan)
                with self.assertRaises(ValueError):
                    v.apply(book, changed)

    def test_abbreviations_quotes_and_complete_sentences_survive_boundary_selection(self):
        text = ('Mr. Smith said, "Keep the family in order and govern the state with care and justice." '
                'The Master replied, "Those who govern others must first learn to govern their own conduct."')
        boundaries = v.ends(text)
        parts = v.partition(text, [0] + boundaries[:-1])
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[0].startswith('Mr. Smith'))
        self.assertTrue(all(t.endswith('."') for t in parts))
        self.assertEqual(v.normalized_stream([dict(nt=t) for t in parts], 'nt'), v.normalized_stream([dict(nt=text)], 'nt'))


if __name__ == '__main__':
    unittest.main()
