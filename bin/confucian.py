"""Received Confucian classics from frozen, explicitly bilingual sources.

Readers and Git checkouts are acquisition sources only. Import uses the hashed
captures in sources/inputs.json.gz, so normalization and publishing stay offline.
The source's sayings, dialogues, stanzas and paragraph pairs anchor a frozen
concordance of smaller verses. Import never runs an alignment model.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

from bs4 import BeautifulSoup

from pipeline import HERE, clean, digest, read_json, read_text, validate


# These are the received divisions of the captured editions, not inferred
# paragraph counts. Analects uses Legge's divisions (which differ from some
# modern editions). The Annals witness includes the Zuo-school continuation.
ANALECTS = (16, 24, 26, 26, 27, 28, 37, 21, 30, 18, 25, 24, 30, 47, 41, 14, 26, 11, 25, 3)
MENCIUS = (7, 16, 9, 14, 5, 10, 28, 33, 9, 9, 20, 16, 46, 38)
ANNALS = (76, 116, 178, 14, 233, 155, 147, 176, 276, 234, 140, 132)
DUKES = ('yin', 'huan', 'zhuang', 'min', 'xi', 'wen', 'xuan', 'cheng', 'xiang', 'zhao', 'ding', 'ai')
CJK = re.compile(r'[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]')


def record(division, chapter, unit, ot, nt, label, url, method):
    if not clean(ot) or not clean(nt):
        raise ValueError('Missing side of bilingual passage: ' + label)
    return dict(division=division, chapter=f'{chapter:02}', unit=str(unit),
                ot=clean(ot), nt=clean(nt), alignment=method,
                source_references=[dict(label=label, url=url)])


def reader_rows(text, slug, part, url):
    """Exclude Zhu Xi's notes and extract only the original and Legge columns."""
    soup = BeautifulSoup(text, 'lxml')
    result, labels = [], []
    for passage in soup.select('section[data-passage]'):
        label = passage.get('id', '')
        original = passage.select_one('[data-zh]')
        english = passage.select_one('[data-tr="legge"] [data-text]')
        if original is None or english is None:
            raise ValueError('Reader lacks original or Legge translation: ' + label)
        # Inline glossary buttons must not insert spaces into Chinese words.
        ot, nt = original.get_text(''), english.get_text(' ', strip=True)
        if slug == 'great-learning':
            chapter = 0 if label == '經' else int(label)
            division, unit = '01-great-learning', 1
        elif slug == 'doctrine-of-the-mean':
            division, chapter, unit = '01-doctrine-of-the-mean', int(label), 1
        elif slug == 'analects':
            ch, unit = label.split('.')
            if ch != part:
                raise ValueError('Analects book differs from capture: ' + label)
            division, chapter = '01-analects', int(ch)
        elif slug == 'mencius':
            ch, unit = label.split('.')
            if ch != part:
                raise ValueError('Mencius book/part differs from capture: ' + label)
            division, chapter = f'{int(ch[0]):02}-book-{ch[0]}', 'AB'.index(ch[1]) + 1
        elif slug == 'spring-and-autumn-annals':
            duke, year, unit = map(int, label.split('.'))
            if str(duke) != part:
                raise ValueError('Annals duke differs from capture: ' + label)
            chapter = year
            division = f'{duke:02}-duke-{DUKES[duke-1]}'
            if duke == 12 and (year > 14 or year == 14 and unit > 1):
                division = '13-zuo-school-continuation'
        else:
            raise ValueError('Unknown Confucian reader: ' + slug)
        row = record(division, chapter, unit, ot, nt, label, url + '#' + label,
                     'published-bilingual-passage')
        if slug == 'great-learning' and chapter == 3:
            # This capture joins Legge's older ordering to Zhu Xi's Chinese
            # ordering. Rotate the two intact English blocks to match the
            # received chapter; retain exact capture offsets and every word.
            pivot = row['nt'].index('In the Book of Poetry, it is said, "The royal domain')
            row['capture_english_order'] = [[pivot, len(row['nt'])], [0, pivot]]
            row['nt'] = clean(row['nt'][pivot:] + ' ' + row['nt'][:pivot])
            row['capture_correction'] = 'Great Learning III: put the resting-place passages before the Qi poem and former kings, following the captured Chinese order.'
        result.append(row)
        labels.append(label)
    if not result or len(labels) != len(set(labels)):
        raise ValueError('Reader has no passages or repeats a source label: ' + url)
    if slug in ('great-learning', 'doctrine-of-the-mean'):
        expected = ['經'] + list(map(str, range(1, 11))) if slug == 'great-learning' else list(map(str, range(1, 34)))
    elif slug in ('analects', 'mencius'):
        count = ANALECTS[int(part)-1] if slug == 'analects' else MENCIUS[(int(part[0])-1)*2 + 'AB'.index(part[1])]
        expected = [f'{part}.{i}' for i in range(1, count+1)]
    else:
        if len(labels) != ANNALS[int(part)-1]:
            raise ValueError('Annals entry coverage changed for duke ' + part)
        expected = labels
        by_year = {}
        for label in labels:
            _, year, entry = map(int, label.split('.'))
            by_year.setdefault(year, []).append(entry)
        years = (11, 18, 32, 2, 33, 18, 18, 18, 31, 32, 15, 16)[int(part)-1]
        if list(by_year) != list(range(1, years+1)) or any(v != list(range(1, len(v)+1)) for v in by_year.values()):
            raise ValueError('Annals regnal-year/entry sequence changed for duke ' + part)
    if labels != expected:
        raise ValueError('Received passage coverage changed: ' + url)
    return result


