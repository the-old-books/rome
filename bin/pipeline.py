"""Text acquisition, normalization and validation. No command in this module builds a book."""
from __future__ import annotations

import contextlib
import csv
import fcntl
import hashlib
import html
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET

from storage import data_exists, digest, logical_path, open_data, read_bytes, read_json, read_text, stored_path, write

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE
CATALOG = read_json(Path(__file__).with_name('catalog.json'))
GITA_COUNTS = (47, 72, 43, 42, 29, 47, 30, 28, 34, 42, 55, 20, 35, 27, 20, 24, 28, 78)


def books(name='all'):
    selected = [b for b in CATALOG if name in ('all', b['id'], b['slug'], b['civilization'])]
    if not selected:
        raise ValueError(f'Unknown book or civilization: {name}')
    return selected


@contextlib.contextmanager
def cache_locked(exclusive=False):
    with (HERE / '.logos-cache.lock').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


@contextlib.contextmanager
def locked(directory):
    # Shared caches may be cleared only when no edition is using them.
    with cache_locked(), (directory / '.logos.lock').open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f'{directory.name}: waiting for another Logos command to finish', flush=True)
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


class NormalizationRequired(ValueError):
    """Reproducible output needs refreshing; authored changes still need review."""


def normalization_recipe(book):
    inputs = [Path(__file__), Path(__file__).with_name('verses.py'), Path(__file__).with_name('editions.py')]
    if book.get('language') == 'sa-Brah':
        inputs.append(HERE / 'bin/fonts/NotoSansBrahmi-Regular.ttf')
    if book.get('slug') == 'gilgamesh':
        inputs.append(Path(__file__).with_name('gilgamesh.py'))
    if book.get('slug') == 'gilgamesh2':
        inputs.extend(Path(__file__).with_name(name) for name in ('gilgamesh.py', 'gilgamesh2.py'))
    return hashlib.sha256((json.dumps(book, sort_keys=True, ensure_ascii=False) +
                           ''.join(digest(p) for p in inputs)).encode()).hexdigest()


def edition_identity(book):
    """Text, volume plan, metadata, typography and cover geometry as one edition."""
    directory = HERE/book['id']
    inputs = [directory/name for name in ('corpus.json','generated.json','book.tex','edition.tex','master.tex','cover.tex','preface.tex','afterword.tex')]
    inputs += sorted(path for path in (directory/'preface').rglob('*') if path.is_file())
    inputs += sorted((HERE/'bin/shared').glob('*.tex')) + sorted((HERE/'bin/fonts').glob('*tf'))
    inputs += sorted((HERE/'bin/shared').glob('*.lua'))
    inputs += sorted((directory/'tex').rglob('*.tex'))
    inputs += [HERE/'bin'/name for name in ('pipeline.py','publishing.py','verses.py','storage.py')]
    inputs += [ROOT/'ld-logo.tex',ROOT/'bin/kdp_cover_geometry.py',ROOT/'bin/lulu_cover_geometry.py']
    return hashlib.sha256((json.dumps(book,sort_keys=True,ensure_ascii=False)+''.join(digest(p) for p in inputs if data_exists(p))).encode()).hexdigest()


def check_sources(book, corpus):
    directory = HERE / book['id']
    for source in corpus.get('sources', []):
        path = directory / source['path']
        if not path.resolve().is_relative_to(directory.resolve()) or not data_exists(path) or digest(path) != source['sha256']:
            raise ValueError('Captured source changed or is missing: ' + source['path'] + '; review and re-import it')


def check_generated(book):
    directory = HERE / book['id']
    corpus = read_json(directory / 'corpus.json', {})
    check_sources(book, corpus)
    marker = directory / 'normalized-corpus.sha256'
    if not data_exists(marker) or read_text(marker).strip() != digest(directory / 'corpus.json'):
        raise NormalizationRequired('corpus.json changed after normalization; run make normalize')
    recipe = directory / 'normalized-recipe.sha256'
    if not recipe.is_file() or read_text(recipe).strip() != normalization_recipe(book):
        raise NormalizationRequired('Normalization code or book settings changed; run make normalize')
    generated = read_json(directory / 'generated.json', {})
    from verses import body_hash
    editable = read_json(directory / 'editable-tex.json', {})
    def matches(path, checksum):
        file = directory / path
        return data_exists(file) and (digest(file) == checksum or
            path in editable and body_hash(read_text(file)) == editable[path]['body_sha256'])
    if not generated or any(not matches(path, checksum) for path, checksum in generated.items()):
        raise NormalizationRequired('Generated text is absent or changed; run make normalize before building')


def clean(value):
    # NFC and whitespace normalization only: never rewrite spelling, script or punctuation.
    return ' '.join(unicodedata.normalize('NFC', str(value)).split())


def tex(value):
    replacements = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}',
                    '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#', '_': r'\_',
                    '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    return ''.join(r'\textcircled{R}' if c == 'Ⓡ' else replacements.get(c, c) for c in value)


def brahmi_tex(value):
    # A few source OCR/Devanagari marks have no Brahmi equivalent. Preserve
    # them in their own font rather than dropping them or drawing tofu.
    from fontTools.ttLib import TTFont
    if not hasattr(brahmi_tex, 'cmap'):
        with TTFont(HERE / 'bin/fonts/NotoSansBrahmi-Regular.ttf') as font:
            brahmi_tex.cmap = set(font.getBestCmap())
    parts = []
    # Extremely long OCR compounds sometimes lost spaces. Offer breaks only
    # between complete Brahmi aksharas, never after virama or before a vowel
    # mark. The normalized source itself is unchanged.
    break_positions = set()
    for word in re.finditer(r'\S{40,}', value):
        last = word.start()
        for i in range(word.start()+1,word.end()):
            if i-last >= 14 and 0x11005 <= ord(value[i]) <= 0x11037 and value[i-1] != '\U00011046':
                break_positions.add(i)
                last = i
    for i,c in enumerate(value):
        if i in break_positions:
            parts.append(r'\allowbreak{}')
        if ord(c) in brahmi_tex.cmap or c.isspace():
            parts.append(tex(c))
        else:
            family = 'DevanagariFallback' if 0x0900 <= ord(c) <= 0x097f else 'LatinFallback'
            parts.append('{\\' + family + ' ' + tex(c) + '}')
    return r'\brahmi{' + ''.join(parts) + '}'


def cuneiform_tex(value):
    # A manuscript word can contain more signs than fit a narrow verse column.
    # Offer sign-boundary breaks in long words, without adding printed hyphens.
    def word(match):
        text=match[0]
        return r'\allowbreak{}'.join(tex(text[i:i+6]) for i in range(0,len(text),6))
    return re.sub(r'[\U00012000-\U0001254f]{10,}',word,tex(value))


def reference_label(row):
    labels=[]
    for ref in row.get('source_references',[]):
        if ref.get('family'):
            labels.append(str(ref['family'])+' '+str(ref.get('tablet',''))+':'+str(ref.get('line',ref.get('section',''))))
        elif ref.get('original_clauses'):
            labels.append('source clauses '+'-'.join(map(str,ref['original_clauses'])))
        else:
            labels.append(str(ref.get('label',ref.get('source_line',ref.get('unit',row['unit'])))))
    return '; '.join(dict.fromkeys(labels)) or str(row.get('label',row['unit']))


