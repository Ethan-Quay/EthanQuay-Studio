# -*- coding: utf-8 -*-
"""V2宿主边界、来源、黄金CAN及Excel测试。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_v2.py
import argparse
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import os
import uuid
import unittest
from unittest import mock
sys.path.append(str(Path(__file__).resolve().parents[1]))
from sim_runtime import home,command,hidden_flags
ROOT=home()
sys.path.append(str(ROOT))
from replay_v2 import HostV2,default_dbc,sha,frames
from excel_report_v2 import ExcelReport,SCHEMAS,safe_cell,write_table
from openpyxl import load_workbook
from tests.test_output_selection import OutputTests
from tests.test_output_naming import NamingTests
from tests.test_replay_inputs import InputTests

def can301(speed=-3.7,steer=-12.6,yaw=-4.5):
    """合成明确标记的48字节黄金输入；按真实CAN位契约；文档B16为第16字节（Python索引15），不代表实车录制。"""
    data=bytearray(48);v=round((speed+100)*10);data[10]=v>>6;data[11]=(v&63)<<2|1
    v=round((steer+780)*10);data[6]=v>>8;data[7]=v&255
    v=round((yaw+300)*100);data[16]=v>>8;data[17]=v&255
    data[12]=0xC0|1|(1<<2)|(1<<4);data[13]=0xFF;data[14]=3<<4;data[15]=7
    data[20]=0x80|((10000>>8)&127);data[21]=10000&255
    return bytes(data)

def assert_fidelity_sources(manifest):
    """Validate actual compilation coverage, not an obsolete fixed C-file count."""
    sources=manifest['sources']
    assert len(sources)==len(set(sources)), '重复编译源文件'
    required={
        'Modules/uss/interface/USS_Interface.c',
        'Modules/uss/interface/USS_Interface_vehicle.c',
        'Modules/uss/interface/USS_Interface_Sensor.c',
        'Modules/algo/pdc/PDC_InputData/PDC_RawSnsBridge.c',
        'Modules/algo/pdc/PDC_Detect/PDC_Detect.c',
        'Modules/algo/sdw/SDW_prg.c',
        'ASWC/Ult_Device_Manage/SnsRawDataHandle/SnsRawData_Prg.c',
        'ASWC/Ult_Device_Manage/SnsRawDataHandle/SnsRawData_cfg.c',
        'Modules/algo/adapt/adapt_rawsns.c',
    }
    assert required.issubset(sources), '缺少正式接口/算法源文件: '+str(sorted(required-set(sources)))
    assert sum('/cep/' in x for x in sources)>=7, 'DECE编译覆盖不足'
    recorded={item['relative'] for item in manifest['files']}
    assert all(path.endswith('.c') and path in recorded for path in sources), '源文件未纳入编译快照'

def child(name):
    """每个测试独立DLL冷启动，结果仅打印结构化证据，失败抛异常。"""
    host=HostV2('strict' if name=='snapshot_strict' else 'controlled');dll=host.dll
    if name=='arguments':
        assert dll.HostV2_Init(0)==-1
        assert dll.HostV2_SetCan(0x301,None,48,0)==-1
        data=(C.c_uint8*48)();assert dll.HostV2_SetCan(0x301,data,47,0)==-1
        assert dll.HostV2_SetCan(0x999,data,48,0)==-4
        assert dll.HostV2_SetRaw(2,0,None,42,0)==-1
        output=(C.c_double*24)(*([12345]*24));assert dll.HostV2_ReadSchema(1,0,0,output,23)==-1;assert list(output)==[12345]*24
        assert dll.HostV2_ReadSchema(99,0,0,output,24)==-8;assert list(output)==[12345]*24
        assert dll.HostV2_ReadSchema(1,2,0,output,24)==-1
        pools=(C.c_uint8*201)();assert dll.HostV2_Tick(20,pools,200)==-1
        host.tick(20);assert dll.HostV2_Tick(19,pools,201)==-3
        assert dll.HostV2_SetOdo(None,3)==-1
        assert dll.HostV2_SetOdo((C.c_float*3)(float('nan'),0,0),3)==-1
    elif name=='can_golden':
        host.can(0x301,can301(),0);pools,v=host.tick(0)
        assert v[1:3]==[3.0,1.0],v
        assert math.isclose(v[3],-3.7,abs_tol=0.0001),v
        assert v[4:6]==[37.0,370.0],v
        assert math.isclose(v[6],-12.6,abs_tol=0.0001) and v[7]==-13,v
        assert math.isclose(v[8],-4.5,abs_tol=0.0001) and math.isclose(v[9],-4.5,abs_tol=0.0001),v
        assert v[10]==1 and v[11]==0,v
        data=bytearray(can301());data[13]&=~(1<<4);data[15]&=~1;host.can(0x301,bytes(data),20);_,v=host.tick(20)
        assert v[2]==-1 and v[4:6]==[0.0,0.0] and v[10]==0,v
    elif name=='odo_units':
        assert host.manifest['odo_coordinate_unit']=='mm'
        host.can(0x301,can301(),0)
        values=[0]*42;values[2]=1;values[7]=1;values[4]=1;values[8]=600;values[12]=20000;values[40]=65535
        host.odo({'Car_Odo_X':1250,'Car_Odo_Y':-250,'Car_Odo_YawAngle':0.5})
        host.raw(0,2,values,0);host.tick(0,vehicle=False);a=host.tracking(0,2)
        assert a[20:22]==[1250.0,-250.0],a
        host.odo({'Car_Odo_X':1270,'Car_Odo_Y':-250,'Car_Odo_YawAngle':0.5});values[7]=2
        host.raw(0,2,values,20);host.tick(20,vehicle=False);b=host.tracking(0,2)
        assert abs(abs(b[2])-20.0)<0.001,b
        for index in [6,8,11,14,17]:assert b[index] in (0,1),b
        out=(C.c_double*22)(*([12345]*22))
        assert dll.HostV2_ReadTracking(-1,0,out,22)==-1 and list(out)==[12345]*22
        assert dll.HostV2_ReadTracking(0,6,out,22)==-1 and list(out)==[12345]*22
        assert dll.HostV2_ReadTracking(0,0,None,22)==-1
        assert dll.HostV2_ReadTracking(0,0,out,21)==-1 and list(out)==[12345]*22
    elif name in ('snapshot','snapshot_strict'):
        values=(C.c_double*11)(3,24,1,-0.06,1,1,31,2686,234,234,0)
        assert dll.HostV2_SetVehicleSnapshot(None,11,0)==-1
        assert dll.HostV2_SetVehicleSnapshot(values,10,0)==-1
        invalid=(C.c_double*11)(3,24,1,float('nan'),1,1,31,2686,234,234,0)
        assert dll.HostV2_SetVehicleSnapshot(invalid,11,0)==-1
        assert dll.HostV2_SetVehicleSnapshot(values,11,0)==0
        _,v=host.tick(0)
        if name=='snapshot_strict':assert v[2]==-1 and v[10]==0 and v[11]==-1,v
        else:
            assert v[2]==3 and v[4:6]==[24,240] and v[10]==1 and v[11]==-1,v
            assert v[7]==1 and math.isclose(v[9],-0.06,abs_tol=1e-5),v
            host.tick(220);_,v=host.tick(240);assert v[2]==-1 and v[10]==0,v
            host.can(0x301,can301(),260);host.vehicle_snapshot(dict(zip(['Car_Gear','Car_Spd','Car_Steering_Angle','Car_YawRate','Car_RL_Wheel_Dir','Car_RR_Wheel_Dir','Car_RL_Wheel_Pulse','Car_RR_Wheel_Pulse','Car_RL_Wheel_Spd','Car_RR_Wheel_Spd','Car_OutTemp'],list(values))),260)
            _,v=host.tick(260);assert v[2]==1 and v[4:6]==[37,370],v
    elif name=='pool':
        prior={}
        for tick in range(0,201,20):
            pools,v=host.tick(tick)
            for ident,pool in zip([0x300,0x200,0x201],pools):
                assert len(pool)==67 and pool[1:3]==bytes([ident&255,ident>>8]) and pool[0]&15==1
                counter=pool[0]>>4
                if ident in prior:assert counter==prior[ident]%15+1
                prior[ident]=counter
    elif name=='fidelity':
        assert_fidelity_sources(host.manifest)
        assert len(host.manifest['head'])==40 and all(x in '0123456789abcdef' for x in host.manifest['head'])
    else:raise ValueError(name)
    result={'case':name,'passed':True,'scope':'宿主契约，不是实车性能'}
    if os.environ.get('PUBLIC_SIM_TEST_RECEIPT'):Path(os.environ['PUBLIC_SIM_TEST_RECEIPT']).write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))

class ReportTests(unittest.TestCase):
    def test_fidelity_tracks_required_sources_not_fixed_count(self):
        required={
            'Modules/uss/interface/USS_Interface.c',
            'Modules/uss/interface/USS_Interface_vehicle.c',
            'Modules/uss/interface/USS_Interface_Sensor.c',
            'Modules/algo/pdc/PDC_InputData/PDC_RawSnsBridge.c',
            'Modules/algo/pdc/PDC_Detect/PDC_Detect.c',
            'Modules/algo/sdw/SDW_prg.c',
            'ASWC/Ult_Device_Manage/SnsRawDataHandle/SnsRawData_Prg.c',
            'ASWC/Ult_Device_Manage/SnsRawDataHandle/SnsRawData_cfg.c',
            'Modules/algo/adapt/adapt_rawsns.c',
        }
        sources=sorted(required)+[f'Modules/algo/cep/component{i}.c' for i in range(7)]+['Modules/new_component.c']
        manifest={'sources':sources,'files':[{'relative':p} for p in sources]}
        assert_fidelity_sources(manifest)
        for absent in required:
            bad={**manifest,'sources':[p for p in sources if p!=absent]}
            with self.assertRaises(AssertionError):assert_fidelity_sources(bad)
        with self.assertRaises(AssertionError):
            assert_fidelity_sources({**manifest,'sources':sources+sources[:1]})
        with self.assertRaises(AssertionError):
            assert_fidelity_sources({**manifest,'files':[]})
    def test_engine_stdio_utf8(self):
        """冻结引擎遇到GBK默认管道时仍输出UTF-8，中文和替代字符不会引发二次编码异常。"""
        import io
        import sim_app
        out_bytes=io.BytesIO();err_bytes=io.BytesIO()
        out=io.TextIOWrapper(out_bytes,encoding='gbk');err=io.TextIOWrapper(err_bytes,encoding='gbk')
        message='中文诊断\ufffd'
        def emit(operation,args):
            self.assertEqual((operation,args),('check',[]))
            sys.stdout.write(message);sys.stdout.flush();sys.stderr.write(message);sys.stderr.flush()
            return 0
        with mock.patch.object(sys,'argv',['sim','--engine','check']),mock.patch.object(sys,'stdout',out),mock.patch.object(sys,'stderr',err),mock.patch.object(sim_app,'engine_dispatch',side_effect=emit):
            self.assertEqual(sim_app.main(),0)
        self.assertEqual(out_bytes.getvalue().decode('utf-8'),message)
        self.assertEqual(err_bytes.getvalue().decode('utf-8'),message)
    def test_reject_legacy_odo_unit(self):
        """米制或缺少单位的旧清单必须在加载DLL前拒绝，防止1000倍静默错配。"""
        for unit in ['m',None]:
            with mock.patch('pathlib.Path.read_text',return_value=json.dumps({'odo_coordinate_unit':unit,'replay_input_contract':'vehicle-snapshot-aggregate-status-v1'})):
                with self.assertRaisesRegex(ValueError,'ODO单位契约不匹配'):
                    HostV2('strict')
    def test_schema_baseline(self):
        self.assertEqual({k:len(v) for k,v in SCHEMAS.items()},{'raw':37,'dece':18,'siggroup':24,'follow':48,'sdw':11,'coordinates':17,'pointcloud':15,'precision':14})
    def test_formula_and_unknown(self):
        self.assertEqual(safe_cell('=1+1'),"'=1+1");self.assertIsNone(safe_cell(float('nan')));self.assertEqual(safe_cell(0),0)
    def test_excel_readback_and_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            report=ExcelReport(folder,{'测试':'合成夹具，非实车数据'})
            data=list(range(37));data[28]=None
            report.append('raw','FLS_Data',data,'原始录制输入','合成测试',0.123456,1)
            with self.assertRaises(ValueError):report.append('raw','FL_Data',[1],'测试','测试')
            result=report.finish();self.assertEqual(result['raw']['rows'],1);self.assertNotIn('NotData',result['raw']['missing_columns']);self.assertEqual(result['pointcloud']['status'],'未覆盖')
            book=load_workbook(result['raw']['file'],data_only=True);sheet=book['FLS_Data'];self.assertEqual(sheet.freeze_panes,'D2');self.assertEqual(sheet.cell(2,11).value,10);self.assertEqual(sheet.cell(2,40).value,0.123456);book.close()
    def test_strict_parser_rejects_bad_dlc(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'bad.asc';p.write_text('0.000000 CANFD 1 301 Rx 1 0 d 15 2 01 02\n')
            with self.assertRaises(ValueError):list(frames(p))
    def test_pinned_dbc(self):
        self.assertEqual(sha(default_dbc()).upper(),'A3C7AA9E94D5024FE1D955083A5E1E835A34EEB78C701A13A4343AEE57BB28DC')

def main():
    """运行纯Python及逐子进程DLL测试，只有实际通过才保存相应结果。"""
    parser=argparse.ArgumentParser();parser.add_argument('--child');args=parser.parse_args()
    if args.child:child(args.child);return 0
    results=[]
    for name in ['arguments','can_golden','pool','fidelity','odo_units','snapshot','snapshot_strict']:
        receipt=ROOT/'results'/('native_test_'+uuid.uuid4().hex+'.json');receipt.parent.mkdir(parents=True,exist_ok=True);env=os.environ.copy();env['PUBLIC_SIM_TEST_RECEIPT']=str(receipt)
        result=subprocess.run(command('test',['--child',name]),env=env,creationflags=hidden_flags(),capture_output=True,text=True,encoding='utf-8',errors='replace');print(result.stdout)
        if result.returncode:print(result.stderr);return result.returncode
        results.append(json.loads(receipt.read_text(encoding='utf-8')))
    from tests.test_pdc_kpi import KpiTests
    from tests.test_source_sync import SourceSyncTests
    from tests.test_snapshot_verify import SnapshotVerifyTests
    from tests.test_portability import PortabilityTests
    from tests.test_short_sync import ShortSyncTests
    from tests.test_asc_io import AscTests
    from tests.test_replay_validation import ReplayValidationTests
    from tests.test_trace_store import TraceTests
    from tests.test_control_channel import ControlTests
    from tests.test_diagnostic_diff import DiffTests
    from tests.test_gui_workflow import GuiWorkflowTests
    from tests.test_control_v2 import ControlV2Tests
    from tests.test_studio_playback import StudioPlaybackTests
    suite=unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(ReportTests),unittest.defaultTestLoader.loadTestsFromTestCase(OutputTests),unittest.defaultTestLoader.loadTestsFromTestCase(NamingTests),unittest.defaultTestLoader.loadTestsFromTestCase(InputTests),unittest.defaultTestLoader.loadTestsFromTestCase(KpiTests),unittest.defaultTestLoader.loadTestsFromTestCase(SourceSyncTests),unittest.defaultTestLoader.loadTestsFromTestCase(SnapshotVerifyTests),unittest.defaultTestLoader.loadTestsFromTestCase(PortabilityTests),unittest.defaultTestLoader.loadTestsFromTestCase(ShortSyncTests),unittest.defaultTestLoader.loadTestsFromTestCase(AscTests),unittest.defaultTestLoader.loadTestsFromTestCase(ReplayValidationTests),unittest.defaultTestLoader.loadTestsFromTestCase(TraceTests),unittest.defaultTestLoader.loadTestsFromTestCase(ControlTests),unittest.defaultTestLoader.loadTestsFromTestCase(DiffTests),unittest.defaultTestLoader.loadTestsFromTestCase(GuiWorkflowTests),unittest.defaultTestLoader.loadTestsFromTestCase(ControlV2Tests),unittest.defaultTestLoader.loadTestsFromTestCase(StudioPlaybackTests)]);out=unittest.TextTestRunner(verbosity=2).run(suite)
    result={'native':results,'python_tests':out.testsRun,'python_failures':len(out.failures)+len(out.errors),'passed':out.wasSuccessful(),'scope':'宿主接口、合成测试及Excel导出；原8类完整能力未验收'}
    (ROOT/'results/v2_unit_validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return int(not out.wasSuccessful())
if __name__=='__main__':raise SystemExit(main())
