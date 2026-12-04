# Build tools

All Python code, tests, source-recovery tools, shared TeX/Lua, bundled fonts,
dependency lists and the edition catalog live here. Book directories contain
their own text, editorial matter, sources and publication outputs.

The public Make targets stay at the collection root and inside each book.
`make` alone prints help. For direct invocation from `logos/`, use
`python3 bin/logos.py ACTION BOOK`. Python determines the collection root from
the script path, so book-local invocation uses `python3 ../bin/logos.py`.

```sh
make test
python3 bin/logos.py validate gilgamesh
python3 bin/gilgamesh.py --prepare  # deliberate projection of frozen sources
```

Dependencies: [`requirements.txt`](requirements.txt), with optional
[`requirements-alignment.txt`](requirements-alignment.txt) for new semantic
concordances. See [source recovery](tools/README.md), [fonts](fonts/README.md),
and the [collection guide](../README.md). The logo and publisher geometry tools are local copies; this collection
does not depend on the parent repository or its sibling collection.
