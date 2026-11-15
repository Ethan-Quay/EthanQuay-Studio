# -*- coding: utf-8 -*-
"""KPI配置/最终距离/边界/缺失/Excel测试，只在外部工具。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_pdc_kpi.py
import json
from pathlib import Path
import tempfile
import unittest
from argparse import Namespace
from unittest.mock import patch
from pdc_kpi import Collector,evaluate,infer_identity,load_config,margin,select_rule,zone,write_workbook,write_templates

class KpiTests(unittest.TestCase):
    """独立合成统计夹具；不用算法分区冒充最终输出，不加载正式MCU代码。"""
    def setUp(self):
        """每例单独临时UTF-8配置，来源明确，退出清理仅自身TemporaryDirectory。"""
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'kpi.ini'
        self.header='[GLOBAL_RULES]\ndistance_unit=cm\ntolerance_percent_start=100\ntolerance_percent=5\ntolerance_no_error_points=60,45\n[DEFAULT_KPI]\nobstacle_level=high\nstart_cm=100\nend_zone=红区\nenabled=是\n[KPI_TABLE]\n'
        self.config=self.config_text('PVC管|前|ALL|high|120|红区|auto||是|用户规则\nPVC管|后|ALL|high|150|红区|auto||是|用户规则\n10cm路沿|前|ALL|low|100|红区|auto||是|用户规则\n')
    def config_text(self,rows):
        """输入10列配置文本；输出校验规则，只写测试临时目录。"""
        self.path.write_text(self.header+rows,encoding='utf-8');return load_config(self.path)
    def samples(self,distances,state=3,channel='FML',times=None):
        """输入合成cm列表；12路511默认，只有目标最终通道取输入，模拟0x300解码结果。"""
        c=Collector()
        for index,distance in enumerate(distances):
            values={'PDC_SysWorkSts':state,**{'PDC_'+c+'_Dis':511 for c in ['FLS','FL','FML','FMR','FR','FRS','RLS','RL','RML','RMR','RR','RRS']}}
            values['PDC_'+channel+'_Dis']=distance;c.feed(times[index] if times else index*.02,values)
        return c
    def verdict(self,c,name='PVC管',coverage=False,config=None):
        """对单例前系统返回明细；所有测试数据为合成，不冒充实车KPI。"""
        config=config or self.config;identity=infer_identity('PUBLIC_ROOT/cases/'+name+'/前/Log.asc',config)
        return evaluate(c,config,identity,{'input':'合成测试ASC','source_kind':'测试'},coverage)
    def test_color_boundaries(self):
        self.assertEqual([zone(x) for x in [0,30,30.1,70,70.1,150,150.1]],['红区','红区','黄区','黄区','绿区','绿区','无颜色'])
    def test_pvc_pass_with_direction(self):
        r=self.verdict(self.samples([150,120,70,30,20]));self.assertEqual(r['rows'][0]['结论'],'符合KPI');self.assertEqual(r['directions'][0]['输出方位'],'前左中')
    def test_five_percent_tolerance(self):
        self.assertEqual(self.verdict(self.samples([114,30]))['rows'][0]['结论'],'符合KPI');self.assertEqual(self.verdict(self.samples([113,30]))['rows'][0]['结论'],'不符合KPI')
    def test_red_not_reached(self):
        r=self.verdict(self.samples([120,31]));self.assertEqual(r['rows'][0]['结论'],'不符合KPI');self.assertIn('未到红区',r['rows'][0]['原因'])
    def test_min_max_cannot_hide_break(self):
        r=self.verdict(self.samples([120,511,30]));self.assertEqual(r['rows'][0]['结论'],'不符合KPI');self.assertEqual(len(r['segments']),2)
    def test_time_gap_splits(self):
        self.assertEqual(self.verdict(self.samples([120,30],times=[0,1]))['rows'][0]['结论'],'不符合KPI')
    def test_invalid_does_not_count(self):
        c=self.samples([511,511]);r=self.verdict(c);self.assertEqual(r['rows'][0]['结论'],'数据不足');self.assertIsNone(r['rows'][0]['最远报警_cm'])
    def test_inactive_zero_does_not_alarm(self):
        result=self.verdict(self.samples([0,0],state=1),'10cm路沿')['rows'][0]
        self.assertEqual(result['结论'],'符合KPI');self.assertEqual(result['最终报警输出范围'],'不报警')
    def test_low_violation(self):
        self.assertEqual(self.verdict(self.samples([120,80,40]),'10cm路沿')['rows'][0]['结论'],'不符合KPI')
    def test_low_no_alarm_passes_without_coverage(self):
        c=self.samples([511,511]);self.assertEqual(self.verdict(c,'10cm路沿')['rows'][0]['结论'],'符合KPI');self.assertEqual(self.verdict(c,'10cm路沿',True)['rows'][0]['结论'],'符合KPI')
    def test_algorithm_zones_not_counted(self):
        c=self.samples([511]);c.feed(.02,{'PDC_SysWorkSts':3,**{'PDC_'+x+'_Dis':511 for x in ['FLS','FL','FML','FMR','FR','FRS']},'USS_FML1_Dis':20})
        self.assertEqual(self.verdict(c)['rows'][0]['最终报警输出范围'],'不报警')
    def test_missing_fields_fail_closed(self):
        c=Collector();c.feed(0,{'PDC_SysWorkSts':3,'PDC_FML_Dis':20});self.assertEqual(self.verdict(c,'10cm路沿',True)['rows'][0]['结论'],'数据不足')
    def test_missing_state_fail_closed(self):
        c=Collector();c.feed(0,{'PDC_FML_Dis':20});self.assertEqual(self.verdict(c)['rows'][0]['结论'],'数据不足')
    def test_rear_separate(self):
        identity=infer_identity('PUBLIC_ROOT/PVC管/后/Log.asc',self.config);r=evaluate(self.samples([150,20],state=4,channel='RML'),self.config,identity,{});self.assertEqual(r['rows'][0]['结论'],'符合KPI');self.assertEqual(r['rows'][0]['系统'],'后')
    def test_auto_ancestor_identity(self):
        i=infer_identity('PUBLIC_ROOT/PVC管/前/NovosenseLog.asc',self.config);self.assertEqual(i['obstacle'],'PVC管');self.assertEqual(i['systems'],['前'])
    def test_10cm_does_not_match_110cm(self):
        i=infer_identity('PUBLIC_ROOT/110cm路沿/前/Log.asc',self.config);self.assertNotEqual(i['obstacle'],'10cm路沿')
    def test_duplicate_dedup(self):
        config=self.config_text('PVC管|前|ALL|high|120|红区|auto||是|a\nPVC管|前|ALL|high|120|红区|auto||是|b\n');self.assertEqual(len(config['rules']),1);self.assertTrue(config['warnings'])
    def test_alias_conflict_not_auto_changed(self):
        config=self.config_text('方形地锁关|前|ALL|low|100|红区|auto||是|a\n方形地锁关闭|前|ALL|high|100|红区|auto||是|b\n')
        i=infer_identity('PUBLIC_ROOT/方形地锁关闭/前/Log.asc',config);self.assertIsNone(select_rule(config,i,'前')[0]);self.assertTrue(config['warnings'])
    def test_road_specific_precedence(self):
        config=self.config_text('PVC管|前|ALL|high|120|红区|auto||是|a\nPVC管|前|柏油路|high|100|红区|auto||是|b\n');i=infer_identity('PUBLIC_ROOT/柏油路面/PVC管/前/Log.asc',config);self.assertEqual(select_rule(config,i,'前')[0]['start_cm'],100)
    def test_disabled_specific_no_fallback(self):
        config=self.config_text('PVC管|前|ALL|high|120|红区|auto||是|a\nPVC管|前|柏油路|high|100|红区|auto||否|b\n');i=infer_identity('PUBLIC_ROOT/柏油路面/PVC管/前/Log.asc',config);self.assertIsNone(select_rule(config,i,'前')[0])
    def test_sixty_fortyfive_zero_tolerance(self):
        config=self.config_text('圆形石柱|前|ALL|high|60|红区|auto||是|a\n不带反光条墙柱|前|ALL|high|45|红区|auto||是|b\n');self.assertEqual([margin(r,r['start_cm'],config) for r in config['rules']],[0,0])
    def test_explicit_tolerance(self):
        config=self.config_text('PVC管|前|ALL|high|120|红区|absolute|2|是|a\nPVC管|后|ALL|high|150|红区|percent|10|是|b\n');self.assertEqual([margin(r,r['start_cm'],config) for r in config['rules']],[2,15])
    def test_numeric_low_no_interpolated_alarm(self):
        config=self.config_text('10cm路沿|前|ALL|low|60|45|auto||是|a\n');self.assertEqual(self.verdict(self.samples([70,30]),'10cm路沿',True,config)['rows'][0]['结论'],'符合KPI')
    def test_unknown_template_separate(self):
        i=infer_identity('PUBLIC_ROOT/新障碍物/前/Log.asc',self.config);p=Path(self.temp.name)/'template.ini';original=self.path.read_bytes();write_templates(p,[i],self.config);self.assertIn('新障碍物|后',p.read_text(encoding='utf-8'));self.assertEqual(self.path.read_bytes(),original)
    def test_malformed_config(self):
        with self.assertRaisesRegex(ValueError,'10列'):self.config_text('PVC|前|ALL\n')
    def test_no_frames(self):
        self.assertEqual(self.verdict(Collector())['rows'][0]['结论'],'数据不足')
    def test_excel_readback_and_formula_safety(self):
        from openpyxl import load_workbook
        r=self.verdict(self.samples([120,20]));r['rows'][0]['原Log完整路径']='=HYPERLINK("bad")';p=Path(self.temp.name)/'kpi.xlsx';write_workbook(p,[r],self.config)
        book=load_workbook(p,data_only=True);self.assertIn('输出方位',book.sheetnames);sheet=book['逐Log_KPI'];headers=[c.value for c in sheet[1]];self.assertTrue(sheet.cell(2,headers.index('原Log完整路径')+1).value.startswith("'="));self.assertEqual(sheet.cell(2,headers.index('结论')+1).value,'符合KPI');book.close()
    def test_empty_excel(self):
        self.assertTrue(Path(write_workbook(Path(self.temp.name)/'empty.xlsx',[],self.config)).is_file())
    def test_combined_cases_not_pooled(self):
        from openpyxl import load_workbook
        a=self.verdict(self.samples([150,80]));b=self.verdict(self.samples([60,20]));p=Path(self.temp.name)/'batch.xlsx';write_workbook(p,[a,b],self.config);book=load_workbook(p,data_only=True);headers=[c.value for c in book['障碍物汇总'][1]];self.assertEqual(book['障碍物汇总'].cell(2,headers.index('汇总结论')+1).value,'不符合KPI');book.close()
    def test_finish_case_has_no_per_log_files(self):
        from pdc_kpi import finish_case
        out=Path(self.temp.name)/'case';out.mkdir()
        result=finish_case(self.samples([120,20]),self.path,'PUBLIC_ROOT/PVC管/前/a.asc',out,'controlled')
        self.assertIn('statistics',result);self.assertEqual(list(out.iterdir()),[])
    def test_three_cases_one_batch_workbook(self):
        from pdc_kpi import finish_case,batch_workbook
        out=Path(self.temp.name)/'batch';out.mkdir();records=[]
        for index in range(3):
            directory=out/str(index);directory.mkdir();source=f'PUBLIC_ROOT/PVC管/前/Log_{index}.asc'
            result=finish_case(self.samples([120,20]),self.path,source,directory,'controlled')
            (directory/'summary.json').write_text(json.dumps({'kpi':result},ensure_ascii=False),encoding='utf-8')
            records.append({'input':source,'output':str(directory),'status':'completed'})
        batch_workbook(out,records,self.path)
        self.assertEqual(len(list(out.rglob('*.xlsx'))),1)
        self.assertEqual(list(out.rglob('kpi_summary.json')),[])
        data=json.loads((out/'batch_kpi_summary.json').read_text(encoding='utf-8'));self.assertEqual(len(data['results']),3)
    def test_summary_ranges_directions_and_counts(self):
        from pdc_kpi import summarize_rows
        good=self.verdict(self.samples([120,20]));bad=self.verdict(self.samples([70,40]));rows=summarize_rows(good['rows']+bad['rows'])
        self.assertEqual(rows[0]['Log数量'],2);self.assertEqual(rows[0]['符合数量'],1);self.assertEqual(rows[0]['不符合数量'],1)
        self.assertIn('70cm',rows[0]['各Log最终报警范围']);self.assertEqual(rows[0]['输出方位'],'前左中');self.assertEqual(rows[0]['汇总结论'],'不符合KPI')
    def confirmed_config(self):
        """只读随工具发布的用户确认规则；测试不回写配置原件。"""
        from sim_runtime import home
        return load_config(home()/'pdc_kpi_v3.ini')
    def test_confirmed_limit_aliases_resolve_low(self):
        config=self.confirmed_config()
        for label in ['限位块','前_限位块','后_限位块','标准悬架_柏油路面_前系统_限位块','限位杆','后系统_限位杆','标准悬架_柏油路面_后系统_限位杆']:
            with self.subTest(label=label):
                identity=infer_identity('PUBLIC_ROOT/cases/'+label+'/Log.asc',config,system='前')
                rule,problem=select_rule(config,identity,'前')
                self.assertEqual(problem,'');self.assertEqual(rule['level'],'low');self.assertEqual(rule['start_cm'],100)
    def test_confirmed_limits_no_alarm_and_violation(self):
        config=self.confirmed_config()
        for name in ['限位块','限位杆']:
            for distance,decision in [(511,'符合KPI'),(100,'不符合KPI'),(30,'不符合KPI'),(0,'不符合KPI'),(106,'符合KPI')]:
                with self.subTest(name=name,distance=distance):
                    self.assertEqual(self.verdict(self.samples([distance]),name,config=config)['rows'][0]['结论'],decision)
    def test_confirmed_stone_range_and_red(self):
        config=self.confirmed_config()
        for distances,decision in [([100,70,30],'符合KPI'),([95,30],'符合KPI'),([94,30],'不符合KPI'),([100,31],'不符合KPI'),([511],'数据不足')]:
            self.assertEqual(self.verdict(self.samples(distances),'石墩',config=config)['rows'][0]['结论'],decision)
        self.assertEqual(infer_identity('PUBLIC_ROOT/球形石墩/前/Log.asc',config)['obstacle'],'石墩')
    def test_empty_asphalt_full_run_alarm_fails(self):
        config=self.confirmed_config()
        for distance in [150,120,100,70,30,0]:
            with self.subTest(distance=distance):
                row=self.verdict(self.samples([distance]),'柏油路',config=config)['rows'][0]
                self.assertEqual(row['结论'],'不符合KPI');self.assertEqual(row['KPI要求'],'全程禁报（空旷路面）')
    def test_empty_asphalt_no_alarm_is_suppressed(self):
        config=self.confirmed_config()
        for state in [1,3,5]:
            row=self.verdict(self.samples([511],state=state),'柏油路',config=config)['rows'][0]
            self.assertEqual(row['结论'],'符合KPI');self.assertIn('已抑制',row['原因'])
    def test_asphalt_road_prefix_does_not_replace_obstacle(self):
        config=self.confirmed_config()
        for source,expected in [('PUBLIC_ROOT/柏油路/限位块/前/Log.asc','限位块'),('PUBLIC_ROOT/标准悬架_柏油路面_前系统_石墩/Log.asc','石墩'),('PUBLIC_ROOT/柏油路面/PVC管/后/Log.asc','PVC管'),('PUBLIC_ROOT/空旷柏油路/前/Log.asc','柏油路')]:
            with self.subTest(source=source):
                identity=infer_identity(source,config);self.assertEqual(identity['obstacle'],expected);self.assertEqual(identity['road'],'柏油路')
    def test_low_no_frames_remains_insufficient(self):
        self.assertEqual(self.verdict(Collector(),'10cm路沿')['rows'][0]['结论'],'数据不足')

    def direct_args(self,files,output='direct',source='实车录制'):
        from replay_v2 import default_dbc
        return Namespace(files=files,output=Path(self.temp.name)/output,dbc=default_dbc(),kpi_config=self.path,kpi_system='前',kpi_road='ALL',kpi_obstacle='PVC管',kpi_coverage=False,kpi_source=source)

    def direct_asc(self,name='case.asc',distances=(120,70,20),channels=None):
        from replay_v2 import default_dbc
        from sim_dependencies import dbc_library
        from asc_io import format_frame
        message=dbc_library().database.load_file(str(default_dbc()),strict=False).get_message_by_frame_id(0x300)
        lines=['base hex timestamps absolute\n']
        for index,distance in enumerate(distances):
            values={s.name:s.minimum if s.minimum is not None else 0 for s in message.signals}
            values.update({f'PDC_{c}_Dis':511 for group in ['FLS FL FML FMR FR FRS','RLS RL RML RMR RR RRS'] for c in group.split()})
            values.update(PDC_SysWorkSts=3,PDC_FML_Dis=distance)
            lines.append(format_frame(index*.02,0x300,message.encode(values),channel=channels[index] if channels else 1))
        source=Path(self.temp.name)/name;source.write_text(''.join(lines),encoding='utf-8');return source

    def test_direct_kpi_requires_explicit_dbc(self):
        """未指定DBC时不得回退旧协议，也不得生成KPI报告目录。"""
        from pdc_kpi import analyze_files
        args=self.direct_args([self.direct_asc()]);args.dbc=None
        with patch('replay_v2.default_dbc',side_effect=AssertionError('no implicit reference DBC')) as default:
            with self.assertRaisesRegex(ValueError,'明确选择'):
                analyze_files(args)
            default.assert_not_called()
        self.assertFalse(args.output.exists())

    def test_direct_kpi_cannot_write_into_source_tree(self):
        """CLI和worker后端同样保护源码，不能仅依靠GUI前置检查。"""
        from pdc_kpi import analyze_files
        args=self.direct_args([self.direct_asc()])
        formal=Path(self.temp.name)/'formal';(formal/'PUBLIC_TARGET/USS_BASE').mkdir(parents=True)
        args.protected_repo=str(formal);args.output=formal/'PUBLIC_TARGET/USS_BASE/new-kpi'
        with self.assertRaisesRegex(ValueError,'正式仓库'):
            analyze_files(args)
        self.assertFalse(args.output.exists())

    def test_direct_kpi_does_not_build_load_dll_or_replay(self):
        from pdc_kpi import analyze_files
        source=self.direct_asc();before=source.read_bytes();args=self.direct_args([source])
        with patch('replay_v2.HostV2',side_effect=AssertionError('direct KPI must not load DLL')),patch('batch_replay_v2.batch',side_effect=AssertionError('must not replay')),patch('subprocess.Popen',side_effect=AssertionError('must not spawn simulation')):
            self.assertEqual(analyze_files(args),0)
        data=json.loads((args.output/'batch_kpi_summary.json').read_text(encoding='utf-8'))
        self.assertEqual(data['analysis_mode'],'direct_log');self.assertIs(data['algorithm_executed'],False);self.assertIs(data['dll_loaded'],False)
        row=data['results'][0]['rows'][0]
        self.assertEqual(row['结论'],'符合KPI');self.assertEqual(row['最远报警_cm'],120);self.assertEqual(row['最近报警_cm'],20)
        self.assertEqual(row['数据来源'],'实车录制');self.assertEqual(row['统计方式'],'直接Log统计（未仿真）')
        self.assertEqual(data['results'][0]['metadata']['pdc_channel'],1)
        self.assertEqual(source.read_bytes(),before);self.assertEqual((args.output/'KPI使用配置.ini').read_bytes(),self.path.read_bytes())
        self.assertEqual(len(list(args.output.rglob('*.xlsx'))),1);self.assertFalse(list(args.output.rglob('*.asc')));self.assertFalse(any(p.is_dir() for p in args.output.iterdir()))
        from openpyxl import load_workbook
        book=load_workbook(args.output/'批次PDC_KPI汇总.xlsx',data_only=True)
        self.assertEqual(dict(book['统计说明'].values)['统计方式'],'直接Log统计（未仿真）');book.close()

    def test_direct_existing_newlog_has_separate_provenance(self):
        from pdc_kpi import analyze_files
        args=self.direct_args([self.direct_asc('case_NewLog.asc')],source='已有仿真ASC');self.assertEqual(analyze_files(args),0)
        data=json.loads((args.output/'batch_kpi_summary.json').read_text(encoding='utf-8'))
        self.assertEqual(data['results'][0]['rows'][0]['数据来源'],'已有仿真ASC');self.assertIs(data['algorithm_executed'],False)

    def test_direct_rejects_empty_batch_before_creating_output(self):
        from pdc_kpi import analyze_files
        args=self.direct_args([])
        with self.assertRaisesRegex(ValueError,'没有选择ASC'):analyze_files(args)
        self.assertFalse(args.output.exists())

    def test_direct_missing_pdc_is_not_a_pass(self):
        from pdc_kpi import analyze_files
        source=Path(self.temp.name)/'no_pdc.asc';source.write_text('base hex timestamps absolute\n0.0 CANFD 1 123 Rx 1 0 d 1 1 00\n',encoding='utf-8')
        args=self.direct_args([source]);self.assertEqual(analyze_files(args),0)
        result=json.loads((args.output/'batch_kpi_summary.json').read_text(encoding='utf-8'))['results'][0]
        self.assertEqual(result['rows'][0]['结论'],'数据不足');self.assertIn('没有0x300',result['rows'][0]['原因'])

    def test_direct_corrupt_and_missing_files_do_not_hide_later_results(self):
        from pdc_kpi import analyze_files
        bad=Path(self.temp.name)/'corrupt.asc';bad.write_text('base hex timestamps absolute\n0.0 CANFD 1 300 Rx 1 0 d 1 1 00\n',encoding='utf-8')
        args=self.direct_args([bad,Path(self.temp.name)/'missing.asc',self.direct_asc()]);self.assertEqual(analyze_files(args),1)
        data=json.loads((args.output/'batch_kpi_summary.json').read_text(encoding='utf-8'))
        self.assertEqual([r['rows'][0]['结论'] for r in data['results']],['数据不足','数据不足','符合KPI'])
        self.assertTrue(all(r['rows'][0]['原因'].startswith('解析失败') for r in data['results'][:2]))

    def test_direct_does_not_merge_pdc_from_two_buses(self):
        from pdc_kpi import analyze_files
        args=self.direct_args([self.direct_asc(channels=[1,2,1])]);self.assertEqual(analyze_files(args),1)
        row=json.loads((args.output/'batch_kpi_summary.json').read_text(encoding='utf-8'))['results'][0]['rows'][0]
        self.assertEqual(row['结论'],'数据不足');self.assertIn('多个通道',row['原因'])

    def test_direct_never_overwrites_an_existing_result(self):
        from pdc_kpi import analyze_files
        args=self.direct_args([self.direct_asc()]);args.output.mkdir();marker=args.output/'keep.txt';marker.write_text('keep',encoding='utf-8')
        with self.assertRaises(FileExistsError):analyze_files(args)
        self.assertEqual(marker.read_text(encoding='utf-8'),'keep');self.assertEqual(len(list(args.output.iterdir())),1)
    def test_low_corrupt_distance_is_not_suppression(self):
        for distance in [-1,512,float('nan')]:
            self.assertEqual(self.verdict(self.samples([distance]),'10cm路沿')['rows'][0]['结论'],'数据不足')
    def test_empty_asphalt_missing_field_remains_insufficient(self):
        config=self.confirmed_config();c=Collector();c.feed(0,{'PDC_SysWorkSts':1,'PDC_FML_Dis':511})
        self.assertEqual(self.verdict(c,'柏油路',config=config)['rows'][0]['结论'],'数据不足')
    def test_full_run_cannot_be_high(self):
        self.header=self.header.replace('distance_unit=cm','distance_unit=cm\nfull_run_no_alarm_obstacles=PVC管')
        with self.assertRaisesRegex(ValueError,'全程禁报'):self.config_text('PVC管|前|ALL|high|100|红区|auto||是|错误高规则\n')
if __name__=='__main__':unittest.main(verbosity=2)