def clone(book):
    directory = HERE / book['id']
    root = directory / 'src'
    target = root / book['repo'].split('/')[-1]
    url = f"https://github.com/{book['repo']}.git"
    state = {'url': url}
    try:
        root.mkdir(exist_ok=True)
        # Migrate the old single-repository layout without touching its history.
        if (root / '.git').exists():
            old = directory / '.src-migrate'
            root.rename(old)
            root.mkdir()
            old.rename(target)
        if (target / '.git').exists():
            actual = subprocess.check_output(['git', '-C', str(target), 'remote', 'get-url', 'origin'], text=True).strip()
            if actual.removesuffix('.git') != url.removesuffix('.git'):
                raise ValueError(f'src origin mismatch: {actual}')
        else:
            if target.exists() and any(target.iterdir()):
                raise ValueError('src is nonempty and is not the expected Git clone; left untouched')
            # Clone in a sibling staging directory. Never replace a real checkout.
            with tempfile.TemporaryDirectory(prefix='.src-clone-', dir=directory) as staging:
                checkout = Path(staging) / 'checkout'
                args = ['git', 'clone', '--depth', '1', '--filter=blob:none']
                if book.get('repo_paths') or book['repo'] in ('PerseusDL/canonical-greekLit','ilaydabdogan/ancient-wisdom-atlas'):
                    args.append('--sparse')
                result = subprocess.run(args + [url, str(checkout)],
                                        capture_output=True, text=True, timeout=180,
                                        env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
                if result.returncode:
                    raise ValueError(result.stderr.strip())
                if target.exists():
                    target.rmdir()
                checkout.rename(target)
                if book.get('repo_paths'):
                    subprocess.run(['git', '-C', str(target), 'sparse-checkout', 'set', '--no-cone',
                                    *book['repo_paths']], check=True, timeout=180)
                elif book['repo'] == 'PerseusDL/canonical-greekLit':
                    subprocess.run(['git', '-C', str(target), 'sparse-checkout', 'set', 'data/tlg0012'], check=True)
                elif book['repo'] == 'ilaydabdogan/ancient-wisdom-atlas':
                    subprocess.run(['git','-C',str(target),'sparse-checkout','set','--no-cone',
                        '/texts/public-domain/roman/project-gutenberg/aeneid-latin-vergil.md','/README.md'],check=True)
        state['path'] = str(target.relative_to(directory))
        state.update(status='cloned', commit=subprocess.check_output(
            ['git', '-C', str(target), 'rev-parse', 'HEAD'], text=True).strip())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        state.update(status='blocked', error=str(error))
    write(directory / 'source-state.json', state)
    return state


def fetch_repositories(book):
    """Restore additional source checkouts from the recorded registry.

    Existing checkouts are inspected, never pulled, reset or switched. New
    additional checkouts use their recorded commit and sparse patterns.
    """
    directory=HERE/book['id']
    primary=clone(book)
    records=read_json(directory/'sources/repositories.json',[])
    if not records:
        records=[dict(path=primary.get('path','src/'+book['repo'].split('/')[-1]),url=primary['url'])]
    results=[];errors=[]
    for record in records:
        target=directory/record['path'];url=record['url'];result=dict(record)
        try:
            if not target.resolve().is_relative_to((directory/'src').resolve()):
                raise ValueError('Source checkout must be inside src/: '+str(target))
            if not (target/'.git').exists():
                if target.exists() and any(target.iterdir()):
                    raise ValueError('Nonempty source directory left untouched: '+str(target))
                with tempfile.TemporaryDirectory(prefix='.src-clone-',dir=directory) as staging:
                    checkout=Path(staging)/'checkout'
                    args=['git','clone','--depth','1','--filter=blob:none','--no-checkout']
                    if record.get('branch'):args+=['--branch',record['branch']]
                    subprocess.run(args+[url,str(checkout)],check=True,capture_output=True,text=True,timeout=600,
                                   env={**os.environ,'GIT_TERMINAL_PROMPT':'0'})
                    commit=record.get('commit')
                    current=subprocess.check_output(['git','-C',str(checkout),'rev-parse','HEAD'],text=True).strip()
                    if commit and commit!=current:
                        subprocess.run(['git','-C',str(checkout),'fetch','--depth','1','origin',commit],check=True,capture_output=True,timeout=180)
                        subprocess.run(['git','-C',str(checkout),'update-ref','HEAD',commit],check=True,capture_output=True)
                    if record.get('sparse_patterns'):
                        subprocess.run(['git','-C',str(checkout),'config','core.sparseCheckout','true'],check=True)
                        subprocess.run(['git','-C',str(checkout),'config','core.sparseCheckoutCone','false'],check=True)
                        (checkout/'.git/info/sparse-checkout').write_text(record['sparse_patterns'])
                    subprocess.run(['git','-C',str(checkout),'read-tree','-mu','HEAD'],check=True,capture_output=True,timeout=300)
                    if target.exists():target.rmdir()
                    checkout.rename(target)
            actual=subprocess.check_output(['git','-C',str(target),'remote','get-url','origin'],text=True).strip()
            if actual.removesuffix('.git')!=url.removesuffix('.git'):
                raise ValueError('Source origin mismatch: '+str(target))
            result.update(status='cloned',commit=subprocess.check_output(['git','-C',str(target),'rev-parse','HEAD'],text=True).strip(),
                          branch=subprocess.check_output(['git','-C',str(target),'branch','--show-current'],text=True).strip())
            sparse=target/'.git/info/sparse-checkout'
            if sparse.exists():result['sparse_patterns']=read_text(sparse)
            result.pop('error',None)
        except (ValueError,OSError,subprocess.SubprocessError) as error:
            result.update(status='blocked',error=str(error));errors.append(str(error))
        results.append(result)
    write(directory/'sources/repositories.json',results)
    write(directory/'source-state.json',primary)
    if primary['status']!='cloned':errors.append(primary['error'])
    if errors:raise ValueError('\n'.join(errors))
    return primary


class EnumaParser(HTMLParser):
    """The upstream li explicitly contains English, br, and Akkadian sign names."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tablet = None
        self.heading = False
        self.heading_text = ''
        self.parts = None
        self.side = 0
        self.counter = 0
        self.records = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'h2':
            self.heading = True
            self.heading_text = ''
        elif tag == 'ol':
            self.counter = int(attrs.get('start', '1')) - 1
        elif tag == 'li':
            self.counter = int(attrs.get('value', self.counter + 1))
            self.parts = ['', '']
            self.side = 0
        elif tag == 'br' and self.parts is not None:
            self.side = 1

    def handle_data(self, data):
        if self.heading:
            self.heading_text += data
        if self.parts is not None:
            self.parts[self.side] += data

    def handle_endtag(self, tag):
        if tag == 'h2':
            self.heading = False
            match = re.fullmatch(r'Tablet\s+(\d+)', self.heading_text.strip())
            self.tablet = int(match[1]) if match else None
        elif tag == 'li' and self.parts is not None and self.tablet is not None:
            if self.tablet is None or not all(clean(x) for x in self.parts):
                raise ValueError('Enuma li lacks a tablet or one side of the explicit pair')
            self.records.append(dict(division='01-enuma-elish', chapter=f'{self.tablet:02}',
                unit=str(self.counter), ot=clean(self.parts[1]), nt=clean(self.parts[0]),
                alignment='upstream-li'))
            self.parts = None


def enuma(path):
    parser = EnumaParser()
    parser.feed(read_text(path))
    if not parser.records:
        raise ValueError('No explicitly paired Enuma lines found')
    tablets = sorted({r['chapter'] for r in parser.records})
    complete = tablets == [f'{i:02}' for i in range(1, 8)]
    return parser.records, complete, f"Tablets present: {', '.join(tablets)}."


def gita(path, supplement=None):
    if logical_path(path).suffix == '.json':
        rows = read_json(path)
    else:
        with open_data(path, encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
    if not isinstance(rows, list):
        raise ValueError('Gita dataset must be a JSON array or CSV table')
    if supplement:
        rows = rows + read_json(supplement)
    records, seen = [], {}
    for row in rows:
        chapter = int(row['chapter'])
        unit = str(row['verse']).replace('–', '-').replace('—', '-').strip()
        if not re.fullmatch(r'\d+(?:-\d+)?', unit):
            raise ValueError(f'Unrecognized Gita verse or range: {unit}')
        start, end = span(unit)
        if not 1 <= chapter <= 18 or not 1 <= start <= end <= GITA_COUNTS[chapter - 1]:
            raise ValueError(f'Gita reference out of bounds: {chapter}.{unit}')
        original, english = clean(row['sanskrit']), clean(row['translation'])
        if not original or not english or english.casefold() in ('nan', 'none', 'null'):
            raise ValueError(f'Empty Gita text: {chapter}.{unit}')
        if not re.search('[\u0900-\u097f]', original):
            raise ValueError(f'Gita original lacks Devanagari: {chapter}.{unit}')
        # Some scrapers repeat a merged verse at each URL. Identical repeated
        # ranges are deduplicated; conflicting/overlapping ranges are errors.
        key = (chapter, unit)
        if key in seen:
            if seen[key] != (original, english):
                raise ValueError(f'Conflicting duplicate Gita reference: {chapter}.{unit}')
            continue
        seen[key] = original, english
        records.append(dict(division='01-bhagavad-gita', chapter=f'{chapter:02}', unit=unit,
                            ot=original, nt=english, alignment='upstream-chapter-verse',
                            ot_lines=[clean(line) for line in str(row['sanskrit']).splitlines() if clean(line)]))
    covered = {(int(r['chapter']), i) for r in records for i in range(span(r['unit'])[0], span(r['unit'])[1] + 1)}
    expected = {(chapter, i) for chapter, count in enumerate(GITA_COUNTS, 1) for i in range(1, count + 1)}
    missing = sorted(expected - covered)
    note = f'{len(covered)} of {len(expected)} source verse positions covered (13.1 is the additional Arjuna question).'
    if missing:
        note += ' Missing: ' + ', '.join(f'{c}.{v}' for c, v in missing) + '.'
    return records, covered == expected, note


def iching(path):
    rows = read_json(path)
    records = []
    for index, row in enumerate(rows, 1):
        # These are source sections, emphatically not reconstructed hexagrams.
        records.append(dict(division='01-source-sections', chapter=f'{index:02}', unit='1',
            ot=clean(row['content']), nt=None, alignment=None, source_id=row['id'],
            heading=row['chapter']))
    return records, False, 'Source sections preserved; merged/duplicate hexagrams need editorial separation.'


def iching_complete(path):
    text = read_text(path).split('*** END OF THE PROJECT GUTENBERG EBOOK', 1)[0]
    wings = re.search(r'^《易經﹒繫辭上傳》\s*$', text, re.M)
    if not wings:
        raise ValueError('I Ching: cannot find the boundary between hexagrams and appendices')
    main, appendices = text[:wings.start()], text[wings.start():]
    headings = list(re.finditer(r'^第\s*([一二三四五六七八九十百\s]+)\s*卦\s*$', main, re.M))
    if len(headings) != 64:
        raise ValueError(f'I Ching: expected 64 explicit hexagram headings; found {len(headings)}')
    if [chinese_number(h[1]) for h in headings] != list(range(1, 65)):
        raise ValueError('I Ching hexagram numbering is not 1..64')
    records = []
    for index, heading in enumerate(headings, 1):
        end = headings[index].start() if index < len(headings) else len(main)
        records.append(dict(division='01-hexagrams', chapter=f'{index:02}', unit='1', granularity='chapter',
            ot=clean(main[heading.end():end]), nt=None, alignment=None))
    for index, title in enumerate(('繫辭上傳', '繫辭下傳', '說卦傳', '序卦傳', '雜卦傳'), 1):
        marker = re.search(r'^《易經﹒' + title + r'》\s*$', appendices, re.M)
        if not marker:
            raise ValueError('Missing I Ching appendix: ' + title)
        following = re.search(r'^《易經﹒[^》]+》\s*$', appendices[marker.end():], re.M)
        end = marker.end() + following.start() if following else len(appendices)
        records.append(dict(division='02-appendices', chapter=f'{index:02}', unit='1', granularity='chapter',
            heading=title, ot=clean(appendices[marker.end():end]), nt=None, alignment=None))
    return records, True, '64 hexagrams and five separate appendix sections from Gutenberg 25501. Embedded Tuan, Xiang and Wenyan remain with their hexagrams; source repo projection retained separately.'


def beowulf(path):
    text = read_text(path)
    headings = list(re.finditer(r'^(\d+-\d+)\s*$', text, re.M))
    records = []
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        records.append(dict(division='01-beowulf', chapter='01', unit=heading[1],
            ot=clean(text[heading.end():end]), nt=None, alignment=None))
    if not records:
        raise ValueError('Beowulf: no explicit Old English line ranges')
    last = max(span(r['unit'])[1] for r in records)
    covered = {i for r in records for i in range(span(r['unit'])[0], span(r['unit'])[1] + 1)}
    overlap = sum(span(r['unit'])[1] - span(r['unit'])[0] + 1 for r in records) != len(covered)
    if overlap:
        records = [dict(division='01-source-fragment', chapter='01', unit='1', granularity='chapter',
            ot=clean(text[headings[0].start():]), nt=None, alignment=None)]
    return records, covered == set(range(1, 3183)) and not overlap, f'Fallback Klaeber transcription ends at line {last}; conflicting labels require an unindexed source fragment, with every supplied label retained. Tolkien English unavailable.'


def gilgamesh(book, path):
    text = read_text(path).split('You can’t perform that action at this time.', 1)[0]
    footnotes = re.search(r'^## Footnotes\s*$', text, re.M)
    notes = text[footnotes.start():] if footnotes else None
    text = text[:footnotes.start()] if footnotes else text
    headings = list(re.finditer(r'^# The Epic of Gilgamesh: Tablet ([IVX]+)\s*$', text, re.M))
    if len(headings) != 12:
        raise ValueError('Thompson snapshot must contain all twelve explicit tablet headings')
    if [roman_number(h[1]) for h in headings] != list(range(1, 13)):
        raise ValueError('Thompson tablet numbering is not I..XII')
    english = []
    for index, heading in enumerate(headings, 1):
        end = headings[index].start() if index < len(headings) else len(text)
        english.append(dict(division='01-gilgamesh', chapter=f'{index:02}', unit='1', granularity='chapter',
                            text=clean(text[heading.end():end])))
    if notes:
        english.append(dict(division='02-notes', chapter='01', unit='1', granularity='chapter', text=clean(notes)))
    return dict(schema=1, book=book['id'], complete=False, records=[], english=english,
                sources=[dict(path=str(path.relative_to(HERE / book['id'])), sha256=digest(path))],
                note='Thompson English retained by twelve tablets; Akkadian original unavailable. Browser-rendered Markdown snapshot is not a Git checkout.')


def section_text(path, pattern, expected, remove_toc=False):
    """Preserve complete chapters, not invented source/translation sentences."""
    text = read_text(path)
    if '*** END OF THE PROJECT GUTENBERG EBOOK' in text:
        text = text.split('*** END OF THE PROJECT GUTENBERG EBOOK', 1)[0]
    matches = list(re.finditer(pattern, text, re.M))
    if remove_toc:
        matches = matches[-expected:]
    if len(matches) != expected:
        raise ValueError(f'{path.name}: expected {expected} chapter headings; found {len(matches)}')
    return [clean(text[m.end():matches[i + 1].start() if i + 1 < len(matches) else len(text)])
            for i, m in enumerate(matches)]


def independent_chapters(book, original, english):
    """Same chapters; each text keeps its own internal boundaries and indexing."""
    slug = book['slug']
    if slug == 'art-of-war':
        ot = section_text(original, r'^[\u3400-\u9fff]+第[一二三四五六七八九十]+\s*$', 13)
        nt = section_text(english, r'^Chapter [IVX]+\. [^\n]+$', 13)
    elif slug == 'aeneid':
        ot = section_text(original, r'^\s*LIBER [IVX]+\s*$', 12)
        nt = section_text(english, r'^ *BOOK +[IVX]+ *$', 12, remove_toc=True)
    else:
        raise ValueError('Unsupported chapter-only edition')
    records = [dict(division='01-' + slug, chapter=f'{i:02}', unit='1', granularity='chapter',
                    ot=text, nt=None, alignment=None) for i, text in enumerate(ot, 1)]
    translation = [dict(division='01-' + slug, chapter=f'{i:02}', unit='1', text=text, granularity='chapter')
                   for i, text in enumerate(nt, 1)]
    return dict(schema=1, book=book['id'], complete=True,
        note='Complete chapter-level witnesses; English is independently indexed. Verse/sentence concordance deferred.',
        sources=[dict(path=str(p.relative_to(HERE / book['id'])), sha256=digest(p)) for p in (original, english)],
        records=records, english=translation)


def chinese_number(value):
    digits = dict(zip('零一二三四五六七八九', range(10)))
    value = ''.join(value.split())
    if not any(c in value for c in ('十', '百')):
        return int(''.join(str(digits[c]) for c in value))
    total = current = 0
    for char in value.replace(' ', '').replace('\n', ''):
        if char in digits:
            current = digits[char]
        elif char in ('十', '百'):
            total += (current or 1) * {'十':10, '百':100}[char]
            current = 0
        else:
            raise ValueError('Unknown Chinese numeral: ' + value)
    return total + current


def roman_number(value):
    digits = {'I':1, 'V':5, 'X':10, 'L':50, 'C':100, 'D':500, 'M':1000}
    return sum(-digits[c] if i + 1 < len(value) and digits[c] < digits[value[i + 1]] else digits[c]
               for i, c in enumerate(value))


def dream(book, paths):
    original = read_text(paths[0]).split('*** END OF THE PROJECT GUTENBERG EBOOK', 1)[0]
    headings = list(re.finditer(r'^第([一二三四五六七八九十百零]+)回(?:[ \t\u3000].*)?$', original, re.M))
    filtered = []
    for heading in headings:
        if filtered and heading[0] == filtered[-1][0] and not original[filtered[-1].end():heading.start()].strip().strip('-').strip():
            # PG repeats the chapter 45 title around a separator. Preserve the
            # repeated heading inside chapter 45, not as a second chapter.
            continue
        filtered.append(heading)
    headings = filtered
    numbers = [chinese_number(m[1]) for m in headings]
    if numbers != list(range(1, 121)):
        raise ValueError(f'Dream Chinese chapter sequence is not 1..120: {numbers}')
    records = [dict(division='01-dream-of-the-red-chamber', chapter=f'{i + 1:03}', unit='1', granularity='chapter',
        ot=clean(original[m.end():headings[i + 1].start() if i + 1 < len(headings) else len(original)]), nt=None, alignment=None)
        for i, m in enumerate(headings)]
    english = []
    for path in paths[1:]:
        text = read_text(path).split('*** END OF THE PROJECT GUTENBERG EBOOK', 1)[0]
        headings = list(re.finditer(r'^CHAPTER ([IVXLCDM]+)\.?\s*$', text, re.M))
        for i, heading in enumerate(headings):
            number = roman_number(heading[1])
            english.append(dict(division='01-dream-of-the-red-chamber', chapter=f'{number:03}', unit='1', granularity='chapter',
                text=clean(text[heading.end():headings[i + 1].start() if i + 1 < len(headings) else len(text)])))
    if [int(r['chapter']) for r in english] != list(range(1, 57)):
        raise ValueError('Joly English chapter sequence is not 1..56')
    return dict(schema=1, book=book['id'], complete=False,
        note='Chinese 120/120 chapters; Joly English 56/120 chapters. Independent complete chapters are retained; sentence alignment is deferred.',
        sources=[dict(path=str(p.relative_to(HERE / book['id'])), sha256=digest(p)) for p in paths],
        records=records, english=english)


TEI = '{http://www.tei-c.org/ns/1.0}'


def tei_text(element):
    """Read the edition, excluding note text and deletion apparatus."""
    text = element.text or ''
    for child in element:
        if child.tag not in (TEI + 'note', TEI + 'del'):
            text += tei_text(child)
        text += child.tail or ''
    return text


def greek(book, original, english):
    source, translation = ET.fromstring(read_bytes(original)), ET.fromstring(read_bytes(english))
    # Both text witnesses use the same CTS work; never join unrelated editions.
    for root in (source, translation):
        body = root.find('.//' + TEI + 'body')
        if body is None or book['cts'] not in body.attrib.get('{http://www.w3.org/XML/1998/namespace}base', ''):
            raise ValueError('TEI work identifier does not match this book')
    original_books = {int(d.attrib['n']): d for d in source.iter(TEI + 'div') if d.attrib.get('subtype', '').lower() == 'book'}
    english_books = {int(d.attrib['n']): d for d in translation.iter(TEI + 'div') if d.attrib.get('subtype', '').lower() == 'book'}
    if set(original_books) != set(english_books):
        raise ValueError('Greek/English book coverage differs')
    records, repairs = [], []
    for number, division in sorted(original_books.items()):
        lines = {}
        for line in division.iter(TEI + 'l'):
            label = line.attrib['n']
            if not label.isdecimal() or int(label) in lines:
                raise ValueError(f'Greek {number}.{label}: nonnumeric/duplicate line requires editorial review')
            lines[int(label)] = clean(tei_text(line))
        segments, current, buffer = [], None, []

        def visit(element, skip=False):
            nonlocal current, buffer
            if element.tag in (TEI + 'note', TEI + 'del', TEI + 'head'):
                return
            if element.tag == TEI + 'milestone' and element.attrib.get('unit') == 'line':
                label = element.attrib['n']
                if not label.isdecimal():
                    raise ValueError(f'English milestone {number}.{label} requires review')
                anchor = int(label)
                if anchor == current:
                    repairs.append(dict(book=number, anchor=anchor, action='coalesced-repeated-boundary'))
                    buffer.append(' ')
                if anchor != current:
                    if current is not None:
                        segments.append((current, clean(''.join(buffer))))
                    current, buffer = anchor, []
            if element.text:
                buffer.append(element.text)
            for child in element:
                visit(child)
                if child.tail:
                    buffer.append(child.tail)
        # Walk once: nested note paragraphs must never be visited a second time.
        visit(english_books[number])
        if current is not None:
            segments.append((current, clean(''.join(buffer))))
        # Defective boundary labels can be removed without inventing a new
        # label: keep the text inside a larger range bounded by intact anchors.
        coalesced = []
        for anchor, text in segments:
            if anchor < min(lines) or anchor > max(lines):
                if not coalesced:
                    raise ValueError(f'Book {number}: out-of-bounds opening anchor {anchor}')
                repairs.append(dict(book=number, anchor=anchor, action='coalesced-out-of-bounds-boundary'))
                coalesced[-1][1] += ' ' + text
            elif coalesced and anchor <= coalesced[-1][0]:
                repairs.append(dict(book=number, anchor=anchor, action='coalesced-repeated-or-reversed-boundary'))
                merged = ''
                while len(coalesced) > 1 and coalesced[-1][0] >= anchor:
                    merged = coalesced.pop()[1] + ' ' + merged
                coalesced[-1][1] += ' ' + merged + text
            else:
                coalesced.append([anchor, text])
        segments = coalesced
        if not segments or segments[0][0] != min(lines):
            raise ValueError(f'Book {number}: English lacks an explicit opening line anchor')
        for index, (start, text) in enumerate(segments):
            end = segments[index + 1][0] - 1 if index + 1 < len(segments) else max(lines)
            actual = [n for n in sorted(lines) if start <= n <= end]
            if not start <= end or not actual or not text:
                raise ValueError(f'Book {number}: invalid English anchored range {start}-{end}')
            # A missing Greek line may be an intentional editorial omission.
            # Keep that evidence; never silently fill it with another witness.
            records.append(dict(division='01-' + book['slug'], chapter=f'{number:02}',
                unit=str(start) if start == end else f'{start}-{end}',
                ot=clean(' '.join(lines[n] for n in actual)), nt=text, alignment='perseus-explicit-line-milestones',
                source_lines=actual, source_omissions=[n for n in range(start, end + 1) if not lines.get(n)],
                ot_lines=[lines[n] for n in actual]))
    return dict(schema=1, book=book['id'], complete=set(original_books) == set(range(1, 25)),
        note='Greek lines grouped only by Murray TEI line milestones; retained ranges are not English verse numbers. Defective/repeated boundaries are conservatively coalesced inside intact surrounding anchors; see alignment_notes. Omitted Greek lines remain omitted and source_lines records the surviving labels.',
        alignment_notes=repairs,
        sources=[dict(path=str(p.relative_to(HERE / book['id'])), sha256=digest(p)) for p in (original, english)], records=records)


def span(unit):
    values = [int(x) for x in unit.split('-')]
    return values[0], values[-1]


def validate(corpus, require_ready=False, allow_partial=False):
    errors, ids, occupied = [], set(), set()
    records = corpus.get('records', [])
    english_ids = set()
    for row in corpus.get('english', []):
        identity = tuple(row.get(k, '') for k in ('division', 'chapter', 'unit'))
        if identity in english_ids or not clean(row.get('text') or '') or row.get('granularity') != 'chapter' or not re.fullmatch(r'\d{2}-[a-z0-9-]+', identity[0]) or not re.fullmatch(r'\d{2,4}', identity[1]):
            errors.append(f'Invalid independently indexed English chapter: {identity}')
        english_ids.add(identity)
    for row in records:
        division, chapter, unit = (row.get(k, '') for k in ('division', 'chapter', 'unit'))
        identity = (division, chapter, unit)
        if not re.fullmatch(r'\d{2}-[a-z0-9-]+', division) or not re.fullmatch(r'\d{2,4}', chapter):
            errors.append(f'Invalid hierarchy: {identity}')
        if not re.fullmatch(r'\d+(?:-\d+)?', unit) or span(unit)[0] < 1 or span(unit)[0] > span(unit)[1]:
            errors.append(f'Invalid unit: {identity}')
            continue
        if identity in ids:
            errors.append(f'Duplicate reference: {identity}')
        ids.add(identity)
        for position in range(span(unit)[0], span(unit)[1] + 1):
            anchor = (division, chapter, position)
            if anchor in occupied:
                errors.append(f'Overlapping reference: {anchor}')
            occupied.add(anchor)
        if not clean(row.get('ot') or ''):
            errors.append(f'Missing original: {identity}')
        if row.get('ot_lines') and clean(' '.join(row['ot_lines'])) != row['ot']:
            errors.append(f'Original line structure differs from original text: {identity}')
        if row.get('cuneiform_signs'):
            from gilgamesh import PALETTE
            signs = row['cuneiform_signs']
            if ''.join(s['glyph'] for s in signs) != row.get('cuneiform'):
                errors.append(f'Sign metadata differs from cuneiform: {identity}')
            if any(s['state'] not in {*PALETTE, 'space'} or
                   s['state'] == 'space' and s['glyph'] != ' ' for s in signs):
                errors.append(f'Invalid sign preservation state: {identity}')
        if row.get('nt') and not row.get('alignment'):
            errors.append(f'English lacks alignment evidence: {identity}')
        for key in ('ot', 'nt'):
            if any(ord(c) < 32 for c in row.get(key) or ''):
                errors.append(f'Unnormalized control character in {identity}/{key}')
    if require_ready:
        if not records or any(not r.get('nt') or not r.get('alignment') for r in records):
            errors.append('Bilingual verse alignment is incomplete; see README.md')
        if not corpus.get('complete') and not allow_partial:
            errors.append('The complete work is unavailable. ALLOW_PARTIAL=1 permits an explicitly labeled reading proof only')
    if errors:
        raise ValueError('\n'.join(errors[:30]))
    return records


def export(book, corpus):
    """Validate the whole import before replacing any generated hierarchy."""
    if book.get('language') == 'sa-Brah':
        from editions import brahmi
        corpus = brahmi(corpus)
    records = validate(corpus)
    directory = HERE / book['id']
    from verses import body_hash, comments, edited_file_message
    editable = {}
    groups = {}
    for row in records:
        groups.setdefault((row['division'], row['chapter']), []).append(row)
    for row in corpus.get('english', []):
        groups.setdefault((row['division'], row['chapter']), [])
    division_count = len({r['division'] for r in records})
    with tempfile.TemporaryDirectory(prefix='.export-', dir=directory) as staging:
        staging = Path(staging)
        for layer in ('ot', 'nt', 'tex', 'ot-devanagari', 'volumes'):
            (staging / layer).mkdir()
        chapters = []
        for (division, chapter), rows in sorted(groups.items()):
            rows.sort(key=lambda r: span(r['unit']))
            label = book['title'] + ' ' + chapter
            for layer in ('ot', 'nt'):
                text = ''.join(f"{label}{'' if r.get('granularity') == 'chapter' else ':' + r['unit']}\t{r[layer]}\n" for r in rows if r.get(layer))
                independent = [r for r in corpus.get('english', []) if (r['division'], r['chapter']) == (division, chapter)]
                if layer == 'nt' and independent:
                    if text:
                        raise ValueError('Cannot combine aligned and independent English in the same chapter')
                    text = ''.join(f"{label}\t{r['text']}\n" for r in independent)
                if text:
                    write(staging / layer / division / (chapter + '.md'), text)
            # Only a whole explicitly aligned chapter becomes TeX.
            if rows and all(r.get('nt') and r.get('alignment') for r in rows):
                text = '% Original/English generated from corpus.json. Edit commentary here; make normalize preserves it.\n'
                chapter_ref = str(int(chapter)) if division_count == 1 else str(int(division[:2])) + '.' + str(int(chapter))
                if book.get('slug') == 'gilgamesh' and chapter == '00':
                    chapter_ref = 'Prologue'
                text += f'\\Chapter{{{tex(chapter_ref)}}}\n\n'
                for row in rows:
                    face = brahmi_tex if book.get('language') == 'sa-Brah' else tex
                    original = '\n'.join('    \\hP{' + face(line) + '}' for line in row.get('ot_lines', [row['ot']]))
                    if row.get('cuneiform'):
                        if row.get('cuneiform_signs'):
                            from gilgamesh import signs_tex
                            if ''.join(s['glyph'] for s in row['cuneiform_signs']) != row['cuneiform']:
                                raise ValueError('Gilgamesh sign metadata differs from its cuneiform')
                            rendered_signs = signs_tex(row['cuneiform_signs'])
                        else:
                            rendered_signs = cuneiform_tex(row['cuneiform'])
                        if row.get('cuneiform_line_signs'):
                            signs = '\n'.join('    \\hP{\\cuneiform{' + signs_tex(line) + '}}'
                                              for line in row['cuneiform_line_signs'])
                        else:
                            signs = '    \\hP{\\cuneiform{' + rendered_signs + '}}'
                        original = signs if book.get('slug') == 'gilgamesh' or book.get('cuneiform_only') else signs + '\n' + original
                    english = '\n'.join('    \\eP{' + tex(line) + '}' for line in row.get('nt_lines', [row['nt']]))
                    text += '% Source reference: ' + clean(reference_label(row)) + '\n'
                    text += '\\Verse\n{\n' + original + '\n}\n{\n' + english + '\n}\n{\n\n}\n\n'
                write(staging / 'tex' / division / (chapter + '.tex'), text)
                editable[f'tex/{division}/{chapter}.tex'] = dict(body_sha256=body_hash(text),
                    units=[[division, chapter, row['unit']] for row in rows])
                chapters.append(dict(division=division, chapter=chapter, path=f'tex/{division}/{chapter}.tex',
                    characters=sum(len(r['ot']) + len(r['nt']) + len(r.get('cuneiform', '')) for r in rows), units=len(rows),
                    estimated_lines=5+sum(4+max(math.ceil(len(r['nt'])/40),
                        math.ceil(len(r['ot'])/(17 if book.get('language','').startswith('zh') else 35))+
                        math.ceil(len(r.get('cuneiform',''))/18)) for r in rows)))
            devanagari = ''.join(f"{label}:{r['unit']}\t{r['ot_devanagari']}\n" for r in rows if r.get('ot_devanagari'))
            if devanagari:
                write(staging / 'ot-devanagari' / division / (chapter + '.md'), devanagari)
        inputs = ''.join('\\input{' + str(p.relative_to(staging)) + '}\n'
                         for p in sorted((staging / 'tex').rglob('*.tex')))
        write(staging / 'content.tex', inputs or '% No chapters with verified bilingual alignment yet.\n')
        # Volume boundaries always fall between source chapters. A fixed input
        # budget keeps plans deterministic; actual page limits are checked again
        # after typesetting. All providers use the identical volume content.
        total = sum(c['characters'] for c in chapters)
        character_count = max(1,math.ceil(total/book.get('volume_characters',700000)))
        layout_count = max(1,math.ceil(sum(c['estimated_lines'] for c in chapters)/(45*book.get('volume_page_budget',430))))
        count = min(len(chapters), max(character_count,layout_count))
        weights = [c['estimated_lines'] if layout_count>character_count else c['characters'] for c in chapters]
        weight_total = sum(weights)
        cumulative = [0]
        for weight in weights:
            cumulative.append(cumulative[-1]+weight)
        cuts = [0]
        for number in range(1,count):
            choices = range(cuts[-1]+1,len(chapters)-(count-number)+1)
            cuts.append(min(choices,key=lambda i:abs(cumulative[i]-weight_total*number/count)))
        cuts.append(len(chapters))
        volumes = [chapters[a:b] for a,b in zip(cuts,cuts[1:]) if a<b]
        volume_plan = []
        for number, contents in enumerate(volumes, 1):
            path = f'volumes/{number:02}.tex'
            write(staging / path, ''.join('\\input{' + c['path'] + '}\n' for c in contents))
            volume_plan.append(dict(number=number, content=path, chapters=contents,
                title=('Volume ' + str(number)) if len(volumes) > 1 else '',
                estimated_pages=math.ceil(sum(c['estimated_lines'] for c in contents)/45)))
        write(staging / 'volumes.json', volume_plan)
        # Render the authoritative corpus first. Its exact body can recover
        # stale checksums without ever discarding a source edit or a comment.
        authored = comments(directory, expected=editable, allow_missing=True)
        from verses import parse
        for relative, entry in editable.items():
            path = staging / relative
            text = read_text(path)
            parts, cursor = [], 0
            for unit, args in zip(entry['units'], parse(text)):
                note = authored.pop(tuple(unit), '\n\n')
                left, right = args[-1]
                parts.extend((text[cursor:left], note))
                cursor = right
            parts.append(text[cursor:])
            write(path, ''.join(parts))
        if authored:
            raise ValueError('Regrouping would orphan authored commentary; reconcile its source units before normalizing')
        write(staging / 'editable-tex.json', editable)
        import io
        review = io.StringIO()
        fields = ('division','chapter','unit','label','alignment','alignment_score','source_segments','translation_segments','source_references','source_subspan','pairing_status','previous_units','source_translations','original_excerpt','english_excerpt','review_notes')
        table = csv.DictWriter(review,fieldnames=fields,lineterminator='\n')
        table.writeheader()
        for row in records:
            if row.get('pairing_status') or row.get('boundary_review') or 'English translation absent at this source line' in (row.get('nt') or ''):
                entry = {key:row.get(key,'') for key in fields}
                entry = {key:json.dumps(value,ensure_ascii=False,separators=(',',':')) if isinstance(value,(list,dict)) else value for key,value in entry.items()}
                entry.update(original_excerpt=row['ot'] if row.get('pairing_status') else row['ot'][:180],
                             english_excerpt=(row.get('nt') or '') if row.get('pairing_status') else (row.get('nt') or '')[:220])
                table.writerow(entry)
        write(staging / 'alignment-review.csv', review.getvalue())
        # Check the expected layout before any changes. Do not overwrite hand edits.
        previous = read_json(directory / 'generated.json', {})
        allowed_edits = read_json(directory / 'editable-tex.json', {})
        for relative, checksum in previous.items():
            path = directory / relative
            allowed = allowed_edits.get(relative)
            exact = (data_exists(path) and data_exists(staging / relative) and
                     read_bytes(path) == read_bytes(staging / relative))
            recovered_index = (relative == 'editable-tex.json' and
                {k:v['units'] for k,v in allowed_edits.items()} == {k:v['units'] for k,v in editable.items()})
            if data_exists(path) and digest(path) != checksum and not exact and not recovered_index and not (allowed and body_hash(read_text(path)) == allowed['body_sha256']):
                raise ValueError(edited_file_message(directory, relative))
        new = {}
        for path in staging.rglob('*'):
            if data_exists(path):
                relative = str(logical_path(path).relative_to(staging))
                destination = directory / relative
                if data_exists(destination) and relative not in previous and read_bytes(destination) != read_bytes(path):
                    initial_index = relative == 'content.tex' and read_text(destination) == '% No chapters with verified bilingual alignment yet.\n'
                    if not initial_index:
                        raise ValueError(f'Unmanaged file would be overwritten: {relative}')
                new[relative] = digest(path)
        # A crash halfway through replacement must never leave a valid-looking
        # readiness marker referring to a mixture of old and new chapters.
        (directory / 'normalized-corpus.sha256').unlink(missing_ok=True)
        for relative in previous:
            if relative not in new:
                stored_path(directory / relative).unlink(missing_ok=True)
        for relative in new:
            destination = directory / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            source = stored_path(staging / relative)
            target = destination.with_name(destination.name + '.gz') if source.suffix == '.gz' else destination
            os.replace(source, target)
            if target != destination:
                destination.unlink(missing_ok=True)
        write(directory / 'generated.json', new)
    write(directory / 'corpus.json', corpus)
    write(directory / 'normalized-corpus.sha256', digest(directory / 'corpus.json') + '\n')
    write(directory / 'normalized-recipe.sha256', normalization_recipe(book) + '\n')
    return len(records)


def acquire_local(book):
    directory = HERE / book['id']
    if book.get('source_adapter') == 'confucian':
        from confucian import acquire
        return acquire(book)
    from editions import available, acquire
    if available(book):
        return acquire(book)
    if book['slug'] == 'gilgamesh':
        return gilgamesh(book, directory / 'sources/gilgamesh-rendered.md')
    if book['slug'] == 'dream-of-the-red-chamber':
        return dream(book, [directory / 'sources' / name for name in ('dream-chinese.txt', 'dream-joly-1.txt', 'dream-joly-2.txt')])
    if book['slug'] in ('art-of-war', 'aeneid'):
        candidates = ('sources/art-of-war-chinese.txt', 'sources/art-of-war-giles.txt') if book['slug'] == 'art-of-war' else ('sources/aeneid-latin.md', 'sources/aeneid-dryden.txt')
        return independent_chapters(book, *(directory / p for p in candidates))
    if book['civilization'] == 'greece':
        prefix = book['cts']
        paths = [directory / 'sources' / (prefix + '.' + edition + '.xml') for edition in ('perseus-grc2', 'perseus-eng3')]
        if not all(data_exists(p) for p in paths):
            base = directory / 'src/canonical-greekLit/data/tlg0012' / prefix.split('.')[1]
            paths = [base / (prefix + '.' + edition + '.xml') for edition in ('perseus-grc2', 'perseus-eng3')]
        return greek(book, *paths)
    choices = {
        'enuma-elish': ('enuma', ['src/cuneiform-text-corpus/src/enuma-elish.html', 'sources/enuma-elish.html']),
        'i-ching': ('iching_complete', ['sources/i-ching-chinese.txt']),
        'beowulf': ('beowulf', ['sources/beowulf-klaeber.md']),
        'bhagavad-gita': ('gita', ['sources/bhagavad_gita_complete.json', 'src/BhagavadGita-Dataset/data/processed/bhagavad_gita_complete.json',
            'src/BhagavadGita-Dataset/data/processed/bhagavad_gita_clean.json', 'sources/bhagavad_gita.projection.json']),
    }
    if book['slug'] not in choices:
        raise ValueError('This source needs edition-specific extraction/concordance; see README.md. Import reviewed records with --corpus FILE')
    adapter, candidates = choices[book['slug']]
    path = next((directory / p for p in candidates if data_exists(directory / p)), None)
    if path is None:
        raise ValueError('Source data unavailable; run make fetch when GitHub shell access is available')
    supplement = directory / 'sources/gita-supplement.json'
    inputs = [path]
    if adapter == 'gita' and data_exists(supplement):
        rows, complete, note = gita(path, supplement)
        inputs.append(supplement)
    else:
        rows, complete, note = globals()[adapter](path)
    return dict(schema=1, book=book['id'], complete=complete, note=note,
                sources=[{'path':str(p.relative_to(directory)), 'sha256':digest(p)} for p in inputs], records=rows)


def status(book):
    directory = HERE / book['id']
    corpus = read_json(directory / 'corpus.json', {})
    source = read_json(directory / 'source-state.json', {})
    rows = corpus.get('records', [])
    paired = sum(bool(r.get('nt') and r.get('alignment')) and r.get('pairing_status') != 'unmatched' for r in rows)
    return dict(book=book['id'], clone=source.get('status', 'pending'), complete=corpus.get('complete', False),
                units=len(rows), paired=paired, english_chapters=len(corpus.get('english', [])),
                chapters=len({(r['division'], r['chapter']) for r in rows}))


def readme(book):
    directory = HERE / book['id']
    summary = status(book)
    source = read_json(directory / 'source-state.json', {})
    corpus = read_json(directory / 'corpus.json', {})
    text = '# ' + book['title'] + '\n\n'
    text += '- 🟢 Edition directories, shared PDF/EPUB/print tools, front cover and publication wraps configured.\n'
    if book.get('source_description'):
        text += '- 🟢 Sources: ' + book['source_description'] + '\n'
    else:
        text += f"- {'🟢' if summary['clone']=='cloned' else '🔴'} Requested repository: [{book['repo']}](https://github.com/{book['repo']}) in `src/{book['repo'].split('/')[-1]}`. "
        text += ('Commit `' + source['commit'] + '`.\n') if source.get('commit') else clean(source.get('error','Acquisition pending')) + '.\n'
    repositories=read_json(directory/'sources/repositories.json',[])
    for repo in repositories:
        if repo['url'].removesuffix('.git') != 'https://github.com/'+book['repo']:
            text += (f"- 🟢 Additional source: `{repo['path']}`, commit `{repo['commit']}`.\n" if repo.get('status','cloned')=='cloned'
                     else f"- 🔴 Additional source: `{repo['path']}`: {clean(repo.get('error','not acquired'))}. Retry `make fetch`.\n")
    text += '- 🟢 Structure: ' + book['structure'] + '.\n'
    text += f"- {'🟢' if summary['units'] else '⚪'} Text: {summary['units']:,} editorial passages, {summary['paired']:,} paired passages, {summary['chapters']:,} chapters/sections.\n"
    if corpus.get('note'):text += '- 🟢 Import: ' + corpus['note'] + '\n'
    if corpus.get('script_note'):text += '- 🟢 Script: ' + corpus['script_note'] + ' Unmapped source marks retain a Devanagari fallback glyph.\n'
    volumes=read_json(directory/'volumes.json',[])
    if volumes:text += f"- 🟢 TeX: `\\Verse` blocks; {len(volumes)} deterministic print volume(s), split only between chapters; see `volumes.json.gz`.\n"
    report=read_json(directory/'build-report.json',{})
    current=bool(report and data_exists(directory/'corpus.json') and report.get('edition_sha256')==edition_identity(book))
    stages=report.get('stages',{}) if current else {}
    for names,description in [(['pdf','pdf-bw'],'Reading PDFs'),(['ebook','ebook-bw'],'EPUBs (EPUBCheck)'),(['kdp','kdp-hardcover'],'KDP monochrome paperback and color hardcover'),(['lulu','lulu-hardcover'],'Lulu monochrome paperback and color hardcover')]:
        passed=[name for name in names if stages.get(name,{}).get('status')=='passed']
        failed=[name for name in names if stages.get(name,{}).get('status')=='failed']
        mark='🟢' if len(passed)==len(names) else '🔴' if failed else '⚪'
        text += f"- {mark} {description}: {len(passed)}/{len(names)} validated build targets.\n"
        for name in failed:text += '- 🔴 `' + name + '`: ' + clean(stages[name]['error']) + ' Retry after correcting the reported input or layout issue.\n'
    if not current and report:text += '- ⚪ Earlier artifacts belong to the previous text/layout. Current sources have not been rebuilt; run an explicit artifact target when a build is wanted.\n'
    editorial=corpus.get('editorial') or corpus.get('editorial_review')
    if editorial:
        stats=editorial.get('after',{})
        text += f"- 🟢 Passage review: mean {stats.get('mean_words','?')} English words; original source references retained separately from automatic chapter-local verse numbers.\n"
    text += '- 🟢 Shared We-style verse columns: English left, original right; black text with red commentary. Monochrome uses slanted English and upright black commentary.\n'
    text += '- 🟢 The final TeX argument is editable commentary; normalization preserves it and EPUB reads it. Empty slots contain two newlines.\n'
    draft=sum(bool(r.get('boundary_review')) for r in corpus.get('records',[]))
    pairing=corpus.get('pairing_review')
    if pairing:
        counts=pairing['counts']
        text += (f"- 🟢 Source review: all {pairing['previous_verses']:,} previous verses compared; {pairing['changed_references']:,} source windows corrected. "
                 f"Saved passage boundaries replay without a model. Full English, source translations and decisions are in `alignment-review.csv.gz`.\n")
        text += (f"- ⚪ Correspondence: {counts.get('parallel',0):,} parallel passages, {counts.get('adapted',0):,} adaptations, "
                 f"{counts.get('partial',0):,} partial correspondences and {counts.get('unmatched',0):,} unverified counterparts. "
                 "Unverified English retains an explicit original-language gap.\n")
    elif draft:text += f"- ⚪ Editorial review: {draft:,} draft passage boundaries. Similarity scores are diagnostics, not measured accuracy. See `alignment-review.csv.gz`.\n"
    if book['slug'] in ('ramayana','mahabharata','dream-of-the-red-chamber'):text += '- ⚪ OCR and the upstream passage alignment need human proofreading; draft status does not omit the work.\n'
    if book['civilization']=='babylon':
        signs=sum(bool(r.get('cuneiform')) for r in corpus.get('records',[]))
        missing=sum('English translation absent at this source line' in r.get('nt','') for r in corpus.get('records',[]))
        description=book.get('cuneiform_note') or ('source-backed sign renderings from identified Babylonian manuscripts or Sumerian composites; four gray shades preserve sign-level damage, restoration and uncertainty, with transliteration and witness data retained in the corpus and source files'
                     if pairing else 'manuscript-backed sign renderings; normalized Akkadian and source damage marks remain alongside them')
        text += f"- {'🟢' if signs else '⚪'} Cuneiform: {signs:,} {description}.\n"
        if missing:text += f'- ⚪ {missing} source lines have no English in eBL; they carry an explicit gap notice. No translation was invented.\n'
    text += '- ⚪ Final visual proof, translation/boundary corrections, and comparison with the publisher’s current cover template remain editorial release work. Local build validation does not upload anything.\n\n'
    text += 'English: [' + book['english']['translator'] + '](' + book['english']['url'] + ').\n\n'
    text += 'From this directory: `make suite` builds the package; `make pdf`, `make ebook`, `make kdp`, `make lulu`, `make kdp-hardcover`, and `make lulu-hardcover` build individual formats. Reading PDF/EPUB accept `-bw`; paperbacks always use monochrome and hardcovers always use color. Legacy print `-bw` aliases follow the binding. `make` alone shows help. See [the shared guide](../README.md).\n'
    begin, end = '<!-- logos:status:start -->', '<!-- logos:status:end -->'
    report = begin + '\n' + text.rstrip() + '\n' + end
    path = directory / 'README.md'
    existing = read_text(path) if data_exists(path) else ''
    if begin in existing and end in existing:
        start, finish = existing.index(begin), existing.index(end) + len(end)
        text = existing[:start] + report + existing[finish:]
    else:
        # Keep human-written notes outside the generated status region.
        text = existing.rstrip() + ('\n\n' if existing else '') + report + '\n'
    write(path, text)
