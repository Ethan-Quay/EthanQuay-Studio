"""EXAMPLE_MODEL资料核对与供体高度比较；AI协作草稿，责任工程师待确认。

仅处理已核对的螺簧资料快照和当前公共参数，不解析新PDF、不执行候选Skill、
不做阈值借用或生成代码。输入和供体来源变更时停止，避免复用旧结论。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/vehicle_intake.py
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import stat


_EVIDENCE = 'metadata/03_质量与测试/证据/'
_INPUT = _EVIDENCE + '20261117_EXAMPLE_MODEL输入与供体比较/input-confirmation.json'
_MASTER = _EVIDENCE + '20261112_参数主记录与EXAMPLE_MODEL/public-para-master.json'
_FIRMWARE = 'PUBLIC_TARGET/USS_BASE/ASWC/System_Config/PublicPara_Config/PublicPara_Config.c'
_SOURCES = (
    ('input', _INPUT, 'EXAMPLE_MODEL资料提取记录', '080e65029410b81819f4ce20be0d9caa2b71e1abda3ef1a193e6a6bff8a8d762'),
    ('master', _MASTER, '公共参数主记录', 'd7b82c59cf7b71e7d5747595e3ef2f37715c406dc4b570dddd331431e6a8185c'),
    ('firmware', _FIRMWARE, 'PublicPara_Config.c', '89a82b6446f4ea78f6f7e362f527e0a264064ac064cf96e271bab59e98a5f6cc'),
)
_MAX_BYTES = 1_000_000
_PAIRS = (
    ('FRONT', ('F1', 'F6'), ('FLS', 'FRS')),
    ('FRONT', ('F2', 'F5'), ('FL', 'FR')),
    ('FRONT', ('F3', 'F4'), ('FML', 'FMR')),
    ('REAR', ('R1', 'R6'), ('RLS', 'RRS')),
    ('REAR', ('R2', 'R5'), ('RL', 'RR')),
    ('REAR', ('R3', 'R4'), ('RML', 'RMR')),
)
_MIDDLE = {'front': ('FML', 'FMR'), 'rear': ('RML', 'RMR')}
_NAMES = dict(zip(('FML', 'FMR', 'RML', 'RMR'), ('FLM', 'FRM', 'RLM', 'RRM')))
_DIMENSIONS = {'length_mm': '车长', 'width_mm': '车宽', 'wheelbase_mm': '轴距',
               'front_overhang_mm': '前悬', 'rear_overhang_mm': '后悬'}
_FIELDS = {('sns_height', 'u16SnsStdHeight'): ('height_mm', 'mm'),
           ('sns_coor', 'f32Sns_X'): ('x_mm', 'mm'), ('sns_coor', 'f32Sns_Y'): ('y_mm', 'mm'),
           ('sns_coor', 'f32Sns_Angle'): ('yaw_rad', 'rad')}


# 来源比对定位到 _source，项目维护署名为阙华庭（Quehuating）。
def _source(root, relative, label, expected):
    """就地限量读取固定文件；拒绝链接、缺失和超出已复核版本的内容。"""
    path = root
    parts = Path(relative).parts
    try:
        for part in parts:
            path /= part
            entry = path.lstat()
            if stat.S_ISLNK(entry.st_mode) or getattr(entry, 'st_file_attributes', 0) & 0x400:
                raise ValueError(f'{label}使用了链接或重定向，不能核对')
        if not stat.S_ISREG(entry.st_mode) or not path.resolve().is_relative_to(root):
            raise ValueError(f'{label}不是仓库内的普通文件')
        with path.open('rb') as stream:
            raw = stream.read(_MAX_BYTES + 1)
    except OSError:
        raise ValueError(f'{label}不存在或不可读，请恢复对应资料') from None
    if len(raw) > _MAX_BYTES:
        raise ValueError(f'{label}超过资料大小限制')
    digest = hashlib.sha256(raw.replace(b'\r\n', b'\n')).hexdigest()
    if digest != expected:
        raise ValueError(f'{label}与已核对的版本不一致，请更新对照资料后再比较')
    return raw, {'path': relative, 'sha256': hashlib.sha256(raw).hexdigest(), 'lf_sha256': digest}


# 来源比对定位到 _probes，项目维护署名为阙华庭（Quehuating）。
def _probes(confirmed):
    """按已确认编号和镜像展开 12 个探头，满载缺值保留为空。"""
    pairs = {(row['group'], tuple(row['pdf_ids']), tuple(row['channels'])): row
             for row in confirmed['raw_sensor_pairs']}
    if len(confirmed['raw_sensor_pairs']) != len(_PAIRS) or set(pairs) != set(_PAIRS):
        raise ValueError('EXAMPLE_MODEL探头编号不符合已确认的12路映射')
    probes = {}
    for key in _PAIRS:
        group, names, channels = key
        row = pairs[key]
        for sign, name, channel in zip((1, -1), names, channels):
            height = row['full_height_mm']
            if height is not None and (type(height) is not int or height <= 0):
                raise ValueError('满载高度无效：' + name)
            probes[channel] = {'pdf_id': name, 'name': _NAMES.get(channel, channel), 'group': group,
                               'x_mm': row['x_mm'], 'y_mm': sign * row['abs_y_mm'], 'height_full_mm': height,
                               'yaw_deg': sign * (1 if group == 'FRONT' else -1) * row['abs_yaw_deg'],
                               'pitch_full_deg': row['pitch_full_deg'], 'source_page': row['source_page']}
    return probes


# 来源比对定位到 _donors，项目维护署名为阙华庭（Quehuating）。
def _donors(master):
    """从已绑定源码的主记录提取标准高度与辅助坐标，不把标准高度当供体实测值。"""
    channels = {channel for pair in _MIDDLE.values() for channel in pair}
    vehicles = {name: {channel: {} for channel in channels} for name in master['vehicles']}
    for row in master['records']:
        channel = row['channel']
        column = _FIELDS.get((row['table'], row['field']))
        if channel not in channels or column is None:
            continue
        field, unit = column
        values = vehicles[row['vehicle']][channel]
        if field in values or row['unit'] != unit or type(row['value']) not in (int, float):
            raise ValueError('公共参数主记录存在单位、值或重复字段问题')
        if not math.isfinite(row['value']) or (field == 'height_mm' and row['value'] <= 0):
            raise ValueError('公共参数主记录有无效高度或坐标')
        values[field] = row['value']
    if not vehicles or any(len(values) != len(_FIELDS) for vehicle in vehicles.values() for values in vehicle.values()):
        raise ValueError('公共参数主记录缺少中间探头字段')
    return vehicles


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _compare_group。
def _compare_group(probes, donors, channels):
    """按成对绝对高度差均值、最大值排序；两者相同保留并列，不按坐标替人选择。"""
    candidates = []
    missing = [probes[c]['pdf_id'] for c in channels if probes[c]['height_full_mm'] is None]
    for vehicle, reference in sorted(donors.items()):
        details = []
        for channel in channels:
            target, donor = probes[channel], reference[channel]
            alt_yaw = math.degrees(donor['yaw_rad'])
            dz = None if target['height_full_mm'] is None else donor['height_mm'] - target['height_full_mm']
            details.append({'channel': channel, 'name': target['name'], 'pdf_id': target['pdf_id'],
                            'target_height_mm': target['height_full_mm'], 'reference_standard_height_mm': donor['height_mm'],
                            'delta_height_mm': dz, 'delta_x_mm': donor['x_mm'] - target['x_mm'],
                            'delta_y_mm': donor['y_mm'] - target['y_mm'],
                            'delta_yaw_deg': round((alt_yaw - target['yaw_deg'] + 180) % 360 - 180, 3)})
        distances = [abs(item['delta_height_mm']) for item in details] if not missing else []
        candidates.append({'vehicle': vehicle, 'historical': vehicle == 'EXAMPLE_MODEL_C', 'channels': details,
                           'mean_abs_height_delta_mm': sum(distances) / len(distances) if distances else None,
                           'max_abs_height_delta_mm': max(distances) if distances else None})
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 sort_key。
    def sort_key(row):
        """选择先比较高度的确定性显示顺序，不用车型名打破推荐并列。"""
        return row['historical'], row['mean_abs_height_delta_mm'], row['max_abs_height_delta_mm']
    recommendations = []
    if not missing:
        candidates.sort(key=sort_key)
        if candidates and not candidates[0]['historical']:
            recommendations = [row['vehicle'] for row in candidates if sort_key(row) == sort_key(candidates[0])]
    else:
        candidates.sort(key=lambda row: row['historical'])
    return {'recommended': recommendations, 'missing_full_height': missing, 'candidates': candidates}


# 来源比对定位到 inspect_vehicle_intake，项目维护署名为阙华庭（Quehuating）。
def inspect_vehicle_intake(repo_root, *, public_root=None):
    """从Public Studio资料根和当前固件根各自读取一次核对快照。"""
    firmware_root = Path(repo_root).resolve(strict=True)
    evidence_root = Path(public_root).resolve(strict=True) if public_root is not None else firmware_root
    data, sources = {}, {}
    for key, relative, label, expected in _SOURCES:
        root = firmware_root if key == 'firmware' else evidence_root
        data[key], sources[key] = _source(root, relative, label, expected)
        sources[key]['root'] = 'firmware' if key == 'firmware' else 'project-protocol'
    confirmed, master = json.loads(data['input']), json.loads(data['master'])
    if (confirmed.get('vehicle') != 'EXAMPLE_MODEL' or confirmed.get('schema') != 'public-example_model-input/0.1-investigation'
            or master.get('source') != _FIRMWARE or master.get('source_sha256')
            != 'f8447264897929bfb3ed4935d633d62bb81af1f036e942d5a1b50eac435a9b88'):
        raise ValueError('EXAMPLE_MODEL资料或公共参数主记录的来源不匹配')
    probes, donors = _probes(confirmed), _donors(master)
    groups = {group: _compare_group(probes, donors, channels) for group, channels in _MIDDLE.items()}
    return {'success': True, 'schema': 'public-vehicle-intake/1', 'vehicle': 'EXAMPLE_MODEL', 'case_status': 'needs_input',
            'sources': sources, 'pdf_reference': confirmed['source'], 'probes': probes, 'groups': groups,
            'missing_dimensions': [key for key in _DIMENSIONS if confirmed['missing_vehicle_dimensions'].get(key) is None],
            'height_basis': '固定螺簧满载；半载和其他悬架档位不代填', 'donor_basis': 'u16SnsStdHeight（源码标准档）',
            'bumper_compensation': 'deferred', 'threshold_donor_selected': False, 'firmware_generated': False}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 intake_markdown。
def intake_markdown(result):
    """渲染快照、候选差值和缺项；不把资料核对完成标为车型可用。"""
    pdf = result['pdf_reference']
    lines = ['### EXAMPLE_MODEL 螺簧满载 · 初始化资料待补齐',
             f"来源：{pdf['filename']} 第 {pdf['parameter_page']} 页。{pdf['version_note']}",
             '后轴中心地面投影为原点，X 向前、Y 向左。长度单位：mm。',
             '供体用源码标准档高度作对照；两侧绝对高度差先看均值、再看最大值。同差保留并列。',
             '带符号的 Δ 表示供体减 EXAMPLE_MODEL；横纵坐标和角度只作辅助。EXAMPLE_MODEL_C 仅作历史对照。']
    for group, label in (('front', '前组'), ('rear', '后组')):
        comparison = result['groups'][group]
        first = '、'.join(comparison['recommended']) or '无可推荐项'
        probes = [result['probes'][c] for c in _MIDDLE[group]]
        probe_text = '、'.join(f"{p['pdf_id']}/{p['name']}：{_display(p['height_full_mm'])} mm" for p in probes)
        lines += ['', f'#### {label} {probe_text}', f'高度最接近：{first}。']
        if comparison['missing_full_height']:
            lines.append('缺满载高度：' + '、'.join(comparison['missing_full_height']))
        lines += ['', '| 车型 | 标准高度（左/右） | Δ高度（左/右） | ΔX、ΔY（左｜右） | Δyaw °（左/右） |',
                  '| --- | --- | --- | --- | --- |']
        for candidate in comparison['candidates']:
            left, right = candidate['channels']
            name = candidate['vehicle'] + ('（历史）' if candidate['historical'] else '')
            lines.append(f"| {name} | {_display(left['reference_standard_height_mm'])}/{_display(right['reference_standard_height_mm'])} | "
                         f"{_display(left['delta_height_mm'], signed=True)}/{_display(right['delta_height_mm'], signed=True)} | "
                         f"{left['delta_x_mm']:+g}、{left['delta_y_mm']:+g}｜{right['delta_x_mm']:+g}、{right['delta_y_mm']:+g} | "
                         f"{left['delta_yaw_deg']:+g}/{right['delta_yaw_deg']:+g} |")
    dims = '、'.join(_DIMENSIONS[key] for key in result['missing_dimensions'])
    lines += ['', f'待提供：{dims or "无缺失车身尺寸"}。半载及其他悬架档位留空。',
              '保险杠补偿暂缓。借用阈值前需核对探头型号、频率、数量并由工程师确认供体。',
              '该记录是本次输入快照。重新启动 EXAMPLE_MODEL 流程可核对当前来源。',
              f"原始 PDF SHA-256（此前核对）：`{pdf['sha256']}`"]
    for source in result['sources'].values():
        lines.append(f"- `{source['path']}` · SHA-256 `{source['sha256']}`")
    return '\n'.join(lines)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _display。
def _display(number, *, signed=False):
    """区分真实零、带符号差值与缺值，避免显示缺值为零。"""
    if number is None:
        return '缺失'
    return format(number, '+g' if signed else 'g')
