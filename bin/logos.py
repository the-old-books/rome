#!/usr/bin/env python3
"""One local command surface for the Logos editions. Default: help, never a build."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
import time
import traceback

from pipeline import CATALOG, HERE, ROOT, acquire_local, books, cache_locked, check_generated, fetch_repositories, export, locked, read_json, readme, status, tex, validate, write


def scaffold():
    for book in CATALOG:
        directory = HERE / book['id']
        for layer in ('src', 'ot', 'nt', 'tex', 'sources', 'pub/kdp', 'pub/lulu', 'ebook'):
            (directory / layer).mkdir(parents=True, exist_ok=True)
            (directory / layer / '.gitkeep').touch(exist_ok=True)
        files = {
            'Makefile': 'BOOK := ' + book['id'] + '\ninclude ../bin/shared/book.mk\n',
            'master.tex': '% Simplified master; shared typesetting lives one level up.\n\\input{book.tex}\n\\input{../bin/shared/interior.tex}\n',
            'cover.tex': '% Standalone front cover; print wraps use the same artwork.\n\\input{../bin/shared/front.tex}\n',
            'content.tex': '% No chapters with verified bilingual alignment yet.\n',
        }
        chapter_label = book.get('chapter_label') or ('Tablet' if book['civilization'] == 'babylon' else 'Book' if book['civilization'] in ('greece', 'rome') else 'Chapter')
        files['book.tex'] = ('% Book-specific semantic settings.\n\\def\\BookTitle{' + tex(book['title']) + '}\n'
            '\\def\\OriginalFontName{' + book['font'] + '}\n\\def\\OriginalLanguage{' + book['language'] + '}\n'
            '\\def\\ChapterLabel{' + chapter_label + '}\n'
            '\\def\\OriginalCJK{' + str(int(book['language'].startswith('zh'))) + '}\n'
            '\\def\\OriginalDevanagari{' + str(int(book['language'].startswith('sa'))) + '}\n'
            '\\def\\OriginalBrahmi{' + str(int(book['language'] == 'sa-Brah')) + '}\n'
            '\\ifdefined\\CoverTrimWidth\\else\\def\\CoverTrimWidth{7}\\fi\n'
            '\\ifdefined\\CoverTrimHeight\\else\\def\\CoverTrimHeight{10}\\fi\n')
        if book.get('font_path'):
            font=Path(book['font_path'])
            files['book.tex'] += '\\def\\OriginalFontDirectory{' + font.parent.as_posix() + '/}\n'
            files['book.tex'] += '\\def\\OriginalFontFile{' + font.name + '}\n'
        if book.get('original_scale'):
            scale=book['original_scale']
            files['book.tex'] += f'\\def\\OriginalTextSize{{{11*scale:g}pt}}\n\\def\\OriginalLineHeight{{{15*scale:g}pt}}\n'
        files['edition.tex'] = '% Edition-specific front matter.\n'
        for name, content in files.items():
            if name in ('book.tex', 'edition.tex') or not (directory / name).exists():
                write(directory / name, content)
        readme(book)


def help_text(name='all'):
    print('Logos Demos: ' + ', '.join(b['title'] for b in books(name)))
    print('''
No default build. Text and infrastructure commands:
  make status / doctor / validate / test
  make fetch                 Restore registered sources into src/<repository>/
  make import                Normalize supported upstream formats; no TeX run
  make normalize             Regenerate from reviewed corpus.json[.gz], preserving commentary
  make clean                 Remove build intermediates; keep final artifacts and all text
  make clean-all             Also remove final artifacts/reports; keep all text and sources
  make plan                  Print KDP paths and settings; no build
  make audit                 Verify current artifact evidence; no build

Explicit artifact builds (only run when requested):
  make gilgamesh / babylon / babylon-gilgamesh
  make gilgamesh-suite       Both PDF/EPUB styles; B&W paperbacks, color hardcovers
  make gilgamesh-bw / gilgamesh-ebook-bw / gilgamesh-kdp-bw
  make bhagavad-gita-cover
  make bhagavad-gita-kdp / bhagavad-gita-lulu
  make bhagavad-gita-kdp-hardcover / bhagavad-gita-lulu-hardcover
  make bhagavad-gita-kdp-paperback-original-7x10
  make bhagavad-gita-ebook / bhagavad-gita-ebook-release
  make bhagavad-gita-ebook-check

Inside a book directory, make publish stages vectorized KDP files and a
validated EPUB in the collection's runtime directory. Set PUBLISH_EBOOK=0
for print only. Collection roots expose make BOOK-publish and BOOK-ebook.
Use make pdf, cover, kdp, lulu, or ebook for individual formats.
PRINT_PLAN=1 resolves print paths only. ALLOW_PARTIAL=1 permits a labeled
reading PDF/EPUB of an aligned fragment; print/release still requires a whole
work. Long works use balanced chapter-bounded print volumes. No uploads.
''')


def route(target):
    aliases = sorted({value for b in CATALOG for value in (b['id'], b['slug'], b['civilization'])}, key=len, reverse=True)
    for name in aliases:
        if target == name:
            return 'pdf', name
        if target.startswith(name + '-'):
            return target[len(name) + 1:], name
    raise ValueError('Unknown make target: ' + target)


def doctor(book):
    import subprocess
    requirements = ('git', 'lualatex', 'fc-match', 'pdfinfo', 'pdffonts', 'pdftocairo', 'qpdf', 'gs', 'epubcheck', 'pandoc')
    result = {name: shutil.which(name) for name in requirements}
    for family in dict.fromkeys(('FreeSerif','Noto Serif Devanagari','DejaVu Sans',book['font'])):
        if family == book['font'] and book.get('font_path'):
            path = (HERE/book['id']/book['font_path']).resolve()
            if not path.is_file():raise ValueError('Missing bundled font: '+str(path))
            result['font:'+family] = str(path)
            if book['language'].startswith('zh') and r'\def\OriginalFontFile' not in (HERE/book['id']/'book.tex').read_text():
                # Older book settings still resolve original punctuation by
                # host family name; file-based settings need no installation.
                actual = subprocess.check_output(['fc-match','-f','%{family}',family],text=True)
                if family.casefold() not in actual.casefold():
                    raise ValueError('Required host CJK family is missing: '+family)
                result['font:host '+family]=actual
            continue
        if result['fc-match']:
            actual = subprocess.check_output(['fc-match', '-f', '%{family}', family], text=True)
            result['font:' + family] = actual
            if family.casefold() not in actual.casefold():
                raise ValueError(f'Required font {family!r} resolved to fallback {actual!r}')
    result['font:Latin Modern Roman (TeX)'] = subprocess.check_output(['kpsewhich', 'lmroman10-regular.otf'], text=True).strip()
    if not result['font:Latin Modern Roman (TeX)']:
        raise ValueError('Latin Modern Roman missing from the TeX distribution')
    print(json.dumps(result, indent=2))
    missing = [name for name in requirements if not result[name]]
    if missing:
        raise ValueError('Missing build tools: ' + ', '.join(missing))


def perform(action, book, args):
    directory = HERE / book['id']
    if action == 'status':
        print(json.dumps(status(book), ensure_ascii=False))
    elif action == 'fetch':
        with locked(directory):
            try:
                result = fetch_repositories(book)
            finally:
                readme(book)
        if result['status'] != 'cloned':
            raise ValueError(result['error'])
    elif action in ('import', 'normalize'):
        with locked(directory):
            corpus = read_json(Path(args.corpus)) if args.corpus else (acquire_local(book) if action == 'import' else read_json(directory / 'corpus.json', {}))
            if action == 'import' and not args.corpus:
                from editorial import refine
                corpus = refine(book, corpus)
            if corpus.get('book') != book['id'] or corpus.get('schema') != 1:
                raise ValueError('corpus.json must have schema=1 and the matching book ID')
            export(book, corpus)
            readme(book)
        print(json.dumps(status(book), ensure_ascii=False))
    elif action == 'validate':
        corpus = read_json(directory / 'corpus.json', {})
        rows = validate(corpus)
        if corpus:
            check_generated(book)
        print(f"{book['id']}: {'structure valid' if corpus else 'pending import'}; {len(rows)} units; complete={corpus.get('complete', False)}")
    elif action == 'doctor':
        doctor(book)
    elif action in ('clean', 'clean-all'):
        from cleanup import clean
        with locked(directory):
            clean(directory, all_outputs=action == 'clean-all')
            if action == 'clean-all':
                readme(book)
    else:
        import publishing
        if action == 'plan' or (action.startswith(('kdp', 'lulu')) and args.plan):
            publishing.print_book(book, ('kdp' if action == 'plan' else action) + ('-bw' if args.monochrome else ''), plan_only=True)
            return
        with locked(directory):
            if action == 'pdf':
                publishing.pdf(book, args.allow_partial, args.monochrome)
            elif action == 'cover':
                publishing.cover(book, args.monochrome)
            elif action in ('ebook', 'ebook-release'):
                artifact = publishing.ebook(book, action == 'ebook-release', args.allow_partial, args.monochrome)
                if args.output_dir is not None:
                    publishing.stage_release([artifact], args.output_dir)
            elif action == 'publish':
                publishing.publish(book, args.output_dir or HERE / 'runtime', include_ebook=not args.print_only)
            elif action == 'ebook-check':
                publishing.check_epub(directory / 'ebook' / (book['slug'] + ('-bw' if args.monochrome else '') + '.epub'))
            elif action == 'plan' or action.startswith(('kdp', 'lulu')):
                publishing.print_book(book, ('kdp' if action == 'plan' else action) + ('-bw' if args.monochrome else ''),
                                      action == 'plan' or args.plan, args.allow_partial)
            elif action == 'suite':
                publishing.suite(book)
            else:
                raise ValueError('Unknown action: ' + action)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', default='help')
    parser.add_argument('book', nargs='?', default='all')
    parser.add_argument('--plan', action='store_true')
    parser.add_argument('--allow-partial', action='store_true')
    parser.add_argument('--monochrome', action='store_true', help='Slanted black English, upright black commentary; grayscale cover. Print ink follows binding.')
    parser.add_argument('--output-dir', type=Path, help='Stage the EPUB or publication files in this directory')
    parser.add_argument('--print-only', action='store_true', help='Build a print-only publication')
    parser.add_argument('--corpus', help='Reviewed schema=1 JSON or JSON.gz corpus to import; never infers alignment')
    parser.add_argument('--debug', action='store_true', help='Include tracebacks for expected build failures')
    args = parser.parse_args(argv)
    if args.action == 'scaffold':
        scaffold()
        return 0
    if args.action == 'route':
        try:
            args.action, args.book = route(args.book)
        except ValueError as error:
            parser.error(str(error))
    if args.action == 'bw':
        args.action, args.monochrome = 'pdf', True
    elif args.action.endswith('-bw'):
        args.action, args.monochrome = args.action[:-3], True
    if args.action == 'help':
        help_text(args.book)
        return 0
    failed = []
    succeeded = 0
    try:
        selected = books(args.book)
    except ValueError as error:
        parser.error(str(error))
    if args.action == 'publish' and len(selected) != 1:
        parser.error('Select one book to publish.')
    for index, book in enumerate(selected, 1):
        started = time.monotonic()
        print(f"[{index}/{len(selected)}] {book['id']}: {args.action} starting", flush=True)
        try:
            perform(args.action, book, args)
            succeeded += 1
            print(f"{book['id']}: {args.action} finished in {time.monotonic()-started:.1f}s", flush=True)
        except Exception as error:
            import subprocess
            print(f"{book['id']}: {args.action} FAILED after {time.monotonic()-started:.1f}s: {error}", file=sys.stderr, flush=True)
            if args.debug or not isinstance(error, (ValueError, OSError, subprocess.SubprocessError)):
                traceback.print_exc()
            failed.append(book['id'])
    if args.action == 'clean-all' and args.book == 'all' and not failed:
        from cleanup import remove
        print('clean-all: waiting for active builds before clearing shared caches', flush=True)
        with cache_locked(exclusive=True):
            remove(HERE / '.cache')
            remove(HERE / 'build-summary.json')
            remove(HERE / 'build-summary.json.gz')
            for path in (HERE, HERE / 'tests'):
                remove(path / '__pycache__')
    if failed:
        print(f"{args.action}: {succeeded} succeeded; {len(failed)} failed: {', '.join(failed)}. "
              'See diagnostics above.', file=sys.stderr)
    else:
        print(f'{args.action}: {succeeded} succeeded; 0 failed.', flush=True)
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
