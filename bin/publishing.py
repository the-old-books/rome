"""Local PDF/print/EPUB production, invoked only by explicit build commands."""
from __future__ import annotations

import datetime
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from itertools import product
import uuid
import xml.etree.ElementTree as ET
import zipfile

from storage import compress_file, data_exists, read_bytes, read_text, stored_path

from pipeline import HERE, ROOT, read_json, validate, write, digest, check_generated, edition_identity, export, NormalizationRequired

sys.path.insert(0, str(ROOT / 'bin'))
from kdp_cover_geometry import geometry as kdp_geometry, tex_dimensions
from lulu_cover_geometry import geometry as lulu_geometry

TRIMS = {'7x10': (7, 10), '8.25x11': (8.25, 11)}


def ready(book, allow_partial=False, release=False, repair=True):
    directory = HERE / book['id']
    corpus = read_json(directory / 'corpus.json', {})
    validate(corpus, require_ready=True, allow_partial=allow_partial and not release)
    try:
        check_generated(book)
    except NormalizationRequired as error:
        if not repair:
            raise
        print(f"{book['id']}: {error}; refreshing generated text from the corpus", flush=True)
        export(book, corpus)
        check_generated(book)
    return read_json(directory / 'corpus.json')


def run(args, cwd, env=None, stdout=None):
    args = [str(x) for x in args]
    print(f'run ({cwd}): {shlex.join(args)}', flush=True)
    started = time.monotonic()
    stopped = threading.Event()
    def heartbeat():
        while not stopped.wait(30):
            print(f'{args[0]}: still running ({time.monotonic()-started:.0f}s)', flush=True)
    monitor = threading.Thread(target=heartbeat, daemon=True)
    monitor.start()
    try:
        result = subprocess.run(args, cwd=cwd, env=env, stdout=stdout,
                                stderr=subprocess.STDOUT if stdout is not None else None)
        if result.returncode:
            raise subprocess.CalledProcessError(result.returncode, args)
        print(f'{args[0]}: finished in {time.monotonic()-started:.1f}s', flush=True)
        return result
    finally:
        stopped.set()
        monitor.join()


def latex_base(book, legacy=False):
    directory=HERE/book['id']
    names=['book.tex','edition.tex','master.tex','cover.tex','preface.tex','afterword.tex']
    if legacy:names=['generated.json','corpus.json']+names
    inputs=[directory/name for name in names]
    inputs += sorted(path for path in (directory/'preface').rglob('*') if path.is_file())
    if not legacy:
        inputs += [directory/name for name in sorted(read_json(directory/'generated.json',{})) if name.endswith('.tex')]
    inputs += sorted((HERE/'bin/shared').glob('*.tex'))+sorted((HERE/'bin/fonts').glob('*tf'))+[ROOT/'ld-logo.tex']
    inputs += sorted((HERE/'bin/shared').glob('*.lua'))
    inputs.append(Path(__file__))
    engine = shutil.which('lualatex')
    engine_state = ''
    if engine:
        path = Path(engine).resolve()
        stat = path.stat()
        engine_state = f'{path}:{stat.st_size}:{stat.st_mtime_ns}'
    return engine_state + ''.join(digest(path) for path in inputs if data_exists(path))


def recorded_inputs(work, directory):
    """TeX's recorder catches nested inputs, installed fonts and packages."""
    inputs = {}
    recorder = work / 'output.fls'
    if data_exists(recorder):
        for line in read_text(recorder).splitlines():
            if line.startswith('INPUT '):
                path = (directory / line[6:]).resolve()
                if path.is_file() and not path.is_relative_to(work) and not path.is_relative_to(HERE / '.cache'):
                    inputs[str(path)] = digest(path)
    return inputs


def inputs_current(work):
    try:
        captured = read_json(work / 'inputs.json')
        return isinstance(captured, dict) and all(data_exists(path) and digest(path) == checksum
                                                for path, checksum in captured.items())
    except (ValueError, OSError, EOFError):
        return False


