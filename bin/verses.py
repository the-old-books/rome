"""Read Logos' three-argument Verse interface, including editable commentary.

The original and English are generated; the final argument belongs to the
editor. Hashing the rest separately lets normalization preserve those edits.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shlex


from storage import data_exists, read_text, stored_path


def edited_file_message(directory, relative, *, verse=False):
    display = Path(directory).name / Path(relative)
    corpus = stored_path(Path(directory) / 'corpus.json')
    scope = ('Text outside the third (commentary) argument of \\Verse differs '
             'from the saved normalization checksum.' if verse else
             'This generated file differs from the saved normalization checksum.')
    return (f'Normalization stopped to protect changes in {display}.\n'
            f'  {scope}\n'
            '  No generated files for this book were replaced.\n'
            f'  Inspect tracked changes from the logos directory: git diff -- {shlex.quote(str(display))}\n'
            '  The checksum does not record the previous text; Git may show no diff if the change was committed.\n'
            f'  Put intended original/English corrections in {corpus}; '
            'keep commentary in the third \\Verse argument.\n'
            '  An exact match to the corrected corpus is accepted on the next normalization. '
            'Otherwise restore the generated body after saving wanted edits.\n'
            f'  Retry from logos/: python3 bin/logos.py normalize {shlex.quote(Path(directory).name)}')

def group(text, position):
    while position < len(text) and text[position].isspace():
        position += 1
    if position == len(text) or text[position] != '{':
        raise ValueError('Expected a braced Verse argument')
    start, depth, position = position + 1, 1, position + 1
    while position < len(text):
        char = text[position]
        if char == '\\':
            position += 2
            continue
        if char == '%':
            newline = text.find('\n', position)
            position = len(text) if newline < 0 else newline + 1
            continue
        if char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if not depth:
                return start, position, position + 1
        position += 1
    raise ValueError('Unterminated Verse argument')


def parse(text):
    rows, cursor = [], 0
    pattern=re.compile(r'^\\Verse(?![A-Za-z])',re.M)
    while (match:=pattern.search(text,cursor)):
        position, args = match.end(), []
        for _ in range(3):
            start, end, position = group(text, position)
            args.append((start, end))
        rows.append(args)
        cursor=position
    return rows


def body_hash(text):
    parts, start = [], 0
    for args in parse(text):
        left, right = args[-1]
        parts.extend((text[start:left], '\n\n'))
        start = right
    parts.append(text[start:])
    return hashlib.sha256(''.join(parts).encode()).hexdigest()


def comments(directory, *, expected=None, allow_missing=False):
    """Recover notes only from a verified body and stable source-unit mapping.

    During normalization, an exact match to the newly rendered corpus can also
    prove safety when an older checksum is stale. This never accepts a text
    edit merely because it was committed to Git.
    """
    import json
    path = Path(directory) / 'editable-tex.json'
    result = {}
    saved = json.loads(read_text(path)) if data_exists(path) else {}
    expected = expected or {}
    for relative, entry in {**expected, **saved}.items():
        if not data_exists(directory / relative):
            if allow_missing:
                continue
            raise ValueError('Generated chapter is missing: ' + relative + '; run make normalize')
        text = read_text(directory / relative)
        fresh = expected.get(relative, {})
        body = body_hash(text)
        verified = body == entry['body_sha256']
        recovered = (fresh.get('units') == entry['units'] and
                     body == fresh.get('body_sha256'))
        if not verified and not recovered:
            raise ValueError(edited_file_message(directory, relative, verse=True))
        rows = parse(text)
        if len(rows) != len(entry['units']):
            raise ValueError('Verse count differs from editable index: ' + relative)
        for unit, args in zip(entry['units'], rows):
            left, right = args[-1]
            if text[left:right].strip():
                result[tuple(unit)] = text[left:right]
    return result
