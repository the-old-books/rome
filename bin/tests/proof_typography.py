#!/usr/bin/env python3
"""Compile a synthetic layout fixture only; never imports or builds an edition."""
from pathlib import Path
import os
import re
import subprocess
import sys

LOGOS=Path(__file__).resolve().parents[2]


def proof(destination):
    sys.path.insert(0,str(LOGOS/'bin'))
    from pipeline import cuneiform_tex
    destination=Path(destination).resolve()
    fixture=destination/'logos/fixture';fixture.mkdir(parents=True,exist_ok=True)
    for path,target in [(destination/'logos/bin/shared',LOGOS/'bin/shared'),
                        (destination/'logos/bin/fonts',LOGOS/'bin/fonts'),
                        (destination/'ld-logo.tex',LOGOS.parent/'ld-logo.tex')]:
        path.parent.mkdir(parents=True,exist_ok=True)
        if not path.exists():path.symlink_to(target,target_is_directory=target.is_dir())
    (fixture/'book.tex').write_text(r'''
\def\BookTitle{Typography study}
\def\OriginalFontName{FreeSerif}\def\OriginalLanguage{grc}
\def\OriginalCJK{1}\def\OriginalDevanagari{0}\def\OriginalBrahmi{0}
\def\ChapterLabel{Chapter}\def\CoverTrimWidth{7}\def\CoverTrimHeight{10}
''')
    (fixture/'edition.tex').write_text('Synthetic typography fixture.\n')
    verse='\\Verse\n{\\hP{αρχή, λόγος καὶ φωνή. 中國文字。}\\hP{\\brahmi{𑀥𑀭𑁆𑀫}}\\hP{\\cuneiform{𒀭𒂗𒆤}}}\n{\\eP{A river winds through the valley. The words are set in black ink.}}\n{\n\n}\n'
    verse=verse.replace('𒀭𒂗𒆤',cuneiform_tex('𒀭𒂗𒆤'*9))
    content='\\Chapter{1}\n'+verse+verse.replace('{\n\n}',r'{A plain commentary paragraph. \aB{A nested red voice.}}')
    content+='\\typeout{PROOF-COUNTER-A:\\theVerseNumber}\n\\Chapter{2}\n'+verse
    content+='\\typeout{PROOF-COUNTER-B:\\theVerseNumber}\n'
    english='The river winds through the valley, and the words remain in their proper order. '*90
    original='λόγος καὶ φωνή, αρχή καὶ τέλος. '*160
    content+='\\Verse{\\hP{'+original+'}}{\\eP{'+english+'}}{\n\n}\n'
    (fixture/'content.tex').write_text(content)
    outputs=[]
    for monochrome in (0,1):
        work=destination/('bw' if monochrome else 'color');work.mkdir(exist_ok=True)
        source=(rf'\def\LogosMonochrome{{{monochrome}}}\def\LogosIncludeCover{{0}}'
                r'\input{book.tex}\input{../bin/shared/interior.tex}')
        result=subprocess.run(['lualatex','-interaction=nonstopmode','-halt-on-error',
            '-file-line-error','-output-directory='+str(work),'-jobname=proof',source],
            cwd=fixture,capture_output=True,text=True,
            env={**os.environ,'TEXMFVAR':str(LOGOS/'.cache/texmf-var')})
        log=(work/'proof.log').read_text(errors='replace')
        if result.returncode or 'Missing character:' in log or re.search(r'Overfull \\[hv]box',log):
            raise AssertionError(str(work)+'\n'+'\n'.join(result.stdout.splitlines()[-25:])+'\n'+
                                 '\n'.join(line for line in log.splitlines() if 'Overfull' in line))
        assert 'PROOF-COUNTER-A:2' in log and 'PROOF-COUNTER-B:1' in log
        from pypdf import PdfReader
        assert len(PdfReader(work/'proof.pdf').pages) % 2 == 0
        text=subprocess.check_output(['pdftotext',str(work/'proof.pdf'),'-'],text=True)
        assert re.sub(r'\s+',' ',text).count('The river winds through the valley')==90
        assert text.count('τέλος.')==160
        assert 'A plain commentary paragraph' in text and 'A nested red voice' in text
        outputs.append(str(work/'proof.pdf'))
    # A fictitious title exercises the same front/wrap artwork, independently
    # of every actual edition and its page count.
    with (fixture/'book.tex').open('a') as stream:
        stream.write('\\def\\BookTitle{The River and the Distant Mountain}\n')
    sys.path.insert(0,str(LOGOS/'bin'))
    from publishing import cover_geometry, print_profile, monochrome_pdf
    from kdp_cover_geometry import tex_dimensions
    for binding in ('paperback','hardcover'):
        profile=print_profile('kdp-'+binding);g=cover_geometry(profile,200,7,10)
        safe=max(g['spine']-.125,.01)
        dimensions=tex_dimensions(g,7,10)
        dimensions+=f'\\def\\CoverPanelWidthNumber{{{g["panel_width"]}}}\n'
        dimensions+=f'\\def\\CoverBaselineNumber{{{g["wrap"]+(g["panel_height"]-10)/2}}}\n'
        dimensions+=f'\\def\\CoverShowSpine{{1}}\\def\\CoverSpineTextWidth{{{safe}in}}\n'
        dimensions+=f'\\def\\CoverSpineLogoHeight{{{min(safe/.78125,.6)}in}}\\def\\CoverSpineLogoWidth{{{min(safe,.46875)}in}}\n'
        work=destination/('cover-'+binding);work.mkdir(exist_ok=True)
        (work/'dimensions.tex').write_text(dimensions)
        source=r'\def\CoverDimensionsFile{'+str(work/'dimensions.tex')+r'}\input{../bin/shared/wrap.tex}'
        for _ in range(2):
            result=subprocess.run(['lualatex','-interaction=nonstopmode','-halt-on-error',
                '-output-directory='+str(work),'-jobname=proof',source],cwd=fixture,capture_output=True,text=True,
                env={**os.environ,'TEXMFVAR':str(LOGOS/'.cache/texmf-var')})
            if result.returncode:raise AssertionError(result.stdout[-2500:])
        log=(work/'proof.log').read_text()
        assert 'Missing character:' not in log and not re.search(r'Overfull \\[hv]box',log)
        text=subprocess.check_output(['pdftotext',str(work/'proof.pdf'),'-'],text=True)
        assert 'Original text' not in text and 'English translation' not in text
        result_pdf=work/'proof.pdf'
        if profile['monochrome']:
            result_pdf=work/'proof-bw.pdf'
            monochrome_pdf(work/'proof.pdf',result_pdf,cover=True)
        outputs.append(str(result_pdf))
    return outputs


if __name__=='__main__':
    if len(sys.argv)!=2:raise SystemExit('Usage: proof_typography.py /tmp/LOGOS-SYNTHETIC-PROOF')
    for output in proof(sys.argv[1]):print(output)
