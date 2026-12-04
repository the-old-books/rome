# Shared edition fonts

- `NotoSansBrahmi-Regular.ttf`: [Google Fonts](https://github.com/google/fonts/tree/main/ofl/notosansbrahmi), [OFL-Brahmi.txt.gz](OFL-Brahmi.txt.gz).
- `NotoSansCuneiform-Regular.ttf`: [Google Fonts](https://github.com/google/fonts/tree/main/ofl/notosanscuneiform), [OFL-Cuneiform.txt.gz](OFL-Cuneiform.txt.gz).
Chinese edition fonts are supplied by the China collection. The source notices follow for reference.

- `NotoSerifCJKtc-Regular.otf`: [Noto CJK](https://github.com/notofonts/noto-cjk/tree/main/Serif/OTF/TraditionalChinese), [OFL-CJK.txt.gz](OFL-CJK.txt.gz). This static face avoids the LuaTeX-ja failure observed with the system variable collection.
- `LogosSunziBrush-Regular.ttf`: a renamed horizontal subset of AR PL UKai TW with nine missing source characters from [BabelStone Han 16.0.3](https://www.babelstone.co.uk/Fonts/Han.html), under the original [Arphic Public License](ARPHICPL-Sunzi.txt.gz). Both upstream copyrights and a dated modification notice are embedded. [Provenance](https://github.com/the-old-books/china/blob/master/china-art-of-war/sources/font-provenance.json.gz) records input hashes. Recreate with `bin/tools/prepare_sunzi_font.py`. This is a modern regular-script brush approximation, **not** a reconstruction of ancient Wu/Chu or Yinqueshan handwriting; see the [Art of War notes](https://github.com/the-old-books/china/blob/master/china-art-of-war/README.md).
- `LogosRitesSerif-Regular.ttf`: a renamed subset of [BabelStone Han](https://www.babelstone.co.uk/Fonts/Han.html) for the complete Book of Rites, including 𤺺 (U+24EBA) and 𪏆 (U+2A3C6), which the Noto face lacks. The original [Arphic license](ARPHICPL-Rites.txt.gz), credits and modification notice are retained. [Provenance](https://github.com/the-old-books/china/blob/master/china-book-of-rites/sources/font-provenance.json.gz) records the source/output hashes. Recreate with `bin/tools/prepare_rites_font.py /path/to/BabelStoneHan.ttf`; no book is built.

The shared interior supplies `\brahmi{…}` and `\cuneiform{…}`. Brahmi is a modern mechanical transliteration; `ot-devanagari/` preserves the source script. Unmapped Devanagari marks retain a fallback glyph. Cuneiform renders a named manuscript alongside the normalized Akkadian composite, with unavailable signs shown as `x`.

FreeSerif, Noto Serif Devanagari, Noto Serif CJK TC (also used for original-run punctuation), DejaVu Sans, and Latin Modern come from the host font/TeX installation. EPUBs embed static font subsets and retain shaping tables. See the edition READMEs for textual qualifications.
