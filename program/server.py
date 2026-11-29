"""Original UI with SQLite compatibility API. Local-only, experimental until acceptance."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit, unquote, urlencode
import secrets, mimetypes, webbrowser, threading, traceback, hashlib, logging, signal, time, re
from contextlib import closing
from urllib.request import urlopen, Request
from urllib.error import URLError
import math
import auxiliary as a
from auxiliary import *
PORT=int(os.environ.get("CONTRACTSIP_PORT", "8877")); BUILD="sqlite-macos-preview-20261129-build-033"; NONCE=secrets.token_hex(32); INSTANCE=secrets.token_hex(16); LOCK=threading.RLock()

# 029: use the new name builder for new links only. Preserve local auxiliary.py and its personal templates.
def contract_folder_name(customer,product,id):
    require(customer and product,'Для папки укажите заказчика и товар')
    suffix=id[:12].lower() if re.fullmatch(r'[a-fA-F0-9]{32}',id) else hashlib.sha256(id.encode()).hexdigest()[:12]
    # Retain the entire sanitized customer name whenever the filesystem allows it.
    left=a.folder_part(customer,len(customer))
    model=re.search(r'\b(1010|3120)\b',product)
    right=model.group(1) if model else a.folder_part(product,15)
    require(left and right,'Недостаточно данных для названия папки')
    # Use the archived location (longer than the active one) for the path budget.
    # 247 UTF-16 units is a conservative legacy Windows directory path limit.
    # Keep the model/ID intact even when the customer must be shortened.
    def units(value):
        return len(value.encode('utf-16-le'))//2
    budget=255
    if sys.platform=='win32':
        budget=min(budget,247-units(str(a.DOCS.absolute()/a.ARCHIVE_NAME))-1)
    else:
        # POSIX filesystems may limit component size in bytes rather than characters.
        try: byte_limit=os.pathconf(a.DOCS,'PC_NAME_MAX')
        except (OSError,ValueError,AttributeError): byte_limit=255
        if byte_limit<=0: byte_limit=255
    left=''.join(' ' if 0xD800<=ord(ch)<=0xDFFF else ch for ch in left).strip(' .')
    right=''.join(' ' if 0xD800<=ord(ch)<=0xDFFF else ch for ch in right).strip(' .')
    require(left and right,'Недостаточно данных для названия папки')
    tail=f' — {right} [{suffix}]'
    # Names like CON.txt are reserved on Windows even with a longer extension.
    if re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])', (left+tail).split('.',1)[0].rstrip(' '), re.I):
        left='_'+left
    while left and (units(left+tail)>budget or (sys.platform!='win32' and len(os.fsencode(left+tail))>byte_limit)):
        left=left[:-1].rstrip(' .')
    require(left,'Путь к папке «Документы» слишком длинный; сократите путь установки приложения')
    return left+tail
a.contract_folder_name = contract_folder_name

# Competitor products are independent of stock; legacy model identifiers stay valid.
COMPETITOR_PRODUCT_NAMES={'lite':'Рутокен Lite 1010','ecp':'Рутокен ЭЦП 3120'}
COMPETITOR_PRODUCT_ALIASES={'рутокен lite 1010':'lite','рутокен 1010':'lite',
    'рутокен эцп 3120':'ecp','рутокен эцп 3.0 3120':'ecp','рутокен 3120':'ecp'}
def competitor_product(entry,rows):
    if 'productName' not in entry:
        model=entry.get('model');require(isinstance(model,str) and model in COMPETITOR_PRODUCT_NAMES,'Укажите наименование товара')
        return model,COMPETITOR_PRODUCT_NAMES[model]
    raw=entry['productName'];require(isinstance(raw,str),'Укажите наименование товара')
    require(not any(unicodedata.category(ch) in ('Cc','Cf','Cs') for ch in raw),'Недопустимые символы в наименовании товара')
    name=unicodedata.normalize('NFC',' '.join(raw.split()));require(1<=len(name)<=200,'Наименование товара: от 1 до 200 символов')
    key=name.lower();model=COMPETITOR_PRODUCT_ALIASES.get(key,'custom:'+key)
    if model in COMPETITOR_PRODUCT_NAMES:return model,COMPETITOR_PRODUCT_NAMES[model]
    # Reuse the existing spelling for the same normalized product.
    previous=next((x.get('productName') for x in rows if x.get('model')==model and x.get('productName')),None)
    return model,previous or name

def competitors(c,b):
    doc=snapshot(c,'competitors');rows=doc['entries'];action=b.get('action');require(action in ('add','edit','delete'),'Неизвестное действие');old=next((r for r in rows if r['id']==b.get('id')),None)
    if action=='add':
        request=s(b.get('requestId')).lower();require(re.fullmatch('[a-f0-9-]{36}',request),'Некорректный ID сохранения');existing=next((r for r in rows if r.get('requestId')==request),None)
        if existing:return dict(result=existing,entries=rows)
        old=dict(id=uid(),version=0,requestId=request,created=now());rows.append(old)
    else:require(old and s(old['version'])==s(b.get('version')),'Запись уже изменена или не найдена')
    if action=='delete':require(b.get('confirmed') is True,'Удаление требует подтверждения');rows.remove(old);result={'deleted':old['id']}
    else:
        r=b['entry'];model,product_name=competitor_product(r,rows);dt=valid_date(r.get('date'),True);require(dt<=today(),'Дата процедуры позже сегодняшней');inn=txt(r.get('inn'),12,one=True);require(not inn or re.fullmatch(r'\d{10}|\d{12}',inn),'ИНН должен содержать 10 или 12 цифр');price=money(s(r.get('price')).replace(',','.'),True);require(0<price<=900000000,'Цена вне диапазона');old.update(version=old['version']+1,model=model,productName=product_name,date=dt,platform=txt(r.get('platform'),120,True,True),winner=txt(r.get('winner'),200,True,True),inn=inn,quantity=qty(r.get('quantity'),1),priceKopecks=int(price*100),updated=now());result=old
    put(c,'competitors',doc);return dict(result=result,entries=rows)


LAUNCH_DEFAULTS=dict(browser='system',browserPath='',autostart=False,autoOpen=True,background=False,fixedPort=0)
BROWSERS={
 'chrome':('chrome.exe',('Google/Chrome/Application/chrome.exe',)),
 'edge':('msedge.exe',('Microsoft/Edge/Application/msedge.exe',)),
 'firefox':('firefox.exe',('Mozilla Firefox/firefox.exe',)),
 'gost':('chromium-gost.exe',('Chromium-Gost/Application/chrome.exe','Chromium-Gost/Application/chromium-gost.exe','Chromium-Gost/chrome.exe','Chromium-Gost/chromium-gost.exe','ChromiumGost/Application/chrome.exe')),
 'yandex':('browser.exe',('Yandex/YandexBrowser/Application/browser.exe',))}
RUN_NAME='ContractsIP.SQLite'
def launch_settings(raw=None):
    if raw is None:
        p=ROOT/'launch-settings.json'
        raw=json.loads(p.read_text(encoding='utf-8')) if p.is_file() else {}
    require(isinstance(raw,dict),'Некорректные настройки запуска')
    out={**LAUNCH_DEFAULTS,**{k:raw[k] for k in LAUNCH_DEFAULTS if k in raw}}
    require(out['browser'] in ('system','custom',*BROWSERS),'Неизвестный браузер')
    require(type(out['browserPath']) is str and len(out['browserPath'])<=2048,'Некорректный путь браузера')
    for k in ('autostart','autoOpen','background'):require(type(out[k]) is bool,'Некорректный параметр '+k)
    require(type(out['fixedPort']) is int and out['fixedPort'] in (0,*range(8877,8887)),'Порт: 8877–8886 или автоматический выбор')
    return out

def detect_browsers():
    found={}
    if sys.platform!='win32':return found
    import winreg
    for key,(exe,relative) in BROWSERS.items():
        candidates=[]
        for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
            for flags in (0,winreg.KEY_WOW64_32KEY,winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(hive,r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths'+'\\'+exe,0,winreg.KEY_READ|flags) as h:candidates.append(Path(winreg.QueryValue(h,None).strip('"')))
                except OSError:pass
        for name in ('LOCALAPPDATA','ProgramFiles','ProgramFiles(x86)'):
            if os.environ.get(name):candidates.extend(Path(os.environ[name])/r for r in relative)
        for p in candidates:
            if p.is_absolute() and p.is_file() and p.suffix.lower()=='.exe':found[key]=str(p);break
    return found

def apply_autostart(cfg):
    if sys.platform!='win32':
        require(not cfg['autostart'],'Автозапуск доступен только в Windows');return
    import winreg
    path=r'Software\Microsoft\Windows\CurrentVersion\Run'
    exe=ROOT/'ContractsIP.exe'
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,path,0,winreg.KEY_READ|winreg.KEY_WRITE) as h:
        if cfg['autostart']:
            require(exe.is_file(),'Не найден ContractsIP.exe')
            winreg.SetValueEx(h,RUN_NAME,0,winreg.REG_SZ,'"'+str(exe)+'" --autostart')
        else:
            try:
                # Do not remove another installed copy's registration.
                value,_=winreg.QueryValueEx(h,RUN_NAME)
                if value=='"'+str(exe)+'" --autostart':winreg.DeleteValue(h,RUN_NAME)
            except FileNotFoundError:pass

def save_launch_settings(raw):
    cfg=launch_settings(raw)
    if cfg['browser']!='system':
        path=cfg['browserPath'] or detect_browsers().get(cfg['browser'],'');p=Path(path)
        require(p.is_absolute() and p.is_file() and p.suffix.lower()=='.exe','Укажите существующий EXE выбранного браузера')
        cfg['browserPath']=str(p)
    else:cfg['browserPath']=''
    require(not cfg['autostart'] or cfg['autoOpen'] or cfg['background'],'Для автозапуска без вкладки включите фоновый режим')
    old=launch_settings();p=ROOT/'launch-settings.json';tmp=p.with_suffix('.tmp')
    try:
        tmp.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8');apply_autostart(cfg)
        try:os.replace(tmp,p)
        except OSError:apply_autostart(old);raise
    finally:tmp.unlink(missing_ok=True)
    return cfg

VIEWS={'home','contracts','stock','calculator','proposal','act','summary','profile','competitors','trash','settings'}
def ui_state(raw):
    require(isinstance(raw,dict),'Некорректное состояние интерфейса')
    out={}
    for k,choices in [('view',VIEWS),('contractView',{'list','board'}),('contractSort',{'newest','oldest','customer'}),('stockMode',{'month','year','custom'}),('stockTab',{'stockBalances','stockHistory'})]:
        if k in raw:require(isinstance(raw[k],str) and raw[k] in choices,'Некорректный параметр '+k);out[k]=raw[k]
    for k in ('year','summaryYear','month'):
        if k in raw:require(type(raw[k]) is int and (1<=raw[k]<=12 if k=='month' else 2026<=raw[k]<=2100),'Некорректный период');out[k]=raw[k]
    for k in ('stockFrom','stockTo','stockProduct','homeSearch','cardId'):
        if k in raw:require(isinstance(raw[k],str) and len(raw[k])<=200,'Некорректный фильтр');out[k]=raw[k]
    if 'expandedMonths' in raw:
        values=raw['expandedMonths'];require(isinstance(values,list) and len(values)<=120 and all(isinstance(v,str) and re.fullmatch(r'20[2-9][0-9]-(?:[1-9]|1[0-2])|2100-(?:[1-9]|1[0-2])',v) for v in values),'Некорректные раскрытые месяцы');out['expandedMonths']=values
    if 'summaryShowAllMonths' in raw:require(type(raw['summaryShowAllMonths']) is bool,'Некорректное отображение');out['summaryShowAllMonths']=raw['summaryShowAllMonths']
    return out

class ClosingConnection(sqlite3.Connection):
    def __exit__(self,*args):
        try:return super().__exit__(*args)
        finally:self.close()
def connect():
    c=sqlite3.connect(DB,timeout=15,factory=ClosingConnection);c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA busy_timeout=15000');c.execute('PRAGMA synchronous=FULL');return c
def backup_folder_availability(raw):
    if not raw:return 'not_configured'
    try:
        p=Path(raw)
        return 'available' if p.is_absolute() and p.is_dir() else 'unavailable'
    except (OSError,ValueError,TypeError):return 'unavailable'

def meta(c,check_folder=False):
    settings=snapshot(c,'settings',{});last=None;warning=settings.get('backupWarning','')
    try:
        if BACKUPS.is_dir():last=max(BACKUPS.glob('База_*.sqlite3'),key=lambda p:p.stat().st_mtime,default=None)
        local_at=datetime.fromtimestamp(last.stat().st_mtime,MSK).strftime('%d.%m.%Y %H:%M:%S') if last else ''
    except OSError as e:
        local_at='';last=None;warning='Не удалось проверить локальные копии: '+str(e)
    cloud_path=settings.get('cloudPath','');cloud_at=settings.get('cloudAt','');status=settings.get('cloudStatus','Локальная база SQLite; облако не настроено')
    result=dict(backupAt=local_at,backupPath=str(last) if last else '',backupWarning=warning,cloudStatus=status,cloudAt=cloud_at,cloudPath=cloud_path,cloudVerified=settings.get('cloudVerified') is True,cloudVerifyAt=settings.get('cloudVerifyAt',''),cloudLastVerifiedAt=settings.get('cloudLastVerifiedAt',''),cloudLastVerifiedPath=settings.get('cloudLastVerifiedPath',''),cloudServerPath=settings.get('cloudServerPath',''),cloudChecksum=settings.get('cloudChecksum',''),cloudSize=settings.get('cloudSize',0),cloudPending=bool(settings.get('cloudPending')),cloudCheckError=settings.get('cloudCheckError',''),cloudRetentionWarning=settings.get('cloudRetentionWarning',''))
    result['localArchiveAt']=settings.get('autoBackupAt',settings.get('autoBackupDay',''));result['cloudConnected']=managed_ready(settings.get('cloudRemote',''));result['cloudAuth']=cloud_auth_status()
    if check_folder:result['cloudFolderAvailability']=backup_folder_availability(settings.get('cloudFolder',''))
    return result

def boot(c):
    settings=snapshot(c,'settings',{});return dict(owner=snapshot(c,'owner'),records=records(c),stock=snapshot(c,'stock'),finance=snapshot(c,'finance'),notes=snapshot(c,'notes'),cloudFolder=settings.get('cloudFolder',''),defaultCloudFolder='',cloudRemote=settings.get('cloudRemote',''),dbPath=str(DB),nonce=NONCE,version=int(BUILD.rsplit('-',1)[1]),launch=launch_settings(),browsers=detect_browsers(),port=PORT,uiState=settings.get('uiState',{}),**meta(c))
def update_meta(c,**values):
    settings=snapshot(c,'settings',{});settings.update(values);put(c,'settings',settings);return settings
def changed(c):return dict(records=records(c),stock=snapshot(c,'stock'),finance=snapshot(c,'finance'),**meta(c))
def cloud_time():return datetime.now(MSK).strftime('%d.%m.%Y %H:%M:%S')
def cloud_remote(value):
    if not value:return ''
    require(re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_ -]{0,79}:[^:\\\x00-\x1f]*',value) is not None,'Укажите настроенный remote rclone: например cloud:Резервные копии')
    name,path=value.split(':',1);parts=path.strip('/').split('/') if path.strip('/') else []
    require(all(x not in ('','.','..') for x in parts),'Некорректная папка remote')
    return name+':'+('/'.join(parts)+'/' if parts else '')

def cloud_hash(path):
    h=hashlib.md5(usedforsecurity=False);size=0
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block);size+=len(block)
    return size,h.hexdigest()

def rclone_run(args,stop):
    exe=shutil.which('rclone')
    if not exe:raise ValueError('rclone не найден в PATH. Установите rclone и настройте облачный диск.')
    if stop.is_set():raise InterruptedError('Завершение работы')
    # No shell, no credentials in database, no raw stderr (may contain sensitive paths/tokens).
    with subprocess.Popen([exe,*args,'--contimeout','10s','--timeout','30s','--retries','1','--low-level-retries','1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=0x08000000 if sys.platform=='win32' else 0) as proc:
        deadline=time.monotonic()+120
        while True:
            try:out,err=proc.communicate(timeout=.5);break
            except subprocess.TimeoutExpired:
                if stop.is_set() or time.monotonic()>=deadline:
                    proc.kill();proc.communicate();raise InterruptedError('Завершение работы') if stop.is_set() else ValueError('Истекло время ожидания rclone')
        if proc.returncode!=0:raise RcloneCommandError(args[0],proc.returncode,err)
        return out.decode('utf-8-sig')


# Managed cloud connection: independent of virtual drives; credentials stay in Windows user profile.
MANAGED_REMOTE=re.compile(r'cip_(google|yandex)_[0-9a-f]{32}:')
RCLONE_VERSION='v1.75.0'
RCLONE_SHA={'amd64':'203581f0a7baeae873f2347483a798c79e2eaf5c384a4e9d866aa374f1c89ac0','arm64':'bcf628fa6bb3b6ae9fdf105d04acafb40ec77841f686dc6dd7d126dde04c5f6a','386':'dee1882a2a4277e42bd8b572b8e0e6676a491e3ec0e238ea16dc0e0e619cdc84'}
CLOUD_IO=threading.RLock();AUTH_LOCK=threading.Lock();AUTH={};CLOUD_STOP=threading.Event()
def cloud_home():
    require(sys.platform=='win32' and os.environ.get('LOCALAPPDATA'),'Прямое подключение облака доступно в Windows')
    home=Path(os.environ['LOCALAPPDATA'])/'ContractsIP-Cloud';home.mkdir(parents=True,exist_ok=True);return home

def dpapi(data,protect=True):
    import ctypes as ct
    from ctypes import wintypes as wt
    class Blob(ct.Structure):_fields_=[('cbData',wt.DWORD),('pbData',ct.POINTER(ct.c_ubyte))]
    buf=(ct.c_ubyte*len(data)).from_buffer_copy(data);src=Blob(len(data),buf);dst=Blob()
    crypt=ct.WinDLL('crypt32',use_last_error=True);kernel=ct.WinDLL('kernel32',use_last_error=True)
    fn=crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes=[ct.POINTER(Blob),ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_void_p,wt.DWORD,ct.POINTER(Blob)];fn.restype=wt.BOOL
    kernel.LocalFree.argtypes=[ct.c_void_p];kernel.LocalFree.restype=ct.c_void_p
    if not fn(ct.byref(src),None,None,None,None,1,ct.byref(dst)):raise ValueError('Не удалось открыть защищённую авторизацию Windows; подключите аккаунт повторно')
    try:return ct.string_at(dst.pbData,dst.cbData)
    finally:kernel.LocalFree(dst.pbData)

def managed_match(remote):return MANAGED_REMOTE.fullmatch(remote or '')
def token_path(remote):
    require(managed_match(remote),'Недопустимое облачное подключение');return cloud_home()/(remote[:-1]+'.dpapi')

def managed_ready(remote):
    try:return bool(managed_match(remote) and token_path(remote).is_file())
    except (ValueError,OSError):return False

def managed_binary():
    import platform
    home=cloud_home();machine=(os.environ.get('PROCESSOR_ARCHITEW6432') or os.environ.get('PROCESSOR_ARCHITECTURE') or platform.machine()).lower();arch={'amd64':'amd64','x86_64':'amd64','arm64':'arm64','aarch64':'arm64','x86':'386','i386':'386','i686':'386'}.get(machine)
    require(arch in RCLONE_SHA,'Архитектура Windows не поддерживается')
    cache=home/(RCLONE_VERSION+'-'+arch);cache.mkdir(exist_ok=True);exe=cache/'rclone.exe';checksum=cache/'exe.sha256'
    if exe.is_file() and checksum.is_file() and re.fullmatch('[0-9a-f]{64}',checksum.read_text().strip()) and stream_hash(exe)==checksum.read_text().strip():return exe
    filename=f'rclone-{RCLONE_VERSION}-windows-{arch}.zip'
    with tempfile.TemporaryDirectory(dir=home,prefix='download-') as tmp:
        tmp=Path(tmp);archive=tmp/'rclone.zip';url='https://downloads.rclone.org/'+RCLONE_VERSION+'/'+filename
        from urllib.request import build_opener, HTTPRedirectHandler
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kw):raise ValueError('Переадресация загрузки rclone запрещена')
        with build_opener(NoRedirect()).open(Request(url,headers={'User-Agent':'ContractsIP/032'}),timeout=30) as src,archive.open('wb') as dst:
            total=0;deadline=time.monotonic()+600
            for chunk in iter(lambda:src.read(1024*1024),b''):
                require(not CLOUD_STOP.is_set() and time.monotonic()<deadline,'Загрузка прервана');total+=len(chunk);require(total<=100*1024**2,'Дистрибутив rclone слишком большой');dst.write(chunk)
        require(stream_hash(archive)==RCLONE_SHA[arch],'Контрольная сумма дистрибутива rclone не совпадает')
        with zipfile.ZipFile(archive) as z:
            member=filename[:-4]+'/rclone.exe';info=z.getinfo(member);require(0<info.file_size<150*1024**2,'Некорректный размер rclone.exe')
            with z.open(info) as src,(tmp/'rclone.exe').open('wb') as dst:shutil.copyfileobj(src,dst)
        h=stream_hash(tmp/'rclone.exe');os.replace(tmp/'rclone.exe',exe);a.atomic_write(checksum,h.encode())
    return exe

class RcloneCommandError(ValueError):
    def __init__(self, command, code, stderr):
        self.code=code
        # Match known diagnostic classes, never display raw output or secrets.
        msg=stderr.decode('utf-8',errors='replace').lower() if isinstance(stderr,bytes) else str(stderr).lower()
        categories=[
          (r'invalid_grant|invalid_token|token has been expired|token expired|token revoked|unauthorized|\b401\b','авторизация истекла или отозвана'),
          (r'storagequotaexceeded|quota exceeded|no space left|disk full','недостаточно места или превышена квота'),
          (r'ratelimitexceeded|rate limit|userratelimitexceeded|\b429\b','ограничение частоты запросов'),
          (r'insufficientpermissions|insufficient permission|insufficient authentication scopes|accessnotconfigured|accessdenied|permission denied|\b403\b','недостаточно прав доступа или доступ запрещён'),
          (r'directory not found|object not found|file not found|notfound|\b404\b','папка или файл не найдены'),
          (r'unknown flag|unknown command|invalid argument|flag needs an argument','несовместимый параметр команды'),
          (r'no such host|connection refused|connection reset|network is unreachable|i/o timeout|context deadline exceeded|tls handshake timeout|dial tcp|proxyconnect|unexpected eof','ошибка сетевого соединения'),
          (r'certificate|x509','ошибка TLS-сертификата'),
          (r'config file|didn.t find section|failed to decrypt','ошибка конфигурации rclone'),
        ]
        reason=next((label for pattern,label in categories if re.search(pattern,msg)),'неопознанная ошибка rclone')
        super().__init__(f'rclone: {command} (код {code}): {reason}')

def cloud_stage(stage,call):
    try:return call()
    except InterruptedError:raise
    except RcloneCommandError as e:raise ValueError(stage+': '+str(e)) from None
    except json.JSONDecodeError:raise ValueError(stage+': некорректный ответ rclone') from None

def run_process(exe,args,stop,config=None,auth=False):
    env={k:v for k,v in os.environ.items() if not k.upper().startswith('RCLONE_')} if config else None
    cmd=[str(exe),*args,*(['--config',str(config)] if config else []),'--contimeout','10s','--timeout','60s','--retries','1','--low-level-retries','1']
    with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,creationflags=0x08000000 if sys.platform=='win32' else 0) as proc:
        deadline=time.monotonic()+(600 if auth else 1800)
        while True:
            try:out,err=proc.communicate(timeout=.5);break
            except subprocess.TimeoutExpired:
                if stop.is_set() or time.monotonic()>=deadline:
                    proc.kill();proc.communicate();raise InterruptedError('Операция прервана')
        if proc.returncode!=0:raise RcloneCommandError(args[0],proc.returncode,err)
        return out.decode('utf-8-sig')

def managed_run(remote,args,stop,create=False):
    with CLOUD_IO:
        if stop.is_set() or CLOUD_STOP.is_set():raise InterruptedError('Завершение работы')
        exe=managed_binary();key=token_path(remote)
        # Short-lived config in the private user profile. DPAPI protects the durable copy;
        # no tokens in database, logs, backup archive or transfer package.
        with tempfile.TemporaryDirectory(prefix='session-',dir=cloud_home()) as tmp:
            cfg=Path(tmp)/'rclone.conf'
            if not create:require(key.is_file(),'Подключите облачный аккаунт на этом ПК');cfg.write_bytes(dpapi(key.read_bytes(),False))
            try:
                out=run_process(exe,args,stop,cfg,auth=create)
                if create:
                    # Validate access without creating or deleting any cloud archive.
                    run_process(exe,['lsd',remote,'--max-depth','1'],stop,cfg)
                return out
            finally:
                if cfg.is_file() and (not create or 'out' in locals() and not sys.exc_info()[0]):a.atomic_write(key,dpapi(cfg.read_bytes()))

def start_cloud_auth(provider):
    require(provider in ('google','yandex'),'Выберите Google Drive или Яндекс Диск');require(sys.platform=='win32','Подключение доступно в Windows')
    with AUTH_LOCK:
        require(AUTH.get('status')!='running','Подключение уже выполняется');remote='cip_'+provider+'_'+uid()+':';AUTH.update(status='running',provider=provider,remote='',message='Установка компонента и авторизация в браузере…')
    def work():
        try:
            options=['scope=drive'] if provider=='google' else ['upload_wait=2s']
            managed_run(remote,['config','create',remote[:-1],'drive' if provider=='google' else 'yandex',*options,'config_is_local=true','--no-output'],CLOUD_STOP,create=True)
            with AUTH_LOCK:AUTH.update(status='ready',remote=remote,message='Аккаунт подключён. Сохраните настройки или выберите архив для восстановления.')
        except Exception:
            with AUTH_LOCK:AUTH.update(status='error',remote='',message='Подключение не завершено. Проверьте интернет и разрешение доступа в браузере, затем повторите.')
    threading.Thread(target=work,daemon=True,name='cloud-auth').start()
    return cloud_auth_status()

def cloud_auth_status():
    with AUTH_LOCK:return dict(AUTH)

def run_for(remote,args,stop):
    if managed_match(remote):return managed_run(remote,args,stop)
    return rclone_run(args,stop)

def archive_names(rows):
    require(isinstance(rows,list),'Некорректный список архивов');names=[]
    for x in rows:
        if isinstance(x,dict) and x.get('IsDir') is False and isinstance(x.get('Name'),str) and ARCHIVE_NAME.fullmatch(x['Name']) and x.get('Path')==x['Name']:
            require(type(x.get('Size')) is int and 0<x['Size']<=FULL_LIMIT,'Некорректный размер архива');names.append(x)
    require(len({x['Name'] for x in names})==len(names),'В облаке имеются одинаковые имена архивов; автоматическая очистка заблокирована')
    return sorted(names,key=lambda x:x['Name'],reverse=True)

def cloud_list(remote,stop=CLOUD_STOP,with_hash=True):
    require(managed_ready(remote),'Подключите облачный аккаунт на этом компьютере');base=remote+'ContractsIP-SQLite-backups/'
    # Nonrecursive listing. Fall back to lsf for directory names if lsjson fails.
    def root_count():
        try:
            roots=json.loads(run_for(remote,['lsjson',remote,'--dirs-only','--max-depth','1'],stop));require(isinstance(roots,list),'Некорректный список папок')
            return sum(1 for x in roots if isinstance(x,dict) and x.get('IsDir') is True and x.get('Name')=='ContractsIP-SQLite-backups')
        except (RcloneCommandError,json.JSONDecodeError):
            import csv,io
            rows=list(csv.reader(io.StringIO(run_for(remote,['lsf',remote,'--dirs-only','--max-depth','1','--format','p','--dir-slash=true','--csv'],stop)),strict=True))
            require(all(len(row)==1 for row in rows),'Некорректный список папок')
            return rows.count(['ContractsIP-SQLite-backups/'])
    count=cloud_stage('Чтение корневой папки облака',root_count)
    require(count<=1,'В облаке несколько папок резервных копий с одинаковым названием')
    if not count:return []
    def listing():
        args=['lsjson',base,'--files-only','--max-depth','1']
        if with_hash:
            try:return archive_names(json.loads(run_for(remote,[*args,'--hash'],stop)))
            except RcloneCommandError:pass # hash metadata may fail; download verification remains mandatory
        return archive_names(json.loads(run_for(remote,args,stop)))
    return cloud_stage('Чтение папки резервных копий',listing)


def cloud_rotate(remote,latest,stop):
    rows=cloud_list(remote,stop);names=[x['Name'] for x in rows]
    require(latest in names,'Новый облачный архив не найден; очистка запрещена')
    # Never delete a more recent archive, or the archive just verified.
    if latest not in names[:3]:return 'В облаке есть более новые архивы; автоматическая очистка не выполнена'
    for name in names[3:]:
        if stop.is_set():raise InterruptedError('Завершение работы')
        # Only this application's names inside its dedicated directory. Permanent deletion
        # is explicitly requested for disk-space savings; never purge the provider trash.
        flag='--drive-use-trash=false' if managed_match(remote).group(1)=='google' else '--yandex-hard-delete'
        run_for(remote,['deletefile',remote+'ContractsIP-SQLite-backups/'+name,flag],stop)
    return ''

def verify_cloud_file(job,stop,run=None):
    remote=cloud_remote(job['remote']);name=remote.split(':',1)[0]
    if run is None:run=lambda args,stop:run_for(remote,args,stop)
    remotes=cloud_stage('Проверка конфигурации',lambda:run(['listremotes','--long'],stop))
    backend=next((m.group(1) for line in remotes.splitlines() if (m:=re.fullmatch(re.escape(name)+r':\s+(\S+)(?:\s+.*)?',line.strip()))),None)
    require(backend and backend not in ('local','alias','union','combine','chunker','crypt','hasher','cache','overlay'),'Укажите настроенный remote облачного диска, а не локальный или составной remote')
    path=Path(job['path']);require(path.is_file(),'Локальный архив не найден; создайте новую копию')
    size,md5=cloud_hash(path);require((size,md5)==(job['size'],job['md5']),'Локальный архив изменён; создайте новую копию')
    target=remote+'ContractsIP-SQLite-backups/'+path.name
    if managed_match(remote) and run is not None and managed_ready(remote):
        # Refuse ambiguous folder/file names before a provider mutation.
        cloud_list(remote,stop,with_hash=False)
    if not job.get('verifyOnly'):cloud_stage('Загрузка архива',lambda:run(['copyto',str(path),target,'--immutable','--checksum'],stop))
    def read_info():
        try:return json.loads(run(['lsjson',target,'--stat','--hash'],stop))
        except RcloneCommandError:
            # Read stat without hashes; absence of MD5 forces a full download and SHA-256 comparison.
            return json.loads(run(['lsjson',target,'--stat'],stop))
    info=cloud_stage('Проверка загруженного архива',read_info)
    require(isinstance(info,dict) and info.get('IsDir') is False and info.get('Name')==path.name,'Файл в облачном хранилище не найден')
    require(type(info.get('Size')) is int and info['Size']==size,'Размер облачного архива не совпадает')
    hashes=info.get('Hashes');actual=hashes.get('MD5','') if isinstance(hashes,dict) else ''
    if actual:
        require(isinstance(actual,str) and actual.lower()==md5,'Контрольная сумма MD5 облачного архива не совпадает')
    else:
        # Providers such as OneDrive and Dropbox may not expose MD5. Download to a private temporary directory and verify actual bytes.
        with tempfile.TemporaryDirectory(prefix='contractsip-cloud-verify-') as folder:
            downloaded=Path(folder)/'verify.zip'
            cloud_stage('Скачивание для контрольной проверки',lambda:run(['copyto',target,str(downloaded)],stop))
            require(downloaded.is_file() and downloaded.stat().st_size==size and digest(downloaded)==digest(path),'Содержимое облачного архива не совпадает')
    require(cloud_hash(path)==(size,md5),'Локальный архив изменился при загрузке')
    return target

def cloud_destination(raw):
    # Do not create a missing drive root: a disconnected cloud mount must be an error.
    p=Path(raw);require(p.is_absolute(),'Укажите полный путь к папке резервных копий')
    require(p.is_dir(),'Выбранная папка не найдена или недоступна: '+raw)
    p=p.resolve();dest=(p if p.name.casefold()=='contractsip-sqlite-backups' else p/'ContractsIP-SQLite-backups').resolve()
    require(all(not dest.is_relative_to(x.resolve()) and not x.resolve().is_relative_to(dest) for x in (ROOT,DOCS)),'Выберите папку копий вне приложения и документов')
    dest.mkdir(exist_ok=True);require(dest.is_dir(),'Путь копий не является папкой')
    return dest

AUTO_BACKUP_INTERVAL=5*60
AUTO_BACKUP_RETRY=60
ARCHIVE_LIMIT=3
ARCHIVE_NAME=re.compile(r'ContractsIP-\d{8}-\d{6}-\d{6}-[0-9a-f]{8}\.zip')
SYSTEM_DOCS={'desktop.ini','thumbs.db','ehthumbs.db'}

# Full user-data archive. Program binaries, runtime, credentials from rclone and
# browser-only storage are deliberately not restored from a ZIP.
PERSONAL_ASSETS=('profile.mjs','act-constructor.html','quote-editor.html','cover-letter.html','cover-logo.png','cover-signature.png','cover-stamp.png')
FULL_MANIFEST='backup-manifest.json'
FULL_LIMIT=20*1024**3
FULL_ENTRIES=100000
RESTORE_MARKER='.restore-state.json'

def stream_hash(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def checked_path(p):
    require(not p.is_symlink() and p.resolve()==p.absolute(),'Ссылки и перенаправления не допускаются: '+str(p))
    return p

def archive_parts(name):
    parts=name.split('/')
    for part in parts:
        require(part and part not in ('.','..') and not re.search(r'[<>:"\\|?*\x00-\x1f]',part) and part==part.rstrip(' .') and not re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?',part),'Недопустимый путь в архиве: '+name)
    return parts

def document_inventory():
    a.checked_docs_root();dirs=[];files=[]
    def fail(e):raise e
    for root,ds,fs in os.walk(DOCS,followlinks=False,onerror=fail):
        root=checked_path(Path(root));ds.sort();fs.sort()
        for n in ds:
            f=checked_path(root/n);archive_parts(f.relative_to(DOCS).as_posix());dirs.append(f)
        for n in fs:
            if n.casefold() in SYSTEM_DOCS:continue
            f=checked_path(root/n);require(f.is_file(),'Необычный файл документов: '+str(f));archive_parts(f.relative_to(DOCS).as_posix());files.append(f)
    return dirs,files

def backup_documents():return document_inventory()[1]

def personal_paths():
    app=ROOT/'app';result={}
    for n in PERSONAL_ASSETS:
        p=app/n
        if p.exists():require(checked_path(p).is_file(),'Необычный файл шаблона');result['personal/app/'+n]=p
    mf=ROOT/'original-ui-sha256.json'
    if mf.is_file():
        m=json.loads(mf.read_text(encoding='utf-8'));alias=m.get('__local_act_copy__.html')
        if alias:
            candidates=[f for f in app.glob('*.html') if f.name not in m and checked_path(f).is_file() and stream_hash(f)==alias]
            require(len(candidates)==1,'Не найден персональный шаблон акта');result['personal/local-act.html']=candidates[0]
    return result

def backup():
    # Full SQLite snapshot, including notes and all auxiliary tables. Keep old
    # recovery files readable by the legacy partial-restore function.
    BACKUPS.mkdir(exist_ok=True);name='База_'+datetime.now(MSK).strftime('%Y-%m-%d_%H%M%S%f')+'.sqlite3';p=BACKUPS/name;tmp=p.with_suffix('.tmp')
    try:
        with closing(sqlite3.connect(DB)) as src,closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst);validate_backup_db(dst)
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)
    prune_sqlite(p)
    return p

a.backup=backup

def prune_sqlite(latest):
    pattern=re.compile(r"База_\d{4}-\d{2}-\d{2}_\d{12}\.sqlite3")
    try:
        old=sorted((p for p in BACKUPS.iterdir() if p!=latest and pattern.fullmatch(p.name) and p.is_file() and not p.is_symlink()),key=lambda p:p.name,reverse=True)
        for p in old[2:]:p.unlink()
    except OSError:logging.warning("SQLite retention incomplete")

def validate_backup_db(c):
    require(c.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not c.execute('PRAGMA foreign_key_check').fetchall(),'Копия SQLite повреждена')
    require(model(raw_events(c))[2]==snapshot(c,'stock'),'Журнал склада не совпадает')
    records(c)
    for name in ('owner','stock','finance','notes','folders','competitors','letter_drafts','settings'):
        require(snapshot(c,name) is not None,'В базе отсутствует раздел '+name)
    for link in snapshot(c,'folders')['entries']:
        path=link['path'];require(path.startswith('docs:'),'Непереносимая ссылка на документы');parts=archive_parts(path[5:]);require(len(parts)==1 or len(parts)==2 and parts[0]==a.ARCHIVE_NAME,'Некорректная привязка папки')

def backup_fingerprint(c):
    # Include notes and personal settings/assets; ignore volatile verification and UI navigation.
    h=hashlib.sha256()
    for table,order in [('contracts','id'),('contract_items','contract_id,seq'),('stock_events','seq'),('snapshots','name'),('workbook_cells','sheet,row,col'),('documents','path')]:
        h.update(table.encode()+b'\n')
        where=" WHERE name != 'settings'" if table=='snapshots' else ''
        for row in c.execute('SELECT * FROM '+table+where+' ORDER BY '+order):h.update(enc(row).encode('utf-8')+b'\n')
    cfg=snapshot(c,'settings',{});stable={k:v for k,v in cfg.items() if not k.startswith(('cloud','autoBackup','backup')) and k not in ('uiState','uiSequence')}
    stable.update(cloudFolder=cfg.get('cloudFolder',''),cloudRemote=cfg.get('cloudRemote',''))
    h.update(enc(stable).encode());h.update(enc(launch_settings()).encode())
    dirs,files=document_inventory()
    for d in dirs:h.update(enc('documents/'+d.relative_to(DOCS).as_posix()+'/').encode())
    for name,f in [('documents/'+f.relative_to(DOCS).as_posix(),f) for f in files]+list(personal_paths().items()):
        h.update(enc(name).encode('utf-8')+b'\n');h.update(stream_hash(f).encode())
    return h.hexdigest()

def write_full_archive(out,db):
    dirs,files=document_inventory();personal=personal_paths();entries={};launch=enc(launch_settings()).encode('utf-8')
    tmp=out.with_suffix('.tmp');out.parent.mkdir(parents=True,exist_ok=True)
    def add(z,name,path):
        entries[name]={'size':path.stat().st_size,'sha256':stream_hash(path)};z.write(path,name)
    try:
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=3) as z:
            add(z,'contracts.sqlite3',db)
            for name in ['documents/']+['documents/'+d.relative_to(DOCS).as_posix()+'/' for d in dirs]:z.writestr(name,b'')
            for f in files:add(z,'documents/'+f.relative_to(DOCS).as_posix(),f)
            for name,path in personal.items():add(z,name,path)
            name='personal/launch-settings.json';entries[name]={'size':len(launch),'sha256':hashlib.sha256(launch).hexdigest()};z.writestr(name,launch)
            z.writestr(FULL_MANIFEST,enc(dict(format=2,created=cloud_time(),build=BUILD,files=entries,directories=['documents/']+['documents/'+d.relative_to(DOCS).as_posix()+'/' for d in dirs])))
        verify_full_archive(tmp)
        os.replace(tmp,out)
    finally:tmp.unlink(missing_ok=True)
    return out

def verify_full_archive(path,extract=None):
    """Validate exact archive contents and SHA-256; never use extractall."""
    allowed={'contracts.sqlite3','personal/launch-settings.json','personal/local-act.html',*('personal/app/'+n for n in PERSONAL_ASSETS)}
    with zipfile.ZipFile(path) as z:
        infos=z.infolist();require(len(infos)<=FULL_ENTRIES and sum(x.file_size for x in infos)<=FULL_LIMIT,'Архив превышает допустимый размер или число файлов')
        names=[x.filename for x in infos];require(len(names)==len(set(names)) and len(names)==len({n.rstrip('/').casefold() for n in names}),'Повторяющиеся пути в архиве')
        require(FULL_MANIFEST in names,'Это старая или неполная копия; нужен полный ZIP формата 2')
        require(z.getinfo(FULL_MANIFEST).file_size<=32*1024**2,'Слишком большой манифест')
        m=json.loads(z.read(FULL_MANIFEST));require(m.get('format')==2 and isinstance(m.get('files'),dict) and isinstance(m.get('directories'),list),'Неподдерживаемый формат архива')
        files=m['files'];dirs=m['directories'];require(len(set(dirs))==len(dirs) and set(names)==set(files)|set(dirs)|{FULL_MANIFEST} and not set(files)&set(dirs),'Состав архива не совпадает с манифестом')
        require('contracts.sqlite3' in files and 'personal/launch-settings.json' in files and 'documents/' in dirs,'Неполный архив')
        for info in infos:
            n=info.filename;parts=archive_parts(n.rstrip('/'));mode=(info.external_attr>>16)&0o170000
            require(mode in (0,0o100000,0o040000) and not info.flag_bits&1,'Недопустимый тип файла архива')
            if n==FULL_MANIFEST:continue
            if info.is_dir():
                require(n in dirs and parts[0]=='documents' and info.file_size==0 and (len(parts)==1 or '/'.join(parts[:-1])+'/' in dirs),'Недопустимая папка архива')
                if extract is not None:(extract.joinpath(*parts)).mkdir(parents=True,exist_ok=True)
                continue
            require(n in files and (n in allowed or parts[0]=='documents' and len(parts)>1),'Недопустимый файл архива: '+n)
            if parts[0]=='documents':require('/'.join(parts[:-1])+'/' in dirs,'Отсутствует родительская папка')
            f=files[n];require(type(f.get('size')) is int and f['size']==info.file_size and re.fullmatch(r'[0-9a-f]{64}',f.get('sha256','')),'Некорректная контрольная сумма')
            h=hashlib.sha256();target=extract.joinpath(*parts) if extract is not None else None
            if target is not None:target.parent.mkdir(parents=True,exist_ok=True)
            with z.open(info) as src, (target.open('xb') if target is not None else open(os.devnull,'wb')) as dst:
                for block in iter(lambda:src.read(1024*1024),b''):h.update(block);dst.write(block)
            require(h.hexdigest()==f['sha256'],'Контрольная сумма не совпадает: '+n)
        return m

def restore_db_from(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(DB)) as dst:
        src.backup(dst);validate_backup_db(dst)

def recover_full_restore():
    marker=ROOT/RESTORE_MARKER
    if not marker.exists():return
    checked_path(marker);j=json.loads(marker.read_text(encoding='utf-8'));name=j['stage'];require(re.fullmatch(r'\.contracts-restore-[0-9a-f]{32}',name),'Некорректный журнал восстановления')
    stage=checked_path(ROOT.parent/name);require(stage.is_dir(),'Не найдена папка отката восстановления')
    # Always roll back an interrupted restore. Old files remain available until commit.
    old=stage/'old';require(old.is_dir(),'Нет страховочных данных')
    with closing(sqlite3.connect((old/'contracts.sqlite3').as_uri()+'?mode=ro',uri=True)) as c:validate_backup_db(c)
    restore_db_from(old/'contracts.sqlite3')
    if (stage/'old-documents').exists():
        if DOCS.exists():DOCS.rename(stage/('discard-'+uid()))
        (stage/'old-documents').rename(DOCS)
    for name,path in j['assets'].items():
        # Paths are only known local assets, launch settings and the UI hash manifest.
        require(name in ('launch-settings.json','original-ui-sha256.json') or name.startswith('app/') and len(archive_parts(name))==2 and (name[4:] in PERSONAL_ASSETS or name[4:].endswith('.html') and name[4:] not in ('index.html','auction-calculator.html')),'Недопустимый путь отката')
        dest=checked_path(ROOT/name);src=old/name
        if path:require(src.is_file(),'Нет файла отката: '+name);a.atomic_write(dest,src.read_bytes())
        else:dest.unlink(missing_ok=True)
    marker.unlink();shutil.rmtree(stage,ignore_errors=True)

def full_restore(b):
    require(b.get('confirmed') is True,'Подтвердите замену всех данных из доверенного архива')
    src=Path(txt(b.get('path'),4096,True));require(src.is_absolute() and src.is_file() and src.suffix.lower()=='.zip','Выберите существующий ZIP-архив')
    require(not (ROOT/RESTORE_MARKER).exists(),'Предыдущее восстановление не завершено; перезапустите программу')
    stage=ROOT.parent/('.contracts-restore-'+uid());stage.mkdir();old=stage/'old';old.mkdir();new=stage/'new';new.mkdir();marker=ROOT/RESTORE_MARKER
    safety=None
    with connect() as c:current_config=snapshot(c,'settings',{})
    try:
        # Work on a stable private copy, not an archive changing during cloud sync.
        archive=stage/'incoming.zip';require(src.stat().st_size<=FULL_LIMIT,'Архив слишком большой');shutil.copyfile(src,archive)
        m=verify_full_archive(archive,new)
        with closing(sqlite3.connect((new/'contracts.sqlite3').as_uri()+'?mode=ro',uri=True)) as c:validate_backup_db(c)
        launch_settings(json.loads((new/'personal/launch-settings.json').read_text(encoding='utf-8')))
        personal=personal_paths();require(set(personal)=={n for n in m['files'] if n.startswith('personal/') and n!='personal/launch-settings.json'},'Состав персональных шаблонов не соответствует установленному комплекту')
        # Keep the full prior state separately, beyond automatic rotation.
        db=backup();safety=BACKUPS/'before-restore'/('Before-restore-'+datetime.now(MSK).strftime('%Y%m%d-%H%M%S-%f')+'-'+uid()[:8]+'.zip');write_full_archive(safety,db);shutil.copyfile(db,old/'contracts.sqlite3')
        dests={n:f for n,f in personal.items()}
        if b.get('keepLaunch') is not True:dests['personal/launch-settings.json']=ROOT/'launch-settings.json'
        mf=ROOT/'original-ui-sha256.json';rollback={}
        for dest in [*dests.values(),mf]:
            rel=dest.relative_to(ROOT).as_posix();exists=dest.is_file();rollback[rel]=exists
            if exists:out=old/rel;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(dest,out)
        a.atomic_write(marker,enc({'stage':stage.name,'assets':rollback}).encode())
        # Swap document directory on the same volume, preserving old tree until commit.
        a.checked_docs_root();DOCS.rename(stage/'old-documents');(new/'documents').rename(DOCS)
        restore_db_from(new/'contracts.sqlite3')
        for name,dest in dests.items():a.atomic_write(dest,(new/name).read_bytes())
        if mf.is_file():
            hashes=json.loads(mf.read_text(encoding='utf-8'))
            for name,dest in personal.items():hashes['__local_act_copy__.html' if name=='personal/local-act.html' else dest.name]=stream_hash(dest)
            a.atomic_write(mf,(json.dumps(hashes,ensure_ascii=False,indent=2)+'\n').encode())
            verify_ui()
        with connect() as c:
            # Historical success markers refer to the old PC/archive, not the restored state.
            cfg=snapshot(c,'settings',{});cfg={k:v for k,v in cfg.items() if not k.startswith(('autoBackup','backup','cloud')) or k in ('cloudFolder','cloudRemote')};cfg.update(cloudFolder=current_config.get('cloudFolder',''),cloudRemote=current_config.get('cloudRemote',''),cloudStatus='Данные восстановлены; проверьте подключение облака на этом ПК',cloudVerified=False);put(c,'settings',cfg)
        count=len(records_from_db());marker.unlink();return dict(ok=True,safetyPath=str(safety),records=count,restartRecommended=True)
    except Exception:
        if marker.exists():recover_full_restore()
        raise
    finally:
        if not marker.exists():shutil.rmtree(stage,ignore_errors=True)

def records_from_db():
    with connect() as c:return records(c)

def prune_archives(dest,latest):
    # Never touch arbitrary ZIPs, directories, symlinks, or files in other folders.
    # Always retain the just-created verified archive, even if the PC clock moved back.
    try:
        candidates=[f for f in dest.iterdir() if f!=latest and ARCHIVE_NAME.fullmatch(f.name) and not f.is_symlink() and f.is_file()]
        candidates.sort(key=lambda f:f.name,reverse=True)
        for f in candidates[ARCHIVE_LIMIT-1:]:f.unlink()
        return ''
    except OSError as e:return 'Не удалось удалить старые архивы: '+str(e)

def local_archive_dir():
    d=BACKUPS/'full';d.mkdir(parents=True,exist_ok=True);return d

def archive_valid(path,cfg):
    return path.is_file() and path.parent.resolve()==local_archive_dir().resolve() and ARCHIVE_NAME.fullmatch(path.name) and cloud_hash(path)==(cfg.get('autoBackupSize'),cfg.get('autoBackupMD5'))

def copy_verified_archive(source,dest):
    out=dest/source.name
    if out.exists():require(out.is_file() and not out.is_symlink() and stream_hash(out)==stream_hash(source),'Архив с таким именем уже существует и отличается')
    else:
        tmp=dest/('.'+source.name+'.'+uid()+'.tmp')
        try:
            shutil.copyfile(source,tmp);require(stream_hash(tmp)==stream_hash(source),'Ошибка проверки копии');os.replace(tmp,out)
        finally:tmp.unlink(missing_ok=True)
    return out

def safe_sync_copy(c,backup_file=None,force=True):
    if snapshot(c,'settings') is None:put(c,'settings',{});c.commit()
    cfg=snapshot(c,'settings',{});raw=cfg.get('cloudFolder','');remote=cloud_remote(cfg.get('cloudRemote',''));day=today()
    last=Path(cfg.get('autoBackupArchive',''));valid=False
    try:
        if not force and cfg.get('autoBackupDay')==day and not cfg.get('autoBackupRetry') and last.is_file() and last.parent.resolve()==local_archive_dir().resolve() and ARCHIVE_NAME.fullmatch(last.name) and last.stat().st_size==cfg.get('autoBackupSize'):
            # The daily archive already exists. Do not re-read every document repeatedly.
            if remote and (cfg.get('cloudPending') or cfg.get('cloudVerified')):return cfg
            if not remote and (not raw or cfg.get('cloudPath') and Path(cfg['cloudPath']).is_file()):return cfg
    except OSError:pass
    try:fp=backup_fingerprint(c)
    except Exception as e:return update_meta(c,autoBackupRetry=True,cloudStatus='ОШИБКА подготовки резервной копии: '+str(e))
    try:valid=archive_valid(last,cfg)
    except (OSError,ValueError):pass
    day=today();due=not valid or (fp!=cfg.get('autoBackupFingerprint') and (force or cfg.get('autoBackupDay')!=day))
    if due:
        try:
            backup_file=backup_file or backup()
            last=local_archive_dir()/('ContractsIP-'+datetime.now(MSK).strftime('%Y%m%d-%H%M%S-%f')+'-'+uid()[:8]+'.zip')
            write_full_archive(last,backup_file);size,md5=cloud_hash(last)
            # Update the metadata before retiring old archives. The newest verified ZIP remains available.
            cfg=update_meta(c,autoBackupArchive=str(last),autoBackupSize=size,autoBackupMD5=md5,autoBackupDay=day,autoBackupAt=cloud_time(),autoBackupFingerprint=fp,autoBackupRetry=False,cloudPending=None,cloudVerified=False,cloudRetentionWarning=prune_archives(last.parent,last),cloudStatus='Полный локальный архив создан и проверен')
        except Exception as e:return update_meta(c,autoBackupRetry=True,cloudStatus='ОШИБКА локального резервного копирования: '+str(e))
    if not due and not cfg.get('autoBackupRetry') and not force:
        # Pending direct uploads have their own independent retry worker.
        if remote and (cfg.get('cloudPending') or cfg.get('cloudVerified')):return cfg
        if not remote and (not raw or cfg.get('cloudPath') and Path(cfg['cloudPath']).is_file()):return cfg
    size,md5=cloud_hash(last)
    if remote and raw:return update_meta(c,autoBackupRetry=False,cloudStatus='Выберите одно место хранения: облако или папку',cloudPending=None,cloudVerified=False)
    if remote:
        if managed_match(remote) and not managed_ready(remote):return update_meta(c,autoBackupRetry=False,cloudStatus='ОШИБКА облака: подключите аккаунт на этом ПК; локальный ZIP сохранён',cloudPending=None,cloudVerified=False)
        job=cfg.get('cloudPending')
        if not isinstance(job,dict) or job.get('path')!=str(last) or job.get('remote')!=remote:job=dict(id=uid(),remote=remote,path=str(last),size=size,md5=md5)
        return update_meta(c,autoBackupRetry=False,cloudPath=str(last),cloudSize=size,cloudChecksum=md5,cloudPending=job,cloudVerified=False,cloudStatus='Локальный ZIP сохранён; ожидается загрузка в облако',cloudCheckError='')
    if raw:
        try:
            out=copy_verified_archive(last,cloud_destination(raw));warning=prune_archives(out.parent,out)
            return update_meta(c,autoBackupRetry=False,cloudAt=cloud_time(),cloudPath=str(out),cloudSize=size,cloudChecksum=md5,cloudPending=None,cloudVerified=False,cloudRetentionWarning=warning,cloudStatus='Копия сохранена и проверена в выбранной папке')
        except Exception as e:return update_meta(c,autoBackupRetry=True,cloudStatus='ОШИБКА резервного копирования: '+str(e)+'; локальный ZIP сохранён',cloudPending=None,cloudVerified=False)
    return update_meta(c,autoBackupRetry=False,cloudPending=None,cloudVerified=False,cloudStatus='Полный локальный архив сохранён; внешнее хранилище не подключено')

def auto_backup_tick(force=False):
    with LOCK,connect() as c:
        if (ROOT/RESTORE_MARKER).exists():return True
        return bool(safe_sync_copy(c,force=force).get('autoBackupRetry'))

def auto_backup_worker(stop,wake,config_wake):
    # First check on start, then every 30 minutes; failed copies retry every minute.
    while not stop.is_set():
        retry=False
        try:retry=auto_backup_tick()
        except Exception:logging.exception('Automatic backup failed');retry=True
        wake.set() # wake the independent rclone verifier, if configured
        config_wake.wait(AUTO_BACKUP_RETRY if retry else AUTO_BACKUP_INTERVAL);config_wake.clear()

def queue_cloud_check(c):
    cfg=snapshot(c,'settings',{});remote=cloud_remote(cfg.get('cloudRemote',''));require(remote,'Настройте remote rclone в настройках')
    path=cfg.get('cloudPath','');md5=cfg.get('cloudChecksum','');size=cfg.get('cloudSize');require(path and re.fullmatch('[0-9a-f]{32}',md5) and type(size) is int and size>0,'Сначала создайте облачную копию')
    job=dict(id=uid(),remote=remote,path=path,size=size,md5=md5,verifyOnly=bool(cfg.get('cloudVerified') or cfg.get('cloudServerPath')))
    update_meta(c,cloudPending=job,cloudVerified=False,cloudStatus='Ожидается проверка через rclone',cloudCheckError='')

def cloud_attempt(stop,run=None):
    with LOCK,connect() as c:
        if (ROOT/RESTORE_MARKER).exists():return False
        job=snapshot(c,'settings',{}).get('cloudPending')
    if not job or stop.is_set():return False
    try:target=verify_cloud_file(job,stop,run);err=''
    except InterruptedError:return False
    except Exception as exc:target='';err=str(exc) if isinstance(exc,ValueError) and not isinstance(exc,json.JSONDecodeError) else 'Не удалось проверить облачный архив'
    if stop.is_set():return False
    with LOCK,connect() as c:
        cfg=snapshot(c,'settings',{})
        if cfg.get('cloudPending')!=job:return False
        at=cloud_time()
        if err:update_meta(c,cloudVerified=False,cloudVerifyAt=at,cloudStatus='ОШИБКА облачной проверки: '+err+' Повтор через 60 секунд.',cloudCheckError=err)
        else:update_meta(c,cloudVerified=True,cloudAt=at,cloudVerifyAt=at,cloudLastVerifiedAt=at,cloudLastVerifiedPath=target,cloudServerPath=target,cloudStatus='Копия подтверждена в облаке (размер и контрольная сумма совпадают)',cloudCheckError='',cloudPending=None)
    if not err and managed_match(job['remote']) and run is None:
        # Use the original immutable credential ID; don't rotate if settings changed.
        with LOCK,connect() as c:
            cfg=snapshot(c,'settings',{})
            if cfg.get('cloudRemote')!=job['remote'] or cfg.get('cloudLastVerifiedPath')!=target:return True
        warning=''
        try:warning=cloud_rotate(job['remote'],Path(job['path']).name,stop)
        except Exception:warning='Не удалось удалить старые облачные архивы; новые данные сохранены'
        with LOCK,connect() as c:
            if snapshot(c,'settings',{}).get('cloudLastVerifiedPath')==target:update_meta(c,cloudRetentionWarning=warning)
    return True
def cloud_worker(stop,wake):
    while not stop.is_set():
        try:cloud_attempt(stop)
        except Exception:logging.exception('Cloud verification worker failed')
        wake.wait(60);wake.clear()

class BrowserLifecycle:
    """Explicit tab-close + grace period; long lease for throttled background tabs."""
    def __init__(self, clock=time.monotonic, grace=15, lease=180, startup=120):
        self.clock=clock;self.grace=grace;self.lease=lease;self.startup=startup
        self.lock=threading.Lock();self.tabs={};self.deadline=clock()+startup
        self.operations=0;self.closing=False;self.background=False
    def wake(self):
        with self.lock:
            if self.closing:return False
            if not any(v[1] for v in self.tabs.values()):self.deadline=self.clock()+self.startup
            return True
    def update(self, tab, seq, opened):
        with self.lock:
            if self.closing:return False
            now=self.clock();previous=self.tabs.get(tab)
            if previous and seq<=previous[0]:return True
            if len(self.tabs)>=4096 and tab not in self.tabs:return False
            self.tabs[tab]=(seq,opened,now)
            if opened:self.deadline=None
            elif not any(v[1] for v in self.tabs.values()):self.deadline=now+self.grace
            return True
    def begin(self):
        with self.lock:
            if self.closing:return False
            self.operations+=1;return True
    def end(self):
        with self.lock:self.operations-=1
    def set_background(self, enabled):
        with self.lock:
            self.background=enabled
            if not enabled and not any(v[1] for v in self.tabs.values()):self.deadline=self.clock()+self.grace
    def expire(self):
        with self.lock:
            if self.closing:return True
            now=self.clock()
            for k,(seq,opened,last) in list(self.tabs.items()):
                if opened and now-last>=self.lease:self.tabs[k]=(seq,False,now)
                elif not opened and now-last>=self.lease*2:del self.tabs[k]
            if self.background:return False
            if any(v[1] for v in self.tabs.values()):return False
            if self.deadline is None:self.deadline=now+self.grace
            if now>=self.deadline and not self.operations:self.closing=True;return True
            return False

# Account-free city lookup. Explicit requests only, cached and serialized.
from functools import lru_cache
GEO_ENDPOINTS={'search':'https://photon.komoot.io/api/', 'timezone':'https://timeapi.io/api/timezone/coordinate'}
GEO_LOCK=threading.Lock()
GEO_LAST=0.0

def geo_request(endpoint,params):
    global GEO_LAST
    require(endpoint in GEO_ENDPOINTS,'Недопустимый запрос поиска города')
    url=GEO_ENDPOINTS[endpoint]; host=urlsplit(url).hostname
    with GEO_LOCK:
        time.sleep(max(0,1-(time.monotonic()-GEO_LAST)))
        try:
            with urlopen(Request(url+'?'+urlencode(params,doseq=True),headers={'Accept':'application/json','Accept-Language':'ru','User-Agent':'ContractsIP/021 (https://github.com/beta73b-del/contract-accounting-updates)'}),timeout=8) as response:
                require(urlsplit(response.geturl()).scheme=='https' and urlsplit(response.geturl()).hostname==host,'Недопустимое перенаправление')
                data=response.read(524289)
            require(len(data)<=524288,'Слишком большой ответ сервиса')
            payload=json.loads(data)
        except (OSError,URLError,UnicodeError,json.JSONDecodeError):
            raise ValueError('Интернет-поиск недоступен. Проверьте интернет или воспользуйтесь локальным справочником.') from None
        finally:GEO_LAST=time.monotonic()
    require(isinstance(payload,dict),'Некорректный ответ сервиса')
    return payload

def geo_coordinates(lat,lng):
    require(not isinstance(lat,bool) and not isinstance(lng,bool),'Некорректные координаты')
    try:lat,lng=float(lat),float(lng)
    except (TypeError,ValueError,OverflowError):raise ValueError('Некорректные координаты') from None
    require(math.isfinite(lat) and math.isfinite(lng) and -90<=lat<=90 and -180<=lng<=180,'Некорректные координаты')
    return lat,lng

def geo_zone(value):
    return value if isinstance(value,str) and len(value)<=100 and re.fullmatch(r'[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*',value) else ''

def geo_search(body):
    q=body.get('query');require(isinstance(q,str) and 2<=len(q.strip())<=120,'Введите название населённого пункта (2–120 символов)')
    return geo_search_cached(' '.join(q.split()).lower())

@lru_cache(maxsize=256)
def geo_search_cached(q):
    payload=geo_request('search',dict(q=q,limit=20,layer=['city','locality','district']))
    rows=payload.get('features');require(isinstance(rows,list),'Некорректный список населённых пунктов')
    result=[];seen=set()
    def clean(v):return v.strip()[:200] if isinstance(v,str) else ''
    for row in rows[:20]:
        if not isinstance(row,dict):continue
        p=row.get('properties');g=row.get('geometry')
        if not isinstance(p,dict) or not isinstance(g,dict) or g.get('type')!='Point':continue
        coords=g.get('coordinates')
        if not isinstance(coords,list) or len(coords)<2:continue
        try:lat,lng=geo_coordinates(coords[1],coords[0])
        except ValueError:continue
        name=clean(p.get('name'));key=(name,clean(p.get('state')),clean(p.get('country')),lat,lng)
        if not name or key in seen:continue
        seen.add(key)
        result.append(dict(id=len(result)+1,name=name,region=clean(p.get('state')),district=clean(p.get('county') or p.get('district')),country=clean(p.get('country')),lat=lat,lng=lng,zone=''))
    return dict(places=result)

def geo_timezone(body):
    lat,lng=geo_coordinates(body.get('lat'),body.get('lng'))
    return geo_timezone_cached(lat,lng)

@lru_cache(maxsize=256)
def geo_timezone_cached(lat,lng):
    payload=geo_request('timezone',dict(latitude=lat,longitude=lng))
    zone=geo_zone(payload.get('timeZone'));require(bool(zone),'Часовой пояс для выбранного пункта не найден')
    return dict(zone=zone)

# 019's updater excludes this personal editor file. Serve the verified Moscow-date change without replacing it.
CALCULATOR_SOURCE_HASH='4f07723b9c7810e02afb85997cca9f4942c02563db7d2e058a8c6a088007ae15'
CALCULATOR_SERVED_HASH='bb40ecad0dff26cb1e3752cc1bb617f3b672983707c0d2be169c95869576c947'
CALCULATOR_REPLACEMENTS=[(b'new Date().getFullYear()', b"Number(new Intl.DateTimeFormat('en',{timeZone:'Europe/Moscow',year:'numeric'}).format(new Date()))"), (b"new Date().toLocaleDateString('ru-RU')", b"new Date().toLocaleDateString('ru-RU',{timeZone:'Europe/Moscow'})")]
# Keep the personal calculator file unchanged; strip only routine success labels in served UI.
CALCULATOR_REPLACEMENTS += [
    ('● Сохранено автоматически'.encode(), b''),
    ('Сохранение…'.encode(), b''),
    ('<p>Несколько контрактов и позиций · независимые расчёты · УСН 5% / 15%</p>'.encode(), b''),
    (b'</style>', b'#save-status:empty,.tax-info:not(.warning){display:none!important}</style>'),
]

# 028: remove explanatory text only; never alter calculator formulas or personal source file.
CALCULATOR_REPLACEMENTS += [
    ('<details class="calc-explanation"><summary>Как учитываются расходы</summary><p>Закупка, логистика, комиссия и доп. расходы входят в налоговую себестоимость. Цены — с точностью до копейки.</p></details>'.encode(), b''),
    ('<details class="bottom calc-assumptions"><summary>Условия расчёта и ограничения</summary><p>Выбранная ставка УСН используется для планового расчёта цены. Расходы учитываются как допустимые и подтверждённые. НДС, страховые взносы и минимальный годовой налог 1% в модель контракта не включены. Данные контрактов автоматически сохраняются в браузере.</p></details>'.encode(), b''),
]
def ui_bytes(p):
    raw=p.read_bytes()
    if p==APP/'auction-calculator.html':
        require(hashlib.sha256(raw).hexdigest()==CALCULATOR_SOURCE_HASH,'Исходный файл калькулятора не соответствует сборке')
        for before,after in CALCULATOR_REPLACEMENTS:
            require(raw.count(before)==1,'Несовместимая версия калькулятора');raw=raw.replace(before,after)
        require(hashlib.sha256(raw).hexdigest()==CALCULATOR_SERVED_HASH,'Ошибка проверки калькулятора')
    return raw

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        logging.getLogger("contracts").info(format, *args)
    def allowed(self):return self.headers.get('Host','').lower() in ('localhost','127.0.0.1',f'localhost:{PORT}',f'127.0.0.1:{PORT}')
    def send(self,b,typ,code=200,filename=None):
        self.send_response(code);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Contracts-Build',BUILD);self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');
        if filename:self.send_header('Content-Disposition','attachment; filename="'+filename+'"')
        self.end_headers();self.wfile.write(b)
    def js(self,v,code=200):self.send(enc(v).encode(),'application/json; charset=utf-8',code)
    def error(self,msg,code=400):self.js({'error':msg},code)
    def do_GET(self):
        if not self.allowed():return self.error('Только локальное подключение',403)
        path=urlsplit(self.path).path
        if path=='/__build':return self.js(dict(build=BUILD,instance=INSTANCE,storage='SQLite',port=PORT,dbPath=str(DB)))
        if path=='/api/browser-session':
            life=getattr(self.server,'lifecycle',None)
            if self.headers.get('X-Contracts-Launch')!='1':return self.error('Требуется локальный запрос',403)
            if life and not life.wake():return self.error('Сервер завершает работу',503)
            return self.js(dict(key=NONCE))
        if path=='/__check':return self.send((ROOT/'browser-check.html').read_bytes(),'text/html; charset=utf-8')
        if path in ('/api/bootstrap','/api/notes','/api/competitors'):
            try:
                with LOCK,connect() as c:return self.js(boot(c) if path.endswith('bootstrap') else snapshot(c,path.rsplit('/',1)[1]))
            except Exception as e:traceback.print_exc();return self.error(str(e),500)
        if path=='/':name='index.html'
        elif path=='/favicon.ico':name='favicon.ico'
        elif path.startswith('/app/'):name=unquote(path[5:])
        else:return self.error('Не найдено',404)
        p=(APP/name).resolve()
        if not p.is_relative_to(APP.resolve()) or not p.is_file():return self.error('Не найдено',404)
        typ={'.mjs':'text/javascript','.js':'text/javascript','.css':'text/css','.html':'text/html','.json':'application/json','.png':'image/png','.ico':'image/x-icon'}.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or 'application/octet-stream'
        return self.send(ui_bytes(p),typ+('; charset=utf-8' if typ.startswith('text/') else ''))
    def do_POST(self):
        life=getattr(self.server,'lifecycle',None)
        if urlsplit(self.path).path=='/api/browser-presence':
            if not self.allowed() or self.headers.get('Origin')!='http://'+self.headers.get('Host',''):return self.error('Только локальная сессия',403)
            if not self.headers.get('Content-Type','').startswith('application/json'):return self.error('Требуется JSON',415)
            try:
                n=int(self.headers.get('Content-Length','0'));require(0<n<=1024,'Некорректный размер');b=json.loads(self.rfile.read(n));require(isinstance(b,dict),'Некорректный JSON')
                require(isinstance(b.get('key'),str) and secrets.compare_digest(b['key'],NONCE),'Неверный ключ сессии')
                tab=b.get('tab');seq=b.get('seq');opened=b.get('open')
                require(isinstance(tab,str) and re.fullmatch(r'[a-f0-9-]{36}',tab) and type(seq) is int and 0<seq<2**53 and type(opened) is bool,'Некорректная сессия')
                if life and not life.update(tab,seq,opened):return self.error('Сервер завершает работу',503)
                return self.js(dict(ok=True))
            except (ValueError,TypeError,KeyError) as e:return self.error(str(e),400)
        if life and not life.begin():return self.error('Сервер завершает работу',503)
        try:return self.handle_operation()
        finally:
            if life:life.end()
    def handle_operation(self):
        if not self.allowed() or not secrets.compare_digest(self.headers.get('X-Contracts-Key',''),NONCE):return self.error('Сессия устарела. Обновите страницу',403)
        if not self.headers.get('Content-Type','').startswith('application/json'):return self.error('Требуется Content-Type: application/json',415)
        try:
            length=int(self.headers.get('Content-Length','0'));require(0<=length<=131072,'Превышен размер запроса');b=json.loads(self.rfile.read(length) or b'{}');require(isinstance(b,dict),'Некорректный JSON');path=urlsplit(self.path).path
            # Read-only network lookup does not hold the database write lock.
            if path in ('/api/city/search','/api/city/timezone'):
                if getattr(self.server,'update_restart',False):return self.error('Выполняется обновление',503)
                if (ROOT/RESTORE_MARKER).exists():return self.error('Восстановление не завершено; перезапустите приложение',503)
                return self.js(geo_search(b) if path.endswith('/search') else geo_timezone(b))
            if path in ('/api/cloud/connect','/api/cloud/list','/api/cloud/restore','/api/cloud/check'):
                return self.error('macOS: облачное резервирование пока не подключено.',400)
            if path in ('/api/cloud/auth-status',):
                if getattr(self.server,'update_restart',False) or (ROOT/RESTORE_MARKER).exists():return self.error('Операция сейчас недоступна',503)
                if path=='/api/cloud/connect':return self.js(start_cloud_auth(b.get('provider')))
                if path=='/api/cloud/auth-status':return self.js(cloud_auth_status())
                remote=cloud_remote(b.get('remote',''));require(managed_ready(remote),'Подключите аккаунт')
                if path=='/api/cloud/list':return self.js(dict(archives=[dict(name=x['Name'],size=x['Size']) for x in cloud_list(remote)]))
                require(b.get('confirmed') is True,'Подтвердите восстановление всех данных');name=b.get('name');require(isinstance(name,str) and ARCHIVE_NAME.fullmatch(name),'Недопустимое имя архива')
                with LOCK,connect() as c:before=backup_fingerprint(c)
                found=[x for x in cloud_list(remote) if x['Name']==name];require(len(found)==1,'Архив не найден')
                with tempfile.TemporaryDirectory(prefix='contractsip-restore-') as tmp:
                    dest=Path(tmp)/name;run_for(remote,['copyto',remote+'ContractsIP-SQLite-backups/'+name,str(dest)],CLOUD_STOP)
                    require(dest.is_file() and dest.stat().st_size==found[0]['Size'],'Размер скачанного архива не совпадает')
                    hashes=found[0].get('Hashes');remote_md5=hashes.get('MD5') if isinstance(hashes,dict) else ''
                    if remote_md5:require(isinstance(remote_md5,str) and cloud_hash(dest)[1]==remote_md5.lower(),'Контрольная сумма скачанного архива не совпадает')
                    verify_full_archive(dest)
                    with LOCK:
                        require(not getattr(self.server,'update_restart',False),'Выполняется обновление')
                        with connect() as c:require(backup_fingerprint(c)==before,'Данные изменились при загрузке. Повторите восстановление.')
                        result=full_restore(dict(confirmed=True,path=str(dest),keepLaunch=True))
                        with connect() as c:update_meta(c,cloudFolder='',cloudRemote=remote,cloudStatus='Восстановлено из облака; новая копия будет создана после проверки данных',cloudVerified=False,cloudPending=None)
                    return self.js(result)
            with LOCK:
                if getattr(self.server,'update_restart',False):return self.error('Выполняется обновление',503)
                if (ROOT/RESTORE_MARKER).exists():return self.error('Восстановление не завершено; перезапустите приложение',503)
                if path in ('/api/update/check','/api/update/install'):
                    return self.error('macOS: обновления Windows не применяются. Используйте отдельный пакет macOS из репозитория.',400)
                if path in ('/api/transfer-package','/api/choose-browser'):
                    return self.error('macOS: используйте полный локальный ZIP и системный браузер.',400)
                if path=='/api/launch/settings':
                    require(b.get('browser','system')=='system' and not b.get('autostart') and not b.get('browserPath'),'macOS: пока доступен системный браузер без автозапуска')
                    cfg=save_launch_settings(b);life=getattr(self.server,'lifecycle',None)
                    if life:life.set_background(cfg['background'])
                    return self.js(dict(launch=cfg,browsers=detect_browsers(),port=PORT))
                if path=='/api/choose-browser':
                    import tkinter as tk
                    from tkinter import filedialog
                    t=tk.Tk();t.withdraw();t.attributes('-topmost',True)
                    try:return self.js(dict(path=filedialog.askopenfilename(parent=t,filetypes=[('Windows EXE','*.exe')])))
                    finally:t.destroy()
                if path=='/api/update/check':
                    import updater
                    result=updater.check();result['last']=updater.last_status();return self.js(result)
                if path=='/api/update/install':
                    import updater
                    require(b.get('confirmed') is True,'Подтвердите обновление');require(sys.platform=='win32' and (ROOT/'ContractsIP.exe').is_file(),'Установка через интерфейс доступна в Windows')
                    result=updater.prepare(expected=b.get('version'));self.server.update_restart=True
                    life=getattr(self.server,'lifecycle',None)
                    if life:
                        with life.lock:life.closing=True
                    try:self.js(result)
                    finally:threading.Thread(target=self.server.shutdown,daemon=True).start()
                    return
                if path=='/api/restore-backup':return self.js(restore(b))
                if path=='/api/choose-backup-zip':
                    return self.js(dict(path=mac_choose('file')))
                if path=='/api/restore-full-backup':return self.js(full_restore({**b,'keepLaunch':True}))
                if path=='/api/shutdown':require(b.get('confirmed') is True,'Подтвердите завершение');self.js(dict(ok=True,message='Завершение программы'));threading.Thread(target=self.server.shutdown,daemon=True).start();return
                # Acquire exclusive write transaction before reading a revision. Context manager rolls back all errors.
                with connect() as c:
                    # Read-only auxiliary and backup operations must not hold a write transaction while copying DB.
                    if path=='/api/transfer-package':result=a.transfer_package(c,b)
                    elif path=='/api/backup':
                        safe_sync_copy(c,force=True);result=meta(c,check_folder=True)
                    elif path=='/api/sync':
                        safe_sync_copy(c)
                        result=meta(c,check_folder=True)
                    elif path=='/api/cloud/check':queue_cloud_check(c);result=meta(c)
                    elif path=='/api/cloud/status':result=meta(c,check_folder=True)
                    elif path=='/api/backups':result=dict(backups=backup_list())
                    elif path=='/api/export-executed':return self.send(export_executed(c,b),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',filename='executed-contracts.xlsx')
                    elif path=='/api/open-folder':
                        require(b.get('kind') in ('backup','database','package'),'Неизвестная папка');BACKUPS.mkdir(exist_ok=True);open_dir({'backup':BACKUPS,'database':ROOT,'package':ROOT.parent}[b['kind']]);result=dict(ok=True)
                    elif path=='/api/choose-folder':
                        result=dict(folder=mac_choose('folder'))
                    else:
                        if path in ('/api/delete-record','/api/trash/restore','/api/trash/clear'):backup()
                        c.execute('BEGIN IMMEDIATE')
                        if path=='/api/record':
                            r=save_record(c,b['record']);folder_error='';f=None
                            try:
                                f=folder(c,r['id'],'status')
                                if not f['known'] and r.get('customer') and r.get('product'):f=folder(c,r['id'],'ensure')
                                if f['known']:f=folder(c,r['id'],'sync');require(f['exists'],'Папка документов не найдена; пустая папка не создана')
                            except Exception as e:folder_error=str(e)
                            result=dict(record=r,folder=f,folderError=folder_error,**changed(c))
                        elif path=='/api/delete-record':delete_record(c,b);result=changed(c)
                        elif path=='/api/stock':stock_action(c,b);result=changed(c)
                        elif path=='/api/trash/list':result=dict(items=trash_items(c))
                        elif path=='/api/trash/restore':trash_restore(c,b);result=dict(items=trash_items(c),**changed(c))
                        elif path=='/api/trash/clear':trash_clear(c,b);result=dict(items=trash_items(c),**changed(c))
                        elif path=='/api/finance':result=dict(finance=finance(c,b),**meta(c))
                        elif path=='/api/notes':result=dict(notes=notes(c,b),cloudStatus=meta(c)['cloudStatus'])
                        elif path=='/api/competitors':result=competitors(c,b)
                        elif path=='/api/contract-folder':result=folder(c,b.get('id'),b.get('action'))
                        elif path=='/api/letter':result=letter(c,b)
                        elif path=='/api/ui-state':
                            value=ui_state(b);session=b.get('session','');seq=b.get('seq',0);require(isinstance(session,str) and len(session)<=100 and type(seq) is int and 0<=seq<2**53,'Некорректная последовательность');old=snapshot(c,'settings',{});seen=old.get('uiSequence',{});
                            if not session or seq>seen.get(session,-1):
                                seen[session]=seq;update_meta(c,uiState=value,uiSequence=dict(list(seen.items())[-32:]))
                            result=dict(ok=True)
                        elif path=='/api/settings':
                            owner=txt(b.get('owner'),160);cloud=txt(b.get('cloudFolder'),2000);remote=txt(b.get('cloudRemote'),2000);cloud_remote(remote);require(not cloud or Path(cloud).is_absolute(),'Укажите полный путь к папке резервных копий')
                            require(not remote,'macOS: облачное резервирование пока не подключено');require(not (cloud and remote),'Выберите одно место хранения');old=snapshot(c,'settings',{})
                            require(not remote or managed_ready(remote) or remote==old.get('cloudRemote'),'Подключите аккаунт через настройки')
                            put(c,'owner',owner)
                            changed_destination=(cloud,remote)!=(old.get('cloudFolder',''),old.get('cloudRemote',''))
                            reset=dict(cloudAt='',cloudPath='',cloudVerified=False,cloudPending=None,cloudVerifyAt='',cloudLastVerifiedAt='',cloudLastVerifiedPath='',cloudServerPath='',cloudChecksum='',cloudSize=0,cloudCheckError='',cloudRetentionWarning='',autoBackupRetry=True,autoBackupLocalPath='',autoBackupLocalFingerprint='',autoBackupLocalHash='') if changed_destination else {}
                            update_meta(c,cloudFolder=cloud,cloudRemote=remote,cloudStatus='Настройки сохранены' if changed_destination else old.get('cloudStatus','Облачная папка не настроена'),**reset)
                            # Finish SQLite write before taking a snapshot on a separate connection.
                            c.commit()
                            safe_sync_copy(c,force=changed_destination)
                            result=dict(owner=owner,cloudFolder=cloud,cloudRemote=remote,**meta(c,check_folder=True))
                        else:return self.error('Неизвестный маршрут',404)
                if path in ('/api/sync','/api/backup','/api/cloud/check','/api/settings') and hasattr(self.server,'cloud_wake'):self.server.cloud_wake.set()
                if path in ('/api/sync','/api/backup','/api/settings') and hasattr(self.server,'auto_wake'):self.server.auto_wake.set()
                return self.js(result)
        except (ValueError,KeyError,TypeError,AttributeError,OverflowError) as e:return self.error(str(e))
        except Exception as e:traceback.print_exc();return self.error('Операция не завершена: '+str(e),500)
def verify_ui():
    manifest=json.loads((ROOT/'original-ui-sha256.json').read_text(encoding='utf-8'))
    require(len(manifest)==28,'Неполный манифест интерфейса сборки')
    local_digest=manifest.pop('__local_act_copy__.html',None)
    if local_digest is not None:
        candidates=[f for f in APP.glob('*.html') if f.name not in manifest and hashlib.sha256(f.read_bytes()).hexdigest()==local_digest]
        require(len(candidates)==1,'Не найден локальный шаблон акта');manifest[candidates[0].name]=local_digest
    for name,digest in manifest.items():
        f=APP/name
        require(f.is_file() and hashlib.sha256(ui_bytes(f)).hexdigest()==digest,'Файл интерфейса отсутствует или изменён: '+name)
    return manifest

def startup_probe(server, manifest):
    url=f'http://127.0.0.1:{server.server_port}'
    with urlopen(url+'/__build',timeout=5) as response:
        info=json.load(response)
        require(info['build']==BUILD and info['instance']==INSTANCE,'Ответил другой сервер, запуск остановлен')
    from urllib.parse import quote
    for name,digest in manifest.items():
        with urlopen(url+'/app/'+quote(name),timeout=5) as response:
            require(response.headers.get('X-Contracts-Build')==BUILD,'Ответил другой сервер')
            require(hashlib.sha256(response.read()).hexdigest()==digest,'Ошибка передачи файла: '+name)
            if name.endswith('.mjs'):require(response.headers.get_content_type()=='text/javascript','Неверный MIME: '+name)
            if name.endswith('.css'):require(response.headers.get_content_type()=='text/css','Неверный MIME: '+name)
    with urlopen(url+'/',timeout=5) as response:
        require(hashlib.sha256(response.read()).hexdigest()==manifest['index.html'],'Главная страница не соответствует сборке')
    with urlopen(url+'/api/bootstrap',timeout=5) as response:
        data=json.load(response)
        require(isinstance(data['records'],list) and isinstance(data['stock']['items'],list),'Ошибка структуры данных')
    return len(data['records'])

class GracefulServer(ThreadingHTTPServer):
    daemon_threads=False
    block_on_close=True
    def get_request(self):
        sock,addr=super().get_request();sock.settimeout(15);return sock,addr

def install_shutdown_handlers(stop,done):
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    if sys.platform!='win32':return
    # Hidden top-level window receives Windows session-end notifications even when Python runs without a console.
    def listen():
        try:
            import ctypes as C
            from ctypes import wintypes as W
            user=C.WinDLL('user32',use_last_error=True);kernel=C.WinDLL('kernel32',use_last_error=True)
            LRESULT=C.c_ssize_t;WNDPROC=C.WINFUNCTYPE(LRESULT,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
            class WC(C.Structure):
                _fields_=[('style',W.UINT),('lpfnWndProc',WNDPROC),('cbClsExtra',C.c_int),('cbWndExtra',C.c_int),('hInstance',W.HINSTANCE),('hIcon',W.HICON),('hCursor',W.HANDLE),('hbrBackground',W.HBRUSH),('lpszMenuName',W.LPCWSTR),('lpszClassName',W.LPCWSTR)]
            user.DefWindowProcW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];user.DefWindowProcW.restype=LRESULT
            kernel.GetModuleHandleW.argtypes=[W.LPCWSTR];kernel.GetModuleHandleW.restype=W.HMODULE
            @WNDPROC
            def proc(hwnd,msg,wparam,lparam):
                if msg==0x0011:return 1 # WM_QUERYENDSESSION: do not veto OS shutdown
                if msg==0x0016 and wparam: # WM_ENDSESSION
                    stop.set();done.wait(3);return 0
                return user.DefWindowProcW(hwnd,msg,wparam,lparam)
            inst=kernel.GetModuleHandleW(None);name='ContractsIPShutdown_'+INSTANCE;wc=WC();wc.lpfnWndProc=proc;wc.hInstance=inst;wc.lpszClassName=name
            user.RegisterClassW.argtypes=[C.POINTER(WC)];user.RegisterClassW.restype=W.ATOM
            if not user.RegisterClassW(C.byref(wc)):raise C.WinError(C.get_last_error())
            user.CreateWindowExW.argtypes=[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,W.LPVOID];user.CreateWindowExW.restype=W.HWND
            hwnd=user.CreateWindowExW(0,name,name,0,0,0,0,0,None,None,inst,None)
            if not hwnd:raise C.WinError(C.get_last_error())
            user.GetMessageW.argtypes=[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT];user.GetMessageW.restype=C.c_int
            user.TranslateMessage.argtypes=[C.POINTER(W.MSG)];user.DispatchMessageW.argtypes=[C.POINTER(W.MSG)];user.DispatchMessageW.restype=LRESULT
            logging.info('Windows shutdown listener ready');msg=W.MSG()
            while user.GetMessageW(C.byref(msg),None,0,0)>0:user.TranslateMessage(C.byref(msg));user.DispatchMessageW(C.byref(msg))
        except Exception:logging.exception('Windows shutdown listener unavailable; SQLite transactions remain atomic')
    threading.Thread(target=listen,daemon=True,name='windows-session-end').start()

def mac_choose(kind):
    require(sys.platform=='darwin','Выбор через Finder доступен только на macOS')
    cmd='POSIX path of (choose file with prompt "Выберите резервную копию ZIP")' if kind=='file' else 'POSIX path of (choose folder with prompt "Выберите папку")'
    r=subprocess.run(['/usr/bin/osascript','-e',cmd],capture_output=True,text=True,timeout=300)
    if r.returncode:
        if '(-128)' in r.stderr:return ''
        raise ValueError('Не удалось открыть диалог Finder')
    return r.stdout.rstrip('\r\n')

def main():
    global PORT
    logging.basicConfig(level=logging.INFO,filename=ROOT/'server.log',encoding='utf-8',format='%(asctime)s %(levelname)s %(message)s')
    try:
        recover_full_restore()
        manifest=verify_ui()
        if '--validate-update' in sys.argv:
            require(json.loads((ROOT/'version.json').read_text())['build']==BUILD,'Номер версии сервера не совпадает')
            with closing(sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True)) as c:
                require(c.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not c.execute('PRAGMA foreign_key_check').fetchall(),'База повреждена');require(model(raw_events(c))[2]==snapshot(c,'stock'),'Склад не совпадает с журналом');boot(c)
            a.checked_docs_root()
            probe=GracefulServer(('127.0.0.1',0),Handler);PORT=probe.server_port
            worker=threading.Thread(target=probe.serve_forever,daemon=True);worker.start()
            try:startup_probe(probe,manifest)
            finally:probe.shutdown();probe.server_close();worker.join()
            print('UPDATE VALIDATED',flush=True);return
        require(not (ROOT/'.updates'/'pending').exists(),'Подготовлено обновление. Запустите ContractsIP.exe')
        a.checked_docs_root()
        with connect() as c:
            require(c.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not c.execute('PRAGMA foreign_key_check').fetchall(),'База повреждена');require(model(raw_events(c))[2]==snapshot(c,'stock'),'Снимок склада не совпадает с журналом')
        # Bind first. Never open the browser if another process owns this port.
        try:server=GracefulServer(('127.0.0.1',PORT),Handler);PORT=server.server_port
        except OSError as e:raise RuntimeError(f'PORT {PORT} is occupied or unavailable. Close the previous copy of this build. No browser opened. {e}') from e
        stop=threading.Event();done=threading.Event();server.lifecycle=BrowserLifecycle();server.lifecycle.set_background(launch_settings()['background']) if launch_settings()['background'] else None;install_shutdown_handlers(stop,done)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            count=startup_probe(server,manifest)
            url=f'http://127.0.0.1:{PORT}/'
            print(f'ContractsIP SQLite | {BUILD} | 28 original UI files verified | {count} contracts',flush=True)
            print('OPEN: '+url,flush=True);print('BROWSER CHECK: '+url+'__check',flush=True)
            logging.info('Startup verified %s; records=%s',BUILD,count)
            cloud_stop=threading.Event();server.cloud_wake=threading.Event();cloud_thread=threading.Thread(target=cloud_worker,args=(cloud_stop,server.cloud_wake),name='cloud-verify',daemon=True);cloud_thread.start()
            auto_stop=threading.Event();server.auto_wake=threading.Event();auto_thread=threading.Thread(target=auto_backup_worker,args=(auto_stop,server.cloud_wake,server.auto_wake),name='automatic-backup',daemon=True);auto_thread.start()
            if '--no-browser' not in sys.argv:webbrowser.open(url)
            while thread.is_alive() and not stop.wait(.25):
                if server.lifecycle.expire():
                    logging.info('Automatic shutdown: no browser tabs remain');break
        except KeyboardInterrupt:pass
        finally:
            if 'auto_stop' in locals():auto_stop.set();server.auto_wake.set();auto_thread.join()
            CLOUD_STOP.set()
            if 'cloud_stop' in locals():cloud_stop.set();server.cloud_wake.set();cloud_thread.join()
            server.shutdown();server.server_close()
            # Drain all request threads before the final snapshot; no network calls on shutdown.
            if 'auto_stop' in locals():
                try:auto_backup_tick(force=False)
                except Exception:logging.exception('Shutdown backup failed')
            done.set();logging.info("Graceful shutdown complete")
            if getattr(server,'update_restart',False):
                subprocess.Popen([str(ROOT/'ContractsIP.exe')],cwd=ROOT,creationflags=0x08000000)
    except Exception:
        logging.exception('Startup failed');raise
if __name__=='__main__':main()
