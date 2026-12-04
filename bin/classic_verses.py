"""Short verses within the published bilingual anchors of the nine classics.

The checked-in concordances contain character offsets, not replacement text.
Imports verify both source hashes and a complete, ordered partition of each
pair. Only deliberate preparation uses the locally cached alignment model;
normal imports, normalization and every publication target stay offline.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import re

from editorial import Embeddings, normalized_stream, statistics_for, words
from pipeline import HERE, clean, digest, read_json, validate, write

RECIPE = 'classic-verses-2026-10-27-v4'
CONCORDANCE = 'sources/verse-concordance.json'


def identity(row):
    return [row['division'], row['chapter'], row['unit']]


def text_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def partition(text, starts):
    return [clean(text[a:b]) for a, b in zip(starts, starts[1:] + [len(text)])]


def iching_source(book):
    """Use received subchapters before attempting any internal subdivision."""
    from editions import iching
    corpus = iching(book)
    result = []
    for row in corpus['records']:
        row = dict(row)
        row['source_references'] = [dict(label=row.pop('label'),
            url=book['english']['url'])]
        if row['division'] != '02-appendices':
            result.append(row)
            continue
        number = int(row['chapter'])
        if number <= 3:
            zh = list(re.finditer(r'(?:《易經﹒[^》]+》\s*)?第[一二三四五六七八九十]+章', row['ot']))
            en = list(re.finditer(r'Chapter [IVXLC]+[.,]', row['nt']))
            expected = 11 if number == 3 else 12
            if len(zh) != expected or len(en) != expected:
                raise ValueError(f'I Ching appendix {number}: subchapter coverage differs')
            a = partition(row['ot'], [0] + [m.start() for m in zh[1:]])
            b = partition(row['nt'], [0] + [m.start() for m in en[1:]])
        elif number == 4:
            # These are the explicit starts of the second received section.
            a = partition(row['ot'], [0, row['ot'].index('有天地，然後有萬物')])
            b = partition(row['nt'], [0, row['nt'].index('31, 32.')])
        else:
            a, b = [row['ot']], [row['nt']]
        for i, (ot, nt) in enumerate(zip(a, b), 1):
            label = row['source_references'][0]['label'] + f', section {i}'
            result.append(dict(row, unit=str(i), ot=ot, nt=nt,
                source_references=[dict(row['source_references'][0], label=label)],
                alignment='explicit-appendix-subchapter'))
    # Chapter XI of Shuogua lists the eight trigrams, in this explicit order.
    row = next(r for r in result if r['division'] == '02-appendices' and
               r['chapter'] == '03' and r['unit'] == '11')
    zh = [0] + [row['ot'].index(t) for t in ('坤為地', '震為雷', '巽為木', '坎為水', '離為火', '艮為山', '兌為澤')]
    en = [0] + [re.search(r'(?<!\d)' + str(n) + r'\. ', row['nt']).start() for n in range(16, 23)]
    pos = result.index(row)
    result[pos:pos+1] = [dict(row, unit=str(i + 11), ot=ot, nt=nt,
        source_references=[dict(row['source_references'][0], label=f'說卦傳 XI, trigram {i+1}')])
        for i, (ot, nt) in enumerate(zip(partition(row['ot'], zh), partition(row['nt'], en)))]
    from confucian import correct
    directory = HERE/book['id']
    repairs = read_json(directory/'sources/translation-corrections.json', [])
    correct(result, repairs, directory)
    extra = [dict(path=name, sha256=digest(directory/name)) for name in sorted(
        {'sources/translation-corrections.json'} | {r['source_capture'] for r in repairs})] if repairs else []
    return dict(corpus, records=result, preserve_source_boundaries=True,
                sources=corpus['sources'] + extra, capture_corrections=repairs)


def apply(book, corpus):
    """Replay and verify a frozen lossless concordance without model imports."""
    path = HERE / book['id'] / CONCORDANCE
    plan = read_json(path)
    if not plan or plan.get('schema') != 1 or plan.get('book') != book['id']:
        raise ValueError('Missing or invalid verse concordance: ' + str(path))
    entries = plan['passages']
    source = corpus['records']
    if len(entries) != len(source):
        raise ValueError('Verse concordance source passage coverage differs')
    rows, counters = [], Counter()
    for row, entry in zip(source, entries):
        if entry['source'] != identity(row) or any(
                entry[field + '_sha256'] != text_hash(row[field]) for field in ('ot', 'nt')):
            raise ValueError('Verse concordance source text differs: ' + str(identity(row)))
        left, right = 0, 0
        for a, b, score in entry['ends']:
            if not (type(a) is int and type(b) is int and left < a <= len(row['ot']) and right < b <= len(row['nt'])):
                raise ValueError('Verse concordance is not an ordered nonempty partition')
            ot, nt = clean(row['ot'][left:a]), clean(row['nt'][right:b])
            if not ot or not nt:
                raise ValueError('Verse concordance contains an empty side')
            key = row['division'], row['chapter']
            counters[key] += 1
            split = len(entry['ends']) > 1
            item = dict(row, unit=str(counters[key]), ot=ot, nt=nt,
                source_references=row['source_references'],
                source_subspan=dict(source_unit=row['unit'], original_characters=[left, a],
                                    english_characters=[right, b]),
                alignment='frozen-bilingual-verse-concordance' if split else row['alignment'])
            if split:
                item.update(alignment_score=score, boundary_review=True)
            if entry.get('review'):
                item['review_notes'] = entry['review']
            item.pop('ot_lines', None)
            item.pop('nt_lines', None)
            rows.append(item)
            left, right = a, b
        if (left, right) != (len(row['ot']), len(row['nt'])):
            raise ValueError('Verse concordance does not exhaust both source texts')
    for field in ('ot', 'nt'):
        if normalized_stream(source, field) != normalized_stream(rows, field):
            raise ValueError('Verse concordance changed the ' + field + ' character stream')
    result = dict(corpus, records=rows, preserve_source_boundaries=True,
        sources=corpus['sources'] + [dict(path=CONCORDANCE, sha256=digest(path))],
        source_apparatus=corpus.get('source_apparatus', []) + plan.get('source_apparatus', []),
        editorial=dict(recipe=plan['recipe'], before=statistics_for(source), after=statistics_for(rows),
            reference_kind='chapter-local verse; published source labels and exact offsets retained',
            conservation='Both normalized character streams verified within every published bilingual anchor.'))
    result['note'] = (corpus['note'].split(' Source boundaries and references retained;')[0] +
        ' Short chapter-local verses follow the frozen bilingual concordance; source labels and exact character spans are retained. '
        'No translation is generated and imports require no model or network.')
    validate(result, require_ready=True)
    return result


def ends(text, chinese=False, clauses=False):
    """Punctuation ends, including closing quotes; never detach an introducer."""
    punctuation = r'[。！？；，、]' if chinese else (r'[.!?;]' if clauses else r'[.!?]')
    pattern = punctuation + (r'[」』”’]*' if chinese else r'''[’”"']*(?=\s|$)''')
    result = []
    for match in re.finditer(pattern, text):
        if not chinese and text[match.start()] == '.':
            before = text[:match.start()]
            word = re.search(r'(\w+)$', before)
            if word and (word[1].isdigit() or len(word[1]) == 1 or
                         word[1].lower() in ('mr', 'mrs', 'dr', 'st', 'viz', 'cf', 'etc') or
                         re.fullmatch(r'[IVXLC]+', word[1]) or re.search(r'Chapter [IVXLC]+$', before)):
                continue
        end = match.end()
        # Keep Chinese closing punctuation attached even in nested quotations.
        while end < len(text) and text[end] in ('」』”’' if chinese else '’”\"'):
            end += 1
        result.append(end)
    if not result or result[-1] != len(text):
        result.append(len(text))
    return sorted(set(result))


def prepare_parts(row):
    if words(row['nt']) <= 36:
        return None
    def english_atoms(text):
        points = ends(text)
        start, result = 0, []
        for end in points:
            piece = text[start:end]
            if words(piece) > 56:
                smaller = ends(piece, clauses=True)
                if len(smaller) == 1 and words(piece) > 75:
                    smaller = [m.end() for m in re.finditer(r',(?=\s)', piece)] + [len(piece)]
                result += [start + n for n in smaller]
            else:
                result.append(end)
            start = end
        return result
    all_zh = ends(row['ot'], chinese=True)
    strong = [n for n in all_zh if n == len(row['ot']) or re.search(r'[。！？；][」』”’]*$', row['ot'][:n])]
    zh, start = [], 0
    clause_limit = max(12, min(28, round(45*len(row['ot'])/words(row['nt']))))
    for end in strong:
        # Offer comma boundaries only in long Chinese clauses. Otherwise a
        # short Chinese thought stays intact even when Legge uses two sentences.
        zh.extend(n for n in all_zh if start < n <= end and (n == end or end-start > clause_limit))
        start = end
    en = english_atoms(row['nt'])
    if len(en) == 1 and words(row['nt']) <= 70:
        return None
    if len(zh) * 4 < len(en):
        zh = all_zh
    if len(zh) == len(en) == 1:
        return None
    return zh, en


def candidates(text, points, chinese=False):
    points = [0] + points
    result = {}
    for i in range(len(points)-1):
        for j in range(i+1, min(len(points), i + (13 if chinese else 5))):
            value = clean(text[points[i]:points[j]])
            length = len(value) if chinese else words(value)
            if j > i+1 and length > (110 if chinese else 70):
                break
            result[i, j] = value
    return result


def align_ends(row, zh, en, cache):
    """Monotonic subdivision inside one known pair; never count-match sentences."""
    import numpy as np
    a, b = [0] + zh, [0] + en
    original, english = candidates(row['ot'], zh, True), candidates(row['nt'], en)
    ak, bk = list(original), list(english)
    va, vb = cache.get(list(original.values())), cache.get(list(english.values()))
    english_atoms = cache.get([english[j, j+1] for j in range(len(en))])
    means = np.stack([english_atoms[left:right].mean(axis=0) for left, right in bk])
    similarities = va @ vb.T
    scores = .75 * similarities + .25 * (va @ means.T)
    lexicon = read_json(HERE/'bin/tools/classic-lexicon.json')['entries']
    tokens = []
    for value in english.values():
        terms = set(re.findall(r'[a-z]{3,}', value.lower()))
        terms = {t[:-3]+'y' if t.endswith('ies') else t[:-1] if t.endswith('s') and not t.endswith(('ss','us')) else t for t in terms}
        tokens.append(terms & lexicon.keys())
    vocabulary = sorted(set().union(*tokens))
    if vocabulary:
        present = np.array([[any(t in value for t in lexicon[token]) for token in vocabulary]
                            for value in original.values()], dtype=np.float32)
        needed = np.array([[token in terms for terms in tokens] for token in vocabulary], dtype=np.float32)
        counts = needed.sum(axis=0)
        lexical = present @ needed / np.maximum(1, counts)[None, :]
        lexical -= np.where(counts > 0, .5, 0)[None, :]
        scores += .35 * lexical
    ratio = len(row['ot']) / max(1, len(row['nt']))
    lengths_a = np.array([a[right]-a[left] for left, right in ak])
    lengths_b = np.array([b[right]-b[left] for left, right in bk])
    sizes = np.array([words(value) for value in english.values()])
    scores -= .3 * np.abs(np.log((lengths_a[:, None]+8)/(ratio*lengths_b[None, :]+8)))
    scores -= (.003*np.abs(sizes-28) + .025*np.maximum(0, sizes-56) + .3*(sizes < 8))[None, :]
    weak = np.array([right != len(zh) and not re.search(r'[。！？；][」』”’]*$', original[left, right])
                     for left, right in ak], dtype=bool)
    scores -= .06 * weak[:, None]
    counts = np.array([right-left for left, right in bk])
    scores = scores * counts[None, :] - .08*(counts-1)[None, :]
    n, m = len(zh), len(en)
    costs = np.full((n+1, m+1), -np.inf); costs[0, 0] = 0
    previous = {}
    ending_a, ending_b = {}, {}
    for index, (left, right) in enumerate(ak):
        ending_a.setdefault(right, []).append((left, index))
    for index, (left, right) in enumerate(bk):
        ending_b.setdefault(right, []).append((left, index))
    for j in range(1, m+1):
        for i in range(1, n+1):
            best = None
            for left, x in ending_a[i]:
                for right, y in ending_b[j]:
                    candidate = costs[left, right] + scores[x, y]
                    if np.isfinite(candidate) and (best is None or candidate > best[0]):
                        best = candidate, left, right, float(similarities[x, y])
            if best:
                costs[i, j], left, right, sim = best
                previous[i, j] = left, right, sim
    if not np.isfinite(costs[n, m]):
        raise ValueError('No complete bilingual subdivision: ' + str(identity(row)))
    result, i = [], n
    j = m
    while i or j:
        left, right, score = previous[i, j]
        result.append([a[i], b[j], round(score, 4)])
        i, j = left, right
    return list(reversed(result))


def prepare(book):
    """Explicit maintenance command; resulting offsets are versioned inputs."""
    from confucian import acquire
    corpus = iching_source(book) if book['slug'] == 'i-ching' else acquire(book, verses=False)
    rows = corpus['records']
    saved = read_json(HERE/book['id']/CONCORDANCE, {})
    if saved.get('recipe') == RECIPE:
        result = apply(book, corpus)
        print(book['id'], 'reused verified concordance', result['editorial']['after'], flush=True)
        return
    previous = saved.get('passages', [])
    reviewed = {tuple(e['source']): e for e in previous if e.get('review')}
    for row in rows:
        entry = reviewed.get(tuple(identity(row)))
        if entry and any(entry[field+'_sha256'] != text_hash(row[field]) for field in ('ot', 'nt')):
            raise ValueError('Reviewed verse boundaries need reconciliation with the changed source: ' + str(identity(row)))
    plans = [(row, None if tuple(identity(row)) in reviewed else prepare_parts(row)) for row in rows]
    cache = Embeddings()
    try:
        texts = []
        for row, plan in plans:
            if plan:
                zh, en = plan
                texts += list(candidates(row['ot'], zh, True).values()) + list(candidates(row['nt'], en).values())
        cache.prepare(texts)
        passages = []
        for row, plan in plans:
            if tuple(identity(row)) in reviewed:
                passages.append(reviewed[tuple(identity(row))])
                continue
            stops = align_ends(row, *plan, cache) if plan else [[len(row['ot']), len(row['nt']), None]]
            passages.append(dict(source=identity(row), ot_sha256=text_hash(row['ot']),
                                 nt_sha256=text_hash(row['nt']), ends=stops))
        from alignment import MODEL, REVISION
        write(HERE/book['id']/CONCORDANCE, dict(schema=1, book=book['id'], recipe=RECIPE,
            source_apparatus=saved.get('source_apparatus', []),
            preparation=dict(model=MODEL, revision=REVISION, target_english_words=28,
                             lexical_anchors_sha256=digest(HERE/'bin/tools/classic-lexicon.json'),
                             note='Model scores are diagnostics, not measured accuracy.'), passages=passages))
        result = apply(book, corpus)
        print(book['id'], result['editorial']['after'], flush=True)
    finally:
        cache.close()


if __name__ == '__main__':
    import argparse
    from pipeline import CATALOG
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true', required=True)
    parser.add_argument('books', nargs='*')
    args = parser.parse_args()
    for book in CATALOG:
        if (book.get('source_adapter') == 'confucian' or book['slug'] == 'i-ching') and (
                not args.books or book['slug'] in args.books or book['id'] in args.books):
            prepare(book)
