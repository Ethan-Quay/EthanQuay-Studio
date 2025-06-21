# -*- coding: utf-8 -*-
"""Catalog and extraction for interactive debug variables.

Every value is either an observed input/host/production output or None when the
current public interface does not expose it. No field here is inferred from a
warning result, and no unavailable old printf field is renamed as an equivalent.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/diagnostic_catalog.py
from __future__ import annotations
from trace_store import Variable
import replay as old
from pdc_output_contract import SDW_FINAL,pdc_minimum

SENSORS = ('FLS','FL','FML','FMR','FR','FRS','RLS','RL','RML','RMR','RR','RRS')
TRACKING_NAMES = (
    ('time_s','诊断时间','s','number'),
    ('move_direction','运动方向枚举','','enum'),
    ('signed_move_mm','有符号移动量','mm','number'),
    ('follow_count','Follow数量','','number'),
    ('system_distance_mm','系统距离','mm','number'),
    ('system_distance_valid_count','系统距离连续有效计数','','number'),
    ('blind_follow_flag','盲区跟踪标志','','flag'),
    ('blind_follow_invalid_count','盲区失效计数','','number'),
    ('follow0_valid','Follow0有效','','flag'),
    ('follow0_valid_count','Follow0连续有效计数','','number'),
    ('follow0_invalid_count','Follow0连续无效计数','','number'),
    ('force_follow0','Follow0强跟踪','','flag'),
    ('force_follow0_count','Follow0强跟踪计数','','number'),
    ('follow0_distance_mm','Follow0距离','mm','number'),
    ('follow1_valid','Follow1有效','','flag'),
    ('follow1_valid_count','Follow1连续有效计数','','number'),
    ('follow1_invalid_count','Follow1连续无效计数','','number'),
    ('force_follow1','Follow1强跟踪','','flag'),
    ('force_follow1_count','Follow1强跟踪计数','','number'),
    ('follow1_distance_mm','Follow1距离','mm','number'),
    ('measurement_odo_x_mm','测量开始ODO X','mm','number'),
    ('measurement_odo_y_mm','测量开始ODO Y','mm','number'),
)
FOLLOW_SCHEMA_NAMES = {
    0:'时间_s',1:'工作模式',2:'运动方向',
    3:'SysDistance0（未映射）',4:'SysDistance1（未映射）',5:'StableDis（未映射）',6:'High_Valid（未映射）',
    7:'主发Follow距离0',9:'主发回波高度0',10:'主发目标高度0',11:'主发点线形状0',12:'主发跟踪类型0',13:'主发目标类型0',
    15:'主发Follow距离1',17:'主发回波高度1',18:'主发目标高度1',19:'主发点线形状1',20:'主发跟踪类型1',21:'主发目标类型1',
    22:'平行墙标志',23:'平行墙计数',24:'主发实际距离0',25:'主发最大高度0',26:'主发实际距离1',27:'主发最大高度1',
    28:'左监听Follow距离0',29:'左监听回波高度0',30:'左监听目标高度0',31:'左监听Follow距离1',32:'左监听回波高度1',33:'左监听目标高度1',
    34:'左监听实际距离0',35:'左监听最大高度0',36:'左监听实际距离1',37:'左监听最大高度1',
    38:'右监听Follow距离0',39:'右监听回波高度0',40:'右监听目标高度0',41:'右监听Follow距离1',42:'右监听回波高度1',43:'右监听目标高度1',
    44:'右监听实际距离0',45:'右监听最大高度0',46:'右监听实际距离1',47:'右监听最大高度1',
}

def variable_definitions():
    variables = [
        Variable('time_ms','调度时间','ms','number','HostV2_Tick参数'),
        Variable('wave.valid','发波模式来源有效','','flag','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.recorded_mode','已录阈值模式','','enum','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.actual_operating_mode','实际工作模式（非阈值枚举）','','enum','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.rte_mode','当帧RTE阈值模式','','enum','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.pdc_mode','当帧PDC阈值模式','','enum','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.age_ms','模式快照年龄','ms','number','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.mode_changes','已录模式切换次数','','number','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.unconfirmed_raw_frames','回波模式未确认次数','','number','V1回波模式标记与当前模式有效性统计'),
        Variable('wave.raw_mode_mismatches','回波/当前模式不一致次数','','number','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),
        Variable('wave.selection_review_required','模式选表需确认','','flag','当前6F3独立RTE模式/当帧实际消费读取；无硬件同代次证明'),

        Variable('vehicle.raw_gear','车身源挡位','','enum','HostV2_ReadVehicle[1]'),
        Variable('vehicle.public_gear','公共挡位','','enum','HostV2_ReadVehicle[2]'),
        Variable('vehicle.raw_speed_kmh','车身源车速','km/h','number','HostV2_ReadVehicle[3]'),
        Variable('vehicle.public_speed_0_01_kmh','公共车速','0.01km/h','number','HostV2_ReadVehicle[4]'),
        Variable('vehicle.pdc_speed_0_01_kmh','PDC车速','0.01km/h','number','HostV2_ReadVehicle[5]'),
        Variable('vehicle.raw_steer_deg','车身源转角','deg','number','HostV2_ReadVehicle[6]'),
        Variable('vehicle.public_steer_deg','公共转角','deg','number','HostV2_ReadVehicle[7]'),
        Variable('vehicle.raw_yaw_deg_s','车身源横摆','deg/s','number','HostV2_ReadVehicle[8]'),
        Variable('vehicle.public_yaw_deg_s','公共横摆','deg/s','number','HostV2_ReadVehicle[9]'),
        Variable('vehicle.speed_qf','车速有效位','','flag','HostV2_ReadVehicle[10]'),
        Variable('vehicle.age_ms','301/车身年龄','ms','number','HostV2_ReadVehicle[11]'),
        Variable('vehicle.pdc_status','PrkgDstCtrlSts','','enum','HostV2_ReadVehicle[12]'),
        Variable('vehicle.controlled','controlled受控假设','','flag','HostV2_ReadVehicle[13]'),
        Variable('odo.x_mm','ODO X','mm','number','输入0x6F3 Car_Odo_X'),
        Variable('odo.y_mm','ODO Y','mm','number','输入0x6F3 Car_Odo_Y'),
        Variable('odo.yaw_rad','ODO航向','rad','number','输入0x6F3 Car_Odo_YawAngle'),
        Variable('pdc.fault_warn','PDC故障/报警','','enum','0x300 PDC_FaultWarn'),
        Variable('pdc.sys_work_status','PDC系统工作状态','','enum','0x300 PDC_SysWorkSts'),
        Variable('pdc.front_min_distance_cm','PDC前向四路最小距离（工具计算）','cm','number','min(FL/FML/FMR/FR)；非报文综合Min_Dis'),
        Variable('pdc.front_stop_request','综合前向停止请求（含SDW）','','flag','0x300 PDC_FrontStopReq'),
        Variable('pdc.rear_min_distance_cm','PDC后向四路最小距离（工具计算）','cm','number','min(RL/RML/RMR/RR)；非报文综合Min_Dis'),
        Variable('pdc.rear_stop_request','综合后向停止请求（含SDW）','','flag','0x300 PDC_RearStopReq'),
    ]
    for name in SDW_FINAL:
        variables.append(Variable('sdw.distance.'+name,'SDW侧边最终 '+name,'cm','number','0x300 '+name+'；历史PDC_前缀，实际SDW来源'))
    for name in ('PDC_FrontMin_Dis','PDC_RearMin_Dis'):
        variables.append(Variable('reference.'+name,'报文综合最小距离（含SDW） '+name,'cm','number','0x300 原字段；非纯PDC'))
    for name in old.FINAL:
        variables.append(Variable('pdc.distance.'+name,'PDC最终 '+name,'cm','number','0x300 '+name))
    for name in old.ALG:
        variables.append(Variable('algorithm.'+name,name,'原始量化值','number','0x300 '+name+'；DBC未声明unit'))
    for name in old.SDW:
        variables.append(Variable('sdw.'+name,name,'原始量化值','number','0x300 '+name+'；DBC未声明unit'))
    for sensor in SENSORS:
        for key,label,unit,kind in TRACKING_NAMES:
            variables.append(Variable(f'tracking.{sensor}.{key}',f'{sensor} {label}',unit,kind,f'HostV2_ReadTracking {sensor}'))
        for index,label in FOLLOW_SCHEMA_NAMES.items():
            unavailable = index in {3,4,5,6}
            unit = 'mm' if any(term in label for term in ('距离','高度')) else ''
            kind = 'flag' if '标志' in label else 'enum' if any(term in label for term in ('类型','模式','方向','形状')) else 'number'
            variables.append(Variable(f'follow.{sensor}.field{index}',f'{sensor} {label}',unit,kind,f'HostV2_ReadSchema(category=2) index={index}',not unavailable,'当前公开结构无等价字段' if unavailable else ''))
        variables.extend([
            Variable(f'coord.{sensor}.system_distance_mm',f'{sensor} 系统最近距离','mm','number','HostV2_ReadSchema(category=6) index=3'),
            Variable(f'coord.{sensor}.object_car_x_mm',f'{sensor} 目标车体X','mm','number','HostV2_ReadSchema(category=6) index=4'),
            Variable(f'coord.{sensor}.object_car_y_mm',f'{sensor} 目标车体Y','mm','number','HostV2_ReadSchema(category=6) index=5'),
            Variable(f'coord.{sensor}.object_odo_x_mm',f'{sensor} 目标ODO X','mm','number','HostV2_ReadSchema(category=6) index=6'),
            Variable(f'coord.{sensor}.object_odo_y_mm',f'{sensor} 目标ODO Y','mm','number','HostV2_ReadSchema(category=6) index=7'),
        ])
        for side in ('master','left','right'):
            for echo in range(2):
                variables.extend([
                    Variable(f'raw.{sensor}.{side}{echo}_distance',f'{sensor} {side}{echo}距离','原始量化值','number',f'输入原始回波 {sensor}'),
                    Variable(f'raw.{sensor}.{side}{echo}_height',f'{sensor} {side}{echo}高度','原始量化值','number',f'输入原始回波 {sensor}'),
                ])
    return variables

def collect(values, *, time_ms, vehicle, odo, pdc, host, raw_state, trace_detail=True):
    """Append one complete observation row; never convert missing to zero."""
    values['time_ms'] = time_ms
    if vehicle is not None:
        positions = ['raw_gear','public_gear','raw_speed_kmh','public_speed_0_01_kmh','pdc_speed_0_01_kmh','raw_steer_deg','public_steer_deg','raw_yaw_deg_s','public_yaw_deg_s','speed_qf','age_ms','pdc_status','controlled']
        for index,key in enumerate(positions,1):values['vehicle.'+key] = vehicle[index]
    if odo is not None:
        values.update({'odo.x_mm':odo.get('Car_Odo_X'),'odo.y_mm':odo.get('Car_Odo_Y'),'odo.yaw_rad':odo.get('Car_Odo_YawAngle')})
    if pdc is not None:
        targets = {'PDC_FaultWarn':'pdc.fault_warn','PDC_SysWorkSts':'pdc.sys_work_status','PDC_FrontMin_Dis':'pdc.front_min_distance_cm','PDC_FrontStopReq':'pdc.front_stop_request','PDC_RearMin_Dis':'pdc.rear_min_distance_cm','PDC_RearStopReq':'pdc.rear_stop_request'}
        for key,target in targets.items():values[target] = pdc.get(key)
        values['pdc.front_min_distance_cm']=pdc_minimum(pdc,'前')
        values['pdc.rear_min_distance_cm']=pdc_minimum(pdc,'后')
        for name in SDW_FINAL:values['sdw.distance.'+name]=pdc.get(name)
        for name in ('PDC_FrontMin_Dis','PDC_RearMin_Dis'):values['reference.'+name]=pdc.get(name)
        for name in old.FINAL:values['pdc.distance.'+name] = pdc.get(name)
        for name in old.ALG:values['algorithm.'+name] = pdc.get(name)
        for name in old.SDW:values['sdw.'+name] = pdc.get(name)
    values.update(raw_state)
    if trace_detail:
        for group in range(2):
            for channel in range(6):
                sensor=SENSORS[group*6+channel]
                tracking=host.tracking(group,channel)
                for index,(key,_,_,_) in enumerate(TRACKING_NAMES):values[f'tracking.{sensor}.{key}'] = tracking[index]
                follow=host.schema(2,group,channel,48)
                for index in FOLLOW_SCHEMA_NAMES:values[f'follow.{sensor}.field{index}'] = follow[index]
                coord=host.schema(6,group,channel,8)
                for index,key in enumerate(['system_distance_mm','object_car_x_mm','object_car_y_mm','object_odo_x_mm','object_odo_y_mm'],3):values[f'coord.{sensor}.{key}'] = coord[index]
    return values

def raw_values(sensor, decoded):
    result={}
    for side,prefix in [('master','Master_Distance'),('left','LeftListen_Distance'),('right','RightListen_Distance')]:
        height='Master_EchoHigh' if side=='master' else 'LeftListen_EchoHigh' if side=='left' else 'RightListen_EchoHigh'
        for echo in range(2):
            result[f'raw.{sensor}.{side}{echo}_distance'] = decoded.get(f'{prefix}_{echo}')
            result[f'raw.{sensor}.{side}{echo}_height'] = decoded.get(f'{height}_{echo}')
    return result


def full_variable_definitions(build_directory=None):
    """Current DLL-bound catalogue. A historical trace always owns its own schema."""
    from native_symbols import load_catalog
    if build_directory is None:
        from current_runtime import active_build
        try:
            build_directory=active_build(verify_sources=False)[0].parent
        except (OSError, ValueError):
            return variable_definitions()
    catalog=load_catalog(build_directory,required=False)
    return [*variable_definitions(),*(catalog.variables if catalog is not None else ())]
