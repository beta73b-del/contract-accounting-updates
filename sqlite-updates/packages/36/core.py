"""Transactional SQLite domain adapter, ported from reference/server.ps1."""
import copy, json, re, sqlite3, uuid, unicodedata
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from collections import Counter
D=Decimal
DEFAULT=['Рутокен 1010','Рутокен ЭЦП 3.0 3120','Рутокен 3.0 серт ФСТЭК','Рутокен 3.0 серт ФСБ']
CLOSED=('Вручен','Оплачен'); SENT=('Отправлен',*CLOSED)
STATES=('формирование','подписать до','на подписи','заключен',*SENT)
MSK=timezone(timedelta(hours=3))
def now():return datetime.now(timezone.utc).isoformat()
def today():return datetime.now(MSK).date().isoformat()
def uid():return uuid.uuid4().hex
def s(v):return '' if v is None else str(v)
def require(ok,msg):
    if not ok:raise ValueError(msg)
def enc(v):return json.dumps(v,ensure_ascii=False,separators=(',',':'),allow_nan=False)
def money(v,required=False):
    t=s(v).strip();require(bool(t) or not required,'Введите сумму')
    if not t:return D(0)
    require(re.fullmatch(r'\d+(?:\.\d{1,2})?',t),'Сумма должна быть неотрицательной, до копеек')
    n=D(t);require(n<=900000000000,'Слишком большая сумма');return n
def fmt(n):return format(D(n).quantize(D('.01'),rounding=ROUND_HALF_UP),'f')
def qty(v,minimum=0,maximum=1000000):
    require(re.fullmatch(r'\d{1,9}',s(v)),'Введите целое количество');n=int(v);require(minimum<=n<=maximum,'Количество вне допустимого диапазона');return n
def valid_date(v,required=False):
    t=s(v);require(t or not required,'Укажите дату')
    if t:require(re.fullmatch(r'\d{4}-\d{2}-\d{2}',t) and 2020<=date.fromisoformat(t).year<=2100,'Недопустимая дата')
    return t
def txt(v,maxlen,required=False,one=False):
    t=s(v).strip();require(len(t)<=maxlen and (t or not required),'Недопустимая длина текста');require(not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]' if not one else r'[\x00-\x1f\x7f]',t),'Недопустимые символы');return t
def snapshot(c,name,default=None):
    r=c.execute('SELECT payload FROM snapshots WHERE name=?',(name,)).fetchone();return json.loads(r[0]) if r else copy.deepcopy(default)
def put(c,name,v):c.execute('INSERT INTO snapshots VALUES (?,?) ON CONFLICT(name) DO UPDATE SET payload=excluded.payload',(name,enc(v)))
def records(c):return [json.loads(r[0]) for r in c.execute('SELECT payload FROM contracts WHERE deleted=0 ORDER BY rowid')]
def record(c,id,deleted=False):
    r=c.execute('SELECT payload FROM contracts WHERE id=? AND deleted=?',(id,int(deleted))).fetchone();require(r,'Контракт не найден');return json.loads(r[0])
def write_record(c,r,deleted=False):
    c.execute('INSERT INTO contracts VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET deleted=excluded.deleted,payload=excluded.payload',(r['id'],int(deleted),enc(r)))
    c.execute('DELETE FROM contract_items WHERE contract_id=?',(r['id'],));c.executemany('INSERT INTO contract_items VALUES (?,?,?)',[(r['id'],i,enc(v)) for i,v in enumerate(r.get('items') or [])])
def raw_events(c):return [json.loads(r[0]) for r in c.execute('SELECT payload FROM stock_events ORDER BY seq')]
def event(kind,party='',note='',cid='',phase='',needs=None,lines=None,**extra):return dict(id=uid(),kind=kind,date=today(),party=party,note=note,contractId=cid,phase=phase,needs=needs or [],lines=lines or [],**extra)
def weighted(a,q):
    require(0<=q<=a['quantity'],'Недостаточный физический остаток')
    if q==a['quantity']:return a['cents']
    return int((D(a['cents'])*q/a['quantity']).quantize(D(1),rounding=ROUND_HALF_UP))
def fifo_take(a,q,allocation=None,commit=False):
    lots=a.get('lots',[])
    require(0<=q<=a['quantity'],'Недостаточный физический остаток')
    work=lots if commit else copy.deepcopy(lots)
    out=[];remaining=q
    chosen=allocation if allocation is not None else [dict(lotId=l['lotId']) for l in sorted(work,key=lot_order)]
    for part in chosen:
        if not remaining:break
        l=next((x for x in work if x['lotId']==part['lotId'] and x['quantity']>0),None)
        if l is None:
            require(allocation is None,'Партия отгрузки отсутствует');continue
        n=int(part['quantity']) if allocation is not None else min(remaining,l['quantity'])
        require(0<n<=min(remaining,l['quantity']),'Недостаточный остаток партии FIFO')
        v=weighted(l,n)
        if allocation is not None:require(v==part['cents'],'Себестоимость уже реализованной партии не может быть изменена')
        out.append(dict(lotId=l['lotId'],date=l['date'],seq=l['seq'],quantity=n,cents=v))
        l['quantity']-=n;l['cents']-=v;remaining-=n
    require(not remaining,'Недостаточный остаток партий FIFO')
    if commit:a['lots']=[l for l in work if l['quantity']]
    return sum(x['cents'] for x in out),out

