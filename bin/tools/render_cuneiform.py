#!/usr/bin/env python3
"""Explicit source preparation; does not build or publish a book."""
import pathlib,json,requests,concurrent.futures,urllib.parse,re
root=pathlib.Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0,str(root/'bin'))
from pipeline import locked, write, read_json
from storage import data_exists
def process(book):
 base=root/book/'sources';data=read_json(base/'ebl-edition.json');cache=base/'cuneiform-cache';cache.mkdir(exist_ok=True)
 tasks=[(str(t['number'])+'.'+str(i),line) for t in data['tablets'] for i,line in enumerate(t['lines'],1) if line.get('witness_atf')]
 def f(pair):
  key,line=pair;p=cache/(key+'.json')
  if data_exists(p):
   old=read_json(p)
   if old.get('atf')==line['witness_atf'] and old.get('text'):return key,old
  atf=line['witness_atf'];text=re.sub(r'[\[\]⌈⌉⌊⌋#?!<>*]','',atf)
  text=text.lower().replace('ḫ','h').replace('ₓ','x')
  text=re.sub(r'![a-z]+', '', text)
  text=re.sub(r'[°\\|:]',' ',text)
  text=' '.join(text.split())
  url='https://www.ebl.lmu.de/api/signs/transliteration/'+urllib.parse.quote(text,safe='')
  try:
   r=requests.get(url,timeout=40);r.raise_for_status();entries=r.json();out=[];unknown=0
   for e in entries:
    codes=e.get('unicode',[])
    if codes==[9999]:out.append(' ')
    elif codes:out.extend(chr(c) for c in codes if 0<=c<=0x10ffff)
    else:unknown+=1;out.append('x')
   result={'text':''.join(out),'unknown_signs':unknown,'atf':atf,'url':url}
  except Exception as e:result={'text':'','error':str(e),'atf':atf,'url':url}
  write(p,result);return key,result
 result={}
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  for n,(key,value) in enumerate(pool.map(f,tasks),1):
   result[key]=value
   if n%100==0:print(book,n,'/',len(tasks),flush=True)
 with locked(root/book):write(base/'cuneiform.json',result)
 print(book,'finished',sum(bool(v['text']) for v in result.values()),len(result),flush=True)
for b in ['babylon-gilgamesh','babylon-enuma-elish']:process(b)
