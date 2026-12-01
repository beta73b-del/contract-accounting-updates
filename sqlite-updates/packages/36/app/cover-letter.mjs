// Per-contract cover letter editor. Source: user-supplied letter HTML (13.11.2026).
// Drafts belong to linked Windows document folders; no browser-local data.
const $=id=>document.getElementById(id);
const params=new URLSearchParams(location.search);
const id=params.get('contract');
const fields=['supplier_name','supplier_ids','legal_address','contacts','bank_details',
 'recipient','subject','document_type','contract_number','contract_date','intro','attachments','signer'];
let draft=null,version=0,nonce='',record=null,dirty=false,saving=null,timer=null,ready=false,signatureAvailable=false;
const clone=value=>JSON.parse(JSON.stringify(value));
function notification(message,warning=false){
 const el=$('toast');el.textContent=message;el.style.background=warning?'#a73737':'#163d54';el.hidden=false;
 clearTimeout(notification.timer);notification.timer=setTimeout(()=>el.hidden=true,4900);
}
function fail(error){$('errorBanner').textContent=error.message||String(error);$('errorBanner').hidden=false;notification($('errorBanner').textContent,true)}
async function api(path,body){
 const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Contracts-Key':nonce},body:JSON.stringify(body),cache:'no-store'});
 const data=await response.json().catch(()=>({error:'Некорректный ответ сервера'}));
 if(!response.ok||data.error)throw Error(data.error||('HTTP '+response.status));
 return data;
}
function mark(){
 dirty=true;$('saveStatus').textContent='Есть изменения — сохраняем…';
 clearTimeout(timer);timer=setTimeout(()=>void save().catch(fail),680);
}
async function save(){
 if(!ready)return;
 if(saving){await saving;if(dirty)return save();return;}
 if(!dirty && version>0)return;
 const data=clone(draft),base=version;
 dirty=false;
 $('saveStatus').textContent='Сохранение в папку контракта…';
 saving=api('/api/letter',{id,action:'save',version:base,document:data});
 try{
  const result=await saving;version=result.version;
  $('saveStatus').textContent=dirty?'Есть следующие изменения…':'Черновик сохранён · версия '+version;
 }catch(error){
  dirty=true;$('saveStatus').textContent='Ошибка сохранения — проверьте данные';throw error;
 }finally{saving=null}
 if(dirty)return save();
}
function updatePreview(){
 if(!draft)return;
 for(const key of fields){
  const node=document.querySelector('[data-print="'+key+'"]');
  if(node)node.textContent=draft.fields[key]||'';
 }
 const body=$('goodsPreview');body.replaceChildren();
 let count=0;
 for(const item of draft.goods){
  if(![item.name,item.unit,item.qty].some(x=>String(x||'').trim()))continue;
  count++;const tr=document.createElement('tr');
  for(const value of [String(count),item.name,item.unit,item.qty]){
   const td=document.createElement('td');td.textContent=value;tr.append(td);
  }
  body.append(tr);
 }
 if(!count){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=4;td.textContent='Товарные позиции отсутствуют';tr.append(td);body.append(tr)}
 const guar=$('guaranteesPreview');guar.replaceChildren();
 for(const text of draft.guarantees.filter(x=>x.trim())){
  const li=document.createElement('li');li.textContent=text;guar.append(li);
 }
 $('guaranteesSection').hidden=guar.childElementCount===0;
 $('attachmentsSection').hidden=!draft.fields.attachments.trim();
 $('printStamp').hidden=!draft.settings.showStamp;
 $('printSignature').hidden=!(draft.settings.showSignature && signatureAvailable && $('printSignature').src);
 document.documentElement.style.setProperty('--docFont',draft.settings.fontSize+'px');
 const outstanding=[!draft.fields.contract_number.trim()?'номер контракта':'',!draft.fields.contract_date.trim()?'дату':'',!draft.fields.recipient.trim()?'заказчика':''].filter(Boolean);
 $('previewInfo').textContent=outstanding.length?'Заполните: '+outstanding.join(', '):'Товаров: '+count;
}
function control(value,label,onchange){
 const el=document.createElement('input');el.value=value;el.type='text';el.setAttribute('aria-label',label);
 el.addEventListener('input',()=>onchange(el.value));return el;
}
function goodsEditor(){
 const container=$('goodsEditor');container.replaceChildren();
 draft.goods.forEach((item,index)=>{
  const wrap=document.createElement('div');wrap.className='row-good';
  const label=document.createElement('label');label.textContent='Наименование товара';
  const name=document.createElement('textarea');name.rows=2;name.value=item.name;name.maxLength=500;
  name.addEventListener('input',()=>{draft.goods[index].name=name.value;updatePreview();mark()});label.append(name);wrap.append(label);
  const grid=document.createElement('div');grid.className='form-grid';
  const units=document.createElement('label');units.textContent='Ед. измерения';const unit=control(item.unit,'Единица измерения',val=>{draft.goods[index].unit=val;updatePreview();mark()});units.append(unit);
  const numbers=document.createElement('label');numbers.textContent='Количество';const qty=control(item.qty,'Количество',val=>{draft.goods[index].qty=val;updatePreview();mark()});qty.inputMode='numeric';numbers.append(qty);
  grid.append(units,numbers);wrap.append(grid);
  const buttons=document.createElement('div');buttons.className='actions';
  const del=document.createElement('button');del.type='button';del.textContent='Удалить позицию';del.addEventListener('click',()=>{draft.goods.splice(index,1);goodsEditor();updatePreview();mark()});
  buttons.append(del);wrap.append(buttons);container.append(wrap);
 });
}
function guaranteesEditor(){
 const box=$('guaranteesEditor');box.replaceChildren();
 draft.guarantees.forEach((value,i)=>{
  const row=document.createElement('div');row.className='guarantee-item';
  const field=document.createElement('textarea');field.value=value;field.rows=3;field.maxLength=2000;
  field.setAttribute('aria-label','Гарантия '+(i+1));
  field.addEventListener('input',()=>{draft.guarantees[i]=field.value;updatePreview();mark()});
  const del=document.createElement('button');del.type='button';del.textContent='×';del.title='Удалить гарантию';
  del.addEventListener('click',()=>{draft.guarantees.splice(i,1);guaranteesEditor();updatePreview();mark()});
  row.append(field,del);box.append(row);
 });
}
function loadInputs(){
 for(const key of fields)$(key).value=draft.fields[key]||'';
 $('fontSize').value=String(draft.settings.fontSize);
 $('showStamp').checked=!!draft.settings.showStamp;
 $('showSignature').checked=!!draft.settings.showSignature;
 $('signatureStatus').textContent=signatureAvailable?'Подпись ИП подключена и будет добавлена в PDF':'Файл подписи отсутствует. Печатать без подписи можно.';
 goodsEditor();guaranteesEditor();updatePreview();
}
async function bootstrap(){
 if(!id||id.length>128){throw Error('Откройте сопроводительное письмо из карточки сохранённого контракта')}
 const boot=await fetch('/api/bootstrap',{cache:'no-store'}).then(r=>{if(!r.ok)throw Error('Сервер контрактов недоступен');return r.json()});
 nonce=boot.nonce;
 record=(boot.records||[]).find(r=>r.id===id);
 if(!record)throw Error('Контракт не найден или удалён');
 const saved=await api('/api/letter',{action:'load',id});
 draft=clone(saved.document);version=saved.version;signatureAvailable=!!saved.signatureAvailable;
 if(signatureAvailable){
  try{$('printSignature').src=(await api('/api/letter',{id,action:'signaturePreview'})).data}
  catch(e){signatureAvailable=false;notification('Подпись не удалось показать: '+e.message,true)}
 }
 $('contractShort').textContent=(record.customer||'Без заказчика').replace(/\s+/g,' ').slice(0,85);
 $('boundTitle').textContent='Контракт '+(record.contractNumber||'без номера');
 $('boundStatus').textContent='Заказчик: '+record.customer+'\n'+
  'Статус: '+record.status+' · Дата: '+(record.contractDate||'не указана');
 $('saveStatus').textContent=saved.exists?'Черновик загружен · версия '+version:'Новый черновик из карточки контракта';
 loadInputs();ready=true;$('workspace').hidden=false;
}
for(const key of fields){
 $(key).addEventListener('input',()=>{if(!draft)return;draft.fields[key]=$(key).value;updatePreview();mark()});
}
$('fontSize').addEventListener('change',()=>{draft.settings.fontSize=Number($('fontSize').value);updatePreview();mark()});
$('showStamp').addEventListener('change',()=>{draft.settings.showStamp=$('showStamp').checked;updatePreview();mark()});
$('showSignature').addEventListener('change',()=>{
 if($('showSignature').checked&&!signatureAvailable){
  notification('Сначала загрузите свою подпись PNG. Без файла PDF не сформируется.',true);
 }
 draft.settings.showSignature=$('showSignature').checked;updatePreview();mark();
});
$('signatureFile').addEventListener('change',async event=>{
 const file=event.target.files?.[0];if(!file)return;
 try{
  if(file.type!=='image/png'||file.size>96000||file.size<70)throw Error('Выберите PNG не больше 96 КБ');
  const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(file)});
  const result=await api('/api/letter',{id,action:'signature',data});
  signatureAvailable=!!result.signatureAvailable;$('signatureStatus').textContent='Подпись сохранена в папке контракта';
  $('printSignature').src=data;
  draft.settings.showSignature=true;$('showSignature').checked=true;updatePreview();mark();
  notification('Подпись сохранена; включено добавление в PDF');
 }catch(e){fail(e)}finally{event.target.value=''}
});
$('addGood').addEventListener('click',()=>{draft.goods.push({name:'',unit:'шт.',qty:''});goodsEditor();updatePreview();mark();});
$('addGuarantee').addEventListener('click',()=>{draft.guarantees.push('');guaranteesEditor();updatePreview();mark();});
$('save').addEventListener('click',async()=>{try{clearTimeout(timer);if(!dirty && version>0)notification('Черновик уже сохранён');else{await save();notification('Черновик сохранён в папке контракта')}}catch(e){fail(e)}});
$('refresh').addEventListener('click',async()=>{
 if(!confirm('Обновить данные заказчика, номер, дату и товары из карточки? Введённые вручную значения этих полей заменятся. Гарантии и текст письма сохранятся.'))return;
 try{
  clearTimeout(timer);if(dirty)await save();
  const r=await api('/api/letter',{id,action:'refresh'});
  draft=clone(r.document);version=r.version;loadInputs();mark();await save();
  notification('Реквизиты и товары обновлены из карточки');
 }catch(e){fail(e)}
});
$('pdf').addEventListener('click',async()=>{
 const b=$('pdf');b.disabled=true;b.textContent='Формируем PDF…';
 try{
  clearTimeout(timer);await save();
  const result=await api('/api/letter',{id,action:'pdf'});
  $('saveStatus').textContent='PDF сохранён в папке контракта';
  notification('PDF сформирован: '+result.path);
 }catch(e){fail(e)}
 finally{b.disabled=false;b.textContent='PDF в папку контракта'}
});
$('print').addEventListener('click',async()=>{
 try{clearTimeout(timer);await save();window.print()}catch(e){fail(e)}
});
$('openFolder').addEventListener('click',async()=>{try{await api('/api/letter',{id,action:'openFolder'});notification('Папка открыта')}catch(e){fail(e)}});
$('back').addEventListener('click',()=>{location.href='/'});
window.addEventListener('beforeunload',e=>{if(dirty||saving){e.preventDefault();e.returnValue='';}});
bootstrap().catch(fail);