def fifo_add(a,part):
    old=next((x for x in a['lots'] if x['lotId']==part['lotId']),None)
    if old:old['quantity']+=part['quantity'];old['cents']+=part['cents']
    else:a['lots'].append(copy.deepcopy(part))

def legacy_model(events):
    inv={};phases={};projected=[];seen=set();fixes={e['target']:e for e in events if e['kind'] in ('editReceipt','deleteReceipt')}
    def item(n):return inv.setdefault(n,dict(product=n,quantity=0,cents=0,reserved=0,deleted=False))
    for n in DEFAULT:item(n)
    for source in events:
        e=copy.deepcopy(source);kind=e['kind'];cid=e.get('contractId','');prev=phases.get(cid,{})
        require(e['id'] not in seen,'Повторный идентификатор складской операции');seen.add(e['id'])
        if kind=='receipt' and e['id'] in fixes:
            f=fixes[e['id']];e['lines'][0].update(quantity=f['correctedQuantity'],cents=f['correctedCents']);e['date']=f.get('correctedDate') or e['date']
            if f['kind']=='editReceipt':e['party']=f['party']
            else:e['deleted']=True
        for l in e['lines']:
            a=item(l['product']);q=int(l['quantity']);v=int(l['cents'])
            if kind in ('createProduct','editProduct'):a['characteristics']=e.get('characteristics','')
            if kind in ('createProduct','restoreProduct'):a['deleted']=False
            if kind=='deleteProduct':a['deleted']=True
            if kind in ('editReceipt','deleteReceipt'):l.update(quantity=0,cents=0);continue
            if kind=='adjust' and e.get('targetQuantity') is not None:q=e['targetQuantity']-a['quantity'];v=e['targetCents']-a['cents']
            elif kind=='ship' or kind=='adjust' and q<0:require(q<0,'Недопустимое списание');v=-weighted(a,-q)
            elif kind in ('return','cancel'):
                require(prev.get('phase')=='shipped','Нет отправки для возврата');m=[x for x in prev['shipment']['lines'] if x['product']==l['product']];require(len(m)==1 and q==-m[0]['quantity'],'Возврат не соответствует отправке');v=-m[0]['cents']
            l.update(quantity=q,cents=v);a['quantity']+=q;a['cents']+=v;require(a['quantity']>=0 and a['cents']>=0 and (a['quantity'] or a['cents']==0),'Некорректный остаток: '+l['product'])
        if cid:phases[cid]={'phase':e['phase'],'needs':e['needs'],'shipment':e if kind=='ship' else prev.get('shipment') if e['phase']=='shipped' else None,'returned':kind=='return' or bool(e.get('restoredReturned')) or (kind not in ('ship','cancel','release') and prev.get('returned',False))}
        projected.append(e)
    for p in phases.values():
        if p['phase']=='reserved':
            for n in p['needs']:item(n['product'])['reserved']+=int(n['quantity'])
    for a in inv.values():
        a['available']=a['quantity']-a['reserved'];a['shortage']=max(0,-a['available']);require(not a['deleted'] or a['quantity']==a['reserved']==0,'Удалённый товар имеет остаток или резерв')
    return inv,phases,dict(items=list(inv.values()),phases={k:v['phase'] for k,v in phases.items()},returned={k:True for k,v in phases.items() if v['returned']},events=projected)
def lot_order(l):
    # Opening stock (including returns of legacy shipments) precedes all new receipts.
    return (0 if l['lotId'].startswith('legacy:') else 1,l['date'],l['seq'],l['lotId'])

