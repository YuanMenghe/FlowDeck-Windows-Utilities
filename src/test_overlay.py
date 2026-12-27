"""Pixel-boundary regression checks for the inline translation renderer."""
from PIL import Image, ImageChops, ImageDraw
from overlay import overlay, face, measure, source_line, compare, checked_line
from unittest.mock import patch
import sys
from overlay import label_words,label_room

def tokens(*values):
    return [(i*50,0,i*50+40,20,value) for i,value in enumerate(values)]

for parts in [('Rate','=','98.5%'),('Rate','≥','98.5%'),('剂量','12.5','mg/kg')]:
    cells=tokens(*parts)
    assert label_words(cells)==cells[:1]
assert not label_words(tokens('12.5','mg/kg'))
sentence=tokens('Wait','8','hours','before','use')
assert label_words(sentence)==sentence

def check_room():
    box=(6,8,54,36)
    im=Image.new("RGB",(200,50),"white")
    pen=ImageDraw.Draw(im)
    pen.text((7,8),"打开",fill="black",font=face(20))
    pen.rectangle((102,7,103,39),fill="#eef1f5")
    pen.text((111,8),"98.5%",fill="black",font=face(22))
    limit=label_room(im,box,[])
    assert limit==98,limit
    assert label_room(im,box,[(80,8,104,30)])==76
    assert label_room(im,box,[(52,10,90,30)])==54
    assert label_room(im,box,[(61,38,100,44)])==98
    for point in [(54,10),(57,30),(27,7),(48,36)]:
        color=im.getpixel(point)
        im.putpixel(point,(248,250,249))
        assert label_room(im,box,[])==54
        im.putpixel(point,color)
    phrase="Open file location"
    tight=im.copy()
    old,_=overlay(tight,box,phrase)
    wide=im.copy()
    new,_=overlay(wide,box,phrase,right_limit=limit)
    assert new>old,(old,new)
    for render in (overlay,compare):
        result=im.copy()
        render(result,box,phrase,right_limit=limit)
        diff=ImageChops.difference(im,result)
        assert not diff.crop((limit,0,200,50)).getbbox()
        assert diff.crop((54,8,limit,36)).getbbox()
        assert not diff.crop((0,36,200,50)).getbbox()
        assert not diff.crop((0,0,200,8)).getbbox()
    short=im.copy()
    overlay(short,box,"OK",right_limit=limit)
    assert not ImageChops.difference(short,im).crop((54,0,200,50)).getbbox()
    print("room",old,new,limit)

check_room()

def check_long_label_prefix():
    from overlay import fitting_prefix, render_label

    class FontProbe:
        def __init__(self):
            self.largest=0
        def getbbox(self,text):
            self.largest=max(self.largest,len(text))
            return face(12).getbbox(text)

    probe=FontProbe()
    text=("保存原图并打开文件夹。 12.5 mg/kg。 "*100).strip()
    count=fitting_prefix(probe,text,66)
    assert 0<count<probe.largest<=max(8,2*(count+1))
    image=Image.new("RGB",(240,65),"white")
    ImageDraw.Draw(image).line((175,4,175,62),fill="black")
    original=image.copy()
    painted=render_label(image,(10,10,85,26),text,[(178,10,222,23)])
    assert painted and painted[2]<175
    assert ImageChops.difference(image,original).getbbox() is not None
    assert image.crop((175,0,240,65)).tobytes()==original.crop((175,0,240,65)).tobytes()

check_long_label_prefix()

