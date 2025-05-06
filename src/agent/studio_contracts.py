"""Studio页面工具参数真源；AI协作草稿，责任工程师待确认。

界面、模型发现和执行前验证复用同一份白名单，不安装Schema运行库。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/studio_contracts.py
import math


# 来源比对定位到 field，项目维护署名为阙华庭（Quehuating）。
def field(kind, description, **kwargs):
    """构造带说明的JSON参数类型，供模型与执行检查共用。"""
    return {'type': kind, 'description': description, **kwargs}


TEXT = field('string', '文本或当前工具支持的绝对文件路径')
PATH = field('string', '已有输入文件绝对路径，不执行文件')
TIME = field('integer', '记录时间，单位ms，非负', minimum=0)
KEYS = field('array', '精确变量key，先查询变量目录', items=TEXT, minItems=1, maxItems=100)
PAGE_NAMES = ['回灌任务', '运行日志', '变量/时间轴', '功能覆盖与来源', '工具链与配置',
              '输出文件设置', '障碍物KPI', '结果浏览', '板载录制/回灌', 'Zone区域编辑',
              '探头距离提取', '生成A2L', 'SDW参数计算', 'printf输出']
ACTIONS = {}


# 阙华庭（Quehuating）维护核对点，关联实现 action。
def action(page, name, description, properties=None, required=(), effect='view'):
    """登记页面动作、参数和副作用；所有未列字段在执行前拒绝。"""
    ACTIONS.setdefault(page, {})[name] = {
        'description': description, 'effect': effect,
        'parameters': {'type': 'object', 'properties': properties or {},
                       'required': list(required), 'additionalProperties': False}}


for index in range(1, 15):
    action(f'{index:02d}', 'inspect', '读取实时状态，使用studio_inspect可分页查询',
           {'detail': field('string', '读取范围', enum=['summary', 'full'])}, effect='read')
action('01', 'add_files', '将已有ASC加入队列，不修改原件', {'paths': field('array', 'ASC绝对路径数组', items=PATH, minItems=1, maxItems=500)}, ['paths'])
action('01', 'remove_files', '按inspect返回的0起始索引移除队列项', {'indexes': field('array', '0起始索引', items=TIME, minItems=1)}, ['indexes'])
action('01', 'clear_files', '清空内存队列，原日志保留')
action('01', 'start', '按当前页面配置启动后台作业，返回accepted，随后读取02页确认终态', effect='job_confirm')
action('01', 'stop', '停止当前离线回灌；部分产物不当成功', effect='control')
action('02', 'tail', '分页读取worker.log尾部', {'lines': field('integer', '1-300行', minimum=1, maximum=300)}, effect='read')
action('03', 'load_trace', '空闲时加载只读sqlite3记录，不执行算法', {'path': PATH}, ['path'])
action('03', 'variables', '搜索/分页查询记录及源码变量目录', {'query': TEXT, 'offset': TIME, 'limit': field('integer', '1-500', minimum=1, maximum=500)}, effect='read')
action('03', 'sample', '读取游标之前最近的真实样本，保留missing/null和实际样本时间', {'keys': KEYS, 'milliseconds': TIME}, ['keys'], 'read')
action('03', 'curve', '查询有界曲线；抽样结果不可当全量极值证明', {'keys': KEYS, 'first_ms': TIME, 'last_ms': TIME, 'max_points': field('integer', '2-2000点', minimum=2, maximum=2000)}, ['keys', 'first_ms', 'last_ms'], 'read')
action('03', 'events', '读取有界事件和观测/启发式证据类型', {'first_ms': TIME, 'last_ms': TIME, 'limit': field('integer', '1-500', minimum=1, maximum=500)}, effect='read')
action('03', 'seek', '定位游标（毫秒），输出含实际取样时间', {'milliseconds': TIME}, ['milliseconds'])
for name in ['latest', 'continue', 'pause', 'step', 'run_all', 'clear_condition', 'clear_variables', 'next_event']:
    action('03', name, '读取历史或控制当前离线引擎；不重新读取当前DLL冒充历史', effect='control')
action('03', 'set_speed', '设置回放倍率，0=极速', {'speed': field('number', '倍率', minimum=0, maximum=100)}, ['speed'])
action('03', 'set_condition', '设置数值/标志断点，不给容器设数值条件', {'key': TEXT, 'operator': field('string', '比较符', enum=['>', '>=', '<', '<=', '==', '!=']), 'value': field(['number', 'boolean'], '有限数值/布尔')}, ['key', 'operator', 'value'])
for name in ['add_variable', 'remove_variable']:
    action('03', name, '修改监视列表，不修改记录和算法值', {'key': TEXT}, ['key'])
action('03', 'set_curves', '设置1-4个数值曲线key', {'keys': field('array', '数值变量', items=TEXT, minItems=1, maxItems=4)}, ['keys'])
action('03', 'measure', '设置A/B测量游标并读取真实样本差值，不推进播放', {'a_ms':TIME,'b_ms':TIME}, ['a_ms','b_ms'])
action('03', 'clear_measure', '清空A/B测量，不删除数据')
action('03', 'set_view', '设置曲线时间视窗，限定在记录范围内', {'first_ms':TIME,'last_ms':TIME}, ['first_ms','last_ms'])
action('03', 'reset_view', '恢复完整时间视窗')
action('03', 'set_follow', '设置是否跟随最新帧', {'enabled':field('boolean','跟随最新')}, ['enabled'])
action('03', 'compare', '后台比较两份只读诊断记录，生成新差分目录；不是性能验收', {'baseline':PATH,'candidate':PATH,'output':TEXT,'tolerance':field('number','数值绝对容差，默认0',minimum=0),'max_rows':field('integer','差异明细输出行上限，非计算耗时上限',minimum=1,maximum=100000)}, ['baseline','candidate','output'], 'job_confirm')
action('03', 'compare_result', '轮询差分终态，分页读取变量差异', {'offset':TIME,'limit':field('integer','1-500',minimum=1,maximum=500)}, effect='read')
action('04', 'refresh', '重新读取实际覆盖页文字（S1声明，非运行覆盖）', effect='read')
CONFIG_FIELDS = {'dbc': TEXT, 'output': TEXT, 'log_root': TEXT, 'kpi_config': TEXT,
                 'timeout': field('integer', '作业超时秒', minimum=1, maximum=86400),
                 'run_mode': field('string', '运行模式', enum=['debug', 'newlog', 'kpi_direct']),
                 'profile': field('string', '严格真实输入', enum=['strict']),
                 'verification': field('string', '当前源码核验', enum=['live']),
                 'require_wave_mode': field('boolean', '是否要求完整发波模式')}
action('05', 'set', '仅修改本机任务字段，不允许AI更换工程/编译器/Python可执行路径', {'values': field('object', '字段全部验证后更新', properties=CONFIG_FIELDS, additionalProperties=False)}, ['values'])
action('05', 'save', '持久化当前本机设置', effect='write_confirm')
action('05', 'refresh_health', '异步重检环境、当前宿主和配置，随后inspect 05读取health终态', effect='read')
for name in ['check', 'test', 'sync', 'diagnose']:
    action('05', name, '使用已配置且由工程师确认的工具链启动限定宿主作业；不烧录', effect='job_confirm')
action('06', 'set', '设置输出选项；未知key拒绝，空数组只保留摘要', {'outputs': field('array', '可用key见inspect', items=TEXT), 'preset': TEXT}, ['outputs'])
KPI_FIELDS = {'config': PATH, 'system': TEXT, 'road': TEXT, 'obstacle': TEXT, 'source': TEXT,
              'mode': field('string', '直接统计或先仿真', enum=['direct', 'simulation'])}
action('07', 'configure', '更新KPI运行配置；覆盖完整性不得由模型自行声明', {'values': field('object', 'KPI配置', properties=KPI_FIELDS, additionalProperties=False)}, ['values'])
action('07', 'load_results', '加载已有批次KPI摘要', {'path': PATH}, ['path'])
action('07', 'start', '尊重页面direct/simulation模式启动KPI作业', effect='job_confirm')
action('08', 'refresh', '刷新当前结果列表', effect='read')
action('08', 'read_result', '读取当前结果目录内JSON/文本产物，受类型/大小限制', {'path': PATH}, ['path'], 'read')
action('08', 'load_trace', '把已有sqlite3结果加载到03页', {'path': PATH}, ['path'])
action('09', 'import_files', '将现有ASC导入01队列', ACTIONS['01']['add_files']['parameters']['properties'], ['paths'])
action('09', 'load_recording', '只读离线ASC，不建立硬件连接', {'path': PATH}, ['path'])
action('09', 'seek', '定位离线板载记录（秒，与03页毫秒不同）', {'seconds': field('number', 'ASC时间，s', minimum=0)}, ['seconds'])
for name in ['play', 'pause', 'step']:
    action('09', name, '控制已加载离线ASC，非实车硬件控制')
action('09', 'capture_preflight', '读取采集前置条件和硬件未验范围；不连接、不启动录制', effect='read')
action('10', 'set_vehicle', '更新内存车辆几何并重建预览，毫米；不是新车型固件准入', {'values': field('object', '几何字段', additionalProperties=False, properties={key:field('number', '毫米，有限正值', minimum=0) for key in ['vehicle_length','vehicle_width','wheelbase','front_overhang','rear_overhang']})}, ['values'])
PROBE_FIELDS = {k: field('number', '坐标/高度mm；yaw弧度') for k in
                ['x','y','yaw','height_std','height_low','height_high']}
for key in ('height_std', 'height_low', 'height_high'):
    PROBE_FIELDS[key] = field(['number', 'null'], '安装高度mm；省略保留原值，null表示未提供')
PROBE_FIELDS['name'] = field('string', '使用页面规范名称', enum=['FLS','FL','FML','FMR','FR','FRS','RLS','RL','RML','RMR','RR','RRS'])
PROBE_FIELDS['yaw_deg'] = field(['number', 'null'], '显示角度；null时由yaw弧度计算')
action('10', 'set_probes', '替换12探头坐标草稿；省略高度保留同名探头原值，null清空高度', {'probes': field('array', '安装项', items=field('object', 'ProbeSpec', properties=PROBE_FIELDS, required=['name','x','y','yaw'], additionalProperties=False), minItems=12, maxItems=12)}, ['probes'])
LINE = field('array', '线段x1,y1,x2,y2，mm', items=field('number','有限坐标mm'), minItems=4, maxItems=4)
action('10', 'set_groups', '替换已校验FRONT/REAR线段，mm', {'groups': field('object', '区域', properties={k:field('array','线段数组',items=LINE,minItems=1,maxItems=1000) for k in ['FRONT','REAR']}, required=['FRONT','REAR'],additionalProperties=False)}, ['groups'])
action('10', 'load_project', '加载安装项目JSON或Excel作为内存草稿', {'path': PATH}, ['path'])
for name in ['generate_preview', 'auto_generate', 'undo']:
    action('10', name, '内存预览/区域生成/撤销，不写正式源码')
action('10', 'export', '写新草稿文件，禁止覆盖或写源码目录', {'path': TEXT, 'format': field('string', '输出格式', enum=['json', 'c', 'svg', 'xlsx'])}, ['path','format'], 'write_confirm')
action('11', 'set_input', '更新距离解析输入，source使用inspect的距离源ID', {'dbc_var': TEXT, 'input_var': TEXT, 'output_var': TEXT, 'distance_source_var': TEXT})
action('11', 'run', '启动后台距离解析，需读取status/results确认终态', effect='job_confirm')
action('11', 'cancel', '????????????????????????')
action('11', 'rows', '分页读取解析后的真实数值，保留无效值', {'index': TIME, 'offset': TIME, 'limit': field('integer', '1-500行', minimum=1, maximum=500)}, effect='read')
action('12', 'autofill', '按当前工程填入输入，不运行生成')
action('12', 'set', '输入同次构建的ELF/MAP/HEX及协议和新输出路径', {'values': field('object', 'A2L字段', properties={k:TEXT for k in ['elf','map','hex','protocol','output']}, additionalProperties=False), 'pattern': TEXT, 'full_capture': field('boolean', '完整32项离线模式')}, ['values'])
action('12', 'start', '启动A2L后台生成；生成不等于32项硬件准入', effect='job_confirm')
action('12', 'cancel', '取消当前A2L作业并保留失败/取消语义')
action('13', 'calculate', 'SDW绝对差计算；单位选择不自动换算输入', {'coordinates':field('object','四个坐标',properties={k:field('number','有限坐标值') for k in ['ax','ay','bx','by']},required=['ax','ay','bx','by'],additionalProperties=False), 'unit':field('string','长度单位',enum=['mm','cm','m'])}, ['coordinates'])
action('13', 'reset', '清空当前计算草稿')
action('13', 'export', '保存新JSON/TXT结果，不覆盖源文件', {'path':TEXT, 'format':field('string','格式',enum=['json','txt'])}, ['path','format'], 'write_confirm')
action('14', 'attach', '关联已有trace的同目录printf.log，不执行C代码', {'trace_path':PATH}, ['trace_path'])
action('14', 'open_log', '读取已有log/txt，保留编码选择', {'path':PATH}, ['path'])
action('14', 'clear', '清空显示，保留磁盘原件')


# 阙华庭（Quehuating）维护核对点，关联实现 validate。
def validate(value, schema, location='arguments'):
    """拒绝未知字段、错误类型、非有限数值及越界数组，检查后才修改页面。"""
    kinds = schema.get('type', [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    types = {'string': isinstance(value, str), 'object': isinstance(value, dict),
             'array': isinstance(value, list), 'integer': type(value) is int, 'null': value is None,
             'number': type(value) in (int, float), 'boolean': type(value) is bool}
    if kinds and not any(types[k] for k in kinds):
        raise ValueError(location + '类型不正确：' + str(kinds))
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError(location + '必须选择：' + str(schema['enum']))
    if type(value) in (int, float):
        if not math.isfinite(value) or value < schema.get('minimum', -math.inf) or value > schema.get('maximum', math.inf):
            raise ValueError(location + '必须是范围内的有限数值')
    if isinstance(value, list):
        if not schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 10000):
            raise ValueError(location + '数组长度越界')
        for item in value:
            validate(item, schema.get('items', {}), location+'[]')
    if isinstance(value, dict):
        missing = set(schema.get('required', [])) - set(value)
        fields = schema.get('properties', {})
        if missing or (schema.get('additionalProperties') is False and set(value)-set(fields)):
            raise ValueError(location + '缺少必填字段或包含未知字段：' + str(sorted(missing | (set(value)-set(fields)))))
        for key, item in value.items():
            if key in fields:
                validate(item, fields[key], location+'.'+key)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 validate_arguments。
def validate_arguments(page, operation, arguments):
    """检查白名单动作参数，不按模型自报授权开放新动作。"""
    validate(arguments, ACTIONS[page][operation]['parameters'])


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 capabilities。
def capabilities(page=''):
    """按页返回完整参数契约、风险和不开放能力，供模型按需加载。"""
    if page and page not in ACTIONS:
        return {'success': False, 'error': '页码必须是01-14'}
    return {'success': True, 'contract_version': 1,
            'pages': {p: {'name': PAGE_NAMES[int(p)-1],
                         'operations': ops if page else list(ops)}
                      for p, ops in ACTIONS.items() if not page or page == p},
            'restricted': '硬件连接/录制/烧录/发布需单独人工与硬件准入；当前仅提供preflight，调用未登记动作返回失败'}
