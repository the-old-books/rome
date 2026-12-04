"""Monotonic draft alignment. Scores are diagnostics, never accuracy percentages.

No text is discarded. Source chapter boundaries are hard constraints. Model
weights are needed only when preparing a new concordance, never for builds.
"""
from __future__ import annotations
import math
import re
from pipeline import clean

MODEL = 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
REVISION = 'e8f8c211226b894fcb81acc59f3b34ba3efd5f42'
_model = None


def sentences(text, chinese=False, target=None):
    target = target or (150 if chinese else 350)
    # Keep punctuation, names, and every word. Whitespace is normalized by the
    # corpus schema, so only that normalization is permitted here.
    pieces = re.split(r'(?<=[。！？])' if chinese else r'(?<=[.!?])\s+(?=[A-Z“‘"\(])', clean(text))
    chunks, buffer = [], ''
    for piece in pieces:
        if not piece.strip():
            continue
        if buffer and len(buffer) + len(piece) > target:
            chunks.append(clean(buffer))
            buffer = ''
        buffer += (' ' if buffer and not chinese else '') + piece
    if buffer:
        chunks.append(clean(buffer))
    return chunks


def embed(texts):
    global _model
    if _model is None:
        import torch
        from sentence_transformers import SentenceTransformer
        torch.set_num_threads(3)
        _model = SentenceTransformer(MODEL, revision=REVISION, device='cpu')
    return _model.encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False)


def align(original, english, chinese=False, pivot=None):
    """Return text-preserving many-to-many spans within a single known chapter.

    A pivot is an already anchored English translation of the source segments;
    it permits monolingual comparison to a differently lineated translation.
    """
    import numpy as np
    a = original if isinstance(original, list) else sentences(original, chinese)
    b = english if isinstance(english, list) else sentences(english)
    if not a or not b:
        raise ValueError('Cannot align empty chapter')
    encoded = embed((pivot or a) + b)
    va, vb = encoded[:len(a)], encoded[len(a):]
    n, m = len(a), len(b)
    # Explicit spans avoid a one-to-one sentence assumption. Empty steps retain
    # introductory matter/omissions and are coalesced into the adjacent span.
    moves = [(x,y) for x in range(1,4) for y in range(1,4)] + [(1,0),(0,1)]
    av, bv = {}, {}
    for size in range(1,4):
        for vectors, result in ((va,av),(vb,bv)):
            sums = np.cumsum(np.vstack([np.zeros((1,vectors.shape[1])),vectors]),axis=0)
            for start in range(len(vectors)-size+1):
                v=sums[start+size]-sums[start];result[start,size]=v/(np.linalg.norm(v)+1e-10)
    costs = np.full((n+1,m+1),-np.inf);costs[0,0]=0
    previous = {}
    ratio = sum(map(len,a))/max(sum(map(len,b)),1)
    al = np.cumsum([0]+list(map(len,a)));bl = np.cumsum([0]+list(map(len,b)))
    band = max(12,math.ceil(max(n,m)*.25))
    for i in range(n+1):
        for j in range(max(0,round(i*m/n)-band),min(m,round(i*m/n)+band)+1):
            if not np.isfinite(costs[i,j]):continue
            for x,y in moves:
                ii,jj=i+x,j+y
                if ii>n or jj>m:continue
                if not x or not y:
                    score=-.65;similarity=0.
                else:
                    similarity=float(av[i,x] @ bv[j,y])
                    relative=(al[ii]-al[i]+8)/(ratio*(bl[jj]-bl[j]+8))
                    score=(similarity-.15)*(x+y)/2-.045*(x+y-2)-.07*abs(math.log(relative))
                candidate=costs[i,j]+score
                if candidate>costs[ii,jj]:
                    costs[ii,jj]=candidate;previous[ii,jj]=(i,j,similarity)
    if (n,m) not in previous:
        # An unusually expanded edition remains a whole chapter, with no
        # positional division invented to make the algorithm succeed.
        return [dict(ot=clean(' '.join(a)),nt=clean(' '.join(b)),score=None,source_segments=[1,n],translation_segments=[1,m],coarse=True)]
    spans=[];i,j=n,m
    while i or j:
        pi,pj,score=previous[i,j];spans.append([pi,i,pj,j,score]);i,j=pi,pj
    spans.reverse()
    # Attach unmatched text to a neighbor. Both languages must remain present.
    merged=[]
    for s in spans:
        if merged and (s[0]==s[1] or s[2]==s[3] or merged[-1][0]==merged[-1][1] or merged[-1][2]==merged[-1][3]):
            old=merged[-1];old[1],old[3],old[4]=s[1],s[3],min(old[4],s[4])
        else:merged.append(s)
    if len(merged)>1 and (merged[0][0]==merged[0][1] or merged[0][2]==merged[0][3]):
        first=merged.pop(0);merged[0][0],merged[0][2]=first[0],first[2]
    rows=[dict(ot=clean(' '.join(a[i:ii])),nt=clean(' '.join(b[j:jj])),score=round(score,4),
               source_segments=[i+1,ii],translation_segments=[j+1,jj]) for i,ii,j,jj,score in merged]
    # Compare normalized token streams: Chinese sentence splitting inserts
    # display whitespace at boundaries, never changes the characters.
    for key,source in [('ot',a),('nt',b)]:
        strip=lambda t:re.sub(r'\s+','',t)
        if strip(''.join(r[key] for r in rows))!=strip(''.join(source)):
            raise ValueError('Alignment lost or duplicated text')
    return rows
