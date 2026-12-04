# Source recovery

Existing editions build from the captured inputs in `sources/`; these tools are only for acquisition or deliberate recovery. They never build a book or upload anything.

```sh
make -C logos fetch                 # requested + registered supplemental Git checkouts
python3 logos/bin/tools/fetch_ebl.py     # recover full raw eBL display snapshots
python3 logos/bin/tools/project_ebl.py   # retain reconstruction, English, source labels and a manuscript
python3 logos/bin/tools/render_cuneiform.py
python3 logos/bin/tools/fetch_bonsall.py # archived HKU chapters 57–120; local English OCR
python3 logos/bin/tools/prepare_sunzi_font.py --fallback /path/to/BabelStoneHan.ttf
python3 logos/bin/tools/prepare_rites_font.py /path/to/BabelStoneHan.ttf
```

Import the changed captures with the book’s `make import`, inspect `corpus.json.gz` and `alignment-review.csv.gz`, then explicitly request artifact builds. Raw eBL snapshots, scan PDFs and network caches are ignored by Git. The smaller eBL projection, cuneiform conversion results, OCR text and provenance are retained as inputs. Source changes invalidate existing edition evidence.

Bonsall scans use the archived public HKU chapter URLs recorded in `sources/bonsall/provenance.json.gz`; OCR uses 160 dpi grayscale, Tesseract English and segmentation mode 3. The import removes running page-number lines and joins words broken across OCR lines. It does not claim human proofreading.

The revised Dream adapter, `bin/dream_review.py`, first reconstructs chapter boundaries across those physical scan files. Their leading material often finishes the previous chapter. `sources/dream-reviewed-chapters.json.gz` records exact offsets and input hashes, removes Gutenberg errata from the narrative, and preserves uniquely identifiable errata corrections. `dream-ocr-corrections.json.gz` holds the separately reviewed spelling-repair list. Raw OCR is unchanged; severe corruption still needs proofreading. Captured chapter data is reused only while its input hashes and adapter recipe match.

Gilgamesh follows the user-supplied `eog.pdf`, captured unchanged as `babylon-gilgamesh/sources/sandars-eog.pdf`. `bin/sandars.py` replays the reviewed `sources/sandars-concordance.json.gz`; it never prepares new matches or invokes an alignment model. The concordance preserves the existing English and explicitly selects ancient lines from `sources/paired-lines.json.gz`. That projection retains normalized text or syllabic transliteration, manuscript identities, cuneiform, published English and capture hashes. In addition to eBL, it includes Oxford ETCSL's Huwawa and death poems and SEAL's Harmal 1, Schoyen 2, Ishchali and Atrahasis I editions. New web captures retain the scholarly site's published numbering and identify their URLs in the projection. ETCSL English is paragraph context, distinguished from Babylonian line translations. All passages, including accepted pairs, appear in `alignment-review.csv.gz`.

Changing a captured source requires reconciling the saved concordance. The legacy fetch/project/render scripts maintain their earlier tablet captures; they do not regenerate reviewed Sandars windows. Missing or unencoded signs remain `x`. A completely unverified counterpart has a visible gap notice and no invented signs. See the [review and remaining gaps](../../babylon-gilgamesh/README.md#source-review). The glossary remains in the PDF; verse numbering is editorial and ancient witness references remain separate.

`bin/editorial.py` groups short pairs and subdivides oversized draft spans without discarding either language. It verifies normalized character streams, retains source references, and records capture corrections separately. Its pinned embedding model is needed only for new concordances. Publication reads `corpus.json.gz` and the generated TeX; it never runs the model or a translation API.

Sunzi is an exception to automatic passage editing: the captured Standard Ebooks English and Wikisource Chinese already have published bilingual paragraph boundaries. `editions.art` reconciles their list/paragraph differences explicitly and marks the corpus to preserve those boundaries. Re-import uses only the captured files. `prepare_sunzi_font.py` prepares the bundled modern brush fallback from installed AR PL UKai TW and a supplied BabelStone Han 16.0.3 file, preserving the original Arphic license and naming the derivative separately. It does not build a PDF or EPUB, download fonts, or claim an ancient-script reconstruction.

The eBL scripts preserve chapter credits and reconstruction damage. Sign rendering uses the public eBL converter on an identified manuscript transcription. Commentarial protocols are avoided when selecting a witness; remaining unsupported readings keep a visible `x` or omit the optional sign rendering while retaining the Akkadian. Converter URLs and original ATF remain in the input JSON.

All new Git clones live beneath `src/`. Existing checkouts are never pulled, reset or switched by `make fetch`. Additional checkouts can be restored at their recorded commits and sparse patterns from `sources/repositories.json.gz`. The ordered Itihāsa source is the `gh-pages` branch; its repository alias is `itihasa-original`.

The eight new Four Books/Five Classics editions use `bin/confucian.py`. Their `sources/inputs.json.gz` records each captured URL and decompressed SHA-256; imports read those captures, never the live reader or checkout. The primary gujilab checkout is sparse, selecting only the relevant Chinese witness. Documents and Rites also register sparse Chinese Notes checkouts. Reader HTML for the Four Books and Annals preserves explicit original/Legge columns; Poetry uses its bilingual table rows. The older Poetry HTML requires `lxml` to recover all 305 poem headers. Traditional notes, vocabulary columns, source credits and lost-ode titles remain in the captures/apparatus, outside editable commentary. `paragraph-supplements.json.gz` records the single Documents omission and the independent captured evidence used to restore it. Coverage checks reject missing works, source chapters or reader passages.

The Four Books/Five Classics verse concordances are prepared deliberately with `python3 ../classic_verses.py --prepare BOOK` (from this tools directory) using the locally cached pinned model. Ordinary imports replay their frozen offsets and preserve reviewed entries without model or network access. See [the verse concordance guide](../../VERSE_CONCORDANCE.md) for source repairs and verification.

Gilgamesh sign-level preparation is `python3 logos/bin/gilgamesh.py --prepare` from the parent repository, or `python3 bin/gilgamesh.py --prepare` from `logos/`. It reads frozen captures and never builds a book. See [the schema and source investigation](../../babylon-gilgamesh/sources/SIGNS.md).