def poetry_rows(text, url):
    # This legacy HTML omits closing tags; lxml recovers all 305 poem headers.
    # html.parser silently nests later poems inside earlier table cells.
    soup = BeautifulSoup(text, 'lxml')
    result, poems, apparatus = [], [], []
    poem, stanza = None, 0
    for tr in soup.find_all('tr'):
        cells = tr.find_all('td', recursive=False)
        if len(cells) < 2 or cells[0].get('width') != '270' or cells[1].get('width') != '510':
            continue
        if cells[0].find('h3'):
            continue
        first = re.match(r'^(\d+)\.\s*', cells[0].get_text(' ', strip=True))
        if first:
            poem, stanza = int(first[1]), 0
            poems.append(poem)
            for cell in cells[:2]:
                for title in cell.find_all('b'):
                    title.decompose()
        ot, nt = [clean(cell.get_text(' ', strip=True)) for cell in cells[:2]]
        if '\u200b' in ot or '\u200b' in nt:
            apparatus.append(dict(kind='capture-cleanup', poem=poem, stanza=stanza+1,
                                  reason='Remove invisible U+200B HTML word-break marker'))
            ot, nt = ot.replace('\u200b', ''), nt.replace('\u200b', '')
        if first:
            ot = re.sub(r'^\d+\.\s*', '', ot)
        if not ot and not nt:
            continue
        if not nt and re.search(r'無辭', ot):
            apparatus.append(dict(kind='lost-ode-title', ot=ot, url=url))
            continue
        if poem is None:
            raise ValueError('Poetry stanza precedes its poem header')
        stanza += 1
        division = ('01-lessons-from-states' if poem <= 160 else '02-minor-odes' if poem <= 234
                    else '03-major-odes' if poem <= 265 else '04-hymns-of-zhou' if poem <= 296
                    else '05-hymns-of-lu' if poem <= 300 else '06-hymns-of-shang')
        row = record(division, poem, stanza, ot, nt, f'Mao {poem}, stanza {stanza}', url,
                     'published-bilingual-stanza')
        row['chapter'] = f'{poem:03}'
        result.append(row)
    if poems != list(range(1, 306)):
        raise ValueError('Poetry must contain all 305 extant poems exactly once')
    return result, apparatus


def notes_pairs(text):
    """Alternating Chinese/English paragraphs in the Chinese Notes capture."""
    pairs, apparatus, original, english = [], [], [], []
    lines = []
    for raw in text.splitlines():
        line = clean(raw)
        if not line:
            continue
        if line.startswith(('<p>Source:', '本作品在全世界', 'English translation:')):
            break
        if line.startswith('《') and '》' in line and re.search('[A-Za-z]{3}', line):
            apparatus.append(line)  # Chapter title, not its first sentence.
            continue
        if re.fullmatch(r'[A-Za-z ]+:', line):
            continue  # A repeated source-column label such as "Qu Li I:".
        line = re.sub(r'\[p\.\s*\d+\]\s*', '', line)
        lines.append(line)
    for position, line in enumerate(lines):
        if re.search(r'作《[^。]*》[^。]*。?$', line) and (
                position == len(lines)-1 or CJK.search(lines[position+1]) and not re.search(r'[A-Za-z]{3}', lines[position+1])):
            # Keep translated prefatory sentences (e.g. Hounds of Lu), while
            # setting aside unpaired traditional notices about lost documents.
            apparatus.append(line)
            continue
        chinese = bool(CJK.search(line)) and not re.search(r'[A-Za-z]{3}', line)
        if chinese:
            if english:
                pairs.append((clean(' '.join(original)), clean(' '.join(english))))
                original, english = [], []
            original.append(line)
        else:
            if not original:
                raise ValueError('English paragraph has no preceding Chinese: ' + line[:100])
            english.append(line)
    if original:
        if not english:
            raise ValueError('Chinese paragraph lacks English: ' + clean(' '.join(original))[:100])
        pairs.append((clean(' '.join(original)), clean(' '.join(english))))
    if not pairs:
        raise ValueError('No bilingual paragraphs in Chinese Notes source')
    return pairs, apparatus