def latex(book, source, work, prefix=''):
    directory = HERE / book['id']
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    cache = HERE / '.cache/texmf-var'
    cache.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, 'TEXMFVAR': str(cache)}
    base=latex_base(book)
    dimensions = re.search(r'\\def\\CoverDimensionsFile\{([^}]+)\}', prefix)
    dimension_hash=digest(Path(dimensions[1])) if dimensions else ''
    identity = hashlib.sha256((prefix+source+base+dimension_hash).encode()).hexdigest()
    stamp = work / 'identity.txt'
    checksum=work/'output.sha256'
    try:
        cached = (data_exists(stamp) and data_exists(work / 'output.pdf') and read_text(stamp) == identity and
                  data_exists(checksum) and read_text(checksum).strip() == digest(work / 'output.pdf') and inputs_current(work))
    except (ValueError, OSError, EOFError):
        cached = False
    if cached:
        print(f"{book['id']}: reuse verified TeX render {work / 'output.pdf'}", flush=True)
        return work/'output.pdf'
    if data_exists(work / 'output.pdf'):
        print(f"{book['id']}: TeX render cache is stale; rebuilding {work}", flush=True)
    # Covers need two passes for TikZ positions. Interiors request extra passes
    # when bookmarks/cross-references change; stop only once TeX is stable.
    passes = 1 if r'\def\LogosIncludeCover{0}' in prefix else 2
    for path in (stamp, Path(str(stamp) + '.gz')):
        path.unlink(missing_ok=True)
    # Never carry auxiliary files from a different invocation/TeX version.
    for path in work.glob('output.*'):
        if path.is_file():
            path.unlink()
    for number in range(1, 5):
        args = ['lualatex', '-interaction=nonstopmode', '-halt-on-error', '-file-line-error',
             '-recorder', '-output-directory=' + str(work), '-jobname=output',
             prefix + r'\input{' + source + '}']
        print(f"{book['id']}: LuaLaTeX pass {number} (minimum {passes}, limit 4); log: {work / 'engine.txt.gz'}", flush=True)
        try:
            with (work / 'engine.txt').open('w') as output:
                run(args, cwd=directory, env=environment, stdout=output)
        except subprocess.CalledProcessError as error:
            # Read after the stream closes; finally below preserves gzip logs.
            tail = '\n'.join((work / 'engine.txt').read_text(errors='replace').splitlines()[-35:])
            raise ValueError(f'TeX failed (exit {error.returncode}) in {work}; full log: {work / "engine.txt.gz"}\n' + tail) from error
        finally:
            for pattern in ('*.txt', '*.log', '*.fls'):
                for path in work.glob(pattern):
                    compress_file(path)
        log = read_text(work / 'output.log', errors='replace')
        rerun = re.search(r'Rerun to get|Rerun LaTeX|Label\(s\) may have changed|There were undefined references', log, re.I)
        if number >= passes and not rerun:
            break
    else:
        raise ValueError(f'TeX references did not stabilize after 4 passes; inspect {work / "output.log.gz"}')
    log = read_text(work / 'output.log', errors='replace')
    if 'Missing character:' in log or re.search(r'Overfull \\[hv]box', log):
        details = '\n'.join(line for line in log.splitlines() if 'Missing character:' in line or 'Overfull' in line)
        raise ValueError('Missing glyphs or overfull boxes in ' + str(work / 'output.log.gz') + '\n' + details[:4000])
    run(['qpdf', '--check', work / 'output.pdf'], ROOT)
    write(work / 'inputs.json', recorded_inputs(work, directory))
    write(stamp, identity)
    write(checksum,digest(work/'output.pdf')+'\n')
    return work / 'output.pdf'


def copy_atomic(source, target):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.' + target.name, delete=False) as stream:
        temp = Path(stream.name)
    try:
        shutil.copyfile(source, temp)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def volume_plan(book):
    return read_json(HERE / book['id'] / 'volumes.json', []) or [dict(number=1, content='content.tex', title='')]


def monochrome_pdf(source, target, cover=False):
    """Keep searchable text and semantic grays; chromatic inks become black."""
    if cover:
        run(['gs', '-q', '-dSAFER', '-dBATCH', '-dNOPAUSE', '-sDEVICE=pdfwrite',
             '-sColorConversionStrategy=Gray', '-dProcessColorModel=/DeviceGray',
             '-dAutoRotatePages=/None', '-sOutputFile=' + str(target), source], ROOT)
        return
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ContentStream, FloatObject
    reader = PdfReader(source)
    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        stream = ContentStream(page.get_contents(), writer)
        for index, (operands, operator) in enumerate(stream.operations):
            if operator in (b'rg', b'RG', b'k', b'K', b'g', b'G'):
                # Gilgamesh's preservation shades carry textual evidence.
                # Preserve neutral ink while commentary colors become black.
                values = [float(x) for x in operands]
                if operator.lower() == b'g':
                    gray = values[0]
                elif operator.lower() == b'rg' and len(set(values)) == 1:
                    gray = values[0]
                elif operator.lower() == b'k' and values[:3] == [0,0,0]:
                    gray = 1 - values[3]
                else:
                    gray = 0
                stream.operations[index] = ([FloatObject(gray)], b'G' if operator.isupper() else b'g')
        page.replace_contents(stream)
    writer.add_metadata({k:str(v) for k,v in (reader.metadata or {}).items() if isinstance(v,str)})
    with Path(target).open('wb') as output:
        writer.write(output)
    if pdf_info(source) != pdf_info(target):
        raise ValueError('Monochrome conversion changed pagination or geometry')


def interior(book, volume, trim='7x10', monochrome=False, minimum=0):
    directory = HERE / book['id']
    width, height = TRIMS[trim]
    work = directory / 'build/interiors' / trim / ('bw' if monochrome else 'color') / f"volume-{volume['number']:02}"
    prefix = (rf'\def\LogosWidth{{{width}in}}\def\LogosHeight{{{height}in}}\def\LogosIncludeCover{{0}}'
              + r'\def\LogosContentFile{' + volume['content'] + '}'
              + r'\def\VolumeTitle{' + volume['title'] + '}'
              + rf'\def\LogosMonochrome{{{int(monochrome)}}}')
    if book.get('partial_reading'):
        prefix += r'\def\LogosPartial{1}'
    result = latex(book, 'master.tex', work, prefix)
    pages, _, _ = pdf_info(result)
    target_pages = max(pages, minimum)
    target_pages += target_pages % 2
    if target_pages > pages:
        padded = work / f'padded-{target_pages}.pdf'
        # Notes pages make short works valid hardcovers without stretching type.
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter(clone_from=str(result))
        if minimum > pages:
            notes=latex(book,'../bin/shared/notes.tex',directory/'build/notes'/trim,
                        rf'\def\LogosWidth{{{width}in}}\def\LogosHeight{{{height}in}}\def\LogosIncludeCover{{0}}')
            note_page=PdfReader(notes).pages[0]
            for _ in range(minimum-pages):
                writer.add_page(note_page)
        if len(writer.pages) % 2:
            writer.add_blank_page(width=width*72, height=height*72)
        with padded.open('wb') as stream:
            writer.write(stream)
        result = padded
        print(f"{book['id']}: padded interior from {pages} to {target_pages} physical pages", flush=True)
    if monochrome:
        target = result.with_name(result.stem + '-bw.pdf')
        stamp = target.with_suffix('.sha256')
        source_hash = digest(result)
        expected = source_hash + '\n' + (digest(target) if data_exists(target) else '')
        if not data_exists(target) or not data_exists(stamp) or read_text(stamp).strip() != expected:
            monochrome_pdf(result, target)
            write(stamp, source_hash + '\n' + digest(target) + '\n')
        result = target
    return result


