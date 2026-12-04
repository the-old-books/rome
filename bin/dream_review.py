"""Repair captured apparatus and scan/chapter boundaries before concording Dream.

Raw Gutenberg files and Bonsall scans/OCR remain untouched. Corrections and
exact physical-file offsets are captured separately for repeatable review.
"""
from collections import Counter
from pathlib import Path
from storage import data_exists, data_glob, read_text

import re
import unicodedata

from pipeline import HERE, clean, digest, read_json, write, roman_number
from editorial import Embeddings, concordance, english_units, sentence_parts, words, normalized_stream, statistics_for


def repair_spelling(text, replacements):
    return re.sub(r'(?<![\w\-])[A-Za-z]+(?![\w\-])',lambda m:replacements.get(m[0],m[0]),text)


def chinese_body(text):
    text=re.sub(r'-{10,}', '', text)
    text=re.sub(r'_{3,}', '', text)
    return clean(text)


def chapter_boundary(text, number):
    overrides={57:'he story gaes that',77:'PHACTIRE LXXVLE',81:'1he story',
               84:'s Literany',112:'9 ter cxii',117:'hapter exvii'}
    if number in overrides:
        position=text.find(overrides[number])
        if position<0:raise ValueError('Bonsall boundary marker changed: '+str(number))
        return position
    matches=[]
    for match in re.finditer(r'(?im)^.{0,20}(?:\bch[a-z]{0,4}p[a-z]{0,5}|Chpatez)[^\n]{0,45}$',text[:6000]):
        if re.search(r'(?i)next|previous|earlier|explanation|nest chapter',match[0]):continue
        # The label is a separate heading, rather than prose mentioning one.
        if not re.search(r'(?i)(?:chapter|chepter|chpatez)\W*[1ilxvcodme«¢]',match[0]):continue
        matches.append(match)
    if not matches:
        raise ValueError('Bonsall chapter heading requires review: '+str(number))
    return matches[0].start()


def trim_ocr_header(text):
    lines=text.splitlines()
    # The body generally opens with the novel's repeated narrative formula.
    start=re.search(r'(?im)^.{0,4}(?:the|he|1he) story',text[:950])
    if start:
        return text[start.start():]
    # Otherwise retain the chapter's translated couplet; removing an uncertain
    # sentence here would be worse than keeping its damaged heading.
    if lines and re.search(r'(?i)chapter|chepter|chpatez|hapter|ter cxii|PHACTIRE',lines[0]):
        lines=lines[1:]
    return '\n'.join(lines)


def clean_ocr(text):
    text=unicodedata.normalize('NFKC',text)
    text=re.sub(r'(?<=\w)-\n(?=[a-z])','',text)
    text=re.sub(r'(?m)^\s*\d{1,4}\s*$','',text)
    # Repeated scan references, never arbitrary numerals inside narrative.
    text=re.sub(r'(?im)^\s*[)\'" (]*(?:Bk\.?\s*)?[IV1l]{1,4}[., ]+[pP][., ]*\d{1,4}[^\n]{0,12}$','',text)
    text=re.sub(r'(?<=[.,;:!?])(?=[A-Za-z])',' ',text)
    return clean(text)


def capture(book):
    from pipeline import dream as chapter_import
    base=HERE/book['id']/'sources'
    paths=[base/name for name in ('dream-chinese.txt','dream-joly-1.txt','dream-joly-2.txt')]
    old=chapter_import(book,paths)
    english={r['chapter']:r['text'].split('ERRATA',1)[0].strip() for r in old['english']}
    # PG's errata are an apparatus, and explicitly identify their correction.
    errata=[]
    for path in paths[1:]:
        for match in re.finditer(r'(?m)^\s*([IVXLC]+)\s+(?:page|"|\d)[^\n]*?:\s*([^\n]+?)\s+_not_\s*([^\n]+)',read_text(path)):
            chapter=f'{roman_number(match[1]):03}';right,wrong=match[2].strip(),match[3].strip()
            if '\n' in wrong or not right or not wrong:continue
            text=english.get(chapter,'')
            # Restrict application to a unique, whole-token erroneous reading.
            pattern=r'(?<!\w)'+re.escape(wrong)+r'(?!\w)'
            if len(re.findall(pattern,text))==1:
                english[chapter]=re.sub(pattern,lambda _:right,text)
                errata.append(dict(chapter=chapter,before=wrong,after=right,source=path.name+' errata'))
    raw={n:read_text(base/'bonsall'/f'{n:03}.txt') for n in range(57,121)}
    boundaries={n:chapter_boundary(text,n) for n,text in raw.items()}
    offsets={str(n):dict(file=f'bonsall/{n:03}.txt',sha256=digest(base/'bonsall'/f'{n:03}.txt'),
        start=offset,marker=raw[n][offset:offset+90]) for n,offset in boundaries.items()}
    for n in range(57,121):
        text=raw[n][boundaries[n]:]
        if n<120:text+='\n'+raw[n+1][:boundaries[n+1]]
        english[f'{n:03}']=clean_ocr(trim_ocr_header(text))
        paths.append(base/'bonsall'/f'{n:03}.txt')
    # Source italics are Markdown-like underscores, not words of the novel.
    english={key:re.sub(r'_([^_]+)_',r'\1',text) for key,text in english.items()}
    originals={r['chapter']:chinese_body(r['ot']) for r in old['records']}
    write(base/'dream-reviewed-chapters.json',dict(originals=originals,english=english,
        boundary_offsets=offsets,errata_corrections=errata,recipe_sha256=digest(Path(__file__)),
        inputs=[dict(path=str(p.relative_to(base)),sha256=digest(p)) for p in paths],
        note='Raw OCR retained. Physical scan files often include the preceding chapter’s last page; these prefixes are reattached to that chapter. The prefix before chapter 57 belongs to chapter 56, already supplied by Joly, and is not duplicated. Gutenberg errata are excluded from the narrative; uniquely identifiable corrections are applied. OCR spelling beyond these explicit repairs remains provisional.'))
    return originals,english,paths,offsets,errata


