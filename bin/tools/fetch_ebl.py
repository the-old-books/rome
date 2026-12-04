#!/usr/bin/env python3
"""Recover the full public eBL display snapshots used by project_ebl.py."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time
import requests
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from storage import data_exists, read_json, write

ROOT=Path(__file__).resolve().parents[2]
ROMAN=('I','II','III','IV','V','VI','VII','VIII','IX','X','XI','XII')


def fetch(task):
    book,index,name=task
    path=ROOT/book/'sources'/f'ebl-{name}.json'
    if data_exists(path):
        try:
            if 'lines' in read_json(path):return
        except (ValueError,OSError):pass
    url=f'https://www.ebl.lmu.de/api/texts/L/1/{index}/chapters/Standard%20Babylonian/{name}/display'
    error=None
    for attempt in range(3):
        try:
            response=requests.get(url,timeout=180)
            response.raise_for_status()
            data=response.json()
            if 'lines' not in data:raise ValueError('Chapter response lacks lines')
            write(path,data)
            print(book,name,len(data['lines']),'source entries',flush=True)
            return
        except (requests.RequestException,ValueError) as failure:
            error=failure
            time.sleep(2*(attempt+1))
    raise RuntimeError(f'{url}: {error}')


if __name__=='__main__':
    tasks=[(book,index,name) for book,index,count in [('babylon-gilgamesh',4,12),('babylon-enuma-elish',2,7)] for name in ROMAN[:count]]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(fetch,tasks))
