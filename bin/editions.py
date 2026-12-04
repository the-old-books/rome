"""Additional complete draft editions, with preserved sources and honest indexing."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
from storage import data_exists, read_bytes, read_text

from pipeline import HERE, clean, digest, read_json, roman_number, write


def sources(book, paths):
    root=HERE/book['id']
    return [dict(path=str(p.relative_to(root)),sha256=digest(p)) for p in paths]


def envelope(book, records, paths, note, **extra):
    return dict(schema=1,book=book['id'],complete=True,records=records,
                sources=sources(book,paths),note=note,**extra)


def brahmi(corpus):
    from indic_transliteration import sanscript
    for row in corpus['records']:
        if row.get('ot_devanagari') is not None:
            continue
        if re.search('[\u0900-\u097f]',row['ot']):
            row['ot_devanagari']=row['ot']
            row['ot']=clean(sanscript.transliterate(row['ot'],'devanagari','brahmi'))
            if row.get('ot_lines'):
                row['ot_lines']=[clean(sanscript.transliterate(t,'devanagari','brahmi')) for t in row['ot_lines']]
    corpus['script_note']='Brahmi is a modern mechanical transliteration using indic-transliteration 2.3.82; upstream Devanagari is retained in ot_devanagari and source files. It is not an ancient manuscript witness.'
    return corpus


def itihasa(book):
    path=HERE/book['id']/'sources/itihasa.json'
    data=read_json(path);records=[];work=0;ordinal=0;chapter_keys=set()
    names=(['bala','ayodhya','aranya','kishkindha','sundara','yuddha','uttara'] if book['slug']=='ramayana' else
           ['adi','sabha','vana','virata','udyoga','bhishma','drona','karna','shalya','sauptika','stri','shanti','anushasana','ashvamedhika','ashramavasika','mausala','mahaprasthanika','svargarohana'])
    for volume,chapters in data.items():
        for chapter in chapters:
            source_chapter=str(chapter['chapter'])
            if source_chapter=='1':work+=1;ordinal=0
            ordinal+=1
            n=ordinal
            if work<1 or work>len(names):raise ValueError('Unexpected Itihasa book boundary')
            division=f'{work:02}-{names[work-1]}'
            key=(division,n)
            if key in chapter_keys:raise ValueError('Duplicate Itihasa chapter '+str(key))
            chapter_keys.add(key)
            if len(chapter['sn'])!=len(chapter['en']):raise ValueError('Itihasa parallel arrays differ')
            for i,(ot,nt) in enumerate(zip(chapter['sn'],chapter['en']),1):
                if not clean(ot) or not clean(nt):raise ValueError(f'Empty Itihasa pair {key}:{i}')
                records.append(dict(division=division,chapter=f'{n:03}',unit=str(i),ot=clean(ot),nt=clean(nt),
                    alignment='itihasa-published-parallel-array',source_volume=volume,
                    source_pair=i,source_chapter=source_chapter,source_subparva=chapter.get('parva'),
                    reference_kind='edition-passage-ordinal'))
    if work!=len(names):raise ValueError('Itihasa does not cover all expected books')
    return brahmi(envelope(book,records,[path],
        f'All {work} books in the ordered Itihāsa/Dutt source: {len(chapter_keys)} chapters, {len(records)} paired passages. Chapter files and passage IDs are dataset-order positions; source_chapter preserves OCR labels (including duplicates and 1O). These are not newly asserted canonical shloka numbers. OCR and the published alignment need editorial review.'))


def ebl(book):
    path=HERE/book['id']/'sources/ebl-edition.json';data=read_json(path);records=[]
    signs=read_json(HERE/book['id']/'sources/cuneiform.json',{})
    for tablet in data['tablets']:
        for i,line in enumerate(tablet['lines'],1):
            row=dict(division='01-'+book['slug'],chapter=f"{tablet['number']:02}",unit=str(i),
                     label=line['label'],source_line=line['label'],ot=line['ot'],nt=line['nt'],
                     alignment='ebl-explicit-line-translation',reference_kind='source-label-with-editorial-storage-ordinal')
            if line.get('translation_extent'):row['translation_extent']=line['translation_extent']
            key=f"{tablet['number']}.{i}"
            if signs.get(key,{}).get('text'):
                # eBL uses a private code point for an unavailable sign glyph.
                # Keep that fact explicit with the usual unread-sign x.
                value=signs[key]['text']
                row['cuneiform']=''.join('x' if 0xF0000<=ord(c)<=0x10ffff else c for c in value)
                row['unencoded_signs']=sum(0xF0000<=ord(c)<=0x10ffff for c in value)
                row['cuneiform_witness']=line.get('witness')
            records.append(row)
    expected=12 if book['slug']=='gilgamesh' else 7
    if len(data['tablets'])!=expected:raise ValueError('Missing eBL tablets')
    inputs=[path]
    if data_exists(HERE/book['id']/'sources/cuneiform.json'):inputs.append(HERE/book['id']/'sources/cuneiform.json')
    return envelope(book,records,inputs,
        f'All {expected} tablets, using eBL reconstructions and attached English. Original eBL labels (including primes, insertions and lacunae) are displayed; numeric file ordinals do not replace them. Cuneiform, where available, is a normalized rendering of the most legible attached manuscript, identified per passage; it is not the composite reconstruction.',
        edition=data['attribution'])


def aligned_rows(book,ot,nt,division,chapter,method='multilingual-monotonic-draft',pivot=None):
    from alignment import align
    if not ot or not nt:
        raise ValueError(f'Empty alignment input {division}/{chapter}: original={len(ot)}, English={len(nt)}')
    rows=align(ot,nt,book['language'].startswith('zh'),pivot)
    for i,row in enumerate(rows,1):
        row.update(division=division,chapter=chapter,unit=str(i),alignment=method,
                   reference_kind='editorial-passage',boundary_review=True)
        row['alignment_score']=row.pop('score')
    return rows


def art(book):
    from bs4 import BeautifulSoup
    root=HERE/book['id'];paths=[];records=[]
    chinese_pattern=r'^\s+(?:\d+\.\s+)+([\u3400-\u9fff\U00020000-\U000323af]+)\s*$'
    counts=(26,20,18,20,23,34,37,14,45,31,68,22,27)
    # These are printed paragraph/list differences between two editions of
    # Giles, not inferred translation boundaries. Never subdivide them by size.
    chinese_groups={1:{5:2},2:{13:2},3:{12:4},12:{6:5}}
    english_groups={3:{12:2,15:3},8:{12:2}}
    punctuation=str.maketrans({'’':"'",'‘':"'",'“':'"','”':'"','\u2060':'','\u00ad':''})
    for chapter in range(1,14):
        english_path=root/f'sources/standardebooks/{chapter:02}.xhtml'
        paths.append(english_path)
        soup=BeautifulSoup(read_text(english_path),'xml')
        section=soup.find('section',id=f'chapter-{chapter}')
        if section is None:raise ValueError(f'Missing Sunzi English chapter {chapter}')
        for note in section.find_all('a',attrs={'epub:type':'noteref'}):note.decompose()
        blocks=section.find_all(['p','ol','ul'],recursive=False)
        english=[clean(block.get_text(' ',strip=True)).translate(punctuation) for block in blocks]
        if chapter==5:
            original=[]
            for page in (89,90,91,92,93,95,96,97):
                path=root/f'sources/wikisource/page-{page}.txt';paths.append(path)
                original.extend(re.findall(chinese_pattern,read_text(path),re.M))
            # The transclusion and scan-page 94 could not be retrieved. Retain
            # these three received-text passages from the earlier full capture;
            # do not invent a transcription of the unavailable printed page.
            path=root/'sources/art-of-war-chinese.txt';paths.append(path)
            received=read_text(path).split('兵勢第五',1)[1].split('虛實第六',1)[0]
            received=re.sub(r'[^\u3400-\u9fff]','',received)
            match=re.search(r'(是故善戰者其勢險其節短)(勢如張弩節如發機)(紛紛紜紜鬥亂而不可亂也渾渾沌沌形圓而不可敗也)',received)
            if match is None:raise ValueError('Missing received Sunzi V.14–16')
            original[13:13]=list(match.groups())
        else:
            path=root/f'sources/wikisource/{chapter:02}.txt';paths.append(path)
            original=re.findall(chinese_pattern,read_text(path),re.M)
        if len(original)!=counts[chapter-1]:
            raise ValueError(f'Sunzi {chapter}: expected {counts[chapter-1]} Chinese paragraphs; found {len(original)}')
        def grouped(values,groups,separator):
            result=[];position=1
            while position<=len(values):
                end=position+groups.get(position,1)-1
                if end>len(values):raise ValueError('Sunzi paragraph group exceeds source')
                result.append((position,end,separator.join(values[position-1:end])))
                position=end+1
            return result
        ot=grouped(original,chinese_groups.get(chapter,{}),'')
        nt=grouped(english,english_groups.get(chapter,{}),' ')
        if len(ot)!=len(nt):raise ValueError(f'Sunzi {chapter}: bilingual paragraph counts differ')
        for unit,((a,b,chinese),(c,d,translation)) in enumerate(zip(ot,nt),1):
            if not translation or re.search(r'[\[\]_]|endnotes\.xhtml',translation):
                raise ValueError(f'Unexpected apparatus in Sunzi {chapter}:{unit}')
            label=str(a) if a==b else f'{a}-{b}'
            records.append(dict(division='01-art-of-war',chapter=f'{chapter:02}',unit=str(unit),
                ot=chinese,nt=translation,alignment='giles-published-bilingual-paragraphs',
                reference_kind='edition-passage-with-printed-paragraph-reference',
                source_references=[dict(label=f'Giles {chapter}.{label}',chinese_paragraphs=[a,b],english_blocks=[c,d])]))
    return envelope(book,records,paths,
        'All thirteen chapters: corrected Standard Ebooks Giles English, with endnote links excluded; Chinese from the printed bilingual Giles edition transcribed at Wikisource. Published paragraph/list boundaries are reconciled explicitly, without embeddings or length-based resegmentation. V.14–16 use the retained received Chinese capture because the scan transcription was unavailable. English quotation marks and apostrophes use plain punctuation.',
        preserve_source_boundaries=True)


def beowulf(book):
    from bs4 import BeautifulSoup
    root=HERE/book['id'];base=root/'src/old-english-texts/beowulf'
    paths=[root/'sources/beowulf-original.txt',root/'sources/beowulf-fitts.txt',root/'sources/beowulf-hall.html']
    if not data_exists(paths[0]):paths[:2]=[base/'beowulf_with_line_numbers.txt',base/'raw-data/chapters.txt']
    original={int(m[1]):clean(m[2]) for m in re.finditer(r'^(\d+) (.+)$',read_text(paths[0]),re.M)}
    if set(original)!=set(range(1,max(original)+1)):raise ValueError('Gap in Beowulf source numbering')
    starts=[int(m[1]) for m in re.finditer(r'^\d+ (\d+)',read_text(paths[1]),re.M)]
    soup=BeautifulSoup(read_text(paths[2]),'html.parser');fits=soup.select('div.fit')
    if len(fits)!=len(starts):raise ValueError('Hall/source fitt counts differ')
    records=[]
    # Source fitts provide hard boundaries; smaller passages are proportional
    # spans of complete poetic lines. Never assert an English line is an OE line.
    for f,(fit,start) in enumerate(zip(fits,starts),1):
        end=starts[f]-1 if f<len(starts) else max(original)
        for note in fit.select('sup, .sidenote, .linenum, .footnote'):note.decompose()
        en=[clean(t.get_text(' ',strip=True)) for t in fit.select('div.l')]
        en=[x for x in en if x]
        numbers=list(range(start,end+1));groups=max(1,math.ceil(len(numbers)/22))
        for j in range(groups):
            a,b=round(j*len(numbers)/groups),round((j+1)*len(numbers)/groups)
            c,d=round(j*len(en)/groups),round((j+1)*len(en)/groups)
            ns=numbers[a:b]
            records.append(dict(division='01-beowulf',chapter=f'{f:02}',unit=f'{ns[0]}-{ns[-1]}',
                ot=clean(' '.join(original[n] for n in ns)),ot_lines=[original[n] for n in ns],nt=clean(' '.join(en[c:d])),
                nt_lines=en[c:d],alignment='explicit-fitt-with-approximate-line-span',boundary_review=True,source_lines=ns))
    return envelope(book,records,paths,'Complete 43-fitt Old English witness (its labels end at 3181), paired with J. Lesslie Hall. Fitt agreement is explicit; passages of about 22 original lines use approximate internal boundaries. Hall poetic line breaks are retained. The usual 3182-line convention differs from this supplied witness.')


def aeneid(book):
    import xml.etree.ElementTree as ET
    from pipeline import TEI, tei_text
    from alignment import align, sentences
    root=HERE/book['id'];base=root/'src/canonical-latinLit/data/phi0690/phi003'
    paths=[root/'sources/aeneid-latin.xml',root/'sources/aeneid-williams.xml',root/'sources/aeneid-dryden.txt']
    if not data_exists(paths[0]):paths[:2]=[base/'phi0690.phi003.perseus-lat2.xml',base/'phi0690.phi003.perseus-eng2.xml']
    latin,english=(ET.fromstring(read_bytes(p)) for p in paths[:2])
    lb={int(e.get('n')):e for e in latin.iter(TEI+'div') if e.get('subtype')=='book' and e.get('n')}
    eb={int(e.get('n')):e for e in english.iter(TEI+'div') if e.get('subtype')=='book' and e.get('n')}
    text=read_text(paths[2]).split('*** END OF THE PROJECT GUTENBERG EBOOK')[0]
    heads=list(re.finditer(r'^ *BOOK +([IVX]+) *$',text,re.M))[-12:]
    if set(lb)!=set(range(1,13)) or set(eb)!=set(lb) or len(heads)!=12:raise ValueError('Aeneid book coverage differs')
    records=[]
    def original_text(e):
        result=e.text or ''
        for child in e:
            if child.tag!=TEI+'note':
                value=original_text(child)
                result+=('['+value+']') if child.tag==TEI+'del' else value
            result+=child.tail or ''
        return result
    for n in range(1,13):
        source={};source_labels={}
        for e in lb[n].iter(TEI+'l'):
            label=e.get('n');match=re.fullmatch(r'(\d+)([a-z]?)',label or '')
            if not match:raise ValueError('Unsupported Latin line label: '+str(label))
            position=int(match[1]);value=clean(original_text(e))
            if position in source and not match[2]:raise ValueError('Duplicate Latin line '+str(position))
            source[position]=clean(source.get(position,'')+' '+value)
            source_labels.setdefault(position,[]).append(label)
        anchors=[];current=None;buffer=[]
        def visit(e):
            nonlocal current,buffer
            if e.tag in (TEI+'note',TEI+'head',TEI+'del'):return
            label=e.get('n') if (e.tag==TEI+'div' and e.get('subtype')=='card') or (e.tag==TEI+'milestone' and e.get('unit')=='card') else None
            if label and str(label).isdigit():
                if current is not None:anchors.append((current,clean(''.join(buffer))))
                current=int(label);buffer=[]
            if e.text:buffer.append(e.text)
            for child in e:
                visit(child)
                if child.tail:buffer.append(child.tail)
        visit(eb[n])
        if current is not None:anchors.append((current,clean(''.join(buffer))))
        valid=[]
        for start,translation in anchors:
            if valid and (start<=valid[-1][0] or start>max(source)):
                valid[-1][1]+=' '+translation
            elif translation:valid.append([start,translation])
        if not valid or valid[0][0]!=min(source):raise ValueError('Aeneid pivot lacks opening Latin anchor')
        cards=[]
        for j,(start,pivot) in enumerate(valid):
            end=valid[j+1][0]-1 if j+1<len(valid) else max(source)
            numbers=[i for i in sorted(source) if start<=i<=end]
            if numbers:cards.append(dict(ot=clean(' '.join(source[i] for i in numbers)),pivot=pivot,lines=numbers))
        body=text[heads[n-1].end():heads[n].start() if n<12 else len(text)]
        if not re.match(r'^\s*THE ARGUMENT\.',body):raise ValueError('Missing Dryden argument heading')
        body=re.sub(r'^\s*THE ARGUMENT\.\s*','',body,count=1)
        if n==4:
            # This captured witness omits the blank line between the argument
            # and Book IV's explicitly identified opening poetic line.
            opening=re.search(r'^\s*But anxious cares already seiz’d the queen:',body,re.M)
            if not opening:raise ValueError('Dryden IV opening line not found')
            argument=clean(body[:opening.start()]);poem=body[opening.start():]
        else:
            paragraphs=[p.strip() for p in re.split(r'\n\s*\n',body) if p.strip()]
            argument=clean(paragraphs[0]);poem='\n\n'.join(paragraphs[1:])
        print('Aligning Aeneid book',n,flush=True)
        matched=align([c['ot'] for c in cards],sentences(poem),pivot=[c['pivot'] for c in cards])
        for j,r in enumerate(matched):
            first,last=r.pop('source_segments');numbers=[i for c in cards[first-1:last] for i in c['lines']]
            r.update(division='01-aeneid',chapter=f'{n:02}',unit=f'{numbers[0]}-{numbers[-1]}',
                source_lines=[label for i in numbers for label in source_labels[i]],ot_lines=[source[i] for i in numbers],boundary_review=True,
                alignment='perseus-latin-card-to-williams-to-dryden-semantic-pivot',alignment_score=r.pop('score'))
            if j==0:r['commentary']='Dryden’s argument: '+argument
            records.append(r)
    return envelope(book,records,paths,'All twelve books: numbered Perseus Latin, John Dryden English. Theodore C. Williams’s explicitly Latin-anchored card sections are an English semantic pivot; monotonic matching supplies draft Dryden boundaries without assuming equal line counts. Every Latin line and every word of Dryden’s poem is retained. Dryden’s arguments appear in blue.')


def html_blocks(path):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(read_text(path),'html.parser')
    start=soup.find(id='i-the-kh-ien-hexagram')
    if not start:raise ValueError('Legge hexagram heading missing')
    nodes=list(start.parent.children);return soup,nodes


def iching_layers(text):
    wenyan=[]
    marker=re.search('文言曰：',text)
    if marker:
        wenyan=[clean(text[marker.start():])]
        text=text[:marker.start()]
    pattern=r'彖曰：|象曰：|(?:初[九六]|[九六][二三四五]|上[九六]|用[九六])：'
    markers=list(re.finditer(pattern,text))
    layers={'base':[clean(text[:markers[0].start()])],'tuan':[],'xiang':[],'wenyan':wenyan}
    for i,marker in enumerate(markers):
        value=clean(text[marker.start():markers[i+1].start() if i+1<len(markers) else len(text)])
        key={'彖曰：':'tuan','象曰：':'xiang','文言曰：':'wenyan'}.get(marker[0],'base')
        layers[key].append(value)
    return layers


def numbered_parts(blocks):
    positions=[i for i,t in enumerate(blocks) if re.match(r'^[1-7S]\.\s',t)]
    if not positions:return [clean(' '.join(blocks))]
    return [clean(' '.join(blocks[:positions[0]]))]+[
        clean(' '.join(blocks[start:positions[i+1] if i+1<len(positions) else len(blocks)]))
        for i,start in enumerate(positions)]


def iching(book):
    from pipeline import iching_complete
    root=HERE/book['id'];paths=[root/'sources/i-ching-chinese.txt',root/'sources/legge-full.html',root/'sources/legge-core.json']
    old,_,_=iching_complete(paths[0]);soup,nodes=html_blocks(paths[1]);records=[];apparatus=[]
    indexed=read_json(paths[2])['readings']
    if [r['number'] for r in indexed]!=list(range(1,65)):
        raise ValueError('Legge indexed judgments are not 1–64')
    def section(ident,next_ident=None):
        start=soup.find(id=ident);result=[]
        for node in start.next_siblings:
            if not getattr(node,'name',None):continue
            if next_ident and node.get('id')==next_ident:break
            result.append(node)
        return result
    hexheads=[h for h in soup.find_all('h4') if re.match(r'^[IVXLC]+\. THE .* HEXAGRAM$',h.get_text(' ',strip=True))]
    if len(hexheads)!=64:raise ValueError('Legge: expected all 64 hexagrams')
    def roman_sections(ident,next_ident):
        result={};current=None;in_notes=False;continued_note=False
        for node in section(ident,next_ident):
            t=clean(node.get_text(' ',strip=True))
            if t.casefold()=='footnotes':
                in_notes=True
                continue
            if node.name.startswith('h'):
                if t.startswith('SECTION'):in_notes=False
                continue
            if in_notes or node.name!='p':continue
            m=re.match(r'^([IVXLC]+)(?:\.|\s)\s*',t)
            if m:
                current=roman_number(m[1]);result[current]=[];continued_note=False
            # The captured page loses its footnote heading at this one page
            # continuation. Preserve Legge's discussion and metrical paraphrase
            # as apparatus, outside the original/translation correspondence.
            if ident=='appendix-i' and current==42 and t.startswith('the first lines in each changing places.'):
                continued_note=True
            if continued_note:
                apparatus.append(dict(label='Appendix I, XLII: continued editorial note',text=t))
                continue
            if current:result[current].append(t)
        if set(result)!=set(range(1,65)):raise ValueError(f'Legge {ident}: incomplete hexagram comments')
        return result
    thwan=roman_sections('appendix-i','appendix-ii');xiang=roman_sections('appendix-ii','appendix-iii')
    wen=[[],[]];part=0;in_notes=False
    for node in section('appendix-iv','appendix-v'):
        t=clean(node.get_text(' ',strip=True))
        if node.name.startswith('h') and 'SECTION II' in t:part=1;in_notes=False
        elif t=='Footnotes':in_notes=True
        elif node.name=='p' and not in_notes:wen[part].append(t)
    for n,(original,head) in enumerate(zip(old[:64],hexheads),1):
        blocks=[]
        for node in head.next_siblings:
            if not getattr(node,'name',None):continue
            t=clean(node.get_text(' ',strip=True))
            if node.name.startswith('h') or t.casefold()=='footnotes':break
            if node.name=='p' and not t.startswith(('![','Explanation of')):blocks.append(t)
        # The Chinese witness interleaves small Xiang comments with the six
        # base lines. Separate layers before pairing: a comment must never
        # absorb the next base line or duplicate all seven English comments.
        layers=iching_layers(original['ot'])
        reading=indexed[n-1]
        numbered=[reading['judgment']]+reading['lines']+([reading['special']] if reading.get('special') else [])
        translation=[r['text'] for r in numbered]
        core_parts=layers['base']
        if len(core_parts)!=len(translation):
            raise ValueError(f'I Ching {n}: base-line counts differ ({len(core_parts)}, {len(translation)})')
        units=[]
        for i,(otext,ntext) in enumerate(zip(core_parts,translation)):
            label='Judgment' if i==0 else ('Use Nine' if n==1 else 'Use Six') if i==7 else 'Line '+str(i)
            units.append(dict(ot=otext,nt=ntext.replace('_',''),label=label,alignment='explicit-hexagram-and-line',english_source_id=numbered[i]['id']))
        if layers['tuan']:
            units.append(dict(ot=clean(' '.join(layers['tuan'])),nt=clean(' '.join(thwan[n])),label='Tuan',alignment='explicit-hexagram-commentary'))
        xiang_english=numbered_parts(xiang[n])
        xiang_original=layers['xiang']
        if len(xiang_original)!=len(xiang_english):
            xiang_original=[clean(' '.join(xiang_original))]
            xiang_english=[clean(' '.join(xiang[n]))]
        for i,(otext,ntext) in enumerate(zip(xiang_original,xiang_english)):
            units.append(dict(ot=otext,nt=ntext,label='Xiang' if len(xiang_original)==1 else 'Xiang '+str(i),alignment='explicit-hexagram-commentary'))
        if layers['wenyan']:
            if n not in (1,2):raise ValueError('Unexpected Wenyan location')
            units.append(dict(ot=clean(' '.join(layers['wenyan'])),nt=clean(' '.join(wen[n-1])),
                              label='Wenyan',alignment='explicit-hexagram-commentary'))
        for i,row in enumerate(units,1):row.update(division='01-hexagrams',chapter=f'{n:02}',unit=str(i))
        records+=units
    # The five remaining appendices match Xici I/II, Shuogua, Xugua, Zagua.
    extras=[];part=[];in_notes=False
    for node in section('appendix-iii','appendix-iv'):
        t=clean(node.get_text(' ',strip=True))
        if node.name.startswith('h') and t.startswith('SECTION'):
            if part:extras.append(clean(' '.join(part)));part=[]
            in_notes=False
        elif t.casefold()=='footnotes':in_notes=True
        elif node.name=='p' and not in_notes:part.append(t)
    if part:extras.append(clean(' '.join(part)))
    for ident,nxt in [('appendix-v','appendix-vi'),('appendix-vi','appendix-vii'),('appendix-vii',None)]:
        part=[];started=False
        for node in section(ident,nxt):
            t=clean(node.get_text(' ',strip=True))
            if t.casefold() in ('footnotes','transliteration of oriental alphabets','errata','colophon'):break
            if re.match(r'^(?:Chapter [IVXLC]+[.,]\s*)?\d+(?:[-,]\s*\d+)?\.',t):started=True
            if node.name=='p' and started:part.append(t)
        extras.append(clean(' '.join(part)))
    if len(extras)!=5:raise ValueError('Legge: five appendix matches required')
    for n,(a,b) in enumerate(zip(old[64:],extras),1):
        records.append(dict(division='02-appendices',chapter=f'{n:02}',unit='1',ot=a['ot'],nt=b,
                            label=a['heading'],alignment='explicit-appendix-section'))
    return envelope(book,records,paths,'All 64 hexagrams and Ten Wings. Judgment and six-line matches are explicit; Tuan, Xiang and Wenyan stay with their hexagrams. The five independent appendix sections retain their Chinese and English subchapter anchors, including both halves of the Orderly Sequence. Legge’s modern editorial apparatus remains in the source capture.', source_apparatus=apparatus)


def dream(book):
    from pipeline import dream as old_dream
    root=HERE/book['id'];paths=[root/'sources'/n for n in ('dream-chinese.txt','dream-joly-1.txt','dream-joly-2.txt')]
    old=old_dream(book,paths);english={r['chapter']:r['text'] for r in old['english']};records=[]
    for n in range(57,121):
        path=root/'sources/bonsall'/f'{n:03}.txt'
        if not data_exists(path):raise ValueError('Bonsall OCR not yet available: '+str(n))
        text=read_text(path)
        # Remove scan page numbers and running headers, keep every prose line.
        text=re.sub(r'^\s*\d{1,4}\s*$','',text,flags=re.M)
        text=re.sub(r'(?<=\w)-\n(?=[a-z])','',text)
        english[f'{n:03}']=clean(text);paths.append(path)
    for row in old['records']:
        ch=row['chapter'];print('Aligning Dream chapter',ch,flush=True)
        records+=aligned_rows(book,row['ot'],english[ch],row['division'],ch)
    return envelope(book,records,paths,'All 120 chapters: Joly 1–56 and Bonsall 57–120 (archived HKU scans, local Tesseract OCR). Chapter identity is explicit; multilingual monotonic passage boundaries and OCR are unreviewed. The translation changes at chapter 57 and is labeled in the edition.',
        translations={'001-056':'H. Bencraft Joly','057-120':'Bramwell Seaton Bonsall; OCR from archived HKU scans'})


def available(book):
    root=HERE/book['id'];slug=book['slug']
    return ((slug == 'gilgamesh2' and data_exists(root/'sources/george-stanzas.json')) or
        (slug in ('ramayana','mahabharata') and data_exists(root/'sources/itihasa.json')) or
        (slug in ('gilgamesh','enuma-elish') and data_exists(root/'sources/ebl-edition.json')) or
        slug in ('art-of-war','i-ching','beowulf','dream-of-the-red-chamber','aeneid'))


def acquire(book):
    if book['slug'] == 'gilgamesh2':
        from gilgamesh2 import acquire as george
        return george(book)
    if book['slug'] == 'i-ching':
        from classic_verses import apply, iching_source
        return apply(book, iching_source(book))
    cache=HERE/book['id']/'sources/draft-corpus.json'
    recipe=':'.join(digest(Path(__file__).with_name(name)) for name in ('editions.py','alignment.py','pipeline.py','sandars.py','dream_review.py','editorial.py'))
    if data_exists(cache):
        captured=read_json(cache)
        data={k:v for k,v in captured.items() if k!='_cache_recipe'}
        if captured.get('_cache_recipe')==recipe and all(data_exists(HERE/book['id']/s['path']) and digest(HERE/book['id']/s['path'])==s['sha256'] for s in data['sources']):return data
    slug=book['slug']
    from sandars import acquire as sandars
    from dream_review import acquire as reviewed_dream
    fn=itihasa if slug in ('ramayana','mahabharata') else sandars if slug=='gilgamesh' else ebl if slug=='enuma-elish' else {'art-of-war':art,'i-ching':iching,'beowulf':beowulf,'dream-of-the-red-chamber':reviewed_dream,'aeneid':aeneid}[slug]
    data=fn(book);write(cache,dict(_cache_recipe=recipe,**data));return data
