"""printf file transport and GUI contracts; no formal repository writes."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_printf_console.py
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from printf_console import PrintfTail,MAX_VISIBLE_CHARS,PRINTF_FILENAME
ROOT=Path(__file__).resolve().parents[1]

class PrintfTailTests(unittest.TestCase):
    def test_partial_utf8_and_no_newline_are_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'p.log';p.write_bytes(b'head '+ '局部'.encode('utf-8')[:2]);t=PrintfTail(p)
            self.assertEqual(t.read(),'head ')
            with p.open('ab') as f:f.write('局部'.encode('utf-8')[2:]+b'=17')
            self.assertEqual(t.read(),'局部=17');self.assertEqual(t.read(),'')
            self.assertEqual(t.offset,p.stat().st_size)
    def test_auto_gb_and_explicit_encoding(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'p.log';p.write_bytes('局部变量=5'.encode('gb18030'))
            self.assertEqual(PrintfTail(p).read(final=True),'局部变量=5')
            self.assertEqual(PrintfTail(p,'gb18030').read(final=True),'局部变量=5')
    def test_truncated_file_resets_and_reads_again(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'p.log';p.write_bytes(b'123456');t=PrintfTail(p);self.assertEqual(t.read(),'123456')
            p.write_bytes(b'A');self.assertEqual(t.read(),'A')
    def test_chunk_budget_tail_and_incomplete_final(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'p.log';p.write_bytes(b'123456');t=PrintfTail(p,'utf-8')
            self.assertEqual(t.read(2,final=True),'12');self.assertFalse(t.finished)
            self.assertEqual(t.read(final=True),'3456');self.assertTrue(t.finished)
            self.assertEqual(t.read(final=True),'')
            p.write_bytes(b'123456B');self.assertEqual(t.read(final=True),'B')
    def test_missing_file_does_not_raise(self):
        self.assertEqual(PrintfTail('nonexistent_printf_log_test').read(),'')

class PrintfGuiTests(unittest.TestCase):
    def setUp(self):
        """隔离应用设置和结果目录，真实资源用于构造printf窗口。"""
        self.temp=tempfile.TemporaryDirectory();self.environment=patch.dict(os.environ,{'PUBLIC_SIM_HOME':self.temp.name,'PUBLIC_SIM_DATA_HOME':str(Path(self.temp.name)/'data')});self.environment.start()
        from sim_app import Workbench
        from tests.gui_support import isolated_studio
        self.isolation=isolated_studio();self.isolation.__enter__()
        self.addCleanup(self.isolation.__exit__,None,None,None)
        self.app=Workbench(smoke=True)
    def tearDown(self):
        self.app.destroy();self.environment.stop();self.temp.cleanup()
    def test_auto_attach_and_clear_never_replays_old_text(self):
        root=Path(self.temp.name)/'result';case=root/'001_case';case.mkdir(parents=True);p=case/PRINTF_FILENAME;p.write_text('局部变量=7\n',encoding='utf-8')
        self.app._printf_start(root);self.app._printf_poll();self.assertEqual(self.app.printf_path.get(),str(p))
        self.assertIn('局部变量=7',self.app.printf_text.get('1.0','end'))
        self.app._printf_clear();self.app._printf_poll(read_only=True);self.assertEqual(self.app.printf_text.get('1.0','end-1c'),'')
        with p.open('a',encoding='utf-8') as f:f.write('next=8')
        self.app._printf_poll(read_only=True);self.assertEqual(self.app.printf_text.get('1.0','end-1c'),'next=8')
        self.assertEqual(p.read_text(encoding='utf-8'),'局部变量=7\nnext=8')
    def _record(self,folder):
        from trace_store import TraceWriter,Variable
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/'交互诊断记录.sqlite3'
        with TraceWriter(path,[Variable('time_ms','时间','ms','number','fixture')],{}) as writer:
            writer.append(0,0,{'time_ms':0})
        return path
    def test_loading_history_attaches_sibling_printf_without_running_c(self):
        path=self._record(Path(self.temp.name)/'历史记录')
        log=path.parent/PRINTF_FILENAME;log.write_text('历史局部变量=123'+chr(10),encoding='utf-8')
        before_trace=path.read_bytes();before_log=log.read_bytes()
        self.assertTrue(self.app._attach_debug_trace(path))
        self.assertEqual(self.app.printf_path.get(),str(log.resolve()))
        self.assertIn('历史局部变量=123',self.app.printf_text.get('1.0','end'))
        self.assertIsNone(self.app.process)
        self.assertEqual(path.read_bytes(),before_trace);self.assertEqual(log.read_bytes(),before_log)
    def test_history_without_printf_clears_previous_log_and_explains_missing(self):
        first=self._record(Path(self.temp.name)/'one');second=self._record(Path(self.temp.name)/'two')
        (first.parent/PRINTF_FILENAME).write_text('old_case=1',encoding='utf-8')
        self.assertTrue(self.app._attach_debug_trace(first))
        self.assertIn('old_case=1',self.app.printf_text.get('1.0','end'))
        self.assertTrue(self.app._attach_debug_trace(second))
        self.assertEqual(self.app.printf_path.get(),'');self.assertEqual(self.app.printf_text.get('1.0','end-1c'),'')
        self.assertIn('没有配套',self.app.printf_status.get())
        self.assertFalse((second.parent/PRINTF_FILENAME).exists())
    def _search_log(self,lines,query='变量'):
        p=Path(self.temp.name)/'search.log';p.write_text(chr(10).join([*lines,'']),encoding='utf-8')
        self.app._printf_choose(p);self.app.printf_find_query.set(query);return p
    def test_search_down_up_highlight_and_wrap(self):
        self._search_log(['变量=1','其它=0','变量=2'])
        self.assertEqual(self.app._printf_find(1),'1.0')
        self.assertEqual(self.app._printf_find(1),'3.0')
        ranges=self.app.printf_text.tag_ranges('printf_find_match')
        self.assertEqual(self.app.printf_text.get(*ranges),'变量')
        self.assertEqual(self.app._printf_find(1),'1.0');self.assertIn('循环到开头',self.app.printf_find_status.get())
        self.assertEqual(self.app._printf_find(-1),'3.0');self.assertIn('循环到末尾',self.app.printf_find_status.get())
        self.assertEqual(self.app._printf_find(-1),'1.0')
    def test_search_is_literal_and_case_selection_is_respected(self):
        self._search_log(['VAR[0].x=1','var[0].x=2','VARx0Zx=3'],'var[0].x')
        self.assertEqual(self.app._printf_find(1),'1.0');self.assertEqual(self.app._printf_find(1),'2.0')
        self.app.printf_find_case.set(True)
        self.assertEqual(self.app._printf_find(1),'2.0');self.assertEqual(self.app._printf_find(1),'2.0')
    def test_empty_or_missing_search_never_changes_log_or_control(self):
        p=self._search_log(['existing=7'],'');before=p.read_bytes();offset=self.app.printf_tail.offset
        control=Path(self.temp.name)/'control.json';control.write_text('{"command":"run"}',encoding='utf-8')
        self.app.debug_control_path=control;control_before=control.read_bytes()
        self.assertIsNone(self.app._printf_find(1));self.assertIn('请输入',self.app.printf_find_status.get())
        self.app.printf_find_query.set('not_present')
        self.assertIsNone(self.app._printf_find(-1));self.assertIn('当前显示内容',self.app.printf_find_status.get())
        self.assertFalse(self.app.printf_text.tag_ranges('printf_find_match'))
        self.assertEqual(p.read_bytes(),before);self.assertEqual(control.read_bytes(),control_before)
        self.assertEqual(self.app.printf_tail.offset,offset);self.assertIsNone(self.app.process)
    def test_search_pauses_only_autoscroll_and_tail_keeps_collecting(self):
        p=self._search_log(['变量=1']);self.app.printf_follow.set(True)
        self.assertEqual(self.app._printf_find(),'1.0');self.assertFalse(self.app.printf_follow.get())
        with p.open('a',encoding='utf-8')as stream:stream.write('变量=2'+chr(10))
        self.app._printf_poll(read_only=True)
        self.assertEqual(self.app.printf_tail.offset,p.stat().st_size)
        self.assertIn('变量=2',self.app.printf_text.get('1.0','end'))
        self.assertEqual(self.app._printf_find(1),'2.0');self.assertIsNone(self.app.process)
    def test_search_clear_keeps_query_but_removes_old_match(self):
        p=self._search_log(['变量=1']);self.app._printf_find();self.app._printf_clear()
        self.assertEqual(self.app.printf_find_query.get(),'变量');self.assertFalse(self.app.printf_text.tag_ranges('printf_find_match'))
        self.assertIsNone(self.app._printf_find())
        with p.open('a',encoding='utf-8')as stream:stream.write('变量=2'+chr(10))
        self.app._printf_poll(read_only=True);self.assertEqual(self.app._printf_find(),'1.0')
        self.assertEqual(p.read_text(encoding='utf-8'),chr(10).join(['变量=1','变量=2','']))
    def test_search_switching_file_removes_stale_match(self):
        self._search_log(['变量=1']);self.app._printf_find()
        other=Path(self.temp.name)/'other.log';other.write_text('unrelated=2'+chr(10),encoding='utf-8');self.app._printf_choose(other)
        self.assertIsNone(self.app._printf_find());self.assertFalse(self.app.printf_text.tag_ranges('printf_find_match'))
    def test_search_scope_excludes_trimmed_text_without_claiming_file_absence(self):
        p=self._search_log(['needle-old','x'*MAX_VISIBLE_CHARS],'needle-old')
        for _ in range(5):self.app._printf_poll(read_only=True)
        self.assertLessEqual(len(self.app.printf_text.get('1.0','end-1c')),MAX_VISIBLE_CHARS)
        self.assertIsNone(self.app._printf_find());self.assertIn('不代表完整日志中没有',self.app.printf_find_status.get())
        self.assertTrue(p.read_text(encoding='utf-8').startswith('needle-old'))
    def test_search_buttons_and_keyboard_contract(self):
        self._search_log(['变量=1','变量=2'])
        self.assertEqual(self.app.printf_find_down.cget('text'),'向下查找')
        self.assertEqual(self.app.printf_find_up.cget('text'),'向上查找')
        self.app.printf_find_down.invoke();self.assertEqual(str(self.app.printf_text.tag_ranges('printf_find_match')[0]),'1.0')
        self.assertEqual(self.app._printf_find_key(1),'break');self.assertEqual(str(self.app.printf_text.tag_ranges('printf_find_match')[0]),'2.0')
        self.assertEqual(self.app._printf_find_key(-1),'break');self.assertEqual(str(self.app.printf_text.tag_ranges('printf_find_match')[0]),'1.0')
        self.assertTrue(self.app.printf_find_entry.bind('<Return>'));self.assertTrue(self.app.printf_find_entry.bind('<Shift-Return>'))
    def test_pause_scroll_does_not_pause_data_or_grow_unbounded(self):
        p=Path(self.temp.name)/PRINTF_FILENAME;p.write_bytes(b'x'*(MAX_VISIBLE_CHARS+10000));self.app._printf_choose(p);self.app.printf_follow.set(False)
        for _ in range(5):self.app._printf_poll(read_only=True)
        self.assertEqual(self.app.printf_tail.offset,p.stat().st_size)
        self.assertLessEqual(len(self.app.printf_text.get('1.0','end-1c')),MAX_VISIBLE_CHARS)
        self.assertIsNone(self.app.process)
    def test_printf_page_is_navigable_and_debug_button_exists(self):
        self.app._printf_show();self.assertEqual(self.app.debug_notebook.select(),str(self.app.printf_page))
        self.assertEqual(len(self.app.studio_nav_buttons),len(self.app.debug_notebook.tabs()))
        labels=[]
        def walk(w):
            try:labels.append(w.cget('text'))
            except Exception:pass
            for child in w.winfo_children():walk(child)
        walk(self.app.debug_page);self.assertIn('printf输出',labels)

class NativePrintfTests(unittest.TestCase):
    def test_real_c_printf_partial_unicode_stderr_and_file_stream(self):
        from sync_runtime import resolve_tool,compiler_response_text,clean_environment
        try:gcc=Path(resolve_tool('gcc',os.environ.get('PUBLIC_SIM_GCC','')))
        except (OSError,RuntimeError,FileNotFoundError) as error:self.skipTest('GCC unavailable: '+str(error))
        with tempfile.TemporaryDirectory(prefix='nvs_printf_') as directory:
            root=Path(directory);header=ROOT/'compat/host_printf.h';implementation=ROOT/'compat/host_printf.c'
            fixture=root/'fixture.c';fixture.write_text(r'''#include <stdio.h>
#include <wchar.h>
__declspec(dllexport) int Emit(void) {
 int result=printf("局部变量=%d float=%.2f\n",17,1.25);
 puts("literal puts");fprintf(stderr,"stderr=%d",23);printf(" partial");putchar('\n');
 return result>0?0:1;
}
__declspec(dllexport) int FileOutput(const wchar_t *path) {
 FILE *f=_wfopen(path,L"wb");if(!f)return 1;
 fprintf(f,"regular file unaffected");fclose(f);return 0;
}
''',encoding='utf-8')
            env=clean_environment((gcc.parent,))
            def build(name,args):
                rsp=root/(name+'.rsp');rsp.write_text(compiler_response_text(args,root),encoding='utf-8')
                result=subprocess.run([str(gcc),'@'+rsp.name],cwd=root,env=env,capture_output=True,timeout=60)
                self.assertEqual(result.returncode,0,(result.stdout+result.stderr).decode('utf-8',errors='replace'))
            build('implementation',['-std=gnu11','-DHOSTSIM_PRINTF_IMPLEMENTATION=1','-c',str(implementation),'-o',str(root/'printf.o')])
            build('fixture',['-std=gnu11','-O0','-finput-charset=UTF-8','-include',str(header),'-c',str(fixture),'-o',str(root/'fixture.o')])
            build('link',['-shared',str(root/'printf.o'),str(root/'fixture.o'),'-o',str(root/'fixture.dll')])
            # Isolate native faults and release the DLL before TemporaryDirectory cleanup on Windows.
            runner=root/'run_fixture.py'
            runner.write_text("""import ctypes as C,json,sys