def model(events):
    inv={};phases={};projected=[];seen=set();start=0
    boundaries=[i for i,e in enumerate(events) if e['kind']=='fifoTransition']
    require(len(boundaries)<=1,'Повторный переход FIFO')
    if boundaries:
        cut=boundaries[0];marker=copy.deepcopy(events[cut]);valid_date(marker['date'],True)
        require(marker.get('legacyCount')==cut and not marker['lines'] and not marker.get('contractId'),'Некорректная граница FIFO')
        inv,phases,prior=legacy_model(events[:cut]);projected=prior['events'];seen={e['id'] for e in projected}
        require(marker['id'] not in seen,'Повторный ID перехода FIFO');seen.add(marker['id'])
        for a in inv.values():
            a['reserved']=0;a['lots']=[]
            if a['quantity']:fifo_add(a,dict(lotId='legacy:opening:'+marker['id']+'|'+a['product'],date=marker['date'],seq=cut,quantity=a['quantity'],cents=a['cents']))
        # Keep the exact old shipment value; a future return is its own legacy lot.
        for ph in phases.values():
            if ph.get('phase')=='shipped':
                ph['shipment']=copy.deepcopy(ph['shipment'])
                for line in ph['shipment']['lines']:
                    line['fifoLots']=[dict(lotId='legacy:return:'+ph['shipment']['id']+'|'+line['product'],date=marker['date'],seq=cut,quantity=-line['quantity'],cents=-line['cents'])]
        for e in projected:
            if e['kind']=='receipt':e['legacyLocked']=True
        projected.append(marker);start=cut+1
        require(not any(e.get('target') in seen for e in events[start:] if e['kind'] in ('editReceipt','deleteReceipt')),'Исторический приход закрыт переходом FIFO; используйте корректировку остатка')
    fixes={e['target']:e for e in events[start:] if e['kind'] in ('editReceipt','deleteReceipt')}
    def item(n):return inv.setdefault(n,dict(product=n,quantity=0,cents=0,reserved=0,deleted=False,lots=[]))
    for n in DEFAULT:item(n)
    for seq,source in enumerate(events[start:],start):
        e=copy.deepcopy(source);kind=e['kind'];cid=e.get('contractId','');prev=phases.get(cid,{})
        require(e['id'] not in seen,'Повторный идентификатор складской операции');seen.add(e['id'])
        if kind=='receipt' and e['id'] in fixes:
            f=fixes[e['id']];e['lines'][0].update(quantity=f['correctedQuantity'],cents=f['correctedCents']);e['date']=f.get('correctedDate') or e['date']
            if f['kind']=='editReceipt':e['party']=f['party']
            else:e['deleted']=True
        for l in e['lines']:
            a=item(l['product']);q=int(l['quantity']);v=int(l['cents'])
            if kind in ('createProduct','editProduct'):a['characteristics']=e.get('characteristics','')
            if kind in ('createProduct','restoreProduct'):a['deleted']=False
            if kind=='deleteProduct':a['deleted']=True
            if kind in ('editReceipt','deleteReceipt'):l.update(quantity=0,cents=0);continue
            if kind=='adjust' and e.get('targetQuantity') is not None:
                q=e['targetQuantity']-a['quantity'];v=e['targetCents']-a['cents'];a['lots']=[]
                if e['targetQuantity']:fifo_add(a,dict(lotId=e['id']+'|'+l['product'],date=e['date'],seq=seq,quantity=e['targetQuantity'],cents=e['targetCents']))
            elif kind=='ship' or kind=='adjust' and q<0:
                require(q<0,'Недопустимое списание');cost,allocation=fifo_take(a,-q,l.get('fifoLots'),True);v=-cost;l['fifoLots']=allocation
            elif kind in ('return','cancel'):
                require(prev.get('phase')=='shipped','Нет отправки для возврата');m=[x for x in prev['shipment']['lines'] if x['product']==l['product']];require(len(m)==1 and q==-m[0]['quantity'],'Возврат не соответствует отправке');v=-m[0]['cents']
                for part in m[0]['fifoLots']:fifo_add(a,part)
                l['fifoLots']=copy.deepcopy(m[0]['fifoLots'])
            elif q>0:fifo_add(a,dict(lotId=e['id']+'|'+l['product'],date=e['date'],seq=seq,quantity=q,cents=v))
            l.update(quantity=q,cents=v);a['quantity']+=q;a['cents']+=v;require(a['quantity']>=0 and a['cents']>=0 and (a['quantity'] or a['cents']==0),'Некорректный остаток: '+l['product'])
        if cid:phases[cid]={'phase':e['phase'],'needs':e['needs'],'shipment':e if kind=='ship' else prev.get('shipment') if e['phase']=='shipped' else None,'returned':kind=='return' or bool(e.get('restoredReturned')) or (kind not in ('ship','cancel','release') and prev.get('returned',False))}
        projected.append(e)
    for p in phases.values():
        if p['phase']=='reserved':
            for n in p['needs']:item(n['product'])['reserved']+=int(n['quantity'])
    for a in inv.values():
        require(sum(l['quantity'] for l in a['lots'])==a['quantity'] and sum(l['cents'] for l in a['lots'])==a['cents'],'Несовпадение партий FIFO')
        a['lots'].sort(key=lot_order)
        a['available']=a['quantity']-a['reserved'];a['shortage']=max(0,-a['available']);require(not a['deleted'] or a['quantity']==a['reserved']==0,'Удалённый товар имеет остаток или резерв')
    return inv,phases,dict(items=list(inv.values()),phases={k:v['phase'] for k,v in phases.items()},returned={k:True for k,v in phases.items() if v['returned']},events=projected)
