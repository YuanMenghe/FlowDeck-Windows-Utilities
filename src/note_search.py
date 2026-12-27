"""Read-only SiYuan document finder. The API credential never belongs in browser URLs."""
import re
import tkinter as tk
from ui_theme import tone
from tkinter import ttk, font
from urllib.parse import parse_qs, urlsplit
import webbrowser

import siyuan as sy

DESKTOP = '/stage/build/desktop/'
ID = r'[0-9]{14}-[a-z0-9]{7}'


def _origin(client):
    return sy.endpoint(client.u.geturl())


def block_id(client, value):
    """Accept a plain ID, SiYuan block URI, or our own server's document URL."""
    text=value.strip()
    m=re.fullmatch(r'(?:siyuan://blocks/)?('+ID+r')(?:[?#].*)?',text)
    if m:
        return sy.node(m[1])
    if re.match(r'^[a-zA-Z][\w+.-]*:',text) or text.startswith('//'):
        try:
            u=urlsplit(text)
            if (u.scheme+'://'+u.netloc).lower()!=_origin(client).lower():
                raise sy.Error('链接不属于已配置的思源服务，请粘贴本工作空间的文档链接。')
            if u.path.rstrip('/') not in ('', DESKTOP.rstrip('/')):
                raise ValueError
            ids=parse_qs(u.query,keep_blank_values=True,max_num_fields=20).get('id')
            if not ids or len(ids)!=1:
                raise ValueError
            return sy.node(ids[0])
        except ValueError:
            raise sy.Error('链接格式无效，请粘贴文档 ID 或思源文档链接。') from None
    return None


def browser_url(client, id):
    # SiYuan app/src/util/pathName.ts extracts only the "id" query field here.
    return _origin(client)+DESKTOP+'?id='+sy.node(id)


def find(client, value, after=None):
    text=value.strip()
    id=block_id(client,text)
    if id:
        rows=[client.resolve(id)]
    else:
        rows=client.search(text) if after is None else client.search(text,after=after)
    if not rows:
        return []
    names={b['id']:b['name'] for b in client.notebooks()}
    return sy.Documents((dict(row,book=names.get(row['notebook'],row['notebook'])) for row in rows),
                        getattr(rows,'next_cursor',None))


class Pager:
    """Keep only page boundaries. Commit navigation when the response arrives."""
    def __init__(self,ui,client,query,bar,show):
        self.ui,self.client,self.show=ui,client,show
        self.starts=[]
        self.version=0
        self.term=query.search_term=tk.StringVar(master=ui.root)
        query.configure(textvariable=self.term)
        self.term.trace_add('write',self.invalidate)
        self.prev=ttk.Button(bar,text='上一页',width=6,command=lambda:self.load(-1))
        self.next=ttk.Button(bar,text='下一页',width=6,command=lambda:self.load(1))

    def invalidate(self,*_):
        self.version+=1
        if self.starts:
            self.starts=[]
            self.prev.pack_forget()
            self.next.pack_forget()
            self.show([])
            self.ui.msg.set('关键词已改变，请按回车重新搜索。')

    def load(self,step=0):
        if self.ui.busy:return
        if not step:
            self.invalidate()
            starts=[None]
        elif step<0 and len(self.starts)>1:
            starts=self.starts[:-1]
        elif step>0 and self.starts and self.cursor:
            starts=self.starts+[self.cursor]
        else:return
        key=self.term.get().strip()
        version=self.version
        def done(rows):
            if version!=self.version:
                self.ui.msg.set('关键词已改变，请按回车重新搜索。')
                return
            if step>0 and not rows:
                self.ui.msg.set('后续文档已变化，请重新搜索。')
                return
            self.starts=starts
            self.cursor=getattr(rows,'next_cursor',None)
            self.show(rows)
            for button,visible in ((self.next,self.cursor),(self.prev,len(starts)>1)):
                button.pack_forget()
                if visible:button.pack(side='right',padx=2)
            if rows:
                self.ui.msg.set(f'第 {len(starts)} 页 · {len(rows)} 条，请核对笔记本和路径。')
        self.ui.run(lambda:find(self.client,key,starts[-1]),done)