def pdf(book, allow_partial=False, monochrome=False):
    corpus = ready(book, allow_partial)
    directory = HERE / book['id']
    front = cover(book, monochrome)
    volumes = volume_plan(book)
    reading_book={**book,'partial_reading':not corpus['complete']}
    interiors = [interior(reading_book, v, monochrome=monochrome) for v in volumes]
    work = directory / 'build/reading'
    work.mkdir(parents=True, exist_ok=True)
    output = work / ('master-bw.pdf' if monochrome else 'master.pdf')
    from pypdf import PdfWriter
    writer=PdfWriter()
    writer.append(str(front),outline_item='Cover')
    for volume,path in zip(volumes,interiors):
        writer.append(str(path),outline_item=volume['title'] or book['title'],import_outline=True)
    writer.add_metadata({'/Title':book['title']})
    with output.open('wb') as stream:
        writer.write(stream)
    run(['qpdf','--check',output],ROOT)
    copy_atomic(output, directory / output.name)
    print(f"{book['id']}: wrote {directory / output.name}", flush=True)
    for volume, source in zip(volumes, interiors):
        if len(volumes) > 1:
            suffix = '-bw' if monochrome else ''
            copy_atomic(source, directory / 'pdf' / f"{book['slug']}-volume-{volume['number']:02}{suffix}.pdf")


def cover(book, monochrome=False):
    directory = HERE / book['id']
    output = latex(book, 'cover.tex', directory / 'build/front')
    if monochrome:
        target = directory / 'build/front/cover-bw.pdf'
        monochrome_pdf(output, target, cover=True)
        output = target
    copy_atomic(output, directory / ('cover-bw.pdf' if monochrome else 'cover.pdf'))
    print(f"{book['id']}: wrote {directory / ('cover-bw.pdf' if monochrome else 'cover.pdf')}", flush=True)
    return output


def pdf_info(path):
    text = subprocess.check_output(['pdfinfo', str(path)], text=True)
    pages = re.search(r'^Pages:\s+(\d+)', text, re.M)
    dimensions = re.search(r'^Page size:\s+([\d.]+) x ([\d.]+) pts', text, re.M)
    if not pages or not dimensions:
        raise ValueError('Cannot read PDF page count or dimensions: ' + str(path))
    return int(pages[1]), float(dimensions[1]) / 72, float(dimensions[2]) / 72


def print_profile(action):
    if action.endswith('-bw'):
        action = action[:-3]
    match = re.fullmatch(r'(kdp|lulu)(?:-(paperback|hardcover))?(?:-(simplecover))?(?:-(original|vectorized))?(?:-(7x10|8\.25x11))?(?:-(build|vectorize|check))?', action)
    if not match:
        raise ValueError('Print target: kdp|lulu[-paperback|-hardcover][-original|-vectorized][-7x10|-8.25x11][-build|-check]')
    provider, binding, _, processing, trim, stage = match.groups()
    return dict(provider=provider, binding=binding or 'paperback', processing=processing or ('vectorized' if provider == 'kdp' else 'original'),
                trim=trim or '7x10', stage=stage or 'all', monochrome=binding != 'hardcover')


def target_suffixes():
    for provider, binding, style, processing, trim, stage in product(('kdp', 'lulu'),
            ('', 'paperback', 'hardcover'), ('', 'simplecover'), ('', 'original', 'vectorized'),
            ('', '7x10', '8.25x11'), ('', 'build', 'vectorize', 'check')):
        suffix = '-'.join(x for x in (provider, binding, style, processing, trim, stage) if x)
        yield suffix
        yield suffix + '-bw'


def plan(book, action):
    profile = print_profile(action)
    if profile['stage'] == 'build':
        profile['processing'] = 'original'
    elif profile['stage'] == 'vectorize':
        profile['processing'] = 'vectorized'
    volumes = volume_plan(book)
    base = f"{{slug}}-{{kind}}-{profile['binding']}-{profile['trim']}{'-bw' if profile['monochrome'] else ''}-{{processing}}.pdf"
    profile['volumes'] = len(volumes)
    profile['outputs'] = [str(Path(book['id']) / 'pub' / profile['provider'] / base.format(
        slug=book['slug'] + (f"-volume-{volume['number']:02}" if len(volumes) > 1 else ''), kind=kind, processing=processing))
        for volume in volumes
        for processing in (('original', 'vectorized') if profile['processing'] == 'vectorized' else ('original',))
        for kind in ('cover', 'interior')]
    corpus = read_json(HERE / book['id'] / 'corpus.json', {})
    profile['source_complete'] = corpus.get('complete', False)
    profile['text_ready'] = bool(corpus.get('complete') and corpus.get('records') and
                                 all(r.get('nt') and r.get('alignment') for r in corpus['records']))
    return profile