def check_vertical_room():
    from overlay import extra_lines,render_label
    box=(12,12,66,34)
    text="Save a copy of the document"
    original=Image.new("RGB",(210,90),"white")
    pen=ImageDraw.Draw(original)
    pen.text((12,10),"保存",font=face(19),fill="black")
    pen.line((0,76,209,76),fill="#afc0df")
    pen.line((117,0,117,89),fill="#afc0df")
    pen.text((124,10),"12.50%",font=face(19),fill="black")
    limit=label_room(original,box,[])
    board=Image.new("RGB",(630,180),"white")
    for i,dual in enumerate((False,True)):
        extra=extra_lines(original,box,text,limit,[],dual)
        assert 0<extra<=38,extra
        assert not extra_lines(original,box,"OK",limit,[],dual)
        assert not extra_lines(original,box,text,limit,[(80,37,120,64)],dual)
        old=original.copy()
        (compare if dual else overlay)(old,box,text,right_limit=limit)
        new=original.copy()
        neighbours=[]
        painted=render_label(new,box,text,neighbours,dual)
        if not dual:
            from capture_translate import line_at
            assert painted is not None and painted[3]>box[3]
            px,py=painted[0]+1,(painted[3]+box[3])/2
            assert line_at([box],new.size,new.size,px,py) is None
            assert line_at([painted],new.size,new.size,px,py)==0
        assert neighbours==[(12,12,limit,34+extra)]
        delta=ImageChops.difference(new,original)
        assert delta.crop((12,34,limit,34+extra)).getbbox()
        delta.paste("black",(12,12,limit,34+extra))
        assert delta.getbbox() is None
        if dual:
            assert new.crop((12,12,66,21)).tobytes()==old.crop((12,12,66,21)).tobytes()
        for pos in ((9,37),(68,35),(110,36),(14,11)):
            marked=original.copy()
            marked.putpixel(pos,(254,255,255))
            assert not extra_lines(marked,box,text,limit,[],dual)
        for n,img in enumerate((original,old,new)):board.paste(img,(210*n,90*i))
    if __name__=="__main__" and len(sys.argv)>3:
        board.resize((1260,360),Image.Resampling.NEAREST).save(sys.argv[3])

check_vertical_room()

def check_small_dual():
    from overlay import render_label
    box=(12,37,69,45)
    for bg,fg in [("white","black"),("#182432","white")]:
        for below in (True,False):
            original=Image.new("RGB",(170,86),bg)
            pen=ImageDraw.Draw(original)
            pen.text((12,35),"Save file",font=face(9),fill=fg)
            pen.line((75,0,75,85),fill=fg)
            pen.line((0,33 if below else 48,74,33 if below else 48),fill=fg)
            pen.text((85,32),"12.50%",font=face(14),fill=fg)
            im=original.copy()
            neighbours=[box,(85,32,160,52)]
            render_label(im,box,"保存文件",neighbours,True)
            diff=ImageChops.difference(im,original)
            bounds=diff.getbbox()
            assert bounds and 12<=bounds[0]<bounds[2]<=69,bounds
            assert bounds[1]>=47 if below else bounds[3]<=35,bounds
            assert len(neighbours)==3
            assert im.crop(box).tobytes()==original.crop(box).tobytes()
            for obstacle in ([(15,48,40,60),(20,24,60,33)],neighbours):
                blocked=original.copy()
                render_label(blocked,box,"保存文件",obstacle,True)
                assert blocked.tobytes()==original.tobytes()
            blocked=original.copy()
            blocked.putpixel((28,49 if below else 32),(225,226,227))
            before=blocked.tobytes()
            render_label(blocked,box,"保存文件",[box],True)
            assert blocked.tobytes()==before

check_small_dual()

def check_inline_dual():
    from overlay import render_label
    for bg,fg in (("white","black"),("#182432","white")):
        for right in (True,False):
            original=Image.new("RGB",(210,26),bg)
            pen=ImageDraw.Draw(original)
            box=(74,9,119,17)
            pen.text((74,7),"Save file",font=face(9),fill=fg)
            for y in (5,20):pen.line((0,y,209,y),fill=fg)
            bar=72 if right else 121
            pen.line((bar,0,bar,25),fill=fg)
            pen.text((166,6),"98.5%",font=face(10),fill=fg)
            image=original.copy()
            obstacles=[box,(166,6,205,19)]
            render_label(image,box,"保存文件",obstacles,True)
            bounds=ImageChops.difference(original,image).getbbox()
            assert bounds and bounds[1]>=8 and bounds[3]<=18,bounds
            assert (123<=bounds[0]<bounds[2]<=162 if right else bounds[2]<=70),bounds
            assert image.crop(box).tobytes()==original.crop(box).tobytes()
            assert len(obstacles)==3
            for blocker in ("pixel","ocr","previous"):
                blocked=original.copy()
                edge=121 if right else 72
                taken=[box]
                if blocker=="pixel":blocked.putpixel((edge,12),(222,222,222))
                if blocker=="ocr":taken.append((edge,10,edge+1,12))
                if blocker=="previous":taken=obstacles.copy()
                before=blocked.tobytes()
                render_label(blocked,box,"保存文件",taken,True)
                assert blocked.tobytes()==before,blocker

