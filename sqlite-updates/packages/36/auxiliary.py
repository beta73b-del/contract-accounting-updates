"""SQLite implementation of notes, competitors, financial journal, letters and backups."""
from core import *
from pathlib import Path
import base64, hashlib, shutil, tempfile, subprocess, sys, os, io, zipfile
from contextlib import closing
ROOT=Path(__file__).resolve().parent;APP=ROOT/'app';DOCS=ROOT.parent/'Документы';BACKUPS=ROOT/'backups';DB=ROOT/'contracts.sqlite3'
def finance(c,b):
    f=snapshot(c,'finance');ops=snapshot(c,'finance_ops',{});action=b.get('action');op=s(b.get('opId'));require(re.fullmatch('[a-f0-9]{32}',op),'Недопустимый ID операции');org=b.get('orgId','1');require(org in ('1','2'),'Неизвестная организация');norm={k:v for k,v in b.items() if k in ('action','opId','year','rate','previous','id','revision','date','amount','comment','orgId')}
    if op in ops:require(ops[op]==norm,'Операция с таким ID уже существует');return f
    if action=='rate':
        require(org=='1','Ставка второй организации фиксирована: 7%');year=str(qty(b.get('year'),2027,2100));rate=qty(b.get('rate'),5,15);require(rate in (5,15) and f['rates'].get(year)==b.get('previous'),'Ставка уже изменена или недопустима');f['rates'][year]=rate
    else:
        require(action in ('create','edit','delete'),'Неизвестная финансовая операция');id=s(b.get('id'));require(re.fullmatch('[a-f0-9]{32}',id),'Недопустимый ID расхода');old=next((x for x in f['expenses'] if x['id']==id),None)
        if action=='create':require(not old and not any(x.get('id')==id for x in ops.values()),'Расход уже существует');rev=0
        else:rev=qty(b.get('revision'),1,999999999);require(old and old['revision']==rev and old.get('orgId','1')==org,'Расход уже изменён, удалён или относится к другой организации')
        if old:f['expenses'].remove(old)
        if action!='delete':
            dt=valid_date(b.get('date'),True);require('2026-11-01'<=dt<='2100-12-31','Дата вне периода учёта');amount=money(b.get('amount'),True);require(amount>0,'Введите положительную сумму');f['expenses'].append(dict(id=id,orgId=org,revision=rev+1,date=dt,amount=fmt(amount),comment=txt(b.get('comment'),500)))
        f['expenses'].sort(key=lambda x:(x['date'],x['id']))
    ops[op]=norm;put(c,'finance_ops',ops);put(c,'finance',f);return f

