"""A2L generation against real ELF/DWARF bytes, bad builds and embedded GUI behavior."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_a2l_generation.py
import contextlib
import hashlib
import json
import os
from pathlib import Path
from queue import Empty
import struct
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from a2l_generator import GenerationError, Measurement, generate, hex_records, publish_pair, render_measurement
from a2l_runtime import A2LJob, A2LRequest, read_result, validate_request


def ihex(address, kind, data=b''):
    raw=bytes([len(data)])+address.to_bytes(2,'big')+bytes([kind])+data
    return ':'+(raw+bytes([-sum(raw)&255])).hex().upper()


def fixture(folder, *, byte_count=67, storage=68, symbol_size=None, address=0x70001000, dwarf_address=None, machine=44):
    """Small MCU ELF with DWARF union byte[67] occupying 68 aligned bytes."""
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    # DWARF4 abbreviations: CU, byte type, array, bound, union, member, variable.
    abbrev=bytes.fromhex('01 11 01 00 00 02 24 00 03 08 0b 0b 3e 0b 00 00 '
        '03 01 01 49 13 00 00 04 21 00 37 0b 00 00 '
        '05 17 01 03 08 0b 0b 00 00 06 0d 00 03 08 49 13 00 00 '
        '07 34 00 03 08 49 13 02 18 00 00 00')
    dies=bytearray(b'\x01')
    base=11+len(dies);dies+=b'\x02uint8\0\x01\x08'
    array=11+len(dies);dies+=b'\x03'+struct.pack('<I',base)+b'\x04'+bytes([byte_count])+b'\0'
    union=11+len(dies);dies+=b'\x05Pool\0'+bytes([storage])+b'\x06byte\0'+struct.pack('<I',array)+b'\0'
    dies+=b'\x07TEST_pool\0'+struct.pack('<I',union)+b'\x05\x03'+struct.pack('<I',address if dwarf_address is None else dwarf_address)+b'\0'
    info=struct.pack('<IHI B',len(dies)+7,4,0,4)+dies
    names=['','.data','.bss','.debug_abbrev','.debug_info','.symtab','.strtab','.shstrtab']
    shstr=b'\0';name_offsets={}
    for name in names[1:]:name_offsets[name]=len(shstr);shstr+=name.encode()+b'\0'
    syms=bytes(16)+struct.pack('<IIIBBH',1,address,storage if symbol_size is None else symbol_size,0x11,0,2)
    contents={1:b'ABCD',3:abbrev,4:info,5:syms,6:b'\0TEST_pool\0',7:shstr}
    image=bytearray(84);offsets={}
    for index,data in contents.items():
        while len(image)%4:image+=b'\0'
        offsets[index]=len(image);image+=data
    while len(image)%4:image+=b'\0'
    shoff=len(image);image+=bytes(40)
    for index,name in enumerate(names[1:],1):
        stype=8 if index==2 else 2 if index==5 else 3 if index in (6,7) else 1
        flags=3 if index in (1,2) else 0
        size=storage if index==2 else len(contents[index])
        image+=struct.pack('<IIIIIIIIII',name_offsets[name],stype,flags,
                           address if index==2 else 0x80000000 if index==1 else 0,
                           offsets.get(index,0),size,6 if index==5 else 0,1 if index==5 else 0,4,16 if index==5 else 0)
    image[:52]=struct.pack('<16sHHIIIIIHHHHHH',b'\x7fELF\x01\x01\x01'+bytes(9),2,machine,1,0,52,shoff,0,52,32,1,40,len(names),7)
    image[52:84]=struct.pack('<IIIIIIII',1,offsets[1],0x80000000,0x80000000,4,4,4,4)
    elf=folder/'firmware.elf';elf.write_bytes(image)
    mapping=folder/'firmware.map';mapping.write_text(f'| TEST_pool | 0x{address:X} |\n',encoding='utf-8')
    hexfile=folder/'firmware.hex';hexfile.write_text('\n'.join([ihex(0,4,b'\x80\x00'),ihex(0,0,b'ABCD'),ihex(0,1)])+'\n',encoding='ascii')
    template=folder/'protocol.a2l.in';template.write_text('@@BUILD_INFO@@\nASAP2_VERSION 1 71\n/begin PROJECT Test ""\n/begin MODULE Test ""\n@@MEASUREMENTS@@\n/end MODULE\n/end PROJECT\n',encoding='utf-8')
    return A2LRequest(elf,mapping,hexfile,template,folder/'output.a2l')


def run(request,**kwargs):
    return generate(request.elf,request.map,request.hex,request.protocol,request.output,
                    request.pattern,protected_repo=request.protected_repo,**kwargs)


class A2LGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name);self.req=fixture(self.folder)

    def test_actual_dwarf_byte_length_excludes_alignment_padding_and_receipt_matches(self):
        before={name:hashlib.sha256(getattr(self.req,name).read_bytes()).hexdigest() for name in ('elf','map','hex','protocol')}
        progress=[];report=run(self.req,progress=progress.append)
        self.assertEqual(report['measurement_count'],1);self.assertEqual(report['hex_verified_bytes'],4)
        self.assertEqual(report['measurements'],[{'name':'TEST_pool','address':0x70001000,'length':67,'storage_size':68}])
        self.assertIn('MATRIX_DIM 67',self.req.output.read_text(encoding='utf-8'))
        self.assertEqual(read_result(self.req),report);self.assertGreaterEqual(len(progress),4)
        for name,digest in before.items():self.assertEqual(hashlib.sha256(getattr(self.req,name).read_bytes()).hexdigest(),digest)

    def test_map_mismatch_and_ambiguity_publish_nothing(self):
        for text in ('| TEST_pool | 0x70002000 |','| TEST_pool | 0x70001000 |\n| TEST_pool | 0x70002000 |'):
            self.req.map.write_text(text,encoding='utf-8')
            with self.assertRaisesRegex(GenerationError,'MAP'):run(self.req)
            self.assertFalse(self.req.output.exists())

    def test_missing_dwarf_is_rejected(self):
        raw=self.req.elf.read_bytes().replace(b'.debug_info',b'.debug_xnfo')
        self.req.elf.write_bytes(raw)
        with self.assertRaisesRegex(GenerationError,'DWARF'):run(self.req)

    def test_packaged_assets_are_complete_and_independent_of_formal_tools(self):
        from build_gui_exe import copy_a2l_assets
        engine=self.folder/'engine'
        from sim_runtime import home
        with patch('build_gui_exe.ROOT',home()):
            result=copy_a2l_assets(engine)
        self.assertFalse(result['requires_external_generator'])
        for relative,digest in result['files_sha256'].items():
            self.assertEqual(hashlib.sha256((engine/relative).read_bytes()).hexdigest(),digest)
        protocol=(engine/'assets/a2l/novosns_tricore.a2l.in').read_text(encoding='utf-8-sig')
        self.assertEqual(protocol.count('@@MEASUREMENTS@@'),1)
        self.assertEqual(protocol.count('@@BUILD_INFO@@'),1)
        self.assertNotIn('/begin MEASUREMENT',protocol)

    def test_wrong_architecture_is_rejected(self):
        self.req=fixture(self.folder,machine=3)
        with self.assertRaisesRegex(GenerationError,'TriCore'):run(self.req)

    def test_symbol_storage_must_match_dwarf_and_location(self):
        for options,match in (({'symbol_size':67},'storage'),({'dwarf_address':0x70002000},'address'),({'byte_count':69},'exceeds')):
            self.req=fixture(self.folder,**options)
            with self.assertRaisesRegex(GenerationError,match):run(self.req)

    def test_no_matching_symbols(self):
        from dataclasses import replace
        self.req=replace(self.req,pattern='missing_pool')
        with self.assertRaisesRegex(GenerationError,'No linked'):run(self.req)

    def test_hex_mismatch_overlap_missing_coverage_and_eof(self):
        samples=[([ihex(0,0,b'ABCE'),ihex(0,1)],'differs'),
                 ([ihex(0,0,b'ABCD'),ihex(0,0,b'ABCD'),ihex(0,1)],'overlapping'),
                 ([ihex(0,0,b'AB'),ihex(0,1)],'cover'),
                 ([ihex(0,0,b'ABCD')],'EOF'),
                 ([ihex(0,0,b'ABCD'),ihex(0,1),ihex(0,0,b'ABCD')],'after EOF')]
        for rows,match in samples:
            self.req.hex.write_text('\n'.join([ihex(0,4,b'\x80\x00'),*rows])+'\n',encoding='ascii')
            with self.assertRaisesRegex(GenerationError,match):run(self.req)
            self.assertFalse(self.req.output.exists())

    def test_hex_checksum_and_unknown_address(self):
        self.req.hex.write_text(':040000004142434400\n:00000001FF\n',encoding='ascii')
        with self.assertRaisesRegex(GenerationError,'checksum'):run(self.req)
        self.req.hex.write_text('\n'.join([ihex(0,4,b'\x90\x00'),ihex(0,0,b'ABCD'),ihex(0,1)]),encoding='ascii')
        with self.assertRaisesRegex(GenerationError,'unique ELF'):run(self.req)

    def test_template_rejects_missing_duplicate_markers_and_old_definitions(self):
        original=self.req.protocol.read_text(encoding='utf-8')
        for text in (original.replace('@@BUILD_INFO@@',''),original+'@@MEASUREMENTS@@',
                     original+'\n/begin MEASUREMENT stale ""',original+'\n/begin CHARACTERISTIC stale ""'):
            self.req.protocol.write_text(text,encoding='utf-8')
            with self.assertRaises(GenerationError):run(self.req)
            self.assertFalse(self.req.output.exists())

    def test_parallel_input_change_does_not_publish(self):
        def progress(message):
            if '复核' in message:self.req.map.write_text('| TEST_pool | 0x70002000 |',encoding='utf-8')
        with self.assertRaisesRegex(GenerationError,'Input changed'):run(self.req,progress=progress)
        self.assertFalse(self.req.output.exists())

    def test_existing_outputs_are_preserved(self):
        for target in (self.req.output,self.req.output.with_suffix('.generation.json')):
            target.write_text('preserve',encoding='utf-8')
            with self.assertRaisesRegex(GenerationError,'已存在'):run(self.req)
            self.assertEqual(target.read_text(encoding='utf-8'),'preserve');target.unlink()

    def test_pair_publish_rolls_back_when_receipt_exists(self):
        receipt=self.req.output.with_suffix('.generation.json');receipt.write_text('preserve',encoding='utf-8')
        with self.assertRaises(FileExistsError):publish_pair(self.req.output,'new',{})
        self.assertFalse(self.req.output.exists());self.assertEqual(receipt.read_text(encoding='utf-8'),'preserve')
        self.assertEqual(list(self.folder.glob('.a2l-*')),[])

    def test_repo_and_output_input_collision_are_blocked(self):
        from dataclasses import replace
        req=replace(self.req,protected_repo=str(self.folder))
        with self.assertRaisesRegex(ValueError,'正式仓库'):run(req)
        with self.assertRaisesRegex(ValueError,'正式仓库'):validate_request(req)
        req=replace(self.req,output=self.req.protocol)
        with self.assertRaises(ValueError):run(req)

    def test_invalid_request_does_not_start_child(self):
        from dataclasses import replace
        job=A2LJob(replace(self.req,pattern='['))
        with patch('a2l_runtime.subprocess.Popen') as child:
            with self.assertRaises(ValueError):job.start()
            child.assert_not_called()

    def test_subprocess_generates_real_fixture_without_network_or_external_generator(self):
        # Uses the same shipped worker path and normal Python as the GUI.
        from sim_runtime import home
        self.req=fixture(self.folder/'中文 构建 文件')
        job=A2LJob(self.req,tool_home=home());job.start();job.thread.join(30)
        self.assertFalse(job.thread.is_alive())
        events=[]
        while not job.events.empty():events.append(job.events.get_nowait())
        self.assertEqual(events[-1][0],'done',events)
        self.assertEqual(events[-1][1]['measurements'][0]['length'],67)
        self.assertTrue(job.shutdown())

    def test_cancelling_running_child_reaps_process(self):
        from sim_runtime import home
        from sync_runtime import resolve_python
        python,info=resolve_python(home())
        worker=self.folder/'worker';worker.mkdir()
        (worker/'a2l_runtime.py').write_text('import time;print("ready",flush=True);time.sleep(30)',encoding='utf-8')
        job=A2LJob(self.req,tool_home=worker)
        with patch('a2l_runtime.resolve_python',return_value=(python,info)), patch('a2l_runtime.__file__',str(worker/'a2l_runtime.py')):
            job.start();deadline=time.monotonic()+10;ready=False
            while time.monotonic()<deadline and not ready:
                try:ready=job.events.get(timeout=.1)==('log','ready')
                except Empty:pass
            self.assertTrue(ready)
            self.assertTrue(job.shutdown(timeout=3))
        self.assertIsNotNone(job.process.poll())
        self.assertFalse(self.req.output.exists())
        kinds=[]
        while not job.events.empty():kinds.append(job.events.get_nowait()[0])
        self.assertEqual(kinds[-1],'cancelled')

    def test_cancel_owns_only_its_child_and_has_no_success_output(self):
        from sim_runtime import home
        job=A2LJob(self.req,tool_home=home())
        with patch('a2l_runtime.resolve_python',side_effect=lambda *a:(time.sleep(.15),None)):
            job.start();job.shutdown(timeout=2)
        self.assertFalse(job.thread.is_alive());self.assertFalse(self.req.output.exists())
        kinds=[]
        while not job.events.empty():kinds.append(job.events.get_nowait()[0])
        self.assertEqual(kinds[-1],'cancelled')

    def test_changed_a2l_is_not_accepted(self):
        run(self.req);self.req.output.write_text('changed',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'哈希'):read_result(self.req)


class A2LGuiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.env=patch.dict(os.environ,{'PUBLIC_SIM_DATA_HOME':str(self.folder)});self.env.start();self.addCleanup(self.env.stop)
        self.root=tk.Tk();self.root.withdraw();self.addCleanup(self.root.destroy)
        from board_acceptance import make_console
        self.console=make_console(self.root,'',self.folder)
        formal=self.folder/'formal'
        (formal/'Public Studio').mkdir(parents=True)
        (formal/'PUBLIC_PROTOCOL.md').write_text('测试项目',encoding='utf-8')
        (formal/'PUBLIC_TARGET/USS_BASE').mkdir(parents=True)
        self.console.studio.repo=tk.StringVar(self.root,str(formal))
        self.console.studio.sync_python=tk.StringVar(self.root,'')
        self.console.studio.board_console=self.console
        from a2l_ui import A2LGeneratorPage
        self.window=A2LGeneratorPage(self.root,studio=self.console.studio)
        self.window.pack(fill='both',expand=True)
        self.root.update()

    def fill(self,req):
        for name in self.window.fields:self.window.fields[name].set(str(getattr(req,name)))

    def test_embedded_page_does_not_create_extra_window_or_board_button(self):
        self.assertIs(self.window.winfo_toplevel(),self.root)
        self.assertFalse(hasattr(self.console,'a2l_generate_button'))
        self.assertIn('PUBLIC_TARGET',self.window.fields['elf'].get())
        self.assertNotIn('formal',str(Path(self.window.fields['output'].get()).parent))

    def test_studio_navigation_preserves_pending_a2l_input(self):
        """按页面身份导航；工程与环境页已移出主导航，导航数与页签数一致，切页后仍保留A2L输入和来源作者页面。"""
        from sim_app import Workbench
        with tempfile.TemporaryDirectory() as folder:
            with patch('sim_app.state_dir',return_value=Path(folder)),patch('project_context.state_dir',return_value=Path(folder)):
                app=Workbench(smoke=True)
                try:
                    index=app.debug_notebook.index(app.a2l_page)
                    app.studio_nav_buttons[index].invoke();app.update()
                    self.assertEqual(app.debug_notebook.tab(index,'text'),'生成A2L')
                    self.assertEqual(app.debug_notebook.select(),str(app.a2l_page))
                    page_labels=[app.debug_notebook.tab(tab,'text') for tab in app.debug_notebook.tabs()]
                    nav_labels=[button.cget('text').split('   ',1)[1].replace(' ','') for button in app.studio_nav_buttons]
                    self.assertEqual(nav_labels,[label.replace(' ','') for label in page_labels])
                    self.assertEqual(page_labels[12],'USS Log解析')
                    self.assertEqual(page_labels[13],'生成A2L')
                    app.a2l_page.fields['output'].set('my_pending_result.a2l')
                    app._studio_nav(0);app._studio_nav(index);app.update()
                    self.assertEqual(app.a2l_page.fields['output'].get(),'my_pending_result.a2l')
                    labels={app.debug_notebook.tab(item,'text') for item in app.debug_notebook.tabs()}
                    self.assertTrue({'SDW 参数计算','关于与版权'}.issubset(labels));self.assertNotIn('工程与环境',labels)
                    self.assertEqual(len(app.studio_nav_buttons),len(app.debug_notebook.tabs()))
                finally:app.destroy()

    def test_finished_thread_remains_busy_until_terminal_event_consumed(self):
        """工作线程结束后，页面必须先处理原任务结果才能再启动。"""
        from queue import Queue
        from unittest.mock import Mock
        job = Mock()
        job.thread.is_alive.return_value = False
        job.events = Queue()
        job.events.put(('error', 'fixture failure'))
        self.window.job = job
        self.window._job_active = True
        with patch.object(self.window, '_clear_result') as clear:
            self.window.start()
        clear.assert_not_called()
        with patch.object(self.window, '_schedule'):
            self.window._poll()
        self.assertFalse(self.window._job_active)
        self.assertIn('fixture failure', self.window.log.get('1.0', 'end'))

    def test_public_model_a2l_autofill_uses_tasking_project_hex_name(self):
        """EthanQuay_EXAMPLE_MODEL的ELF artifact与TASKING项目名HEX各自按真实输出定位。"""
        from project_context import build_inputs
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / 'repo'
            (repo / '.git').mkdir(parents=True)
            project = repo / 'EthanQuay_EXAMPLE_MODEL'
            (project / 'USS_BASE').mkdir(parents=True)
            (project / 'EthanQuay_Driver_Lib').mkdir()
            debug = project / 'Debug'
            debug.mkdir(parents=True)
            (project / '.project').write_text('<projectDescription><name>EthanQuay_EXAMPLE_MODEL</name></projectDescription>',
                                              encoding='utf-8')
            (debug / 'PUBLIC_TARGET.elf').write_bytes(b'elf')
            (debug / 'PUBLIC_TARGET.map').write_bytes(b'map')
            (debug / 'EthanQuay_EXAMPLE_MODEL.hex').write_bytes(b'hex')

            result = build_inputs(repo)

            self.assertEqual(result['elf'], debug / 'PUBLIC_TARGET.elf')
            self.assertEqual(result['map'], debug / 'PUBLIC_TARGET.map')
            self.assertEqual(result['hex'], debug / 'EthanQuay_EXAMPLE_MODEL.hex')
            self.assertTrue(all(path.is_file() for path in result.values()))

    def test_choosing_elf_updates_sibling_build_files(self):
        elf=self.folder/'中文 固件.elf'
        with patch('a2l_ui.filedialog.askopenfilename',return_value=str(elf)):self.window.choose('elf')
        for name in ('elf','map','hex'):self.assertEqual(self.window.fields[name].get(),str(elf.with_suffix('.'+name)))

    def test_choosing_public_model_elf_uses_project_named_hex(self):
        """手动选择当前EthanQuay ELF时仍使用TASKING项目名生成的HEX文件。"""
        from pathlib import Path
        elf=Path(self.folder.name)/'EthanQuay_EXAMPLE_MODEL/Debug/PUBLIC_TARGET.elf'
        linker_map=elf.with_suffix('.map')
        firmware_hex=elf.parent/'EthanQuay_EXAMPLE_MODEL.hex'
        self.window.studio.repo.set(str(self.folder.name))
        with patch('a2l_ui.build_inputs',return_value={
                 'elf':elf,'map':linker_map,'hex':firmware_hex}):
            with patch('a2l_ui.filedialog.askopenfilename',return_value=str(elf)):
                self.window.choose('elf')
        self.assertEqual(self.window.fields['map'].get(),str(linker_map))
        self.assertEqual(self.window.fields['hex'].get(),str(firmware_hex))

    def test_gui_rejects_export_inside_formal_repo(self):
        req=fixture(self.folder/'input');self.fill(req)
        self.window.fields['output'].set(str(self.folder/'formal/output.a2l'))
        with patch('a2l_ui.messagebox.showerror') as error:
            self.window.start();self.assertEqual(error.call_count,1)
        self.assertIn('正式仓库',self.window.status.get())

    def test_real_async_generation_updates_results_without_blocking_tk(self):
        req=fixture(self.folder/'input');self.fill(req);self.window.start()
        ticks=0;deadline=time.monotonic()+30
        while self.window.report is None and time.monotonic()<deadline:
            self.root.update();ticks+=1;time.sleep(.01)
            if str(self.window.generate_button['state'])=='normal':break
        self.assertIsNotNone(self.window.report,self.window.log.get('1.0','end'))
        self.assertGreater(ticks,1);self.assertEqual(len(self.window.tree.get_children()),1)
        self.assertIn('未满足',self.window.log.get('1.0','end'))
        self.assertEqual(str(self.window.apply_button['state']),'disabled')

    def full_capture_result(self):
        from board_tools.replay_capture_core import ALL_CAPTURE_SPECS
        req=fixture(self.folder/'input');report=run(req)
        items=[Measurement(spec.symbol_candidates[0],0x70001000+index*0x100,spec.pool_length,spec.pool_length)
               for index,spec in enumerate(ALL_CAPTURE_SPECS)]
        content='\n'.join(map(render_measurement,items));req.output.write_text(content,encoding='utf-8',newline='\n')
        report['measurements']=[dict(name=i.name,address=i.address,length=i.length,storage_size=i.storage_size)for i in items]
        report['measurement_count']=len(items);report['a2l_sha256']=hashlib.sha256(content.encode()).hexdigest()
        req.output.with_suffix('.generation.json').write_text(json.dumps(report),encoding='utf-8')
        self.window.job=SimpleNamespace(request=req,events=__import__('queue').Queue(),shutdown=lambda *a,**k:True)
        self.window._done(report)
        return req

    def test_unbound_capture_format_cannot_unlock_current_project(self):
        """格式齐备只允许发起绑定校验；缺少当前构建绑定仍不能应用或连接。"""
        self.full_capture_result()
        self.assertEqual(str(self.window.apply_button['state']),'normal')
        with patch.object(self.console.studio,'_save') as save,patch('a2l_ui.messagebox.showerror') as error:
            self.assertFalse(self.window.apply());error.assert_called_once();save.assert_not_called()
        self.assertEqual(self.console.a2l_var.get(),'')

    def test_apply_while_connected_is_blocked(self):
        self.full_capture_result();self.console.worker=object()
        try:
            with patch('a2l_ui.messagebox.showinfo') as info:
                self.assertFalse(self.window.apply());info.assert_called_once()
            self.assertEqual(self.console.a2l_var.get(),'')
        finally:self.console.worker=None

    def test_apply_after_file_change_is_blocked(self):
        req=self.full_capture_result();req.output.write_text('tampered',encoding='utf-8')
        with patch('a2l_ui.messagebox.showerror') as error:
            self.assertFalse(self.window.apply());error.assert_called_once()
        self.assertEqual(self.console.a2l_var.get(),'')

    def test_destroying_page_cancels_its_generator(self):
        fake=SimpleNamespace(shutdown=lambda timeout=0:True)
        with patch.object(fake,'shutdown',return_value=True) as stop:
            self.window.job=fake;self.window.destroy();self.assertTrue(stop.called)
        self.assertFalse(self.window.winfo_exists())


if __name__=='__main__':unittest.main(verbosity=2)
