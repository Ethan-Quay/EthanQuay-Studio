"""当前工程32项离线清单；复用唯一契约草案，不授权硬件采集。

AI协作草稿，责任工程师待确认。只读取符号、类型与候选长度；生产者、
跨核快照和实车有效性须另验，不能将离线生成当作在线采集批准。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/current_capture.py
import hashlib
import json
from pathlib import Path


CONTRACT_RELATIVE = ('metadata/06_任务与交付/证据/'
                     '20261105_A2L就绪/采集契约草案.json')


def load_contract(repo=None):
    """读取完整32项草案，返回生成规格及来源指纹；不复制地址或豁免缺项。"""
    from project_context import workspace
    path = workspace(repo) / CONTRACT_RELATIVE
    raw = path.read_bytes()
    contract = json.loads(raw.decode('utf-8'))
    entries = contract['条目']
    if len(entries) != 32:
        raise ValueError('当前工程清单必须包含完整32项')
    required = {}
    for entry in entries:
        name, size = entry['符号'], entry['采集字节候选']
        if not isinstance(name, str) or not name.isidentifier() or name in required:
            raise ValueError('采集清单符号非法或重复：' + str(name))
        if type(size) is not int or size <= 0:
            raise ValueError('采集清单长度非法：' + name)
        kind = 'enum' if name == 'GenuApaWorkSta' else 'pool'
        if kind == 'pool' and not name.endswith('_pool'):
            raise ValueError('未知采集类型：' + name)
        required[name] = {'kind': kind, 'length': size, 'type': entry['类型']}
    if ('GenuApaWorkSta' not in required
            or 'UDS_DiagResp_6E8_6E8_ecu0_0_pool' not in required):
        raise ValueError('不得省略APA标量或UDS必需项')
    source = {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(),
              'id': contract['编号'], 'status': contract['状态'],
              'hardware_accepted': False}
    return required, source


def compiled_length(variable, specification):
    """按DWARF核对池/枚举类型和有效字节；宽度变化、错误类型均失败。"""
    from a2l_generator import GenerationError, pool_length, unqualified
    # TASKING会省略匿名union/enum的typedef名；以编译结构及字节宽度核对，
    # 契约中的C类型名只用于来源说明，不能把调试信息缺名误判为类型错误。
    die = unqualified(variable.get_DIE_from_attribute('DW_AT_type'))
    if specification['kind'] == 'pool':
        length, storage = pool_length(variable)
    elif specification['kind'] == 'enum':
        if die.tag != 'DW_TAG_enumeration_type':
            raise GenerationError('标量必须为DWARF枚举类型')
        storage = die.attributes['DW_AT_byte_size'].value
        values = [c.attributes['DW_AT_const_value'].value for c in die.iter_children()
                  if c.tag == 'DW_TAG_enumerator']
        if storage != 1 or not values or any(not 0 <= value <= 255 for value in values):
            raise GenerationError('APA枚举必须为1字节且枚举值位于0..255')
        length = storage
    else:
        raise GenerationError('不支持的采集类型')
    if length != specification['length']:
        raise GenerationError(f'有效字节不符合清单：期望{specification["length"]}，实际{length}')
    return length, storage