def notes(c,b):
    doc=snapshot(c,'notes');require(s(b.get('revision'))==s(doc['revision']),'Заметки изменены. Обновите страницу');action=b.get('action');require(action in ('create','update','delete','complete'),'Неизвестное действие');rows=doc['notes'];old=next((n for n in rows if n['id']==b.get('id')),None)
    if action=='create':require(len(rows)<1000,'Достигнут лимит заметок');old=dict(id=uid(),done=False,createdAt=now());rows.append(old)
    else:require(old,'Заметка не найдена')
    if action in ('delete','complete'):rows.remove(old)
    else:
        dt=valid_date(b.get('dueDate'));tm=s(b.get('dueTime'));require(not tm or dt and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',tm),'Некорректное время заметки');old.update(text=txt(b.get('text'),500,True),dueDate=dt,dueTime=tm,updatedAt=now())
    doc['revision']+=1;doc['error']='';put(c,'notes',doc);return doc

def competitors(c,b):
    doc=snapshot(c,'competitors');rows=doc['entries'];action=b.get('action');require(action in ('add','edit','delete'),'Неизвестное действие');old=next((r for r in rows if r['id']==b.get('id')),None)
    if action=='add':
        request=s(b.get('requestId')).lower();require(re.fullmatch('[a-f0-9-]{36}',request),'Некорректный ID сохранения');existing=next((r for r in rows if r.get('requestId')==request),None)
        if existing:return dict(result=existing,entries=rows)
        old=dict(id=uid(),version=0,requestId=request,created=now());rows.append(old)
    else:require(old and s(old['version'])==s(b.get('version')),'Запись уже изменена или не найдена')
    if action=='delete':require(b.get('confirmed') is True,'Удаление требует подтверждения');rows.remove(old);result={'deleted':old['id']}
    else:
        r=b['entry'];model=r.get('model');require(model in ('lite','ecp'),'Выберите модель');dt=valid_date(r.get('date'),True);require(dt<=today(),'Дата процедуры позже сегодняшней');inn=txt(r.get('inn'),12,one=True);require(not inn or re.fullmatch(r'\d{10}|\d{12}',inn),'ИНН должен содержать 10 или 12 цифр');price=money(s(r.get('price')).replace(',','.'),True);require(0<price<=900000000,'Цена вне диапазона');old.update(version=old['version']+1,model=model,date=dt,platform=txt(r.get('platform'),120,True,True),winner=txt(r.get('winner'),200,True,True),inn=inn,quantity=qty(r.get('quantity'),1),priceKopecks=int(price*100),updated=now());result=old
    put(c,'competitors',doc);return dict(result=result,entries=rows)

def open_dir(p):
    require(p.is_dir(),'Папка не найдена')
    if sys.platform=='win32':os.startfile(str(p))
    elif sys.platform=='darwin':subprocess.Popen(['open',str(p)])
    else:raise ValueError('Открытие системной папки поддерживается на Windows и macOS')
ARCHIVE_NAME='Исполненные контракты'
def folder_part(value,limit):
    # Windows-compatible names, without changing the contract card itself.
    value=re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', ' ',s(value))
    value=' '.join(value.split()).strip(' .')
    return value[:limit].rstrip(' .')
def contract_folder_name(customer,product,id):
    require(customer and product,'Для папки укажите заказчика и товар')
    suffix=id[:12].lower() if re.fullmatch(r'[a-fA-F0-9]{32}',id) else hashlib.sha256(id.encode()).hexdigest()[:12]
    # Keep names compact so Windows can handle long nested contract filenames.
    left=folder_part(customer,15)
    model=re.search(r'\b(1010|3120)\b',product)
    right=model.group(1) if model else folder_part(product,15)
    require(left and right,'Недостаточно данных для названия папки')
    return f'{left} — {right} [{suffix}]'
def checked_docs_root():
    require(DOCS.is_dir() and not DOCS.is_symlink() and DOCS.resolve()==DOCS.absolute(),'Папка «Документы» рядом с приложением отсутствует либо является ссылкой; перенос отменён')
    return DOCS.resolve()
def checked_folder(base,rel):
    rel=rel.replace('\\','/')
    parts=rel.split('/')
    require(len(parts) in (1,2) and all(x and x not in ('.','..') and not re.search(r'[<>:"|?*\x00-\x1f]',x) for x in parts),'Недопустимый путь документов')
    require(len(parts)==1 or parts[0]==ARCHIVE_NAME,'Нестандартная папка контракта')
    require(parts[-1]!=ARCHIVE_NAME,'Недопустимое имя папки контракта')
    p=base.joinpath(*parts)
    require(p.resolve()==p and p.is_relative_to(base),'Ссылки вместо папок документов запрещены')
    require(not p.exists() or p.is_dir(),'Вместо папки найден файл')
    return p
def folder(c,id,action):
    r=record(c,id);links=snapshot(c,'folders');link=next((l for l in links['entries'] if l['id']==id),None);require(action in ('status','ensure','open','sync'),'Неизвестное действие с папкой')
    base=checked_docs_root();archive=base/ARCHIVE_NAME
    require(archive.resolve()==archive and (not archive.exists() or archive.is_dir()),'Некорректная архивная папка')
    if not link and action=='ensure':
        name=contract_folder_name(r['customer'],r['product'],id)
        p=checked_folder(base,name)
        require(not p.exists() and not (archive/name).exists(),'Папка с таким идентификатором уже существует. Документы сохранены; проверьте привязку')
        # First persist the binding within the DB transaction, then create the directory.
        link=dict(id=id,path='docs:'+name,created=now());links['entries'].append(link);put(c,'folders',links)
    if not link:return dict(known=False,exists=False,path='',archived=False)
    raw=link['path'];require(raw.startswith('docs:'),'Непереносимая ссылка');p=checked_folder(base,raw[5:]);opposite=checked_folder(base, (ARCHIVE_NAME+'/' if p.parent==base else '')+p.name)
    if p.is_dir() and opposite.is_dir():raise ValueError('КОНФЛИКТ ПАПОК: обе папки сохранены')
    if not p.is_dir() and opposite.is_dir():p=opposite
    if action=='ensure' and not p.is_dir():p.mkdir(parents=True,exist_ok=False)
    if action in ('sync','ensure') and r['status']=='Оплачен' and p.parent!=archive and p.is_dir():
        archive.mkdir(exist_ok=True);target=checked_folder(base,ARCHIVE_NAME+'/'+p.name);require(not target.exists(),'Целевая папка уже существует');p.rename(target);p=target
    if p.is_dir() and link['path']!='docs:'+p.relative_to(base).as_posix():link['path']='docs:'+p.relative_to(base).as_posix();put(c,'folders',links)
    if action=='open':open_dir(p);return dict(ok=True,path=str(p))
    return dict(known=True,exists=p.is_dir(),path=str(p),archived=p.parent==archive)

def default_letter(r,c):
    # Supplier metadata from original template. Prefer the exact source draft's common fields.
    # Read only literal strings from the locally restored profile, not executable JS.
    org=snapshot(c,'organizations',{}).get(r.get('orgId','1'),{});return dict(fields=dict(supplier_name=org.get('name',''),supplier_ids=' · '.join(filter(None,['ИНН '+org['inn'] if org.get('inn') else '', 'ОГРН/ОГРНИП '+org['ogrn'] if org.get('ogrn') else ''])),legal_address=org.get('address',''),contacts=' · '.join(filter(None,[org.get('phone'),org.get('email')])),bank_details=' · '.join(filter(None,[org.get('bank'),org.get('account'),org.get('bik'),org.get('corr')])),recipient=r['customer'],subject='О передаче товаров',document_type='Контракт',contract_number=r['contractNumber'],contract_date=date.fromisoformat(r['contractDate']).strftime('%d.%m.%Y') if r['contractDate'] else '',intro='Во исполнение указанного документа передаём следующие товары:',attachments='',signer=org.get('signer','')),goods=[dict(name=l['product'],unit='шт.',qty=s(l['quantity'])) for l in r.get('items') or [r] if l['product'] and l['quantity']],guarantees=['Гарантийные обязательства исполняются в порядке и сроки, установленные контрактом.'],settings=dict(fontSize=13,showStamp=r.get('orgId','1')=='1',showSignature=r.get('orgId','1')=='1' and (APP/'cover-signature.png').is_file()))
def clean_letter(doc):
    require(isinstance(doc,dict),'Неполная структура письма');f=doc.get('fields',{});fields={};settings=doc.get('settings',{});goods=doc.get('goods');g=doc.get('guarantees');require(isinstance(goods,list) and len(goods)<=100 and isinstance(g,list) and len(g)<=40,'Слишком много позиций или гарантий')
    for k in ('supplier_name','supplier_ids','legal_address','contacts','bank_details','recipient','subject','document_type','contract_number','contract_date','intro','attachments','signer'):
        require(isinstance(f.get(k),str) and len(f[k])<=5000,'Недопустимое поле: '+k);fields[k]=f[k]
    result=[]
    for l in goods:
        for k,n in [('name',500),('unit',35),('qty',18)]:require(isinstance(l.get(k),str) and len(l[k])<=n,'Недопустимая товарная строка')
        if l['name'].strip() or l['qty'].strip():result.append({k:l[k] for k in ('name','unit','qty')})
    for t in g:require(isinstance(t,str) and len(t)<=2000,'Неверная гарантия')
    g=[t.replace('условиям договора и спецификации','условиям контракта и спецификации').replace('сроки, установленные договором','сроки, установленные контрактом') for t in g];require(settings.get('fontSize') in (12,13,14),'Размер шрифта 12, 13 или 14');return dict(fields=fields,goods=result,guarantees=g,settings=dict(fontSize=settings['fontSize'],showStamp=settings.get('showStamp') is True,showSignature=settings.get('showSignature') is True))
def atomic_write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_name('.'+path.name+'.'+uid());tmp.write_bytes(data)
    try:os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)