check_inline_dual()

def check_left_room():
    from overlay import render_label
    box=(108,10,162,42)
    for bg,fg in (("white","black"),("#182432","white")):
        im=Image.new("RGB",(210,60),bg)
        pen=ImageDraw.Draw(im)
        pen.text((110,10),"保存",font=face(20),fill=fg)
        pen.line((70,0,70,59),fill=fg)
        pen.line((164,0,164,59),fill=fg)
        pen.line((0,44,209,44),fill=fg)
        pen.text((4,10),"98.5%",font=face(18),fill=fg)
        for dual in (False,True):
            text="Save a copy" if dual else "Save a copy of the file"
            result=im.copy()
            neighbours=[box,(4,10,65,42)]
            render_label(result,box,text,neighbours,dual)
            diff=ImageChops.difference(im,result)
            assert diff.crop((75,10,108,42)).getbbox(),(bg,dual,neighbours)
            assert 75<=neighbours[-1][0]<108
            diff.paste("black",(75,10,162,42))
            assert not diff.getbbox()
            if dual:
                ref=im.copy()
                compare(ref,box,text)
                assert result.crop((0,0,210,25)).tobytes()==ref.crop((0,0,210,25)).tobytes()
            for short,obstacles in (("OK",[]),(text,[(40,10,106,42)])):
                target=im.copy()
                render_label(target,box,short,obstacles,dual)
                assert target.crop((0,0,108,60)).tobytes()==im.crop((0,0,108,60)).tobytes()

check_left_room()

def check_divider():
    from overlay import split_labels
    words=[(5,14,45,32,"Open"),(51,14,80,32,"file"),(95,14,137,32,"Save")]
    im=Image.new("RGB",(145,48),"white")
    assert list(split_labels(im,words))==[words]
    ImageDraw.Draw(im).line((84,14,84,31),fill="black")
    assert list(split_labels(im,words))==[words]
    for color in ("#ededed","black","#b7c3d1"):
        ImageDraw.Draw(im).line((86,1,86,46),fill=color,width=2)
        assert list(split_labels(im,words))==[words[:2],words[2:]]
        pipe=(86,1,88,47,"|")
        assert list(split_labels(im,words[:2]+[pipe]+words[2:]))==[words[:2],words[2:]]
    assert list(split_labels(im,[(0,0,0,0,"bad")]))==[]

check_divider()

for token in ("12.5 mg/kg","≥ 98.5%","37.5 °C","−2.3 mmol/L"):
    phrase="本次检测 "+token+" 结果"
    for width in (145,160,190):
        layout=measure(phrase,width,200,20)
        assert layout and any(token in row for row,_,_ in layout[0]),(token,width,layout)
    assert measure(token,20,100,20) is None
with patch("local_translate.translate",return_value=[{"id":"line","text":"比率 ≥ 98.5%"}]) as retry:
    assert checked_line("Rate ≥ 98.5%","比率 98.5%","zh")=="比率 ≥ 98.5%"
    retry.assert_called_once()
with patch("local_translate.translate",return_value=[{"id":"line","text":"比率 8.5%"}]):
    assert checked_line("Rate ≥ 98.5%","比率 98.5%","zh") is None
assert checked_line("比例 98.5%","Rate 98.5 per cent","en")=="Rate 98.5%"


