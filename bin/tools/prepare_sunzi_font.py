#!/usr/bin/env python3
"""Prepare a complete brush-font subset; never builds a book.

AR PL UKai TW is a modern regular-script approximation, not Chu handwriting.
Both it and the nine rare-character additions use the original Arphic license.
"""
from pathlib import Path
import argparse
import hashlib
import subprocess
import sys
import tempfile

from fontTools import subset
from fontTools.merge import Merger
from fontTools.ttLib import TTFont
from fontTools.ttLib.scaleUpem import scale_upem

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline import HERE, books
from editions import art
from storage import write


def prepare(primary, fallback):
    spec=subprocess.check_output(['fc-match','-f','%{file}\n%{index}',primary],text=True).splitlines()
    first=TTFont(spec[0],fontNumber=int(spec[1]) & 0xffff,recalcTimestamp=False)
    second=TTFont(fallback,recalcTimestamp=False)
    text=''.join(row['ot'] for row in art(books('art-of-war')[0])['records'])
    # LuaTeX also routes em dashes in the English translation to the CJK font.
    characters={ord(c) for c in text if not c.isspace()} | set(range(32,127)) | set(map(ord,'，。；：！？、（）「」—'))
    missing=characters-set(first.getBestCmap())
    if missing-set(second.getBestCmap()):raise ValueError('Font sources lack required characters')
    license=second['name'].getDebugName(13)
    copyrights='\n\n'.join(font['name'].getDebugName(0) for font in (first,second))
    notice='2026-10-27: subset AR PL UKai TW; add missing glyphs from BabelStone Han; rename to Logos Sunzi Brush. Modern regular script, not an ancient-script reconstruction.'
    origins=[dict(path=str(Path(path).resolve()),sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest()) for path in (spec[0],fallback)]
    with tempfile.TemporaryDirectory() as td:
        paths=[]
        for i,(font,used) in enumerate(((first,characters-missing),(second,missing))):
            options=subset.Options();options.name_IDs=['*'];options.name_languages=['*'];options.layout_features=['*']
            cutter=subset.Subsetter(options=options);cutter.populate(unicodes=used);cutter.subset(font)
            # This edition is horizontal; the fallback has no vertical metrics.
            for tag in ('vhea','vmtx','VORG'):
                if tag in font:del font[tag]
            scale_upem(font,1024)
            path=Path(td)/f'{i}.ttf';font.save(path);font.close();paths.append(str(path))
        font=Merger().merge(paths)
    # Replace every localized family name, retaining all upstream credits.
    names=font['name'];names.names=[]
    for key,value in {0:copyrights,1:'Logos Sunzi Brush',2:'Regular',3:'LogosSunziBrush-20261027',
                      4:'Logos Sunzi Brush',5:'Version 1.000',6:'LogosSunziBrush-Regular',
                      10:notice,13:license}.items():
        names.setName(value,key,3,1,0x409)
    font.recalcTimestamp=False;font['head'].created=font['head'].modified=3875904000
    destination=HERE/'bin/fonts/LogosSunziBrush-Regular.ttf'
    font.save(destination);font.close()
    write(HERE/'bin/fonts/ARPHICPL-Sunzi.txt',license+'\n')
    write(HERE/'china-art-of-war/sources/font-provenance.json',dict(
        font=destination.name,notice=notice,sources=origins,
        fallback_characters=''.join(map(chr,sorted(missing))),
        font_sha256=hashlib.sha256(destination.read_bytes()).hexdigest()))
    print(destination)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--primary',default='AR PL UKai TW')
    parser.add_argument('--fallback',required=True,type=Path,help='Path to BabelStone Han 16.0.3')
    args=parser.parse_args();prepare(args.primary,args.fallback)