def letter(c,b):
    id=b.get('id');r=record(c,id);action=b.get('action');drafts=snapshot(c,'letter_drafts');key=id+'.json';saved=drafts.get(key);doc=copy.deepcopy(saved['document']) if saved else default_letter(r,c);version=saved['version'] if saved else 0
    second=r.get('orgId','1')=='2'
    if second:
        require(action in ('load','refresh','save','openFolder'),'Выпуск документов второй организации пока отключён')
        doc['settings'].update(showStamp=False,showSignature=False)
    if not doc['fields']['contract_number'].strip():doc['fields']['contract_number']=r['contractNumber']
    doc=clean_letter(doc);status=folder(c,id,'status');p=Path(status['path']) if status['exists'] else None;sig=p/'Подпись_для_письма.png' if p else None
    if second:sig=ROOT/'no-default-signature.png'
    elif not sig or not sig.is_file():sig=APP/'cover-signature.png'
    if action=='load':return dict(contractId=id,version=version,exists=bool(saved),signatureAvailable=not second and sig.is_file(),document=doc)
    if action=='refresh':
        d=default_letter(r,c)
        if saved:
            for k in ('intro','subject','attachments'):d['fields'][k]=doc['fields'][k]
            d.update(guarantees=doc['guarantees'],settings=doc['settings'])
        return dict(document=d,version=version,exists=bool(saved))
    if action=='save':
        require(s(b.get('version'))==s(version),'Черновик изменён в другом окне');d=clean_letter(b.get('document'));require(len(enc(d).encode())<=100000,'Черновик слишком большой');
        if second:d['settings'].update(showStamp=False,showSignature=False)
        if saved:drafts[key+'.previous.json']=saved
        drafts[key]=dict(schema=1,contractId=id,version=version+1,updated=now(),document=d);put(c,'letter_drafts',drafts);return dict(ok=True,version=version+1,document=d,path='SQLite:'+key)
    if action=='signaturePreview':require(sig.is_file(),'Файл подписи не найден');raw=sig.read_bytes();require(len(raw)<=524288,'Файл подписи слишком большой');return dict(ok=True,data='data:image/png;base64,'+base64.b64encode(raw).decode())
    if action=='signature':
        data=s(b.get('data'));require(data.startswith('data:image/png;base64,'),'Требуется PNG');raw=base64.b64decode(data.split(',',1)[1],validate=True);require(70<=len(raw)<=96000 and raw.startswith(b'\x89PNG\r\n\x1a\n'),'Недопустимая подпись');p=Path(folder(c,id,'ensure')['path']);atomic_write(p/'Подпись_для_письма.png',raw);return dict(ok=True,signatureAvailable=True)
    if action=='openFolder':return folder(c,id,'open')
    if action=='pdf':
        require(saved,'Сначала сохраните письмо');f=doc['fields'];require(all(f[k].strip() for k in ('supplier_name','recipient','contract_number','contract_date','signer')),'Заполните поставщика, заказчика, номер и дату контракта, подписанта');datetime.strptime(f['contract_date'],'%d.%m.%Y');require(doc['goods'] and all(l['name'].strip() and l['unit'].strip() and re.fullmatch('[1-9][0-9]{0,8}',l['qty']) for l in doc['goods']),'Заполните товары');require(p and p.is_dir(),'Папка документов отсутствует');require(not doc['settings']['showSignature'] or sig.is_file(),'Подпись не загружена');number=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',f['contract_number']).strip(' .')[:48];require(number,'Недопустимый номер контракта');dest=p/('Сопроводительное_письмо_'+number+'.pdf')
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)/'letter.json';tmp=Path(td)/'letter.pdf';src.write_text(enc(doc),encoding='utf-8');run=subprocess.run([sys.executable,str(ROOT/'cover-letter-pdf.py'),str(src),str(tmp),str(APP/'cover-logo.png'),str(APP/'cover-stamp.png'),str(sig)],capture_output=True,timeout=45);require(run.returncode==0,'Ошибка PDF: '+run.stderr.decode(errors='replace')[-800:]);raw=tmp.read_bytes();require(raw.startswith(b'%PDF-') and len(raw)>1000,'PDF не создан');
            if dest.exists():atomic_write(dest.with_suffix('.pdf.previous.pdf'),dest.read_bytes())
            atomic_write(dest,raw)
        return dict(ok=True,path=str(dest),bytes=len(raw))
    raise ValueError('Неизвестное действие с письмом')

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def backup_list():
    BACKUPS.mkdir(exist_ok=True);out=[]
    for p in sorted(BACKUPS.glob('База_*.sqlite3'),key=lambda p:p.stat().st_mtime,reverse=True):
        dt=datetime.fromtimestamp(p.stat().st_mtime,MSK).strftime('%d.%m.%Y %H:%M:%S');out.append(dict(name=p.name,created=dt,label=dt+' — '+p.name,hash=digest(p)))
    return out

