"""George's printed stanzas and a traceable, restored cuneiform reading.

The English concordance is frozen data. Import never changes its boundaries,
runs an alignment model, fetches a source, or builds a book.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import copy
import re
import unicodedata

from gilgamesh import flatten, plain, sign_key, simple_words
from storage import data_glob, digest, read_json


def label(value):
    return value.replace("'", '′').replace('-', '–')


def form(value):
    """Compare spelling forms, allowing the sources' vowel/ḫ conventions."""
    value = unicodedata.normalize('NFC', value.lower().replace('ḫ', 'h'))
    value = value.translate(str.maketrans('āâáàēêéèīîíìōôóòūûúù', 'aaaaeeeeiiiioooouuuu'))
    # š/s, ṣ/s and ṭ/t distinguish consonants; decomposing all diacritics
    # would silently borrow spellings of different words.
    return ''.join(c for c in value if c.isalpha())


def erech_lines(directory):
    lines = {}
    for path in data_glob(directory / 'sources/erech', 'p*.json'):
        for passage in read_json(path).values():
            starts = passage['lineStarts'] + [len(passage['words'])]
            for index, number in enumerate(passage['lineLabels']):
                key = f"SB|{passage['chapter']}|{label(number)}"
                if key in lines:
                    raise ValueError('Duplicate Erech line: ' + key)
                lines[key] = dict(words=passage['words'][starts[index]:starts[index+1]],
                    source=dict(path=str(path.relative_to(directory)), passage=passage['id'],
                                word_offset=starts[index], source_line=key))
    return lines


def encoded_word(word):
    return bool(word.get('normalized') and word.get('signs') and all(
        all(0x12000 <= ord(c) <= 0x1254f for c in s['glyph']) for s in word['signs']))


def spellings(signs, erech, values):
    bank = defaultdict(list)
    for line in signs['lines'].values():
        for variant in line['variants']:
            for manuscript in variant['manuscripts']:
                for word in manuscript['words']:
                    if encoded_word(word):
                        bank[form(word['normalized'])].append(word)
    for key, line in erech.items():
        for word in line['words']:
            if word.get('wc'):
                candidate = erech_word(word, line['source'], values, key)
                bank[form(word['tr'])].append(candidate)
    return bank


def erech_word(word, source, values, key):
    atf = next((s[1] for s in word.get('spell', []) if s[0] == word['wc']['ms']), None)
    signs = []
    for token in word['wc']['cun'].split():
        match = re.fullmatch(r'([odbx])([01])(.+)', token)
        if not match:
            raise ValueError('Unrecognized Erech sign token: ' + token)
        preservation, role, reading = match.groups()
        glyph = values.get(sign_key(reading))
        if not glyph or not all(0x12000 <= ord(c) <= 0x1254f for c in glyph):
            raise ValueError(f'Unencoded Erech reading at {key}: {reading}')
        if preservation == 'x':
            raise ValueError(f'Unread sign selected as a word spelling at {key}')
        state, physical = {'o': ('intact', 'preserved'), 'd': ('damaged', 'damaged'),
                           'b': ('restored', 'missing')}[preservation]
        signs.append(dict(glyph=glyph, reading=reading, state=state, condition=physical,
            role='Determinative' if role == '1' else None,
            encoding_missing=False, unidentified=False, uncertain=None, supplied=False))
    if atf:
        readings = [s for w in simple_words(atf, values) for s in w['signs']]
        if len(readings) == len(signs) and all(
                sign_key(a['reading'].strip('?!#')) == sign_key(b['reading'])
                for a, b in zip(readings, signs)):
            for reading, sign in zip(readings, signs):
                sign['uncertain'] = reading['uncertain']
                if (reading['uncertain'] and sign['condition'] == 'damaged' and
                        reading['condition'] == 'preserved' and '#' not in reading['atf']):
                    sign['condition'] = 'preserved'
                if reading['uncertain'] and sign['state'] == 'intact':
                    sign['state'] = 'damaged'
    return dict(normalized=word['tr'], lemma=[word['ref']], reading=word.get('display'),
        atf=atf,
        source=dict(source, witness=word['wc']['ms']), signs=signs)


def restored_word(normalized, lemma, source, bank, inferences, values):
    candidates = bank.get(form(normalized), [])
    if candidates:
        def quality(word):
            counts = Counter(s['state'] for s in word['signs'])
            return counts['unknown'], counts['restored'], counts['damaged'], len(word['signs'])
        word = copy.deepcopy(min(candidates, key=quality))
        evidence = dict(method='parallel-form', normalized=word['normalized'],
                        source=word['source'], atf=word.get('atf'))
    else:
        atf = inferences.get(normalized)
        if not atf:
            raise ValueError('A supplied spelling needs an explicit editorial decision: ' + normalized)
        parsed = simple_words(atf, values)
        word = dict(atf=atf, reading=atf, signs=[s for w in parsed for s in w['signs']])
        evidence = dict(method='editorial-syllabic-spelling', path='sources/inferred-spellings.json',
                        normalized=normalized, atf=atf)
    if not word['signs'] or any(not all(0x12000 <= ord(c) <= 0x1254f for c in s['glyph'])
                                for s in word['signs']):
        raise ValueError('Supplied spelling is not fully encoded: ' + normalized)
    for sign in word['signs']:
        sign.update(state='restored', condition='missing', supplied=True, uncertain=True,
                    encoding_missing=False, unidentified=False)
    word.update(normalized=normalized, lemma=lemma, source=source, restoration=evidence)
    return word


