"""On-demand offline capture overlay. PNG in; opaque BGRA out."""
import sys, os, subprocess, io, re, pathlib, shutil
from PIL import Image, ImageDraw, ImageFont, ImageStat
from functools import lru_cache

@lru_cache(maxsize=64)
def face(px):
    return ImageFont.truetype(os.path.join(os.environ['WINDIR'],'Fonts','msyh.ttc'),px)

def keep_measurement(text,cut):
    if cut>=len(text) or not any(ch.isdigit() for ch in text):
        return cut
    from local_translate import KEEP
    start=None
    for token in KEEP.finditer(text):
        if token.start()>=cut and start is None:break
        if token[0] in ("<",">","<=",">=","≤","≥","±","≈","≠"):
            start=token.start()
            continue
        left=token.start() if start is None else start
        if left<cut<token.end() and any(ch.isdigit() for ch in token[0]):
            return left
        start=None
    return cut


def fitting_prefix(font,text,width):
    """Shape nearby prefixes first so long paragraphs in small labels stay cheap."""
    def fits(length):
        left,_,right,_=font.getbbox(text[:length])
        return right-left<=width

    lo,hi=0,min(8,len(text))
    while fits(hi):
        if hi==len(text):
            return hi
        lo,hi=hi,min(2*hi,len(text))
    hi-=1
    while lo<hi:
        mid=(lo+hi+1)//2
        if fits(mid):
            lo=mid
        else:
            hi=mid-1
    return lo


def measure(text,width,height,size):
    """Return lines with measured ink bounds, or None when they do not fit."""
    font=face(size)
    rows=[]
    gap=max(1,round(size*.12))
    used=0
    while text:
        lo=fitting_prefix(font,text,width)
        if not lo:
            return None
        if lo<len(text) and lo>1:
            if text[lo] in '，。！？：；、…）》】”.,!?;:)]':
                token=re.search('[A-Za-z0-9]+$',text[:lo])
                lo=token.start() if token and token.start()>0 else lo-1
            elif text[lo-1] in '（《【“':
                lo-=1
            elif re.match('[A-Za-z0-9]',text[lo]):
                token=re.search('[A-Za-z0-9]+$',text[:lo])
                if token and token.start()>0:
                    lo=token.start()
        lo=keep_measurement(text,lo)
        if not lo:return None
        row=text[:lo].rstrip()
        text=text[lo:].lstrip()
        left,top,right,bottom=font.getbbox(row)
        if right-left>width:
            return None
        rows.append((row,-left,used-top))
        used+=bottom-top
        if used>height:
            return None
        if text:
            used+=gap
    return rows,used

def label_room(image,box,neighbours):
    """Borrow only contiguous flat background to the right, never a divider or value."""
    from PIL import ImageChops
    x,y,r,b=box
    edge=min(image.width,r+min(2*(b-y),r-x,160))
    for left,top,right,bottom in neighbours:
        if top>=b or bottom<=y or right<=r:continue
        edge=min(edge,left-4)
    if edge<=r+4:return r
    # Sample the two scanlines just outside the ink. Both must agree with
    # the gutter; on a textured background keep the original footprint.
    if not y or b>=image.height:return r
    bg=image.getpixel((r,y))
    if tuple(ImageStat.Stat(image.crop(box)).median)!=bg:return r
    for row in (y-1,b):
        if image.crop((x,row,r+1,row+1)).getcolors(1)!=[(r+1-x,bg)]:return r
    strip=image.crop((r,y-1,min(image.width,edge+4),b+1))
    mark=ImageChops.difference(strip,Image.new('RGB',strip.size,bg)).getbbox()
    if mark:edge=min(edge,r+mark[0]-4)
    return max(r,edge)