def apply_events(c,events,updated_id=None):
    inv,phases,stock=model(raw_events(c)+events)
    projected={e['id']:e for e in stock['events']}
    for e in events:
        if e['kind'] in ('ship','adjust'):
            e['lines']=copy.deepcopy(projected[e['id']]['lines'])
    for e in events:c.execute('INSERT INTO stock_events(id,payload) VALUES (?,?)',(e['id'],enc(e)))
    require(all(a['available']>=0 for a in inv.values()),'Операция нарушает резервы общего склада')
    put(c,'stock',stock)
    # Planning: reservations share the same FIFO queue; actual cost is fixed on shipment.
    projected=copy.deepcopy(inv)
    queue=list(phases)
    byid={r['id']:r for r in records(c)}
    for cid in queue:
        r=byid.get(cid);p=phases[cid]
        if not r:continue
        if p.get('phase')=='shipped':
            cost=fmt(D(-sum(l['cents'] for l in p['shipment']['lines']))/100);known=True
        elif p.get('phase')=='reserved':
            known=all(projected[n['product']]['quantity']>=n['quantity'] for n in p['needs'])
            cost='0.00'
            if known:
                cents=0
                for n in p['needs']:
                    a=projected[n['product']];v,_=fifo_take(a,n['quantity'],commit=True);a['quantity']-=n['quantity'];a['cents']-=v;cents+=v
                cost=fmt(D(cents)/100)
        else:continue
        if cost!=r['cost'] or r.get('fifoCostKnown')!=known:
            r['cost']=cost;r['fifoCostKnown']=known
            if r['id']!=updated_id:r['revision']+=1
            write_record(c,r)
    return stock

def needs(r):
    counts=Counter()
    for l in r.get('items') or [r]:
        if l.get('product') and s(l.get('quantity')).isdigit() and int(l['quantity'])>0:counts[l['product']]+=int(l['quantity'])
    return [dict(product=k,quantity=v) for k,v in counts.items()]
def same_needs(a,b):return {i['product']:i['quantity'] for i in a}=={i['product']:i['quantity'] for i in b}
def ship_lines(inv,p,allow=False):
    result=[]
    for n in p['needs']:
        a=inv[n['product']];q=n['quantity'];require(q<=a['quantity'],'Недостаточный физический остаток: '+n['product']);require(allow or a['quantity']>=a['reserved'],'Часть товара зарезервирована другими контрактами');cost,allocation=fifo_take(a,q);result.append(dict(product=n['product'],quantity=-q,cents=-cost,fifoLots=allocation))
    return result
def reverse_lines(p):return [dict(product=l['product'],quantity=-l['quantity'],cents=-l['cents']) for l in p['shipment']['lines']]
def normalize_record(raw,old,inv):
    r={k:s(raw.get(k,(old or {}).get(k,''))) for k in ('platform','customer','status','product','contractNumber','contractDate','contactPerson','phone','signBy','fulfillBy','handoverDate','paymentDue','taxAmount')}
    r['year']=qty(raw.get('year'),2026,2100);r['month']=qty(raw.get('month'),1,12);require(r['year']>2026 or r['month']>=11,'Недопустимый период')
    require(r['status'] in STATES,'Некорректный статус')
    for k,n,one in [('platform',120,False),('customer',500,False),('contractNumber',100,True),('contactPerson',200,True),('phone',80,True)]:r[k]=txt(r[k],n,one=one)
    require(not r['phone'] or re.search(r'\d',r['phone']),'Введите телефон с цифрами')
    for k in ('contractDate','signBy','fulfillBy','handoverDate','paymentDue'):r[k]=valid_date(r[k],k=='handoverDate' and r['status']=='Вручен')
    if r['status']=='заключен' and not r['contractDate'] and (not old or old['status']!='заключен'):r['contractDate']=today()
    require(r['handoverDate']<=today(),'Дата вручения позже сегодняшней');require(not r['paymentDue'] or not r['handoverDate'] or r['paymentDue']>=r['handoverDate'],'Срок оплаты раньше вручения')
    lines=raw.get('items');lines=(old or {}).get('items') if lines is None else lines
    complete=True
    if lines is not None:
        require(isinstance(lines,list) and 1<=len(lines)<=50,'Укажите от 1 до 50 товарных позиций');items=[];total=D(0);count=0
        for l in lines:
            p=txt(l.get('product'),100);q=s(l.get('quantity')).strip();price=s(l.get('unitPrice')).strip();a=s(l.get('amount')).strip();require(not p or p in inv,'Выберите товар из списка')
            if q:q=str(qty(q,1))
            if price:require(money(price)>0,'Цена должна быть больше нуля');price=fmt(money(price))
            if a:require(money(a)>0,'Сумма должна быть больше нуля');a=fmt(money(a))
            if price and q:a=fmt(money(price)*int(q))
            if not p or not q or not (price or a):complete=False
            items.append(dict(product=p,quantity=q,unitPrice=price,amount=a));total+=money(a);count+=int(q or 0)
        require(count<=1000000 and total<=900000000000,'Превышен итог позиций');r.update(items=items,product=items[0]['product'],quantity=str(count),amount=fmt(total))
    else:
        require(r['product'] in inv,'Выберите товар');a=money(raw.get('amount'),True);require(a>0,'Сумма должна быть больше нуля');r.update(items=None,quantity=str(qty(raw.get('quantity'),1)),amount=fmt(a))
    for k in ('cost','fee','logistics','other'):r[k]=fmt(money(raw.get(k,(old or {}).get(k,''))))
    if r['taxAmount']:r['taxAmount']=fmt(money(r['taxAmount']))
    details=raw.get('otherDetails',(old or {}).get('otherDetails') if old and old['other']==r['other'] else ([dict(description='Без расшифровки (старые данные)',amount=r['other'])] if money(r['other']) else []));require(isinstance(details,list) and len(details)<=25,'Недопустимая детализация расходов');r['otherDetails']=[]
    for l in details:
        a=money(l.get('amount'),True);require(a>0,'Расход должен быть положительным');r['otherDetails'].append(dict(description=txt(l.get('description'),200,True,True),amount=fmt(a)))
    require(sum(money(l['amount']) for l in r['otherDetails'])==money(r['other']),'Сумма расходов не совпадает с расшифровкой')
    incomplete=not r['platform'] or not r['customer'] or not complete or r['status']=='подписать до' and not r['signBy'];require(not incomplete or r['status'] not in SENT and not r['handoverDate'],'Заполните карточку перед отправкой');r['check']='ДОПОЛНИТЬ' if incomplete else 'OK'
    require(old or r['customer'] or r['contractNumber'] or r['contactPerson'] or r['phone'] or r['contractDate'] or r['signBy'] or r['fulfillBy'] or r['paymentDue'] or int(r['quantity']) or any(money(r[k]) for k in ('amount','cost','fee','logistics','other')) or r['status']!='формирование','Введите данные контракта')
    org=raw.get('orgId',(old or {}).get('orgId','1'))
    require(org in ('1','2'),'Некорректная организация');require(not old or org==old.get('orgId','1'),'Организацию сохранённого контракта менять нельзя');r['orgId']=org
    if org=='2':r['taxAmount']=''
    if old and old.get('taxRateSnapshot') is not None and r['status']=='Оплачен':r['taxRateSnapshot']=old['taxRateSnapshot']
    if old and old.get('fifoCostKnown') is not None:r['fifoCostKnown']=old['fifoCostKnown']
    return r

