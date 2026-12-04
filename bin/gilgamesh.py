"""Gilgamesh signs, words and poetic lines from the frozen scholarly captures.

Preparation is explicit. Normal imports only read the resulting projection;
they never fetch a source, infer a translation, or repartition an English verse.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import copy
import csv
import io
from pathlib import Path
import re
import unicodedata

from storage import digest, read_json, write

ROMAN = ('I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X', 'XI', 'XII')
PALETTE = {'intact': ('sv', 0), 'damaged': ('sd', .32),
           'restored': ('sr', .60), 'unknown': ('su', .76)}
SUBSCRIPTS = str.maketrans('₀₁₂₃₄₅₆₇₈₉ₓ', '0123456789x')
SIGN_TYPES = {'Reading', 'Logogram', 'Number', 'Grapheme', 'UnclearSign', 'UnknownNumberOfSigns'}


def sign_key(value):
    value = value.translate(SUBSCRIPTS).lower().replace('ḫ', 'h').replace('ĝ', 'ŋ')
    # Acute/grave vowels denote sign indices 2/3 in the SEAL captures.
    if not any(c.isdigit() for c in value) and any(c in value for c in 'áéíóúàèìòù'):
        index = '2' if any(c in value for c in 'áéíóú') else '3'
        value = ''.join(c for c in unicodedata.normalize('NFD', value) if c not in '\u0300\u0301')
        value = unicodedata.normalize('NFC', value) + index
    return value


def condition(token):
    """Physical preservation and editorial certainty are independent facts."""
    enclosures = token.get('enclosureType', [])
    flags = token.get('flags', [])
    if 'BROKEN_AWAY' in enclosures:
        physical = 'missing'
    elif '#' in flags:
        physical = 'damaged'
    elif 'PERHAPS_BROKEN_AWAY' in enclosures:
        physical = 'possibly_missing'
    else:
        physical = 'preserved'
    supplied = any(x in enclosures for x in ('ACCIDENTAL_OMISSION', 'REMOVAL'))
    unidentified = token.get('type') in ('UnclearSign', 'UnknownNumberOfSigns')
    state = ('unknown' if unidentified else 'restored' if physical == 'missing' or supplied else
             'damaged' if physical != 'preserved' or '?' in flags or token.get('erasure', 'NONE') != 'NONE'
             else 'intact')
    return dict(condition=physical, uncertain='?' in flags, supplied=supplied,
                unidentified=unidentified, state=state)


def token_signs(token, values, *, role=None):
    if token['type'] in ('Determinative', 'PhoneticGloss'):
        return [s for part in token.get('parts', [])
                for s in token_signs(part, values, role=token['type'])]
    if token['type'] not in SIGN_TYPES:
        return []
    reading = token.get('cleanValue', token['value'])
    key = sign_key(reading)
    sign = values.get(key)
    if not sign and token.get('sign'):
        sign = values.get(sign_key(token['sign']['cleanValue']))
    is_gap = token['type'] == 'UnknownNumberOfSigns'
    result = dict(reading=reading, atf=token['value'], type=token['type'],
                  glyph=sign or ('…' if is_gap else 'x'),
                  encoding_missing=not bool(sign) and token['type'] not in ('UnclearSign','UnknownNumberOfSigns'),
                  enclosures=token.get('enclosureType', []), flags=token.get('flags', []),
                  erasure=token.get('erasure', 'NONE'), **condition(token))
    if role:
        result['role'] = role
    if token.get('sign'):
        result['explicit_sign'] = token['sign']
    if not sign:
        result['state'] = 'unknown'
    return [result]


def witness_words(manuscript, reconstruction, values, source):
    words = []
    for token in manuscript['line'].get('content', []):
        signs = [s for part in token.get('parts', []) for s in token_signs(part, values)]
        if token['type'] in SIGN_TYPES:
            signs = token_signs(token, values)
        if not signs:
            continue
        alignment = token.get('alignment')
        normalized = (reconstruction[alignment] if isinstance(alignment, int) and
                      0 <= alignment < len(reconstruction) else None)
        words.append(dict(atf=token['value'], reading=token.get('cleanValue'),
            normalized=normalized.get('cleanValue') if normalized else None,
            reconstruction_index=alignment, lemma=token.get('uniqueLemma', []),
            source=source, signs=signs))
    return words


def plain(parts):
    return ''.join(p.get('text', p.get('value', '')) or plain(p.get('parts', [])) for p in parts)


def line_label(number):
    if number.get('type') == 'LineNumberRange':
        return line_label(number['start']) + '–' + line_label(number['end'])
    return ((number.get('prefixModifier') or '') +
            str(number.get('number', number.get('value', number.get('type', 'gap')))) +
            ('′' if number.get('hasPrime') else '') + (number.get('suffixModifier') or ''))


def text_of(words):
    return ' '.join(''.join(s['glyph'] for s in w['signs']) for w in words)


def composite_words(variant):
    """Select an attested spelling per aligned word, keeping its exact witness."""
    candidates = defaultdict(list)
    for manuscript in variant['manuscripts']:
        for word in manuscript['words']:
            candidates[word['reconstruction_index']].append(word)
    result = []
    for index, token in enumerate(variant['reconstruction']):
        if token['type'] != 'AkkadianWord':
            continue
        def quality(word):
            counts = Counter(s['state'] for s in word['signs'])
            return (counts['unknown'], counts['restored'], counts['damaged'], -counts['intact'])
        if candidates[index]:
            word = copy.deepcopy(min(candidates[index], key=quality))
        else:
            word = dict(atf=None, reading=None, normalized=token['cleanValue'],
                        reconstruction_index=index, lemma=token.get('uniqueLemma', []), source=None,
                        signs=[dict(glyph='x', reading=None, state='unknown', condition='unattested',
                                    uncertain=False, supplied=False, unidentified=True, encoding_missing=True)])
        result.append(word)
    return result


def project_capture(data, family, tablet, values, capture):
    manuscripts = {m['id']: {k:copy.deepcopy(v) for k,v in m.items()
                            if k not in ('colophon', 'unplacedLines')} for m in data['manuscripts']}
    lines = {}
    for line in data['lines']:
        label = line_label(line['number'])
        identity = f'{family}|{tablet}|{label}'
        variants = []
        for v in line['variants']:
            witnesses = []
            for m in v['manuscripts']:
                meta = manuscripts[m['manuscriptId']]
                museum = meta.get('museumNumber') or {}
                prefix = museum.get('prefix', '')
                label = (prefix + ('.' if prefix in ('K','Rm') else ' ') + museum.get('number','') +
                         (' '+museum['suffix'] if museum.get('suffix') else '')).strip()
                source = dict(capture=capture, manuscript_id=m['manuscriptId'],
                              museum=label, provenance=meta.get('provenance'), period=meta.get('period'),
                              labels=m['labels'], line=m['line'].get('prefix'), source_line=identity)
                witnesses.append(dict(source=source,
                    atf=' '.join(t['value'] for t in m['line'].get('content', [])),
                    words=witness_words(m, v['reconstruction'], values, source),
                    omitted_words=m.get('omittedWords', []), paratext=m.get('paratext', [])))
            variants.append(dict(reconstruction=v['reconstruction'], note=v.get('note'), manuscripts=witnesses))
        reconstructed = next((v for v in variants if v['reconstruction']), None)
        composite = composite_words(reconstructed) if reconstructed else []
        lines[identity] = dict(number=line['number'], old_numbers=line.get('oldLineNumbers', []),
            second_line_of_parallelism=line.get('isSecondLineOfParallelism', False),
            beginning_of_section=line.get('isBeginningOfSection', False),
            translations=line.get('translation', []), variants=variants,
            composite_words=composite, cuneiform=text_of(composite))
    return manuscripts, lines


def simple_words(atf, values, *, etcsl=False):
    """Read the supplemental editions' explicit brackets and sign separators.

    Keep ambiguous alternatives as an unknown sign rather than choosing one.
    ETCSL /...\\ denotes damage; SEAL uses slash for alternative readings.
    """
    words, signs, word, normalized_word, broken, damaged, supplied = [], [], '', None, False, False, False
    def finish():
        nonlocal signs, word, normalized_word
        if signs:
            words.append(dict(atf=word, normalized=normalized_word, lemma=[], signs=signs))
        signs, word, normalized_word = [], '', None
    # Parenthesized manuscript variants are apparatus, not additional signs.
    atf = re.sub(r'\(ms:.*?\)', '', atf)
    pattern = r'\s+|[^\s{}()\-]+\([^)]*\)|\{[^}]*\}|[^\s{}-]+|-'
    for match in re.finditer(pattern, atf):
        part = match[0]
        if part.isspace():
            finish()
            continue
        word += part
        if part in ('-', '^', '|', '||'):
            continue
        # Brackets can split a reading's letters (e.g. n]ag), so consume
        # preservation marks inside a sign without splitting its reading.
        missing_here, damaged_here, supplied_here = broken, damaged, supplied
        letters = []
        for char in part.strip('^').strip('{}'):
            if char in '[]':
                broken = char == '['
                missing_here = True
            elif char in '⌈⌉⌊⌋' or etcsl and char in '/\\':
                damaged = char in '⌈⌊/'
                damaged_here = True
            elif char in '<>':
                supplied = char == '<'
                supplied_here = True
            else:
                letters.append(char)
        reading = ''.join(letters)
        if not reading or reading in ('^', '.', '|', '||', '/', ')'):
            continue
        explicit = re.fullmatch(r'(.*?)\(([^()]*)\)', reading)
        if explicit:
            normalized_word = explicit[1]
            inner = simple_words(explicit[2].replace('^','').replace('.', '-'), values, etcsl=etcsl)
            for w in inner:
                for sign in w['signs']:
                    if missing_here or supplied_here:
                        sign['condition'] = 'missing' if missing_here else sign['condition']
                        sign['supplied'] = supplied_here
                        if sign['state'] != 'unknown':
                            sign['state'] = 'restored'
                    elif damaged_here and sign['state'] == 'intact':
                        sign['state'], sign['condition'] = 'damaged', 'damaged'
                    signs.append(sign)
            continue
        lookup = explicit[2] if explicit else reading
        uncertain = '?' in reading
        lookup = lookup.replace('?', '').replace('!', '').replace('#','')
        # ETCSL old ASCII c/j/J and g-tilde spellings occur in the death poem.
        if etcsl:
            lookup = lookup.replace('J', 'Ĝ').replace('C', 'Š').replace('j', 'ĝ').replace('c', 'š')
        sign = values.get(sign_key(lookup))
        state = 'restored' if missing_here or supplied_here else 'damaged' if damaged_here or uncertain or '#' in part else 'intact'
        signs.append(dict(glyph=sign or ('…' if lookup in ('...', '…') else 'x'),
            reading=reading, atf=part, condition='missing' if missing_here else 'damaged' if damaged_here else 'preserved',
            uncertain=uncertain, supplied=supplied_here, unidentified=lookup.lower() in ('x','...','…'),
            encoding_missing=not bool(sign) and lookup.lower() not in ('x','...','…'), state=state if sign else 'unknown'))
    finish()
    return words


def display_line(key, original, lines, values, sumerian):
    if original['family'].startswith(('SB', 'OB-')):
        ref = original.get('cuneiform_parallel')
        actual = f"{ref['family']}|{ref['tablet']}|{ref['line']}" if ref else key
        witness = original['witness']
        if not witness:
            return dict(words=[dict(atf=None, normalized=None, lemma=[], source=dict(source_line=key),
                signs=[dict(glyph='x', reading=None, state='unknown', condition='unattested',
                            uncertain=False, supplied=False, unidentified=True, encoding_missing=True)])],
                cuneiform='x', source_line=key, parallel=None)
        candidates = [m for v in lines[actual]['variants'] for m in v['manuscripts']
                      if m['source']['manuscript_id'] == witness['manuscriptId'] and
                      m['source']['labels'] == witness['labels'] and m['source']['line'] == witness['line'] and
                      m['atf'] == original['atf']]
        if len(candidates) != 1:
            raise ValueError(f'{key}: cannot identify its exact frozen manuscript transcription ({len(candidates)})')
        words = copy.deepcopy(candidates[0]['words'])
        if ref:
            for word in words:
                for sign in word['signs']:
                    sign['local_restoration'] = True
                    if sign['state'] != 'unknown':
                        sign['state'] = 'restored'
    else:
        etcsl = original['family'].startswith('ETCSL')
        words = simple_words(original.get('atf', original['ot']), {**values, **sumerian} if etcsl else values, etcsl=etcsl)
        for word in words:
            word['source'] = dict(source_line=key, url=original['url'], witness=original.get('witness'),
                                  composite=etcsl)
    return dict(words=words, cuneiform=text_of(words), source_line=key,
                parallel=original.get('cuneiform_parallel'))


def flatten(display):
    result = []
    for index, word in enumerate(display['words']):
        if index:
            result.append(dict(glyph=' ', state='space'))
        for sign in word['signs']:
            result.append({**sign, 'word_index':index, 'source':word.get('source'),
                           'normalized':word.get('normalized'), 'lemma':word.get('lemma', [])})
    return result


def signs_tex(signs):
    """Each Unicode sign gets its own short, scoped preservation macro."""
    parts, run = [], 0
    for sign in signs:
        if sign['state'] == 'space':
            parts.append(' ')
            run = 0
            continue
        macro = PALETTE[sign['state']][0]
        for char in sign['glyph']:
            # Braces cannot occur in a glyph; only Unicode signs/x/ellipsis.
            if not (0x12000 <= ord(char) <= 0x1254f or char in 'x…'):
                raise ValueError('Invalid cuneiform glyph: ' + repr(char))
            if run and run % 6 == 0:
                parts.append(r'\allowbreak{}')
            parts.append('\\' + macro + '{' + char + '}')
            run += 1
    return ''.join(parts)


def recover_values(base, values):
    """Solve one unknown sign between known prefix/suffix converter glyphs."""
    from storage import data_glob
    from urllib.parse import unquote
    equations = []
    for path in data_glob(base/'cuneiform-cache', '*.json'):
        item = read_json(path)
        if not item.get('text') or not item.get('url'):
            continue
        atf = unquote(item['url'].split('/transliteration/',1)[-1])
        spellings = atf.split()
        glyphs = item['text'].split(' ')
        if len(spellings) != len(glyphs):
            continue
        for spelling, glyph in zip(spellings,glyphs):
            # Complex signs with internal punctuation need their original AST.
            # Simple syllables, determinatives and dot-separated signs suffice
            # to recover the missing mappings without choosing a reading.
            tokens = re.findall(r'\{([^{}]+)\}|([^{}\-.]+)', spelling)
            keys = [sign_key(a or b) for a,b in tokens]
            if not keys or not glyph or any(not 0x12000 <= ord(c) <= 0x1254f for c in glyph):
                continue
            equations.append((keys,glyph,item['url'],spelling))
    evidence = {}
    for _ in range(8):
        proposals = defaultdict(list)
        for keys,glyph,url,spelling in equations:
            missing = [i for i,k in enumerate(keys) if k not in values]
            if len(missing) != 1:
                continue
            i = missing[0]
            prefix = ''.join(values[k] for k in keys[:i])
            suffix = ''.join(values[k] for k in keys[i+1:])
            if glyph.startswith(prefix) and glyph.endswith(suffix) and len(glyph)>len(prefix)+len(suffix):
                middle = glyph[len(prefix):len(glyph)-len(suffix) if suffix else None]
                proposals[keys[i]].append(dict(glyph=middle,url=url,spelling=spelling,converter_word=glyph))
        additions = {k:p[0] for k,p in proposals.items() if len({x['glyph'] for x in p})==1}
        if not additions:
            break
        for key,item in additions.items():
            values[key] = item['glyph']
            evidence[key] = item
    return values, evidence


def prepare(directory):
    directory = Path(directory)
    base = directory / 'sources'
    sumerian = {sign_key(k):v['text'] for k,v in read_json(base / 'sumerian-sign-values.json')['values'].items()}
    values = {**sumerian, **{sign_key(k):v for k,v in read_json(base / 'akkadian-sign-values.json')['values'].items()}}
    # Recover additional spellings only when the existing converter output
    # uniquely determines the missing sign. Keep every such equation as evidence.
    value_inputs = {f:digest(base/f) for f in ('akkadian-sign-values.json','sumerian-sign-values.json')}
    retained = read_json(base/'sign-values.json', {})
    if retained.get('inputs') == value_inputs:
        values, evidence = retained['values'], retained['evidence']
    else:
        values, evidence = recover_values(base, values)
        write(base/'sign-values.json', dict(inputs=value_inputs, values=values, evidence=evidence))
    captures, manuscripts, lines = [], {}, {}
    for family, tablet, file in ([('SB',i,f'ebl-{r}.json') for i,r in enumerate(ROMAN,1)] +
            [('OB-'+t,t,f'old-babylonian-{t}.json') for t in ('II','III','VA-BM','IM')]):
        data = read_json(base / file)
        stage = 'Standard%20Babylonian' if family == 'SB' else 'Old%20Babylonian'
        name = ROMAN[tablet-1] if family == 'SB' else tablet.replace('-', '%2B')
        url = f'https://www.ebl.lmu.de/api/texts/L/1/4/chapters/{stage}/{name}/display'
        captures.append(dict(path='sources/'+file, sha256=digest(base/file), url=url, credit=data['record']))
        m, l = project_capture(data, family, tablet, values, file)
        manuscripts[file] = m
        lines.update(l)
    paired = read_json(base / 'paired-lines.json')
    display = {key:display_line(key, line, lines, values, sumerian) for key,line in paired['lines'].items()}
    inputs = captures + [dict(path='sources/'+f, sha256=digest(base/f)) for f in
                        ('paired-lines.json','akkadian-sign-values.json','sumerian-sign-values.json','sign-values.json')]
    result = dict(schema=1, sources=inputs, manuscripts=manuscripts, lines=lines, display=display,
        recovered_sign_values=evidence,
        palette={k:dict(macro=m, gray=g) for k,(m,g) in PALETTE.items()},
        recipe_sha256=digest(Path(__file__)),
        note='Unicode sign identities, not tablet facsimiles. Physical preservation, reading uncertainty and encoding gaps are separate fields. Composite selects an attested spelling per explicitly aligned normalized word; display preserves the reviewed concordance witness. No word translations are inferred.')
    write(base / 'signs.json', result)
    # A flat index makes the displayed subset usable without custom Python.
    table = io.StringIO()
    fields = ('source_line','word_index','sign_index','glyph','reading','word_atf','normalized','lemma',
              'state','condition','uncertain','supplied','encoding_missing','museum','provenance','source')
    out = csv.DictWriter(table, fields, delimiter='\t', lineterminator='\n')
    out.writeheader()
    import json
    for key, item in display.items():
        for wi, word in enumerate(item['words']):
            for si, sign in enumerate(word['signs']):
                out.writerow(dict(source_line=key, word_index=wi, sign_index=si,
                    **{k:sign.get(k,'') for k in fields if k in sign}, normalized=word.get('normalized'),
                    word_atf=word.get('atf'), lemma='; '.join(word.get('lemma',[])),
                    museum=(word.get('source') or {}).get('museum',''),
                    provenance=(word.get('source') or {}).get('provenance',''),
                    source=json.dumps(word.get('source'), ensure_ascii=False, separators=(',',':'))))
    write(base/'signs.tsv', table.getvalue())
    write(base/'cuneiform-clean.txt', ''.join(f'{key}\t{line["cuneiform"]}\n' for key,line in lines.items()))
    verse_divisions(directory, result, paired)
    return result


def verse_divisions(directory, data, paired):
    """A separate editable reference; never used to generate Verse blocks."""
    repeats = defaultdict(list)
    for key, line in data['lines'].items():
        v = next((v for v in line['variants'] if v['reconstruction']), None)
        if v:
            words = [t['cleanValue'] for t in v['reconstruction'] if t['type']=='AkkadianWord']
            if len(words) >= 3:
                repeats[' '.join(words)].append(key)
    repetitions = {key:ids for ids in repeats.values() if len(ids)>1 for key in ids}
    blocks = ['# Gilgamesh verse divisions\n\n'
        'Editable reference only. The current Sandars translation and `\\Verse` boundaries are unchanged.\n\n'
        'Source: the frozen eBL Standard and Old Babylonian editions, edited by Andrew R. George and subsequent revisers; '
        'English by Andrew R. George where credited in each capture. See `sources/signs.json.gz` for full credits, variants, '
        'witnesses, original translation markup and metrical tokens. Twelve SB tablets are included, including XII as a separate appendix. '
        'This is the eBL edition, not a transcription of the Penguin translation.\n\n'
        'Every numbered source line is retained in order; ranges, primes, inserted lines and gaps keep their source labels. '
        'A heading groups lines only when eBL explicitly marks a following line as the second line of parallelism. '
        '“Section starts” records the source section flag. `|` marks a metrical foot and `||` the caesura; parentheses retain uncertainty. '
        'These marks describe poetic lines and parallelism, not a claim that all stanzas are couplets. '
        'The line after each reference is its English; `OT:` is the normalized Babylonian with the original editorial marks.\n\n'
        '“Exact repetition” lists every occurrence of the same normalized sequence of at least three words, without collapsing it. '
        'Variant wording remains written out; ellipses and missing text are not expanded into invented repeats. '
        'Translations spanning a range retain their original extent in JSON. Supplemental Sumerian and SEAL passages follow separately; '
        'ETCSL English is paragraph context rather than a translation of each individual line.\n\n']
    previous_tablet = None
    for key,line in data['lines'].items():
        family, tablet, label = key.split('|')
        if (family,tablet) != previous_tablet:
            blocks.append(f'\n# {family} tablet {ROMAN[int(tablet)-1] if family=="SB" else tablet}\n')
            previous_tablet = family,tablet
        if not line['second_line_of_parallelism']:
            title = f'Gilgamesh {ROMAN[int(tablet)-1]}:{label}' if family=='SB' else f'Gilgamesh {family} {tablet}:{label}'
            blocks.append(f'\n------------------------------------------------------------------------\n\n## {title}\n')
        else:
            blocks.append('\nParallel second line.\n')
        if line['beginning_of_section']:
            blocks.append('\nSection starts.\n')
        blocks.append(f'\n{key}\n\n')
        translations = [t for t in line['translations'] if t.get('language')=='en']
        blocks.append((' '.join(plain(t['parts']) for t in translations) if translations else '[English absent in this source entry.]')+'\n')
        v = next((v for v in line['variants'] if v['reconstruction']),None)
        blocks.append('\nOT: '+(' '.join(t['value'] for t in v['reconstruction'] if t['type']!='LanguageShift') if v else '[No reconstructed text.]')+'\n')
        if key in repetitions:
            blocks.append('\nExact repetition: '+', '.join(repetitions[key])+f' ({len(repetitions[key])} occurrences).\n')
    blocks.append('\n# Supplemental passages in the existing Sandars concordance\n')
    for key,line in paired['lines'].items():
        if key in data['lines']:
            continue
        translation = paired['translations'].get(line.get('translation'),line.get('pivot','[Translation absent.]'))
        blocks.append(f'\n------------------------------------------------------------------------\n\n## {key}\n\n{translation}\n\nOT: {line["ot"]}\n')
        if line.get('translation'):
            blocks.append('\nEnglish scope: paragraph context '+line['translation']+'.\n')
    write(directory/'VERSE-DIVISIONS.md', ''.join(blocks))


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true', required=True,
                        help='Project the frozen local captures; never builds a book')
    parser.parse_args()
    result = prepare(Path(__file__).resolve().parents[1]/'babylon-gilgamesh')
    print(f'{len(result["lines"])} source lines; {len(result["display"])} reviewed source selections')
