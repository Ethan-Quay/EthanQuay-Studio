"""Regression: independently varying side SDW must never become PDC distances."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_pdc_output_domains.py
from pathlib import Path
import copy,json,tempfile,unittest
from argparse import Namespace
from unittest.mock import patch
from pdc_output_contract import *
from pdc_kpi import Collector,evaluate,infer_identity,load_config,analyze_files
from diagnostic_catalog import variable_definitions,collect
from trace_store import TraceWriter,TraceReader
from excel_report_v2 import write_output_domains
from openpyxl import load_workbook
from sim_runtime import home

class OutputDomainTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.config_path=self.root/'kpi.ini'
        self.config_path.write_text('[GLOBAL_RULES]\ndistance_unit=cm\n[KPI_TABLE]\nPVC管|前|ALL|high|120|红区|auto||是|test\nPVC管|后|ALL|high|120|红区|auto||是|test\n路面|前|ALL|low|150|红区|auto||是|test\n',encoding='utf-8')
        self.config=load_config(self.config_path)
    def frame(self,side=20,central=511):
        return {'TimeStamp':0,'PDC_SysWorkSts':2,'PDC_FaultWarn':0,
                **{k:central for k in PDC_FINAL},**{k:side for k in SDW_FINAL},
                **{k:37 for k in PDC_ALGORITHM},**{k:19 for k in SDW_ALGORITHM},
                'PDC_FrontMin_Dis':side,'PDC_RearMin_Dis':side,'PDC_FLS_Zone':1,'PDC_FLS_Sts':0}
    def result(self,c,system='前',obstacle='PVC管'):
        identity=infer_identity('PUBLIC_ROOT/cases/'+obstacle+'/'+system+'/case.asc',self.config,system=system)
        return evaluate(c,self.config,identity,{'input':'synthetic'})
    def test_side_only_cannot_satisfy_high_pdc_or_violate_low_pdc(self):
        c=Collector()
        for i,side in enumerate((120,70,20)):c.feed(i*.02,self.frame(side))
        self.assertEqual(self.result(c)['rows'][0]['最终报警输出范围'],'不报警')
        self.assertNotEqual(self.result(c)['rows'][0]['结论'],'符合KPI')
        self.assertEqual(self.result(c,obstacle='路面')['rows'][0]['结论'],'符合KPI')
        for row in c.result()['systems'].values():self.assertEqual(row['directions'],{});self.assertEqual(row['alarm_samples'],0)
    def test_each_of_four_side_channels_is_excluded_while_eight_pdc_channels_remain(self):
        for key in SDW_FINAL:
            c=Collector();values=self.frame(511);values[key]=10;c.feed(0,values)
            self.assertTrue(all(s['alarm_samples']==0 for s in c.result()['systems'].values()),key)
        for system,channels in PDC_CHANNELS.items():
            for ch in channels:
                c=Collector();values=self.frame(7);values['PDC_'+ch+'_Dis']=80;c.feed(0,values)
                self.assertEqual(c.stats[system]['min'],80);self.assertEqual(list(c.stats[system]['directions']),[ch])
    def test_side_values_do_not_change_pdc_ranges_coverage_or_missing_counts(self):
        left,right=Collector(),Collector()
        for i,v in enumerate((120,80,30)):
            a=self.frame(7);a['PDC_FML_Dis']=v;a['PDC_RML_Dis']=v
            b={k:v for k,v in a.items() if k not in SDW_FINAL}
            b['PDC_FrontMin_Dis']=1;b['PDC_RearMin_Dis']=511
            left.feed(i*.02,a);right.feed(i*.02,b)
        self.assertEqual(left.result(),right.result())
        self.assertEqual(self.result(left)['rows'][0]['结论'],'符合KPI')
        self.assertEqual(self.result(left,system='后')['rows'][0]['结论'],'符合KPI')
    def test_missing_actual_pdc_field_stays_missing_even_with_sdw(self):
        c=Collector();v=self.frame(1);v.pop('PDC_FL_Dis');c.feed(0,v)
        self.assertEqual(c.stats['前']['missing'],1)
        self.assertEqual(self.result(c)['rows'][0]['结论'],'数据不足')
    def test_old_mixed_statistics_are_not_relabelled_as_fixed_results(self):
        c=Collector();c.feed(0,self.frame(20,100));old=c.result();old.pop('distance_contract')
        result=self.result(old)['rows'][0]
        self.assertEqual(result['结论'],'配置待确认');self.assertIn('重新统计',result['原因'])
        self.assertIsNone(result['最近报警_cm'])
    def test_trace_catalog_and_values_separate_sdw_and_reference(self):
        definitions=variable_definitions();keys={d.key for d in definitions}
        for k in SDW_FINAL:self.assertIn('sdw.distance.'+k,keys);self.assertNotIn('pdc.distance.'+k,keys)
        decoded=self.frame(20,100);before=copy.deepcopy(decoded)
        values=collect({},time_ms=0,vehicle=None,odo=None,pdc=decoded,host=None,raw_state={},trace_detail=False)
        self.assertEqual(values['pdc.front_min_distance_cm'],100)
        self.assertEqual(values['reference.PDC_FrontMin_Dis'],20)
        for k in SDW_FINAL:self.assertEqual(values['sdw.distance.'+k],20)
        self.assertEqual(decoded,before)
        p=self.root/'trace.sqlite3'
        with TraceWriter(p,definitions,{}) as w:w.append(0,0,values)
        with TraceReader(p) as r:self.assertEqual(r.at(0)['values']['sdw.distance.PDC_RRS_Dis'],20)
    def test_xlsx_preserves_sdw_without_contaminating_pdc_sheet(self):
        p=self.root/'PDC.xlsx';values=self.frame(7,110);write_output_domains(p,[values],{})
        b=load_workbook(p,data_only=True)
        try:
            pdc=b['当前PDC'];sdw=b['SDW输出'];raw=b['0x300原始报文']
            pd=[c.value for c in pdc[1]];sd=[c.value for c in sdw[1]]
            self.assertTrue(set(PDC_FINAL).issubset(pd));self.assertFalse(set(SDW_FINAL).intersection(pd))
            self.assertFalse(set(SDW_ALGORITHM).intersection(pd));self.assertFalse(COMBINED_SIGNALS.intersection(pd))
            self.assertTrue(set(SDW_FINAL).issubset(sd));self.assertIn('PDC_FLS_Zone',sd)
            for k in values:self.assertEqual(raw.cell(2,[c.value for c in raw[1]].index(k)+1).value,values[k])
            self.assertEqual(pdc.cell(2,pd.index('PDC前向四路最小_cm')+1).value,110)
        finally:b.close()
    def test_minimum_uses_real_pdc_missing_not_fake_zero(self):
        self.assertEqual(pdc_minimum(self.frame(0),'前'),511)
        v=self.frame(0,80);self.assertEqual(pdc_minimum(v,'前'),80)
        del v['PDC_FML_Dis'];self.assertIsNone(pdc_minimum(v,'前'))
    def test_direct_asc_kpi_excludes_side_without_loading_dll_or_changing_input(self):
        from asc_io import format_frame
        from sim_dependencies import dbc_library
        dbc=home()/'assets/PUBLIC_TARGET_Log.dbc';message=dbc_library().database.load_file(str(dbc)).get_message_by_frame_id(0x300)
        source=self.root/'case.asc';lines=['base hex timestamps absolute\n']
        for i,v in enumerate((120,70,20)):
            values={s.name:0 for s in message.signals};values.update({k:511 for k in PDC_FINAL});values.update({k:v for k in SDW_FINAL});values['PDC_SysWorkSts']=2
            lines.append(format_frame(i*.02,0x300,message.encode(values,strict=False)))
        source.write_text(''.join(lines),encoding='ascii');before=source.read_bytes();out=self.root/'out'
        args=Namespace(files=[source],output=out,dbc=dbc,kpi_config=self.config_path,kpi_system='前',kpi_road='ALL',kpi_obstacle='PVC管',kpi_coverage=False,kpi_source='实车录制')
        with patch('replay_v2.HostV2',side_effect=AssertionError('direct KPI cannot simulate')):self.assertEqual(analyze_files(args),0)
        data=json.loads((out/'batch_kpi_summary.json').read_text(encoding='utf-8'))
        self.assertEqual(data['results'][0]['rows'][0]['最终报警输出范围'],'不报警')
        self.assertEqual(source.read_bytes(),before)
    def test_board_display_labels_side_as_sdw_and_preserves_distinct_values(self):
        import tkinter as tk
        from board_tools.pdc_xcp_gui import FinalOutputCanvas
        root=tk.Tk();root.withdraw()
        try:
            canvas=FinalOutputCanvas(root);canvas.update_values(self.frame(7,110))
            self.assertEqual(canvas.values['PDC_FLS_Dis'],7);self.assertEqual(canvas.values['PDC_FL_Dis'],110)
            labels=[canvas.itemcget(x,'text') for x in canvas.find_all() if canvas.type(x)=='text']
            for side in SDW_CHANNELS:self.assertIn('SDW '+side,labels)
            self.assertIn('PDC FL',labels)
        finally:root.destroy()

if __name__=='__main__':unittest.main()