def plan_record(raw,r,old,inv,phases):
    p=phases.get(r['id'],{});phase=p.get('phase');ns=needs(r);flag=raw.get('stockReserve');require(flag is None or isinstance(flag,bool),'Некорректный признак резерва');reserve=(True if not old else flag if flag is not None else phase=='reserved') and bool(ns)
    if old and old['check']=='ДОПОЛНИТЬ' and ns:reserve=True
    status=r['status'];delivered=status in CLOSED or bool(r['handoverDate']);was=old and (old['status'] in CLOSED or old['handoverDate'])
    require(status!='Оплачен' or r['handoverDate'] or old and old['status']=='Оплачен' and not old['handoverDate'],'Сначала отметьте вручение');require(not r['handoverDate'] or status in CLOSED or old and old['status']==status and old['handoverDate']==r['handoverDate'],'Дата вручения допустима только при вручении или оплате')
    def e(k,ph,n,l=None,note=''):return event(k,r['customer'],note,r['id'],ph,n,l)
    if status=='Отправлен' and phase!='shipped':
        require(old and r['check']=='OK' and old['status'] in ('заключен','Отправлен') and raw.get('shipConfirmed') is True and phase=='reserved','Сначала заключите контракт и подтвердите отправку зарезервированного товара');require(same_needs(ns,p['needs']),'Сначала сохраните изменённый резерв');return [e('ship','shipped',p['needs'],ship_lines(inv,p), 'Отправка при переводе в статус «Отправлен»')]
    if phase=='shipped':
        require(same_needs(ns,p['needs']),'Количество уже отгружено. Оформите возврат.');
        if status not in SENT and old and status!=old['status']:
            require(old['status']=='Отправлен' and not old.get('handoverDate') and status=='заключен' and not r['handoverDate'],'Отмена отправки возможна до вручения, с возвратом в статус «Заключён»')
            require(raw.get('returnStockConfirmed') is True,'Подтвердите фактический возврат всего товара на склад')
            require(r['check']=='OK','Сохраните заполненную карточку перед отменой отправки')
            r['paymentDue']=''
            return [e('cancel','reserved',p['needs'],reverse_lines(p),'Отмена отправки: товар возвращён в резерв контракта')]
        return []
    if delivered:
        require(old and was and old['handoverDate']==r['handoverDate'] and (old['status']==status or old['status']=='Вручен' and status=='Оплачен') and same_needs(needs(old),ns),'Сначала оформите отправку товара');require(bool(reserve)==(phase=='reserved'),'Сначала исправьте статус');return []
    if reserve:
        require(all(n['product'] in inv and not inv[n['product']]['deleted'] for n in ns),'Сначала восстановите товар')
        if phase!='reserved' or not same_needs(ns,p['needs']):
            prior={n['product']:n['quantity'] for n in p.get('needs',[]) } if phase=='reserved' else {}
            require(all(inv[n['product']]['available']+prior.get(n['product'],0)>=n['quantity'] for n in ns),'Недостаточно свободного товара на общем складе')
            return [e('reserve','reserved',ns)]
    elif phase=='reserved':return [e('release','released',[])]
    return []