def vectorize(source, target):
    # Same glyph-outline conversion used in the main print pipeline. Work with
    # a temporary output so a failed conversion preserves a previous artifact.
    target.parent.mkdir(parents=True, exist_ok=True)
    recipe = digest(source) + digest(Path(__file__))
    gs = shutil.which('gs')
    if gs:
        path = Path(gs).resolve();stat = path.stat()
        recipe += f'{path}:{stat.st_size}:{stat.st_mtime_ns}'
    cache = HERE / '.cache/outlined' / (hashlib.sha256(recipe.encode()).hexdigest() + '.pdf')
    stamp = cache.with_suffix('.sha256')
    if data_exists(cache) and data_exists(stamp) and read_text(stamp).strip() == digest(cache):
        print(f'reuse verified outlined PDF {cache}', flush=True)
        copy_atomic(cache, target)
        return
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        output = Path(staging) / 'outlined.pdf'
        run(['gs', '-q', '-dSAFER', '-dBATCH', '-dNOPAUSE', '-sDEVICE=pdfwrite',
             '-dNoOutputFonts', '-dCompatibilityLevel=1.3', '-dAutoRotatePages=/None',
             '-dDownsampleColorImages=false', '-dDownsampleGrayImages=false',
             '-dDownsampleMonoImages=false', '-sOutputFile=' + str(output), source], ROOT)
        fonts = subprocess.check_output(['pdffonts', str(output)], text=True).splitlines()
        if len([line for line in fonts[2:] if line.strip()]):
            raise ValueError('Vectorization left font objects in ' + str(output))
        a,b = pdf_info(output),pdf_info(source)
        if a[0] != b[0] or any(abs(x-y) > .001 for x,y in zip(a[1:],b[1:])):
            raise ValueError('Vectorization changed PDF geometry')
        copy_atomic(output, target)
        copy_atomic(output, cache)
        write(stamp, digest(cache) + '\n')


def page_limits(profile):
    if profile['provider'] == 'kdp':
        return (76,550) if profile['binding'] == 'hardcover' else (24,828)
    return (24,800) if profile['binding'] == 'hardcover' else (32,800)


def cover_geometry(profile, pages, width, height):
    paper = 'white' if profile.get('monochrome') else 'premium-color'
    if profile['provider'] == 'lulu':
        return lulu_geometry(pages,width,height,'premium-color',profile['binding'])
    g = kdp_geometry(pages,width,height,paper,profile['binding'])
    if profile['binding'] == 'hardcover' and profile.get('monochrome'):
        delta = pages * (.002252-.002347)
        g['spine'] += delta
        g['width'] += delta
    return g


def check_print(book, profile, output_dir=None):
    directory = HERE / book['id']
    output = Path(output_dir) if output_dir else directory / 'pub' / profile['provider']
    stem = f"{profile.get('slug',book['slug'])}-{{kind}}-{profile['binding']}-{profile['trim']}{'-bw' if profile.get('monochrome') else ''}-{profile['processing']}.pdf"
    interior, cover_path = (output / stem.format(kind=k) for k in ('interior', 'cover'))
    pages, width, height = pdf_info(interior)
    if pages % 2 or any(abs(a - b) > 0.01 for a, b in zip((width, height), TRIMS[profile['trim']])):
        raise ValueError('Interior has an odd page count or wrong trim')
    minimum, maximum = page_limits(profile)
    if not minimum <= pages <= maximum:
        raise ValueError(f"{profile['provider']} {profile['binding']} page count {pages} is outside configured {minimum}..{maximum}; split this work into volumes")
    g = cover_geometry(profile,pages,width,height)
    cover_pages, cw, ch = pdf_info(cover_path)
    if cover_pages != 1 or abs(cw - g['width']) > .01 or abs(ch - g['height']) > .01:
        raise ValueError('Cover wrap does not match the finished interior')
    for path in (interior, cover_path):
        fonts = subprocess.check_output(['pdffonts', str(path)], text=True).splitlines()[2:]
        if profile['processing'] == 'vectorized' and any(line.strip() for line in fonts):
            raise ValueError('Vectorized artifact still contains fonts')
        if profile['processing'] == 'original' and any(re.search(r'\sno\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$', line) for line in fonts):
            raise ValueError('Original PDF contains unembedded fonts')
        run(['qpdf', '--check', path], ROOT)
    return dict(pages=pages, trim=[width, height], geometry=g, checks='page count, trim, wrap, fonts, qpdf',
                remaining='Visual proof, barcode safe area, platform calculator/template and upload review remain.')