def backup():
    BACKUPS.mkdir(exist_ok=True);name='База_'+datetime.now(MSK).strftime('%Y-%m-%d_%H%M%S%f')+'.sqlite3';p=BACKUPS/name;tmp=p.with_suffix('.tmp')
    try:
        with closing(sqlite3.connect(DB)) as src,closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst);dst.execute('PRAGMA secure_delete=ON');put(dst,'notes',dict(schemaVersion=1,revision=0,notes=[],error=''));dst.commit();dst.execute('VACUUM');require(dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok','Копия повреждена');require(not dst.execute('PRAGMA foreign_key_check').fetchall(),'Копия нарушает связи')
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)
    return p

def restore(b):
    name=s(b.get('name'));require(re.fullmatch(r'База_\d{4}-\d{2}-\d{2}_\d{12}\.sqlite3',name),'Недопустимое имя копии');p=BACKUPS/name;require(p.is_file() and digest(p).lower()==s(b.get('hash')).lower(),'Копия изменилась')
    stage=DB.with_name('.restore-'+uid()+'.sqlite3')
    try:
        with closing(sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(stage)) as dst,closing(sqlite3.connect(DB)) as current:
            require(src.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not src.execute('PRAGMA foreign_key_check').fetchall(),'Копия повреждена');require(model(raw_events(src))[2]==snapshot(src,'stock'),'Журнал склада не совпадает');records(src);snapshot(src,'finance');src.backup(dst)
            # Original restore only changes workbook data; local notes and separate auxiliary data remain intact.
            for name in ('notes','folders','competitors','letter_drafts','settings'):
                put(dst,name,snapshot(current,name,{}))
            dst.commit();require(dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok','Ошибка проверки копии')
        backup();os.replace(stage,DB)
    finally:stage.unlink(missing_ok=True)
    return dict(ok=True)
def export_executed(c,b):
    # XLSX export using openpyxl in the runtime application, not Excel COM.
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    y=qty(b.get('year'),2026,2100);m=qty(b.get('month'),0,12);require(y!=2026 or m==0 or m>=11,'Недопустимый период');rows=sorted((r for r in records(c) if r['status']=='Оплачен' and r['year']==y and (not m or r['month']==m) and (b.get('orgId','all')=='all' or r.get('orgId','1')==b.get('orgId'))),key=lambda r:(r['month'],r['customer'],r['id']));w=Workbook();ws=w.active;ws.title='Исполненные';ws.append(['Месяц контракта','Заказчик','Номер контракта','Дата контракта','Количество, шт.','Сумма контракта, ₽']);months='Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь Декабрь'.split();q=0;v=D(0)
    for r in rows:
        n=int(r['quantity'] or 0);a=money(r['amount']);ws.append([months[r['month']-1]+' '+str(y),r['customer'],r['contractNumber'],date.fromisoformat(r['contractDate']).strftime('%d.%m.%Y') if r['contractDate'] else '',n,a]);q+=n;v+=a
    ws.append(['Итого','','','',q,v]);
    for row in ws:
        for cell in row:
            if cell.column<=4 and isinstance(cell.value,str):cell.data_type='s'
            if cell.column==6:cell.number_format='#,##0.00'
            if cell.row in (1,ws.max_row):cell.font=Font(bold=True);cell.fill=PatternFill('solid',fgColor='F0F0F0')
            if cell.column==2:cell.alignment=Alignment(wrap_text=True)
    for k,n in zip('ABCDEF',(19,52,24,19,20,24)):ws.column_dimensions[k].width=n
    buf=io.BytesIO();w.save(buf);return buf.getvalue()


def transfer_package(c,b):
    """Copy the complete working kit without moving or deleting the source.
    The HTTP caller holds the application lock. SQLite backup captures all tables,
    including local notes; this is an explicit transfer, not an automatic backup.
    """
    require(b.get('confirmed') is True,'Подтвердите создание полного комплекта')
    raw=s(b.get('destination')).strip();require(bool(raw),'Выберите папку назначения')
    target=Path(raw).expanduser().resolve();require(target.is_dir(),'Папка назначения не найдена')
    source=ROOT.resolve();docs=checked_docs_root()
    require(not target.is_relative_to(source.parent) and not target.is_relative_to(docs),'Выберите папку вне общего каталога приложения и документов')
    name='ContractsIP-Transfer-'+datetime.now(MSK).strftime('%Y%m%d-%H%M%S-%f')
    final=target/name;stage=Path(tempfile.mkdtemp(prefix='.contracts-transfer-',dir=target))
    require(not final.exists(),'Папка назначения уже существует')
    counts={'applicationFiles':0,'documentFiles':0}
    def sha(p):
        with p.open('rb') as f:
            h=hashlib.sha256()
            for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
            return h.hexdigest()
    def inventory(base,app=False):
        dirs=[];files=[]
        def walk_error(error):raise error
        for root,ds,fs in os.walk(base,followlinks=False,onerror=walk_error):
            root=Path(root)
            if app:ds[:]=[n for n in ds if n not in ('.venv','__pycache__','.pytest_cache','.git','.updates')]
            for n in ds:
                p=root/n;require(not p.is_symlink() and p.resolve()==p,'Ссылка вместо папки: '+str(p));dirs.append(p.relative_to(base))
            for n in fs:
                if n.casefold() in ('desktop.ini','thumbs.db','ehthumbs.db'):continue
                p=root/n
                if app and ((root==base and n in ('contracts.sqlite3','contracts.sqlite3-wal','contracts.sqlite3-shm','contracts.sqlite3-journal')) or n.endswith(('.log','.pyc','.tmp')) or n.startswith('.restore-')):continue
                require(not p.is_symlink() and p.resolve()==p and p.is_file(),'Недопустимый файл: '+str(p));files.append(p.relative_to(base))
        return sorted(dirs),sorted(files)
    try:
        for src,dst,app,key in ((source,stage/'Приложение',True,'applicationFiles'),(docs,stage/'Документы',False,'documentFiles')):
            dst.mkdir();initial=inventory(src,app);dirs,files=initial
            for rel in dirs:(dst/rel).mkdir(parents=True,exist_ok=True)
            hashes={}
            for rel in files:
                inp=src/rel;out=dst/rel;h=sha(inp);shutil.copy2(inp,out);require(sha(out)==h,'Файл изменился или скопирован не полностью: '+str(rel));hashes[rel]=h;counts[key]+=1
            require(inventory(src,app)==initial,'Состав папок изменился во время копирования. Повторите операцию')
            for rel,h in hashes.items():require(sha(src/rel)==h,'Файл изменился во время копирования: '+str(rel))
        dst=stage/'Приложение';db=dst/'contracts.sqlite3'
        with closing(sqlite3.connect(db)) as dest:
            c.backup(dest);require(dest.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not dest.execute('PRAGMA foreign_key_check').fetchall(),'Ошибка целостности копии базы');require(model(raw_events(dest))[2]==snapshot(dest,'stock'),'Склад в копии не совпадает с журналом')
        for f in ('ContractsIP.exe','server.py','core.py','auxiliary.py','requirements.txt','original-ui-sha256.json','app/index.html','contracts.sqlite3'):
            require((dst/f).is_file(),'В комплекте отсутствует '+f)
        manifest=json.loads((dst/'original-ui-sha256.json').read_text(encoding='utf-8'))
        alias=manifest.pop('__local_act_copy__.html',None)
        if alias:
            matches=[p for p in (dst/'app').glob('*.html') if p.name not in manifest and sha(p)==alias]
            require(len(matches)==1,'Локальный акт не найден');manifest[matches[0].name]=alias
        require(all((dst/'app'/n).is_file() and sha(dst/'app'/n)==h for n,h in manifest.items()) and {'index.html','app.mjs','auction-calculator.html'}<=set(manifest),'Ошибка проверки интерфейса комплекта')
        counts['applicationFiles']+=1
        (stage/'ПЕРЕНОС.txt').write_text('Полный комплект: Приложение и Документы. Запуск: Приложение\\ContractsIP.exe. Python 3.10+ и библиотеки устанавливаются на целевом компьютере при необходимости. Не запускайте две независимые копии для параллельного учёта. Исходная папка не удалена.\n',encoding='utf-8-sig')
        require(not final.exists(),'Папка назначения уже существует');stage.rename(final)
        return dict(ok=True,path=str(final),**counts)
    finally:
        if stage.exists():shutil.rmtree(stage)