def extra_lines(image,box,text,right_limit,neighbours,dual=False):
    """Use a short blank strip below a cramped label only if it improves readability."""
    from PIL import ImageChops
    x,y,r,b=box
    top=y+max(4,int((b-y)*.44))+1 if dual else y
    height=b-top
    width=right_limit-x
    if (height<4 or r-x<4 or b>=image.height-4 or y<=0 or
            width>2048 or measure(text,width,height,12)):
        return 0
    # Keep four pixels clear of both OCR rectangles and unrecognized ink.
    end=min(image.height,b+min(60,max(18,2*(b-y)))+4)
    left=max(0,x-4)
    right=min(image.width,right_limit+4)
    for a,c,d,e in neighbours:
        if a>=right or d<=left or e<=b:continue
        end=min(end,c)
    if end<=b+4:return 0
    bg=image.getpixel((x,b))
    if tuple(ImageStat.Stat(image.crop(box)).median)!=bg:return 0
    if image.crop((x,y-1,right_limit,y)).getcolors(1)!=[(width,bg)]:return 0
    strip=image.crop((left,b,right,end))
    ink=ImageChops.difference(strip,Image.new('RGB',strip.size,bg)).getbbox()
    available=(ink[1] if ink else strip.height)-4
    if available<=0:return 0
    for size in (12,10,8):
        if measure(text,width,height,size):return 0
        layout=measure(text,width,height+available,size)
        if layout:return max(0,layout[1]-height)
    return 0


def overlay(image,box,text,*,right_limit=None):
    layout=draw_overlay(image,box,text,right_limit=right_limit)
    return layout[:2] if layout is not None else None


