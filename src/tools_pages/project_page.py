"""Studio工程环境和能力状态页；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/project_page.py
import json
import queue
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

from project_context import diagnose, state_dir, write_json


def health_rows(report, configuration):
    """将真实诊断分层显示；文件存在、模型配置与硬件运行分别描述其检查范围。"""
    missing = [name for name, item in report['dependencies'].items()
               if not item.get('available') or not item.get('compatible')]
    rows = [
        ('environment', 'Python与依赖', '就绪' if report['gui_environment_ready'] else '需修复',
         f"Python {report['python_version']}；" + ('依赖版本匹配' if not missing else '缺失或版本不符：' + '、'.join(missing))),
        ('host', '当前工程宿主', '就绪' if report['host_ready'] else '需更新',
         '源码、ABI及DLL指纹已核对' if report['host_ready'] else '；'.join(report['host_blockers'])),
    ]
    for kind, item in report['artifacts'].items():
        rows.append((kind, kind.upper() + '编译产物', '文件存在' if item['exists'] else '未找到',
                     item['path'] + ('；文件存在性检查，匹配关系按生成任务核验' if item['exists'] else '')))
    dbc = configuration.get('dbc', '')
    rows.append(('dbc', '回灌DBC配置', '文件存在' if dbc and Path(dbc).is_file() else '待配置',
                 dbc or '请明确选择当前日志所用DBC'))
    rows.append(('model', 'AI模型配置', '已配置' if configuration.get('model_configured') else '待配置',
                 configuration.get('model', '') + '；服务连通性使用AI工作区的测试连接核验'))
    rows.append(('hardware', '板载录制与实时播放', '按设备核验',
                 '设备连接和实时录制状态见09页；本次环境检测仅读取本机工程'))
    return rows


def _probe_environment(repo, configuration, generation, results):
    """后台只读取工程文件并投递普通数据，始终不持有Tk对象或窗口回调。"""
    try:
        report = diagnose(repo)
        results.put((generation, {'status': 'completed', 'report': report,
                                 'configuration': configuration, 'rows': health_rows(report, configuration),
                                 'checked_at': datetime.now().astimezone().isoformat(timespec='seconds')}))
    except Exception as exc:
        results.put((generation, {'status': 'failed', 'error': str(exc), 'configuration': configuration}))


class ProjectHealth(ttk.Frame):
    """侧栏工程健康指示与独立详情窗；耗时诊断在后台，旧结果不覆盖新配置。"""

    def __init__(self, master, studio):
        """挂载简洁状态入口，不增加编号页签，也不触发构建或设备连接。"""
        super().__init__(master)
        self.studio = studio
        self.result = {'status': 'idle'}
        self._queue = queue.Queue()
        self._worker = None
        self._generation = 0
        self._snapshot = None
        self._process_running = False
        self._closed = False
        self._window = None
        self._tree = None
        self._details = None
        self._label = ttk.Label(self, text='工程健康 · 待检测', wraplength=170)
        self._label.pack(anchor='w')
        ttk.Button(self, text='工程健康与修复', command=self.open).pack(fill='x', pady=(3, 6))
        self.bind('<Destroy>', self._dispose)
        self._timer = self.after(100, self._poll)

    def _configuration(self):
        """只在主线程快照非秘密配置；模型Key和服务URL不进入健康报告。"""
        ai = getattr(self.studio, 'ai_workspace', None)
        if ai is not None and getattr(ai, '_closed', False):
            ai = None
        return {'repo': self.studio.repo.get(), 'dbc': self.studio.dbc.get(),
                'model_configured': bool(ai is not None and ai._client is not None),
                'model': ai._request_model()[0] if ai is not None else ''}

    def refresh(self):
        """启动一次只读检测；重复点击复用活动检测，配置变化后丢弃旧结果并重测。"""
        if self._closed:
            return False
        if self._worker is not None and self._worker.is_alive():
            return True
        self._snapshot = self._configuration()
        self._generation += 1
        self.result = {'status': 'checking', 'check_id': self._generation, 'configuration': dict(self._snapshot)}
        self._label.configure(text='工程健康 · 检测中', foreground='#53657a')
        self._render()
        self._worker = threading.Thread(target=_probe_environment,
            args=(self._snapshot['repo'], dict(self._snapshot), self._generation, self._queue), daemon=True)
        self._worker.start()
        return True

    def _poll(self):
        """在Tk主线程呈现完成数据，配置改变或构建结束后重新核实健康状态。"""
        if self._closed:
            return
        while not self._queue.empty():
            generation, result = self._queue.get_nowait()
            if generation != self._generation:
                continue
            self._worker = None
            if result['configuration'] != self._configuration():
                self._snapshot = None
                continue
            result['check_id'] = generation
            self.result = result
            if result['status'] == 'failed':
                self._label.configure(text='工程健康 · 检测失败', foreground='#b45309')
            else:
                report = result['report']
                ready = report['gui_environment_ready'] and report['host_ready']
                self._label.configure(text='工程环境与宿主就绪' if ready else '工程健康 · 存在待处理项',
                                      foreground='#059669' if ready else '#b45309')
            self._render()
        running = getattr(self.studio, 'process', None) is not None
        if self._process_running and not running:
            self._snapshot = None
        self._process_running = running
        if self._configuration() != self._snapshot:
            self.refresh()
        self._timer = self.after(150, self._poll)

    def open(self):
        """打开独立详情窗，提供当前检查依据、配置入口、宿主构建和报告导出。"""
        if self._window is not None and self._window.winfo_exists():
            self._window.lift()
            return
        window = tk.Toplevel(self)
        self._window = window
        window.title('工程健康与修复')
        window.geometry('1000x620')
        columns = ('item', 'status', 'detail')
        self._tree = ttk.Treeview(window, columns=columns, show='headings', height=10)
        for name, label, width in [('item', '检查项', 180), ('status', '结果', 100), ('detail', '依据与范围', 680)]:
            self._tree.heading(name, text=label)
            self._tree.column(name, width=width)
        self._tree.pack(fill='both', expand=True, padx=12, pady=12)
        self._details = tk.Text(window, height=10, wrap='word')
        self._details.pack(fill='both', expand=True, padx=12)
        buttons = ttk.Frame(window, padding=12)
        buttons.pack(fill='x')
        for label, callback in [('重新检测', self.refresh), ('选择DBC', self.studio._choose_dbc),
                                ('构建当前宿主', lambda: self.studio._start('sync')), ('导出诊断', self.export)]:
            ttk.Button(buttons, text=label, command=callback).pack(side='left', padx=(0, 8))
        self._render()

    def _render(self):
        """只刷新存在的详情控件，关闭详情窗不会影响后台只读检测。"""
        if self._window is None or not self._window.winfo_exists():
            return
        self._tree.delete(*self._tree.get_children())
        for key, label, status, detail in self.result.get('rows', []):
            self._tree.insert('', 'end', iid=key, values=(label, status, detail))
        self._details.configure(state='normal')
        self._details.delete('1.0', 'end')
        self._details.insert('end', json.dumps(self.result, ensure_ascii=False, indent=2))
        self._details.configure(state='disabled')

    def export(self):
        """原子导出已完成检测结果，失败明确提示；检测期间不导出旧配置结论。"""
        try:
            if self.result['status'] not in ('completed', 'failed'):
                raise ValueError('检测尚未完成，请完成后导出')
            target = state_dir(self.result['configuration']['repo']) / 'environment.json'
            write_json(target, self.result)
            messagebox.showinfo('环境报告', str(target), parent=self._window or self)
        except (OSError, ValueError) as exc:
            messagebox.showerror('环境报告失败', str(exc), parent=self._window or self)

    def _dispose(self, event):
        """销毁时取消自有定时器；后台线程只持普通队列，可在窗口关闭后安全结束。"""
        if event.widget is self:
            self._closed = True
            self.after_cancel(self._timer)


def add_project_page(studio):
    """增加工程状态页；只读诊断、导出报告，不触发编译、算法或硬件动作。"""
    page = ttk.Frame(studio.debug_notebook, padding=16)
    studio.debug_notebook.add(page, text='工程与环境')
    ttk.Label(page, text='Public Studio Studio · 当前工程与运行环境',
              font=('Microsoft YaHei UI', 14, 'bold')).pack(anchor='w')
    ttk.Label(page, text='随仓库定位源码；本机配置、任务与输出放在 .public-studio。'
              '日志分析、宿主重算和硬件采集分别验收。', wraplength=1000).pack(anchor='w', pady=8)
    text = tk.Text(page, height=24, wrap='word')
    text.pack(fill='both', expand=True)

    def refresh():
        """在本机重新核实依赖并显示分层结果，不把依赖可用等同业务通过。"""
        report = diagnose(studio.repo.get())
        text.configure(state='normal')
        text.delete('1.0', 'end')
        text.insert('end', json.dumps(report, ensure_ascii=False, indent=2))
        text.configure(state='disabled')
        return report

    def export():
        """导出当前环境报告到本仓库机器状态目录；写入失败向用户明确报告。"""
        try:
            report = refresh()
            target = state_dir() / 'environment.json'
            write_json(target, report)
            messagebox.showinfo('环境报告', str(target), parent=studio)
        except (OSError, ValueError) as error:
            messagebox.showerror('环境报告失败', str(error), parent=studio)

    buttons = ttk.Frame(page)
    buttons.pack(fill='x', pady=8)
    ttk.Button(buttons, text='重新检测环境', command=refresh).pack(side='left')
    ttk.Button(buttons, text='导出环境报告', command=export).pack(side='left', padx=8)
    refresh()
    studio.project_page = page