cases = ['打开文件', '打开文件并继续编辑', '请选择一个文件夹来保存当前项目的副本']
sheet = Image.new('RGB', (640, 240), '#f5f8fc')
draw = ImageDraw.Draw(sheet)
results=[]
for i, phrase in enumerate(cases):
    y = 24+i*80
    box = (324,y,548,y+36)
    draw.rectangle((323,y-1,548,y+36), fill='white', outline='#b9c7dc')
    draw.text((24,y),('短译文','长译文','更长的译文')[i],font=face(21),fill='#233b61')
    draw.text((326,y),'Open file',font=face(26),fill='#232c3b')
    before = sheet.copy()
    size, rows=overlay(sheet,box,phrase)
    diff = ImageChops.difference(before,sheet).getbbox()
    assert diff and all(a<=b for a,b in zip(box[:2],diff[:2])) and all(a>=b for a,b in zip(box[2:],diff[2:]))
    layout,_=measure(phrase,224,36,int(size))
    assert ''.join(r[0] for r in layout)==phrase
    results.append((size,rows))
    draw.text((185,y+4),f'{size:.0f} px',font=face(17),fill='#5275a5')
assert results[0][0]>results[1][0]>results[2][0] and results[2][1]>1,results
for w,h in [(20,8),(12,29),(130,21),(80,17),(4,4)]:
    sample=Image.new('RGB',(w+4,h+4),'#152e41')
    before=sample.copy()
    overlay(sample,(2,2,w+2,h+2),'请保存所有内容，包括未提交的更改。')
    sample.paste('#152e41',(2,2,w+2,h+2))
    assert ImageChops.difference(before,sample).getbbox() is None
print(results)
if __name__=="__main__" and len(sys.argv)>1:
    sheet.save(sys.argv[1])

words=[(0,0,1,1,v) for v in ('打','开','文','件','，','Flow','Deck')]
assert source_line(words,'zh-en')=='打开文件，Flow Deck'
assert not source_line(words[:4],'en-zh')
for bg,fg in [('white','black'),('#132637','white')]:
    pic=Image.new('RGB',(400,80),bg)
    ImageDraw.Draw(pic).text((20,10),'Open file',font=face(34),fill=fg)
    before=pic.copy()
    compare(pic,(20,10,245,62),'打开文件')
    blank=Image.new('RGB',pic.size,bg)
    diff=ImageChops.difference(pic,blank)
    assert diff.crop((20,10,245,32)).getbbox() and diff.crop((20,33,245,62)).getbbox()
    pic.paste(before.crop((20,10,245,62)),(20,10))
    assert not ImageChops.difference(before,pic).getbbox()