def save_record(c,raw):
    id=s(raw.get('id')) or uid();rev=qty(raw.get('revision') or 0,0,999999999);row=c.execute('SELECT payload,deleted FROM contracts WHERE id=?',(id,)).fetchone();old=json.loads(row[0]) if row and not row[1] else None
    require(not row or old,'Контракт удалён');
    if not row:
        require(not any(l.get('id')==id for l in snapshot(c,'folders',{}).get('entries',[])) and not any(e.get('trashId')==id for e in raw_events(c) if e['kind'] in ('trashDeleteContract','trashPurgeContract')), 'ID ранее использован. Создайте новый контракт с новым ID')
    require(old or rev==0 and re.fullmatch('[a-f0-9]{32}',id),'Контракт не найден');inv,phases,_=model(raw_events(c));r=normalize_record(raw,old,inv);r.update(id=id,revision=rev+1,created=old['created'] if old else now(),updated=now())
    if old and rev!=old['revision']:
        comparable={k:v for k,v in r.items() if k not in ('created','updated','revision')}
        if rev==old['revision']-1 and all(old.get(k)==v for k,v in comparable.items()) and (raw.get('stockReserve') is None or raw['stockReserve']==(phases.get(id,{}).get('phase')=='reserved' or phases.get(id,{}).get('phase')=='shipped' and r['status'] in CLOSED)):return old
        raise ValueError('Конфликт версий. Обновите окно')
    require(r['status']!='Оплачен' or old and old['status']=='Оплачен' or raw.get('paymentConfirmed') is True,'Подтвердите фактическое получение полной оплаты')
    if old and old['status']=='Оплачен':require(raw.get('paidEditConfirmed') is True,'Подтвердите изменение оплаченного контракта')
    if r['status']=='Оплачен' and (not old or old['status']!='Оплачен'):
        rate=7 if r['orgId']=='2' else 5 if r['year']==2026 else snapshot(c,'finance',{}).get('rates',{}).get(str(r['year']))
        require(rate is not None or r['taxAmount'],'Сначала настройте ставку УСН на год или укажите налог по контракту')
        r['taxRateSnapshot']=rate
    es=plan_record(raw,r,old,inv,phases)
    for e in es:e['orgId']=r['orgId']
    write_record(c,r);apply_events(c,es,id);return record(c,id)

def stock_action(c,b):
    id=s(b.get('id'));require(re.fullmatch('[a-f0-9]{32}',id),'Некорректный ID операции');events=raw_events(c)
    if any(e['id']==id for e in events):return
    inv,phases,_=model(events);k=b.get('kind');n=txt(b.get('product'),100);party=txt(b.get('party'),200);note=txt(b.get('note'),500);e=event(k,party,note);e['id']=id
    a=inv.get(n)
    def line(q=0,v=0):return [dict(product=n,quantity=q,cents=v)]
    def price():
        v=money(re.sub(r'\s','',s(b.get('price'))).replace(',','.'),True);require(v>0,'Укажите положительную закупочную цену');return int(v*100)
    if k in ('createProduct','editProduct','deleteProduct','restoreProduct'):
        require(n,'Укажите товар');key=lambda z:''.join(ch for ch in unicodedata.normalize('NFKC',z).lower().replace('ё','е') if ch.isalnum()).replace('рутокенlite1010','рутокен1010').replace('рутокенлайт1010','рутокен1010').replace('рутокен3120','рутокенэцп303120')
        if k=='createProduct':
            require(key(n),'Укажите наименование товара')
            match=next((x for x in inv if key(x)==key(n)),None)
            if match:
                require(inv[match]['deleted'] and not any(t['type']=='product' and t['id']==match for t in trash_items(c)),'Товар уже существует');n=match
        else:require(a,'Товар не найден')
        if k in ('createProduct','editProduct'):require(k=='createProduct' or not a['deleted'],'Товар удалён');e['characteristics']=txt(b.get('characteristics'),3000)
        if k=='deleteProduct':require(n not in DEFAULT[:2] and not a['deleted'] and not a['quantity'] and not a['reserved'] and not any(r['status'] not in CLOSED and any(l['product']==n for l in needs(r)) for r in records(c)),'Товар нельзя удалить');e['deletedAtUtc']=now()
        if k=='restoreProduct':require(a['deleted'] and any(t['type']=='product' and t['id']==n for t in trash_items(c)),'Товар отсутствует в корзине')
        e['lines']=line()
    elif k in ('receipt','adjust'):
        require(a and not a['deleted'],'Сначала создайте или восстановите карточку товара');q=qty(b.get('quantity'),1 if k=='receipt' else 0,999999999);target=q
        if k=='adjust':
            if b.get('expectedQuantity') is not None:require(qty(b['expectedQuantity'],0,999999999)==a['quantity'],'Остаток изменился')
            q-=a['quantity'];require(q or b.get('setUnitPrice') is True,'Остаток не изменился')
        if k=='adjust' and b.get('setUnitPrice') is True:
            require(target>0,'Цена задаётся при положительном остатке');cost=price()*target;v=cost-a['cents'];require(q or v,'Остаток и стоимость не изменились');e.update(targetQuantity=target,targetCents=cost)
        else:v=price()*q if q>0 else -fifo_take(a,-q)[0]
        require(abs(v)<=900000000000000,'Слишком большая стоимость');e['lines']=line(q,v)
        if k=='receipt' and b.get('date'):e['date']=valid_date(b['date'],True);require(e['date']<=today(),'Дата прихода позже сегодняшней')
    elif k in ('editReceipt','deleteReceipt'):
        target=b.get('target');require(not any(e['id']==target for e in events[:next((i for i,e in enumerate(events) if e['kind']=='fifoTransition'),0)]),'Исторический приход закрыт переходом FIFO; используйте корректировку остатка');r=next((e for e in events if e['id']==target and e['kind']=='receipt'),None);require(r,'Выберите приход');prev=next((e for e in reversed(events) if e.get('target')==target and e['kind'] in ('editReceipt','deleteReceipt')),None);require(not prev or prev['kind']!='deleteReceipt','Приход уже удалён');token=prev['id'] if prev else r['id'];expected=b.get('expectedVersion');require((not expected or expected==token) and (k!='deleteReceipt' or expected),'Приход был изменён. Обновите историю');n=r['lines'][0]['product'];beforeq=prev['correctedQuantity'] if prev else r['lines'][0]['quantity'];beforec=prev['correctedCents'] if prev else r['lines'][0]['cents'];q=qty(b.get('quantity'),1,999999999) if k=='editReceipt' else 0;v=price()*q if q else 0;dt=valid_date(b.get('date') or (prev or {}).get('correctedDate') or r['date'],True);require(dt<=today() and v<=900000000000000,'Недопустимая дата или стоимость');e.update(target=target,correctedQuantity=q,correctedCents=v,correctedDate=dt,lines=line(q-beforeq,v-beforec),note=note+' · приход от '+r['date'])
    elif k in ('cancel','return'):
        raise ValueError('Возврат товара оформляется только через расторжение контракта')
    elif k=='ship':
        cid=b.get('contractId');r=record(c,cid);p=phases.get(cid);require(p and s(b.get('revision'))==s(r['revision']),'Карточка изменилась. Откройте её заново')
        require(r['check']=='OK' and r['status']=='заключен' and p['phase']=='reserved','Сначала заключите контракт и проверьте резерв');lines=ship_lines(inv,p,b.get('allowOtherReserve') is True)
        e.update(contractId=cid,party=r['customer'],orgId=r.get('orgId','1'),phase='shipped',needs=p['needs'],lines=lines)
        r.update(status='Отправлен',handoverDate='',revision=r['revision']+1);write_record(c,r)
        apply_events(c,[e],cid);return
    else:raise ValueError('Неизвестная складская операция')
    apply_events(c,[e])