def print_book(book, action, plan_only=False, allow_partial=False):
    profile = plan(book, action)
    if plan_only:
        print(json.dumps(profile, indent=2))
        return
    ready(book, allow_partial, release=True, repair=profile['stage'] != 'check')
    # Normalization may have changed the volume plan since plan() was called.
    profile = plan(book, action)
    directory = HERE / book['id']
    output = directory / 'pub' / profile['provider']
    output.mkdir(parents=True, exist_ok=True)
    if profile['stage'] in ('all','build'):
        archive_incompatible_prints(book,profile['provider'])
    volumes = volume_plan(book)
    manifest = []
    for volume in volumes:
        slug = book['slug'] + (f"-volume-{volume['number']:02}" if len(volumes) > 1 else '')
        variant = '-bw' if profile.get('monochrome') else ''
        current = {**profile, 'slug':slug}
        stem = f"{slug}-{{kind}}-{profile['binding']}-{profile['trim']}{variant}-{{processing}}.pdf"
        report_stem = f"{slug}-{profile['binding']}-{profile['trim']}{variant}"
        report_path = output / f"{report_stem}-{profile['processing']}-report.json"
        def checked_report(processing):
            path = output / f"{report_stem}-{processing}-report.json"
            report = read_json(path, {})
            if not report or report.get('edition_sha256') != edition_identity(book):
                raise ValueError('Publication report absent or stale: ' + str(path))
            for name, checksum in report.get('files', {}).items():
                if not data_exists(output/name) or digest(output/name) != checksum:
                    raise ValueError('Publication file changed: ' + name)
            return report
        if profile['stage'] == 'check':
            report = checked_report(profile['processing'])
            check_print(book, current)
            manifest.append(report)
            continue
        if profile['stage'] == 'vectorize':
            try:
                checked_report('original')
            except (ValueError, OSError) as error:
                print(f"{book['id']}: {error}; building original print files before vectorization", flush=True)
                print_book(book, f"{profile['provider']}-{profile['binding']}-original-{profile['trim']}-build")
                checked_report('original')
            for kind in ('interior','cover'):
                vectorize(output/stem.format(kind=kind,processing='original'),output/stem.format(kind=kind,processing='vectorized'))
            report = check_print(book,{**current,'processing':'vectorized'})
            report.update(corpus_sha256=digest(directory/'corpus.json'),edition_sha256=edition_identity(book),volume=volume['number'],title=volume['title'],
                files={p.name:digest(p) for p in output.glob(stem.format(kind='*',processing='vectorized'))})
            write(output/f'{report_stem}-vectorized-report.json',report)
            manifest.append(report)
            continue
        minimum, maximum = page_limits(profile)
        interior_pdf = interior(book, volume, profile['trim'], profile.get('monochrome', False), minimum)
        pages, width, height = pdf_info(interior_pdf)
        if pages > maximum:
            raise ValueError(f"Volume {volume['number']} has {pages} pages (maximum {maximum}); reduce volume_characters in catalog.json and normalize")
        g = cover_geometry(profile, pages, width, height)
        show = int(pages >= (81 if profile['provider'] == 'lulu' else 79))
        safe_spine = max(g['spine']-.125,.01)
        dimensions = tex_dimensions(g,width,height)
        dimensions += f'\\def\\CoverPanelWidthNumber{{{g["panel_width"]}}}\n'
        dimensions += f'\\def\\CoverBaselineNumber{{{g["wrap"]+(g["panel_height"]-height)/2}}}\n'
        dimensions += f'\\def\\CoverShowSpine{{{show}}}\n\\def\\CoverSpineTextWidth{{{safe_spine}in}}\n'
        dimensions += f'\\def\\CoverSpineLogoHeight{{{min(safe_spine/.78125,.6)}in}}\n'
        dimensions += f'\\def\\CoverSpineLogoWidth{{{min(safe_spine,.46875)}in}}\n'
        work = directory/'build/print'/f"{profile['provider']}-{profile['binding']}-{profile['trim']}{variant}"/f"volume-{volume['number']:02}"
        write(work/'dimensions.tex',dimensions)
        prefix = (rf'\def\CoverTrimWidth{{{width}}}\def\CoverTrimHeight{{{height}}}'
                  +r'\def\VolumeTitle{'+volume['title']+'}'
                  +r'\def\CoverDimensionsFile{'+str(work/'dimensions.tex')+'}')
        wrap = latex(book,'../bin/shared/wrap.tex',work/'cover',prefix)
        if profile.get('monochrome'):
            bw = work/'wrap-bw.pdf';monochrome_pdf(wrap,bw,cover=True);wrap=bw
        with tempfile.TemporaryDirectory(dir=work) as staging:
            staging=Path(staging)
            for kind,source in [('interior',interior_pdf),('cover',wrap)]:
                copy_atomic(source,staging/stem.format(kind=kind,processing='original'))
                if profile['processing']=='vectorized':
                    vectorize(source,staging/stem.format(kind=kind,processing='vectorized'))
            reports=[]
            for processing in (['original','vectorized'] if profile['processing']=='vectorized' else ['original']):
                report=check_print(book,{**current,'processing':processing},staging)
                report.update(corpus_sha256=digest(directory/'corpus.json'),edition_sha256=edition_identity(book),title=book['title'],volume=volume['number'],
                    volume_title=volume['title'],chapters=[c['path'] for c in volume.get('chapters',[])],translation=book['english'],
                    profile={**current,'processing':processing},
                    files={p.name:digest(p) for p in staging.glob(stem.format(kind='*',processing=processing))})
                reports.append((processing,report))
            for path in staging.glob('*.pdf'):copy_atomic(path,output/path.name)
        for processing,report in reports:write(output/f'{report_stem}-{processing}-report.json',report)
        manifest.append(reports[-1][1])
        print(f"{book['slug']}: {profile['provider']} {profile['binding']}{variant}, volume {volume['number']}/{len(volumes)}, {pages} pages",flush=True)
    if profile['stage']!='check':
        write(output/f"{book['slug']}-{profile['binding']}-{profile['trim']}{'-bw' if profile.get('monochrome') else ''}-manifest.json",
              dict(book=book['id'],profile=profile,volumes=manifest))


def archive_incompatible_prints(book, provider):
    """On an explicit build, retire prior binding/ink variants reversibly."""
    directory=HERE/book['id']
    for path in (directory/'pub'/provider).glob('*'):
        match=re.search(r'-(paperback|hardcover)-(7x10|8\.25x11)(-bw)?-',path.name)
        if match and data_exists(path) and bool(match[3])!=(match[1]=='paperback'):
            target=directory/'build/superseded'/digest(path)[:12]/path.relative_to(directory)
            target.parent.mkdir(parents=True,exist_ok=True)
            path.replace(target)

def xhtml(title, body, language='en'):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'xml:lang="{language}" lang="{language}"><head><title>{html.escape(title)}</title>'
            '<meta charset="utf-8"/><link rel="stylesheet" href="style.css"/></head><body>' + body + '</body></html>')


def html_symbols(text):
    # Match pipeline.tex's textcircled{R}; FreeSerif lacks U+24C7.
    return text.replace('Ⓡ','<span class="circled" aria-label="circled R">R</span>')