if __name__=="__main__" and len(sys.argv)>2:
    import io, pathlib, subprocess
    script=pathlib.Path(__file__).resolve().with_name('overlay.py')
    pack=script.parent.parent/'translation'
    board=Image.new('RGB',(690,600),'#f5f8fc')
    for i,(direction,sentence) in enumerate([('en-zh','Please open the file.'),('zh-en','请选择一个文件夹。')]):
        original=Image.new('RGB',(690,100),'#f5f8fc')
        ImageDraw.Draw(original).text((30,14),sentence,font=face(52),fill='#153346')
        board.paste(original,(0,i*300))
        data=io.BytesIO()
        original.save(data,'PNG')
        variants=[]
        for j,mode in enumerate(['replace','compare']):
            cmd=[sys.executable,'-P','-B','-c',script.read_text(encoding='utf-8'),str(pack),direction,mode]
            raw=subprocess.run(cmd,input=data.getvalue(),capture_output=True,timeout=60,check=True).stdout
            assert len(raw)==690*100*4 and set(raw[3::4])=={255}
            output=Image.frombytes('RGBA',original.size,raw,'raw','BGRA').convert('RGB')
            assert ImageChops.difference(output,original).getbbox()
            board.paste(output,(0,i*300+(j+1)*100))
            variants.append(output)
        assert ImageChops.difference(*variants).getbbox()
    board.save(sys.argv[2])
    # Tesseract can join both cells or emit the rule itself as a pipe.
    for color in ("#b7c3d1","#ededed","black"):
        sample=Image.new("RGB",(620,140),"white")
        pen=ImageDraw.Draw(sample)
        pen.text((12,36),"Open file",font=face(38),fill="#152339")
        pen.text((210,36),"Save changes",font=face(38),fill="#152339")
        pen.line((193,8,193,130),fill=color,width=2)
        data=io.BytesIO()
        sample.save(data,"PNG")
        for mode in ("replace","compare"):
            cmd=[sys.executable,"-P","-B","-c",script.read_text(encoding="utf-8"),str(pack),"en-zh",mode]
            raw=subprocess.run(cmd,input=data.getvalue(),capture_output=True,timeout=60,check=True).stdout
            result=Image.frombytes("RGBA",sample.size,raw,"raw","BGRA").convert("RGB")
            diff=ImageChops.difference(sample,result)
            assert not diff.crop((193,0,195,140)).getbbox(),(color,mode)
            assert diff.crop((0,0,180,140)).getbbox() and diff.crop((210,0,460,140)).getbbox()
    print("PASS three dividers, replace and compare")
    # Tesseract may return '=' even for a clearly printed ≥. Check the
    # original pixels, not a second OCR pass over the translated result.
    from PIL import ImageFont
    tiny=Image.new("RGB",(310,90),"white")
    pen=ImageDraw.Draw(tiny)
    pen.text((20,34),"Open file",font=ImageFont.truetype("arial.ttf",14),fill="black")
    pen.line((124,0,124,89),fill="black")
    pen.text((148,34),"12.50%",font=ImageFont.truetype("arial.ttf",14),fill="black")
    data=io.BytesIO()
    tiny.save(data,"PNG")
    cmd=[sys.executable,"-P","-B","-c",script.read_text(encoding="utf-8"),str(pack),"en-zh","compare"]
    raw=subprocess.run(cmd,input=data.getvalue(),capture_output=True,timeout=60,check=True).stdout
    output=Image.frombytes("RGBA",tiny.size,raw,"raw","BGRA").convert("RGB")
    bounds=ImageChops.difference(tiny,output).getbbox()
    assert bounds and bounds[1]>=51 and bounds[2]<124,bounds
    print("PASS small label, original and percentage unchanged",bounds)
    if len(sys.argv)>4:output.save(sys.argv[4])
    for size in (12,14,16):
        row=Image.new("RGB",(400,90),"white")
        pen=ImageDraw.Draw(row)
        font=ImageFont.truetype("arial.ttf",size)
        pen.text((18,30),"Open file",font=font,fill="black")
        pen.text((219,30),"12.50%",font=font,fill="black")
        for y in (28,34+size):
            pen.line((4,y,390,y),fill="#9baabd")
        pen.line((188,12,188,76),fill="#9baabd")
        data=io.BytesIO()
        row.save(data,"PNG")
        raw=subprocess.run(cmd,input=data.getvalue(),capture_output=True,timeout=60,check=True).stdout
        translated=Image.frombytes("RGBA",row.size,raw,"raw","BGRA").convert("RGB")
        bounds=ImageChops.difference(row,translated).getbbox()
        assert bounds and bounds[0]>=pen.textbbox((18,30),"Open file",font=font)[2]
        assert bounds[2]<188 and bounds[1]>28 and bounds[3]<34+size,bounds
        print("PASS inline dual, untouched source, grid and value",size,bounds)
        if size==14 and len(sys.argv)>5:
            translated.resize((1200,270),Image.Resampling.NEAREST).save(sys.argv[5])
    source=Image.new("RGB",(800,100),"white")
    ImageDraw.Draw(source).text((30,15),"Rate ≥ 98.5%",font=ImageFont.truetype("arial.ttf",56),fill="#132540")
    data=io.BytesIO()
    source.save(data,"PNG")
    for mode in ("replace","compare"):
        cmd=[sys.executable,"-P","-B","-c",script.read_text(encoding="utf-8"),str(pack),"en-zh",mode]
        raw=subprocess.run(cmd,input=data.getvalue(),capture_output=True,timeout=60,check=True).stdout
        output=Image.frombytes("RGBA",source.size,raw,"raw","BGRA").convert("RGB")
        diff=ImageChops.difference(source,output)
        assert diff.crop((0,0,150,100)).getbbox()
        assert not diff.crop((150,0,800,100)).getbbox()
