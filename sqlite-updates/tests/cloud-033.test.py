import sys,json,threading,tempfile,shutil,unittest
from pathlib import Path
from unittest.mock import patch
import os
sys.path.insert(0,os.environ.get('CONTRACTSIP_APP_DIR',str(Path.cwd())))
import server as s
R='cip_google_'+'a'*32+':'
F='ContractsIP-20261129-223159-000000-aaaaaaaa.zip'
STOP=threading.Event()
def error(cmd,txt):return s.RcloneCommandError(cmd,1,txt.encode())
def row(name=F,size=3,md5=None):return dict(Name=name,Path=name,Size=size,IsDir=False,**({'Hashes':{'MD5':md5}} if md5 else {}))
class Tests(unittest.TestCase):
 def test_categories(self):
  for source,target in [('invalid_grant','авторизация'),('googleapi: Error 403: storageQuotaExceeded','квота'),('403 insufficientPermissions','прав'),('rateLimitExceeded, 403','частоты'),('dial tcp timeout','сетевого'),('unknown flag: --hash','параметр'),('x509: certificate','TLS'),('directory not found','не найдены'),('config file','конфигурации'),('secret: fakepassword','неопознанная')]:
   actual=str(error('lsjson',source+' fakepassword'))
   self.assertIn(target,actual);self.assertNotIn('fakepassword',actual)
 def test_process_capture(self):
  p=__import__('unittest').mock.MagicMock();p.__enter__.return_value=p;p.returncode=1;p.communicate.return_value=(b'',b'invalid_grant private_secret')
  with patch.object(s.subprocess,'Popen',return_value=p):
   with self.assertRaisesRegex(s.RcloneCommandError,'авторизация') as e:s.run_process('rclone',['lsjson',R],STOP)
   self.assertNotIn('private_secret',str(e.exception))
 def test_root_fallback(self):
  calls=[]
  def run(remote,args,stop):
   calls.append(args)
   if args[0]=='lsf':return 'ContractsIP-SQLite-backups/\n"line\nother/"\n'
   if args[1]==R:raise error('lsjson','unknown flag')
   return json.dumps([row()])
  with patch.object(s,'managed_ready',return_value=True),patch.object(s,'run_for',side_effect=run):self.assertEqual(s.cloud_list(R,STOP,with_hash=False),[row()])
  self.assertEqual(len(calls),3);self.assertNotIn('--hash',calls[-1]);self.assertIn('--csv',calls[1])
 def test_empty(self):
  with patch.object(s,'managed_ready',return_value=True),patch.object(s,'run_for',return_value='[]') as run:self.assertEqual(s.cloud_list(R,STOP),[]);self.assertEqual(run.call_count,1)
 def test_duplicate_folder(self):
  def run(remote,args,stop):
   if args[0]=='lsjson':raise error('lsjson','unknown flag')
   return 'ContractsIP-SQLite-backups/\nContractsIP-SQLite-backups/\n'
  with patch.object(s,'managed_ready',return_value=True),patch.object(s,'run_for',side_effect=run):
   with self.assertRaisesRegex(ValueError,'несколько папок'):s.cloud_list(R,STOP)
 def test_duplicate_file(self):
  with patch.object(s,'managed_ready',return_value=True),patch.object(s,'run_for',side_effect=[json.dumps([dict(IsDir=True,Name='ContractsIP-SQLite-backups')]),json.dumps([row(),row()])]):
   with self.assertRaisesRegex(ValueError,'одинаковые имена'):s.cloud_list(R,STOP)
 def test_hash_list_fallback(self):
  with patch.object(s,'managed_ready',return_value=True),patch.object(s,'run_for',side_effect=[json.dumps([dict(IsDir=True,Name='ContractsIP-SQLite-backups')]),error('lsjson','unknown flag'),json.dumps([row()])]):self.assertEqual(s.cloud_list(R,STOP),[row()])
 def test_both_fail(self):
  with patch.object(s,'managed_ready',return_value=True),patch.object(s,'run_for',side_effect=error('lsjson','403 insufficientPermissions')):
   with self.assertRaisesRegex(ValueError,'Чтение корневой папки облака.*недостаточно прав'):s.cloud_list(R,STOP)
 def verify(self,bad_download=False,fail_upload=False,fail_stat=False,preflight_error=False):
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder)/F;path.write_bytes(b'abc');size,md5=s.cloud_hash(path);calls=[]
   def run(args,stop):
    calls.append(args)
    if args[0]=='listremotes':return R+' drive\n'
    if args[0]=='copyto' and args[1]==str(path):
     if fail_upload:raise error('copyto','storageQuotaExceeded')
     return ''
    if args[0]=='lsjson':
     if '--hash' in args or fail_stat:raise error('lsjson','unknown flag')
     return json.dumps(row(size=size))
    if args[0]=='copyto':Path(args[2]).write_bytes(b'xyz' if bad_download else path.read_bytes());return ''
    raise AssertionError(args)
   job=dict(remote=R,path=str(path),size=size,md5=md5)
   with patch.object(s,'managed_ready',return_value=True),patch.object(s,'cloud_list',side_effect=ValueError('403') if preflight_error else None,return_value=[]) as pre:
    if preflight_error:
     with self.assertRaisesRegex(ValueError,'403'):s.verify_cloud_file(job,STOP,run)
     self.assertEqual(len(calls),1);return
    if fail_upload:
     with self.assertRaisesRegex(ValueError,'Загрузка архива.*квота'):s.verify_cloud_file(job,STOP,run)
    elif fail_stat:
     with self.assertRaisesRegex(ValueError,'Проверка загруженного архива'):s.verify_cloud_file(job,STOP,run)
    elif bad_download:
     with self.assertRaisesRegex(ValueError,'Содержимое.*не совпадает'):s.verify_cloud_file(job,STOP,run)
    else:
     self.assertEqual(s.verify_cloud_file(job,STOP,run),R+'ContractsIP-SQLite-backups/'+F);self.assertEqual(len(calls),5)
    pre.assert_called_once_with(R,STOP,with_hash=False)
 def test_stat_fallback(self):self.verify()
 def test_corrupt_fallback(self):self.verify(bad_download=True)
 def test_upload_error(self):self.verify(fail_upload=True)
 def test_stat_error(self):self.verify(fail_stat=True)
 def test_preflight_blocks_upload(self):self.verify(preflight_error=True)
if __name__=='__main__':unittest.main(verbosity=2)
