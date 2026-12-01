"""Offline migration prototype. Source read-only, destination must not exist.
Not a production updater: preserve old shipment costs, stock valuation,
financial totals, or records. No customer data is bundled.
"""
import argparse,copy,importlib.util,json,os,re,sqlite3,subprocess,sys,tempfile,hashlib
from pathlib import Path
from contextlib import closing
from decimal import Decimal
BASE=Path(__file__).resolve().parent

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
old=load('old_core',BASE/'core034.py');import core as new
def check(ok,msg):
 if not ok:raise ValueError(msg)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def conn(path):return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
def legacy_line(e):return [(x['product'],x['quantity'],x['cents']) for x in e['lines']]
def balances(s):return {x['product']:{k:v for k,v in x.items() if k!='lots'} for x in s['items']}
def profile(path):
 fields=('name','shortName','inn','ogrn','address','phone','email','bank','account','bik','corr','signer')
 empty={k:'' for k in fields};p1=dict(empty,name='Организация №1',shortName='Орг. 1',revision=0);p2=dict(empty,revision=0)
 if path:
  s=path.read_text(encoding='utf-8-sig');pairs=dict(re.findall(r"\[\s*'([^'\\]*)'\s*,\s*'([^'\\]*)'\s*\]",s))
  labels={'name':'Полное наименование','inn':'ИНН','ogrn':'ОГРНИП','address':'Адрес регистрации','phone':'Телефон','email':'E-mail','bank':'Банк','account':'Расчётный счёт','bik':'БИК','corr':'Корреспондентский счёт'}
  check(all(x in pairs for x in labels.values()),'Не удалось однозначно прочитать локальную карточку организации')
  p1.update({k:pairs[v] for k,v in labels.items()});p1['shortName']='ИП';p1['signer']=p1['name'].removeprefix('Индивидуальный предприниматель ').strip()
 return {'1':p1,'2':p2}
def financial_compare(records_before,records_after,finance_before,finance_after):
 from finance_migration import compare
 return compare(records_before,records_after,finance_before,finance_after)

