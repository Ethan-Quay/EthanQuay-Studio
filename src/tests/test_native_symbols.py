from tests.gui_support import isolated_studio
# -*- coding: utf-8 -*-

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_native_symbols.py
"""Real native fixtures, exact scalar/history decoding, safe pointers, no whitelist."""
import ctypes as C
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import shutil
import sqlite3
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]

FIXTURE = r"""#include <stdint.h>
#include <stdlib.h>
typedef enum { NEG=-2, READY=3 } Mode;
struct __attribute__((packed)) Bits { unsigned int a:3; signed int b:5; unsigned int c:9; };
union Either { uint32_t u; unsigned char bytes[4]; };
struct Record { int arr[2][3]; Mode mode; union Either choice; struct Bits flags; };
struct Node { int value; struct Node *next; };
int scalar=17;
unsigned long long big=0xfedcba9876543210ULL;
static int duplicate=31;
int unreferenced=77;
const int readonly_value=91;
struct Record record={{{1,2,3},{4,5,6}},NEG,{.u=0x12345678},{5,-7,257}};
int *ptr=&scalar;
int *null_ptr=0;
int *bad_ptr=(int *)(uintptr_t)1;
void *opaque=(void *)(uintptr_t)0x12345678;
char *message="native text";
struct Node node={41,&node};
struct Node *node_ptr=&node;
int *heap_ptr=0;
__declspec(dllexport) int Local(int branch) {
 int automatic_stack=1000;
 if(branch) { static int repeated=101; repeated++; return repeated+automatic_stack; }
 else { static int repeated=201; repeated++; return repeated; }
}
__declspec(dllexport) void Init(void) { heap_ptr=malloc(sizeof(int)); *heap_ptr=444; }
__declspec(dllexport) void Step(void) { scalar=23; big++; record.arr[1][2]=66; ptr=null_ptr; *heap_ptr=445; }
__declspec(dllexport) void Done(void) { free(heap_ptr); heap_ptr=0; }
int (*function_ptr)(int)=Local;
"""


class NativeGlobalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sync_runtime import resolve_tool, clean_environment, compiler_response_text
        try: cls.gcc=Path(resolve_tool('gcc', os.environ.get('PUBLIC_SIM_GCC','')))
        except (OSError, RuntimeError, FileNotFoundError) as error: raise unittest.SkipTest(str(error))
        cls.temp=tempfile.TemporaryDirectory(prefix='nvs_globals_')
        cls.root=Path(cls.temp.name)
        cls.source=cls.root/'fixture.c'; cls.source.write_text(FIXTURE,encoding='utf-8')
        cls.second=cls.root/'other.c'; cls.second.write_text('static int duplicate=32;\nint other_value=19;\n',encoding='utf-8')
        cls.dll=cls.root/'PUBLIC_TARGET_HostSim_v2.dll'
        flags=['-std=gnu11','-O0','-g','-gdwarf-5','-ffunction-sections','-fdata-sections']
        for name, args in [('first', [*flags,'-c',str(cls.source),'-o','first.o']), ('second', [*flags,'-c',str(cls.second),'-o','second.o']),
                           ('link',['-shared','first.o','second.o','-Wl,--no-gc-sections','-Wl,--exclude-all-symbols','-o',str(cls.dll)])]:
            rsp=cls.root/(name+'.rsp');rsp.write_text(compiler_response_text(args,cls.root),encoding='utf-8')
            result=subprocess.run([str(cls.gcc),'@'+rsp.name],cwd=cls.root,env=clean_environment((cls.gcc.parent,)),capture_output=True,timeout=60)
            if result.returncode: raise RuntimeError((result.stdout+result.stderr).decode('utf-8','replace'))
        from native_catalog_builder import generate_catalog
        from native_symbols import NativeCatalog
        cls.data=generate_catalog(cls.dll,{str(cls.source):'modules/fixture.c',str(cls.second):'modules/other.c'},cls.root/'global_variables.json')
        cls.catalog=NativeCatalog(cls.data)
        cls.bind_manifest()
        runner=cls.root/'run_fixture.py'
        runner.write_text(r"""import ctypes as C,json,sys
from pathlib import Path
from native_symbols import NativeSampler,NativeValues,load_catalog
from trace_store import TraceWriter,Variable
root=Path(sys.argv[1]);catalog=load_catalog(root);dll=C.CDLL(str(root/'PUBLIC_TARGET_HostSim_v2.dll'))
dll.Init();dll.Local(1);dll.Local(0)
sampler=NativeSampler(dll,catalog);first=sampler.capture();v=NativeValues(catalog,first)
keys=['global.scalar','global.big','global.unreferenced','global.readonly_value','global.ptr','global.ptr.deref',
'global.null_ptr','global.null_ptr.deref','global.bad_ptr','global.bad_ptr.deref','global.opaque','global.message.deref',
'global.function_ptr','global.record.arr[1][2]','global.record.mode','global.record.choice.u',
'global.record.choice.bytes[0]','global.record.flags.a','global.record.flags.b','global.record.flags.c',
'global.node_ptr.deref.value','global.node_ptr.deref.next','global.heap_ptr.deref']
keys += [key for key in catalog.entries if key.startswith('static.')]
result={'values':{key:v[key] for key in keys},'display':{key:v.display(key) for key in keys},'status':{key:v.status(key) for key in keys}}
with TraceWriter(root/'history.sqlite3',[Variable('time','时间','ms','number','fixture')],{'fixture':True},native_catalog=catalog) as writer:
 writer.append(0,0,{'time':0},native_snapshot=first)
 dll.Step();writer.append(1,20,{'time':20},native_snapshot=sampler.capture())
 dll.Done();writer.append(2,40,{'time':40},native_snapshot=sampler.capture())
result['old_after_step']=v['global.scalar'];(root/'result.json').write_text(json.dumps(result),encoding='utf-8')
""",encoding='utf-8')
        env={**os.environ,'PYTHONPATH':os.pathsep.join(str(ROOT/name) for name in ('analysis','core','replay','capture','a2l','tools_pages','build')),'PYTHONIOENCODING':'utf-8'}
        result=subprocess.run([sys.executable,str(runner),str(cls.root)],cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8',timeout=60)
        if result.returncode: raise RuntimeError(result.stdout+result.stderr)
        cls.result=json.loads((cls.root/'result.json').read_text(encoding='utf-8'))

    @classmethod
    def bind_manifest(cls):
        p=cls.root/'global_variables.json'; sha=lambda x:hashlib.sha256(x.read_bytes()).hexdigest()
        (cls.root/'manifest.json').write_text(json.dumps({'global_variables':{'sha256':sha(p),'dll_sha256':sha(cls.dll)}}),encoding='utf-8')

    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    def test_diff_does_not_skip_changed_native_snapshot(self):
        """相同目录下原生快照变化时仍逐变量比较，保留实际整数差异。"""
        from diagnostic_diff import compare_traces
        with tempfile.TemporaryDirectory() as folder:
            baseline = self.root / 'history.sqlite3'
            candidate = Path(folder) / 'candidate.sqlite3'
            shutil.copyfile(baseline, candidate)
            with closing(sqlite3.connect(candidate)) as db:
                earlier = db.execute('SELECT data FROM native_samples WHERE seq=0').fetchone()[0]
                db.execute('UPDATE native_samples SET data=? WHERE seq=1', (earlier,))
                db.commit()
            result = compare_traces(baseline, candidate, Path(folder) / 'diff')
            self.assertEqual(result['variables']['global.scalar']['baseline_first'], 23)
            self.assertEqual(result['variables']['global.scalar']['candidate_first'], 17)

    def test_unused_global_static_and_same_named_lexical_statics_are_kept(self):
        c=self.catalog
        self.assertIn('global.unreferenced',c.entries)
        self.assertEqual(self.data['coverage']['unreadable_roots'],0)
        self.assertEqual(len([r for r in self.data['roots'] if r['name']=='duplicate']),2)
        repeated=[r for r in self.data['roots'] if r['name']=='repeated']
        self.assertEqual(len(repeated),2); self.assertNotEqual(repeated[0]['key'],repeated[1]['key'])
        self.assertFalse(any('automatic_stack' in k for k in c.entries))
        self.assertEqual(len(self.data['compilation_units']),2)

    def test_exact_uint64_arrays_union_enum_and_packed_bitfields(self):
        values=self.result['values']
        for key,expected in {'big':0xfedcba9876543210,'scalar':17,'unreferenced':77,'readonly_value':91,
                             'record.arr[1][2]':6,'record.choice.u':0x12345678,'record.choice.bytes[0]':0x78,
                             'record.mode':-2,'record.flags.a':5,'record.flags.b':-7,'record.flags.c':257}.items():
            self.assertEqual(values['global.'+key],expected,key)
        self.assertIn('NEG',self.result['display']['global.record.mode'])
        self.assertEqual(self.result['old_after_step'],17)

    def test_pointer_addresses_and_safely_captured_pointees(self):
        v=self.result['values'];display=self.result['display'];status=self.result['status']
        self.assertEqual(v['global.ptr.deref'],17)
        self.assertEqual(v['global.null_ptr'],0); self.assertIsNone(v['global.null_ptr.deref'])
        self.assertIn('NULL',status['global.null_ptr.deref'])
        self.assertEqual(v['global.bad_ptr'],1); self.assertIsNone(v['global.bad_ptr.deref'])
        self.assertIn('安全读取失败',status['global.bad_ptr.deref'])
        self.assertEqual(v['global.opaque'],0x12345678)
        self.assertNotIn('global.opaque.deref',self.catalog.entries)
        self.assertNotIn('global.function_ptr.deref',self.catalog.entries)
        self.assertEqual(v['global.node_ptr.deref.value'],41)
        self.assertEqual(v['global.heap_ptr.deref'],444)
        self.assertTrue(display['global.ptr'].startswith('0x'))
        self.assertLess(len(self.catalog.entries),500,'recursive pointer must terminate')

    def test_history_is_portable_exact_and_never_reads_current_dll(self):
        from trace_store import TraceReader
        with TraceReader(self.root/'history.sqlite3') as reader:
            self.assertEqual(reader.bounds()['frames'],3)
            self.assertEqual(reader.at(0)['values']['global.scalar'],17)
            self.assertEqual(reader.at(20)['values']['global.scalar'],23)
            self.assertEqual(reader.at(0)['values']['global.big'],0xfedcba9876543210)
            self.assertEqual(reader.at(20)['values']['global.big'],0xfedcba9876543211)
            self.assertEqual(reader.at(20)['values']['global.heap_ptr.deref'],445)
            self.assertIsNone(reader.at(40)['values']['global.heap_ptr.deref'])
            self.assertEqual(reader.curve(['global.scalar'],0,40),[(0,[17]),(20,[23]),(40,[23])])
            self.assertEqual(reader.at(20,keys=['time'])['values']['time'],20)
            self.assertTrue(any(v.parent=='global.record' for v in reader.variables))

    def test_new_native_variables_can_trigger_breakpoints_in_live_and_history(self):
        from control_channel import parse_condition,condition_matches
        from trace_store import TraceReader
        with TraceReader(self.root/'history.sqlite3') as reader:
            self.assertTrue(condition_matches(parse_condition('global.scalar == 23'),reader.at(20)['values']))
            self.assertTrue(condition_matches(parse_condition('global.big == 0xFEDCBA9876543210'),reader.at(0)['values']))
            self.assertTrue(condition_matches(parse_condition('global.null_ptr == 0x0'),reader.at(0)['values']))
            self.assertFalse(condition_matches(parse_condition('global.bad_ptr.deref == 0'),reader.at(0)['values']))

    def test_dll_and_catalog_binding_rejects_swapped_catalog(self):
        from native_symbols import load_catalog
        path=self.root/'global_variables.json';original=path.read_bytes()
        try:
            path.write_bytes(original+b' ')
            with self.assertRaisesRegex(ValueError,'清单校验'): load_catalog(self.root)
        finally:path.write_bytes(original)
        self.assertEqual(load_catalog(self.root).data['dll_sha256'],self.data['dll_sha256'])

    def test_decoding_size_limit_and_broken_history_are_errors_not_zeros(self):
        from native_symbols import NativeSnapshot,MAX_NATIVE_BYTES
        with self.assertRaises(ValueError): NativeSnapshot.from_blob(zlib.compress(b'X'*(MAX_NATIVE_BYTES+1)))
        with self.assertRaises(ValueError): NativeSnapshot.from_blob(zlib.compress(b'\xff\xff\xff\xff'))
        from native_symbols import NativeValues
        v=NativeValues(self.catalog,NativeSnapshot(0))
        self.assertIsNone(v['global.scalar']);self.assertIn('未在此帧采集',v.status('global.scalar'))


    def test_native_only_curve_uses_historical_bytes_and_rejects_missing_samples(self):
        import sqlite3
        from trace_store import TraceReader
        history=self.root/'history.sqlite3'
        with TraceReader(history) as reader:
            rows=reader.curve(['global.scalar','global.big'],0,20)
            self.assertEqual([row[1][1] for row in rows],[0xfedcba9876543210,0xfedcba9876543211])
        broken=self.root/'missing_native.sqlite3'
        with closing(sqlite3.connect(history)) as source,closing(sqlite3.connect(broken)) as target:source.backup(target)
        with closing(sqlite3.connect(broken)) as target:
            target.execute('DELETE FROM native_samples WHERE seq=1');target.commit()
        with TraceReader(broken) as reader:
            with self.assertRaisesRegex(ValueError,'缺帧'):reader.curve(['global.scalar'],0,20)

    def test_sync_reflects_added_and_removed_actual_c_definitions(self):
        from native_catalog_builder import generate_catalog
        from native_symbols import NativeCatalog
        from sync_runtime import compiler_response_text,clean_environment
        units={str(self.source):'modules/fixture.c',str(self.second):'modules/other.c'}
        rev=self.root/'revision';rev.mkdir(exist_ok=True)
        revised=rev/'fixture.c'
        revised.write_text(FIXTURE.replace('int unreferenced=77;','int newly_added=88;'),encoding='utf-8')
        output=rev/'revised.dll'
        args=['-std=gnu11','-O0','-g','-ffunction-sections','-fdata-sections','-shared',str(revised),str(self.second),'-Wl,--no-gc-sections','-Wl,--exclude-all-symbols','-o',str(output)]
        rsp=rev/'build.rsp';rsp.write_text(compiler_response_text(args,rev),encoding='utf-8')
        result=subprocess.run([str(self.gcc),'@'+rsp.name],cwd=rev,env=clean_environment((self.gcc.parent,)),capture_output=True,timeout=60)
        self.assertEqual(result.returncode,0,(result.stdout+result.stderr).decode('utf-8','replace'))
        data=generate_catalog(output,{str(revised):'modules/fixture.c',str(self.second):'modules/other.c'},rev/'catalog.json')
        new=NativeCatalog(data)
        self.assertIn('global.newly_added',new.entries);self.assertNotIn('global.unreferenced',new.entries)
        self.assertNotEqual(data['dll_sha256'],self.data['dll_sha256'])
        self.assertIn('global.unreferenced',self.catalog.entries,'old catalogue must remain immutable')

    def test_gui_member_search_grouping_removal_exact_values_and_native_curves(self):
        from unittest.mock import patch
        from sim_app import Workbench
        with isolated_studio() as folder:
            app=Workbench(smoke=True)
            try:
                app._attach_debug_trace(self.root/'history.sqlite3',select=True);app._studio_cursor(0)
                self.assertIn('global.scalar',app.debug_definitions)
                app.debug_variable_group.set('全部全局变量');app._debug_variable_group_changed()
                found=app._filtered_variable_values('record.arr[1][2]')
                self.assertEqual(len(found),1);self.assertIn('(global.record.arr[1][2])',found[0])
                app.debug_variable_root.set('global.record')
                members=app._filtered_variable_values('')
                self.assertTrue(any('record.flags.c)' in text for text in members))
                self.assertFalse(any('(global.scalar)' in text for text in members))
                app.debug_variable_group.set('指针/地址');app._debug_variable_group_changed()
                self.assertTrue(any('node_ptr.deref.next)' in text for text in app._filtered_variable_values('')))
                app.debug_condition_key.set('global.big');app.debug_condition_op.set('==');app.debug_condition_value.set('0xFEDCBA9876543210')
                self.assertEqual(app._current_condition()['value'],0xfedcba9876543210)
                app.debug_condition_value.set('18364758544493064720')
                self.assertEqual(app._current_condition()['value'],18364758544493064720)
                app.debug_variable_box.set('global.ptr');app._debug_add_variable()
                app._studio_cursor(0)
                self.assertTrue(str(app.debug_tree.item('global.ptr','values')[1]).startswith('0x'))
                app.debug_tree.selection_set('global.ptr');app._debug_remove_variable()
                self.assertNotIn('global.ptr',app.debug_watch_keys)
                app.debug_tree.selection_set(())
                app.debug_variable_box.set('global.record');app._debug_add_variable()
                self.assertIn('global.record',app.debug_watch_keys);self.assertNotIn('global.record',app.debug_curve_keys)
                for variable,key in zip(app._debug_curve_vars(),['global.big','global.scalar','global.record.arr[1][2]','global.heap_ptr.deref']):variable.set(key)
                app._debug_update_curves();app.update_idletasks();app._studio_cursor(20)
                self.assertEqual(len(app.debug_curve_keys),4)
                self.assertIn('18364758544493064721',app.debug_hover_text.get())
                self.assertTrue(app.debug_canvas.find_withtag('curve'))
            finally:app.destroy()

if __name__=='__main__':unittest.main()