from pathlib import Path
root=Path(sys.argv[1]);dll=C.CDLL(str(root/'fixture.dll'))
dll.HostV2_SetPrintfLog.argtypes=[C.c_wchar_p];dll.HostV2_SetPrintfTime.argtypes=[C.c_uint32];dll.FileOutput.argtypes=[C.c_wchar_p]
path=root/'中文局部变量printf.log'
assert dll.HostV2_SetPrintfLog(str(path))==0
assert dll.HostV2_SetPrintfTime(40)==0
assert dll.Emit()==0
other=root/'regular.txt'
assert dll.FileOutput(str(other))==0
assert dll.HostV2_ClosePrintfLog()==0
assert dll.HostV2_SetPrintfLog(str(root/'missing'/'bad.log'))!=0
""",encoding='utf-8')
            result=subprocess.run([sys.executable,str(runner),str(root)],capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,(result.stdout+result.stderr).decode('utf-8',errors='replace'))
            path=root/'中文局部变量printf.log';text=path.read_text(encoding='utf-8')
            self.assertEqual(text,'局部变量=17 float=1.25\nliteral puts\nstderr=23 partial\n')
            indexes=[json.loads(line) for line in Path(str(path)+'.index.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertTrue(indexes);self.assertTrue(all(x['time_ms']==40 for x in indexes));self.assertEqual(sum(x['bytes'] for x in indexes),path.stat().st_size)
            self.assertTrue(any(x['stream']=='stderr' for x in indexes))
            self.assertEqual((root/'regular.txt').read_text(),'regular file unaffected')
