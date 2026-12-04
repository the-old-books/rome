#!/usr/bin/env python3
"""Verify the current local draft package from recorded build evidence. No builds."""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
import sys

from pipeline import CATALOG,HERE,check_generated,digest,edition_identity,read_json,readme,validate,write
from publishing import page_limits,cover_geometry

STAGES=('pdf','ebook','kdp','lulu','kdp-hardcover','lulu-hardcover')
REQUIRED=set(STAGES)|{'pdf-bw','ebook-bw'}


def audit(book):
    root=HERE/book['id'];data=read_json(root/'corpus.json',{})
    validate(data,require_ready=True);check_generated(book)
    if book['civilization']=='india':
        for row in data['records']:
            if not row.get('ot_devanagari') or re.search('[\U00011000-\U0001107f]',row['ot_devanagari']):
                raise ValueError('Devanagari archive missing or contaminated by display-script conversion')
    report=read_json(root/'build-report.json',{})
    if report.get('edition_sha256')!=edition_identity(book):raise ValueError('build report is absent or stale')
    missing=sorted(name for name in REQUIRED if report.get('stages',{}).get(name,{}).get('status')!='passed')
    if missing:raise ValueError('unfinished targets: '+', '.join(missing))
    artifacts=report.get('artifacts',{})
    if not artifacts:raise ValueError('artifact inventory is absent')
    for relative,record in artifacts.items():
        path=root/relative
        if not path.resolve().is_relative_to(root.resolve()) or not path.is_file() or path.stat().st_size!=record['bytes'] or digest(path)!=record['sha256']:
            raise ValueError('artifact changed or missing: '+relative)
    volumes=read_json(root/'volumes.json');pages={}
    for provider in ('kdp','lulu'):
        for binding in ('paperback','hardcover'):
            for suffix in (('-bw',) if binding=='paperback' else ('',)):
                path=root/'pub'/provider/f"{book['slug']}-{binding}-7x10{suffix}-manifest.json"
                manifest=read_json(path,{})
                if len(manifest.get('volumes',[]))!=len(volumes):raise ValueError('publication manifest has the wrong volume count: '+str(path))
                count=0
                for proof in manifest['volumes']:
                    profile=proof['profile'];n=proof['pages'];low,high=page_limits(profile)
                    if not low<=n<=high or n%2:raise ValueError('invalid publication page count')
                    if proof.get('edition_sha256')!=report['edition_sha256']:raise ValueError('stale publication volume')
                    expected=cover_geometry(profile,n,*proof['trim'])
                    if any(abs(proof['geometry'][k]-value)>1e-6 for k,value in expected.items()):raise ValueError('cover geometry does not match the finished interior')
                    for name,checksum in proof['files'].items():
                        if digest(path.parent/name)!=checksum:raise ValueError('publication provenance mismatch: '+name)
                    count+=n
                pages[f'{provider}-{binding}']=count
    return dict(book=book['id'],title=book['title'],units=len(data['records']),volumes=len(volumes),
                reading_pdf=str(root/'master.pdf'),epub=str(root/'ebook'/f"{book['slug']}.epub"),
                files=len(artifacts),bytes=sum(r['bytes'] for r in artifacts.values()),pages=pages)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index',action='store_true',help='Write ARTIFACTS.md and build-summary.json only when every edition passes')
    args=parser.parse_args();results=[];failures=[]
    for book in CATALOG:
        try:
            result=audit(book);results.append(result)
            print(f"{book['slug']}: all 8 targets, {result['volumes']} volume(s), {result['files']} artifacts verified",flush=True)
        except (ValueError,OSError,KeyError,TypeError) as error:
            failures.append(book['id']+': '+str(error));print(failures[-1],file=sys.stderr,flush=True)
    if failures:return 1
    if args.index:
        text='# Built draft editions\n\nEvery edition passed its eight reading PDF/EPUB and KDP/Lulu print targets: monochrome paperbacks and color hardcovers. File hashes, source/edition identity, print volume counts and page-derived wrap dimensions were checked. EPUB builds ran EPUBCheck; publication builds checked embedded/outlined fonts and PDF structure.\n\n'
        text+='These are complete captured-source draft editions. OCR, inferred passage boundaries, and final publisher-template/visual proofing remain editorial work. Each book README records its exceptions.\n\n'
        text+='| Edition | Paired blocks | Print volumes | KDP paperback pages | Reading PDF | EPUB | Print files |\n| --- | ---: | ---: | ---: | --- | --- | --- |\n'
        for book,result in zip(CATALOG,results):
            name=book['id'];slug=book['slug']
            text+=f"| [{book['title']}]({name}/README.md) | {result['units']:,} | {result['volumes']} | {result['pages']['kdp-paperback']:,} | [color]({name}/master.pdf), [B&W]({name}/master-bw.pdf) | [color]({name}/ebook/{slug}.epub), [B&W]({name}/ebook/{slug}-bw.epub) | [KDP]({name}/pub/kdp/), [Lulu]({name}/pub/lulu/) |\n"
        text+=f"\nTotal: {sum(r['units'] for r in results):,} paired blocks, {sum(r['volumes'] for r in results)} print volumes across twelve works, {sum(r['files'] for r in results):,} generated PDF/EPUB artifacts. Platform files are indexed by the manifests inside each `pub/` directory. Nothing has been uploaded to a store.\n"
        write(HERE/'ARTIFACTS.md',text);write(HERE/'build-summary.json',dict(editions=results,verified=True))
        for book in CATALOG:readme(book)
    return 0


if __name__=='__main__':sys.exit(main())
