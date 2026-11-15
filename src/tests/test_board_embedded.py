
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_board_embedded.py
from tests.gui_support import isolated_studio
"""Behavioral tests: one Tk root, recorded-data timeline, actual UDP XCP on loopback."""
from pathlib import Path
from types import SimpleNamespace
import collections, hashlib, json, os, socket, struct, tempfile, threading, time, unittest
from unittest.mock import patch
import tkinter as tk
from board_acceptance import make_console, wait_until
from board_replay import BoardRecording
from board_tools import pdc_xcp_gui as gui
from board_tools.replay_capture_core import ALL_CAPTURE_SPECS
from asc_io import format_frame,iter_frames
ROOT=Path(__file__).resolve().parents[1]
DBC=ROOT/'assets/PUBLIC_TARGET_Log.dbc'
if not DBC.is_file():
    # Frozen test modules reside under _internal; DBC is shipped with engine assets.
    from sim_runtime import home
    DBC=home()/'assets/PUBLIC_TARGET_Log.dbc'


def write_fixture(path, multi=False, short=False):
    decoder=gui.MultiFrameDecoder(DBC)
    lines=['base hex timestamps absolute']
    def line(t,ident,data,channel=1):
        return format_frame(t,ident,data,channel=channel).strip()
    for tick,(t,distance) in enumerate(((0.0,120),(0.10,60),(0.20,24))):
        for spec in ALL_CAPTURE_SPECS:
            msg=decoder.messages.get(spec.frame_id)
            if msg is None: continue
            values={s.name:0 for s in msg.signals}
            for name in values:
                if name.startswith('PDC_') and name.endswith('_Dis'):values[name]=distance
                if name.startswith('USS_') and name.endswith('_Dis'):values[name]=distance+1
                if name=='Update_Cnt':values[name]=tick+1
            data=msg.encode(values,strict=False)
            if short and spec.frame_id==0x300: data=data[:8]
            lines.append(line(t,spec.frame_id,data))
            if multi and spec.frame_id==0x300:
                values['PDC_FML_Dis']=42
                lines.append(line(t,0x300,msg.encode(values,strict=False),2))
    path.write_text(chr(10).join(lines)+chr(10),encoding='ascii')
    return path


class LoopbackEcu:
    """模拟只读XCP ECU；支持SHORT_UPLOAD并按设备时间推进源计数。"""
    def __init__(self):
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1',0));self.sock.settimeout(.03)
        self.port=self.sock.getsockname()[1];self.stop=threading.Event()
        self.commands=[];self.counts=collections.Counter();self.decoder=gui.MultiFrameDecoder(DBC)
        self.started=time.monotonic()
        self.locations={0x1000+i*0x100:spec for i,spec in enumerate(ALL_CAPTURE_SPECS)}
        self.thread=threading.Thread(target=self.run,daemon=True)
    def _read(self,address,size):
        start=max((base for base in self.locations if base<=address),default=None)
        if start is None:return bytes(size)
        spec=self.locations[start]
        generation=int((time.monotonic()-self.started)*1000/max(20,spec.expected_period_ms))+1
        message=self.decoder.messages.get(spec.frame_id)
        values={signal.name:0 for signal in message.signals} if message else {}
        if 'Update_Cnt' in values:values['Update_Cnt']=generation%256
        for name in values:
            if name.startswith(('PDC_','USS_')) and name.endswith('_Dis'):values[name]=30+generation%100
        payload=message.encode(values,strict=False) if message else bytes(spec.payload_length)
        pool=bytes([((generation%15+1)<<4)|1])+spec.frame_id.to_bytes(2,'little')+payload
        offset=address-start
        return pool[offset:offset+size].ljust(size,b'\x00')
    def run(self):
        while not self.stop.is_set():
            try:raw,peer=self.sock.recvfrom(4096)
            except socket.timeout:continue
            except OSError:return
            length,counter=struct.unpack_from('<HH',raw);command=raw[4:4+length]
            self.commands.append(command[0])
            if command[0]==0xFF:payload=bytes([0xFF,0,0,255,0,0,1,1])
            elif command[0]==0xF4:
                address=struct.unpack_from('<I',command,4)[0]
                payload=bytes([0xFF])+self._read(address,command[1])
            else:payload=bytes([0xFE,0x20])
            self.sock.sendto(struct.pack('<HH',len(payload),counter)+payload,peer)
    def __enter__(self):self.thread.start();return self
    def __exit__(self,*args):self.stop.set();self.thread.join(2);self.sock.close()


