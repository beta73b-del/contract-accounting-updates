# PDF generator for delivery letters, using reportlab and the source template's A4 structure.
import json,sys,os
from html import escape
from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT,TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,Image,KeepTogether,HRFlowable
from reportlab.lib.utils import ImageReader

data=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
dest=Path(sys.argv[2]);logo=Path(sys.argv[3]);stamp=Path(sys.argv[4]);signature=Path(sys.argv[5])
f=data['fields'];settings=data['settings']
font='CoverArial';bold='CoverArial-Bold'
font_pairs=[(Path(os.environ.get('WINDIR',r'C:\Windows'))/'Fonts'/'arial.ttf',Path(os.environ.get('WINDIR',r'C:\Windows'))/'Fonts'/'arialbd.ttf'),(Path('/System/Library/Fonts/Supplemental/Arial.ttf'),Path('/System/Library/Fonts/Supplemental/Arial Bold.ttf')),(Path('/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf'),Path('/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf')),(Path('/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'),Path('/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'))]
regular,bold_path=next(((a,b) for a,b in font_pairs if a.is_file() and b.is_file()),(None,None))
if regular is None:raise RuntimeError('Arial or compatible font not found')
pdfmetrics.registerFont(TTFont(font,str(regular)))
pdfmetrics.registerFont(TTFont(bold,str(bold_path)))
W,H=A4;M=14*mm;CW=W-2*M
navy=colors.HexColor('#142b45');muted=colors.HexColor('#586c86')
fs=float(settings.get('fontSize',13))*0.73
def style(name,size=9.5,boldfont=False,leading=None,color=colors.black,align=TA_LEFT):
 return ParagraphStyle(name,fontName=bold if boldfont else font,fontSize=size,leading=leading or size*1.34,textColor=color,alignment=align,spaceAfter=0,allowWidows=0,allowOrphans=0)
base=style('base',fs,leading=fs*1.4)
label=style('label',7.6,boldfont=True,color=muted)
header=style('head',11,boldfont=True,color=navy,leading=13)
small=style('small',8.3,leading=11)
section=style('section',10.5,boldfont=True,color=navy)
title=style('title',17,boldfont=True,color=navy,leading=19)
def txt(value,which=base):
 return Paragraph(escape(str(value or '')).replace('\n','<br/>'),which)
doc=SimpleDocTemplate(str(dest),pagesize=A4,rightMargin=M,leftMargin=M,topMargin=M,bottomMargin=M,
 title='Сопроводительное письмо '+f.get('contract_number',''),author=f.get('supplier_name',''),
 allowSplitting=1,pageCompression=1)
story=[]
source=[]
if logo.exists():
 image=Image(str(logo),width=36*mm,height=36*mm,kind='proportional');image.hAlign='CENTER'
 left=image
else:left=txt('ИП',title)
supplier_fields=['supplier_name','supplier_ids','legal_address','contacts','bank_details']
right=[txt('Индивидуальный предприниматель',small),Spacer(1,3)]
right += [txt(f.get('supplier_name'),header),Spacer(1,6)]
for key in supplier_fields[1:]:
 right.extend([txt(f.get(key),small),Spacer(1,3)])
head=Table([[left,right]],colWidths=[43*mm,CW-43*mm],hAlign='LEFT')
head.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(0,0),7),('RIGHTPADDING',(1,0),(1,0),0),('BOTTOMPADDING',(0,0),(-1,-1),8),('LINEBELOW',(0,0),(-1,-1),1.4,navy)]))
story+=[head,Spacer(1,14),txt('СОПРОВОДИТЕЛЬНОЕ\nПИСЬМО',title),Spacer(1,15)]
story +=[txt('ЗАКАЗЧИК',label),Spacer(1,3),txt(f.get('recipient')),Spacer(1,10)]
if f.get('subject','').strip():story +=[txt(f.get('subject'),base),Spacer(1,10)]
contracts=[('ТИП ДОКУМЕНТА',f.get('document_type','')),('НОМЕР',f.get('contract_number','')),('ДАТА ДОКУМЕНТА',f.get('contract_date',''))]
cell=[ [txt(a,label),Spacer(1,4),txt(b)] for a,b in contracts]
t=Table([cell],colWidths=[31*mm,103*mm,CW-134*mm])
t.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(0,0),0),('LEFTPADDING',(1,0),(-1,0),5),('RIGHTPADDING',(0,0),(-1,0),0),('TOPPADDING',(0,0),(-1,0),0),('BOTTOMPADDING',(0,0),(-1,0),0)]))
story +=[t,Spacer(1,13),txt(f.get('intro')),Spacer(1,12)]
def sect(name):
 story.extend([HRFlowable(width='100%',thickness=1,color=navy),Spacer(1,6),txt(name,section),Spacer(1,9)])
sect('Поставляемые товары')
rows=[[txt('№',label),txt('НАИМЕНОВАНИЕ И МОДЕЛЬ',label),txt('ЕД. ИЗМ.',label),txt('КОЛ-ВО',label)]]
for i,item in enumerate(data.get('goods',[]),1):
 if not any(str(item.get(k,'')).strip() for k in ('name','qty','unit')):continue
 rows.append([txt(str(i),base),txt(item['name']),txt(item['unit']),txt(item['qty'])])
goods=Table(rows,colWidths=[9*mm,CW-49*mm,22*mm,18*mm],repeatRows=1,hAlign='LEFT')
goods.setStyle(TableStyle([
 ('VALIGN',(0,0),(-1,-1),'TOP'),('LINEBELOW',(0,0),(-1,0),.8,colors.HexColor('#dde5ef')),
 ('LINEBELOW',(0,1),(-1,-1),.45,colors.HexColor('#e8eff5')),
 ('LEFTPADDING',(0,0),(-1,-1),3),('RIGHTPADDING',(0,0),(-1,-1),3),
 ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
story+=[goods,Spacer(1,11)]
guar=[str(g).strip() for g in data.get('guarantees',[]) if str(g).strip()]
if guar:
 sect('Дополнительно удостоверяем и гарантируем')
 for g in guar:story +=[txt('•  '+g),Spacer(1,6)]
if str(f.get('attachments','')).strip():
 sect('Прилагаемые документы')
 story += [txt(f['attachments'],small),Spacer(1,9)]
story +=[Spacer(1,13)]
marks=[]
if settings.get('showSignature') and signature.exists():
 marks.append(Image(str(signature),width=42*mm,height=27*mm,kind='proportional'))
if settings.get('showStamp') and stamp.exists():
 marks.append(Image(str(stamp),width=40*mm,height=40*mm,kind='proportional'))
signer=[txt('ПОСТАВЩИК',label),Spacer(1,5),txt(f['signer'],small)]
if marks:
 mark_row=Table([marks],colWidths=[42*mm if i==0 and settings.get('showSignature') else 40*mm for i,_ in enumerate(marks)])
 mark_row.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),1),('RIGHTPADDING',(0,0),(-1,-1),1)]))
 sign=Table([[signer,mark_row]],colWidths=[CW-85*mm,85*mm],hAlign='LEFT')
else:sign=Table([[signer]],colWidths=[CW],hAlign='LEFT')
sign.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)]))
story.append(KeepTogether(sign))
def paginate(canvas,document):
 canvas.setFont(font,7)
 canvas.setFillColor(muted)
 canvas.drawRightString(W-M,10*mm,str(document.page))
doc.build(story,onFirstPage=paginate,onLaterPages=paginate)
print(dest.stat().st_size)