def line_words(key, erech, signs, bank, inferences, values):
    if key in erech:
        result = []
        entry = erech[key]
        for index, word in enumerate(entry['words']):
            # A gap with no reconstructed word supplied no English to translate.
            # Keep the clay evidence in the frozen source, not as fake letters.
            if word['ref'] in ('lacuna', 'illegible') or not re.search(r'[^.\s…]', word['tr']):
                continue
            source = dict(entry['source'], word_index=index)
            if word.get('wc'):
                item = erech_word(word, source, values, key)
            else:
                item = restored_word(word['tr'], [word['ref']], source, bank, inferences, values)
            result.append(item)
        return result
    result = []
    for word in signs['lines'][key]['composite_words']:
        word = copy.deepcopy(word)
        if not encoded_word(word):
            word = restored_word(word['normalized'], word.get('lemma', []),
                dict(source_line=key, path='sources/signs.json'), bank, inferences, values)
        result.append(word)
    return result


def acquire(book):
    from pipeline import HERE, clean
    directory = HERE / book['id']
    concordance = read_json(directory / 'sources/george-stanzas.json')
    if digest(directory / concordance['source']) != concordance['pdf_sha256']:
        raise ValueError('The supplied PDF changed; review its English and stanza concordance before importing')
    signs = read_json(directory / 'sources/signs.json')
    values = read_json(directory / 'sources/george-sign-values.json')['values']
    inferences = read_json(directory / 'sources/inferred-spellings.json')['forms']
    erech = erech_lines(directory)
    bank = spellings(signs, erech, values)
    cache = {}
    records, units = [], Counter()
    for stanza in concordance['stanzas']:
        chapter = stanza['chapter']
        units[chapter] += 1
        line_signs, originals, restorations, source_translations = [], [], [], []
        for key in stanza['source_line_ids']:
            if key not in cache:
                cache[key] = line_words(key, erech, signs, bank, inferences, values)
            words = copy.deepcopy(cache[key])
            if not words:
                continue
            line_signs.append(flatten(dict(words=words)))
            originals.append(' '.join(w['normalized'] for w in words))
            restorations.extend(dict(source_line=key, word=w['normalized'], **w['restoration'])
                                for w in words if w.get('restoration'))
            line = signs['lines'].get(key, {})
            source_translations.extend(plain(t['parts']) for t in line.get('translations', [])
                                       if t['language'] == 'en')
        for addition in stanza.get('supplied_lines', []):
            words = [restored_word(w, [], dict(source_line=addition['id'],
                path='sources/george-stanzas.json'), bank, inferences, values)
                for w in addition['normalized']]
            line_signs.append(flatten(dict(words=words)))
            originals.append(' '.join(addition['normalized']))
            restorations.extend(dict(source_line=addition['id'], word=w['normalized'],
                                     **w['restoration']) for w in words)
        if not line_signs:
            raise ValueError('Stanza has no recoverable or supplied original: ' + stanza['id'])
        all_signs = []
        for part in line_signs:
            if all_signs:
                all_signs.append(dict(glyph=' ', state='space'))
            all_signs.extend(part)
        records.append(dict(division='01-gilgamesh', chapter=f'{chapter:02}',
            unit=str(units[chapter]), nt=clean(' '.join(stanza['nt_lines'])),
            nt_lines=stanza['nt_lines'], ot=clean(' '.join(originals)), ot_lines=originals,
            language='akk-Latn', cuneiform=''.join(s['glyph'] for s in all_signs),
            cuneiform_signs=all_signs, cuneiform_line_signs=line_signs,
            alignment='George-PDF-stanza-concordance', reference_kind='printed-stanza',
            source_line_ids=stanza['source_line_ids'],
            source_references=[dict(family=k.split('|')[0], tablet=int(k.split('|')[1]),
                                    line=k.split('|')[2]) for k in stanza['source_line_ids']],
            pdf=stanza['pdf'], pdf_stanza_id=stanza['id'],
            restorations=restorations, source_translations=source_translations,
            review_notes=stanza.get('notes', ''),
            pairing_status='partial' if stanza.get('note_kind') == 'reading-difference' else 'parallel'))
    inputs = [directory / 'sources' / name for name in ('george-stanzas.json',
        'george-gilgamesh.pdf', 'signs.json', 'george-sign-values.json', 'inferred-spellings.json')]
    inputs += data_glob(directory / 'sources/erech', 'p*.json')
    return dict(schema=1, book=book['id'], complete=True, preserve_source_boundaries=True,
        records=records, sources=[dict(path=str(p.relative_to(directory)), sha256=digest(p))
                                  for p in inputs],
        edition=dict(translator='Andrew George', source='sources/george-gilgamesh.pdf'),
        publication_review=dict(ready=False, reading_differences=[dict(
            chapter=r['chapter'], unit=r['unit'], pdf_stanza_id=r['pdf_stanza_id'],
            note=r['review_notes']) for r in records if r['pairing_status'] == 'partial'],
            reason='Older readings in the supplied translation differ from the current '
                   'Erech/eBL reconstruction. These require collation with the older score '
                   'before the edition can be certified as an exact bilingual counterpart. '
                   'No typeset proof has been built or inspected.'),
        note='English follows the supplied Andrew George PDF, retaining its printed stanza '
             'boundaries and poetic lines. Only Standard Babylonian text and its Akkadian '
             'Tablet XII appendix are included. Restored and inferred spellings use the '
             'palest gray; every supplied spelling retains its evidence. Untranslated '
             'lacunae supply no invented words. No book has been built.')