def correct(records, repairs, directory):
    """Apply only exact, independently evidenced capture corrections."""
    for repair in repairs:
        matches = [r for r in records if all(r[k] == repair[k] for k in ('division', 'chapter', 'unit'))]
        if len(matches) != 1 or matches[0][repair['field']].count(repair['before']) != 1:
            raise ValueError('Translation correction no longer matches its source')
        if repair['after'] not in clean(read_text(directory / repair['source_capture'])):
            raise ValueError('Translation correction lacks captured evidence')
        row = matches[0]
        row[repair['field']] = row[repair['field']].replace(repair['before'], repair['after'])


def yao_pairs(pairs, text):
    """Replace scan-page fragments with complete Canon of Yao paragraphs."""
    original = clean(' '.join(a for a, _ in pairs))
    original = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', original)
    soup = BeautifulSoup(text, 'lxml')
    heading = soup.find(id='the-canon-of-yo')
    english, started = [], False
    for node in heading.next_siblings:
        if not getattr(node, 'name', None):
            continue
        if node.name.startswith('h'):
            break
        value = clean(node.get_text(' ', strip=True))
        if value.startswith('Examining into antiquity,'):
            started = True
        if started and node.name == 'p':
            english.append(value)
    translation = clean(' '.join(english).replace('[paragraph continues]', ''))
    anchors = [
        ('格于上下。', '(earth) beneath.'),
        ('黎民於變時雍。', 'The result was (universal) concord.'),
        ('敬授人時。', 'seasons to be observed by the people.'),
        ('鳥獸孳尾。', "birds and beasts breed and copulate.'"),
        ('鳥獸希革。', "and change their coats.'"),
        ('鳥獸毛毨。', "their coats in good condition.'"),
        ('鳥獸氄毛。', "downy and thick.'"),
        ('庶績咸熙。」', "will be fully performed.'"),
        ('嚚訟可乎？」', "can he do?'"),
        ('象恭滔天。」', "the floods assail the heavens!'"),
        ('九載，績用弗成。', 'but the work was unaccomplished.'),
        ('否德忝帝位。」', "I should disgrace your place.'"),
    ]
    result, a, b = [], 0, 0
    for ot, nt in anchors:
        end_a = original.index(ot, a) + len(ot)
        end_b = translation.index(nt, b) + len(nt)
        result.append((clean(original[a:end_a]), clean(translation[b:end_b])))
        a, b = end_a, end_b
    result.append((clean(original[a:]), clean(translation[b:])))
    if not result[-1][0].endswith('欽哉！」') or not result[-1][1].endswith("'Be reverent!'"):
        raise ValueError('Canon of Yao capture does not end at the received chapter boundary')
    return result