class Search:
    def __init__(self,ui,client):
        self.ui=ui
        self.client=client
        self.rows=[]
        ui.page('查找思源文档')
        ui.label('输入标题、路径关键词、文档 ID 或思源链接。留空查看最近修改的文档。')
        self.query=ui.entry()
        self.query.bind('<Return>', self.submit)
        self.last=''
        bar=ui.row()
        ui.button(bar,'查找',self.submit,True)
        ui.button(bar,'最近修改',self.recent)
        self.pager=Pager(ui,client,self.query,bar,self.show)
        table=ttk.Frame(ui.main)
        table.pack(fill='x',pady=(12,0))
        style=ttk.Style(ui.root)
        face=font.Font(root=ui.root,font=style.lookup('Treeview','font'))
        line=face.metrics('linespace')+5
        style.configure('Documents.Treeview',rowheight=line)
        self.results=ttk.Treeview(table,columns=('book','path'),show='headings',
                                  height=10,selectmode='browse',style='Documents.Treeview')
        self.results.heading('book',text='笔记本')
        self.results.heading('path',text='文档路径')
        self.results.column('book',width=145,stretch=False)
        self.results.column('path',width=350)
        scroll=ttk.Scrollbar(table,command=self.results.yview)
        scroll.pack(side='right',fill='y')
        self.results.configure(yscrollcommand=scroll.set)
        self.results.pack(side='left',fill='x',expand=True)
        self.results.bind('<<TreeviewSelect>>',self.details)
        self.results.bind('<Double-1>',self.double_click)
        self.results.bind('<Return>',self.open_browser)
        self.path=tk.StringVar()
        self.detail=ttk.Entry(ui.main,textvariable=self.path,state='readonly',
                              foreground=tone('#24776b'),exportselection=False)
        self.detail.pack(fill='x',pady=(6,0))
        horizontal=ttk.Scrollbar(ui.main,orient='horizontal',command=self.detail.xview)
        horizontal.pack(fill='x')
        self.detail.configure(xscrollcommand=horizontal.set)
        footer=ui.row()
        ui.button(footer,'在 NAS 网页打开',self.open_browser,True)
        ui.button(footer,'复制思源链接',self.copy_uri)
        ui.label('网页需登录对应的思源服务。复制的链接只适用于同一工作空间，不能用作公开分享。')
        ui.root.update_idletasks()
        # Reserve space for desktop chrome and status text on smaller displays.
        excess=ui.root.winfo_reqheight()+max(100,3*line)-ui.root.winfo_screenheight()
        if excess>0:
            self.results.configure(height=max(3,10-(excess+line-1)//line))
        self.query.focus_set()
        self.submit()

    def clear(self):
        self.rows=[]
        self.results.delete(*self.results.get_children())
        self.path.set('')

    def recent(self):
        if not self.ui.busy:
            self.query.delete(0,'end')
            self.submit()

    def submit(self,*_):
        self.pager.load()

    def show(self,rows):
        self.clear()
        self.last=self.query.get().strip()
        self.rows=rows
        for i,row in enumerate(rows):
            self.results.insert('','end',iid=str(i),values=(row['book'],row['path']))
        self.results.yview_moveto(0)
        if not rows:
            self.ui.msg.set('没有匹配的文档，请检查关键词及已打开的笔记本。')

    def selected(self):
        selected=self.results.selection()
        if not selected or self.ui.busy or self.query.get().strip()!=self.last:
            return None
        return self.rows[int(selected[0])]

    def details(self,*_):
        row=self.selected()
        self.path.set(row['book']+'  ·  '+row['path'] if row else '')
        self.detail.xview_moveto(1)

    def double_click(self,event):
        if self.results.identify_row(event.y) in self.results.selection():
            self.open_browser()

    def open_browser(self,*_):
        row=self.selected()
        if not row:
            self.ui.msg.set('请先选中一篇文档。')
            return
        try:
            # Do not pass through the URL entered by the user or any API query.
            ok=webbrowser.open_new_tab(browser_url(self.client,row['id']))
        except (webbrowser.Error,OSError,sy.Error):
            ok=False
        self.ui.msg.set('已请求浏览器打开。若未跳转，请登录后重试或复制思源链接。' if ok else
                        '浏览器未能打开，请复制思源链接并在同一工作空间中使用。')

    def copy_uri(self):
        row=self.selected()
        if not row:
            self.ui.msg.set('请先选中一篇文档。')
            return
        try:
            uri='siyuan://blocks/'+sy.node(row['id'])
            self.ui.root.clipboard_clear()
            self.ui.root.clipboard_append(uri)
            self.ui.msg.set('已复制思源文档链接。')
        except (tk.TclError,sy.Error):
            self.ui.msg.set('链接复制失败，请检查剪贴板是否被占用。')


def present(ui,client):
    ui.note_search=Search(ui,client)
    return ui.note_search
