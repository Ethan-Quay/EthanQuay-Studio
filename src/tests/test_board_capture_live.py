"""针对实车反馈的录制目录、完整时长、只读吞吐与显示积压回归。仅使用本机模拟ECU。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_board_capture_live.py
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from dataclasses import replace
import json,hashlib,collections,queue,socket,struct,threading,time,tempfile,unittest
import tkinter as tk
from board_tools import pdc_xcp_gui as gui
from board_tools.replay_capture_core import (
    ALL_CAPTURE_SPECS,REPLAY_INPUT_SPECS,PoolLocation,parse_pool_snapshot,FreshnessDecision,ReplaySessionWriter)
from board_capture_runtime import CaptureEvents,plan_batches,PollScheduler
from board_acceptance import make_console,wait_until
from board_replay import BoardRecording
from tests.test_board_embedded import LoopbackEcu,write_a2l,DBC

class DelayedBatchEcu:
    """模拟可配置请求延迟；池布局模仿当前A2L，生产计数由实际时间驱动。"""
    def __init__(self, folder,delay=.020):
        self.delay=delay;self.stop=threading.Event()
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1',0));self.sock.settimeout(.03)
        self.port=self.sock.getsockname()[1];self.started=time.monotonic()
        self.commands=[];self.read_ids=[];self.error=None
        self.specs={s.frame_id:s for s in ALL_CAPTURE_SPECS}
        self.locations={}
        order=[0x200,0x201,*range(0x6F4,0x6FA),0x300,0x6FF,0x6FE,0x6FD,0x6FC,0x6FA,0x6FB,0x104,0x6F3,0x401,0x402]
        address=0x1000;rows=[]
        for ident in order:
            spec=self.specs[ident]
            self.locations[ident]=PoolLocation(spec,spec.symbol_candidates[0],address,0,spec.pool_length)
            rows.append(f'/begin MEASUREMENT {spec.symbol_candidates[0]} "" UBYTE NO_COMPU_METHOD 0 0 0 255 ECU_ADDRESS 0x{address:X} MATRIX_DIM {spec.pool_length} /end MEASUREMENT')
            address+=(spec.pool_length+3)//4*4
            if ident in (0x6F9,0x300,0x104):address+=128
        self.a2l=Path(folder)/'batch.a2l';self.a2l.write_text(chr(10).join(rows),encoding='utf-8')
        self.decoder=gui.MultiFrameDecoder(DBC)
        self.thread=threading.Thread(target=self.run,daemon=True)
    def image(self,address,size):
        result=bytearray(size)
        for ident,loc in self.locations.items():
            if loc.address+loc.spec.pool_length<=address or loc.address>=address+size:continue
            self.read_ids.append(ident)
            generation=int((time.monotonic()-self.started)*1000/loc.spec.expected_period_ms)+1
            message=self.decoder.messages.get(ident)
            values={signal.name:0 for signal in message.signals} if message else {}
            if 'Update_Cnt' in values:values['Update_Cnt']=generation%256
            for key in values:
                if key.startswith(('PDC_','USS_')) and key.endswith('_Dis'):values[key]=30+generation%100
            payload=message.encode(values,strict=False) if message else bytes(loc.spec.payload_length)
            blob=bytes([((generation%15+1)<<4)|1])+ident.to_bytes(2,'little')+payload
            for i,value in enumerate(blob):
                offset=loc.address+i-address
                if 0<=offset<size:result[offset]=value
        return bytes(result)
    def run(self):
        while not self.stop.is_set():
            try:raw,peer=self.sock.recvfrom(4096)
            except socket.timeout:continue
            except OSError:return
            try:
                length,counter=struct.unpack_from('<HH',raw);command=raw[4:4+length];self.commands.append(command[0])
                time.sleep(self.delay)
                if command[0]==0xFF:payload=bytes([0xFF,0,0,255,0,0,1,1])
                elif command[0]==0xF4:
                    address=struct.unpack_from('<I',command,4)[0]
                    payload=bytes([0xFF])+self.image(address,command[1])
                else:payload=bytes([0xFE,0x20])
                self.sock.sendto(struct.pack('<HH',len(payload),counter)+payload,peer)
            except BaseException as error:self.error=error;return
    def __enter__(self):self.thread.start();return self
    def __exit__(self,*args):self.stop.set();self.thread.join(2);self.sock.close()

class RuntimeTests(unittest.TestCase):
    def test_latest_mailbox_never_replays_old_display_backlog(self):
        events=CaptureEvents()
        for i in range(10000):
            snapshot=SimpleNamespace(location=SimpleNamespace(spec=SimpleNamespace(frame_id=0x300)))
            events.put(('snapshot',{'snapshot':snapshot,'seq':i}))
        self.assertEqual(events.qsize(),1)
        self.assertEqual(events.get_nowait()[1]['seq'],9999)
        events.put(('stopped',None))
        self.assertEqual(events.qsize(),1)
        self.assertEqual(events.get_nowait(),('stopped',None))
        with self.assertRaises(queue.Empty):events.get_nowait()
    def test_batch_plan_never_crosses_unrelated_memory_or_extensions(self):
        specs=ALL_CAPTURE_SPECS[:3]
        locations=[PoolLocation(s,s.name,0x1000+i*68,0,s.pool_length) for i,s in enumerate(specs)]
        batches=plan_batches(locations,254)
        self.assertEqual(len(batches),1);self.assertEqual(batches[0].size,203)
        far=replace(locations[-1],address=0x2000)
        self.assertEqual(len(plan_batches(locations[:2]+[far],254)),2)
        ext=replace(locations[-1],address_extension=1)
        self.assertEqual(len(plan_batches(locations[:2]+[ext],254)),2)
    def test_path_switch_publishes_new_writer_only_after_old_manifest_is_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'a').mkdir();(folder/'b').mkdir()
            config=gui.CaptureConfig(folder/'a.a2l',DBC,folder/'a','127.0.0.1',0,'127.0.0.1',1,.1)
            worker=gui.UnifiedCaptureWorker(config,queue.Queue())
            spec=next(s for s in ALL_CAPTURE_SPECS if s.frame_id==0x300)
            worker.locations=[PoolLocation(spec,spec.name,0x1000,0,spec.pool_length)]
            old=ReplaySessionWriter(folder/'a',worker.locations,config.a2l_path,DBC)
            worker.writer=old;worker.record_request.set();worker.set_output_root(folder/'b')
            close=old.close
            def save_old(*args,**kwargs):
                self.assertIs(worker.writer,old)
                return close(*args,**kwargs)
            try:
                with patch.object(old,'close',side_effect=save_old):
                    worker._sync_recorder()
                self.assertEqual(worker.writer.session_dir.parent,folder/'b')
                summary=json.loads(old.manifest_path.read_text(encoding='utf-8'))
                self.assertEqual(summary['close_reason'],'output_switched')
            finally:
                worker._close_writer()

    def test_short_upload_fallback_is_once_and_access_error_not_hidden(self):
        client=gui.XcpUdpClient('127.0.0.1',0,'127.0.0.1',1)
        client.short_upload_supported=None
        with patch.object(client,'_transact',side_effect=[
            gui.XcpError('unsupported',code=0x20),gui.XcpResponse(0,b'\xff'),
            gui.XcpResponse(0,b'\xffab'),gui.XcpResponse(0,b'\xff'),
            gui.XcpResponse(0,b'\xffcd')]) as transact:
            self.assertEqual(client.read_memory(0x1000,2),b'ab')
            self.assertEqual(client.read_memory(0x1000,2),b'cd')
        self.assertEqual([x.args[0][0] for x in transact.call_args_list],[0xF4,0xF6,0xF5,0xF6,0xF5])
        client.short_upload_supported=None
        with patch.object(client,'_transact',side_effect=gui.XcpError('denied',code=0x24)) as transact:
            with self.assertRaises(gui.XcpError):client.read_memory(0x1000,2)
            transact.assert_called_once()
    def test_ecu_transport_counter_is_not_an_echo_of_request(self):
        client=gui.XcpUdpClient('127.0.0.1',0,'127.0.0.1',1)
        response=bytes([0xFF,0,0,255,0,0,1,1])
        raw=struct.pack('<HH',len(response),900)+response
        client.sock=SimpleNamespace(send=lambda data:len(data),settimeout=lambda t:None,
                                    recv=lambda size:raw)
        result=client._transact(bytes([0xFF,0]),'CONNECT')
        self.assertEqual(result.transport_counter,900)
        self.assertEqual(result.payload,response)

    def test_pool_counter_15_to_1_does_not_invent_a_lost_sample(self):
        config=gui.CaptureConfig(Path('a'),DBC,Path('out'),'127.0.0.1',0,'127.0.0.1',1,.1)
        worker=gui.UnifiedCaptureWorker(config,queue.Queue())
        spec=next(s for s in ALL_CAPTURE_SPECS if s.frame_id==0x300)
        loc=PoolLocation(spec,spec.name,0x1000,0,spec.pool_length)
        for counter in (14,15,1,2):
            raw=bytes([(counter<<4)|1,0,3])+bytes(64)
            snap=parse_pool_snapshot(loc,raw)
            token,modulus=worker._freshness_token(snap,{})
            decision=worker.tracker.observe(snap,token,modulus)
            self.assertEqual(decision.missed_frames,0)

    def test_scheduler_background_not_starved(self):
        """快速输入持续到期时，车辆和后台原始池均得到周期性服务。"""
        batches=[SimpleNamespace(ids=(ident,),locations=(SimpleNamespace(spec=SimpleNamespace(
                    frame_id=ident,expected_period_ms=period)),))
                 for ident,period in ((0x300,40),(0x401,20),(0x6F4,80))]
        scheduler=PollScheduler(batches,{0x300:40,0x401:20,0x6F4:80},0)
        picks=[]
        for step in range(25):
            now=step*.020
            index=scheduler.choose(now);picks.append(index)
            scheduler.finish(index,now+.019)
        self.assertGreaterEqual(picks.count(1),4)
        self.assertGreaterEqual(picks.count(2),4)

    def test_scheduler_slow_reads_do_not_starve_any_fast_or_background_pool(self):
        """用每次250ms的确定性时钟覆盖PDC、两个车辆池和后台池的过载公平性。"""
        ids=(0x300,0x401,0x6F3,0x6F4)
        batches=[SimpleNamespace(ids=(ident,),locations=(SimpleNamespace(spec=SimpleNamespace(
                    frame_id=ident,expected_period_ms=40)),)) for ident in ids]
        scheduler=PollScheduler(batches,{},0)
        picks=[]
        for step in range(32):
            now=step*.250
            index=scheduler.choose(now);picks.append(index)
            scheduler.finish(index,now+.249)
        for index in range(len(ids)):
            self.assertGreaterEqual(picks.count(index),5,hex(ids[index]))

class RecordingSpanTests(unittest.TestCase):
    def test_quiet_tail_preserves_duration_and_checks_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);spec=next(s for s in ALL_CAPTURE_SPECS if s.frame_id==0x300)
            loc=PoolLocation(spec,spec.name,0x1000,0,spec.pool_length)
            now=time.monotonic_ns()
            with patch('board_tools.replay_capture_core.time.monotonic_ns',return_value=now):
                writer=ReplaySessionWriter(folder,[loc],folder/'a.a2l',DBC)
            raw=bytes([0x11,0,3])+bytes(spec.payload_length)
            snapshot=parse_pool_snapshot(loc,raw,monotonic_ns=now+10_000_000)
            writer.write(snapshot,1,FreshnessDecision(True,0,'initial'))
            with patch('board_tools.replay_capture_core.time.monotonic_ns',return_value=now+46_000_000_000):
                manifest=writer.close()
            self.assertEqual(manifest['recording_duration_s'],46)
            recording=BoardRecording(writer.asc.path,DBC)
            self.assertEqual(recording.bounds(1),(0,46))
            self.assertLess(recording.frames[-1].time_s,1)
            self.assertIn('采样缺口',recording.capture_warning)
            with writer.asc.path.open('a',encoding='ascii') as stream:stream.write(chr(10))
            altered=BoardRecording(writer.asc.path,DBC)
            self.assertIn('哈希不符',altered.capture_warning)
            self.assertLess(altered.bounds(1)[1],1)
    def test_sparse_presence_does_not_mean_sampling_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);locations=[PoolLocation(s,s.name,0x1000+i*100,0,s.pool_length)
                                      for i,s in enumerate(REPLAY_INPUT_SPECS)]
            writer=ReplaySessionWriter(folder,locations,folder/'a.a2l',DBC)
            for i,loc in enumerate(locations):
                raw=bytes([0x11])+loc.spec.frame_id.to_bytes(2,'little')+bytes(loc.spec.payload_length)
                snap=parse_pool_snapshot(loc,raw,monotonic_ns=writer.started_ns+1_000_000*i)
                writer.write(snap,1,FreshnessDecision(True,0,'initial'))
            with patch('board_tools.replay_capture_core.time.monotonic_ns',return_value=writer.started_ns+5_000_000_000):
                summary=writer.close()
            self.assertEqual(summary['status'],'complete_required_inputs')
            self.assertEqual(summary['capture_quality'],'sampling_gaps')
            self.assertEqual(len(summary['sparse_required_ids']),14)

class CaptureUiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.root=tk.Tk();self.root.geometry('1280x820')
        self.panel=make_console(self.root,DBC,self.folder/'a',write_a2l(self.folder/'a.a2l'))
        self.callback_errors=[]
        self.root.report_callback_exception=lambda *args:self.callback_errors.append(args)
        self.panel.pack(fill='both',expand=True);self.root.update()
    def tearDown(self):
        self.panel.shutdown(timeout=3);self.root.destroy();self.tmp.cleanup()
        self.assertEqual(self.callback_errors,[],"Tk callback exception must fail the test")
    def test_record_button_and_output_visible_on_every_page(self):
        for tab in self.panel.notebook.tabs():
            self.panel.notebook.select(tab);self.root.update_idletasks()
            self.assertTrue(self.panel.record_button.winfo_ismapped())
            self.assertTrue(self.panel.record_output_entry.winfo_ismapped())
    def test_change_output_after_connection_and_while_recording(self):
        with LoopbackEcu() as ecu:
            p=self.panel;p.local_ip_var.set('127.0.0.1');p.local_port_var.set('0')
            p.remote_ip_var.set('127.0.0.1');p.remote_port_var.set(str(ecu.port))
            p._legacy_start();wait_until(self.root,lambda:str(p.record_button.cget('state'))=='normal')
            worker=p.worker
            p.log_dir_var.set(str(self.folder/'b'));p._toggle_record()
            wait_until(self.root,lambda:worker.writer is not None)
            first=worker.writer.session_dir
            self.assertEqual(first.parent,self.folder/'b')
            p.log_dir_var.set(str(self.folder/'c'));self.assertTrue(p._apply_output())
            wait_until(self.root,lambda:worker.writer is not None and worker.writer.session_dir.parent==self.folder/'c')
            self.assertIs(p.worker,worker);self.assertIsNotNone(worker.client.sock)
            summary=json.loads((first/'capture_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['close_reason'],'output_switched')
            self.assertEqual(Path(summary['next_segment']).parent,self.folder/'c')
    def test_rejected_path_does_not_stop_recording(self):
        with patch.object(self.panel,'protect_output',side_effect=ValueError('protected')),patch('board_tools.pdc_xcp_gui.messagebox.showerror'):
            self.assertFalse(self.panel._apply_output())
            self.assertIn('未应用',self.panel.output_hint_var.get())

class ThroughputTests(unittest.TestCase):
    def test_local_ecu_batches_readonly_and_all_pools_observed(self):
        """验证无附加延迟本机传输的全池只读闭环；时序仅代表模拟器，不代表设备吞吐。"""
        with tempfile.TemporaryDirectory() as tmp,DelayedBatchEcu(tmp,delay=0) as ecu:
            config=gui.CaptureConfig(ecu.a2l,DBC,Path(tmp)/'out','127.0.0.1',0,'127.0.0.1',ecu.port,.35)
            events=queue.Queue();worker=gui.UnifiedCaptureWorker(config,events);worker.start()
            rows=[];deadline=time.monotonic()+4
            try:
                while time.monotonic()<deadline:
                    try:
                        kind,payload=events.get(timeout=.1)
                        if kind=='snapshot':rows.append(payload)
                        elif kind=='fatal':self.fail(payload)
                    except queue.Empty:pass
            finally:
                worker.stop();worker.join(2)
            self.assertFalse(worker.is_alive());self.assertIsNone(ecu.error)
            pdc=[x['snapshot'].monotonic_ns for x in rows if x['snapshot'].location.spec.frame_id==0x300]
            gaps=[(b-a)/1e6 for a,b in zip(pdc,pdc[1:])]
            self.assertGreater(len(gaps),10)
            self.assertLess(sorted(gaps)[int(len(gaps)*.95)],200)
            observed={x['snapshot'].location.spec.frame_id for x in rows}
            self.assertTrue({s.frame_id for s in REPLAY_INPUT_SPECS}.issubset(observed))
            self.assertIn(0x104,observed)
            for ident in (s.frame_id for s in REPLAY_INPUT_SPECS):
                times=[x['snapshot'].monotonic_ns for x in rows
                       if x['snapshot'].location.spec.frame_id==ident]
                if len(times)>1:
                    self.assertLess(max((b-a)/1e6 for a,b in zip(times,times[1:])),350)
            self.assertTrue(set(ecu.commands).issubset({0xFF,0xF4}))
            import os
            output=os.environ.get("PUBLIC_BOARD_PERF_RECEIPT")
            if output:
                per_id={}
                for ident in sorted(observed):
                    times=[x['snapshot'].monotonic_ns for x in rows if x['snapshot'].location.spec.frame_id==ident]
                    periods=[(b-a)/1e6 for a,b in zip(times,times[1:])]
                    per_id[hex(ident)]={"samples":len(times),"max_gap_ms":max(periods) if periods else None}
                receipt={"passed":True,"scope":"localhost synthetic ECU with no added request delay; not real hardware",
                    "pdc_samples":len(pdc),"pdc_p95_gap_ms":sorted(gaps)[int(len(gaps)*.95)],
                    "pdc_max_gap_ms":max(gaps),"command_count":len(ecu.commands),
                    "commands":sorted(set(ecu.commands)),"per_id":per_id}
                Path(output).write_text(json.dumps(receipt,indent=2),encoding='utf-8')

    def test_slow_transport_rejects_generation_changes_without_fatal(self):
        """每请求20ms时20ms池必然跨代；验证拒绝撕裂快照且连接可正常停止。"""
        with tempfile.TemporaryDirectory() as tmp,DelayedBatchEcu(tmp,delay=.020) as ecu:
            config=gui.CaptureConfig(ecu.a2l,DBC,Path(tmp)/'out','127.0.0.1',0,'127.0.0.1',ecu.port,.35)
            events=queue.Queue();worker=gui.UnifiedCaptureWorker(config,events);worker.start()
            rows=[];fatal=[];deadline=time.monotonic()+3
            try:
                while time.monotonic()<deadline:
                    try:
                        kind,payload=events.get(timeout=.1)
                        if kind=='snapshot':rows.append(payload)
                        elif kind=='fatal':fatal.append(payload)
                    except queue.Empty:pass
            finally:
                worker.stop();worker.join(2)
            self.assertFalse(worker.is_alive());self.assertIsNone(ecu.error)
            self.assertEqual(fatal,[])
            self.assertGreater(worker.invalid_counts.get(0x401,0),0)
            self.assertFalse(any(row['snapshot'].location.spec.frame_id==0x401 for row in rows))
            self.assertTrue(set(ecu.commands).issubset({0xFF,0xF4}))
