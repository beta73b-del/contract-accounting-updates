"""Install from a trusted ContractsIP full backup. Never overwrite an existing installation."""
import argparse, base64, hashlib, json, os, pathlib, shutil, sqlite3, struct, subprocess, sys, tempfile, fcntl
from pathlib import Path
HERE=Path(__file__).resolve().parent
DEFAULT=Path.home()/'Library'/'Application Support'/'ContractsIP-Mac'
# Simple neutral icon; no personal graphics in the public distribution.
PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAAnklEQVR4nGNgGGDAiC6gZun/n5YW3jq+EcVOJnpajs0OJlwS9HIEE70tR3cEEyGFtAYD7gAWYhSd2rOabAvMXELxyg94CIw6YMAdQFQiRAaEEhUDA2mJduiFACVZEhsY8BAYcAeMJsLRRDjgDqBqIiQneoZeCAy7REhUCBBT+JALBjwEmBgYMLtL9AAwO5nQBehpOYoD6OWIgQhtvAAAdVQvrgygKVoAAAAASUVORK5CYII=')

def setup_in_stage(archive,stage):
    root=stage/'Приложение';sys.path.insert(0,str(root))
    import server as s
    extracted=stage/'incoming';extracted.mkdir()
    m=s.verify_full_archive(archive,extracted)
    # Format 2 is the common Windows backup format. Do not import from a newer, untested build.
    build=str(m.get('build','')); version=build.rsplit('-',1)[-1]
    s.require(version.isdigit() and 27<=int(version)<=34,'Поддерживаются полные ZIP сборок 027–034')
    expected={'personal/app/'+n for n in s.PERSONAL_ASSETS}|{'personal/local-act.html','personal/launch-settings.json'}
    s.require(expected=={n for n in m['files'] if n.startswith('personal/')},'Архив не содержит всех персональных шаблонов')
    db=extracted/'contracts.sqlite3'
    with sqlite3.connect(db) as c:s.validate_backup_db(c)
    db.rename(root/'contracts.sqlite3');(extracted/'documents').rename(stage/'Документы')
    for n in s.PERSONAL_ASSETS:shutil.move(str(extracted/'personal/app'/n),str(root/'app'/n))
    # Filename can be different on Mac; local-act alias in manifest is portable.
    shutil.move(str(extracted/'personal/local-act.html'),str(root/'app'/'local-act.html'))
    (root/'launch-settings.json').write_text(json.dumps(s.LAUNCH_DEFAULTS),encoding='utf-8')
    with s.connect() as c:
        cfg=s.snapshot(c,'settings',{}); cfg={k:v for k,v in cfg.items() if not k.startswith(('cloud','autoBackup','backup'))}
        cfg.update(cloudFolder='',cloudRemote='',cloudStatus='Локальная база; облако не настроено',cloudVerified=False)
        s.put(c,'settings',cfg);s.validate_backup_db(c)
    for n in ('favicon-16.png','favicon-32.png'):(root/'app'/n).write_bytes(PNG)
    ico=struct.pack('<HHHBBBBHHII',0,1,1,32,32,0,0,1,32,len(PNG),22)+PNG
    for n in ('favicon.ico','contracts-ip.ico'):(root/'app'/n).write_bytes(ico)
    (root/'app'/'demo.json').write_text(json.dumps({'owner':'Демо','records':[],'notes':{'notes':[],'revision':0},'cloudFolder':'','cloudStatus':'Демо','backupAt':'','dbPath':''}),encoding='utf-8')
    hashes={p.name:hashlib.sha256(s.ui_bytes(p)).hexdigest() for p in (root/'app').iterdir() if p.is_file() and p.name!='local-act.html'}
    hashes['__local_act_copy__.html']=s.stream_hash(root/'app'/'local-act.html')
    s.require(len(hashes)==28,'Неполный интерфейс');(root/'original-ui-sha256.json').write_text(json.dumps(hashes,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    s.verify_ui();s.checked_docs_root();shutil.rmtree(extracted)
    # Validate original archive document hashes after relocation; SQLite data changed only in local settings.
    for name,info in m['files'].items():
        if name.startswith('documents/'):s.require(s.stream_hash(stage/'Документы'/name.removeprefix('documents/'))==info['sha256'],'Документ изменён при переносе')
    print('Архив проверен, интерфейс 28/28, документы проверены',flush=True)

def install(archive,target):
    archive=Path(archive).expanduser().resolve(strict=True);target=Path(target).expanduser().absolute()
    if target.exists() or target.is_symlink():raise ValueError('Установка уже существует. Не перезаписываем рабочие данные.')
    if not archive.is_file() or archive.suffix.lower()!='.zip':raise ValueError('Выберите полный ZIP')
    target.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.contracts-mac-',dir=target.parent))
    try:
        shutil.copytree(HERE/'program',stage/'Приложение',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        # Fresh process ensures the server resolves all roots to the staging directory.
        subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'--stage',str(archive),str(stage)],check=True)
        subprocess.run([sys.executable,'-B','server.py','--validate-update'],cwd=stage/'Приложение',check=True,timeout=90)
        if target.exists() or target.is_symlink():raise ValueError('Целевая папка уже существует')
        stage.rename(target)
    finally:
        if stage.exists():shutil.rmtree(stage)

def main():
    p=argparse.ArgumentParser();p.add_argument('--archive',type=Path);p.add_argument('--target',type=Path,default=DEFAULT);p.add_argument('--no-browser',action='store_true');p.add_argument('--install-only',action='store_true');p.add_argument('--stage',nargs=2);args=p.parse_args()
    if args.stage:setup_in_stage(*(Path(v) for v in args.stage));return
    target=args.target.expanduser().absolute();target.parent.mkdir(parents=True,exist_ok=True)
    with (target.parent/(target.name+'.lock')).open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('Приложение уже запущено. Закройте предыдущий экземпляр.')
        if not target.exists():
            archive=args.archive
            if not archive:
                if sys.platform!='darwin':raise SystemExit('Укажите --archive')
                r=subprocess.run(['/usr/bin/osascript','-e','POSIX path of (choose file with prompt "Выберите доверенный полный ZIP с Windows")'],capture_output=True,text=True,timeout=300)
                if r.returncode:raise SystemExit('Выбор архива отменён или диалог недоступен')
                archive=Path(r.stdout.rstrip('\r\n'))
            install(archive,target)
        elif args.archive:raise SystemExit('Установка уже существует; для восстановления используйте настройки программы.')
        if not args.install_only:
            env=dict(os.environ,CONTRACTSIP_PORT='0');cmd=[sys.executable,'-B','server.py']+(['--no-browser'] if args.no_browser else [])
            subprocess.run(cmd,cwd=target/'Приложение',env=env,check=True)
if __name__=='__main__':main()
