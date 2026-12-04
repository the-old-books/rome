"""Published Sunzi paragraphs stay paired through imports and publication."""
from collections import Counter
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import editions
import editorial
import pipeline
import publishing
from storage import read_text


class SunziTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book=pipeline.books('art-of-war')[0]
        cls.corpus=editions.art(cls.book)

    def test_published_boundaries_survive_editorial_import(self):
        with patch.object(editorial,'Embeddings',side_effect=AssertionError('Published pairs need no model')):
            self.assertIs(editorial.refine(self.book,self.corpus),self.corpus)
        self.assertEqual(len(self.corpus['records']),376)
        self.assertEqual(Counter(r['chapter'] for r in self.corpus['records']),
            dict(zip((f'{n:02}' for n in range(1,14)),(25,19,15,20,23,34,37,14,45,31,68,18,27))))

    def test_opening_definitions_translate_their_own_chinese(self):
        rows=self.corpus['records']
        self.assertEqual(rows[5]['ot'],'天者陰陽寒暑時制也')
        self.assertEqual(rows[5]['nt'],'Heaven signifies night and day, cold and heat, times and seasons.')
        self.assertEqual(rows[6]['ot'],'地者遠近險易廣狹死生也')
        self.assertTrue(rows[6]['nt'].startswith('Earth comprises distances'))
        self.assertEqual(rows[7]['ot'],'將者智信仁勇嚴也')
        self.assertTrue(rows[7]['nt'].startswith('The Commander stands for'))

    def test_lists_and_their_introductions_stay_with_their_source(self):
        rows=self.corpus['records']
        rulers=next(r for r in rows if r['chapter']=='03' and r['ot'].startswith('故君之所以'))
        self.assertIn('three ways',rulers['nt'])
        self.assertIn('hobbling the army',rulers['nt'])
        self.assertIn('ignorance of the military principle',rulers['nt'])
        self.assertTrue(rulers['ot'].endswith('則軍士疑矣'))
        fire=next(r for r in rows if r['chapter']=='12' and r['ot'].startswith('火發於內'))
        self.assertIn('When fire breaks out',fire['nt'])
        self.assertIn('Do not attack from the leeward.',fire['nt'])
        self.assertTrue(fire['ot'].endswith('無攻下風'))

    def test_translation_contains_no_note_links_or_commentator_anecdotes(self):
        text=' '.join(r['nt'] for r in self.corpus['records'])
        self.assertNotRegex(text,r'[\[\]_’‘“”]|Wellington|Calthrop|endnotes\.xhtml|noteref')
        self.assertIn("one's deliberations",text)
        self.assertEqual(self.corpus['records'][-1]['ot'],'故惟明君賢將能以上智爲間者必成大功此兵之要三軍之所恃而動也')

    def test_missing_source_paragraph_is_rejected(self):
        def missing(path):
            text=read_text(path)
            return re.sub(r'^\s+\d+\. 天者[^\n]+\n','',text,flags=re.M) if str(path).endswith('wikisource/01.txt') else text
        with patch.object(editions,'read_text',side_effect=missing):
            with self.assertRaisesRegex(ValueError,'expected 26 Chinese paragraphs; found 25'):
                editions.art(self.book)

    def test_publication_uses_the_enlarged_bundled_font(self):
        from fontTools.ttLib import TTFont
        root=pipeline.HERE/self.book['id']
        with TTFont(root/self.book['font_path']) as font:
            required={ord(c) for r in self.corpus['records'] for c in r['ot']}
            required.add(ord('—'))  # LuaTeX uses the CJK font for translation em dashes.
            self.assertFalse(required-set(font.getBestCmap()))
            self.assertEqual(font['name'].getDebugName(1),self.book['font'])
        settings=read_text(root/'book.tex')
        self.assertIn(r'\def\OriginalFontFile{'+Path(self.book['font_path']).name+'}',settings)
        self.assertIn(r'\def\OriginalTextSize{22pt}',settings)
        for monochrome in (False,True):
            files=publishing.epub_files(self.book,self.corpus,monochrome=monochrome)
            self.assertIn('font-size:2em',files['EPUB/style.css'])
            self.assertIn(b'ARPHIC PUBLIC LICENSE',files['EPUB/font-license.txt'])
            original=[];english=[]
            for name,content in sorted(files.items()):
                if re.fullmatch(r'EPUB/chapter-\d+\.xhtml',name):
                    document=ET.fromstring(content)
                    original.extend(''.join(p.itertext()) for p in document.iter('{http://www.w3.org/1999/xhtml}p') if p.get('class')=='original')
                    english.extend(''.join(p.itertext()) for p in document.iter('{http://www.w3.org/1999/xhtml}p') if p.get('class')=='translation')
            self.assertEqual(len(original),376)
            self.assertEqual(original,[r['ot'] for r in self.corpus['records']])
            self.assertEqual(english,[r['nt'] for r in self.corpus['records']])
