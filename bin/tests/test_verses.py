"""Editorial conservation and the editable, automatically numbered interface."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import editorial as e
import pipeline as p
import publishing as pub
import verses
import sandars
import dream_review


def row(unit, text, chapter='01'):
    return dict(division='01-work',chapter=chapter,unit=unit,ot='αρχή '+unit,
                nt=text,alignment='explicit-source-reference')


class EditableVerseTests(unittest.TestCase):
    def test_nested_comments_preserved_by_normalize_and_allowed_by_readiness(self):
        with tempfile.TemporaryDirectory() as td,patch.object(p,'HERE',Path(td)):
            book=dict(id='fixture',title='Fixture');directory=Path(td)/'fixture';directory.mkdir()
            data=dict(schema=1,book='fixture',complete=True,sources=[],records=[row('7','English prose.')])
            p.export(book,data)
            file=directory/'tex/01-work/01.tex';text=file.read_text()
            self.assertIn('\\Verse\n{',text)
            self.assertNotIn('\\Verse{7}',text)
            self.assertTrue(text.endswith('{\n\n}\n\n'))
            note='\n\\aB{An editor’s \\textbf{nested} comment. 50\\% done.}\n'
            file.write_text(text.replace('{\n\n}\n\n','{'+note+'}\n\n'))
            p.check_generated(book)
            p.export(book,data)
            self.assertEqual(verses.comments(directory),{('01-work','01','7'):note})
            self.assertIn(note,file.read_text())
            file.write_text(file.read_text().replace('English prose.','Changed original translation.'))
            with self.assertRaisesRegex(ValueError,'Generated text'):
                p.check_generated(book)
            before = file.read_text()
            with self.assertRaises(ValueError) as caught:
                p.export(book,data)
            message = str(caught.exception)
            self.assertIn('fixture/tex/01-work/01.tex', message)
            self.assertIn('third (commentary) argument', message)
            self.assertIn('git diff -- fixture/tex/01-work/01.tex', message)
            self.assertIn('corpus.json.gz', message)
            self.assertIn('python3 bin/logos.py normalize fixture', message)
            self.assertEqual(file.read_text(), before)

    def test_edited_verse_does_not_silently_accept_regrouping(self):
        with tempfile.TemporaryDirectory() as td,patch.object(p,'HERE',Path(td)):
            book=dict(id='fixture',title='Fixture');directory=Path(td)/'fixture';directory.mkdir()
            data=dict(schema=1,book='fixture',complete=True,sources=[],records=[row('7','English.')])
            p.export(book,data)
            file=directory/'tex/01-work/01.tex'
            file.write_text(file.read_text().replace('{\n\n}\n\n','{Human note.}\n\n'))
            changed=copy.deepcopy(data);changed['records'][0]['unit']='8'
            with self.assertRaisesRegex(ValueError,'orphan authored commentary'):
                p.export(book,changed)
            self.assertIn('Human note.',file.read_text())

    def test_parser_ignores_commented_braces_but_preserves_escaped_braces(self):
        text='\\Verse{source}{English}{A \\{brace\\}. % } ignored\n\\textbf{Nested}.}'
        self.assertEqual(len(verses.parse(text)),1)
        self.assertEqual(verses.body_hash(text),verses.body_hash('\\Verse{source}{English}{Different.}'))

    def test_epub_number_resets_and_english_precedes_original(self):
        book=dict(id='fixture',title='Fixture',language='grc',english={'translator':'Fixture'})
        data=dict(schema=1,book='fixture',complete=True,sources=[],records=[row('7','First.'),row('12','Second.'),row('1','New chapter.','02')])
        files=pub.epub_files(book,data,monochrome=True,
            commentary={('01-work','01','7'):'An editor’s \\textbf{comment}.'})
        chapter=files['EPUB/chapter-0001.xhtml']
        self.assertIn('1:1',chapter);self.assertIn('1:2',chapter)
        self.assertIn('2:1',files['EPUB/chapter-0002.xhtml'])
        self.assertLess(chapter.index('class="translation"'),chapter.index('class="original"'))
        self.assertIn('<strong>comment</strong>',chapter)
        self.assertIn('font-style:oblique',files['EPUB/style.css'])
        self.assertIn('color:#000;font-style:normal',files['EPUB/style.css'])
        for name,text in files.items():
            if name.endswith(('.xhtml','.xml','.opf')):ET.fromstring(text)

    def test_epubcheck_on_both_styles_with_separate_commentary_footnotes(self):
        if not __import__('shutil').which('epubcheck'):self.skipTest('epubcheck unavailable')
        book=dict(id='fixture',title='Fixture',language='grc',english={'translator':'Fixture'})
        data=dict(schema=1,book='fixture',complete=True,sources=[],records=[row('1','First Ⓡ.'),row('2','Second.')])
        notes={('01-work','01',unit):r'\aB{A comment\footnote{A source note.}}' for unit in ('1','2')}
        with tempfile.TemporaryDirectory() as td:
            for bw in (False,True):
                files=pub.epub_files(book,data,monochrome=bw,commentary=notes)
                text=files['EPUB/chapter-0001.xhtml']
                self.assertIn('id="v-1-fn1"',text);self.assertIn('id="v-2-fn1"',text)
                self.assertIn('class="circled"',text);self.assertNotIn('Ⓡ',text)
                target=Path(td)/('bw.epub' if bw else 'color.epub')
                pub.write_epub(files,target);pub.check_epub(target)


class EditorialTests(unittest.TestCase):
    def test_old_babylonian_range_labels_keep_primes_and_insertions(self):
        number=dict(type='LineNumberRange',start=dict(number=12,hasPrime=True),
                    end=dict(number=14,suffixModifier='a'))
        self.assertEqual(sandars.source_label(number),'12′–14a')

    def test_scan_prefix_stays_with_previous_chapter_and_repairs_avoid_names(self):
        text='The previous scene ends in the next chapter.\n\nChapter lix\nThe story tells of a new scene.'
        position=dream_review.chapter_boundary(text,59)
        self.assertEqual(text[position:].splitlines()[0],'Chapter lix')
        self.assertIn('previous scene',text[:position])
        self.assertEqual(dream_review.repair_spelling('thet Pao-thet Thet',{'thet':'that'}),'that Pao-thet Thet')

    def test_long_cuneiform_word_gets_invisible_breaks_without_losing_signs(self):
        signs='𒀭𒂗𒆤'*10
        formatted=p.cuneiform_tex(signs)
        self.assertIn(r'\allowbreak{}',formatted)
        self.assertEqual(formatted.replace(r'\allowbreak{}',''),signs)

    def test_merge_keeps_both_languages_references_and_chapter_boundaries(self):
        rows=[row(str(i),'A short fragment of this complete thought,') for i in range(1,6)]
        data=dict(schema=1,book='fixture',complete=True,records=rows+[row('1','A different chapter.','02')],sources=[])
        result=e.refine(dict(id='fixture',slug='fixture',language='grc'),data)
        self.assertLess(len(result['records']),len(data['records']))
        for field in ('ot','nt'):
            self.assertEqual(e.normalized_stream(data['records'],field),e.normalized_stream(result['records'],field))
        self.assertEqual(result['records'][-1]['chapter'],'02')
        self.assertEqual(result['records'][-1]['unit'],'1')
        refs=[ref['unit'] for r in result['records'][:-1] for ref in r['source_references']]
        self.assertEqual(refs,['1','2','3','4','5'])
        self.assertEqual(e.refine(dict(id='fixture'),result),result)

    def test_supplement_out_of_order_does_not_fail_conservation(self):
        rows=[row('1','First verse.'),row('3','Third verse.'),row('2','Second verse.')]
        data=dict(schema=1,book='fixture',complete=True,records=rows,sources=[])
        result=e.refine(dict(slug='fixture',language='grc'),data)
        self.assertEqual(' '.join(r['nt'] for r in result['records']),'First verse. Second verse. Third verse.')

    def test_sentence_parts_do_not_split_titles_or_lose_quoted_words(self):
        text='Mr. Chia spoke: “Go home.” Then Dr. Smith followed, quietly.'
        parts=e.sentence_parts(text)
        self.assertTrue(parts[0].startswith('Mr. Chia'))
        self.assertEqual(''.join(parts).replace(' ',''),text.replace(' ',''))

    def test_iching_explicit_labels_are_not_merged(self):
        rows=[dict(row(str(i),'Very short.'),label='Line '+str(i)) for i in (1,2)]
        self.assertEqual(len(e.merge_short(rows,dict(slug='i-ching'))),2)


if __name__=='__main__':unittest.main()
