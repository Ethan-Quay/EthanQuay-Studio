"""One embedded board workspace: original five tabs, live XCP and offline ASC."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/board_console.py
from pathlib import Path
from threading import Thread, Event
from queue import Queue, Empty
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from board_tools.pdc_xcp_gui import PdcXcpPanel, LABELS, MONITOR_PERIOD_MS
from board_tools.replay_capture_core import REPLAY_INPUT_SPECS
from board_replay import BoardRecording, ReplayCancelled

class BoardConsole(PdcXcpPanel):
    def __init__(self, master, *, studio, **kwargs):
        self.studio = studio
        self.recording = None
        self.replay_playing = False
        self.replay_time = 0.0
        self._seek_guard = False
        self._load_cancel = Event()
        self._load_thread = None
        self._load_results = Queue()
        self._load_generation = 0
        self._last_replay_clock = 0.0
        self._previous_snapshot_ids = set()
        self.source_mode = 'idle'
        self.last_saved_directory = None
        host_saved=kwargs.pop('on_saved',lambda directory:None)
        def save_notice(directory):
            self.last_saved_directory=Path(directory)
            host_saved(Path(directory))
        super().__init__(master, on_saved=save_notice, **kwargs)
        self.channel_var = tk.StringVar(self, '1')
        self.speed_var = tk.StringVar(self, '1x')
        self.time_var = tk.StringVar(self, 'ASC未加载 · 未连接硬件')
        self.source_var = tk.StringVar(self, '来源：无；XCP和ASC回放互斥，不混用数据')
        self._build_playback_controls()
        self.summary_var.set('未连接XCP · 可加载ASC离线回放')
        for name in ('local_ip','local_port','remote_ip','remote_port'):
            value=getattr(studio,'board_network',{}).get(name)
            if value is not None: getattr(self,name+'_var').set(str(value))
        self._schedule(30, self._poll_load)
        self._schedule(20, self._play_tick)

    def _build_connection_panel(self):
        # Original network controls stay inside the same root. Collapse to make space for the diagrams.
        bar = ttk.Frame(self, padding=(4, 2))
        bar.pack(fill='x')
        self.connection_visible = tk.BooleanVar(self, True)
        self.connection_toggle = ttk.Checkbutton(bar, text='展开连接配置（A2L / DBC / IP / 端口）',
            variable=self.connection_visible, command=self._toggle_connection)
        self.connection_toggle.pack(side='left')
        ttk.Label(bar, textvariable=self.status_var).pack(side='right')
        before = set(self.winfo_children())
        super()._build_connection_panel()
        self.connection_frame = next(w for w in self.winfo_children() if w not in before)

    def _toggle_connection(self):
        if self.connection_visible.get():
            self.connection_frame.pack(fill='x', padx=4, pady=(0, 4), before=self.record_controls)
        else:
            self.connection_frame.pack_forget()

    def _build_playback_controls(self):
        self.playback_bar = ttk.Frame(self, padding=(4, 3))
        self.playback_bar.pack(fill='x', before=self.notebook)
        self.load_button = ttk.Button(self.playback_bar, text='加载ASC', command=self.choose_recording)
        self.load_button.pack(side='left')
        self.play_button = ttk.Button(self.playback_bar, text='播放', command=self.play, state='disabled')
        self.play_button.pack(side='left', padx=3)
        self.pause_button = ttk.Button(self.playback_bar, text='暂停', command=self.pause, state='disabled')
        self.pause_button.pack(side='left')
        self.step_button = ttk.Button(self.playback_bar, text='单步', command=self.step, state='disabled')
        self.step_button.pack(side='left', padx=3)
        ttk.Label(self.playback_bar, text='倍率').pack(side='left')
        ttk.Combobox(self.playback_bar, textvariable=self.speed_var, values=('0.1x','0.25x','0.5x','1x','2x','4x','10x'),
            state='readonly', width=6).pack(side='left', padx=3)
        ttk.Label(self.playback_bar, text='通道').pack(side='left')
        self.channel_box = ttk.Combobox(self.playback_bar, textvariable=self.channel_var, state='readonly', width=4)
        self.channel_box.pack(side='left', padx=3)
        self.channel_box.bind('<<ComboboxSelected>>', self._change_channel)
        self.time_label = ttk.Label(self.playback_bar, textvariable=self.time_var)
        self.time_label.pack(side='left', padx=6)
        timeline = ttk.Frame(self, padding=(4, 2))
        timeline.pack(fill='x', before=self.notebook)
        self.seek_scale = ttk.Scale(timeline, from_=0, to=1, command=self._seek)
        self.seek_scale.pack(fill='x', expand=True)
        ttk.Label(timeline, textvariable=self.source_var).pack(anchor='w')
        self.record_controls.pack_forget()
        self.record_controls.pack(fill='x',padx=4,pady=(2,3),before=self.playback_bar)
        record_tab = self.notebook.nametowidget(self.notebook.tabs()[4])
        bridge = ttk.Frame(record_tab, padding=(2, 4))
        bridge.grid(row=4, column=0, columnspan=2, sticky='ew')
        self.import_button=ttk.Button(bridge, text='导入录制ASC到仿真队列', command=self._import_recorded)
        self.import_button.pack(side='left')
        self.prepare_button=ttk.Button(bridge, text='准备旧实车ASC回灌', command=self.studio._prepare_board_vehicle_replay)
        self.prepare_button.pack(side='left',padx=4)
        self.contract_button=ttk.Button(bridge, text='检查14路录制契约', command=self.studio._check_board_capture_contract)
        self.contract_button.pack(side='left')
        self.source_var.trace_add('write', lambda *_: self.on_status(self.source_var.get()))

    def _import_recorded(self):
        from board_capture_page import import_capture
        import_capture(self.studio)

    def _reset_display(self):
        self.latest_decoded.clear()
        self.live_cache.clear()
        self.pool_state.clear()
        self.pending_by_id.clear()
        self.last_log_by_id.clear()
        self.final_canvas.update_values({})
        self.algorithm_canvas.update_values({})
        for tree, items in ((self.dece_tree,self.dece_items),(self.raw_tree,self.raw_items)):
            for iid in items.values():
                old = list(tree.item(iid,'values'))
                tree.item(iid, values=old[:2]+['未读取']+['--']*(len(old)-3))
        for ident, tree in self.flag_trees.items():
            for iid in tree.get_children(): tree.delete(iid)
            self.flag_items[ident].clear()
        for ident, iid in self.record_items.items():
            old = list(self.record_tree.item(iid,'values'))
            old[2:5] = ['未读取',0,0]
            self.record_tree.item(iid, values=old)

    def _start(self):
        """按连接时选择的19池或完整32项核对构建/A2L/DBC，再只读连接。"""
        try:
            from capture_binding import validate_capture
            self.capture_binding = validate_capture(self.a2l_var.get(), self.dbc_var.get(), self.studio.repo.get(), full=bool(self.full_raw_var.get()))
        except (OSError, ValueError, KeyError) as error:
            messagebox.showerror('录制输入校验失败',str(error),parent=self)
            return
        self._legacy_start()

    def _legacy_start(self):
        """使用已验证录制输入启动只读连接，采集状态与离线回放互斥。"""
        if self.studio.process is not None:
            messagebox.showinfo('任务执行中','请先结束当前仿真或构建任务，再连接XCP。',parent=self)
            return
        if self.worker is not None: return
        self.pause()
        self._load_cancel.set()
        self._load_generation += 1
        self.recording = None
        self.play_button.configure(state='disabled')
        self.pause_button.configure(state='disabled')
        self.step_button.configure(state='disabled')
        self._reset_display()
        self.record_var.set('当前未录制')
        self.time_var.set('实时XCP；离线时间游标已停用')
        self.source_mode = 'live'
        self.source_var.set('来源：实时XCP · 只读访问 · 未自动录制')
        self.studio._save()
        super()._start()
        if self.worker is None:
            self.source_mode = 'idle'
            self.source_var.set('来源：无 · XCP未连接；详情见录制与回灌页运行日志')

    def choose_recording(self):
        if self.worker is not None:
            messagebox.showinfo('采集正在运行','先点击停止，等待XCP停止后再加载离线ASC。',parent=self)
            return
        path = filedialog.askopenfilename(parent=self,title='加载ASC进行图形化回放',
            initialdir=self.log_dir_var.get() or None,filetypes=[('ASC日志','*.asc')])
        if path: self.load_recording(path)

    def load_recording(self, path):
        if self.worker is not None: raise RuntimeError('XCP仍在运行，不能混入离线ASC')
        if self._load_thread and self._load_thread.is_alive():
            raise RuntimeError('正在读取ASC，请等待加载完成')
        dbc = Path(self.dbc_var.get()).expanduser()
        if not dbc.is_file():
            messagebox.showerror('缺少DBC','请在连接配置中选择与Log匹配的DBC；离线不需要A2L。',parent=self)
            return
        self.pause()
        self._load_cancel = Event()
        self._load_generation += 1
        generation, cancel = self._load_generation, self._load_cancel
        self.source_mode = 'loading'
        self.source_var.set('正在读取ASC，未连接硬件：'+str(path))
        self.load_button.configure(state='disabled')
        self.start_button.configure(state='disabled')
        for button in (self.play_button,self.pause_button,self.step_button): button.configure(state='disabled')
        def load():
            try: result = BoardRecording(path, dbc, cancel)
            except ReplayCancelled: return
            except Exception as error: result = error
            if not cancel.is_set(): self._load_results.put((generation,result))
        self._load_thread = Thread(target=load, daemon=True, name='BoardAscReader')
        self._load_thread.start()

    def _poll_load(self):
        try:
            while True:
                generation, result = self._load_results.get_nowait()
                if generation != self._load_generation: continue
                self.load_button.configure(state='normal')
                self.start_button.configure(state='normal')
                if isinstance(result, Exception):
                    self.source_mode = 'idle'
                    self.source_var.set('ASC加载失败：'+str(result))
                    self.recording = None
                    self._reset_display()
                    messagebox.showerror('ASC加载失败',str(result),parent=self)
                else: self.set_recording(result)
        except Empty: pass
        self._schedule(30, self._poll_load)

    def set_recording(self, recording):
        self.pause()
        self.recording = recording
        self.record_var.set('离线ASC只读，不录制；XCP元数据未记录时显示--')
        self.source_mode = 'offline'
        self.channel_box.configure(values=tuple(map(str,recording.channels)))
        self.channel_var.set(str(recording.channels[0]))
        self._change_channel()
        self.play_button.configure(state='normal')
        self.pause_button.configure(state='normal')
        self.step_button.configure(state='normal')
        self.source_var.set('来源：ASC记录值（不是实时XCP，不执行算法） · '+str(recording.path))
        if recording.capture_warning:
            self.record_quality_var.set(recording.capture_warning)
        elif recording.capture_manifest:
            self.record_quality_var.set('已按SHA256绑定的manifest保留完整录制时长；不填充未采到的输入')
        else:
            self.record_quality_var.set('无已验证录制manifest；时间范围取ASC真实首尾时间戳')
        self.connection_visible.set(False)
        self._toggle_connection()

    def _change_channel(self, event=None):
        if self.recording is None: return
        self.pause()
        first, last = self.recording.bounds(self.channel_var.get())
        self.seek_scale.configure(from_=first,to=max(first+0.000001,last))
        self.show_time(first)

    def _seek(self, value):
        if not self._seek_guard and self.recording is not None:
            self.pause()
            self.show_time(float(value))

    def show_time(self, timestamp):
        if self.recording is None or self.source_mode != 'offline': return
        channel = int(self.channel_var.get())
        first,last = self.recording.bounds(channel)
        self.replay_time = min(last,max(first,float(timestamp)))
        self._seek_guard = True
        try: self.seek_scale.set(self.replay_time)
        finally: self._seek_guard = False
        self._reset_display()
        rows = self.recording.at(channel,self.replay_time)
        for ident,row in rows.items():
            decoded,error = row['decoded'],row['error']
            age_ms = row['age_s']*1000
            state = ('不可解码：'+error if error else
                     f'ASC已录 · 年龄{age_ms:.0f}ms' + (' · 超期' if age_ms>max(200,3*MONITOR_PERIOD_MS.get(ident,100)) else ''))
            self.pool_state[ident] = state
            if not error:
                self.latest_decoded[ident] = decoded
                if ident == 0x300: self._update_pdc(decoded)
                # ASC has no XCP pool header/counter: show --, never invent one.
                snapshot = type('RecordedSnapshot',(),{'pool_counter':None})()
                if ident in (0x200,0x201):
                    self._update_dece(ident,decoded,snapshot)
                    sensors = ('FLS','FL','FML','FMR','FR','FRS') if ident==0x200 else ('RLS','RL','RML','RMR','RR','RRS')
                    for sensor in sensors:
                        values=list(self.dece_tree.item(self.dece_items[sensor],'values'));values[-1]='--'
                        self.dece_tree.item(self.dece_items[sensor],values=values)
                elif 0x6F4<=ident<=0x6FF:
                    self._update_raw(ident,decoded,snapshot)
                    from board_tools.pdc_xcp_gui import RAW_SENSOR_BY_ID
                    iid=self.raw_items[RAW_SENSOR_BY_ID[ident]]
                    values=list(self.raw_tree.item(iid,'values'));values[-1]='--';self.raw_tree.item(iid,values=values)
                if ident in self.flag_trees: self._update_flags(ident,decoded)
            if ident in self.record_items:
                iid=self.record_items[ident];values=list(self.record_tree.item(iid,'values'))
                values[2:5]=[state,row['read_count'],'--'];self.record_tree.item(iid,values=values)
        self.time_var.set(f'{self.replay_time:.3f} / {last:.3f} s · '+('播放中' if self.replay_playing else '暂停'))
        present=sum(spec.frame_id in self.latest_decoded for spec in REPLAY_INPUT_SPECS)
        self.summary_var.set(f'ASC通道{channel} | {self.replay_time:.3f}s | 回灌输入 {present}/14 | XCP计数未记录，不重构')
        self.status_var.set('ASC播放中' if self.replay_playing else 'ASC已暂停 · 可播放/单步/拖动游标')

    def play(self):
        if self.recording is None or self.source_mode != 'offline': return
        first,last = self.recording.bounds(self.channel_var.get())
        if self.replay_time >= last: self.show_time(first)
        self.replay_playing = True
        self._last_replay_clock = time.monotonic()
        self.status_var.set('ASC播放中')

    def pause(self):
        self.replay_playing = False
        if self.source_mode == 'offline':
            self.status_var.set('ASC已暂停')
            if self.recording is not None:
                last=self.recording.bounds(self.channel_var.get())[1]
                self.time_var.set(f'{self.replay_time:.3f} / {last:.3f} s · 暂停')

    def step(self):
        if self.recording is None: return
        self.pause()
        following = self.recording.next_time(self.channel_var.get(),self.replay_time)
        if following is not None: self.show_time(following)
        else: self.status_var.set('ASC已到末尾')

    def _play_tick(self):
        if self.replay_playing and self.recording is not None:
            now=time.monotonic();elapsed=now-self._last_replay_clock;self._last_replay_clock=now
            last=self.recording.bounds(self.channel_var.get())[1]
            target=min(last,self.replay_time+elapsed*float(self.speed_var.get().rstrip('x')))
            if target>=last: self.replay_playing=False
            self.show_time(target)
            if target>=last: self.status_var.set('ASC回放完成')
        self._schedule(40,self._play_tick)

    def network_settings(self):
        return {name:getattr(self,name+'_var').get() for name in
                ('local_ip','local_port','remote_ip','remote_port')}

    def shutdown(self, timeout=0):
        self.replay_playing=False
        self._load_cancel.set()
        if self._load_thread is not None and self._load_thread.is_alive():
            if timeout: self._load_thread.join(timeout)
            if self._load_thread.is_alive(): return False
        return super().shutdown(timeout)
