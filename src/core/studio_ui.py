# -*- coding: utf-8 -*-
"""Studio presentation and recorded-trace playback; never writes algorithm sources."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/studio_ui.py
import math
import os
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import app_identity as ident
from trace_store import TraceReader
from control_channel import condition_matches
from ui_theme import (BG, PANEL, PANEL_ALT, FG, MUTED, EDGE, GRID, ACCENT,
                      ACCENT_HOVER, ACCENT_PRESSED, SELECT_BG, DISABLED_BG,
                      DISABLED_FG, COLORS)

# 仅控制诊断界面的时间定位/显示刷新，不改变算法20 ms任务节拍。
DEBUG_UI_REFRESH_MS = 1

class StudioMixin:
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _studio_style。
    def _studio_style(self):
        self.configure(bg=BG)
        style=ttk.Style(self);style.theme_use('clam')
        style.configure('.',font=('Microsoft YaHei UI',10),background=BG,foreground=FG)
        for name in ('TFrame','Debug.TFrame'):style.configure(name,background=BG)
        for name in ('TLabelframe','Card.TLabelframe'):
            style.configure(name,background=BG,bordercolor=EDGE,relief='solid')
            style.configure(name+'.Label',background=BG,foreground=FG,font=('Microsoft YaHei UI',10,'bold'))
        for name in ('TButton','Debug.TButton'):
            style.configure(name,background=PANEL,foreground=FG,bordercolor=EDGE,padding=(10,6))
            style.map(name,background=[('disabled',DISABLED_BG),('pressed',SELECT_BG),('active',PANEL_ALT)],foreground=[('disabled',DISABLED_FG)])
        for name in ('Primary.TButton','Debug.Primary.TButton'):
            style.configure(name,background=ACCENT,foreground=PANEL,padding=(12,7),font=('Microsoft YaHei UI',10,'bold'))
            style.map(name,background=[('disabled',DISABLED_BG),('pressed',ACCENT_PRESSED),('active',ACCENT_HOVER)],foreground=[('disabled',DISABLED_FG)])
        for name in ('Debug.Nav.TButton','Studio.Nav.TButton'):
            style.configure(name,background=PANEL,foreground=MUTED,anchor='w',padding=(13,12),borderwidth=0)
            style.map(name,background=[('pressed',SELECT_BG),('active',PANEL_ALT)],foreground=[('active',FG)])
        style.configure('Studio.Selected.TButton',background=SELECT_BG,foreground=ACCENT,anchor='w',padding=(13,12),borderwidth=0)
        style.map('Studio.Selected.TButton',background=[('pressed',SELECT_BG),('active',SELECT_BG)],foreground=[('active',ACCENT)])
        for name in ('TEntry','TCombobox','Debug.TCombobox','TSpinbox'):
            style.configure(name,fieldbackground=PANEL,background=PANEL_ALT,foreground=FG,insertcolor=FG,arrowcolor=MUTED,bordercolor=EDGE,selectbackground=ACCENT,selectforeground=PANEL)
            style.map(name,fieldbackground=[('disabled',DISABLED_BG),('readonly',PANEL)],foreground=[('disabled',DISABLED_FG),('readonly',FG)],bordercolor=[('focus',ACCENT)])
        for name in ('TCheckbutton','TRadiobutton'):
            style.configure(name,background=BG,foreground=FG,indicatorbackground=PANEL,indicatorforeground=ACCENT)
            style.map(name,background=[('active',PANEL_ALT)],foreground=[('disabled',DISABLED_FG)])
        for name in ('Treeview','Debug.Treeview'):
            style.configure(name,background=PANEL,fieldbackground=PANEL,foreground=FG,bordercolor=EDGE,rowheight=29)
            style.configure(name+'.Heading',background=PANEL_ALT,foreground=FG,font=('Microsoft YaHei UI',9,'bold'))
            style.map(name,background=[('selected',SELECT_BG)],foreground=[('selected',FG)])
            style.map(name+'.Heading',background=[('active',SELECT_BG)])
        style.configure('TNotebook',background=BG,borderwidth=0)
        style.configure('TNotebook.Tab', background=PANEL_ALT, foreground=MUTED, padding=(10, 6))
        style.map('TNotebook.Tab', background=[('selected',PANEL)], foreground=[('selected',ACCENT)])
        style.layout('Studio.TNotebook.Tab',[])
        style.configure('Studio.TNotebook',background=BG,borderwidth=0)
        style.configure('Debug.Small.TButton',background=PANEL,foreground=FG,padding=(5,3),font=('Microsoft YaHei UI',9))
        style.map('Debug.Small.TButton',background=[('disabled',DISABLED_BG),('pressed',SELECT_BG),('active',PANEL_ALT)])
        style.configure('Horizontal.TProgressbar',background=ACCENT,troughcolor=PANEL_ALT,bordercolor=EDGE)
        style.configure('Horizontal.TScale',background=BG,troughcolor=EDGE)
        for name in ('Debug.TCheckbutton',):
            style.configure(name,background=BG,foreground=FG,indicatorbackground=PANEL,indicatorforeground=ACCENT)
            style.map(name,background=[('active',PANEL_ALT)],foreground=[('disabled',DISABLED_FG)])
        style.configure('TPanedwindow',background=BG,sashwidth=8)
        for name in ('Vertical.TScrollbar','Horizontal.TScrollbar'):
            style.configure(name,background=PANEL_ALT,troughcolor=BG,bordercolor=EDGE,arrowcolor=MUTED)
            style.map(name,background=[('pressed',EDGE),('active',EDGE)])
        style.configure('Brand.Logo.TLabel',background=ACCENT,foreground=PANEL,font=('Segoe UI',11,'bold'),padding=(7,3))
        style.configure('Brand.Chip.TLabel',background=SELECT_BG,foreground=ACCENT,font=('Microsoft YaHei UI',9,'bold'),padding=(9,2))
        style.configure('Nav.Group.TLabel',background=PANEL,foreground=MUTED,font=('Microsoft YaHei UI',9))
        for name in ('Nav.Row.TFrame','Nav.Bar.TFrame'):style.configure(name,background=PANEL)
        style.configure('Nav.RowSelected.TFrame',background=SELECT_BG)
        style.configure('Nav.SelectedBar.TFrame',background=ACCENT)
        self.option_add('*TCombobox*Listbox.background',PANEL)
        self.option_add('*TCombobox*Listbox.foreground',FG)
        self.option_add('*TCombobox*Listbox.selectBackground',ACCENT)
        self.option_add('*TCombobox*Listbox.selectForeground',PANEL)

    # 阙华庭（Quehuating）维护核对点，关联实现 _studio_scroll_page。
    def _studio_scroll_page(self,parent,padding):
        tab=ttk.Frame(parent)
        canvas=tk.Canvas(tab,bg=BG,highlightthickness=0)
        bar=ttk.Scrollbar(tab,orient='vertical',command=canvas.yview)
        bar.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True)
        canvas.configure(yscrollcommand=bar.set)
        content=ttk.Frame(canvas,padding=padding)
        window=canvas.create_window(0,0,window=content,anchor='nw')
        content.bind('<Configure>',lambda event:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda event:canvas.itemconfigure(window,width=event.width))
        return content,tab

    # 来源比对定位到 _studio_shell，项目维护署名为阙华庭（Quehuating）。
    def _studio_shell(self):
        top=tk.Frame(self,bg=PANEL,height=56);top.pack(fill='x');top.pack_propagate(False)
        ttk.Label(top,text='Z',style='Brand.Logo.TLabel').pack(side='left',padx=(20,10),pady=12)
        tk.Label(top,text=ident.APP_BRAND,bg=PANEL,fg=FG,font=('Segoe UI',15,'bold')).pack(side='left')
        tk.Label(top,text='Simulation Studio',bg=PANEL,fg=MUTED,font=('Segoe UI',11)).pack(side='left',padx=(9,0))
        self.studio_version_chip=ttk.Label(top,text='',style='Brand.Chip.TLabel');self.studio_version_chip.pack(side='left',padx=14)
        try:
            from sim_app import APP_VERSION
            self.studio_version_chip.configure(text='V'+APP_VERSION)
        except Exception:pass
        tk.Label(top,text=ident.AUTHOR_COMPACT,bg=PANEL,fg=ACCENT,font=('Microsoft YaHei UI',9,'bold')).pack(side='right',padx=(0,18))
        tk.Label(top,text='离线算法调试  /  只读源码同步',bg=PANEL,fg=MUTED).pack(side='right',padx=(0,14))
        status=tk.Frame(self,bg=BG);status.pack(fill='x')
        tk.Label(status,textvariable=self.version_text,bg=BG,fg=MUTED,anchor='w').pack(fill='x',padx=23,pady=6)
        body=tk.Frame(self,bg=BG);body.pack(fill='both',expand=True)
        nav=tk.Frame(body,bg=PANEL,width=198);nav.pack(side='left',fill='y');nav.pack_propagate(False)
        nav_footer=tk.Frame(nav,bg=PANEL);nav_footer.pack(side='bottom',fill='x')
        for label,callback in (('保存工作区',self._save_workspace),('加载工作区',self._load_workspace)):
            ttk.Button(nav_footer,text=label,style='Studio.Nav.TButton',command=callback).pack(fill='x',padx=7,pady=2)
        tk.Label(nav_footer,text='正式算法源文件\n未经确认不修改',bg=PANEL,fg=MUTED,justify='left').pack(anchor='w',padx=16,pady=(10,6))
        tk.Label(nav_footer,text=ident.COPYRIGHT_SHORT,bg=PANEL,fg=MUTED,justify='left',font=('Microsoft YaHei UI',8)).pack(anchor='w',padx=16)
        tk.Label(nav_footer,text=f'{ident.AUTHOR_PINYIN} · {ident.AUTHOR_EN}',bg=PANEL,fg=MUTED,justify='left',font=('Microsoft YaHei UI',8)).pack(anchor='w',padx=16,pady=(0,10))
        nav_list=tk.Frame(nav,bg=PANEL);nav_list.pack(fill='both',expand=True)
        nav_scroll=ttk.Scrollbar(nav_list,orient='vertical');nav_scroll.pack(side='right',fill='y')
        self.studio_nav_canvas=tk.Canvas(nav_list,bg=PANEL,highlightthickness=0,width=180,yscrollcommand=nav_scroll.set)
        self.studio_nav_canvas.pack(side='left',fill='both',expand=True);nav_scroll.configure(command=self.studio_nav_canvas.yview)
        nav_items=tk.Frame(self.studio_nav_canvas,bg=PANEL)
        nav_window=self.studio_nav_canvas.create_window(0,0,window=nav_items,anchor='nw')
        nav_items.bind('<Configure>',lambda event:self.studio_nav_canvas.configure(scrollregion=self.studio_nav_canvas.bbox('all')))
        self.studio_nav_canvas.bind('<Configure>',lambda event:self.studio_nav_canvas.itemconfigure(nav_window,width=event.width))
        # 来源比对定位到 scroll_nav，项目维护署名为阙华庭（Quehuating）。
        def scroll_nav(event):
            if event.delta:self.studio_nav_canvas.yview_scroll(-1 if event.delta>0 else 1,'units')
            return 'break'
        self.studio_nav_canvas.bind('<MouseWheel>',scroll_nav)
        notebook=ttk.Notebook(body,style='Studio.TNotebook');notebook.pack(side='left',fill='both',expand=True,padx=10,pady=(0,6))
        self.studio_nav_buttons=[];self.studio_nav_bars=[]
        names=('AI协作工作区','回灌任务','运行日志','变量 / 时间轴','功能覆盖与来源','工具链与配置','输出文件设置','障碍物 KPI','结果浏览','板载录制/回灌','Zone 区域编辑','探头距离提取','USS Log解析','生成A2L','SDW 参数计算','printf 输出','关于与版权')
        groups={0:'AI协作',1:'仿真调试',5:'配置与分析',9:'工程工具',16:'关于'}
        for i,name in enumerate(names):
            if i in groups:
                ttk.Label(nav_items,text=groups[i],style='Nav.Group.TLabel').pack(anchor='w',padx=16,pady=(9 if i else 2,3))
            icon=f'{i:02d}'
            row=ttk.Frame(nav_items,style='Nav.Row.TFrame');row.pack(fill='x',padx=7,pady=2)
            bar=ttk.Frame(row,style='Nav.Bar.TFrame',width=3);bar.pack(side='left',fill='y')
            button=ttk.Button(row,text=f'{icon}   {name}',style='Studio.Nav.TButton',command=lambda index=i:self._studio_nav(index))
            button.pack(side='left',fill='both',expand=True)
            for widget in (row,bar,button):widget.bind('<MouseWheel>',scroll_nav)
            self.studio_nav_buttons.append(button);self.studio_nav_bars.append((row,bar))
        footer=tk.Frame(self,bg=PANEL);footer.pack(side='bottom',fill='x',before=body)
        tk.Label(footer,textvariable=self.state,bg=PANEL,fg=ACCENT,anchor='w').pack(side='left',padx=18,pady=8)
        tk.Label(footer,textvariable=self.debug_time,bg=PANEL,fg=MUTED,font=('Consolas',10)).pack(side='right',padx=18)
        tk.Label(footer,text=ident.COPYRIGHT_SHORT,bg=PANEL,fg=MUTED,font=('Microsoft YaHei UI',8)).pack(side='right',padx=(0,16))
        self.debug_notebook=notebook
        notebook.bind('<<NotebookTabChanged>>',self._studio_selection)
        return notebook

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _studio_selection。
    def _studio_selection(self,event=None):
        """同步侧栏与当前页；按页签名称刷新结果，避免页面插入后序号错位。"""
        try:index=self.debug_notebook.index(self.debug_notebook.select())
        except tk.TclError:return
        for i,button in enumerate(self.studio_nav_buttons):
            selected=i==index
            button.configure(style='Studio.Selected.TButton' if selected else 'Studio.Nav.TButton')
            row,bar=self.studio_nav_bars[i]
            row.configure(style='Nav.RowSelected.TFrame' if selected else 'Nav.Row.TFrame')
            bar.configure(style='Nav.SelectedBar.TFrame' if selected else 'Nav.Bar.TFrame')
        if self.debug_notebook.tab(index,'text')=='结果浏览':self._studio_refresh_results()
        canvas=self.studio_nav_canvas;row=self.studio_nav_bars[index][0]
        top=row.winfo_y();bottom=top+row.winfo_height();view_top=canvas.canvasy(0)
        total=row.master.winfo_height();visible=canvas.winfo_height()
        if total>visible>1:
            if top<view_top:canvas.yview_moveto(max(0,top-4)/total)
            elif bottom>view_top+visible:canvas.yview_moveto((bottom-visible+4)/total)

    # 来源比对定位到 _about_layout，项目维护署名为阙华庭（Quehuating）。
    def _about_layout(self):
        """最后装配关于页，保证页签顺序与左侧导航序号一致（printf 页先于本页创建）。"""
        from about_page import AboutPage
        about=AboutPage(self.debug_notebook,studio=self)
        self.debug_notebook.add(about,text='关于与版权')
        self.about_page=about
        return about

    # 阙华庭（Quehuating）维护核对点，关联实现 _studio_nav。
    def _studio_nav(self,index):
        self.debug_notebook.select(index);self._studio_selection()

    # 阙华庭（Quehuating）维护核对点，关联实现 _studio_finish。
    def _studio_finish(self):
        self.history_playing=False;self.history_timer=None;self.history_ignore_until_false=False;self.history_ignore_all=False;self.history_hit=False
        self.debug_plot_cache=None;self.debug_plot_geometry=None;self.debug_last_hover=0
        self.debug_view_first_ms=None;self.debug_view_last_ms=None
        self.debug_measure_a_ms=None;self.debug_measure_b_ms=None;self.debug_measure_phase='A'
        self.debug_hover_ms=None;self.debug_live_bounds=None
        self.geometry(f'{min(1540,self.winfo_screenwidth()-60)}x{min(960,self.winfo_screenheight()-80)}')
        self.minsize(1160,760)
        results=ttk.Frame(self.debug_notebook,padding=18);self.debug_notebook.add(results,text='结果浏览')
        ttk.Label(results,text='回灌结果与可追溯产物',font=('Microsoft YaHei UI',15,'bold')).pack(anchor='w',pady=(0,8))
        ttk.Label(results,text='双击交互诊断记录可加载时间轴；其它文件由系统默认程序打开。未完成任务的 NewLog 仅是片段。').pack(anchor='w')
        actions=ttk.Frame(results);actions.pack(fill='x',pady=12)
        ttk.Button(actions,text='刷新结果',command=self._studio_refresh_results).pack(side='left')
        ttk.Button(actions,text='打开结果目录',command=self._open_result).pack(side='left',padx=8)
        self.studio_results=ttk.Treeview(results,columns=('file','size','path'),show='headings')
        for key,label,width in [('file','文件',320),('size','大小',100),('path','位置',650)]:self.studio_results.heading(key,text=label);self.studio_results.column(key,width=width)
        self.studio_results.pack(fill='both',expand=True);self.studio_results.bind('<Double-1>',self._studio_open_result)
        from engineering_ui import add_engineering_pages
        add_engineering_pages(self)
        # Native text widgets do not inherit ttk colors. Preserve semantic labels.
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 apply_text_theme。
        def apply_text_theme(widget):
            if isinstance(widget,(tk.Text,tk.Listbox)):
                widget.configure(bg=PANEL,fg=FG,selectbackground=ACCENT,
                                 selectforeground=PANEL,highlightbackground=EDGE,
                                 highlightcolor=ACCENT)
                if isinstance(widget,tk.Text):widget.configure(insertbackground=FG)
            for child in widget.winfo_children():apply_text_theme(child)
        apply_text_theme(self)
        self._studio_selection()

    # 来源比对定位到 _studio_refresh_results，项目维护署名为阙华庭（Quehuating）。
    def _studio_refresh_results(self):
        if not hasattr(self,'studio_results'):return
        self.studio_results.delete(*self.studio_results.get_children())
        root=self.last_output
        if not root or not Path(root).is_dir():return
        for path in sorted(Path(root).rglob('*')):
            if path.is_file() and path.suffix.lower() in ('.json','.asc','.sqlite3','.xlsx','.svg','.csv','.log'):
                self.studio_results.insert('', 'end',values=(path.name,f'{path.stat().st_size/1024:.1f} KB',str(path)))
    # 来源比对定位到 _studio_open_result，项目维护署名为阙华庭（Quehuating）。
    def _studio_open_result(self,event=None):
        """打开选中产物；实时任务期间禁止切换记录，保持显示与控制对象一致。"""
        selected=self.studio_results.selection()
        if not selected:return
        path=Path(self.studio_results.item(selected[0],'values')[2])
        if path.suffix=='.sqlite3':
            if self.process is not None:
                self.debug_status.set('请先停止当前任务，再加载其他历史记录');return
            self.debug_control_path=None;self._attach_debug_trace(path,select=True)
        elif path.is_file():os.startfile(str(path))

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_view_window。
    def _debug_view_window(self,bounds):
        """返回当前曲线视窗；缩放只改变曲线视图，不改变播放游标。"""
        data_first=bounds.get('first_ms') or 0
        data_last=bounds.get('last_ms') if bounds.get('last_ms') is not None else data_first
        if data_last <= data_first:
            return data_first,data_last
        if self.debug_view_first_ms is None or self.debug_view_last_ms is None:
            return data_first,data_last
        first=max(data_first,min(int(self.debug_view_first_ms),data_last))
        last=max(first,min(int(self.debug_view_last_ms),data_last))
        if last <= first:
            return data_first,data_last
        return first,last

    # 来源比对定位到 _debug_plot_stamp，项目维护署名为阙华庭（Quehuating）。
    def _debug_plot_stamp(self,x):
        if not self.debug_plot_geometry:
            return None
        first,last,left,right,_=self.debug_plot_geometry
        if last <= first:
            return int(first)
        ratio=max(0.0,min(1.0,(float(x)-left)/max(1.0,right-left)))
        return int(round(first+(last-first)*ratio))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _render_debug_curves。
    def _render_debug_curves(self,reader,bounds,definitions):
        canvas=self.debug_canvas
        if canvas is None:return
        width=max(200,canvas.winfo_width());height=max(4,canvas.winfo_height())
        self.debug_bounds=bounds
        first,last=self._debug_view_window(bounds)
        keys=[key for key in self.debug_curve_keys if key in definitions][:4]
        cache=(str(self.debug_trace_path),bounds['frames'],bounds.get('last_ms'),tuple(keys),first,last,width,height)
        self.debug_plot_geometry=(first,last,62,width-18,height)
        if self.debug_plot_cache!=cache:
            canvas.delete('all');self.debug_curve_points=[];self._debug_measure_marks=None
            recorded=[key for key in keys if key in reader.key_indexes]
            rows=reader.curve(recorded,first,last,max_points=4000) if recorded else []
            edge=reader.at(first,keys=recorded) if recorded else None
            if edge and (not rows or rows[0][0]>first):rows.insert(0,(first,[edge['values'].get(k) for k in recorded]))
            if rows and rows[-1][0]<last:rows.append((last,rows[-1][1]))
            positions={key:index for index,key in enumerate(recorded)}
            tracks=[(stamp,[row[positions[key]] if key in positions else None for key in keys])
                    for stamp,row in rows]
            if not keys:canvas.create_text(width/2,height/2,text='请选择变量并点击“更新曲线”',fill=MUTED)
            for index in range(4):
                top=index*height/4;bottom=(index+1)*height/4
                canvas.create_rectangle(0,top,width,bottom,fill=PANEL if index%2==0 else BG,outline=EDGE,tags='track')
                if index>=len(keys):canvas.create_text(14,top+15,anchor='w',text=f'轨道 {index+1}  /  未选择变量',fill=MUTED);continue
                key=keys[index];color=COLORS[index];definition=definitions[key]
                numeric=[row[index] for _,row in tracks if isinstance(row[index],(int,float)) and math.isfinite(row[index])]
                low=min(numeric) if numeric else 0;high=max(numeric) if numeric else 1
                if low==high:
                    padding=1 if isinstance(low,int) else max(.5,abs(low)*1e-6)
                    low-=padding;high+=padding
                track_height=bottom-top
                ytop=top+min(34,track_height*.40);ybottom=bottom-min(21,track_height*.24)
                canvas.create_text(12,top+14,anchor='w',text=f'{index+1}  {self._variable_display(key,definition)}'+(' · 未采集' if key not in positions else ''),fill=color,font=('Microsoft YaHei UI',9,'bold'),width=max(100,width-200))
                for value,y in ((high,ytop),(low,ybottom)):
                    canvas.create_text(54,y,anchor='e',text=str(value) if isinstance(value,int) else f'{value:g}',fill=MUTED,font=('Consolas',8))
                    canvas.create_line(62,y,width-18,y,fill=GRID,dash=(2,4))
                coords=[];last_y=None
                # 来源比对定位到 draw_segment，项目维护署名为阙华庭（Quehuating）。
                def draw_segment():
                    if len(coords)>=4:canvas.create_line(*coords,fill=color,width=1.7,tags='curve')
                    elif len(coords)==2:canvas.create_oval(coords[0]-2,coords[1]-2,coords[0]+2,coords[1]+2,fill=color,outline=color)
                for stamp,row in tracks:
                    value=row[index]
                    if not isinstance(value,(int,float)) or not math.isfinite(value):draw_segment();coords=[];last_y=None;continue
                    x=62+(width-80)*(stamp-first)/(last-first) if last>first else 62
                    y=ybottom-(ybottom-ytop)*(value-low)/(high-low)
                    if definition.kind in ('flag','enum') and last_y is not None:coords.extend((x,last_y))
                    coords.extend((x,y));last_y=y
                    self.debug_curve_points.append(dict(x=x,y=y,time_ms=stamp,value=value,key=key,color=color))
                draw_segment()
                canvas.create_text(62,bottom-8,anchor='w',text=f'{first/1000:.3f}s',fill=MUTED,font=('Consolas',8))
                canvas.create_text(width-18,bottom-8,anchor='e',text=f'{last/1000:.3f}s',fill=MUTED,font=('Consolas',8))
            self.debug_plot_cache=cache
        sample=reader.at(self.debug_cursor_ms,keys=keys)
        self._studio_draw_cursor(sample,definitions,reader)

    # 阙华庭（Quehuating）维护核对点，关联实现 _studio_draw_cursor。
    def _studio_draw_cursor(self,sample,definitions,reader=None):
        if not self.debug_plot_geometry:return
        first,last,left,right,height=self.debug_plot_geometry;canvas=self.debug_canvas
        stamp=self.debug_cursor_ms
        canvas.delete('cursor');canvas.delete('cursor_value')
        if first <= stamp <= last:
            x=left+(right-left)*(stamp-first)/(last-first) if last>first else left
            canvas.create_line(x,0,x,height,fill=MUTED,dash=(3,3),tags='cursor')
        parts=[f'播放游标 {stamp} ms']
        for i,key in enumerate(self.debug_curve_keys[:4]):
            value=(sample or {}).get('values',{}).get(key);unit=getattr(definitions.get(key),'unit','')
            text='—' if value is None else f'{value:g}' if isinstance(value,float) else str(value)
            values=(sample or {}).get('values',{})
            if hasattr(values,'display'):
                native_display=values.display(key)
                if native_display is not None:text=native_display
            if first <= stamp <= last:
                canvas.create_text(right-4,i*height/4+14,anchor='e',text=f'{text} {unit}',fill=COLORS[i],font=('Consolas',10,'bold'),tags='cursor_value')
            label=self._friendly_variable_label(key,definitions.get(key))
            if len(label)>34:label=label[:16]+'…'+label[-16:]
            parts.append(f'{label}={text}{unit}')
        if self.debug_hover_ms is None:
            self.debug_hover_text.set('  |  '.join(parts))
        if reader is not None:self._studio_draw_measurement(reader,definitions)

    # 来源比对定位到 _studio_draw_measurement，项目维护署名为阙华庭（Quehuating）。
    def _studio_draw_measurement(self,reader,definitions):
        canvas=self.debug_canvas
        if canvas is None or not self.debug_plot_geometry:return
        first,last,left,right,height=self.debug_plot_geometry
        marks=(self.debug_plot_geometry,self.debug_measure_a_ms,self.debug_measure_b_ms)
        if marks!=getattr(self,'_debug_measure_marks',None):
            canvas.delete('measure_cursor');canvas.delete('measure_label')
            for stamp,label,color in ((self.debug_measure_a_ms,'A',ACCENT),(self.debug_measure_b_ms,'B','#D04A4A')):
                if stamp is None or not(first<=stamp<=last):continue
                x=left+(right-left)*(stamp-first)/(last-first) if last>first else left
                canvas.create_line(x,0,x,height,fill=color,dash=(5,2),width=2,tags='measure_cursor')
                canvas.create_text(x+(-5 if x>right-95 else 5),5,anchor='ne' if x>right-95 else 'nw',text=f'{label} {stamp} ms',fill=color,font=('Consolas',9,'bold'),tags='measure_label')
            self._debug_measure_marks=marks
        keys=tuple(self.debug_curve_keys[:4]);cache=(str(self.debug_trace_path),keys,self.debug_measure_a_ms,self.debug_measure_b_ms)
        if cache==getattr(self,'_debug_measure_cache',None):return
        self._debug_measure_cache=cache;self.debug_measure_rows=[];self.debug_measure_sample_times=(None,None)
        if self.debug_measure_a_ms is None:
            self.debug_measure_text.set('点击曲线：A起点 → B终点 → 重新选A；滚轮缩放，Shift+滚轮平移。悬浮不改变播放位置。')
        elif self.debug_measure_b_ms is None:
            self.debug_measure_text.set(f'A={self.debug_measure_a_ms} ms · 下一次点击设置 B 终点；播放游标不变。')
        else:
            a=reader.at(self.debug_measure_a_ms,keys=keys);b=reader.at(self.debug_measure_b_ms,keys=keys)
            av=(a or {}).get('values',{});bv=(b or {}).get('values',{})
            dt=self.debug_measure_b_ms-self.debug_measure_a_ms
            parts=[f'A={self.debug_measure_a_ms} ms / B={self.debug_measure_b_ms} ms · Δt={dt} ms']
            self.debug_measure_sample_times=((a or {}).get('time_ms'),(b or {}).get('time_ms'))
            for i,key in enumerate(keys):
                definition=definitions.get(key);unit=getattr(definition,'unit','');va=av.get(key);vb=bv.get(key)
                numeric=all(isinstance(v,(int,float)) and math.isfinite(v) for v in (va,vb)) and getattr(definition,'kind','') not in ('pointer','struct','array')
                dy=vb-va if numeric else None;rate=dy*1000/dt if dy is not None and dt else None
                # 来源比对定位到 fmt，项目维护署名为阙华庭（Quehuating）。
                def fmt(value):return '—' if value is None else f'{value:g}' if isinstance(value,float) else str(value)
                self.debug_measure_rows.append((self._variable_display(key,definition),fmt(va),fmt(vb),fmt(dy),unit,fmt(rate),(unit+'/' if unit else '')+'s'))
                parts.append(f'Δy{i+1}={fmt(dy)}{unit}')
            self.debug_measure_text.set(' · '.join(parts))
        self._debug_measure_refresh_window()

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_measure_clear。
    def _debug_measure_clear(self):
        self.debug_measure_a_ms=None;self.debug_measure_b_ms=None;self.debug_measure_phase='A'
        self._debug_measure_cache=None;self._debug_measure_marks=None
        if self.debug_trace_path:
            with self._debug_reader() as reader:self._studio_draw_measurement(reader,self.debug_definitions)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_measure_details。
    def _debug_measure_details(self):
        window=getattr(self,'debug_measure_window',None)
        if window is not None and window.winfo_exists():window.lift();return
        window=tk.Toplevel(self);self.debug_measure_window=window
        window.title('A/B游标 · 四曲线测量明细');window.geometry('1060x300');window.minsize(760,260)
        self.debug_measure_detail_title=tk.StringVar(window)
        ttk.Label(window,textvariable=self.debug_measure_detail_title,wraplength=1000).pack(fill='x',padx=12,pady=10)
        frame=ttk.Frame(window);frame.pack(fill='both',expand=True,padx=12,pady=4)
        columns=('variable','a','b','dy','unit','rate','rateunit')
        tree=ttk.Treeview(frame,columns=columns,show='headings',height=4);self.debug_measure_detail_tree=tree
        for key,title,width in zip(columns,('变量','A值','B值','Δy = B−A','单位','Δy/Δt','变化率单位'),(420,90,90,100,70,100,80)):
            tree.heading(key,text=title);tree.column(key,width=width,minwidth=60,stretch=key=='variable')
        bar=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview);tree.configure(xscrollcommand=bar.set)
        tree.pack(fill='both',expand=True);bar.pack(fill='x')
        ttk.Label(window,text='数值取游标之前最近的真实样本；不插值、不补采样。Δy仅对同一变量计算；变化率按游标Δt，Δt=0时不计算。').pack(fill='x',padx=12,pady=8)
        self._debug_measure_refresh_window()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_measure_refresh_window。
    def _debug_measure_refresh_window(self):
        window=getattr(self,'debug_measure_window',None)
        if window is None or not window.winfo_exists():return
        stamps=getattr(self,'debug_measure_sample_times',(None,None))
        self.debug_measure_detail_title.set(self.debug_measure_text.get()+f'\n实际样本：A={stamps[0]} ms / B={stamps[1]} ms（没有未来值/插值）')
        tree=self.debug_measure_detail_tree;tree.delete(*tree.get_children())
        for row in getattr(self,'debug_measure_rows',[]):tree.insert('','end',values=row)

    # 来源比对定位到 _studio_cursor，项目维护署名为阙华庭（Quehuating）。
    def _studio_cursor(self,stamp):
        if not self.debug_trace_path:return
        with self._debug_reader() as reader:
            bounds=getattr(self,'debug_bounds',None) or reader.bounds()
            if not bounds['frames']:return
            stamp=max(bounds['first_ms'],min(int(float(stamp)),bounds['last_ms']))
            row=reader.connection.execute('SELECT seq,time_ms FROM samples WHERE time_ms<=? ORDER BY time_ms DESC LIMIT 1',(stamp,)).fetchone()
            if row is None:return
            cache_key=(str(self.debug_trace_path),row[0])
            if cache_key!=getattr(self,'_debug_present_key',None):
                self._debug_present_sample=reader.at(stamp)
                self._debug_present_key=cache_key
                self._render_debug_rows(self._debug_present_sample,self.debug_definitions)
            sample=self._debug_present_sample
            self.debug_cursor_ms=stamp;self.debug_refreshing=True
            try:self.debug_scale.set(stamp)
            finally:self.debug_refreshing=False
            self.debug_time.set(self._debug_time_caption(stamp,sample))
            if hasattr(self,'debug_exact_ms'):self.debug_exact_ms.set(str(stamp))
            self._studio_draw_cursor(sample,self.debug_definitions,reader)

    # 来源比对定位到 _debug_time_caption，项目维护署名为阙华庭（Quehuating）。
    def _debug_time_caption(self,stamp,sample):
        if not sample:return '时间：—'
        extra=f' · 样本 {sample["time_ms"]} ms' if int(stamp)!=sample['time_ms'] else ''
        return f'时间：{int(stamp)} ms{extra} / 第{sample["seq"]+1}帧'

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_curve_motion。
    def _debug_curve_motion(self,event):
        if not self.debug_plot_geometry:return
        now=time.monotonic()
        if now-self.debug_last_hover<DEBUG_UI_REFRESH_MS/1000:return
        self.debug_last_hover=now
        stamp=self._debug_plot_stamp(event.x)
        if stamp is None:return
        self.debug_hover_ms=stamp
        try:
            with self._debug_reader() as reader:
                sample=reader.at(stamp,keys=self.debug_curve_keys[:4])
                values=(sample or {}).get('values',{})
                parts=[f'悬浮读数 {stamp} ms（不改变播放游标）']
                for key in self.debug_curve_keys[:4]:
                    value=values.get(key);unit=getattr(self.debug_definitions.get(key),'unit','')
                    text='—' if value is None else f'{value:g}' if isinstance(value,float) else str(value)
                    if hasattr(values,'display') and values.display(key) is not None:text=values.display(key)
                    parts.append(f'{self._friendly_variable_label(key,self.debug_definitions.get(key))}={text}{unit}')
                self.debug_hover_text.set('  |  '.join(parts))
        except (OSError,ValueError,KeyError):
            return
        canvas=self.debug_canvas;canvas.delete('hover_cursor')
        first,last,left,right,height=self.debug_plot_geometry
        if first <= stamp <= last:
            x=left+(right-left)*(stamp-first)/(last-first) if last>first else left
            canvas.create_line(x,0,x,height,fill=ACCENT_HOVER,dash=(2,3),tags='hover_cursor')

    # 来源比对定位到 _debug_curve_leave，项目维护署名为阙华庭（Quehuating）。
    def _debug_curve_leave(self,event):
        self.debug_hover_ms=None
        if self.debug_canvas is not None:self.debug_canvas.delete('hover_cursor')
        self.debug_hover_text.set('悬浮已离开；播放游标和A/B测量游标保持不变。')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_curve_click。
    def _debug_curve_click(self,event):
        if not self.debug_trace_path or not self.debug_plot_geometry:return 'break'
        _,_,left,right,height=self.debug_plot_geometry
        if not(left<=event.x<=right and 0<=getattr(event,'y',0)<=height):return 'break'
        stamp=self._debug_plot_stamp(event.x)
        if self.debug_measure_a_ms is None or self.debug_measure_b_ms is not None:
            self.debug_measure_a_ms=stamp;self.debug_measure_b_ms=None;self.debug_measure_phase='B'
        else:self.debug_measure_b_ms=stamp;self.debug_measure_phase='A'
        with self._debug_reader() as reader:self._studio_draw_measurement(reader,self.debug_definitions)
        return 'break'

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_curve_zoom_event。
    def _debug_curve_zoom_event(self,event,zoom_in):
        return self._debug_curve_zoom(0.5 if zoom_in else 2.0,self._debug_plot_stamp(event.x))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_curve_wheel。
    def _debug_curve_wheel(self,event):
        delta=getattr(event,'delta',0)
        if delta:
            if getattr(event,'state',0)&0x1:self._debug_curve_pan(-.2 if delta>0 else .2)
            else:self._debug_curve_zoom(0.5 if delta>0 else 2.0,self._debug_plot_stamp(event.x))
        return 'break'

    # 来源比对定位到 _debug_curve_zoom，项目维护署名为阙华庭（Quehuating）。
    def _debug_curve_zoom(self,factor,stamp=None):
        if not self.debug_trace_path:return 'break'
        try:
            with self._debug_reader() as reader:
                bounds=reader.bounds();data_first=bounds.get('first_ms') or 0;data_last=bounds.get('last_ms') if bounds.get('last_ms') is not None else data_first
                if data_last <= data_first:return 'break'
                first,last=self._debug_view_window(bounds)
                center=self.debug_cursor_ms if stamp is None else int(stamp)
                center=max(first,min(center,last))
                width=max(1,last-first)
                new_width=max(1,min(data_last-data_first,int(round(width*factor))))
                ratio=(center-first)/width if width else .5
                new_first=int(round(center-new_width*ratio));new_last=new_first+new_width
                if new_first<data_first:new_first=data_first;new_last=min(data_last,new_first+new_width)
                if new_last>data_last:new_last=data_last;new_first=max(data_first,new_last-new_width)
                if new_first==data_first and new_last==data_last:
                    self.debug_view_first_ms=None;self.debug_view_last_ms=None
                else:
                    self.debug_view_first_ms=new_first;self.debug_view_last_ms=new_last
            self.debug_plot_cache=None;self._debug_redraw_view()
        except (OSError,ValueError):pass
        return 'break'

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_curve_zoom_reset。
    def _debug_curve_zoom_reset(self):
        self.debug_view_first_ms=None;self.debug_view_last_ms=None;self.debug_plot_cache=None;self._debug_redraw_view()

    # 来源比对定位到 _debug_redraw_view，项目维护署名为阙华庭（Quehuating）。
    def _debug_redraw_view(self):
        if not self.debug_trace_path:return
        with self._debug_reader() as reader:self._render_debug_curves(reader,reader.bounds(),self.debug_definitions)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_curve_pan。
    def _debug_curve_pan(self,fraction):
        if not self.debug_trace_path:return 'break'
        with self._debug_reader() as reader:
            bounds=reader.bounds();first,last=self._debug_view_window(bounds);width=last-first
            if not width:return 'break'
            first=max(bounds['first_ms'],min(first+int(width*fraction),bounds['last_ms']-width))
            self.debug_view_first_ms=first;self.debug_view_last_ms=first+width
        self.debug_plot_cache=None;self._debug_redraw_view();return 'break'

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_curve_zoom_ab。
    def _debug_curve_zoom_ab(self):
        if self.debug_measure_a_ms is None or self.debug_measure_b_ms is None:return
        a,b=sorted((self.debug_measure_a_ms,self.debug_measure_b_ms))
        if a==b:return
        self.debug_view_first_ms=a;self.debug_view_last_ms=b;self.debug_plot_cache=None;self._debug_redraw_view()

    # 来源比对定位到 _history_command，项目维护署名为阙华庭（Quehuating）。
    def _history_command(self,command):
        if self.process is not None:
            self.debug_status.set('正在执行ASC，请使用暂停/继续/单步控制实时引擎；完成后再播放记录');return False
        if not self.debug_trace_path or not Path(self.debug_trace_path).is_file():
            self.debug_status.set('请先开始ASC回灌，或加载交互诊断记录.sqlite3后点击“播放记录”');return False
        self._debug_set_follow(False)
        if command in ('pause','stop'):
            self.history_playing=False;self.debug_control_state='paused' if command=='pause' else 'stopped'
            self._update_breakpoint_status({'state':self.debug_control_state,'condition':self._current_condition(False)})
            self.debug_status.set('记录回放已暂停；不会修改现有NewLog');return True
        with self._debug_reader() as reader:
            bounds=reader.bounds();self.history_bounds=bounds;self.debug_bounds=bounds
            if not bounds['frames']:self.debug_status.set('记录尚无样本');return False
            if command=='step':
                self.history_playing=False
                sample=next(reader.iter_samples(self.debug_cursor_ms+1),None)
                if sample:self._studio_cursor(sample['time_ms'])
                self.debug_control_state='paused';self._update_breakpoint_status({'state':'paused','condition':self._current_condition(False)});self.debug_status.set('记录单步：已前进一帧（只读，不重新执行算法）');return True
            if self.debug_cursor_ms>=bounds['last_ms']:self._studio_cursor(bounds['first_ms'])
        if self.history_hit:self.history_ignore_until_false=True
        if command in ('continue_ignore','run_all'):self.history_ignore_until_false=True
        self.history_ignore_all=command=='run_all';self.history_playing=True;self.debug_control_state='running';self.history_hit=False
        self.history_last_wall=time.monotonic();self.history_target=float(self.debug_cursor_ms)
        self._update_breakpoint_status({'state':'running','condition':self._current_condition(False)})
        self.debug_status.set('记录播放中 · 只读历史值 · 倍率 '+self.debug_speed.get())
        if self.history_timer is None:self.history_timer=self.after(DEBUG_UI_REFRESH_MS,self._history_tick)
        return True

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _history_tick。
    def _history_tick(self):
        self.history_timer=None
        if not self.history_playing or not self.winfo_exists():return
        now=time.monotonic();elapsed=now-self.history_last_wall;self.history_last_wall=now
        speed=self._speed_value();self.history_target+=elapsed*1000*(speed if speed else 100)
        condition=self._current_condition(False);hit=None
        with self._debug_reader() as reader:
            bounds=self.history_bounds;target=min(int(self.history_target+1e-7),bounds['last_ms'])
            # Test every real sample crossed, not only the screen-refresh frame.
            for sample in (reader.iter_samples(self.debug_cursor_ms+1,int(target),keys=[condition['key']]) if condition and not self.history_ignore_all else ()):
                matched=condition_matches(condition,sample['values'])
                if self.history_ignore_until_false and not matched:self.history_ignore_until_false=False
                if matched and not self.history_ignore_until_false and not self.history_ignore_all:hit=sample;target=sample['time_ms'];break
        self._studio_cursor(target)
        if hit:
            self.history_playing=False;self.history_hit=True;self.debug_control_state='condition_hit'
            self._update_breakpoint_status({'state':'condition_hit','condition':condition,'condition_hit':{'time_ms':hit['time_ms'],'variable':condition['key'],'value':hit['values'].get(condition['key'])}})
            self.debug_status.set(f'记录断点命中：{hit["time_ms"]} ms；点击继续可越过本次持续命中')
        elif target>=bounds['last_ms']:
            self.history_playing=False;self.debug_control_state='completed';self._update_breakpoint_status({'state':'completed','condition':condition});self.debug_status.set('记录回放到末尾 · NewLog文件未被修改')
        else:self.history_timer=self.after(DEBUG_UI_REFRESH_MS,self._history_tick)
