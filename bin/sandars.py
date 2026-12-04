"""Replay the reviewed Sandars concordance without guessing new alignments.

Sandars combines recensions, paraphrases, and restores damaged text. An exact
counterpart is not available everywhere. Those limits belong to the text and
remain explicit; they must never be hidden by borrowing nearby cuneiform.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib

from editorial import statistics_for
from pipeline import HERE
from storage import data_exists, digest, read_json
from gilgamesh import flatten


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def source_label(number):
    """Keep the source's line ranges, primes and inserted-line suffixes."""
    if number.get('type') == 'LineNumberRange':
        return source_label(number['start']) + '–' + source_label(number['end'])
    return ((number.get('prefixModifier') or '') +
            str(number.get('number', number.get('value', number.get('type', 'gap')))) +
            ('′' if number.get('hasPrime') else '') + (number.get('suffixModifier') or ''))


def acquire(book):
    directory = HERE / book['id']
    base = directory / 'sources'
    concordance = read_json(base / 'sandars-concordance.json', {})
    if concordance.get('schema') != 2 or concordance.get('book') != book['id']:
        raise ValueError('Restore the reviewed Sandars concordance; automatic matching is disabled')
    source = read_json(base / 'paired-lines.json', {})
    inputs = concordance['sources'] + source.get('sources', [])
    for entry in inputs:
        path = directory / entry['path']
        if (not path.resolve().is_relative_to(directory.resolve()) or
                not data_exists(path) or digest(path) != entry['sha256']):
            raise ValueError('Gilgamesh source changed; reconcile the reviewed concordance: ' + entry['path'])
    lines = source.get('lines', {})
    signs = read_json(base / 'signs.json', {})
    if signs.get('schema') != 1:
        raise ValueError('Restore sources/signs.json.gz or run python3 bin/gilgamesh.py --prepare')
    for entry in signs['sources']:
        path = directory / entry['path']
        if (not path.resolve().is_relative_to(directory.resolve()) or
                not data_exists(path) or digest(path) != entry['sha256']):
            raise ValueError('Gilgamesh sign source changed; reconcile the projection: ' + entry['path'])
    chapters = defaultdict(list)
    records = []
    previous = None
    for entry in concordance['entries']:
        chapter, unit = entry['chapter'], entry['unit']
        if unit != str(len(chapters[chapter]) + 1):
            raise ValueError('Nonconsecutive Sandars verse: ' + chapter + ':' + unit)
        if text_hash(entry['nt']) != entry['english_sha256']:
            raise ValueError('Reviewed Sandars English changed: ' + chapter + ':' + unit)
        keys = entry['lines']
        if len(keys) != len(set(keys)):
            raise ValueError('Repeated source line inside a Sandars verse')
        if previous and previous['chapter'] == chapter and set(previous['lines']) & set(keys):
            raise ValueError('Adjacent Sandars verses share a source line; join or repartition them')
        if entry['pairing_status'] not in ('parallel', 'adapted', 'partial', 'unmatched'):
            raise ValueError('Unknown Sandars pairing status')
        if bool(keys) == (entry['pairing_status'] == 'unmatched'):
            raise ValueError('Unmatched Sandars passage must have no purported source lines')
        if entry['pairing_status'] != 'parallel' and not entry['review_notes']:
            raise ValueError('A Sandars source discrepancy needs an explanation')
        try:
            selected = [lines[key] for key in keys]
        except KeyError as error:
            raise ValueError('Unknown reviewed Gilgamesh source line: ' + str(error)) from error
        for key, line in zip(keys, selected):
            if key != f"{line['family']}|{line['tablet']}|{line['line']}":
                raise ValueError('Gilgamesh source line identity changed: ' + key)
            if not line['ot'].strip():
                raise ValueError('Empty Gilgamesh source line: ' + key)
        languages = sorted({line['language'] for line in selected})
        row = dict(division='01-gilgamesh', chapter=chapter, unit=unit, nt=entry['nt'],
            ot=' '.join(line['ot'] for line in selected) if selected else '[Original-language counterpart not verified.]',
            language=languages[0] if len(languages) == 1 else 'mul-Latn' if languages else 'und',
            source_references=[{k:line[k] for k in ('family', 'tablet', 'line')} for line in selected],
            source_line_ids=keys, previous_units=entry['previous_units'],
            alignment='reviewed-Sandars-composite-concordance', pairing_status=entry['pairing_status'],
            boundary_review=entry['pairing_status'] in ('partial', 'unmatched'),
            review_notes=entry['review_notes'])
        rendered = [line.get('cuneiform', '') for line in selected]
        if any(rendered):
            row['cuneiform_signs'] = []
            for key in keys:
                if row['cuneiform_signs']:
                    row['cuneiform_signs'].append(dict(glyph=' ', state='space'))
                row['cuneiform_signs'].extend(flatten(signs['display'][key]))
            row['cuneiform'] = ''.join(s['glyph'] for s in row['cuneiform_signs'])
            row['cuneiform_witnesses'] = [dict(source=key, witness=line.get('witness'),
                rendering=line.get('rendering', 'Identified manuscript transliteration')) for key, line in zip(keys, selected)]
        translations = {}
        for key, line in zip(keys, selected):
            identity = line.get('translation', key)
            translations[identity] = dict(source=identity,
                scope='paragraph context' if line.get('translation') else 'source line',
                text=source['translations'][identity] if line.get('translation') else line['pivot'])
        row['source_translations'] = list(translations.values())
        records.append(row)
        chapters[chapter].append(entry['nt'])
        previous = entry
    if set(chapters) != set(concordance['chapter_titles']):
        raise ValueError('Sandars section coverage changed')
    for chapter, english in chapters.items():
        if text_hash(''.join(english).replace(' ', '')) != concordance['english_sha256'][chapter]:
            raise ValueError('Sandars chapter English lost or reordered: ' + chapter)
    sources = list({entry['path']:entry for entry in inputs}.values())
    sources.append(dict(path='sources/sandars-concordance.json', sha256=digest(base / 'sandars-concordance.json')))
    sources += [entry for entry in signs['sources'] if entry['path'] not in {s['path'] for s in sources}]
    sources.append(dict(path='sources/signs.json', sha256=digest(base / 'signs.json')))
    counts = Counter(row['pairing_status'] for row in records)
    return dict(schema=1, book=book['id'], complete=True, preserve_source_boundaries=True,
        records=records, sources=sources, chapter_titles=concordance['chapter_titles'],
        english_source=concordance['english_source'], note=concordance['note'],
        english_capture_corrections=concordance['english_capture_corrections'],
        cuneiform_note=signs['note'],
        pairing_review=dict(scope=concordance['review_scope'], previous_verses=concordance['previous_verse_count'],
            changed_references=concordance['reference_corrections'], counts=dict(counts),
            all_counterparts_verified=not (counts['partial'] or counts['unmatched'])),
        editorial=dict(recipe='reviewed-sandars-concordance-v2', after=statistics_for(records),
            conservation='Complete existing English character stream retained, in order, in all eight sections. Source lines are selected explicitly; adjacent fragments sharing a source line are joined.'))
