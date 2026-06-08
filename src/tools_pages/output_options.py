# -*- coding: utf-8 -*-
"""仿真导出选项；未选文件不采集/写入。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/output_options.py
OPTIONS={
 'asc_new':('NewLog.asc','公司上位机回放，含保真的输入与当前输出'),
 'asc_input':('InputOnly.asc','仅保留回灌输入'),
 'pdc':('PDC最终及分区.xlsx','前后8路PDC、侧边SDW分表；保留原始报文参考'),
 'vehicle':('车身接口.xlsx','当前401/6F3公开输入与实际算法消费值'),
 'raw':('原始探头.xlsx','12路原始输入'),
 'dece_packets':('DECE发送结果.xlsx','当前200/201实际DBC信号'),
 'dece':('DECE.xlsx','旧18列组合表，仍有未映射项'),
 'siggroup':('信号组.xlsx','当前信号组缓存'),
 'follow':('距离跟踪.xlsx','旧列契约，Follow_Type是枚举不是有效布尔'),
 'tracking':('PDC跟踪状态.xlsx','真实运动/盲区/Follow/强跟踪布尔及连续计数'),
 'trace':('交互诊断记录.sqlite3','逐20ms车身/ODO/算法/Follow/坐标变量；只读回放数据源'),
 'sdw':('SDW.xlsx','当前区域输出，端探头仍未映射'),
 'native_coordinates':('当前系统最近点坐标.xlsx','当前结构的原生最近点'),
 'coordinates':('目标坐标.xlsx','旧17列契约，仍有缺失项'),
 'legacy':('旧输出参考.xlsx','旧200/201/300，仅参考不回灌'),
 'plot':('distance_plot.svg','前后最小距离曲线'),
 'pointcloud':('当前点云输出.xlsx','当前PointCloud真实公开输出；16对象原始编码，不作真值'),
 'precision':('精度评估.xlsx','未覆盖说明，缺真实值'),
 'kpi':('批次PDC_KPI汇总.xlsx','每批一份，包含全部Log的障碍物/方位/距离/结论'),
 'batch_overview':('批次总览.xlsx','批次结果索引')}
PRESETS={
 '快速查看':['asc_new','pdc','batch_overview'],
 '仅ASC回放':['asc_new'],
 'PDC调试':['asc_new','pdc','vehicle','siggroup','follow','tracking','trace','plot','batch_overview'],
 '交互调试':['trace','asc_new','pdc','vehicle','tracking','plot'],
 'DECE调试':['asc_new','raw','vehicle','dece_packets','batch_overview'],
 '完整导出':list(OPTIONS),
 '仅运行摘要':[]}
DEFAULT=PRESETS['快速查看']

def normalize(value):
    """输入None/逗号串/键列表；None向后兼容全部，空集合仅摘要，未知键报错。"""
    if isinstance(value,str) and value.strip().lower() in ['none','summary']:return []
    keys=list(OPTIONS) if value is None else [x.strip() for x in value.split(',') if x.strip()] if isinstance(value,str) else list(value)
    unknown=set(keys)-set(OPTIONS)
    if unknown:raise ValueError('未知输出选项：'+','.join(sorted(unknown)))
    return [x for x in OPTIONS if x in keys]
