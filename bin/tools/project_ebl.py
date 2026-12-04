#!/usr/bin/env python3
"""Explicit source preparation; does not build or publish a book."""
import pathlib,json,re,hashlib
root=pathlib.Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0,str(root/'bin'))
from pipeline import locked, write, read_json, digest
from storage import data_glob
rom={'I':1,'II':2,'III':3,'IV':4,'V':5,'VI':6,'VII':7,'VIII':8,'IX':9,'X':10,'XI':11,'XII':12}
def plain(parts):
 return ''.join(p.get('text',p.get('value','')) or plain(p.get('parts',[])) for p in parts)
for b in ['babylon-gilgamesh','babylon-enuma-elish']:
 base=root/b/'sources';tablets=[];captures=[];people=[]
 for path in sorted(data_glob(base, 'ebl-*.json'),key=lambda x:rom.get(x.stem[4:],99)):
  if path.stem[4:] not in rom:continue
  data=read_json(path);lines=[]
  for line in data['lines']:
   no=line['number'];num=no.get('number')
   label=str(num) if num is not None else no.get('value',no.get('type','gap'))
   if no.get('type')=='LineNumberRange':
    def number_label(x):return (x.get('prefixModifier') or '')+str(x['number'])+('′' if x.get('hasPrime') else '')+(x.get('suffixModifier') or '')
    label=number_label(no['start'])+'–'+number_label(no['end'])
   if no.get('hasPrime'):label+="′"
   label=(no.get('prefixModifier') or '')+label+(no.get('suffixModifier') or '')
   variants=line['variants'];v=next((v for v in variants if v['reconstruction']),None)
   if not v:continue
   ot=' '.join(t['value'] for t in v['reconstruction'] if t['type'] not in ('LanguageShift','MetricalFootSeparator','VerseSeparator'))
   tr=next((t for t in line.get('translation',[]) if t.get('language')=='en'),None)
   nt=plain(tr['parts']) if tr else '[English translation absent at this source line; see the adjacent passage.]'
   def quality(m):
    t=' '.join(t['value'] for t in m['line']['content']);return len(re.sub(r'[xX\[\]#?! .-]','',t)) - (10000 if '!bs' in t or '!cm' in t else 0)
   witness=max(v['manuscripts'],key=quality,default=None)
   atf=' '.join(t['value'] for t in witness['line']['content']) if witness else ''
   lines.append({'label':label,'ot':' '.join(ot.split()),'nt':' '.join(nt.split()),
                 'translation_extent':tr.get('extent') if tr else None,
                 'witness_atf':atf,'witness':{'manuscriptId':witness['manuscriptId'],'labels':witness['labels'],'line':witness['line'].get('prefix'),
                   'museum':next((m.get('museumNumber') for m in data['manuscripts'] if m['id']==witness['manuscriptId']),None)} if witness else None})
  tablet={'number':rom[path.stem[4:]],'name':path.stem[4:],'record':data['record'],'lines':lines};tablets.append(tablet)
  captures.append({'file':path.name,'sha256':digest(path),'url':f"https://www.ebl.lmu.de/api/texts/L/1/{4 if 'gilgamesh' in b else 2}/chapters/Standard%20Babylonian/{path.stem[4:]}/display"})
  for tr in data['record'].get('translators',[]):
   if tr.get('language')=='en' and tr not in people:people.append(tr)
 result={'capture':'Projection of public eBL chapter display API; reconstruction tokens and attached English preserve line identity. Full JSON retained locally.','attribution':people,'captures':captures,'tablets':tablets}
 with locked(root/b):write(base/'ebl-edition.json',result)
 print(b,len(tablets),sum(len(t['lines']) for t in tablets),people)