def acquire(book):
    base=HERE/book['id']/'sources'
    capture_path=base/'dream-reviewed-chapters.json'
    captured=read_json(capture_path,{})
    if captured.get('recipe_sha256')==digest(Path(__file__)) and captured.get('inputs') and all(
            data_exists(base/s['path']) and digest(base/s['path'])==s['sha256'] for s in captured['inputs']):
        originals,english=captured['originals'],captured['english']
        paths=[base/name for name in ('dream-chinese.txt','dream-joly-1.txt','dream-joly-2.txt')]+data_glob(base/'bonsall', '*.txt')
    else:
        originals,english,paths,_,_=capture(book)
    corrections=base/'dream-ocr-corrections.json'
    repair_counts=Counter()
    if data_exists(corrections):
        replacements=read_json(corrections)['replacements']
        for key,text in english.items():
            if int(key)>=57:
                repair_counts.update(m[0] for m in re.finditer(r'(?<![\w\-])[A-Za-z]+(?![\w\-])',text) if m[0] in replacements)
        english={key:repair_spelling(text,replacements) if int(key)>=57 else text for key,text in english.items()}
        paths.append(corrections)
    plans=[]
    for chapter in sorted(originals):
        original=sentence_parts(originals[chapter],True)
        translated=english_units(english[chapter])
        plans.append((chapter,original,translated))
    rows=[];cache=Embeddings()
    try:
        cache.prepare([text for _,a,b in plans for text in a+b])
        for chapter,original,translated in plans:
            print('Reviewing Dream',chapter,len(original),len(translated),'source/English clauses',flush=True)
            for number,(a,b,c,d,score) in enumerate(concordance(original,translated,cache),1):
                rows.append(dict(division='01-dream-of-the-red-chamber',chapter=chapter,unit=str(number),
                    ot=clean(' '.join(original[a:b])),nt=clean(' '.join(translated[c:d])),
                    alignment='chapter-verified-monotonic-clause-concordance',alignment_score=score,boundary_review=True,
                    source_segments=[a+1,b],translation_segments=[c+1,d],
                    source_references=[dict(original_clauses=[a+1,b],english_clauses=[c+1,d],
                        translator='H. Bencraft Joly' if int(chapter)<57 else 'Bramwell Seaton Bonsall')],
                    translator='H. Bencraft Joly' if int(chapter)<57 else 'Bramwell Seaton Bonsall'))
            selected=[r for r in rows if r['chapter']==chapter]
            for field,expected in [('ot',originals[chapter]),('nt',english[chapter])]:
                if normalized_stream(selected,field)!=re.sub(r'\s+','',expected):
                    raise ValueError('Dream review lost '+field+' chapter '+chapter)
    finally:
        cache.close()
    paths.append(capture_path)
    return dict(schema=1,book=book['id'],complete=True,records=rows,
        sources=[dict(path=str(p.relative_to(base.parent)),sha256=digest(p)) for p in paths],
        note='All 120 chapters. Joly 1–56: Gutenberg errata removed from the story and explicit, uniquely identifiable errata applied. Bonsall 57–120: physical scan prefixes reattached to the preceding chapter before alignment; raw OCR and exact boundary offsets retained. Chinese separator markup removed. Complete cleaned chapter streams conserved through a new clause-level multilingual concordance. '+str(sum(repair_counts.values()))+' recorded repairs to recurrent OCR spellings; ambiguous words and names remain for review. Bonsall OCR still requires proofreading; it is not a verified modern transcription.',
        editorial_review=dict(recipe='dream-source-review-2026-10-27-v1',after=statistics_for(rows),
            ocr_repair_tokens=sum(repair_counts.values()),ocr_repairs=dict(repair_counts),
            conservation='Chinese and English character streams verified separately in each of 120 cleaned source chapters.'))
