"""Regression checks for source loss, volume coverage and monochrome conversion."""
import json
import hashlib
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pipeline as p
import editions as e
import alignment as a
import publishing as pub


class DraftEditionTests(unittest.TestCase):
    def test_archive_only_repair_reuses_exact_validated_tex_render(self):
        from pypdf import PdfWriter
        with tempfile.TemporaryDirectory() as td,patch.object(pub,'HERE',Path(td)):
            book=dict(id='fixture');root=Path(td)/'fixture';work=root/'build/work';work.mkdir(parents=True)
            for name in ('master.tex','book.tex','edition.tex','cover.tex','content.tex'):(root/name).write_text('% fixture '+name)
            p.write(root/'corpus.json',dict(archive='old'))
            p.write(root/'generated.json',{'content.tex':p.digest(root/'content.tex')})
            old=pub.latex_base(book,legacy=True);published=pub.latex_base(book)
            prefix=r'\def\LogosIncludeCover{0}'
            (work/'identity.txt').write_text(hashlib.sha256((prefix+'master.tex'+published).encode()).hexdigest())
            (work/'output.log').write_text('Synthetic prior validation. Output written on output.pdf')
            writer=PdfWriter();writer.add_blank_page(width=504,height=720)
            with (work/'output.pdf').open('wb') as stream:writer.write(stream)
            p.write(work/'output.sha256',p.digest(work/'output.pdf')+'\n')
            p.write(work/'inputs.json',{str(root/'content.tex'):p.digest(root/'content.tex')})
            previous=(work/'output.pdf').read_bytes()
            p.write(root/'corpus.json',dict(archive='corrected Devanagari'))
            p.write(root/'build/latex-migrations.json',[dict(published=published,legacy=old)])
            with patch.object(pub.subprocess,'run',side_effect=AssertionError('unnecessary compilation')):
                result=pub.latex(book,'master.tex',work,prefix)
            self.assertEqual(result.read_bytes(),previous)
            (root/'content.tex').write_text('% Actual published text changed')
            with patch.object(pub.subprocess,'run',side_effect=AssertionError('compilation is now required')):
                with self.assertRaisesRegex(AssertionError,'now required'):pub.latex(book,'master.tex',work,prefix)

    def test_additional_checkout_restores_pinned_commit_and_preserves_edits(self):
        with tempfile.TemporaryDirectory() as td,patch.object(p,'HERE',Path(td)):
            base=Path(td);remote=base/'remote';remote.mkdir()
            def git(*args):return subprocess.check_output(['git','-c','core.hooksPath=/dev/null',*args],text=True,stderr=subprocess.DEVNULL).strip()
            git('init','--quiet',str(remote))
            (remote/'data').mkdir();(remote/'data/keep.txt').write_text('First version')
            (remote/'README.md').write_text('Excluded from sparse checkout')
            git('-C',str(remote),'add','.')
            git('-C',str(remote),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','commit','-qm','First')
            commit=git('-C',str(remote),'rev-parse','HEAD')
            (remote/'data/keep.txt').write_text('Newer upstream version')
            git('-C',str(remote),'add','.')
            git('-C',str(remote),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','commit','-qm','Second')
            book=dict(id='fixture',repo='fixture/requested');directory=base/'fixture';(directory/'src').mkdir(parents=True)
            p.write(directory/'sources/repositories.json',[dict(path='src/extra',url=str(remote),commit=commit,sparse_patterns='/data/keep.txt\n')])
            primary=dict(status='cloned',path='src/requested',url='https://github.com/fixture/requested.git',commit=commit)
            with patch.object(p,'clone',return_value=primary):
                p.fetch_repositories(book)
                checkout=directory/'src/extra'
                self.assertEqual(git('-C',str(checkout),'rev-parse','HEAD'),commit)
                self.assertEqual((checkout/'data/keep.txt').read_text(),'First version')
                self.assertFalse((checkout/'README.md').exists())
                (checkout/'data/keep.txt').write_text('Human edit')
                p.fetch_repositories(book)
                self.assertEqual((checkout/'data/keep.txt').read_text(),'Human edit')

    def test_interleaved_iching_comments_do_not_absorb_base_lines(self):
        text='屯：元亨。彖曰：剛柔。象曰：雲雷。初九：磐桓。象曰：志正。六二：屯如。象曰：乘剛。'
        layers=e.iching_layers(text)
        self.assertEqual(layers['base'],['屯：元亨。','初九：磐桓。','六二：屯如。'])
        self.assertEqual(len(layers['xiang']),3)
        self.assertNotIn('初九', ''.join(layers['xiang']))

    def test_wenyan_internal_quotations_are_not_extra_base_lines(self):
        layers=e.iching_layers('乾：元亨。初九：潛龍。文言曰：九四：「或躍」。')
        self.assertEqual(len(layers['base']),2)
        self.assertEqual(layers['wenyan'],['文言曰：九四：「或躍」。'])

    def test_monotonic_alignment_preserves_both_texts(self):
        import numpy as np
        original=['Opening.','Middle.','Last.']
        english=['Introduction.','Opening translation.','Middle translation.','Last translation.']
        # Give the untranslated introduction a distinct semantic direction.
        vectors=np.array([[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1],[1,0,0,0],[0,1,0,0],[0,0,1,0]],dtype=float)
        with patch.object(a,'embed',return_value=vectors):
            result=a.align(original,english)
        self.assertEqual(' '.join(r['ot'] for r in result),' '.join(original))
        self.assertEqual(' '.join(r['nt'] for r in result),' '.join(english))
        self.assertTrue(all(r['ot'] and r['nt'] for r in result))

    def test_volumes_balance_tail_and_cover_each_chapter_once(self):
        with tempfile.TemporaryDirectory() as td,patch.object(p,'HERE',Path(td)):
            directory=Path(td)/'fixture';directory.mkdir()
            rows=[dict(division='01-work',chapter=f'{i:02}',unit='1',ot='o'*(n//2),nt='e'*(n-n//2),alignment='fixture')
                  for i,n in enumerate([200,200,200,200,100,10],1)]
            p.export(dict(id='fixture',title='Fixture',volume_characters=450),dict(schema=1,book='fixture',complete=True,records=rows,sources=[]))
            volumes=p.read_json(directory/'volumes.json')
            self.assertEqual(len(volumes),3)
            self.assertEqual([c['chapter'] for v in volumes for c in v['chapters']],[f'{i:02}' for i in range(1,7)])
            self.assertGreaterEqual(min(sum(c['characters'] for c in v['chapters']) for v in volumes),200)

    def test_brahmi_keeps_devanagari_and_does_not_break_a_conjunct(self):
        data={'records':[dict(ot='धर्मक्षेत्रे कुरुक्षेत्रेऽ',nt='Fixture')]}
        e.brahmi(data)
        row=data['records'][0]
        self.assertEqual(row['ot_devanagari'],'धर्मक्षेत्रे कुरुक्षेत्रेऽ')
        e.brahmi(data)
        self.assertEqual(row['ot_devanagari'],'धर्मक्षेत्रे कुरुक्षेत्रेऽ')
        self.assertIn('\U00011025',row['ot'])
        output=p.brahmi_tex(('\U00011013\U00011046\U0001102c\U00011038')*18)
        self.assertNotIn('\U00011046\\allowbreak',output)
        self.assertIn('DevanagariFallback',p.brahmi_tex(row['ot']))

    def test_cuneiform_private_placeholder_is_explicit_unread_sign(self):
        with tempfile.TemporaryDirectory() as td,patch.object(e,'HERE',Path(td)):
            base=Path(td)/'fixture/sources';base.mkdir(parents=True)
            p.write(base/'ebl-edition.json',{'attribution':[],'tablets':[{'number':i,'lines':[{'label':'1','ot':'ak-ka','nt':'Fixture','witness':{}}]} for i in range(1,8)]})
            p.write(base/'cuneiform.json',{'1.1':{'text':'𒀭\U00100000'}})
            data=e.ebl(dict(id='fixture',slug='enuma-elish'))
            self.assertEqual(data['records'][0]['cuneiform'],'𒀭x')
            self.assertEqual(data['records'][0]['unencoded_signs'],1)
            p.validate(data,require_ready=True)

    def test_latin_deleted_lines_and_editorial_insertions_are_retained(self):
        with tempfile.TemporaryDirectory() as td,patch.object(e,'HERE',Path(td)):
            root=Path(td)/'fixture';base=root/'src/canonical-latinLit/data/phi0690/phi003';base.mkdir(parents=True)
            (root/'sources').mkdir()
            header='<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body>'
            latin=header+''.join(f'<div subtype="book" n="{i}"><l n="1">Latin {i}</l><l n="1b"><del>Retained insertion</del></l><l n="2">End</l></div>' for i in range(1,13))+'</body></text></TEI>'
            english=header+''.join(f'<div subtype="book" n="{i}"><div subtype="card" n="1"><l>Pivot {i}.</l></div></div>' for i in range(1,13))+'</body></text></TEI>'
            (base/'phi0690.phi003.perseus-lat2.xml').write_text(latin)
            (base/'phi0690.phi003.perseus-eng2.xml').write_text(english)
            romans=['I','II','III','IV','V','VI','VII','VIII','IX','X','XI','XII']
            text=''
            for i,roman in enumerate(romans,1):
                opening='But anxious cares already seiz’d the queen:' if i==4 else 'Dryden opening.'
                text+=f'\n BOOK {roman}\n\n THE ARGUMENT.\n\nIntroduction.\n\n{opening}\nEnding.\n'
            (root/'sources/aeneid-dryden.txt').write_text(text)
            def joined(ot,nt,**kw):return [dict(ot=' '.join(ot),nt=' '.join(nt),score=.5,source_segments=[1,len(ot)],translation_segments=[1,len(nt)])]
            with patch.object(a,'align',side_effect=joined):
                data=e.aeneid(dict(id='fixture',slug='aeneid'))
            self.assertEqual(len(data['records']),12)
            for row in data['records']:
                self.assertIn('[Retained insertion]',row['ot'])
                self.assertEqual(row['source_lines'],['1','1b','2'])
            p.validate(data,require_ready=True)

    def test_monochrome_retains_geometry_and_bookmarks(self):
        from pypdf import PdfReader,PdfWriter
        from pypdf.generic import DecodedStreamObject,NameObject
        with tempfile.TemporaryDirectory() as td:
            source,target=Path(td)/'color.pdf',Path(td)/'black.pdf'
            writer=PdfWriter();page=writer.add_blank_page(width=504,height=720)
            stream=DecodedStreamObject();stream.set_data(
                b'1 0 0 rg 10 10 20 20 re f\n1 1 1 rg 50 50 10 10 re f\n'
                b'0.32 g 10 80 20 20 re f\n0.6 0.6 0.6 rg 40 80 20 20 re f\n'
                b'0 0 0 0.24 k 70 80 20 20 re f')
            page[NameObject('/Contents')]=writer._add_object(stream)
            writer.add_outline_item('Chapter 1',0)
            with source.open('wb') as f:writer.write(f)
            pub.monochrome_pdf(source,target)
            result=PdfReader(target)
            self.assertEqual(len(result.outline),1)
            ops=result.pages[0].get_contents().operations
            self.assertEqual([list(v) for v,op in ops if op==b'g'],[[0],[1],[.32],[.6],[.76]])

    def test_binding_selects_print_ink_even_for_legacy_aliases(self):
        profile=pub.print_profile('kdp-hardcover-bw')
        self.assertFalse(profile['monochrome'])
        self.assertEqual(profile['trim'],'7x10')
        for provider in ('kdp','lulu'):
            self.assertTrue(pub.print_profile(provider)['monochrome'])
            self.assertTrue(pub.print_profile(provider+'-paperback')['monochrome'])
            self.assertFalse(pub.print_profile(provider+'-hardcover')['monochrome'])
            self.assertFalse(pub.print_profile(provider+'-hardcover-bw')['monochrome'])


if __name__=='__main__':unittest.main()
