#!/usr/bin/env python3
"""Subset BabelStone Han for the Book of Rites, including its rare characters.

No book is built. Supply the original font to reproduce the bundled subset.
"""
import argparse
import hashlib
from pathlib import Path
import sys

from fontTools import subset
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from confucian import acquire
from pipeline import HERE, books, digest, write


def prepare(source):
    rows = acquire(books('book-of-rites')[0])['records']
    characters = {ord(c) for row in rows for c in row['ot'] if not c.isspace()}
    characters |= set(range(32, 127)) | set(map(ord, '，。；：！？、（）「」—'))
    with TTFont(source, recalcTimestamp=False) as font:
        missing = characters - set(font.getBestCmap())
        if missing:
            raise ValueError('Font lacks required characters: ' + ', '.join(f'U+{c:04X}' for c in sorted(missing)))
        license_text = font['name'].getDebugName(13)
        copyright_text = font['name'].getDebugName(0)
        options = subset.Options()
        options.name_IDs = ['*']; options.name_languages = ['*']; options.layout_features = ['*']
        cutter = subset.Subsetter(options=options)
        cutter.populate(unicodes=characters); cutter.subset(font)
        font['name'].names = []
        for key, value in {0: copyright_text, 1: 'Logos Rites Serif', 2: 'Regular',
                           3: 'LogosRitesSerif-20261027', 4: 'Logos Rites Serif',
                           5: 'Version 1.000', 6: 'LogosRitesSerif-Regular', 13: license_text,
                           10: '2026-10-27: renamed BabelStone Han subset for Logos Book of Rites; glyph outlines unchanged.'}.items():
            font['name'].setName(value, key, 3, 1, 0x409)
        font['head'].created = font['head'].modified = 3875904000
        destination = HERE / 'bin/fonts/LogosRitesSerif-Regular.ttf'
        font.save(destination)
    write(HERE / 'bin/fonts/ARPHICPL-Rites.txt', license_text + '\n')
    write(HERE / 'china-book-of-rites/sources/font-provenance.json', dict(
        source_url='https://www.babelstone.co.uk/Fonts/Han.html',
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        font_sha256=digest(destination), characters=len(characters),
        reason='Noto Serif CJK TC lacks U+24EBA and U+2A3C6 in the captured original.'))
    print(destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Original BabelStone Han TTF')
    prepare(parser.parse_args().source)
