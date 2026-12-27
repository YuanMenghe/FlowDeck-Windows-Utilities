"""Four-column editor for the same fixed slot numbers as the action panel."""
from pathlib import Path
import tkinter as tk
from ui_theme import tone
from tkinter import font


class IconPicker(tk.Toplevel):
    """Reuse the panel artwork and change only the editor's pending icon."""
    def __init__(self,parent,grid,names,current,choose):
        super().__init__(parent)
        self.withdraw()
        self.title("选择图标")
        self.transient(parent)
        self.configure(bg=tone("white"),padx=14,pady=12)
        self.resizable(False,False)
        self.bind("<Escape>",lambda _:self.destroy())
        self.buttons=[]
        def select(name):
            choose(name)
            self.destroy()
        for i,name in enumerate(names):
            active=name==current
            color=tone("#e7efff" if active else "#f6f8fc")
            image=grid.images.get(name)
            button=tk.Button(self,text=name,image=image or "",compound="top",
                font=grid.face,bg=color,fg=tone("#214b96" if active else "#253752"),
                activebackground=tone("#def2ee"),activeforeground=tone("#193c52"),
                highlightbackground=color,highlightcolor="#6691dd",highlightthickness=2,
                relief="flat",bd=0,padx=6,pady=6,takefocus=True,
                command=lambda key=name:select(key))
            button.grid(row=i//4,column=i%4,padx=3,pady=3,sticky="nsew")
            button.bind("<Enter>",lambda _,b=button:b.configure(bg=tone("#def2ee")))
            button.bind("<Leave>",lambda _,b=button,c=color:b.configure(bg=c))
            button.bind("<Return>",lambda _,b=button:b.invoke())
            for key,step in (("Left",-1),("Right",1),("Up",-4),("Down",4)):
                button.bind("<"+key+">",lambda _,j=i+step:self.navigate(j))
            self.buttons.append(button)
        for col in range(4):self.columnconfigure(col,weight=1,uniform="icons")
        cancel=tk.Button(self,text="取消",font=grid.face,bg=tone("white"),fg=tone("#44566b"),
                         relief="flat",bd=0,command=self.destroy)
        cancel.grid(row=len(names)//4,column=len(names)%4,sticky="nsew")
        cancel.bind("<Return>",lambda _:self.destroy())
        self.update_idletasks()
        if parent.winfo_viewable():
            x=parent.winfo_rootx()+(parent.winfo_width()-self.winfo_reqwidth())//2
            y=parent.winfo_rooty()+(parent.winfo_height()-self.winfo_reqheight())//2
            self.geometry(f"+{x}+{y}")
            self.deiconify()
            self.grab_set()
            self.navigate(names.index(current) if current in names else 0)

    def navigate(self,index):
        if 0<=index<len(self.buttons):self.buttons[index].focus_set()
        return "break"


class Slots(tk.Canvas):
    def __init__(self,parent,editor,icons):
        self.editor=editor
        self.face=font.Font(root=parent,family="Microsoft YaHei UI",size=9)
        scale=max(1,self.face.metrics("linespace")/17)
        self.unit=int(94*scale)
        self.line=int(58*scale)
        super().__init__(parent,width=self.unit*4,height=self.line*4,
                         background=tone("white"),highlightthickness=0,takefocus=True)
        self.images={}
        self.over=None
        self.preview_page=None
        try:
            strip=tk.PhotoImage(master=self,file=str(Path(__file__).with_name("grid.png")))
            if strip.width()==len(icons)*26:
                for n,key in enumerate(icons):
                    im=tk.PhotoImage(master=self,width=26,height=26)
                    self.tk.call(str(im),"copy",str(strip),"-from",26*n,0,26*(n+1),26)
                    self.images[key]=im
        except tk.TclError:
            pass
        self.bind("<Configure>",lambda _:self.draw())
        self.bind("<ButtonPress-1>",self.press)
        self.bind("<ButtonPress-3>",self.right_click)
        self.bind("<B1-Motion>",editor.drag_over)
        self.bind("<ButtonRelease-1>",editor.drop)
        self.bind("<Escape>",editor.cancel_drag)
        self.bind("<Delete>",lambda _:editor.remove())
        self.bind("<Return>",self.edit)
        for key,step in (("Left",-1),("Right",1),("Up",-4),("Down",4)):
            self.bind("<"+key+">",lambda e,s=step:self.point(editor.index+s))

    @property
    def page(self):
        return self.editor.group if self.preview_page is None else self.preview_page

    @property
    def rows(self):
        return 4 if self.page else 3

    def slot_at(self,x,y):
        w,h=self.winfo_width(),self.winfo_height()
        if 0<=x<w and 0<=y<h:
            return int(y*self.rows//h)*4+int(x*4//w)

    def point(self,index):
        if self.editor.drag:return "break"
        if index is None or not 0<=index<self.rows*4:return "break"
        ed=self.editor
        if index!=ed.index:
            if not ed.keep_fields():return "break"
            ed.index=index
            ed.list.selection_clear(0,"end")
            ed.list.selection_set(index)
            ed.list.activate(index)
            ed.list.see(index)
            ed.load()
        self.focus_set()
        return "break"

    def press(self,event):
        ed=self.editor
        if ed.drag:ed.cancel_drag(event)
        ed.drag=None
        index=self.slot_at(event.x,event.y)
        self.point(index)
        if index==ed.index and index<len(ed.items) and ed.items[index]:
            ed.drag=(ed.group,index)
        return "break"

    def right_click(self,event):
        if self.editor.drag:self.editor.cancel_drag(event)
        self.editor.drag=None
        i=self.slot_at(event.x,event.y)
        self.point(i)
        if self.editor.index==i:self.edit()
        return "break"

    def edit(self,event=None):
        ed=self.editor
        if ed.drag:return "break"
        if ed.index<len(ed.items) and ed.items[ed.index]:
            ed.alias.focus_set()
            ed.alias.selection_range(0,"end")
        else:
            ed.new.focus_set()
            ed.new.event_generate("<Down>")
        return "break"

    def highlight(self,index):
        if index!=self.over:
            self.over=index
            self.draw()

    def draw(self):
        self.delete("all")
        ed=self.editor
        if not hasattr(ed,"icon") or not hasattr(ed,"alias"):return
        w,h=self.winfo_width()/4,self.winfo_height()/self.rows
        if w<10 or h<20:return
        items=ed.groups[self.page]
        for i in range(self.rows*4):
            x,y=i%4*w,i//4*h
            cx,cy=x+w/2,y+h/2
            item=items[i] if i<len(items) else None
            selected=self.page==ed.group and i==ed.index
            hover=i==self.over
            fill=tone("#def2ee" if hover else "#ecf2ff" if selected else "#f7f9fc" if not item else "white")
            border=tone("#389587" if hover else "#8bacf0" if selected else "#edf1f6")
            a,b,c,d=x+3,y+3,x+w-3,y+h-3
            self.create_polygon(a+9,b,c-9,b,c,b,c,b+9,c,d-9,c,d,c-9,d,a+9,d,a,d,a,d-9,a,b+9,a,b,
                                smooth=True,fill=fill,outline=border)
            if not item:
                self.create_text(cx,cy,text="＋",font=self.face,fill=tone("#7892bc") if selected else "#aebed0")
                continue
            name,title,icon=item
            if selected:
                title=ed.alias.get().strip() or title
                icon=ed.icon.get() or icon
            if icon in self.images:
                self.create_image(cx,cy-10,image=self.images[icon])
            else:
                self.create_text(cx,cy-10,text=icon[:1],fill="#6797cd",font=self.face)
            if self.face.measure(title)>w-10:
                while title and self.face.measure(title+"…")>w-10:
                    title=title[:-1]
                title+="…"
            self.create_text(cx,cy+12,text=title,font=self.face,fill=tone("#253752"))
