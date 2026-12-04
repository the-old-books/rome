#!/usr/bin/env python3
"""Explicit source preparation; does not build or publish a book."""
import pathlib,requests,concurrent.futures,subprocess,os,json,tempfile,re,time
LOGOS=pathlib.Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0,str(LOGOS/'bin'))
from pipeline import locked, write
from storage import data_exists, read_text
root=LOGOS/'china-dream-of-the-red-chamber/sources/bonsall';root.mkdir(exist_ok=True)
def work(n):
 stem=root/f'{n:03}';out=stem.with_suffix('.txt');pdf=stem.with_suffix('.pdf');url=f'https://web.archive.org/web/20120621042836id_/http://lib.hku.hk/bonsall/hongloumeng/{n}.pdf'
 if data_exists(out) and len(read_text(out))>3000:return
 for attempt in range(4):
  try:
   if not pdf.exists():
    r=requests.get(url,timeout=180);r.raise_for_status()
    if not r.content.startswith(b'%PDF-'):raise ValueError('not PDF')
    temporary=pdf.with_suffix('.pdf.download');temporary.write_bytes(r.content);temporary.replace(pdf)
    write(stem.with_suffix('.json'),{'url':url,'resolved_url':r.url,'capture':'archived HKU Bonsall scan; local Tesseract eng OCR at 160 dpi'})
   with tempfile.TemporaryDirectory(prefix='logos-ocr-') as td:
    tmp=pathlib.Path(td);subprocess.run(['pdftoppm','-r','160','-gray','-png',str(pdf),str(tmp/'page')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    chunks=[]
    for img in sorted(tmp.glob('page-*.png')):
     result=subprocess.run(['tesseract',str(img),'stdout','-l','eng','--psm','3'],env={**os.environ,'OMP_THREAD_LIMIT':'1'},check=True,capture_output=True,text=True)
     chunks.append(result.stdout)
    text='\n\n'.join(chunks)
    if len(text)<3000:raise ValueError('OCR unexpectedly short')
    with locked(LOGOS/'china-dream-of-the-red-chamber'):write(out,text)
   print(n,'OCR',len(text),flush=True);return
  except Exception as e:
   print(n,'retry',attempt,str(e),flush=True)
   time.sleep(10*(attempt+1))
 raise RuntimeError(f'Bonsall {n} unavailable')
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(work,range(57,121)))
