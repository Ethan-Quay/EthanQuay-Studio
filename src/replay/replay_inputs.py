# -*- coding: utf-8 -*-
"""离线输入来源与诊断字段契约。作者：阙华庭（Ethan Quay）。
仅作用于外部宿主；6F3是记录的公共信号快照，不伪造真实301或CAN有效位。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: replay/replay_inputs.py
import math
from collections import Counter
CONTRACT_VERSION='vehicle-snapshot-aggregate-status-v1'
SNAPSHOT_FIELDS=['Car_Gear','Car_Spd','Car_Steering_Angle','Car_YawRate',
 'Car_RL_Wheel_Dir','Car_RR_Wheel_Dir','Car_RL_Wheel_Pulse','Car_RR_Wheel_Pulse',
 'Car_RL_Wheel_Spd','Car_RR_Wheel_Spd','Car_OutTemp']

def snapshot_values(decoded):
    """输入DBC解码6F3；输出11列公共输入，坐标另走mm接口。
    挡位0P/1R/2N/3D，未知归-1；轮向0停/1前/2后，未知归3。
    Car_Spd对应已录公共0.1km/h，轮速0.01km/h、转角deg、横摆deg/s。
    不重编码301，不补录CAN有效位；有限性和边界由DLL再次检查。
    """
    values=[decoded[key] for key in SNAPSHOT_FIELDS]
    if not all(isinstance(value,(int,float)) and math.isfinite(value) for value in values):
        raise ValueError('6F3车身字段非有限/缺失')
    values[0]=int(values[0]) if values[0] in (0,1,2,3) else -1
    for index in (4,5):values[index]=int(values[index]) if values[index] in (0,1,2) else 3
    return values

def source_policy(counts,profile):
    """输入全Log实际ID计数/模式；输出真实301优先的来源策略。
    strict缺有效位时拒绝6F3受控恢复；有301的Log整段不启用快照覆盖。
    """
    if counts.get(0x301,0):return 'recorded_301'
    if counts.get(0x6F3,0) and profile=='controlled':return 'recorded_6F3_controlled'
    return 'missing_301_strict' if counts.get(0x6F3,0) else 'missing_vehicle_input'

def raw_values(decoded,vehicle,sensor,profile):
    """输入原回波及同期6F3；返回42列RawSns和诊断冲突布尔。
    距离mm/幅度原值/错误原值均保留。聚合work0=正常、2=遮挡。
    error5是当前适配版本未确认占位：仅受控模式按已录聚合状态回灌；
    strict及其它细分错误保持故障。不存在快照时拒绝，不用未来帧补齐。
    """
    if vehicle is None:raise ValueError('回波缺同期6F3快照')
    names=['Master_Meas_Type','SnsWorkSts','UpdateFlg','Master_Rtm',
           'MasterEchoCnt','LeftEchoCnt','RightEchoCnt','Update_Cnt']
    values=[int(decoded[key]) for key in names]
    for prefix in ['Master_Distance','Master_EchoHigh','LeftListen_Distance',
                   'LeftListen_EchoHigh','RightListen_Distance','RightListen_EchoHigh']:
        values.extend(int(decoded[f'{prefix}_{i}']) for i in range(4))
    covered=bool(vehicle[f'{sensor}_Covered_Flag']);work=int(decoded['SnsWorkSts']);error=int(decoded['SnsErrorType'])
    conflict=work==0 and error==5
    status=2 if covered or work==2 else 1 if work!=0 or (error!=0 and not (conflict and profile=='controlled')) else 0
    values.extend([int(decoded['NFD1_Echo1']),0,0,int(decoded['NFD2_Result']),
                   int(decoded['NoiseSum']),int(decoded['RingFrequency']),error,
                   int(vehicle[f'{sensor}_NFD_Flag']),int(decoded['NFD_Cal_Dis']),status])
    return values,conflict
