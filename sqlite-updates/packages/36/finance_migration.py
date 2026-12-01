"""Independent integer-kopeck compatibility check, Python stdlib only."""
import re
from decimal import Decimal
KEYS='count contract paid expected cost fee logistics other common expenses profitBefore tax operatingExpenses profitAfter'.split()
TAX_KEYS={'tax','operatingExpenses','profitAfter'}
def amount(x, empty=True):
 s='' if x is None else str(x)
 if empty and not s.strip():return 0
 s=re.sub(r'[\s₽]','',s).replace(',','.',1)
 if not re.fullmatch(r'\d+(?:\.\d{1,2})?',s):raise ValueError('Некорректная сумма')
 n=int(Decimal(s)*100)
 if n>90000000000000:raise ValueError('Слишком большая сумма')
 return n
def rate(f,y):
 if y==2026:return 500
 r=f.get('rates',{}).get(str(y));return r*100 if type(r) is int and r in (5,15) else None
def round_tax(n,bp):return (max(0,n)*bp+5000)//10000
def active(r):return r.get('deleted') is not True and str(r.get('check','')).strip().lower()!='удалён' and str(r.get('status','')).strip().lower()!='удалён'
def rows_for(records,y):
 for r in records:
  if not active(r) or str(r.get('year'))!=str(y) or r.get('check')!='OK':continue
  try:
   m=int(r.get('month',0))
   if not 1<=m<=12:continue
   a=amount(r.get('amount'),False);c,f,l,o=(amount(r.get(k)) for k in ('cost','fee','logistics','other'))
   tax=amount(r.get('taxAmount'),False) if str(r.get('taxAmount') or '').strip() else None
  except (ValueError,TypeError):continue
  yield r,m,a,c,f,l,o,tax

def calc(records,y,finance,legacy):
 bp=rate(finance,y);months=[dict.fromkeys(KEYS,0) for _ in range(12)];bases=[0]*12;manual=[0]*12;unknown=set()
 for r,month,a,c,f,l,o,tax in rows_for(records,y):
  i=month-1;m=months[i];m['count']+=1;m['contract']+=a;m['cost']+=c;m['fee']+=f;m['logistics']+=l;m['other']+=o
  paid=str(r.get('status','')).lower()=='оплачен';m['paid' if paid else 'expected']+=a
  base=a-c-f-l-o
  if tax is not None:manual[i]+=tax
  elif legacy:bases[i]+=base
  else:
   historical=r.get('taxRateSnapshot');b=historical*100 if paid and type(historical) is int and historical in (5,15) else bp
   if b is None and base>0:unknown.add(i)
   elif b is not None:manual[i]+=round_tax(base,b)
 for e in finance.get('retainedExpenses',[]):
  if str(e.get('year'))!=str(y):continue
  i=int(e['month'])-1
  if not 0<=i<12:continue
  for k in ('fee','logistics','other'):
   n=amount(e.get(k));months[i][k]+=n
   if legacy:bases[i]-=n
 for e in finance.get('expenses',[]):
  d=str(e.get('date',''))
  if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',d) or int(d[:4])!=y:continue
  i=int(d[5:7])-1
  if not 0<=i<12:continue
  n=amount(e['amount'],False)
  if n<=0:raise ValueError('Недопустимый общий расход')
  months[i]['common']+=n
 for i,m in enumerate(months):
  m['expenses']=sum(m[k] for k in ('cost','fee','logistics','other','common'));m['profitBefore']=m['contract']-m['expenses']
  tax=(None if bp is None else manual[i]+round_tax(bases[i]-m['common'],bp)) if legacy else (None if i in unknown else manual[i])
  m['tax']=tax;m['operatingExpenses']=None if tax is None else m['fee']+m['logistics']+m['other']+tax;m['profitAfter']=None if tax is None else m['profitBefore']-tax
 total={k:None if any(m[k] is None for m in months) else sum(m[k] for m in months) for k in KEYS}
 return months+[total]

def compare(before,after,fb,fa):
 years=sorted({int(r['year']) for r in before}|{int(x['date'][:4]) for x in fb.get('expenses',[])}|{int(x['year']) for x in fb.get('retainedExpenses',[])})
 result=[]
 for y in years:
  a,b=calc(before,y,fb,True),calc(after,y,fa,False);differences=[];allowed=set();bp=rate(fb,y)
  for i,(x,z) in enumerate(zip(a,b)):
   m=i+1 if i<12 else 0;ds=[k for k in KEYS if x[k]!=z[k]]
   if not ds:continue
   delta=z['tax']-x['tax'] if x['tax'] is not None and z['tax'] is not None else None
   rounding=delta is not None and all(k in TAX_KEYS and type(x[k]) is int and type(z[k]) is int and abs(z[k]-x[k])<=1 and z[k]-x[k]==(-delta if k=='profitAfter' else delta) for k in ds)
   if rounding and m:
    rounding=bp is not None and x['common']==0 and not any(str(e.get('year'))==str(y) and int(e['month'])==m and any(amount(e.get(k))!=0 for k in ('fee','logistics','other')) for e in fb.get('retainedExpenses',[]))
    if rounding:
     manual=base=by_contract=0
     for r,month,A,C,F,L,O,tax in rows_for(before,y):
      if month!=m:continue
      if tax is not None:manual+=tax;continue
      n=A-C-F-L-O
      if n<0:rounding=False;break
      base+=n;by_contract+=round_tax(n,bp)
     rounding=rounding and x['tax']==manual+round_tax(base,bp) and z['tax']==manual+by_contract
    if rounding:allowed.add(m)
   elif rounding:rounding=all(a[j]['tax']==b[j]['tax'] or j+1 in allowed for j in range(12))
   differences.extend(dict(month=m,field=k,before=x[k],after=z[k],allowedRounding=bool(rounding)) for k in ds)
  result.append(dict(year=y,differences=differences))
 return result
