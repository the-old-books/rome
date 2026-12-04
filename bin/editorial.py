"""Conservative passage editing with a lossless bilingual concordance.

Chapter boundaries and existing explicit source matches are hard limits. Large
draft spans are subdivided semantically; short fragments are joined as pairs.
All source references survive independently of the displayed verse counter.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import math
import re
import sqlite3
import statistics

from pipeline import HERE, clean, span, write

RECIPE = 'passages-2026-10-27-v1'
WORD = re.compile(r"\b[\w]+(?:[’'\-][\w]+)*\b")


def words(text):
    return len(WORD.findall(text))


def statistics_for(rows):
    lengths = sorted(words(row.get('nt') or '') for row in rows)
    return dict(blocks=len(rows), english_words=sum(lengths),
        mean_words=round(statistics.mean(lengths), 2) if lengths else 0,
        median_words=statistics.median(lengths) if lengths else 0,
        p90_words=lengths[min(len(lengths)-1, int(len(lengths)*.9))] if lengths else 0,
        under_12_words=sum(n < 12 for n in lengths), over_100_words=sum(n > 100 for n in lengths))


def sentence_parts(text, chinese=False):
    """Keep every character, avoiding English initials and common abbreviations."""
    if chinese:
        pattern = r'[。！？；，：]'
    else:
        pattern = r'[.!?;:][\u2019\u201d\"\']*(?=\s|$)|,(?=\s)'
    start, result = 0, []
    for match in re.finditer(pattern, text):
        if not chinese and text[match.start()] == '.':
            previous = re.search(r'([\w]+)\.$', text[:match.start()+1])
            if previous and (len(previous[1]) == 1 or previous[1].lower() in
                            ('mr','mrs','ms','dr','st','prof','rev','viz','cf','vs','etc')):
                continue
        result.append(clean(text[start:match.end()]))
        start = match.end()
    if clean(text[start:]):
        result.append(clean(text[start:]))
    return [piece for piece in result if piece]


def english_units(text, target=26):
    parts = sentence_parts(text)
    result, buffer = [], []
    for part in parts:
        current = clean(' '.join(buffer))
        size, extra = words(current), words(part)
        # A short independent sentence is joined; complete clauses get priority
        # over an arbitrary word count. Never cut inside an unpunctuated clause.
        if buffer and size >= 16 and size+extra > target+10:
            result.append(current); buffer = []
        buffer.append(part)
        current = clean(' '.join(buffer))
        if words(current) >= target and re.search(r'[.!?][\u2019\u201d\"\']*$', current):
            result.append(current); buffer = []
    if buffer:
        tail = clean(' '.join(buffer))
        if result and words(tail) < 10 and words(result[-1])+words(tail) <= 48:
            result[-1] += ' '+tail
        else:
            result.append(tail)
    return result


def original_units(row, book):
    if row.get('ot_lines'):
        return row['ot_lines']
    return sentence_parts(row['ot'], book.get('language','').startswith('zh'))


class Embeddings:
    def __init__(self):
        import numpy as np
        from alignment import MODEL, REVISION
        self.np = np
        path = HERE / '.cache/editorial-embeddings.sqlite3'
        path.parent.mkdir(exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute('CREATE TABLE IF NOT EXISTS vectors (id TEXT PRIMARY KEY, vector BLOB NOT NULL)')
        self.model = MODEL+'@'+REVISION+'\n'
        self.vectors = {}

    def key(self, text):
        return hashlib.sha256((self.model+text).encode()).hexdigest()

    def prepare(self, texts):
        texts = list(dict.fromkeys(texts))
        missing = []
        for text in texts:
            key = self.key(text)
            if key in self.vectors:
                continue
            row = self.db.execute('SELECT vector FROM vectors WHERE id=?', (key,)).fetchone()
            if row:
                self.vectors[key] = self.np.frombuffer(row[0], dtype=self.np.float32)
            else:
                missing.append((key,text))
        from alignment import embed
        for start in range(0,len(missing),1024):
            batch = missing[start:start+1024]
            encoded = embed([text for _,text in batch])
            for (key,_), vector in zip(batch,encoded):
                vector = self.np.asarray(vector, dtype=self.np.float32)
                self.vectors[key] = vector
                self.db.execute('INSERT OR REPLACE INTO vectors VALUES (?,?)', (key,vector.tobytes()))
            self.db.commit()
            print(f'  semantic review {min(start+1024,len(missing)):,}/{len(missing):,}', flush=True)

    def get(self, texts):
        return self.np.stack([self.vectors[self.key(text)] for text in texts])

    def close(self):
        self.db.close()


def concordance(original, english, vectors, pivot=None):
    """Small, monotonic, many-to-many alignment; no dropped or repeated words."""
    import numpy as np
    n, m = len(original), len(english)
    if not n or not m:
        raise ValueError('Empty concordance input')
    va, vb = vectors.get(pivot or original), vectors.get(english)
    sums_a = np.cumsum(np.vstack([np.zeros((1,va.shape[1])),va]),axis=0)
    sums_b = np.cumsum(np.vstack([np.zeros((1,vb.shape[1])),vb]),axis=0)
    lengths_a = np.cumsum([0]+[len(t) for t in original])
    lengths_b = np.cumsum([0]+[len(t) for t in english])
    ratio = lengths_a[-1]/max(1,lengths_b[-1])
    cost = np.full((n+1,m+1),-np.inf); cost[0,0]=0.; previous = {}
    width = max(8, math.ceil(n/max(m,1)*3))
    width = min(width,n)
    word_lengths=np.cumsum([0]+[words(t) for t in english])
    maps={}; similarities={}
    for x in range(1,width+1):
        av=sums_a[x:]-sums_a[:-x]
        av/=np.linalg.norm(av,axis=1,keepdims=True)+1e-10
        for y in range(1,min(3,m)+1):
            bv=sums_b[y:]-sums_b[:-y]
            bv/=np.linalg.norm(bv,axis=1,keepdims=True)+1e-10
            sim=av@bv.T
            relative=(lengths_a[x:]-lengths_a[:-x]+8)[:,None]/(ratio*(lengths_b[y:]-lengths_b[:-y]+8)[None,:])
            length=(word_lengths[y:]-word_lengths[:-y])[None,:]
            maps[x,y]=y*(sim-.12-.16*np.abs(np.log(relative))-.012*np.maximum(0,length-48))-.16*(y-1)
            similarities[x,y]=sim
    band = max(8, math.ceil(n*.15))
    for j in range(m+1):
        for i in range(max(0,round(j*n/m)-band), min(n,round(j*n/m)+band)+1):
            if not np.isfinite(cost[i,j]):
                continue
            for x in range(1,min(width,n-i)+1):
                for y in range(1,min(3,m-j)+1):
                    candidate=cost[i,j]+maps[x,y][i,j]
                    if candidate > cost[i+x,j+y]:
                        cost[i+x,j+y]=candidate
                        previous[i+x,j+y]=(i,j,float(similarities[x,y][i,j]))
    if (n,m) not in previous:
        return [(0,n,0,m,None)]
    result=[]; i,j=n,m
    while i or j:
        left,right,score = previous[i,j]
        result.append((left,i,right,j,round(score,4))); i,j=left,right
    return list(reversed(result))


def source_reference(row):
    return row.get('source_references') or [{k:v for k,v in row.items() if k not in
        ('division','chapter','ot','nt','ot_lines','nt_lines','ot_devanagari','cuneiform','commentary','apparatus')}]


def join_rows(rows):
    if len(rows) == 1:
        return dict(rows[0])
    result = dict(rows[0])
    for field in ('ot','nt','ot_devanagari','cuneiform'):
        values = [r[field] for r in rows if r.get(field)]
        if values:
            result[field] = clean(' '.join(values))
    for field in ('ot_lines','nt_lines'):
        if any(r.get(field) for r in rows):
            key = 'ot' if field=='ot_lines' else 'nt'
            result[field] = [line for r in rows for line in r.get(field,[r[key]])]
    result['source_references'] = [ref for row in rows for ref in source_reference(row)]
    result['alignment'] = 'adjacent-paired-passages; '+rows[0]['alignment']
    scores = [r['alignment_score'] for r in rows if r.get('alignment_score') is not None]
    if scores:
        result['alignment_score'] = min(scores)
    result['boundary_review'] = any(r.get('boundary_review') for r in rows)
    return result


def merge_short(rows, book):
    result=[]; pending=[]
    # Explicit I Ching judgments and numbered lines remain distinct.
    protected = book.get('slug') == 'i-ching'
    for row in rows:
        if pending:
            current = words(' '.join(r['nt'] for r in pending))
            same = not protected or source_reference(pending[-1])[-1].get('label') == source_reference(row)[0].get('label')
            if not same or len(pending)>=5 or current>=20 or current+words(row['nt'])>48:
                result.append(join_rows(pending)); pending=[]
        pending.append(row)
    if pending:
        tail = join_rows(pending)
        if not protected and result and words(tail['nt'])<10 and words(result[-1]['nt'])+words(tail['nt'])<=48:
            result[-1] = join_rows([result[-1],tail])
        else:
            result.append(tail)
    return result


def normalized_stream(rows, field):
    return re.sub(r'\s+','', ''.join(r.get(field,'') for r in rows))


def refine(book, corpus):
    # Published bilingual paragraphs already carry their correspondence.
    # Splitting or merging them by length would discard that evidence.
    if corpus.get('preserve_source_boundaries'):
        return corpus
    if corpus.get('editorial',{}).get('recipe') == RECIPE:
        return corpus
    if not corpus.get('records'):
        return corpus
    rows = sorted((dict(row) for row in corpus['records']),
                  key=lambda r:(r['division'],r['chapter'],span(r['unit'])))
    before = statistics_for(rows)
    corrections=[]; apparatus=[]
    for row in rows:
        for field in ('ot','nt'):
            value = row[field]
            # Encoded punctuation is a capture error, not a translation choice.
            changed = re.sub(r'%3[Bb]', ';', value)
            if changed != value:
                corrections.append(dict(chapter=row['chapter'],unit=row['unit'],field=field,
                                        before=value,after=changed,reason='decode captured URL-encoded semicolon'))
                row[field] = changed
                row.pop(field+'_lines',None)
        if row.get('commentary'):
            apparatus.append(dict(division=row['division'],chapter=row['chapter'],source_unit=row['unit'],text=row['commentary']))
            row['apparatus'] = row.pop('commentary')
    # Keep a token-level conservation baseline after the separately logged
    # capture corrections; no content is edited to make an alignment fit.
    baseline = {key:normalized_stream(rows,key) for key in ('ot','nt','ot_devanagari','cuneiform')}
    plans=[]
    for row in rows:
        limit = 45 if book.get('language') == 'grc' else 65
        if words(row['nt'])>limit and not book.get('language','').startswith('sa'):
            original = original_units(row,book)
            english = english_units(row['nt'])
            if len(original)>1 and len(english)>1:
                plans.append((row,original,english))
    replacements={}
    if plans:
        cache=Embeddings()
        try:
            cache.prepare([t for _,a,b in plans for t in a+b])
            for row,original,english in plans:
                parts=[]
                for a,b,c,d,score in concordance(original,english,cache):
                    part = dict(row,ot=clean(' '.join(original[a:b])),nt=clean(' '.join(english[c:d])),
                        source_references=source_reference(row),boundary_review=True,
                        alignment='semantic-subdivision-within-source-span',alignment_score=score,
                        source_subspan=dict(original_atoms=[a+1,b],english_clauses=[c+1,d]))
                    part.pop('nt_lines',None)
                    if row.get('ot_lines'):
                        part['ot_lines'] = original[a:b]
                        if len(row.get('source_lines',[])) == len(original):
                            part['source_lines'] = row['source_lines'][a:b]
                    else:
                        part.pop('ot_lines',None)
                    parts.append(part)
                replacements[id(row)] = parts
        finally:
            cache.close()
    groups=defaultdict(list)
    for row in rows:
        groups[row['division'],row['chapter']].extend(replacements.get(id(row),[row]))
    result=[]
    for key, group_rows in groups.items():
        for number,row in enumerate(merge_short(group_rows,book),1):
            row['source_references'] = source_reference(row)
            row['unit'] = str(number)
            result.append(row)
    for field, original in baseline.items():
        if normalized_stream(result,field) != original:
            raise ValueError('Editorial pass changed the '+field+' character stream')
    corpus = dict(corpus,records=result)
    if corpus.get('note'):
        corpus['note']=corpus['note'].replace('Dryden’s arguments appear in blue.',
            'Dryden’s arguments remain in source_apparatus; editorial commentary slots are empty.')
    if apparatus:
        corpus['source_apparatus'] = apparatus
    if corpus.get('editorial'):
        corpus['source_editorial']=corpus['editorial']
    corpus['editorial'] = dict(recipe=RECIPE,before=before,after=statistics_for(result),
        split_source_passages=len(plans),conservation='All four normalized character streams verified; capture corrections listed separately.',
        corrections=corrections,reference_kind='chapter-local editorial verse; original references retained in source_references')
    return corpus