def write_a2l(path):
    lines=[]
    for i,spec in enumerate(ALL_CAPTURE_SPECS):
        lines.append(f'/begin MEASUREMENT {spec.symbol_candidates[0]} "" UBYTE NO_COMPU_METHOD 0 0 0 255 ECU_ADDRESS 0x{0x1000+i*0x100:X} MATRIX_DIM {spec.pool_length} /end MEASUREMENT')
    path.write_text(chr(10).join(lines),encoding='utf-8');return path


class BoardTimelineTests(unittest.TestCase):
    def test_at_never_uses_future_and_channels_never_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=write_fixture(Path(tmp)/'multi.asc',multi=True);before=path.read_bytes()
            recording=BoardRecording(path,DBC)
            self.assertEqual(recording.channels,[1,2])
            self.assertEqual(recording.at(1,.15)[0x300]['decoded']['PDC_FML_Dis'],60)
            self.assertEqual(recording.at(2,.15)[0x300]['decoded']['PDC_FML_Dis'],42)
            self.assertEqual(recording.next_time(1,.10),.20)
            self.assertEqual(path.read_bytes(),before)
    def test_short_output_not_zero_padded_or_faked(self):
        with tempfile.TemporaryDirectory() as tmp:
            recording=BoardRecording(write_fixture(Path(tmp)/'short.asc',short=True),DBC)
            row=recording.at(1,.1)[0x300]
            self.assertEqual(row['decoded'],{});self.assertIn('不补零',row['error'])
    def test_legacy_exact_36_zero_trailer_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'legacy.asc'
            line=format_frame(0,0x300,bytes(64)).strip()
            path.write_text('base hex timestamps absolute'+chr(10)+line+' '+' '.join(['00']*36)+chr(10),encoding='ascii')
            frames=list(iter_frames(path));self.assertEqual(frames[0].payload,bytes(64))
            bad=path.read_text(encoding='ascii').rstrip()[:-2]+'01'+chr(10)
            path.write_text(bad,encoding='ascii')
            with self.assertRaisesRegex(ValueError,'多余字节'):list(iter_frames(path))

    def test_empty_malformed_and_memory_limit_fail_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'bad.asc';p.write_text('bad',encoding='ascii')
            with self.assertRaises(ValueError):BoardRecording(p,DBC)
            p=write_fixture(p)
            with patch.object(BoardRecording,'MAX_FRAMES',1):
                with self.assertRaisesRegex(ValueError,'内存上限'):BoardRecording(p,DBC)


