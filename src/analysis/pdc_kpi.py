# -*- coding: utf-8 -*-
"""最终PDC输出KPI统计；配置/Log只读，统计不参与算法。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/pdc_kpi.py
from __future__ import annotations
import sys as _sys
from pathlib import Path as _Path
_APP = _Path(__file__).resolve().parent.parent  # subdir/ → application/
for _sub in ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build'):
    _d = _APP / _sub
    if str(_d) not in _sys.path and _d.is_dir():
        _sys.path.insert(0, str(_d))
if str(_APP) not in _sys.path:
    _sys.path.append(str(_APP))
del _sys, _Path, _APP, _sub, _d
import argparse
import collections
import hashlib
import json
import math
from pathlib import Path
import re
import time

from pdc_output_contract import PDC_CHANNELS,CONTRACT as DISTANCE_CONTRACT
CONTRACT = 'pdc-final-distance-kpi-v3'
FINAL_CHANNELS = PDC_CHANNELS
DIRECTIONS = {'FLS':'前左侧','FL':'前左','FML':'前左中','FMR':'前右中','FR':'前右','FRS':'前右侧',
              'RLS':'后左侧','RL':'后左','RML':'后左中','RMR':'后右中','RR':'后右','RRS':'后右侧'}
ACTIVE_STATES = {'前': {2,3}, '后': {2,4}}
ALIASES = {'PVC':'PVC管','平面大墙':'大墙','无反光条墙柱':'不带反光条墙柱',
           '不带反光条的墙柱':'不带反光条墙柱','不带反光条的方柱':'不带反光条墙柱',
           '不带反光条墙柱45°':'不带反光条墙柱','带反光条方柱':'带反光条墙柱',
           '带反光条墙柱45°':'带反光条墙柱','八角机械地锁关':'机械八角地锁关',
           '八角机械地锁关闭':'机械八角地锁关','八角机械地锁开':'机械八角地锁开',
           '八角机械地锁打开':'机械八角地锁开','方形地锁关闭':'方形地锁关',
           '方形地锁打开':'方形地锁开','塑料禁停牌-1':'塑料禁停牌','方形锥桶-1':'方形锥桶',
           '众创园金属禁停牌':'金属禁停牌','球形石墩':'石墩',
           '柏油路面':'柏油路','空旷柏油路':'柏油路','空旷柏油路面':'柏油路'}
GENERIC = {'前','后','正对','斜对','10cm','20cm','30cm','原M6采集的旧Log','PVC管'} - {'PVC管'}


def finite(value):
    """输入数值/DBC枚举；输出有限float或None，未知值不填零，无副作用。"""
    try:
        result=float(value)
        return result if math.isfinite(result) else None
    except (ValueError,TypeError): return None


def canonical(name):
    """输入障碍物名或场景前缀；输出显式别名规范名，保留高度、开关和反光条语义。"""
    name=name.strip().replace('（','(').replace('）',')')
    name=re.sub(r'^标准悬架_(?:柏油路面|环氧路面|水泥路面)_','',name)
    name=re.sub(r'^(?:前系统|后系统|前|后)[_\s]+','',name)
    name=re.sub(r'(?:\(完全敞开\)|正对)$','',name).strip()
    return ALIASES.get(name,name)


def load_config(path):
    """输入UTF-8 v3配置；校验10字段/单位/容差，重复去重、冲突保留；不改原配置。"""
    path=Path(path);text=path.read_text(encoding='utf-8-sig')
    section='';globals_={};defaults={};rules=[];warnings=[];seen={}
    for number,line in enumerate(text.splitlines(),1):
        line=line.strip()
        if not line or line.startswith(('#',';')): continue
        if line.startswith('[') and line.endswith(']'): section=line[1:-1];continue
        if section in ('GLOBAL_RULES','DEFAULT_KPI') and '=' in line:
            key,value=line.split('=',1);target=globals_ if section=='GLOBAL_RULES' else defaults
            if key.strip() in target and target[key.strip()]!=value.strip(): raise ValueError(f'配置第{number}行字段冲突')
            target[key.strip()]=value.strip();continue
        if section!='KPI_TABLE':continue
        parts=[p.strip() for p in line.split('|')]
        if len(parts)!=10:raise ValueError(f'KPI第{number}行需要10列，实际{len(parts)}')
        obstacle,system,road,level,start,end,mode,tolerance,enabled,note=parts
        level={'高':'high','低':'low'}.get(level,level)
        start_value=finite(start);end_value=30.0 if end=='红区' else finite(end)
        if not obstacle or system not in FINAL_CHANNELS or level not in ('high','low') or mode not in ('auto','percent','absolute') or enabled not in ('是','否'):
            raise ValueError(f'KPI第{number}行枚举或名称无效')
        if start_value is None or end_value is None or not 0<=end_value<=start_value<=510:raise ValueError(f'KPI第{number}行距离范围无效')
        tolerance_value=finite(tolerance) if tolerance else None
        if mode!='auto' and (tolerance_value is None or tolerance_value<0):raise ValueError(f'KPI第{number}行容差无效')
        if mode=='percent' and tolerance_value>100:raise ValueError(f'KPI第{number}行百分比超过100')
        if road not in ('ALL','柏油路','环氧路','水泥路'):raise ValueError(f'KPI第{number}行路面无效')
        rule={'obstacle':obstacle,'canonical':canonical(obstacle),'system':system,'road':road,'level':level,'start_cm':start_value,
              'end_cm':end_value,'red_end':end=='红区','mode':mode,'tolerance':tolerance_value,'enabled':enabled=='是','note':note,'line':number,
              'pending':'待人工确认' in note}
        key=tuple(parts[:9])
        if key in seen:
            warnings.append({'line':number,'description':f'重复规则，复用第{seen[key]}行','obstacle':obstacle});continue
        seen[key]=number;rules.append(rule)
    if globals_.get('distance_unit','cm')!='cm':raise ValueError('KPI只支持cm，不能静默换单位')
    threshold=finite(globals_.get('tolerance_percent_start','100'));percent=finite(globals_.get('tolerance_percent','5'))
    if threshold is None or threshold<0 or percent is None or not 0<=percent<=100:raise ValueError('全局容差无效')
    points=[finite(x) for x in globals_.get('tolerance_no_error_points','60,45').split(',') if x.strip()]
    if any(x is None or x<0 for x in points):raise ValueError('免容差点无效')
    # 全程禁报为显式全局范围配置，备注列不决定判定逻辑；只允许低障碍物使用。
    full_run={canonical(value) for value in globals_.get('full_run_no_alarm_obstacles','').split(',') if value.strip()}
    grouped=collections.defaultdict(list)
    for rule in rules:
        rule['full_run']=rule['canonical'] in full_run
        if rule['full_run'] and rule['level']!='low':raise ValueError(f"全程禁报障碍物不能配置为high：{rule['obstacle']}")
        if rule['enabled']:grouped[(rule['canonical'],rule['system'],rule['road'])].append(rule)
    for key,group in grouped.items():
        signatures={(r['level'],r['start_cm'],r['end_cm'],r['red_end'],r['mode'],r['tolerance'],r['full_run']) for r in group}
        if len(signatures)>1:
            for rule in group:rule['conflict']=True
            warnings.append({'line':','.join(str(r['line']) for r in group),'obstacle':key[0],'description':'同一障碍物/系统/路面或别名KPI冲突，需人工确认'})
    if not rules:raise ValueError('配置没有KPI_TABLE规则')
    return {'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'rules':rules,'warnings':warnings,
            'globals':{'threshold':threshold,'percent':percent,'no_error':points,'full_run_no_alarm_obstacles':sorted(full_run)},'defaults':defaults}


def margin(rule,value,config):
    """输入规则/边界cm；输出单侧容差cm，auto对100以上用5%、60/45用0，模式显式优先。"""
    if rule['mode']=='absolute':return rule['tolerance']
    if rule['mode']=='percent':return value*rule['tolerance']/100
    g=config['globals']
    return 0.0 if value in g['no_error'] or value<g['threshold'] else value*g['percent']/100


def infer_identity(source,config,system='自动',road='自动',obstacle=''):
    """输入ASC路径与人工覆盖；输出障碍物/系统/路面/歧义；具体障碍物优先空旷路面，不混淆路面前缀。"""
    path=Path(source);parts=[p for p in (*path.parts[:-1],path.stem) if p];issues=[]
    matched=[];by_part=[]
    empty_road=set(config['globals'].get('full_run_no_alarm_obstacles',[]))
    if obstacle.strip():name=canonical(obstacle);display=obstacle.strip()
    else:
        for part in reversed(parts):
            hits=[]
            for rule in config['rules']:
                label=rule['obstacle']
                if label in GENERIC or label.startswith(('前  ','后  ')):continue
                pattern=re.escape(label)
                if 'cm' in label:pattern=r'(?<![0-9])'+pattern
                if re.search(pattern,part,re.IGNORECASE):hits.append(rule)
            # 柏油路可同时描述路面和空旷场景；路径存在具体障碍物时优先该障碍物。
            specific=[rule for rule in hits if rule['canonical'] not in empty_road]
            hits=specific or hits
            if hits:
                longest=max(len(r['obstacle']) for r in hits)
                by_part.append([r for r in hits if len(r['obstacle'])==longest])
        specific_parts=[[r for r in group if r['canonical'] not in empty_road] for group in by_part]
        specific_parts=[group for group in specific_parts if group]
        by_part=specific_parts or by_part
        if by_part:matched=by_part[0]
        names={r['canonical'] for r in matched}
        all_names={r['canonical'] for group in by_part for r in group}
        if len(names)==1 and len(all_names)==1:name=next(iter(names));display=max(matched,key=lambda r:len(r['obstacle']))['obstacle']
        else:
            name='';display='未识别' if not matched else ' / '.join(sorted(all_names));issues.append('障碍物未识别或有多个候选，请指定障碍物名称')
            if not matched:
                for part in reversed(parts[:-1]):
                    if part not in GENERIC and not re.search(r'(?:Log|run_|controlled|strict|采集|数据|结果|^\d{6,}|^\d+[.-])',part,re.I):
                        name=part;display=part;break
    if system in ('前','后'):systems=[system]
    elif system=='前后':systems=['前','后']
    else:
        systems=[]
        for part in reversed(parts):
            if part in ('前','前系统') or re.search(r'(?:^|[_\s-])前(?:系统)?(?:[_\s-]|$)',part):systems=['前'];break
            if part in ('后','后系统') or re.search(r'(?:^|[_\s-])后(?:系统)?(?:[_\s-]|$)',part):systems=['后'];break
        if not systems:systems=['前','后'];issues.append('系统未识别；前后分别统计，不合并判定')
    if road!='自动':road_value=road
    else:
        roads={r for r in ('柏油路','环氧路','水泥路') if any(r in p for p in parts)}
        road_value=next(iter(roads)) if len(roads)==1 else 'ALL'
        if len(roads)>1:issues.append('路面名称冲突，需人工选择')
    return {'obstacle':name,'obstacle_display':display,'systems':systems,'road':road_value,'issues':issues,'manual_obstacle':bool(obstacle.strip())}


def select_rule(config,identity,system):
    """输入已识别障碍物、系统、路面；精确路面优先ALL，禁用/冲突/待确认不判通过。"""
    candidates=[r for r in config['rules'] if r['canonical']==identity['obstacle'] and r['system']==system]
    exact=[r for r in candidates if r['road']==identity['road']]
    group=exact if exact else [r for r in candidates if r['road']=='ALL']
    active=[r for r in group if r['enabled']]
    if not active:return None,'KPI未配置或已禁用'
    if any(r.get('conflict') for r in active):return None,'KPI配置冲突（高/低或距离/容差不一致）'
    if any(r['pending'] for r in active):return None,'自动补全模板待人工确认'
    return active[0],''


def new_stats():
    """新建每系统统计缓存；仅保存报警区间/方位统计，不保存完整帧，511无效不作为距离。"""
    return {'samples':0,'active':0,'inactive':0,'missing':0,'invalid':0,'alarm_samples':0,'min':None,'max':None,'observed_min':None,'observed_max':None,
            'zones':collections.Counter(),'alarm_distances':collections.Counter(),'directions':{},'segments':[],'open_segment':None,'first':None,'last':None,'state_missing':0,'state_disagreement':0}


def bump(bounds,distance):
    """更新合法距离极值cm；只改统计对象，与算法状态隔离。"""
    bounds['min']=distance if bounds['min'] is None else min(bounds['min'],distance)
    bounds['max']=distance if bounds['max'] is None else max(bounds['max'],distance)


def zone(distance):
    """输入cm；<=30红，(30,70]黄，(70,150]绿，>150无颜色；边界不重叠。"""
    return '红区' if distance<=30 else '黄区' if distance<=70 else '绿区' if distance<=150 else '无颜色'


class Collector:
    """输入当前或已录0x300解码值；只汇总最终距离，USS分区字段不参与KPI。"""
    def __init__(self):
        """创建前后统计；输入无，结果由feed/result取得，不访问板端/宿主私有变量。"""
        self.stats={s:new_stats() for s in FINAL_CHANNELS};self.frames=0;self.previous=None
    def feed(self,t,decoded):
        """输入递增秒及0x300字典；按系统激活和最终有效距离过滤，记录断层，不补帧。"""
        if not math.isfinite(t) or self.previous is not None and t<self.previous:raise ValueError('KPI时间无效或倒退')
        self.previous=t;self.frames+=1
        state=finite(decoded.get('PDC_SysWorkSts'))
        for system,channels in FINAL_CHANNELS.items():
            s=self.stats[system];s['samples']+=1
            if state is None:s['state_missing']+=1
            active=state is not None and state in ACTIVE_STATES[system]
            if active:s['active']+=1
            else:s['inactive']+=1
            distances=[];present=0
            for channel in channels:
                key='PDC_'+channel+'_Dis';distance=finite(decoded.get(key))
                if distance is None or not 0<=distance<=511:continue
                present+=1
                if not 0<=distance<511:continue
                if not active:s['state_disagreement']+=1;continue
                s['observed_min']=distance if s['observed_min'] is None else min(s['observed_min'],distance)
                s['observed_max']=distance if s['observed_max'] is None else max(s['observed_max'],distance)
                if distance>150:continue
                distances.append(distance);s['alarm_distances'][str(distance)]+=1
                item=s['directions'].setdefault(channel,{'min':None,'max':None,'samples':0,'zones':collections.Counter(),'first':t,'last':t})
                bump(item,distance);item['samples']+=1;item['last']=t;item['zones'][zone(distance)]+=1
            if present!=len(channels):s['missing']+=1
            if distances:
                d=min(distances);s['alarm_samples']+=1;bump(s,d);s['zones'][zone(d)]+=1
                s['first']=t if s['first'] is None else s['first'];s['last']=t
                segment=s['open_segment']
                if segment is None or t-segment['last']>0.100001:
                    segment={'first':t,'last':t,'min':d,'max':d,'samples':0};s['segments'].append(segment);s['open_segment']=segment
                bump(segment,d);segment['last']=t;segment['samples']+=1
            else:
                if active:s['invalid']+=1
                s['open_segment']=None
    def result(self):
        """输出JSON兼容汇总副本；无帧/无激活/缺字段均保留计数，不宣称低障碍物达标。"""
        output={}
        for system,s in self.stats.items():
            output[system]={k:v for k,v in s.items() if k!='open_segment'}
        return {'frames':self.frames,'systems':output,'distance_contract':DISTANCE_CONTRACT}


def distance_label(maximum,minimum):
    """输入报警范围端点cm或None；输出便于人工查看的范围，未到红区保留实际cm。"""
    if maximum is None:return '不报警'
    end='红区('+f'{minimum:g}cm)' if minimum<=30 else f'{minimum:g}cm'
    return f'{maximum:g}cm—{end}'


def evaluate(collector,config,identity,metadata,coverage_confirmed=False):
    """按最终距离评价；禁报无报警按用户规则视为已抑制并通过，缺报文/字段仍不足；全程禁报检查全部报警。"""
    data=collector.result() if isinstance(collector,Collector) else collector;rows=[];direction_rows=[];segment_rows=[]
    legacy_distance_contract=data.get('distance_contract')!=DISTANCE_CONTRACT
    if legacy_distance_contract:data=Collector().result()
    for system in identity['systems']:
        s=data['systems'][system];rule,problem=select_rule(config,identity,system)
        if legacy_distance_contract:
            problem='历史统计含侧边SDW或口径未知，无法从汇总剥离；请重新统计原Log/NewLog'
        verdict='配置待确认' if problem else '数据不足';reason=problem
        requirement='未配置';tolerance='';intersections=0
        if rule and not problem:
            start=rule['start_cm'];end=rule['end_cm'];start_tol=margin(rule,start,config);end_tol=margin(rule,end,config)
            requirement=('应报警 ' if rule['level']=='high' else '禁报 ')+f'{start:g}cm—'+('红区' if rule['red_end'] else f'{end:g}cm')
            tolerance=f'起点±{start_tol:g}cm；终点±{end_tol:g}cm'
            if rule['full_run']:requirement='全程禁报（空旷路面）';tolerance='全程禁报，不使用区间容差'
            if not data['frames']:reason='没有0x300最终输出帧'
            elif s['missing'] or s['state_missing']:reason='最终距离字段无效/缺失或状态缺失'
            elif rule['level']=='high' and not s['active']:reason='本系统没有激活样本，无法评价应报警输出'
            elif rule['level']=='high':
                # 红区要求到达<=30cm；不把容差扩展到红区以外。
                end_limit=30.0 if rule['red_end'] else end+end_tol
                good=[v for v in s['segments'] if v['max']>=start-start_tol and v['min']<=end_limit]
                if good:verdict='符合KPI';reason='同一连续报警段覆盖应报警起点并到达终点'
                elif s['alarm_samples']:
                    verdict='不符合KPI'
                    defects=[]
                    if s['max']<start-start_tol:defects.append('最远报警未达到KPI起点（计入容差）')
                    if s['min']>end_limit:defects.append('未到红区' if rule['red_end'] else '最近报警未达到KPI终点')
                    if not defects:defects.append('总范围到达两端，但中间断报/时间断层，未形成连续覆盖')
                    reason='；'.join(defects)
                elif coverage_confirmed:verdict='不符合KPI';reason='已确认测试区间覆盖，但没有最终报警'
                else:reason='无最终报警；未确认测试覆盖KPI区间'
            else:
                low_bound=0.0 if rule['red_end'] else max(0,end-end_tol);upper=start+start_tol
                intersections=sum(count for distance,count in s['alarm_distances'].items() if rule['full_run'] or low_bound<=float(distance)<=upper)
                if intersections:verdict='不符合KPI';reason=('全程禁报场景出现最终PDC报警' if rule['full_run'] else '禁报区域出现最终PDC报警')+'（依据输出距离，非障碍物真值）'
                else:
                    verdict='符合KPI'
                    reason='没有最终PDC报警，按禁报KPI视为已抑制报警' if not s['alarm_samples'] else '禁报区域未出现最终PDC报警，符合禁报KPI'
        if '路面名称冲突，需人工选择' in identity['issues']:verdict='配置待确认';reason='路面冲突'
        row={'障碍物':identity['obstacle_display'],'规范障碍物':identity['obstacle'],'系统':system,'路面':identity['road'],'KPI要求':requirement,
             '最终报警输出范围':distance_label(s['max'],s['min']),'结论':verdict,'原因':reason,'输出方位':'、'.join(DIRECTIONS[c] for c in s['directions']) or '无',
             '最远报警_cm':s['max'],'最近报警_cm':s['min'],'红区报警帧':s['zones'].get('红区',0),'黄区报警帧':s['zones'].get('黄区',0),'绿区报警帧':s['zones'].get('绿区',0),
             '首次报警_s':s['first'],'最后报警_s':s['last'],'0x300帧数':data['frames'],'系统激活帧':s['active'],'无有效距离激活帧':s['invalid'],
             '最终距离字段缺失帧':s['missing'],'连续报警段数':len(s['segments']),'容差':tolerance,'KPI配置行':rule['line'] if rule else None,
             '人工确认测试区间覆盖':'是' if coverage_confirmed else '否','身份识别说明':'；'.join(identity['issues']),'数据来源':metadata.get('source_kind','当前仿真'),
             '原Log文件名':Path(metadata.get('input','')).name,'原Log完整路径':metadata.get('input',''),'结果目录':metadata.get('output',''),'统计口径':'前后各4路PDC距离/连续段；排除FLS/FRS/RLS/RRS侧边SDW；无障碍物真值'}
        rows.append(row)
        row['统计方式']='直接Log统计（未仿真）' if metadata.get('analysis_mode')=='direct_log' else '仿真后统计'
        for c,v in s['directions'].items():direction_rows.append({'障碍物':row['障碍物'],'系统':system,'输出方位':DIRECTIONS[c],'DBC信号':'PDC_'+c+'_Dis','报警范围':distance_label(v['max'],v['min']),'最远_cm':v['max'],'最近_cm':v['min'],'报警帧':v['samples'],'红区帧':v['zones'].get('红区',0),'黄区帧':v['zones'].get('黄区',0),'绿区帧':v['zones'].get('绿区',0),'首次_s':v['first'],'最后_s':v['last'],'原Log':row['原Log完整路径']})
        for index,v in enumerate(s['segments'],1):segment_rows.append({'障碍物':row['障碍物'],'系统':system,'报警段序号':index,'开始_s':v['first'],'结束_s':v['last'],'报警范围':distance_label(v['max'],v['min']),'最远_cm':v['max'],'最近_cm':v['min'],'报警帧':v['samples'],'原Log':row['原Log完整路径']})
    return {'contract':CONTRACT,'rows':rows,'directions':direction_rows,'segments':segment_rows,'statistics':data,'identity':identity,'metadata':metadata,
            'configuration':{'path':config['path'],'sha256':config['sha256'],'warnings':config['warnings']},'scope':'只统计前后8路PDC；排除侧边4路SDW与综合最小距离；511无效、非激活不报警'}


def summarize_rows(rows):
    """输入批次逐Log结果；按障碍物/系统/路面/KPI/来源汇总，显示各实际范围，禁止拼极值造通过。"""
    grouped=collections.defaultdict(list)
    for row in rows:grouped[(row['障碍物'],row['系统'],row['路面'],row['KPI要求'],row.get('数据来源',''))].append(row)
    overview=[]
    for key,items in grouped.items():
        counts=collections.Counter(row['结论'] for row in items)
        decision='不符合KPI' if counts['不符合KPI'] else '配置待确认' if counts['配置待确认'] else '数据不足' if counts['数据不足'] else '符合KPI'
        ranges='；'.join(dict.fromkeys(row['最终报警输出范围'] for row in items))
        directions='、'.join(dict.fromkeys(d for row in items for d in row['输出方位'].split('、') if d!='无')) or '无'
        failed='；'.join(dict.fromkeys(Path(row.get('原Log完整路径','')).name for row in items if row['结论']=='不符合KPI'))
        sources='；'.join(dict.fromkeys(row.get('原Log完整路径','') for row in items))
        overview.append({'障碍物':key[0],'系统':key[1],'路面':key[2],'KPI要求':key[3],'各Log最终报警范围':ranges,'输出方位':directions,'数据来源':key[4],
            'Log数量':len(items),'符合数量':counts['符合KPI'],'不符合数量':counts['不符合KPI'],'数据不足数量':counts['数据不足'],'配置待确认数量':counts['配置待确认'],
            '汇总结论':decision,'不符合Log':failed,'原Log来源':sources,'备注':'各Log独立判定；范围保留各次实际结果，不拼不同Log极值。详情在本工作簿逐Log_KPI页'})
    return overview


def write_workbook(path,results,config):
    """输入新Excel路径/统计结果；输出按Log、障碍物、方位、连续段与冲突着色表，可筛选冻结。"""
    from openpyxl import Workbook,load_workbook
    from openpyxl.styles import PatternFill,Font
    from excel_report_v2 import safe_cell,style_sheet
    path=Path(path)
    if path.exists():raise FileExistsError(path)
    book=Workbook();book.remove(book.active)
    rows=[r for result in results for r in result['rows']]
    overview=summarize_rows(rows)
    tables=[('障碍物汇总',overview),('逐Log_KPI',rows),('输出方位',[r for v in results for r in v['directions']]),('连续报警段',[r for v in results for r in v['segments']]),('配置问题',config['warnings'])]
    colors={'符合KPI':'DFF1E3','不符合KPI':'FADBD8','数据不足':'FFF0C2','配置待确认':'FFE2C2'}
    expected={}
    for title,records in tables:
        sheet=book.create_sheet(title)
        headers=list(records[0]) if records else ['说明']
        sheet.append(headers)
        for record in records:
            sheet.append([safe_cell(record.get(k)) for k in headers])
            result=record.get('结论',record.get('汇总结论'))
            if result in colors:
                for cell in sheet[sheet.max_row]:cell.fill=PatternFill('solid',fgColor=colors[result])
        if not records:sheet.append(['无相应数据；不表示KPI通过'])
        style_sheet(sheet);sheet.freeze_panes='E2'
        for cell in sheet[1]:sheet.column_dimensions[cell.column_letter].width=min(58,max(14,len(str(cell.value))*2+2))
        expected[title]=[[None if v=='' else v for v in r] for r in sheet.values]
    summary=book.create_sheet('统计说明');summary.append(['项目','内容'])
    for k,v in {'版本':CONTRACT,'KPI配置':config['path'],'配置SHA256':config['sha256'],'报警色区':'<=30cm红；30<d<=70黄；70<d<=150绿；d>150无颜色',
      '统计方式':'；'.join(dict.fromkeys('直接Log统计（未仿真）' if v['metadata'].get('analysis_mode')=='direct_log' else '仿真后统计' for v in results)),
      '判定输入':'0x300前FL/FML/FMR/FR、后RL/RML/RMR/RR；排除FLS/FRS/RLS/RRS侧边SDW及综合Min_Dis；511无效',
      '连续段':'无最终报警即断段；相邻0x300相隔>100ms断段；不合并不同Log或不同报警段两端',
      '低障碍物':'禁报区域有最终报警判不符合；没有最终报警视为已抑制，符合禁报KPI；不要求人工确认覆盖或系统激活；缺0x300/字段无效或缺失/状态缺失仍为数据不足'
      ,'空旷柏油路':'全程禁报；任一最终报警都不符合；路径同时有具体障碍物时按该障碍物统计',
      '缺少真实值':'未取得障碍物真实距离；输出覆盖统计不证明距离精度/漏检率/整车验收',
      '路面规则':'所选路面精确规则优先ALL；禁用规则不自动启用',
      '配置冲突':'保留原模板值；同一对象别名/路面/系统冲突不判通过',
      '原Log只读':'配置和ASC原件不修改；未知障碍物模板写结果目录，确认后合入自己的配置'}.items():summary.append([k,safe_cell(v)])
    for index,result in enumerate(results,1):summary.append([f'来源{index}',safe_cell(result['metadata'])])
    style_sheet(summary);summary.column_dimensions['B'].width=110
    path.parent.mkdir(parents=True,exist_ok=True);book.save(path)
    check=load_workbook(path,data_only=True)
    for title,values in expected.items():
        if [list(r) for r in check[title].values]!=values:raise AssertionError('KPI Excel读回不一致：'+title)
    check.close();return str(path)


def write_templates(path,identities,config):
    """未知障碍物按DEFAULT_KPI生成前后模板到结果目录；原配置不自动覆盖，未确认模板不用于达标。"""
    known={r['canonical'] for r in config['rules']};unknown={i['obstacle'] for i in identities if i['obstacle'] and i['obstacle'] not in known}
    if not unknown:return None
    defaults=config['defaults'];lines=['# 新障碍物默认模板；确认类型/距离后合入KPI配置。','[KPI_TABLE]']
    for name in sorted(unknown):
        for system in FINAL_CHANNELS:
            lines.append('|'.join([name,system,'ALL',defaults.get('obstacle_level','high'),defaults.get('start_cm','100'),defaults.get('end_zone','红区'),defaults.get('tolerance_mode','auto'),defaults.get('tolerance_value',''),defaults.get('enabled','是'),'自动新增模板；待人工确认']))
    Path(path).write_text('\n'.join(lines)+'\n',encoding='utf-8');return str(path)


def finish_case(collector,config_path,source,out,profile,system='自动',road='自动',obstacle='',coverage_confirmed=False,extra=None):
    """仿真结束返回内存统计，嵌入既有summary.json；不创建逐Log的KPI文件或模板，不重跑算法。"""
    config=load_config(config_path);identity=infer_identity(source,config,system,road,obstacle)
    result=evaluate(collector,config,identity,{'input':str(Path(source).resolve()),'output':str(Path(out).resolve()),'profile':profile,'source_kind':'当前仿真',**(extra or {}),'analysis_mode':'simulation','algorithm_executed':True},coverage_confirmed)
    # 每例仅返回统计，复用已有summary.json承载；所有KPI文件由批次统一导出。
    return result


def batch_workbook(out,case_records,config_path):
    """读取已完成案例KPI；重复源仍保持身份，失败例显式数据不足，汇总不拼范围或隐藏失败。"""
    config=load_config(config_path);results=[]
    for record in case_records:
        summary=Path(record['output'])/'summary.json'
        result=json.loads(summary.read_text(encoding='utf-8')).get('kpi') if summary.is_file() else None
        # 只读兼容2.4.0历史批次，不创建新的逐Log KPI文件。
        legacy=Path(record['output'])/'kpi_summary.json'
        if not result or 'statistics' not in result:
            result=json.loads(legacy.read_text(encoding='utf-8')) if legacy.is_file() else None
        if result and record.get('status') not in ('failed','timeout') and record.get('primary_status') not in ('failed','timeout'):
            # 同内容不同场景不能复用别人的障碍物KPI；使用其输出统计，按当前源身份重判。
            identity=infer_identity(record['input'],config,record.get('kpi_system','自动'),record.get('kpi_road','自动'),record.get('kpi_obstacle',''))
            result=evaluate(result['statistics'],config,identity,{**result['metadata'],'input':record['input'],'duplicate_of':record.get('duplicate_of')},record.get('kpi_coverage',False))
        else:
            identity=infer_identity(record['input'],config,record.get('kpi_system','自动'),record.get('kpi_road','自动'),record.get('kpi_obstacle',''))
            result=evaluate(Collector(),config,identity,{'input':record['input'],'output':record['output'],'source_kind':'仿真失败/超时'},False)
            for row in result['rows']:row['结论']='数据不足';row['原因']='案例执行失败/超时或缺少KPI结果，不能判通过'
        results.append(result)
    workbook=write_workbook(Path(out)/'批次PDC_KPI汇总.xlsx',results,config)
    write_templates(Path(out)/'KPI新增障碍物模板.ini',[v['identity'] for v in results],config)
    (Path(out)/'batch_kpi_summary.json').write_text(json.dumps({'contract':CONTRACT,'analysis_mode':'simulation','results':results,'excel':workbook},ensure_ascii=False,indent=2),encoding='utf-8')
    return workbook


def analyze_files(args):
    """直接统计已有实车/仿真ASC：只解码0x300，不加载DLL、不回灌、不同步正式源码。"""
    from replay_v2 import sha
    from asc_io import iter_frames
    from sim_dependencies import dbc_library
    started=time.monotonic();sources=[Path(value).resolve() for value in args.files]
    if not sources:raise ValueError('没有选择ASC，不能生成空的KPI汇总')
    if not getattr(args,'dbc',None):
        raise ValueError('请明确选择与当前日志匹配的DBC，不能自动回退旧工程协议。')
    from engineering_paths import check_export_path
    from project_context import workspace
    protected_repo=getattr(args,'protected_repo','') or workspace()
    out=check_export_path(args.output,protected_repo)
    config=load_config(args.kpi_config)
    if out.exists():raise FileExistsError(out)
    dbc=Path(args.dbc).expanduser().resolve();database=dbc_library().database.load_file(str(dbc),strict=False);message=database.get_message_by_frame_id(0x300)
    out.mkdir(parents=True)
    (out/'KPI使用配置.ini').write_bytes(Path(args.kpi_config).read_bytes())
    print('KPI_DIRECT_LOG_TOTAL',len(sources),'ALGORITHM_EXECUTED false DLL_LOADED false',flush=True)
    results=[]
    for index,source in enumerate(sources,1):
        case_started=time.monotonic();identity=infer_identity(source,config,args.kpi_system,args.kpi_road,args.kpi_obstacle);collector=Collector();fail='';input_sha=None;parsed=0;pdc_channel=None
        print('KPI_CASE_START',index,'/',len(sources),source,flush=True)
        try:
            input_sha=sha(source)
            for frame in iter_frames(source):
                parsed+=1
                if frame.ident==0x300:
                    if pdc_channel is not None and pdc_channel!=frame.channel:raise ValueError('多个通道包含0x300，不能混合统计；请先按通道拆分Log')
                    pdc_channel=frame.channel
                    if len(frame.payload)!=message.length:raise ValueError('0x300长度不符合DBC')
                    collector.feed(frame.timestamp,message.decode(frame.payload,decode_choices=False))
        except Exception as error:fail=str(error)
        result=evaluate(collector,config,identity,{'input':str(source),'output':str(out.resolve()),'source_kind':args.kpi_source,'input_sha256':input_sha,'dbc':str(dbc),'dbc_sha256':sha(dbc),'analysis_mode':'direct_log','algorithm_executed':False,'dll_loaded':False,'parsed_frames':parsed,'pdc_channel':pdc_channel,'elapsed_wall_s':round(time.monotonic()-case_started,3)},args.kpi_coverage)
        if fail:
            for row in result['rows']:row['结论']='数据不足';row['原因']='解析失败，部分结果不作验收：'+fail
        results.append(result);print('KPI_CASE',index,'/',len(sources),source,'PDC_FRAMES',collector.frames,[r['结论'] for r in result['rows']],flush=True)
    workbook=write_workbook(out/'批次PDC_KPI汇总.xlsx',results,config)
    write_templates(out/'KPI新增障碍物模板.ini',[v['identity'] for v in results],config)
    (out/'batch_kpi_summary.json').write_text(json.dumps({'contract':CONTRACT,'analysis_mode':'direct_log','algorithm_executed':False,'dll_loaded':False,'elapsed_wall_s':round(time.monotonic()-started,3),'results':results,'excel':workbook},ensure_ascii=False,indent=2),encoding='utf-8')
    print('KPI_RESULT',workbook,flush=True);return int(any(r['原因'].startswith('解析失败') for v in results for r in v['rows']))


def add_arguments(parser):
    """为仿真/批次统一追加KPI选项；未选kpi不读取配置，默认保持旧行为。"""
    from sim_runtime import home
    parser.add_argument('--kpi-config',type=Path,default=home()/'pdc_kpi_v3.ini')
    parser.add_argument('--kpi-system',choices=['自动','前','后','前后'],default='自动')
    parser.add_argument('--kpi-road',choices=['自动','ALL','柏油路','环氧路','水泥路'],default='自动')
    parser.add_argument('--kpi-obstacle',default='')
    parser.add_argument('--kpi-coverage',action='store_true',help='高障碍物无报警时，人工确认测试覆盖KPI区间用于判定应报未报；禁报无报警不要求此项')
    return parser


def main():
    """直接统计命令行入口；输出新目录，配置错误明确返回失败，不修改MCU或ASC原件。"""
    parser=add_arguments(argparse.ArgumentParser(description=__doc__))
    parser.add_argument('--files',type=Path,nargs='+',required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--dbc',type=Path,required=True)
    parser.add_argument('--kpi-source',choices=['实车录制','已有仿真ASC','未知来源ASC'],default='实车录制')
    return analyze_files(parser.parse_args())
if __name__=='__main__':raise SystemExit(main())