def draw_overlay(image,box,text,*,right_limit=None):
    """Clip to the OCR rectangle plus explicitly verified whitespace."""
    x,y,r,b=box
    width,height=r-x,b-y
    text=' '.join(text.split())
    if not text or min(width,height)<4:
        return None
    if right_limit and right_limit>r:
        # Keep readable labels in place, adding only the width needed by small ones.
        goal=min(13,height)
        if goal>=8 and not measure(text,width,height,goal):
            low,high=width+1,min(image.width,right_limit)-x
            while low<high:
                mid=(low+high)//2
                if measure(text,mid,height,goal):high=mid
                else:low=mid+1
            if high>width:
                box=(x,y,x+high,b)
                width=high
    bg=image.getpixel((r,y)) if width>r-x else tuple(ImageStat.Stat(image.crop(box)).median)
    lum=sum(weight*((v/255+.055)/1.055)**2.4 for weight,v in zip((.2126,.7152,.0722),bg))
    fg='#172439' if lum>.25 else '#111111' if lum>.195 else '#ffffff'
    lo,hi=8,max(8,min(160,round(height*1.12)))
    best=None
    while lo<=hi:
        size=(lo+hi)//2
        result=measure(text,width,height,size)
        if result:
            best=(size,result)
            lo=size+1
        else:
            hi=size-1
    # Keep all characters even if the smallest font cannot fit a narrow label.
    scale=1
    while not best:
        scale*=2
        result=measure(text,width*scale,height*scale,8)
        if result:
            best=(8,result)
    size,(rows,used)=best
    # A small reduction is preferable to wrapping one final word.
    if scale==1 and len(rows)>1:
        for smaller in range(size-1,max(7,int(size*.88)-1),-1):
            candidate=measure(text,width,height,smaller)
            if candidate and len(candidate[0])==1:
                size,(rows,used)=smaller,candidate
                break
    draw_width=max(1,max(face(size).getbbox(row)[2]+dx for row,dx,_ in rows))
    layer=Image.new('RGB',(draw_width,max(1,used)),bg)
    pen=ImageDraw.Draw(layer)
    offset=0
    for row,dx,dy in rows:
        pen.text((dx,dy+offset),row,font=face(size),fill=fg)
    if scale>1:
        layer.thumbnail((width,height),Image.Resampling.LANCZOS)
    image.paste(bg,box)
    image.paste(layer,(x,y+(height-layer.height)//2))
    return size/scale,len(rows),box

def compare(image,box,text,*,right_limit=None,extra=0,translation_left=None):
    """Keep the actual source pixels, scaled into the top of the same line box."""
    x,y,r,b=box
    height=b-y
    if height<9 or r-x<4 or not text.strip():
        return
    source=image.crop(box)
    bg=tuple(ImageStat.Stat(source).median)
    top=max(4,int(height*.44))
    source.thumbnail((r-x,top),Image.Resampling.LANCZOS)
    image.paste(bg,box)
    image.paste(source,(x,y))
    left=x if translation_left is None else translation_left
    overlay(image,(left,y+top+1,r,b+extra),text,right_limit=right_limit)


def translation_start(image,box,text,limit,neighbours,dual):
    """Try a small left shift only when the existing layout would be tiny."""
    x,y,r,b=box
    height=b-y-(max(4,int((b-y)*.44))+1 if dual else 0)
    width=limit-x
    if x<=4 or y<=0 or b>=image.height or height<8 or width>2048 or r-x<4:
        return x
    if measure(text,width,height,12):return x
    # Mirror a local patch so both sides apply the same ink and gutter checks.
    start=max(0,x-min(2*(b-y),r-x,160)-4)
    patch=image.crop((start,y-1,r,b+1)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    mirrored=((r-d,c-y+1,r-a,e-y+1) for a,c,d,e in neighbours)
    room=label_room(patch,(0,1,r-x,b-y+1),mirrored)-(r-x)
    if room<=0:return x
    for goal in (12,10,8):
        if measure(text,width,height,goal):return x
        if not measure(text,width+room,height,goal):continue
        low,high=1,room
        while low<high:
            mid=(low+high)//2
            if measure(text,width+mid,height,goal):high=mid
            else:low=mid+1
        return x-low
    return x


def small_comparison(image,box,text,limit,neighbours):
    """Leave small originals at full size and look for one clear caption area."""
    x,y,r,b=box
    width=limit-x
    if not (4<=b-y<=16 and 4<=width<=2048):return False
    bg=tuple(ImageStat.Stat(image.crop(box)).median)
    for size in (12,10,8):
        layout=measure(text,width,32,size)
        if not layout:continue
        height=max(4,layout[1])
        for top in (b+2,y-2-height):
            bottom=top+height
            if top<0 or bottom>image.height:continue
            # Inspect the gap too. A thin rule may separate two otherwise
            # identical white cells. Do not cross it to place the caption.
            left,right=max(0,x-4),min(image.width,limit+4)
            start,end=(b,min(image.height,bottom+4)) if top>=b else (max(0,top-4),y)
            if any(a<right and c<end and d>left and e>start for a,c,d,e in neighbours):
                continue
            band=image.crop((left,start,right,end))
            if band.getcolors(1)!=[(band.width*band.height,bg)]:continue
            caption=(x,top,limit,bottom)
            overlay(image,caption,text)
            neighbours.append(caption)
            return True
    # A short table row can have rules above and below but room alongside.
    # Keep the original pixels, and verify the entire gap up to the caption.
    height=b-y
    max_width=min(160,2*(r-x))
    for size in range(min(12,height+1),7,-1):
        l,t,end,base=face(size).getbbox(text)
        w,h=end-l,base-t
        if not 4<=w<=max_width or not 4<=h<=height+2:continue
        top=y+(height-h+1)//2
        bottom=top+h
        start,stop=min(y,top)-1,max(b,bottom)+1
        if start<0 or stop>image.height:continue
        for left in (r+4,x-4-w):
            right=left+w
            if left<0 or right>image.width:continue
            a,d=(r,min(image.width,right+4)) if left>r else (max(0,left-4),x)
            if any(u<d and v<stop and s>a and z>start for u,v,s,z in neighbours):
                continue
            # OCR often drops the faint outer pixel of a curved glyph.
            # Leave this column intact. Accept only a partial fringe attached
            # to stronger ink inside the box, never a separate vertical rule.
            edge,inside=(r,r-1) if left>r else (x-1,x)
            def contrast(column,row):
                return max(abs(u-v) for u,v in zip(image.getpixel((column,row)),bg))
            fringe=[row for row in range(start,stop) if contrast(edge,row)]
            if len(fringe)>height//2 or any(
                    not y<=row<b or contrast(edge,row)>64 or
                    contrast(inside,row)<=contrast(edge,row) for row in fringe):
                continue
            band=image.crop((a+1,start,d,stop) if left>r else (a,start,d-1,stop))
            if band.getcolors(1)!=[(band.width*band.height,bg)]:continue
            caption=(left,top,right,bottom)
            overlay(image,caption,text)
            neighbours.append(caption)
            return True
    return False


def render_label(image,box,text,neighbours,dual=False):
    text=' '.join(text.split())
    x,y,r,b=box
    if not text or r<=x or b<=y:return
    limit=label_room(image,box,neighbours)
    if dual and b-y<=16:
        if small_comparison(image,box,text,limit,neighbours):return
        if b-y<9:return
    extra=extra_lines(image,box,text,limit,neighbours,dual)
    left=x if extra else translation_start(image,box,text,limit,neighbours,dual)
    footprint=None
    if dual:
        compare(image,box,text,right_limit=limit,extra=extra,translation_left=left)
    else:
        layout=draw_overlay(image,(left,y,r,b+extra),text,right_limit=limit)
        if layout is not None:
            footprint=layout[2]
    if extra or limit>r or left<x:
        neighbours.append((left,y,limit,b+extra))
    return footprint

def source_line(words,direction):
    text=' '.join(word[4] for word in words)
    if direction=='zh-en':
        if not re.search(r'[\u3400-\u9fff]',text):
            return ''
        # Tesseract often separates Chinese glyphs with spaces.
        return re.sub(r'(?<=[\u3400-\u9fff，、。！？：；]) +| +(?=[\u3400-\u9fff，、。！？：；])','',text)
    return text if re.search('[a-zA-Z]{2}',text) else ''

def checked_line(source,translated,target):
    import local_translate as local
    import threading
    restored=local.restore_literals(source,translated)
    if restored is not None:
        return restored
    # Reuse the cached engine. Retry with literal spans held out of translation.
    try:
        row=local.translate([{"id":"line","text":source}],target,threading.Event())[0]
    except local.harness.Failure:
        return None
    return local.restore_literals(source,row["text"])


def label_words(words):
    """Preserve original pixels for trailing OCR measurements, including signs."""
    import local_translate as local
    for i,word in enumerate(words):
        value=word[4].strip()
        if not any(c.isdigit() for c in value):
            continue
        tail=' '.join(w[4] for w in words[i:]).strip()
        remainder=local.KEEP.sub('',tail)
        if remainder.strip(' =<>≤≥±≈≠:：,，;；()（）–—~-+/%'):
            return words
        while i and not words[i-1][4].strip(' =<>≤≥±≈≠:：–—~-+'):
            i-=1
        if i and words[i-1][2]>words[i][0]:
            return []
        return words[:i]
    return words


def divider(image,left,right):
    """Look for a sustained vertical edge in the whitespace between OCR words."""
    start,end=left[2],right[0]
    if end-start<2:return False
    top=max(0,min(left[1],right[1])-2)
    bottom=min(image.height-1,max(left[3],right[3])+1)
    if bottom-top<6:return False
    pixels=image.load()
    # Probe above and below the text too, so ordinary punctuation does not
    # turn a single sentence into separate translation requests.
    samples=[top+(bottom-top)*i//6 for i in range(7)]
    for x in range(start,min(end-1,start+512)):
        a,b=pixels[x,top],pixels[x+1,top]
        if a==b:continue
        channel=max(range(3),key=lambda k:abs(a[k]-b[k]))
        change=a[channel]-b[channel]
        if abs(change)<3:continue
        sign=1 if change>0 else -1
        if all((pixels[x,y][channel]-pixels[x+1,y][channel])*sign>=3 for y in samples[1:]):
            return True
    return False


def split_labels(image,words):
    group=[]
    for word in words:
        if word[2]<=word[0] or word[3]<=word[1]:continue
        # A dark rule may itself be reported as a tall pipe glyph.
        if word[4].strip() in ('|','｜','│','┃') and word[3]-word[1]>=3*(word[2]-word[0]):
            if group:yield group
            group=[]
            continue
        if group:
            prev=group[-1]
            gap=word[0]-prev[2]
            if gap>max(28,2*max(word[3]-word[1],prev[3]-prev[1])) or divider(image,prev,word):
                yield group
                group=[]
        group.append(word)
    if group:yield group


def main():
    # Set before CTranslate2 initializes. Keep an explicit user override.
    os.environ.setdefault("CT2_USE_MKL","0")
    root = pathlib.Path(sys.argv[1])
    direction = sys.argv[2] if len(sys.argv)>2 else 'en-zh'
    mode = sys.argv[3] if len(sys.argv)>3 else 'replace'
    if direction not in ('en-zh','zh-en') or mode not in ('replace','compare'):
        sys.exit(6)
    model_root=root/'zh-en' if direction=='zh-en' else root
    offline=(model_root/'model/model.bin').is_file() and (model_root/'sentencepiece.model').is_file()
    option=sys.argv[4] if len(sys.argv)>4 else "direct"
    shared=option.startswith("review-cache:")
    if not offline and not (shared or option=="review"):sys.exit(5)
    if shared:
        size=int(option.split(":",1)[1])
        if not 0<size<=256*1024*1024:sys.exit(6)
        data=sys.stdin.buffer.read(size)
        if len(data)!=size:sys.exit(6)
    else:
        data=sys.stdin.buffer.read()
    image = Image.open(io.BytesIO(data)).convert('RGB')
    sys.path.insert(0,str(root.resolve().parent/"src"))
    import scan_local
    if not scan_local.ocr_command()[0]:
        sys.exit(2)
    lang='chi_sim+eng' if direction=='zh-en' else 'eng'
    proc = scan_local.recognize_tsv(data,lang)
    lines = {}
    for row in proc.stdout.decode('utf-8', 'replace').splitlines()[1:]:
        parts = row.split('\t', 11)
        if len(parts)!=12 or parts[0]!='5' or not parts[-1].strip():
            continue
        x,y,w,h = map(int,parts[6:10])
        lines.setdefault(tuple(parts[1:5]),[]).append((max(0,x),max(0,y),min(image.width,x+w),min(image.height,y+h),parts[-1]))
    boxes, texts = [], []
    groups=(group for words in lines.values() for group in split_labels(image,words))
    for words in groups:
        words=label_words(words)
        text=source_line(words,direction)
        if not text:
            continue
        boxes.append((min(w[0] for w in words), min(w[1] for w in words),
                      max(w[2] for w in words), max(w[3] for w in words)))
        texts.append(text)
    if not texts:
        sys.exit(3)
    if len(texts)>150:
        sys.exit(4)
    import local_translate as local
    target=direction.split('-')[1]
    neighbours=[w[:4] for words in lines.values() for w in words]
    drafts=[None]*len(texts)
    if offline:
        tokenizer,model=local.load(target,local.model_id(target))
        predictions=model.translate_batch(tokenizer.encode(texts,out_type=str),beam_size=3,max_batch_size=8)
        drafts=[checked_line(source,''.join(pred.hypotheses[0]).replace('▁',' ').strip(),target)
                for source,pred in zip(texts,predictions)]
    if shared or option=="review":
        from translate_ui import review_overlay
        drafts=review_overlay(texts,drafts,target,shared=shared)
        if shared:
            sys.stdout.buffer.write(b"FD-END\n")
            sys.stdout.buffer.flush()
        if not drafts or not any(drafts):
            sys.exit(7)
    for box,translated in zip(boxes,drafts):
        if translated:
            render_label(image,box,translated,neighbours,mode=='compare')
    sys.stdout.buffer.write(image.convert('RGBA').tobytes('raw','BGRA'))

if __name__=='__main__':
    main()
