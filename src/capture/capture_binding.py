"""匹配当前构建的只读录制准入；19池回放录制（含402诊断）与完整32项状态分别记录。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/capture_binding.py
import json
from pathlib import Path

from a2l_runtime import A2LRequest, read_result
from board_tools.replay_capture_core import ALL_CAPTURE_SPECS, parse_a2l_locations
from current_build import sha
from project_context import workspace, build_inputs


def validate_capture(a2l, dbc, repo=None, *, full=False):
    """核对生成报告、当前Debug产物、A2L地址/长度及已定义DBC字段，不连接设备。"""
    import cantools
    repo = workspace(repo)
    a2l, dbc = Path(a2l).resolve(strict=True), Path(dbc).resolve(strict=True)
    report = json.loads(a2l.with_suffix('.generation.json').read_text(encoding='utf-8'))
    inputs = report['inputs']
    request = A2LRequest(*(Path(inputs[name]['path']) for name in ('elf', 'map', 'hex', 'protocol')),
                         output=a2l, protected_repo=str(repo), pattern=report['symbol_pattern'],
                         current_capture=bool(report.get('capture_contract')))
    report = read_result(request)
    for name, path in build_inputs(repo).items():
        if inputs[name]['sha256'] != sha(path):
            raise ValueError('录制A2L与当前Debug构建不匹配：' + name)
    locations = parse_a2l_locations(a2l, ALL_CAPTURE_SPECS)
    declared = {row['name']: row for row in report['measurements']}
    database = cantools.database.load_file(str(dbc), strict=False)
    for location in locations:
        item = declared.get(location.symbol)
        if not item or item['address'] != location.address or item['length'] != location.matrix_dim:
            raise ValueError('采集地址/长度与已验证生成报告不一致：' + location.symbol)
        message = database.get_message_by_frame_id(location.spec.frame_id)
        if message.length != location.spec.payload_length:
            raise ValueError('录制DBC有效长度不匹配：' + location.symbol)
    from replay_v2 import default_dbc
    reference = default_dbc()
    if sha(dbc) != sha(reference):
        raise ValueError('录制需选择已核对的PUBLIC_TARGET字段布局；其他DBC须先核对协议，不能按同名默认兼容')
    if full:
        from current_capture import load_contract
        from full_capture import parse_raw_locations
        required, contract = load_contract(repo)
        if not report.get('capture_contract'):
            raise ValueError('当前A2L不是完整32项模式，请重新生成完整32项A2L')
        if report.get('capture_contract', {}).get('sha256') != contract['sha256']:
            raise ValueError('完整32项生成报告的契约已变化，请重新生成')
        parse_raw_locations(a2l, report, required)
    return {'full_raw_capture': bool(full), 'scope': ('完整32项原始字节及19池ASC；发布覆盖与原子性另验' if full else '19个已定义回放发送池（含402诊断），只读连接；不代表完整32项或当前设备已验收'),
            'measurement_count': 32 if full else len(locations),
            'report_sha256': sha(a2l.with_suffix('.generation.json')), 'a2l_sha256': sha(a2l), 'dbc_sha256': sha(dbc),
            'complete_32_accepted': False, 'hardware_accepted': False}