def epub_files(book, corpus, cover_image=None, monochrome=False, commentary=None):
    """EPUB3 content generation; separated from the build for synthetic tests."""
    records = validate(corpus, require_ready=True, allow_partial=True)
    title = book['title'] + ('' if corpus['complete'] else ' — Incomplete source edition')
    identifier = 'urn:uuid:' + str(uuid.uuid5(uuid.NAMESPACE_URL, 'https://logos-demos.invalid/' + book['id'] + ('' if corpus['complete'] else '/partial')))
    files = {'META-INF/container.xml': '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'}
    files['EPUB/style.css'] = '''body{font-family:English,serif;line-height:1.35;margin:5%;color:#000;}
h1,h2{text-align:center;font-weight:normal;}section.verse{margin:1em 0;}
.verse-number{text-align:center;border-top:1px solid #000;border-bottom:1px solid #000;padding:.3em 0;margin:0 0 .5em;}
.parallel{display:table;table-layout:fixed;width:100%;}
.english,.source{display:table-cell;vertical-align:top;width:50%;}
.english{padding-right:.75em;border-right:1px solid #000;}.source{padding-left:.75em;}
p.original{font-family:Original,FallbackDeva,FallbackLatin,serif;font-style:normal;}
p.original,p.translation,p.cuneiform{color:#000;margin:.1em 0;}
p.cuneiform{font-family:Cuneiform,FallbackLatin,serif;font-style:normal;overflow-wrap:break-word;}
.commentary{font-family:English,serif;font-style:normal;color:#820000;margin:.8em 0;}
.circled{display:inline-block;border:1px solid currentColor;border-radius:50%;width:1em;height:1em;line-height:1em;text-align:center;font-size:.85em;}
p{orphans:2;widows:2;}img{max-width:100%;max-height:95vh;}nav ol{list-style:none;}
@media(max-width:32em){.parallel,.english,.source{display:block;width:auto;}.english{border-right:0;padding-right:0;}.source{padding-left:0;margin-top:.65em;}}
'''
    if monochrome:
        files['EPUB/style.css'] += '.translation{font-style:oblique;}.commentary{color:#000;font-style:normal;}\n'
    for state, gray in book.get('sign_gray', {}).items():
        ink = round(gray * 255)
        files['EPUB/style.css'] += f'.sign-{state}{{color:#{ink:02x}{ink:02x}{ink:02x};}}\n'
    if book.get('original_scale'):
        files['EPUB/style.css'] += f"p.original{{font-size:{book['original_scale']:g}em;line-height:1.4;}}\n"
    manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>', '<item id="css" href="style.css" media-type="text/css"/>']
    if book.get('font_license'):
        files['EPUB/font-license.txt']=read_bytes(HERE/book['id']/book['font_license'])
        manifest.append('<item id="font-license" href="font-license.txt" media-type="text/plain"/>')
    spine, links, groups = [], [], {}
    for row in records:
        groups.setdefault((row['division'], row['chapter']), []).append(row)
    if cover_image:
        files['EPUB/cover.jpg'] = cover_image
        files['EPUB/cover.xhtml'] = xhtml(title, '<section epub:type="cover"><img src="cover.jpg" alt="' + html.escape(title, quote=True) + ' cover"/></section>')
        manifest += ['<item id="cover-image" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>', '<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>']
        spine.append('<itemref idref="cover"/>')
    for index, ((division, chapter), rows) in enumerate(sorted(groups.items()), 1):
        chapter_ref = str(int(chapter)) if len({key[0] for key in groups}) == 1 else str(int(division[:2]))+'.'+str(int(chapter))
        heading = ('Prologue' if book.get('slug')=='gilgamesh' and chapter=='00' else
                   (book.get('chapter_label') or ('Tablet' if book.get('civilization')=='babylon' else
                    'Book' if book.get('civilization') in ('greece','rome') else 'Chapter'))+' '+chapter_ref)
        name = f'chapter-{index:04}.xhtml'
        body = '<section epub:type="chapter"><h1>' + html.escape(heading) + '</h1>'
        for number, row in enumerate(sorted(rows, key=lambda r: int(r['unit'].split('-')[0])), 1):
            original = '<br/>'.join(html.escape(line) for line in row.get('ot_lines', [row['ot']]))
            signs = '<p class="cuneiform" lang="akk-Xsux" xml:lang="akk-Xsux">' + html.escape(row['cuneiform']) + '</p>' if row.get('cuneiform') else ''
            if book.get('sign_gray') and row.get('cuneiform_signs'):
                def sign_line(line):
                    return ''.join(' ' if s['state'] == 'space' else
                        f'<span class="sign-{s["state"]}">{html.escape(s["glyph"])}</span>' for s in line)
                signs = '<p class="cuneiform" lang="akk-Xsux" xml:lang="akk-Xsux">' + '<br/>'.join(
                    sign_line(line) for line in row.get('cuneiform_line_signs', [row['cuneiform_signs']])) + '</p>'
            english = '<br/>'.join(html_symbols(html.escape(line)) for line in row.get('nt_lines',[row['nt']]))
            note = (commentary or {}).get((division, chapter, row['unit']), '')
            annotation = '<div class="commentary">' + commentary_html(note, f'v-{row["unit"]}-') + '</div>' if note else ''
            language = row.get('language', book['language'])
            body += (f'<section class="verse" id="v-{row["unit"]}"><p class="verse-number">{html.escape(chapter_ref)}:{number}</p>'
                f'<div class="parallel"><div class="english"><p class="translation" lang="en" xml:lang="en">{english}</p></div>'
                f'<div class="source">{signs}' + ('' if signs and (book.get('slug') == 'gilgamesh' or book.get('cuneiform_only')) else
                f'<p class="original" lang="{language}" xml:lang="{language}">{original}</p>') + f'</div></div>{annotation}</section>')
        files['EPUB/' + name] = xhtml(heading, body + '</section>')
        manifest.append(f'<item id="c{index}" href="{name}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="c{index}"/>')
        links.append(f'<li><a href="{name}">{html.escape(heading)}</a></li>')
    files['EPUB/nav.xhtml'] = xhtml(title, '<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>' + ''.join(links) + '</ol></nav>')
    files['EPUB/package.opf'] = ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="pub-id">{identifier}</dc:identifier><dc:title>{html.escape(title)}</dc:title><dc:language>en</dc:language><dc:language>{book["language"]}</dc:language>'
        '<meta property="dcterms:modified">2000-01-01T00:00:00Z</meta></metadata><manifest>' + ''.join(manifest) + '</manifest><spine>' + ''.join(spine) + '</spine></package>')
    return files


