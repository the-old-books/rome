<!-- logos:status:start -->
# The Aeneid

- 🟢 Edition directories, shared PDF/EPUB/print tools, front cover and publication wraps configured.
- 🟢 Requested repository: [ilaydabdogan/ancient-wisdom-atlas](https://github.com/ilaydabdogan/ancient-wisdom-atlas) in `src/ancient-wisdom-atlas`. Commit `07b52ea814bd96b0d6322ec684eeb555fe9dd10f`.
- 🟢 Additional source: `src/canonical-latinLit`, commit `0700a6b7e010707367502a83e08e99ebbbb3666c`.
- 🟢 Structure: 12 books, numbered Latin lines; Dryden uses a different English line count.
- 🟢 Text: 3,256 editorial passages, 3,256 paired passages, 12 chapters/sections.
- 🟢 Import: All twelve books: numbered Perseus Latin, John Dryden English. Theodore C. Williams’s explicitly Latin-anchored card sections are an English semantic pivot; monotonic matching supplies draft Dryden boundaries without assuming equal line counts. Every Latin line and every word of Dryden’s poem is retained. Dryden’s arguments remain in source_apparatus; editorial commentary slots are empty. Greenough’s editorial deletions, including the Helen episode, are retained in brackets instead of disappearing from the original.
- 🟢 TeX: `\Verse` blocks; 2 deterministic print volume(s), split only between chapters; see `volumes.json.gz`.
- ⚪ Reading PDFs: 0/2 validated build targets.
- ⚪ EPUBs (EPUBCheck): 0/2 validated build targets.
- ⚪ KDP monochrome paperback and color hardcover: 0/2 validated build targets.
- ⚪ Lulu monochrome paperback and color hardcover: 0/2 validated build targets.
- ⚪ Earlier artifacts belong to the previous text/layout. Current sources have not been rebuilt; run an explicit artifact target when a build is wanted.
- 🟢 Passage review: mean 32.67 English words; original source references retained separately from automatic chapter-local verse numbers.
- 🟢 Shared We-style verse columns: English left, original right; black text with red commentary. Monochrome uses slanted English and upright black commentary.
- 🟢 The final TeX argument is editable commentary; normalization preserves it and EPUB reads it. Empty slots contain two newlines.
- ⚪ Editorial review: 3,256 draft passage boundaries. Similarity scores are diagnostics, not measured accuracy. See `alignment-review.csv.gz`.
- ⚪ Final visual proof, translation/boundary corrections, and comparison with the publisher’s current cover template remain editorial release work. Local build validation does not upload anything.

English: [John Dryden](https://www.gutenberg.org/ebooks/228).

From this directory: `make suite` builds the package; `make pdf`, `make ebook`, `make kdp`, `make lulu`, `make kdp-hardcover`, and `make lulu-hardcover` build individual formats. Reading PDF/EPUB accept `-bw`; paperbacks always use monochrome and hardcovers always use color. Legacy print `-bw` aliases follow the binding. `make` alone shows help. See [the shared guide](../README.md).
<!-- logos:status:end -->