def migrate(source,destination,profile_path=None):
 source=source.resolve();destination=destination.resolve();check(source.is_file(),'Исходная база отсутствует');check(not destination.exists(),'Файл назначения существует; перезапись запрещена');check(source!=destination,'Перезапись исходной базы запрещена')
 beforehash=digest(source);temp=None
 try:
  with closing(conn(source)) as src:
   check(src.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not src.execute('PRAGMA foreign_key_check').fetchall(),'Исходная база повреждена')
   check(old.snapshot(src,'two_org_test_schema') is None and old.snapshot(src,'organizations') is None,'База уже содержит новую структуру')
   events=old.raw_events(src);stored=old.snapshot(src,'stock');inv,phases,legacy=old.model(events)
   check(legacy==stored,'Старый склад не совпадает с журналом')
   marker=new.event('fifoTransition',note='Переходный остаток FIFO; историческая стоимость сохранена',legacyCount=len(events))
   _,newphases,fifo=new.model(events+[marker])
   check(legacy['phases']==fifo['phases'] and legacy['returned']==fifo['returned'],'Расхождение статусов складских операций')
   check(balances(legacy)==balances(fifo),'Переход FIFO меняет стоимость/количество исторического остатка')
   check(all(legacy_line(a)==legacy_line(b) for a,b in zip(legacy['events'],fifo['events'][:-1],strict=True)),'FIFO меняет историческую себестоимость операции')
   check(all(x['available']>=0 for x in fifo['items']),'Существуют дефицитные резервы; строгий режим R1 несовместим')
   original_rows=list(src.execute('SELECT id,deleted,payload FROM contracts ORDER BY rowid'));finance=old.snapshot(src,'finance');check(isinstance(finance,dict),'Нет финансового раздела')
   rows=[json.loads(r[2]) for r in original_rows if not r[1]];profiles=profile(profile_path)
   destination.parent.mkdir(parents=True,exist_ok=True)
   fd,name=tempfile.mkstemp(prefix='.migration-',suffix='.sqlite3',dir=destination.parent);os.close(fd);temp=Path(name)
   with closing(sqlite3.connect(temp)) as c:
    src.backup(c);c.execute('PRAGMA foreign_keys=ON');c.execute('BEGIN IMMEDIATE')
    try:
     for id,deleted,payload in original_rows:
      r=json.loads(payload);r['orgId']='1'
      if r.get('status')=='Оплачен':
       rate=5 if r['year']==2026 else finance.get('rates',{}).get(str(r['year']))
       if rate in (5,15):r['taxRateSnapshot']=rate
       else:check(bool(r.get('taxAmount')),'Неизвестна историческая ставка оплаченного контракта')
      if newphases.get(id,{}).get('phase')=='shipped':
       val=new.fmt(Decimal(-sum(x['cents'] for x in newphases[id]['shipment']['lines']))/100)
       check(val==r['cost'],'Себестоимость контракта изменяется при FIFO');r['fifoCostKnown']=True
      c.execute('UPDATE contracts SET payload=? WHERE id=?',(new.enc(r),id))
     for seq,id,payload in c.execute('SELECT seq,id,payload FROM stock_events ORDER BY seq').fetchall():
      e=json.loads(payload)
      if e.get('contractId'):e['orgId']='1'
      c.execute('UPDATE stock_events SET payload=? WHERE seq=?',(new.enc(e),seq))
     c.execute('INSERT INTO stock_events(id,payload) VALUES (?,?)',(marker['id'],new.enc(marker)))
     newfinance=copy.deepcopy(finance)
     for k in ('expenses','retainedExpenses'):
      for e in newfinance.get(k,[]):e['orgId']='1'
     new.put(c,'finance',newfinance);new.put(c,'organizations',profiles);new.put(c,'two_org_test_schema',1)
     newstock=new.model(new.raw_events(c))[2];new.put(c,'stock',newstock)
     check(balances(stored)==balances(newstock),'Изменились остатки')
     for id,deleted,payload in original_rows:
      r=json.loads(c.execute('SELECT payload FROM contracts WHERE id=? AND deleted=?',(id,deleted)).fetchone()[0]);original=json.loads(payload)
      check(all(r.get(k)==v for k,v in original.items()),'Изменились прежние поля контракта')
     for table in ('contract_items','workbook_cells','documents'):
      check(list(c.execute('SELECT * FROM '+table+' ORDER BY rowid'))==list(src.execute('SELECT * FROM '+table+' ORDER BY rowid')),'Изменилась таблица '+table)
     for k,payload in src.execute('SELECT name,payload FROM snapshots'):
      if k not in ('finance','stock'):check(c.execute('SELECT payload FROM snapshots WHERE name=?',(k,)).fetchone()[0]==payload,'Изменился раздел '+k)
     comparison=financial_compare(rows,new.records(c),finance,newfinance)
     check(not any(not d.get('allowedRounding',False) for x in comparison for d in x['differences']),'Финансовые итоги 034 и 035-R1 различаются; требуется согласовать перенос исторического расчёта')
     check(c.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not c.execute('PRAGMA foreign_key_check').fetchall(),'Новая база повреждена');c.commit()
    except BaseException:c.rollback();raise
   check(digest(source)==beforehash,'Исходная база изменилась во время копирования')
   # Link instead of replacing, so a raced destination can never be overwritten.
   os.link(temp,destination)
   return {'contracts':len(original_rows),'active':len(rows),'events':len(events),'transition_events':1,'source_unchanged':True,'financial_comparison':comparison,'status':'passed'}
 finally:
  if temp:temp.unlink(missing_ok=True)
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);p.add_argument('destination',type=Path);p.add_argument('--profile',type=Path);a=p.parse_args();print(json.dumps(migrate(a.source,a.destination,a.profile),ensure_ascii=False,indent=2))