def commentary_html(value, prefix=''):
    """Convert the same editable TeX commentary used by the print interior.

    Pandoc handles prose, emphasis, links, quotes and footnotes; refusing an
    unsupported raw command prevents silently losing an editor's annotation.
    """
    if not value.strip():
        return ''
    # Color/voice wrappers retain their words in an ebook's commentary style.
    from verses import group
    for command in ('aB', 'aC', 'aK', 'cP'):
        pattern = re.compile(r'\\' + command + r'\b(?:\[[^\]]*\])?\s*')
        while (match := pattern.search(value)):
            start, end, after = group(value, match.end())
            value = value[:match.start()] + value[start:end] + value[after:]
    result = subprocess.run(['pandoc', '--from=latex', '--to=html5', '--mathml', '--id-prefix='+prefix],
                            input=value, text=True, capture_output=True, check=True)
    if result.stderr.strip():
        raise ValueError('EPUB commentary conversion: ' + result.stderr.strip())
    return html_symbols(result.stdout)


def write_epub(files, output):
    with zipfile.ZipFile(output, 'w') as archive:
        for name, content in [('mimetype', b'application/epub+zip'), *sorted(files.items())]:
            info = zipfile.ZipInfo(name, date_time=(2000, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED if name == 'mimetype' else zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content)


def original_font(book, text):
    """Embed a static, script-complete subset rather than a variable font/TTC."""
    from fontTools.ttLib import TTFont
    from fontTools import subset
    from fontTools.varLib.instancer import instantiateVariableFont
    if book.get('font_path'):
        path, face = str((HERE/book['id']/book['font_path']).resolve()), 0
    else:
        result = subprocess.check_output(['fc-match', '-f', '%{file}\n%{index}', book['font']], text=True).splitlines()
        path, face = result[0], int(result[1] or '0') & 0xffff
    font = TTFont(path, fontNumber=face, recalcTimestamp=False)
    try:
        cmap = font.getBestCmap()
        missing = sorted({ord(c) for c in text if not c.isspace()} - set(cmap))
        if missing:
            raise ValueError('Original font lacks glyphs: ' + ', '.join(f'U+{c:04X}' for c in missing[:20]))
        options = subset.Options()
        options.layout_features = ['*']
        options.name_IDs = ['*']
        options.name_legacy = True
        options.name_languages = ['*']
        subsetter = subset.Subsetter(options=options)
        subsetter.populate(text=text)
        subsetter.subset(font)
        # Subset first: instantiating a complete CJK variable collection is
        # needlessly expensive even when an edition uses only a few glyphs.
        if 'fvar' in font:
            regular = {'wght':400, 'wdth':100}
            axes = {a.axisTag:min(a.maxValue, max(a.minValue, regular.get(a.axisTag, a.defaultValue)))
                    for a in font['fvar'].axes}
            instantiateVariableFont(font, axes, inplace=True)
        buffer = io.BytesIO()
        font.save(buffer)
        suffix = '.otf' if 'CFF ' in font or 'CFF2' in font else '.ttf'
        return 'original' + suffix, 'font/otf' if suffix == '.otf' else 'font/ttf', buffer.getvalue()
    finally:
        font.close()


def check_epub(path):
    with zipfile.ZipFile(path) as archive:
        if archive.namelist()[0] != 'mimetype' or archive.getinfo('mimetype').compress_type != zipfile.ZIP_STORED or archive.read('mimetype') != b'application/epub+zip':
            raise ValueError('Invalid EPUB mimetype entry')
        for name in archive.namelist():
            if name.endswith(('.xml', '.opf', '.xhtml')):
                ET.fromstring(archive.read(name))
    run(['epubcheck', path], ROOT)


def ebook(book, release=False, allow_partial=False, monochrome=False):
    corpus = ready(book, allow_partial, release)
    directory = HERE / book['id']
    cover_pdf = cover(book,monochrome)
    work = directory / 'build/ebook'
    work.mkdir(parents=True, exist_ok=True)
    run(['pdftocairo', '-jpeg', '-singlefile', '-scale-to', '2560', cover_pdf, work / 'cover'], ROOT)
    files = epub_files(book, corpus, read_bytes(work / 'cover.jpg'), monochrome)
    from fontTools.ttLib import TTFont
    def cmap(spec):
        if spec.get('font_path'):
            path=(HERE/spec['id']/spec['font_path']).resolve();index=0
        else:
            result=subprocess.check_output(['fc-match','-f','%{file}\n%{index}',spec['font']],text=True).splitlines()
            path,index=result[0],int(result[1] or '0') & 0xffff
        with TTFont(path,fontNumber=index) as font:return set(font.getBestCmap())
    def add_font(family,spec,text):
        name,media,data=original_font(spec,text)
        name=family.lower()+Path(name).suffix
        files['EPUB/'+name]=data
        files['EPUB/package.opf']=files['EPUB/package.opf'].replace('</manifest>',f'<item id="font-{family}" href="{name}" media-type="{media}"/></manifest>')
        files['EPUB/style.css']+=f'@font-face{{font-family:{family};src:url("{name}");}}'
    english = (''.join(r['nt'] for r in corpus['records']) + book['title']
               + ''.join(chr(i) for i in range(32,127)) + '↩')
    english=english.replace('Ⓡ','R')
    coverage = cmap({'font':'FreeSerif'})
    add_font('English', {'font':'FreeSerif'}, ''.join(c for c in set(english) if ord(c) in coverage))
    leftovers = {c for c in english if not c.isspace() and ord(c) not in coverage}
    if leftovers:
        if not all(ord(c) in cmap(book) for c in leftovers):
            # Circled R is supported by the same symbol fallback as print.
            symbols = {'font':'DejaVu Sans'}
            supported = {c for c in leftovers if ord(c) in cmap(symbols)}
            if supported:add_font('EnglishSymbols',symbols,''.join(supported));leftovers-=supported
        unsupported = {c for c in leftovers if ord(c) not in cmap(book)}
        if unsupported:raise ValueError('English/commentary font coverage missing: '+repr(sorted(unsupported)))
        files['EPUB/style.css'] += 'body,.commentary{font-family:English,EnglishSymbols,Original,serif;}'
    text=''.join(r['ot'] for r in corpus['records'])+''.join(leftovers);chars=set(text);primary=cmap(book)
    add_font('Original',book,''.join(chars & {chr(c) for c in primary}))
    missing={c for c in chars if not c.isspace() and ord(c) not in primary}
    for family,name in [('FallbackDeva','Noto Serif Devanagari'),('FallbackLatin','FreeSerif')]:
        spec={'font':name};coverage=cmap(spec);used={c for c in missing if ord(c) in coverage}
        if used:add_font(family,spec,''.join(used));missing-=used
    if missing:raise ValueError('EPUB font coverage missing: '+repr(sorted(missing)))
    signs=''.join(r.get('cuneiform','') for r in corpus['records'])
    if signs:
        spec={'id':book['id'],'font_path':'../bin/fonts/NotoSansCuneiform-Regular.ttf'}
        coverage=cmap(spec);used={c for c in signs if ord(c) in coverage}
        add_font('Cuneiform',spec,''.join(used))
        leftovers={c for c in signs if not c.isspace() and ord(c) not in coverage}
        if leftovers:add_font('FallbackLatin',{'font':'FreeSerif'},''.join(leftovers))
    temp = work / (book['slug'] + ('-bw' if monochrome else '') + '.epub')
    write_epub(files, temp)
    check_epub(temp)
    output = directory / 'ebook' / temp.name
    copy_atomic(temp, output)
    print(f"{book['id']}: wrote {output}", flush=True)
    return output


def stage_release(files, output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.publish-', dir=output) as staging:
        for file in files:
            shutil.copyfile(file, Path(staging) / file.name)
        for file in files:
            (Path(staging) / file.name).replace(output / file.name)
            print(f"Staged {output / file.name}", flush=True)


def publish(book, output, include_ebook=True):
    action = 'kdp-paperback-vectorized'
    print_book(book, action)
    files = [HERE / name for name in plan(book, action)['outputs'] if name.endswith('-vectorized.pdf')]
    if include_ebook:
        files.append(ebook(book, release=True))
    stage_release(files, output)


def suite(book):
    """The complete local draft package; no upload or store operation."""
    from pipeline import readme
    directory=HERE/book['id']
    ready(book,release=True)
    report=read_json(directory/'build-report.json',{})
    identity=edition_identity(book)
    if report.get('edition_sha256')!=identity:
        report={'corpus_sha256':digest(directory/'corpus.json'),'edition_sha256':identity,'stages':{}}
    volumes=volume_plan(book)
    for pattern in ('pdf/*.pdf','pub/*/*'):
        for path in directory.glob(pattern):
            match=re.search(r'-volume-(\d+)',path.name)
            if match and (len(volumes)==1 or int(match[1])>len(volumes)) and data_exists(path):
                destination=directory/'build/superseded'/digest(path)[:12]/path.relative_to(directory)
                destination.parent.mkdir(parents=True,exist_ok=True)
                path.replace(destination)
    failures=[]
    jobs=[]
    for monochrome in (False,True):
        suffix='-bw' if monochrome else ''
        jobs += [('pdf'+suffix,lambda monochrome=monochrome:pdf(book,monochrome=monochrome)),
                 ('ebook'+suffix,lambda monochrome=monochrome:ebook(book,monochrome=monochrome))]
    for action in ('kdp','lulu','kdp-hardcover','lulu-hardcover'):
        jobs.append((action,lambda action=action:print_book(book,action)))
    for name,job in jobs:
        print(book['id']+': '+name,flush=True)
        try:
            job();report['stages'][name]={'status':'passed'}
        except (ValueError,OSError,subprocess.SubprocessError) as error:
            report['stages'][name]={'status':'failed','error':str(error)};failures.append(name+': '+str(error))
        write(directory/'build-report.json',report);readme(book)
    report['artifacts']={str(p.relative_to(directory)):{'bytes':p.stat().st_size,'sha256':digest(p)}
                         for pattern in ('*.pdf','pdf/*.pdf','ebook/*.epub','pub/*/*.pdf') for p in directory.glob(pattern)}
    write(directory/'build-report.json',report);readme(book)
    if failures:raise ValueError('\n'.join(failures))