# 该组测试下层UDP/关闭生命周期；当前工程绑定拒绝用例见tooling/tests/test_studio_current_capture.py。
class EmbeddedConsoleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.root=tk.Tk();self.root.geometry('1160x760')
        self.panel=make_console(self.root,DBC,self.folder/'captures')
        self.panel.pack(fill='both',expand=True);self.root.update()
    def tearDown(self):
        self.panel.shutdown(timeout=3);self.root.destroy();self.tmp.cleanup()
    def test_five_pages_one_root_no_child_no_theme_override(self):
        self.assertIs(self.panel.winfo_toplevel(),self.root)
        self.assertEqual(len(self.panel.notebook.tabs()),5)
        self.assertGreater(self.panel.final_canvas.winfo_width(),100)
        self.panel.notebook.select(0);self.root.update()
        for canvas in (self.panel.final_canvas,self.panel.algorithm_canvas):
            box=canvas.bbox('all');self.assertIsNotNone(box)
            self.assertLessEqual(box[2],canvas.winfo_width()+15)
            self.assertLessEqual(box[3],canvas.winfo_height()+15)
        self.assertEqual(len(self.panel.final_canvas.values),12)
        self.assertEqual(len(self.panel.algorithm_canvas.values),32)
    def test_loading_play_pause_step_seek_updates_diagrams_and_tables(self):
        path=write_fixture(self.folder/'fixture.asc');before=path.read_bytes()
        with patch('socket.socket') as sock,patch('subprocess.Popen') as spawn:
            self.panel.load_recording(path)
            wait_until(self.root,lambda:self.panel.recording is not None)
            self.panel.show_time(.10)
            self.assertEqual(self.panel.final_canvas.values['PDC_FML_Dis'],60)
            self.assertEqual(self.panel.algorithm_canvas.values['USS_FML1_Dis'],61)
            self.assertTrue(self.panel.flag_trees[0x6F3].get_children())
            self.assertEqual(self.panel.raw_tree.item(self.panel.raw_items['FML'],'values')[-1],'--')
            self.panel.step();self.assertEqual(self.panel.replay_time,.20)
            self.panel.show_time(0);self.panel.speed_var.set('0.5x');self.panel.play()
            wait_until(self.root,lambda:self.panel.replay_time>0)
            self.panel.pause();value=self.panel.replay_time
            self.root.update();time.sleep(.08);self.root.update();self.assertEqual(self.panel.replay_time,value)
            self.panel.show_time(.2);self.panel.play();wait_until(self.root,lambda:not self.panel.replay_playing)
            self.assertEqual(self.panel.replay_time,.2)
            sock.assert_not_called();spawn.assert_not_called()
        self.assertEqual(path.read_bytes(),before)
    def test_backward_seek_clears_old_values_and_short_frame_is_unknown(self):
        recording=BoardRecording(write_fixture(self.folder/'short.asc',short=True),DBC)
        self.panel.set_recording(recording);self.panel.show_time(.20)
        self.assertIsNone(self.panel.final_canvas.values['PDC_FML_Dis'])
        self.assertIn('不可解码',self.panel.record_tree.item(self.panel.record_items[0x300],'values')[2])
    def test_load_error_is_visible_and_next_load_is_possible(self):
        p=self.folder/'bad.asc';p.write_text('invalid',encoding='ascii')
        with patch('board_console.messagebox.showerror') as error:
            self.panel.load_recording(p)
            wait_until(self.root,lambda:self.panel.source_mode=='idle')
            error.assert_called_once()
            self.assertEqual(str(self.panel.load_button.cget('state')),'normal')
    def test_shutdown_cancels_timers(self):
        self.assertTrue(self.panel.shutdown())
        self.assertEqual(self.panel._timers,set())
    def test_live_udp_readonly_record_and_stop_flushes_manifest(self):
        a2l=write_a2l(self.folder/'fixture.a2l');self.panel.a2l_var.set(str(a2l))
        with LoopbackEcu() as ecu:
            self.panel.local_ip_var.set('127.0.0.1');self.panel.local_port_var.set('0')
            self.panel.remote_ip_var.set('127.0.0.1');self.panel.remote_port_var.set(str(ecu.port))
            self.panel._legacy_start()
            wait_until(self.root,lambda:str(self.panel.record_button.cget('state'))=='normal')
            worker=self.panel.worker;self.panel._legacy_start();self.assertIs(self.panel.worker,worker)
            with self.assertRaisesRegex(RuntimeError,'XCP仍在运行'):self.panel.load_recording(self.folder/'none.asc')
            self.panel._toggle_record()
            wait_until(self.root,lambda:worker.writer is not None)
            wait_until(self.root,lambda:all(worker.record_counts.get(s.frame_id,0)>0 for s in ALL_CAPTURE_SPECS if s.frame_id not in gui.LIVE_POLL_SKIP_IDS))
            directory=worker.writer.session_dir
            self.panel._stop();wait_until(self.root,lambda:self.panel.worker is None)
            manifest=json.loads((directory/'capture_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['status'],'complete_required_inputs')
            self.assertTrue(set(ecu.commands).issubset({0xFF,0xF4}))
            frames=list(iter_frames(next(directory.glob('*.asc'))))
            self.assertTrue(frames);self.assertEqual(self.panel.last_saved_directory,directory)
            self.assertIsNone(worker.client.sock)

class ShutdownAndRecoveryTests(unittest.TestCase):
    def test_host_rejects_task_while_capture_running(self):
        from sim_app import Workbench
        with isolated_studio() as folder:
            app=Workbench(smoke=True)
            worker=SimpleNamespace(stop=lambda:None,join=lambda t:None,is_alive=lambda:False)
            try:
                app.board_console.worker=worker
                with patch('sim_app.messagebox.showinfo') as info,patch('sim_app._spawn_owned_process_tree') as spawn:
                    app._start('sync')
                info.assert_called_once();spawn.assert_not_called()
            finally:app.destroy()

    def test_capture_connection_failure_recovers_buttons(self):
        with tempfile.TemporaryDirectory() as folder:
            root=tk.Tk();root.withdraw();panel=make_console(root,DBC,Path(folder)/'out',write_a2l(Path(folder)/'a.a2l'))
            try:
                with patch.object(gui.XcpUdpClient,'open',side_effect=OSError('fixture connection failure')),patch('board_tools.pdc_xcp_gui.messagebox.showerror') as error:
                    panel._legacy_start();wait_until(root,lambda:panel.worker is None)
                error.assert_called_once()
                self.assertEqual(str(panel.start_button.cget('state')),'normal')
                self.assertEqual(str(panel.record_button.cget('state')),'disabled')
                self.assertIn('fixture connection failure',panel.log_text.get('1.0','end'))
            finally:panel.shutdown(timeout=2);root.destroy()

    def test_formal_output_directory_rejected_before_socket(self):
        from engineering_paths import check_export_path
        with tempfile.TemporaryDirectory() as folder:
            formal=Path(folder)/'formal';formal.mkdir();a2l=write_a2l(Path(folder)/'a.a2l')
            root=tk.Tk();root.withdraw();panel=make_console(root,DBC,formal/'out',a2l)
            panel.protect_output=lambda p:check_export_path(p,formal)
            try:
                with patch('board_tools.pdc_xcp_gui.messagebox.showerror') as error,patch('socket.socket') as sock:
                    panel._legacy_start()
                error.assert_called_once();sock.assert_not_called();self.assertFalse((formal/'out').exists())
            finally:panel.shutdown();root.destroy()

    def test_shutdown_stops_active_recording_and_closes_files(self):
        with tempfile.TemporaryDirectory() as folder,LoopbackEcu() as ecu:
            root=tk.Tk();root.withdraw();panel=make_console(root,DBC,Path(folder)/'out',write_a2l(Path(folder)/'a.a2l'))
            try:
                panel.local_ip_var.set('127.0.0.1');panel.local_port_var.set('0')
                panel.remote_ip_var.set('127.0.0.1');panel.remote_port_var.set(str(ecu.port))
                panel._legacy_start();wait_until(root,lambda:str(panel.record_button.cget('state'))=='normal')
                worker=panel.worker;panel._toggle_record();wait_until(root,lambda:worker.writer is not None)
                directory=worker.writer.session_dir
                self.assertTrue(panel.shutdown(timeout=2))
                self.assertFalse(worker.is_alive());self.assertIsNone(worker.client.sock)
                manifest=json.loads((directory/'capture_manifest.json').read_text(encoding='utf-8'))
                self.assertIn(manifest['status'],('complete_required_inputs','invalid_missing_required_inputs'))
                for file in directory.iterdir():
                    with file.open('ab'):pass
                self.assertEqual(panel._timers,set())
            finally:panel.shutdown(timeout=2);root.destroy()