def delete_record(c,b):
    require(b.get('confirmed') is True,'Подтвердите удаление карточки. Папка документов сохраняется')
    mode=b.get('mode');require(mode=='terminate','Используйте «Расторгнуть контракт». Обычное удаление недоступно')
    id=b.get('id');row=c.execute('SELECT payload,deleted FROM contracts WHERE id=?',(id,)).fetchone();require(row,'Контракт не найден');r=json.loads(row[0])
    if row[1]:
        require(s(r['revision'])==s(qty(b.get('revision'),0,999999999)+1),'Контракт уже удалён')
        prior=next(e for e in reversed(raw_events(c)) if e['kind']=='trashDeleteContract' and e['trashId']==id)
        require(prior.get('termination',False)==(mode=='terminate'),'Контракт уже удалён другим действием');return
    require(s(b.get('revision'))==s(r['revision']),'Контракт изменился')
    inv,phases,_=model(raw_events(c));p=phases.get(id,{});phase=p.get('phase');reserved=phase=='reserved';es=[];extra={}
    if mode=='terminate':
        require(b.get('settlementConfirmed') is True,'Подтвердите: деньги не поступали либо полностью возвращены заказчику')
        require(not (r['status'] in SENT or r['handoverDate']) or phase=='shipped','Статус и складская история не согласованы. Сначала проверьте карточку и движения товара')
        if phase=='shipped':
            require(b.get('returnConfirmed') is True,'Подтвердите фактический возврат ВСЕГО товара на склад')
            require(all(not inv[l['product']]['deleted'] for l in p['shipment']['lines']),'Сначала восстановите карточку товара')
            es.append(event('return',r['customer'],'Расторжение: фактический возврат товара без резерва',id,'released',[],reverse_lines(p),termination=True))
        elif reserved:es.append(event('release',r['customer'],'Расторжение: снятие резерва',id,'released'))
        # Preserve the amounts already posted in the original accounting month.
        # Do not re-enter expenses or add the purchase price of returned inventory.
        require(not money(b.get('actualExpenses')),'Расходы сохраняются автоматически. Обновите интерфейс и повторите операцию')
        f=snapshot(c,'finance');retained=f.setdefault('retainedExpenses',[])
        expense_id=uid();details=copy.deepcopy(r.get('otherDetails') or [])
        retained.append(dict(id=expense_id,orgId=r.get('orgId','1'),contractId=id,customer=r['customer'],contractNumber=r['contractNumber'],year=r['year'],month=r['month'],fee=r['fee'],logistics=r['logistics'],other=r['other'],otherDetails=details,terminatedAt=now(),status='Расторгнут'))
        put(c,'finance',f)
        extra=dict(termination=True,settlementConfirmed=True,returnedOnTermination=phase=='shipped',retainedExpenseId=expense_id,priorStatus=r['status'],priorPhase=phase or '',priorReturned=bool(p.get('returned')))
    else:
        require(phase!='shipped','Сначала оформите возврат товара или выберите «Расторгнуть контракт»')
        require(not (r['status'] in CLOSED or r['handoverDate'] or phase=='returned') or b.get('confirmedClosed') is True,'Подтвердите удаление закрытого контракта')
        if reserved:es.append(event('release',r['customer'],'Удаление ошибочного контракта',id,'released'))
    es.append(event('trashDeleteContract',trashId=id,deletedAtUtc=now(),priorCheck=r['check'],wasReserved=reserved or mode=='terminate' and phase=='shipped',trashNeeds=p.get('needs',[]),**extra))
    for e in es:e['orgId']=r.get('orgId','1')
    r.update(check='Удалён',revision=r['revision']+1);
    if mode=='terminate':r['status']='Расторгнут'
    write_record(c,r,True);apply_events(c,es)
