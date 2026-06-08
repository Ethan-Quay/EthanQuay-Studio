# -*- coding: utf-8 -*-
"""Bounded, file-backed native printf console. Never controls algorithm execution."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/printf_console.py
from __future__ import annotations
import codecs
import shutil
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from ui_theme import BG, PANEL, FG, MUTED, EDGE, ACCENT

PRINTF_FILENAME='算法printf.log'
MAX_VISIBLE_CHARS=240_000
READ_BUDGET=96*1024

class PrintfTail:
    """Short-lived file opens avoid Windows sharing locks; offsets are byte-based."""
    def __init__(self,path,encoding='auto'):
        self.path=Path(path);self.encoding=encoding;self.offset=0;self.finished=False
        self._reset_decoder()
    def _reset_decoder(self):
        self.effective_encoding='utf-8' if self.encoding=='auto' else self.encoding
        self.decoder=codecs.getincrementaldecoder(self.effective_encoding)(errors='strict' if self.encoding=='auto' else 'replace')
    def read(self,limit=READ_BUDGET,*,final=False):
        try:
            if self.path.stat().st_size<self.offset:
                self.offset=0;self.finished=False;self._reset_decoder()
            with self.path.open('rb') as stream:
                stream.seek(self.offset);data=stream.read(limit);self.offset=stream.tell()
                at_end=not stream.read(1)
        except OSError:return ''
        if self.finished and not data:return ''
        if self.finished:self.finished=False;self._reset_decoder()
        pending=self.decoder.getstate()[0]
        try:text=self.decoder.decode(data,final=bool(final and at_end))
        except UnicodeDecodeError:
            self.effective_encoding='gb18030'
            self.decoder=codecs.getincrementaldecoder('gb18030')(errors='replace')
            text=self.decoder.decode(pending+data,final=bool(final and at_end))
        if final and at_end:self.finished=True
        return text.replace('\x00','\u2400')

class PrintfConsoleMixin:
    def _printf_layout(self):
        self.printf_root=None;self.printf_tail=None;self.printf_files=[];self.printf_scan_at=0.0
        self.printf_path=tk.StringVar();self.printf_status=tk.StringVar(value='等待算法输出。开始执行ASC后自动关联；此窗口显示C printf的真实输出，不是全局变量列表。')
        self.printf_encoding=tk.StringVar(value='自动');self.printf_follow=tk.BooleanVar(value=True)
        self.printf_follow_case=tk.BooleanVar(value=True)
        self.printf_find_query=tk.StringVar();self.printf_find_case=tk.BooleanVar(value=False)
        self.printf_find_status=tk.StringVar(value='仅查找当前显示内容（最近24万字符）；Enter 下一处，Shift+Enter 上一处。')
        self.printf_find_last=None
        self.printf_page=ttk.Frame(self.debug_notebook,padding=16)
        self.debug_notebook.add(self.printf_page,text='printf 输出')
        page=self.printf_page;page.columnconfigure(0,weight=1);page.rowconfigure(5,weight=1)
        ttk.Label(page,text='算法 printf 输出',font=('Microsoft YaHei UI',16,'bold')).grid(row=0,column=0,sticky='w')
        ttk.Label(page,text='显示局部变量的printf / puts / stderr。暂停滚动只影响显示，不暂停仿真；完整原始输出始终保存在结果目录。',wraplength=950).grid(row=1,column=0,sticky='w',pady=(6,12))
        row=ttk.Frame(page);row.grid(row=2,column=0,sticky='ew');row.columnconfigure(0,weight=1)
        self.printf_file_box=ttk.Combobox(row,textvariable=self.printf_path,state='readonly')
        self.printf_file_box.grid(row=0,column=0,sticky='ew',padx=(0,8))
        self.printf_file_box.bind('<<ComboboxSelected>>',lambda event:self._printf_choose(self.printf_path.get(),manual=True))
        ttk.Button(row,text='打开printf日志',command=self._printf_open).grid(row=0,column=1,padx=3)
        ttk.Checkbutton(row,text='跟随当前Log',variable=self.printf_follow_case).grid(row=0,column=2,padx=5)
        tools=ttk.Frame(page);tools.grid(row=3,column=0,sticky='ew',pady=9)
        ttk.Checkbutton(tools,text='自动滚动（取消后可向上查看）',variable=self.printf_follow).pack(side='left',padx=(0,8))
        for label,callback in [('清空显示',self._printf_clear),('复制显示',self._printf_copy),('保存完整日志',self._printf_save)]:
            ttk.Button(tools,text=label,command=callback).pack(side='left',padx=3)
        ttk.Label(tools,text='编码').pack(side='left',padx=(12,3))
        box=ttk.Combobox(tools,textvariable=self.printf_encoding,values=('自动','UTF-8','GB18030'),state='readonly',width=9);box.pack(side='left')
        box.bind('<<ComboboxSelected>>',lambda event:self._printf_choose(self.printf_path.get()))
        search=ttk.Frame(page);search.grid(row=4,column=0,sticky='ew',pady=(0,8));search.columnconfigure(1,weight=1)
        ttk.Label(search,text='搜索关键词').grid(row=0,column=0,sticky='w',padx=(0,8))
        self.printf_find_entry=ttk.Entry(search,textvariable=self.printf_find_query,width=30)
        self.printf_find_entry.grid(row=0,column=1,sticky='ew',padx=(0,8))
        self.printf_find_down=ttk.Button(search,text='向下查找',command=lambda:self._printf_find(1))
        self.printf_find_down.grid(row=0,column=2,padx=3)
        self.printf_find_up=ttk.Button(search,text='向上查找',command=lambda:self._printf_find(-1))
        self.printf_find_up.grid(row=0,column=3,padx=3)
        ttk.Checkbutton(search,text='区分大小写',variable=self.printf_find_case,command=self._printf_search_reset).grid(row=0,column=4,padx=(8,0))
        ttk.Label(search,textvariable=self.printf_find_status,wraplength=920).grid(row=1,column=0,columnspan=5,sticky='w',pady=(5,0))
        self.printf_find_entry.bind('<Return>',lambda event:self._printf_find_key(1))
        self.printf_find_entry.bind('<Shift-Return>',lambda event:self._printf_find_key(-1))
        frame=ttk.Frame(page);frame.grid(row=5,column=0,sticky='nsew');frame.columnconfigure(0,weight=1);frame.rowconfigure(0,weight=1)
        self.printf_text=tk.Text(frame,wrap='none',font=('Consolas',10),bg=PANEL,fg=FG,insertbackground=FG,selectbackground=ACCENT,selectforeground=PANEL,relief='flat',highlightthickness=1,highlightbackground=EDGE,state='disabled')
        self.printf_text.grid(row=0,column=0,sticky='nsew')
        self.printf_text.tag_configure('printf_find_match',background='#FFE08A',foreground='#26384D')
        self.printf_text.bind('<Control-f>',self._printf_focus_search)
        self.printf_text.bind('<F3>',lambda event:self._printf_find_key(1))
        self.printf_text.bind('<Shift-F3>',lambda event:self._printf_find_key(-1))
        self.printf_find_query.trace_add('write',lambda *args:self._printf_search_reset())
        y=ttk.Scrollbar(frame,orient='vertical',command=self.printf_text.yview);y.grid(row=0,column=1,sticky='ns');self.printf_text.configure(yscrollcommand=y.set)
        x=ttk.Scrollbar(frame,orient='horizontal',command=self.printf_text.xview);x.grid(row=1,column=0,sticky='ew');self.printf_text.configure(xscrollcommand=x.set)
        ttk.Label(page,textvariable=self.printf_status,wraplength=1000).grid(row=6,column=0,sticky='w',pady=(10,0))
        ttk.Label(page,text='没有内容？请确认：打印代码已执行 → 打印宏未关闭 → 同步正式源码并构建 → 重新执行ASC。只播放旧sqlite记录不会重新运行C代码。',foreground=MUTED,wraplength=1000).grid(row=7,column=0,sticky='w',pady=(6,0))
    def _printf_search_reset(self,note=None):
        self.printf_find_last=None
        if hasattr(self,'printf_text'):self.printf_text.tag_remove('printf_find_match','1.0','end')
        if hasattr(self,'printf_find_status'):
            self.printf_find_status.set(note or '仅查找当前显示内容（最近24万字符）；Enter 下一处，Shift+Enter 上一处。')
    def _printf_focus_search(self,event=None):
        self.printf_find_entry.focus_set();self.printf_find_entry.selection_range(0,'end');return 'break'
    def _printf_find_key(self,direction):
        self._printf_find(direction);return 'break'
    def _printf_find(self,direction=1):
        """Literal Tk search over bounded visible text; never touch replay/control."""
        query=self.printf_find_query.get()
        if not query:
            self._printf_search_reset('请输入搜索关键词；只查找当前显示内容。');return None
        widget=self.printf_text;key=(query,bool(self.printf_find_case.get()))
        ranges=widget.tag_ranges('printf_find_match') if key==self.printf_find_last else ()
        start=str(ranges[1] if direction>0 else ranges[0]) if ranges else ('1.0' if direction>0 else 'end-1c')
        length=tk.IntVar(master=self,value=0)
        options={'backwards':direction<0,'nocase':not key[1],'regexp':False,'count':length}
        found=widget.search(query,start,stopindex='end' if direction>0 else '1.0',**options)
        wrapped=False
        if not found:
            found=widget.search(query,'1.0' if direction>0 else 'end-1c',stopindex=start,**options)
            wrapped=bool(found)
        widget.tag_remove('printf_find_match','1.0','end');self.printf_find_last=key
        if not found:
            self.printf_find_status.set('当前显示内容中未找到关键词；不代表完整日志中没有。');return None
        end=widget.index(f'{found}+{length.get()}c')
        widget.tag_add('printf_find_match',found,end);widget.see(found)
        self.printf_follow.set(False)
        row,column=map(int,found.split('.'))
        self.printf_find_status.set(f'窗口搜索：第{row}行，第{column+1}列'+(' · 已循环到'+('开头' if direction>0 else '末尾') if wrapped else '')+' · 已暂停自动滚动，日志仍持续采集。')
        return found
    def _printf_show(self):self.debug_notebook.select(self.printf_page)
    def _printf_start(self,root):
        self.printf_root=Path(root);self.printf_scan_at=0;self.printf_tail=None;self.printf_files=[]
        self.printf_path.set('');self.printf_file_box.configure(values=());self.printf_follow_case.set(True);self._printf_clear()
        self.printf_status.set('等待当前ASC创建算法printf.log；未执行到printf时文件可以为空。')
    def _printf_attach_record(self,trace_path):
        """Associate recorded stdout, never run C or fetch current-DLL values."""
        root=Path(trace_path).resolve().parent
        self._printf_start(root)
        companion=root/PRINTF_FILENAME
        if companion.is_file():
            self.printf_files=[str(companion)];self.printf_file_box.configure(values=self.printf_files)
            self._printf_choose(companion)
            return True
        self.printf_status.set('当前历史记录没有配套的算法printf.log；旧记录不会重新执行C代码。需要新打印时请同步构建后重新执行ASC。')
        return False
    def _printf_choose(self,path,manual=False):
        if not path:return
        if manual:self.printf_follow_case.set(False)
        mode={'自动':'auto','UTF-8':'utf-8','GB18030':'gb18030'}[self.printf_encoding.get()]
        self.printf_tail=PrintfTail(path,mode);self.printf_path.set(str(path));self._printf_clear();self._printf_poll(read_only=True)
    def _printf_open(self):
        path=filedialog.askopenfilename(parent=self,title='打开算法printf日志',filetypes=[('算法输出','*.log *.txt'),('所有文件','*.*')])
        if path:
            self.printf_files=list(dict.fromkeys([*self.printf_files,path]));self.printf_file_box.configure(values=self.printf_files)
            self._printf_choose(path,manual=True)
    def _printf_clear(self):
        self.printf_text.configure(state='normal');self.printf_text.delete('1.0','end');self.printf_text.configure(state='disabled')
        self._printf_search_reset()
    def _printf_copy(self):
        text=self.printf_text.get('1.0','end-1c');self.clipboard_clear();self.clipboard_append(text)
    def _printf_save(self):
        source=self.printf_path.get()
        if not source or not Path(source).is_file():
            messagebox.showinfo('尚无printf日志','请先执行ASC，或打开已有的算法printf.log。',parent=self);return
        target=filedialog.asksaveasfilename(parent=self,title='保存完整printf原始日志',initialfile=Path(source).name,defaultextension='.log',filetypes=[('日志','*.log')])
        if not target:return
        if Path(target).resolve()==Path(source).resolve():return
        try:shutil.copyfile(source,target)
        except OSError as error:messagebox.showerror('保存失败',str(error),parent=self)
    def _printf_poll(self,read_only=False):
        if not hasattr(self,'printf_tail'):return
        now=time.monotonic()
        if not read_only and self.printf_root and now>=self.printf_scan_at:
            self.printf_scan_at=now+0.8
            try:
                found=sorted([p for p in [self.printf_root/PRINTF_FILENAME,*self.printf_root.glob('*/'+PRINTF_FILENAME)] if p.is_file()],key=lambda p:(p.stat().st_mtime_ns,str(p)))
            except OSError:found=[]
            paths=[str(p) for p in found]
            if paths:
                self.printf_files=list(dict.fromkeys([*self.printf_files,*paths]));self.printf_file_box.configure(values=self.printf_files)
                if self.printf_follow_case.get() and (self.printf_tail is None or self.printf_tail.path!=found[-1]):
                    self._printf_choose(found[-1]);return
        tail=self.printf_tail
        if tail is None:return
        final=self.process is None
        text=tail.read(final=final)
        if text:
            self.printf_text.mark_set('printf_view_anchor','@0,0');self.printf_text.mark_gravity('printf_view_anchor','left')
            self.printf_text.configure(state='normal');self.printf_text.insert('end',text)
            count=int(self.printf_text.count('1.0','end-1c','chars')[0])
            if count>MAX_VISIBLE_CHARS:
                self.printf_text.delete('1.0',f'1.0+{count-MAX_VISIBLE_CHARS}c')
                if self.printf_find_last:self._printf_search_reset('较早内容已滚出显示范围，请重新查找；完整日志仍保存在磁盘。')
            self.printf_text.configure(state='disabled')
            if self.printf_follow.get():self.printf_text.see('end')
            else:self.printf_text.yview('printf_view_anchor')
            self.printf_text.mark_unset('printf_view_anchor')
        self.printf_status.set(f'{"实时捕获" if not final else "日志读取"} · 已读 {tail.offset:,} 字节 · {tail.effective_encoding} · {tail.path}'+(' · 暂无printf输出' if tail.offset==0 else '')+' · 窗口仅保留最近24万字符，保存完整日志不受此限制')
