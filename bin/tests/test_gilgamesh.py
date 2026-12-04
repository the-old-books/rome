"""Preservation is attached to signs, not guessed from an English passage."""
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gilgamesh as g
import pipeline
from storage import digest, read_json


class SignTests(unittest.TestCase):
    def test_loss_damage_and_uncertainty_are_separate(self):
        cases = [({}, 'preserved', 'intact'),
                 ({'flags':['#']}, 'damaged', 'damaged'),
                 ({'flags':['?']}, 'preserved', 'damaged'),
                 ({'enclosureType':['BROKEN_AWAY']}, 'missing', 'restored'),
                 ({'enclosureType':['ACCIDENTAL_OMISSION']}, 'preserved', 'restored'),
                 ({'type':'UnclearSign'}, 'preserved', 'unknown')]
        for token, physical, shade in cases:
            with self.subTest(token=token):
                actual = g.condition(token)
                self.assertEqual((actual['condition'],actual['state']), (physical,shade))

    def test_encoding_failure_is_not_evidence_of_physical_loss(self):
        sign = g.token_signs(dict(type='Reading', value='unencoded', cleanValue='unencoded'), {})[0]
        self.assertEqual(sign['condition'], 'preserved')
        self.assertEqual(sign['state'], 'unknown')
        self.assertTrue(sign['encoding_missing'])
        unclear = g.token_signs(dict(type='UnclearSign', value='x', cleanValue='x'), {})[0]
        self.assertFalse(unclear['encoding_missing'])

    def test_supplemental_brackets_can_cross_words_and_split_a_reading(self):
        values = {'i':'𒄿', 'mu':'𒈬', 'ru':'𒊒'}
        words = g.simple_words('[i m]u-⌈ru⌉', values)
        signs = [s for w in words for s in w['signs']]
        self.assertEqual([s['reading'] for s in signs], ['i','mu','ru'])
        self.assertEqual([s['state'] for s in signs], ['restored','restored','damaged'])
        words = g.simple_words('/i\\-mu', values, etcsl=True)
        self.assertEqual([s['state'] for s in words[0]['signs']], ['damaged','intact'])

    def test_logographic_word_and_determinative_remain_one_word(self):
        words = g.simple_words('ilī(DINGIR^{meš})', {'dingir':'𒀭','meš':'𒎌'})
        self.assertEqual(len(words),1)
        self.assertEqual(words[0]['normalized'],'ilī')
        self.assertEqual([s['glyph'] for s in words[0]['signs']], ['𒀭','𒎌'])

    def test_each_unicode_character_has_a_scoped_macro_and_long_words_can_break(self):
        signs = [dict(glyph='𒀭',state='intact') for _ in range(7)]
        signs += [dict(glyph='𒀀𒇉',state='restored'), dict(glyph='x',state='unknown')]
        tex = g.signs_tex(signs)
        self.assertEqual(tex.count(r'\sv{'),7)
        self.assertEqual(tex.count(r'\sr{'),2)
        self.assertIn(r'\allowbreak{}',tex)
        self.assertIn(r'\su{x}',tex)
        with self.assertRaisesRegex(ValueError,'Invalid cuneiform'):
            g.signs_tex([dict(glyph=r'\input{bad}',state='intact')])


class CapturedSignsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = pipeline.HERE/'babylon-gilgamesh'
        cls.data = read_json(cls.directory/'sources/signs.json')

    def test_every_capture_is_preserved_and_hash_verified(self):
        for source in self.data['sources']:
            self.assertEqual(digest(self.directory/source['path']),source['sha256'])
        self.assertEqual({int(k.split('|')[1]) for k in self.data['lines'] if k.startswith('SB|')},set(range(1,13)))

    def test_screenshot_witness_retains_its_word_alignment_and_sign_damage(self):
        item = self.data['display']['SB|1|3']
        word = next(w for w in item['words'] if w['normalized']=='īmuru')
        self.assertEqual(word['source']['museum'],'K.2756 C')
        self.assertEqual(word['source']['provenance'],'Nineveh')
        self.assertEqual([s['reading'] for s in word['signs']],['i','mu','ru'])
        self.assertEqual([s['state'] for s in word['signs']],['damaged']*3)
        # The composite also preserves the independently attested spelling,
        # rather than treating the damaged chosen witness as the entire record.
        composite = next(w for w in self.data['lines']['SB|1|3']['composite_words'] if w['normalized']=='īmuru')
        self.assertTrue(all(s['state']=='intact' for s in composite['signs']))

    def test_damage_can_change_inside_a_single_syllabic_word(self):
        v = self.data['lines']['SB|1|1']['variants'][0]
        witness = next(m for m in v['manuscripts'] if m['source']['manuscript_id']==1 and m['source']['labels']==['i'])
        word = next(w for w in witness['words'] if w['normalized']=='māti')
        self.assertEqual([s['state'] for s in word['signs']],['restored','damaged','intact'])

    def test_every_published_sign_has_a_traceable_state_and_matching_text(self):
        corpus = read_json(self.directory/'corpus.json')
        states = set()
        for row in corpus['records']:
            if row.get('cuneiform'):
                self.assertEqual(''.join(s['glyph'] for s in row['cuneiform_signs']),row['cuneiform'])
                for sign in row['cuneiform_signs']:
                    if sign['state']!='space':
                        self.assertTrue(sign['source'])
                        self.assertIn(sign['state'],g.PALETTE)
                        states.add(sign['state'])
        self.assertEqual(states,set(g.PALETTE))

    def test_verse_reference_keeps_every_line_parallelism_and_repetition(self):
        text = (self.directory/'VERSE-DIVISIONS.md').read_text()
        for key in self.data['lines']:
            self.assertIn('\n'+key+'\n',text)
        self.assertIn('Parallel second line.',text)
        self.assertIn('SB|1|2, SB|1|4 (2 occurrences)',text)
        first = self.data['lines']['SB|1|1']['variants'][0]['reconstruction']
        self.assertTrue(any(t['type']=='Caesura' for t in first))

    def test_master_defines_the_four_actual_shades(self):
        text = (self.directory/'master.tex').read_text()
        for macro, gray in g.PALETTE.values():
            match = re.search(r'\\newcommand\{\\'+macro+r'\}\[1\]\{\{\\color\[gray\]\{([^}]+)\}',text)
            self.assertIsNotNone(match)
            self.assertEqual(float(match[1]),gray)


if __name__ == '__main__':
    unittest.main()