def acquire(book, *, verses=True):
    directory = HERE / book['id']
    manifest_path = directory / 'sources/inputs.json'
    inputs = read_json(manifest_path)
    if not inputs:
        raise ValueError('Missing frozen Confucian source manifest: ' + str(manifest_path))
    supplements = [row for source in inputs if source['kind'] == 'supplement-pairs'
                   for row in read_json(directory / source['path'])]
    repairs = [row for source in inputs if source['kind'] == 'translation-corrections'
               for row in read_json(directory / source['path'])]
    records, apparatus, sources = [], [], []
    captured = []
    for source in inputs:
        path = directory / source['path']
        if not path.resolve().is_relative_to((directory / 'sources').resolve()):
            raise ValueError('Source capture must be inside sources/: ' + source['path'])
        if digest(path) != source['sha256']:
            raise ValueError('Frozen source checksum differs: ' + source['path'])
        sources.append(dict(path=source['path'], sha256=digest(path), url=source['url']))
        kind, slug = source['kind'], book['slug']
        if kind == 'ruism':
            records.extend(reader_rows(read_text(path), slug, source['part'], source['url']))
            captured.append(source['part'])
        elif kind == 'odes':
            rows, notes = poetry_rows(read_text(path), source['url'])
            records.extend(rows); apparatus.extend(notes); captured.append('odes')
        elif kind == 'chinese-notes':
            number = source['chapter']
            if slug == 'book-of-documents' and number in (2, 8):
                apparatus.append(dict(kind='noncanonical-source-addition', path=source['path']))
                continue
            text = read_text(path)
            for repair in supplements:
                if repair['path'] != source['path']:
                    continue
                captured_text = clean(BeautifulSoup(read_text(directory / repair['source_capture']), 'lxml').get_text(' ', strip=True))
                if text.count(repair['ot']) != 1 or repair['nt'] not in captured_text:
                    raise ValueError('Paragraph supplement no longer matches its evidence: ' + source['path'])
                text = text.replace(repair['ot'], repair['ot'] + '\n\n' + repair['nt'])
            pairs, notes = notes_pairs(text)
            if slug == 'book-of-documents' and number == 1:
                pairs = yao_pairs(pairs, read_text(directory/'sources/shu-king-legge.html'))
                apparatus.append(dict(kind='replaced-scan-page-translation',path=source['path'],
                    replacement='sources/shu-king-legge.html#the-canon-of-yo',
                    reason='Retain the Chinese stream; use complete paragraphs of the cleaner captured Legge transcription instead of broken scan pages and OCR.'))
            apparatus.extend(dict(path=source['path'], text=note) for note in notes)
            if slug == 'book-of-rites':
                division, chapter = '01-book-of-rites', number
            else:
                ordinal = number - (number > 2) - (number > 8)
                division, offset = next((name, offset) for limit, name, offset in
                    [(5, '01-yu', 0), (9, '02-xia', 5), (26, '03-shang', 9), (58, '04-zhou', 26)] if ordinal <= limit)
                chapter = ordinal - offset
            for i, (ot, nt) in enumerate(pairs, 1):
                row = record(division, chapter, i, ot, nt, f'{Path(source["path"]).stem}, paragraph {i}',
                             source['url'], 'published-bilingual-paragraph')
                if slug == 'book-of-documents' and number == 1:
                    row['alignment'] = 'reviewed-captured-paragraph-concordance'
                    row['source_references'][0]['label'] = 'shangshu001, Chinese chapter with scan-page breaks rejoined'
                    row['source_references'].append(dict(label=f'Canon of Yao, paragraph {i}',
                        url='https://tianmu.org/good-work-library/confucian/general-texts/the-shu-king-james-legge#the-canon-of-yo'))
                records.append(row)
            captured.append(number)
        elif kind not in ('witness', 'index', 'supplement', 'supplement-pairs', 'translation-corrections'):
            raise ValueError('Unknown Confucian source kind: ' + kind)
    slug = book['slug']
    expected = ([str(i) for i in range(1, 21)] if slug == 'analects' else
                [f'{i}{part}' for i in range(1, 8) for part in 'AB'] if slug == 'mencius' else
                [str(i) for i in range(1, 13)] if slug == 'spring-and-autumn-annals' else
                ['odes'] if slug == 'classic-of-poetry' else
                list(range(1, 50)) if slug == 'book-of-rites' else
                [n for n in range(1, 61) if n not in (2, 8)] if slug == 'book-of-documents' else ['1'])
    if captured != expected:
        raise ValueError('Source chapter coverage differs for ' + slug + ': ' + str(captured))
    correct(records, repairs, directory)
    sources.append(dict(path='sources/inputs.json', sha256=digest(manifest_path)))
    counts = Counter((r['division'], r['chapter']) for r in records)
    result = dict(schema=1, book=book['id'], complete=True, records=records, sources=sources,
                  preserve_source_boundaries=True, source_apparatus=apparatus,
                  capture_corrections=supplements + repairs,
                  note=f'Complete received edition: {len(records):,} published bilingual passages in {len(counts)} sections. '
                       'Source boundaries and references retained; no generated translation or sentence-count matching. '
                       'Detailed source scope and exceptions are recorded below this status block.')
    validate(result, require_ready=True)
    if verses:
        from classic_verses import apply
        result = apply(book, result)
    return result