def trash_items(c):
    latest={}
    for e in raw_events(c):
        if e['kind'] in ('trashDeleteContract','trashRestoreContract','trashPurgeContract'):latest['contract',e['trashId']]=e
        if e['kind'] in ('deleteProduct','restoreProduct','purgeProduct','createProduct'):latest['product',e['lines'][0]['product']]=e
    out=[]
    for (typ,id),e in latest.items():
        if e['kind'] not in ('deleteProduct','trashDeleteContract'):continue
        if e.get('deletedAtUtc'):expiry=datetime.fromisoformat(e['deletedAtUtc'].replace('Z','+00:00'))+timedelta(days=5)
        elif typ=='product':expiry=datetime.combine(date.fromisoformat(e['date'])+timedelta(days=6),datetime.min.time(),MSK).astimezone(timezone.utc)
        else:continue
        if expiry<=datetime.now(timezone.utc):continue
        if typ=='contract':
            row=c.execute('SELECT payload FROM contracts WHERE id=? AND deleted=1',(id,)).fetchone()
            if not row:continue
            rr=json.loads(row[0]);name=rr['customer'] or 'Контракт без заказчика'
        else:name=id
        out.append(dict(type=typ,id=id,name=name,expiresAt=expiry.isoformat(),termination=bool(e.get('termination')),status='Расторгнут' if e.get('termination') else 'Удалён',orgId=rr.get('orgId','1') if typ=='contract' else ''))
    return out
def trash_restore(c,b):
    typ=b.get('type');id=b.get('id');require(any(t['type']==typ and t['id']==id for t in trash_items(c)),'Запись отсутствует в корзине')
    if typ=='product':return stock_action(c,dict(id=uid(),kind='restoreProduct',product=id))
    r=record(c,id,True);e=next(e for e in reversed(raw_events(c)) if e['kind']=='trashDeleteContract' and e['trashId']==id)
    if e.get('termination'):
        require(b.get('confirmedTerminationRestore') is True,'Подтвердите восстановление расторгнутого контракта без повторной отправки и оплаты')
        inv,_,_=model(raw_events(c))
        if e['wasReserved']:
            require(all(n['product'] in inv and not inv[n['product']]['deleted'] and inv[n['product']]['available']>=n['quantity'] for n in e['trashNeeds']),'Недостаточно свободного товара для восстановления резерва')
        if e.get('priorStatus'):r['status']=e['priorStatus']
        if e.get('priorPhase')=='shipped':r.update(status='заключен',handoverDate='',paymentDue='',taxAmount='');r.pop('taxRateSnapshot',None)
        if e.get('retainedExpenseId') or money(e.get('actualExpenses')):r.update(fee='0.00',logistics='0.00',other='0.00',otherDetails=[],taxAmount='')
    r.update(check=e['priorCheck'],revision=r['revision']+1);es=[event('trashRestoreContract',trashId=id)]
    if e['wasReserved']:es.append(event('reserve',note='Восстановление контракта',cid=id,phase='reserved',needs=e['trashNeeds'],restoredReturned=bool(e.get('priorReturned') or e.get('returnedOnTermination'))))
    for e in es:e['orgId']=r.get('orgId','1')
    write_record(c,r);apply_events(c,es)
def trash_clear(c,b):
    require(b.get('confirmed') is True and isinstance(b.get('entries'),list),'Подтвердите очистку корзины')
    items=trash_items(c);canonical=lambda x:sorted((s(t.get('type')),s(t.get('id')),s(t.get('expiresAt'))) for t in x)
    require(canonical(items)==canonical(b['entries']),'Состав корзины изменился. Обновите её');es=[]
    for t in items:
        typ,id=t['type'],t['id'];es.append(event('trashPurgeContract',trashId=id) if typ=='contract' else event('purgeProduct',lines=[dict(product=id,quantity=0,cents=0)]))
        if typ=='contract':c.execute('DELETE FROM contract_items WHERE contract_id=?',(id,));c.execute('DELETE FROM contracts WHERE id=? AND deleted=1',(id,))
    apply_events(c,es)
