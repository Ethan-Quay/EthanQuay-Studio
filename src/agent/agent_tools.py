"""EthanQuay/ETHANQUAY/PublicTarget Studio — Agent 工具集（感知类与执行类，纯 Python，零第三方依赖）。

做什么：定义 Agent 在工具调用循环中可以调用的所有工具函数，以及向模型暴露的工具
        schema（OpenAI function calling 格式）。工具分两类：
          感知类（只读，按数据分类隔离）：read_file / search_code / list_directory /
                              read_task_record / run_public_check / list_asc_files
          执行类（有副作用，经风险分级门禁）：write_file

为何：把工具实现和 Agent 循环解耦——工具集可以独立扩展，循环逻辑不用改。
在哪看效果：Agent 在对话区显示 "▶ 调用 read_file(...) ✓" 这样的工具调用记录。
想改什么：
  - 新增工具：在 TOOL_SCHEMAS 加 schema，在 TOOL_REGISTRY 注册函数
  - 修改门禁规则：改 _assess_write_risk()
  - 修改仓库根路径：改 _repo_root() 函数

风险分级（write_file）：
  低风险（直接执行）：改动行数 < 20，不涉及调度/车型/硬件路径关键词
  中风险（弹确认）  ：改动行数 >= 20，或路径包含 PDC/SDW/DECE/VEH/MCU 等关键词
  高风险（弹确认）  ：路径在 PUBLIC_TARGET/ 或 Asr/ 下，或跨多个文件
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/agent_tools.py
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

if __package__:
    from .file_access import public_children, public_path, public_search_files, search_globs
    from .write_scope import active_scope
    from .task_storage import read_task_record
else:
    from file_access import public_children, public_path, public_search_files, search_globs
    from write_scope import active_scope
    from task_storage import read_task_record

# ------------------------------------------------------------------ #
# 仓库根路径                                                          #
# ------------------------------------------------------------------ #

# 阙华庭（Quehuating）维护核对点，关联实现 _repo_root。
def _repo_root() -> Path:
    """返回Studio产品仓库根目录，供Public Studio任务和检查器使用。

    做什么：保留Public Studio自身规则、任务记录和检查器的固定来源。
    """
    from project_context import workspace
    return workspace()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _project_root。
def _project_root() -> Path:
    """返回Studio设置中当前选定的项目根目录，供工程文件工具使用。"""
    from project_context import current_project_root
    return current_project_root()


# 来源比对定位到 _publicrda_root，项目维护署名为阙华庭（Quehuating）。
def _publicrda_root() -> Path:
    """返回当前产品根目录，保留旧函数名供内部调用方兼容。"""
    return _repo_root()


# ------------------------------------------------------------------ #
# 风险评估                                                            #
# ------------------------------------------------------------------ #

# 高风险路径前缀（PUBLIC_TARGET 固件目录、算法库）
_HIGH_RISK_PREFIXES = ('PUBLIC_TARGET/', 'Asr/', 'PUBLIC_TARGET\\', 'Asr\\')

# 中风险关键词（路径中包含这些词时触发确认）
_MID_RISK_KEYWORDS = (
    'PDC', 'SDW', 'DECE', 'VEH', 'MCU', 'CAN', 'UDS',
    'startup', 'check_task', 'check_project', 'AGENTS',
)

# 低风险行数阈值（少于此行数且无关键词则自动放行）
_LOW_RISK_LINE_THRESHOLD = 20


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _assess_write_risk。
def _assess_write_risk(path: str, content: str) -> str:
    """评估 write_file 操作的风险等级。

    做什么：综合路径、改动行数、关键词判断风险，返回 'low'/'mid'/'high'。
    为何：不按路径一刀切，正常小改动自动执行，大改动或危险路径弹确认。
    在哪看效果：write_file 调用时决定是否弹工程师确认对话框。

    Returns:
        'low'   — 直接执行，不弹确认
        'mid'   — 建议确认，弹确认对话框
        'high'  — 必须确认，弹确认对话框（固件路径或大改动）
    """
    # 固件路径：高风险
    public_normalized = os.path.normpath(path).replace('\\', '/').removeprefix('./').casefold()
    for prefix in _HIGH_RISK_PREFIXES:
        if public_normalized.startswith(prefix.replace('\\', '/').casefold()):
            return 'high'

    # 路径包含风险关键词：中风险
    path_upper = path.upper()
    for kw in _MID_RISK_KEYWORDS:
        if kw.upper() in path_upper:
            return 'mid'

    # 改动行数：超过阈值为中风险
    public_line_count = content.count('\n')
    if public_line_count >= _LOW_RISK_LINE_THRESHOLD:
        return 'mid'

    return 'low'


# ------------------------------------------------------------------ #
# 工具实现                                                            #
# ------------------------------------------------------------------ #

# 来源比对定位到 tool_read_file，项目维护署名为阙华庭（Quehuating）。
def tool_read_file(path: str, start_line: int = 0, end_line: int = 0) -> dict:
    """读取仓库内文件内容。

    做什么：读取指定路径的文件，支持按行范围截取，返回文件内容字符串。
            路径必须在仓库根目录内且属于公开工程资料；本地状态、凭据和别名拒绝。
    为何：Agent 需要读源码、台账、配置来理解现状后再操作。
    在哪看效果：Agent 调用后工具结果区显示文件内容。
    想改：修改路径限制逻辑或添加文件大小限制。

    Args:
        path: 相对于仓库根的文件路径，如 'PUBLIC_TARGET/PDC/PDC_Algo.c'
        start_line: 起始行（0=全文）
        end_line: 结束行（0=到文件末尾）

    Returns:
        dict: {'success': bool, 'content': str, 'lines': int, 'path': str}
    """
    root = _project_root().resolve()
    try:
        target = public_path(root, path)
    except (OSError, ValueError) as exc:
        return {'success': False, 'error': str(exc), 'path': path}
    if not target.is_file():
        return {'success': False, 'error': f'文件不存在：{path}', 'path': path}

    try:
        # 文件大小限制（200KB，防止意外读入大二进制文件）
        if target.stat().st_size > 200 * 1024 and not (start_line > 0 and end_line >= start_line):
            return {'success': False, 'error': f'文件过大（>{200}KB），请用 start_line/end_line 分段读取：{path}', 'path': path}
        raw = target.read_bytes()
        try:
            text = raw.decode('utf-8-sig')
            writable_encoding = True
        except UnicodeDecodeError:
            text = raw.decode('utf-8', errors='replace')
            writable_encoding = False
    except Exception as e:
        return {'success': False, 'error': str(e), 'path': path}

    public_lines = text.splitlines()
    public_total = len(public_lines)

    s, e = 0, public_total
    if start_line > 0 or end_line > 0:
        s = min(public_total, max(0, start_line - 1))
        e = min(public_total, end_line) if end_line > 0 else public_total
        public_lines = public_lines[s:e]
        text = '\n'.join(public_lines)
    scope = active_scope()
    if scope is not None and writable_encoding:
        scope.observe(target, raw, s, e, public_total)

    return {
        'success': True,
        'path':    path,
        'content': text,
        'lines':   public_total,
        'shown':   len(public_lines),
    }


# 阙华庭（Quehuating）维护核对点，关联实现 tool_search_code。
def tool_search_code(pattern: str, path_glob: str = '**/*.c,**/*.h,**/*.py') -> dict:
    """在仓库内搜索代码，返回匹配行及上下文。

    做什么：在指定文件类型中搜索正则/字符串，返回文件名、行号、匹配行及前后各1行。
    为何：Agent 需要找函数定义、宏定义、调用点，不能靠猜路径。
    在哪看效果：Agent 调用后看到所有匹配位置，据此决定要读哪个文件。
    想改：修改 path_glob 添加更多文件类型；修改 max_results 限制返回数量。

    Args:
        pattern: 搜索模式（字符串或正则表达式）
        path_glob: 逗号分隔的 glob 模式，如 '**/*.c,**/*.h'

    Returns:
        dict: {'success': bool, 'matches': [{'file', 'line', 'text', 'context'}], 'total': int}
    """
    root = _project_root().resolve()
    max_results = 30
    matches = []

    try:
        regex = re.compile(pattern)
    except re.error:
        regex = re.compile(re.escape(pattern))

    try:
        globs = search_globs(path_glob)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}

    skipped = 0
    try:
        for filepath in public_search_files(root, globs):
            try:
                if not filepath.is_file():
                    continue
                if filepath.stat().st_size > 500 * 1024:
                    skipped += 1
                    continue
                file_lines = filepath.read_text(encoding='utf-8', errors='replace').splitlines()
            except OSError:
                skipped += 1
                continue

            for i, line in enumerate(file_lines):
                if regex.search(line):
                    ctx_start = max(0, i - 1)
                    ctx_end   = min(len(file_lines), i + 2)
                    matches.append({
                        'file':    str(filepath.relative_to(root)),
                        'line':    i + 1,
                        'text':    line.rstrip(),
                        'context': '\n'.join(file_lines[ctx_start:ctx_end]),
                    })
                    if len(matches) >= max_results:
                        return {
                            'success': True,
                            'matches': matches,
                            'total':   len(matches),
                            'incomplete': True,
                            'note':    f'已达最大返回数 {max_results}，建议缩小搜索范围',
                        }
    except (OSError, ValueError) as exc:
        return {'success': False, 'error': str(exc), 'matches': matches, 'total': len(matches), 'incomplete': True}

    return {'success': True, 'matches': matches, 'total': len(matches), 'incomplete': bool(skipped),
            'skipped_files': skipped, 'scope': '公开工程文件；不含本地私有数据、凭据和路径别名'}


# 来源比对定位到 tool_list_directory，项目维护署名为阙华庭（Quehuating）。
def tool_list_directory(path: str = '') -> dict:
    """列出目录结构（两层深度）。

    做什么：列出指定目录下的文件和子目录，返回结构树。
    为何：Agent 需要了解项目结构才能知道相关文件在哪。
    """
    root = _project_root().resolve()
    try:
        target = public_path(root, path)
    except (OSError, ValueError) as exc:
        return {'success': False, 'error': str(exc)}
    if not target.is_dir():
        return {'success': False, 'error': f'目录不存在：{path}'}

    items = []
    try:
        for item in public_children(root, target):
            entry = {
                'name': item.name,
                'type': 'dir' if item.is_dir() else 'file',
                'size': item.stat().st_size if item.is_file() else None,
            }
            if item.is_dir():
                entry['children'] = [
                    {'name': c.name, 'type': 'dir' if c.is_dir() else 'file'}
                    for c in list(public_children(root, item))[:20]   # 最多20个公开子项
                ]
            items.append(entry)
    except (OSError, ValueError) as exc:
        return {'success': False, 'error': str(exc)}

    return {'success': True, 'path': str(target.relative_to(root)), 'items': items}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 tool_read_task_record。
def tool_read_task_record(task_id: str = '') -> dict:
    """按任务编号读取正式或本机临时任务的关键约束，不返回任意本地路径。"""
    if not task_id:
        scope = active_scope()
        task_id = scope.task_id if scope else ''
        if not task_id:
            return {'success': False, 'error': '当前会话未关联任务，请显式选择任务；不按文件修改时间猜测'}
    try:
        _path, raw = read_task_record(_repo_root(), task_id)
        data = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(data, dict) or data.get('编号') != task_id or not isinstance(data.get('设计审核', {}), dict):
            raise ValueError('任务记录格式错误或编号不一致')
    except (OSError, UnicodeError, ValueError, TypeError, KeyError) as exc:
        return {'success': False, 'error': str(exc)}
    return {
        'success': True, 'task_id': data.get('编号', ''),
        'target': data.get('目标', ''), 'status': data.get('实施状态', ''),
        'critical': data.get('关键变更', False), 'code_access': data.get('正式代码接入', False),
        'allowed_modifications': data.get('允许修改', []), 'constraints': data.get('任务约束', []),
        'capability_gaps': data.get('能力缺口', []), 'validation_conditions': data.get('必要验证条件', []),
        'target_vehicles': data.get('目标车型', []), 'design_review': data.get('设计审核', {}),
        'design_review_status': data.get('设计审核', {}).get('状态', ''),
    }


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 tool_run_public_check。
def tool_run_public_check(check_type: str, files: list | None = None) -> dict:
    """运行 Public Studio 检查器，返回检查结果。

    做什么：调用 check_code/check_task/check_project 其中之一，返回通过/失败和错误列表。
    为何：Agent 改完代码后必须自己验证，不能靠工程师发现错误。
    在哪看效果：Agent 调用后看到检查结果，失败时会自我修正。
    想改：在 cli_map 添加新检查器。

    Args:
        check_type: 'check_code' / 'check_task' / 'check_project' / 'startup'
        files: check_code 时指定要检查的文件列表（相对路径）
    """
    root = _repo_root()
    cli_map = {
        'check_code':    root / 'tools' / 'cli' / 'check_code.py',
        'check_task':    root / 'tools' / 'cli' / 'check_task.py',
        'check_project': root / 'tools' / 'cli' / 'check_project.py',
        'startup':       root / 'tools' / 'cli' / 'startup.py',
    }

    if check_type not in cli_map:
        return {'success': False, 'error': f'未知检查类型：{check_type}，可选：{list(cli_map.keys())}'}

    cli = cli_map[check_type]
    try:
        cli = public_path(root, cli)
    except (OSError, ValueError) as exc:
        return {'success': False, 'error': str(exc)}
    if not cli.is_file():
        return {'success': False, 'error': f'检查器脚本不存在：{cli}'}

    python = sys.executable
    if getattr(sys, 'frozen', False):
        from sync_runtime import resolve_python
        from sim_runtime import home
        try:
            python, _ = resolve_python(home())
        except (OSError, ValueError, RuntimeError) as exc:
            return {'success': False, 'error': str(exc)}
    cmd = [str(python), '-X', 'utf8', '-B', str(cli)]
    if check_type == 'check_code':
        if not files:
            return {'success': False, 'error': 'check_code需要files指定本次修改文件'}
        try:
            targets = [public_path(root, item) for item in files]
        except (OSError, ValueError) as exc:
            return {'success': False, 'error': str(exc)}
        cmd.extend(['--files', *map(str, targets)])
    elif check_type == 'check_task':
        if not files or len(files) != 1:
            return {'success': False, 'error': 'check_task需要files指定一份任务JSON'}
        try:
            target = public_path(root, files[0])
        except (OSError, ValueError) as exc:
            return {'success': False, 'error': str(exc)}
        if not target.is_relative_to(root):
            return {'success': False, 'error': '任务记录必须位于Studio产品仓库内'}
        cmd.extend(['--record', target.relative_to(root).as_posix()])
    elif check_type == 'startup':
        return {'success': False, 'error': '启动检查需在独立入口明确任务、宿主和真实模型；不能从工具调用猜测身份'}

    try:
        result = subprocess.run(
            cmd, cwd=str(root), capture_output=True, timeout=60,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        stdout = result.stdout.decode('utf-8', errors='replace')
        stderr = result.stderr.decode('utf-8', errors='replace')
        passed = result.returncode == 0

        # 尝试解析 JSON 输出（check_task/startup 返回 JSON）
        output = stdout.strip()
        try:
            parsed = json.loads(output)
            return {'success': True, 'passed': passed, 'result': parsed, 'raw': output}
        except json.JSONDecodeError:
            return {'success': True, 'passed': passed, 'output': output, 'stderr': stderr}
    except subprocess.TimeoutExpired:
        return {'success': False, 'error': '检查器超时（>60s）'}
    except Exception as e:
        return {'success': False, 'error': str(e)}


# 阙华庭（Quehuating）维护核对点，关联实现 tool_write_file。
def tool_write_file(path: str, content: str, reason: str = '') -> dict:
    """写入文件（有副作用，经风险分级门禁）。

    做什么：写入文件内容，写前评估风险等级，低风险直接写，中/高风险返回需确认标志。
            调用方（ai_workspace_page）负责根据 risk_level 弹确认对话框。
    为何：不按路径一刀切，正常小改动不打断工作流，危险操作必须人工确认。
    在哪看效果：Agent 改代码时，小改动流式完成，大改动弹工程师确认。
    想改：修改 _assess_write_risk() 调整阈值；修改门禁路径清单。

    Args:
        path: 相对于仓库根的文件路径
        content: 完整文件内容（整文件替换）
        reason: Agent 说明为何要改这个文件（给工程师看）

    Returns:
        dict: {'success': bool, 'risk_level': 'low'/'mid'/'high',
               'needs_confirm': bool, 'path': str}
              当 needs_confirm=True 时，调用方应弹确认框再决定是否 _do_write_file()
    """
    scope = active_scope()
    if scope is None:
        return {'success': False, 'error': '未绑定宿主任务，当前仅允许只读调查', 'path': path}
    if _project_root().resolve() != getattr(scope, 'project_root', _repo_root().resolve()):
        return {'success': False, 'error': '当前导入项目尚未接入Studio实施授权与写入审计，文件未修改', 'path': path}
    try:
        result = scope.prepare(path, content, _assess_write_risk)
        return {**result, 'reason': reason, 'content_lines': len(content.splitlines())}
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return {'success': False, 'error': str(exc), 'path': path}


# 来源比对定位到 do_write_file，项目维护署名为阙华庭（Quehuating）。
def do_write_file(path: str, content: str, confirmed: bool = False) -> dict:
    """消费当前请求的写前许可；确认后仍须核对任务、范围与文件快照，失败保留原件。"""
    scope = active_scope()
    if scope is None:
        return {'success': False, 'error': '未绑定宿主任务，文件未写入', 'path': path}
    if _project_root().resolve() != getattr(scope, 'project_root', _repo_root().resolve()):
        return {'success': False, 'error': '当前导入项目尚未接入Studio实施授权与写入审计，文件未修改', 'path': path}
    try:
        return scope.commit(path, content, confirmed=confirmed)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return {'success': False, 'error': str(exc), 'path': path}


# 来源比对定位到 tool_list_asc_files，项目维护署名为阙华庭（Quehuating）。
def tool_list_asc_files() -> dict:
    """列出当前加载的 ASC 文件列表（读取 Studio 状态）。

    做什么：从 Studio 实例或 .public-studio 配置读取当前加载的 ASC 文件列表。
    为何：Agent 分析超声波雷达数据时需要知道当前加载了哪些 ASC 文件。
    """
    root     = _repo_root()
    settings = root / '.public-studio' / 'gui_settings.json'

    if settings.is_file():
        try:
            data = json.loads(settings.read_text(encoding='utf-8'))
            files = data.get('files', [])
            return {'success': True, 'asc_files': files, 'count': len(files)}
        except Exception:
            pass

    return {'success': True, 'asc_files': [], 'count': 0, 'note': '未读取到加载的 ASC 文件'}



# ------------------------------------------------------------------
# Studio 01-14 页面桥接工具
# ------------------------------------------------------------------

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 tool_studio_inspect。
def tool_studio_inspect(page='01', detail='summary', query='', offset=0, limit=100):
    """分页读取页面状态；具体工具在00页绑定实时窗口，独立调用也明确报告未绑定。"""
    from studio_bridge import _require
    try:
        return _require().call(lambda bridge: bridge._inspect(page, detail, query, offset, limit))
    except Exception as exc:
        return {'success': False, 'error': str(exc)}


# 来源比对定位到 tool_studio_operate，项目维护署名为阙华庭（Quehuating）。
def tool_studio_operate(page, operation, arguments=None):
    """调用受控动作；每个页面的参数契约先从studio_capabilities获取。"""
    from studio_bridge import operate_page
    return operate_page(page, operation, arguments)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 tool_studio_capabilities。
def tool_studio_capabilities(page=''):
    """读取按页动作和参数说明，不启动页面操作。"""
    from studio_contracts import capabilities
    return capabilities(page)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 tool_route_task_context。
def tool_route_task_context(task: str, task_id: str = '', previous_routes=(), *, include_content=True) -> dict:
    """返回与CLI一致的阅读来源及完整必需原文；只读路由不代替任务或工具授权。"""
    if __package__:
        from .context_router import route_context
    else:
        from context_router import route_context
    try:
        return {'success': True, **route_context(task, _publicrda_root(), task_id=task_id,
                                               include_content=include_content, previous_routes=previous_routes,
                                               task_root=_publicrda_root())}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return {'success': False, 'error': str(exc), 'execution_permission': False}


# ------------------------------------------------------------------ #
# OpenAI Function Calling 格式的工具 schema                          #
# ------------------------------------------------------------------ #

TOOL_SCHEMAS: list[dict] = [
    {
        'type': 'function',
        'function': {
            'name': 'read_file',
            'description': '读取仓库内文件内容。支持分段读取（start_line/end_line）。路径相对于仓库根目录。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'path':       {'type': 'string', 'description': '相对于仓库根的文件路径，如 PUBLIC_TARGET/PDC/PDC_Algo.c'},
                    'start_line': {'type': 'integer', 'description': '起始行号（1-based，0=从头）', 'default': 0},
                    'end_line':   {'type': 'integer', 'description': '结束行号（0=到文件末尾）', 'default': 0},
                },
                'required': ['path'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'search_code',
            'description': '在仓库内搜索代码片段，返回匹配位置和上下文。用于找函数定义、宏、调用点。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'pattern':   {'type': 'string', 'description': '搜索模式（字符串或正则表达式）'},
                    'path_glob': {'type': 'string', 'description': '文件类型过滤，如 **/*.c,**/*.h', 'default': '**/*.c,**/*.h'},
                },
                'required': ['pattern'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'list_directory',
            'description': '列出目录结构（两层深度）。用于了解项目结构。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'path': {'type': 'string', 'description': '相对于仓库根的目录路径，留空列根目录', 'default': ''},
                },
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'read_task_record',
            'description': '读取 Public Studio 任务记录，返回允许修改范围和任务约束。开始任何修改前必须先调用。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'task_id': {'type': 'string', 'description': '显式任务编号；留空读取会话已关联任务，不按修改时间猜测', 'default': ''},
                },
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'run_public_check',
            'description': '运行 Public Studio 检查器验证代码或项目结构。改完代码后必须调用 check_code 验证。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'check_type': {
                        'type': 'string',
                        'description': '检查类型',
                        'enum': ['check_code', 'check_task', 'check_project', 'startup'],
                    },
                    'files': {
                        'type': 'array',
                        'items': {'type': 'string'},
                        'description': 'check_code必须指定本次修改文件；check_task指定一份任务JSON（仓库相对路径）',
                    },
                },
                'required': ['check_type'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'write_file',
            'description': '按关联任务允许范围整文件替换；已有文件须在本轮完整读取，分段读取须覆盖全部行。文件变化后需重读。中高风险需确认，写前保留版本备份。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'path':    {'type': 'string', 'description': '相对于仓库根的文件路径'},
                    'content': {'type': 'string', 'description': '完整文件内容（整文件替换）'},
                    'reason':  {'type': 'string', 'description': '说明为何修改此文件（给工程师看）'},
                },
                'required': ['path', 'content'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'list_asc_files',
            'description': '列出当前 Studio 加载的 ASC 文件。超声波雷达数据分析前调用。',
            'parameters': {'type': 'object', 'properties': {}},
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'studio_inspect',
            'description': '读取Studio 01至14页面的实时状态、日志、变量、时间轴和结果。必须先读取页面状态再操作；不切换页面、不启动任务。',
            'parameters': {'type': 'object', 'properties': {
                'page': {'type': 'string', 'enum': [f'{i:02d}' for i in range(1, 15)], 'description': 'Studio页码01-14'},
                'detail': {'type': 'string', 'enum': ['summary', 'full'], 'default': 'summary'},
                'query': {'type': 'string', 'description': '变量目录搜索名称/key/来源'},
                'offset': {'type': 'integer', 'minimum': 0, 'description': '分页偏移，0起始'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500, 'description': '最多500项'},

            }, 'required': ['page']},
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'studio_operate',
            'description': '调用Studio 01-14页白名单功能。先studio_inspect确认状态；涉及回灌、写配置、生成A2L、计算、输出或硬件时，必须说明输入、风险和预期证据。',
            'parameters': {'type': 'object', 'properties': {
                'page': {'type': 'string', 'enum': [f'{i:02d}' for i in range(1, 15)]},
                'operation': {'type': 'string', 'description': '页面允许的动作，见studio_inspect返回的allowed_operations'},
                'arguments': {'type': 'object', 'description': '动作参数，例如paths、milliseconds、key、values、coordinates'},
            }, 'required': ['page', 'operation']},
        },
    },
]


# ------------------------------------------------------------------ #
# 工具注册表（函数名 → 执行函数）                                      #
# ------------------------------------------------------------------ #

TOOL_SCHEMAS.append({
    'type': 'function', 'function': {
        'name': 'studio_capabilities',
        'description': '先读取01-14工具目录；指定page获取动作参数、单位和副作用。再inspect状态再operate，最后inspect验证。',
        'parameters': {'type': 'object', 'properties': {'page': {'type': 'string', 'description': '01-14；空字符串返回总目录'}}}
    }
})

TOOL_SCHEMAS.append({
    'type': 'function', 'function': {
        'name': 'route_task_context',
        'description': '本地检索任务需要的Public Studio规则与资料，展开前置依赖，返回来源SHA、完整原文、缺口及已审核经验。路由不授予执行许可。',
        'parameters': {'type': 'object', 'properties': {
            'task': {'type': 'string', 'description': '当前目标、已有路线或待调查问题'},
            'task_id': {'type': 'string', 'description': '可选显式任务编号，不能猜测'},
            'previous_routes': {'type': 'array', 'items': {'type': 'string'},
                                'description': '可选，同任务上一轮返回的route_ids；仅接受固定入口编号'}},
            'required': ['task'], 'additionalProperties': False}
    }
})

# 阙华庭（Quehuating）维护核对点，关联实现 tool_studio_workflow。
def tool_studio_workflow(action: str, kind: str = '', run_id: str = '', pages=None,
                         skill_id: str = '', skill_inputs=None) -> dict:
    """未绑定会话时只读目录；执行/历史操作须由00页绑定真实项目上下文。"""
    if action == 'catalog':
        from workflow_runner import catalog
        return {'success': True, 'workflows': catalog(_publicrda_root())}
    return {'success': False, 'error': '流程执行与历史读取需由00页当前会话绑定项目上下文'}


TOOL_SCHEMAS.append({
    'type': 'function', 'function': {
        'name': 'studio_workflow',
        'description': '只读固定流程及已准入声明式Skill。用户明确提出新车型初始化/车型部署时可start new_vehicle_preflight：按关键词加载PUBLIC/Skill资料并检查项目门禁，然后status/report核验；该预检不写文件、不执行候选Skill。Skill stale/未准入或门禁失败必须停在阻塞结果。waiting_input需补资料；waiting_approval需人工准入；success仅代表受理，passed仅代表所列步骤通过，不代表车型/实车验收。resume须用户明确继续。',
        'parameters': {'type': 'object', 'properties': {
            'action': {'type': 'string', 'enum': ['catalog', 'list', 'start', 'status', 'report', 'cancel', 'resume']},
            'kind': {'type': 'string', 'enum': ['studio_inspection', 'project_check', 'new_vehicle_preflight', 'skill']},
            'run_id': {'type': 'string', 'description': '服务返回的流程编号；不可猜测'},
             'skill_id': {'type': 'string', 'description': 'catalog返回的Skill标识；kind=skill时必填'},
             'skill_inputs': {'type': 'object', 'description': '按catalog的input_schema提供有类型的值；已执行步骤后不可更改'},
            'pages': {'type': 'array', 'items': {'type': 'string', 'enum': [f'{i:02d}' for i in range(1, 15)]},
                      'description': '可选巡检页面；省略则01至14。项目检查不接受。'}},
            'required': ['action'], 'additionalProperties': False}
    }
})

# 阙华庭（Quehuating）维护核对点，关联实现 tool_studio_project。
def tool_studio_project(view: str = 'summary', offset: int = 0, limit: int = 50) -> dict:
    """未绑定会话时拒绝项目读取；实际读取由00页注入固定项目，不能指定其它项目。"""
    return {'success': False, 'error': '项目总览需由00页当前会话绑定项目上下文'}


TOOL_SCHEMAS.append({
    'type': 'function', 'function': {
        'name': 'studio_project',
        'description': '只读当前会话项目的已保存会话、任务审核、流程证据、图片附件和缺口。先summary，再按view分页。不能指定其它项目；不含会话正文、不授予执行权限、不代表业务验收。',
        'parameters': {'type': 'object', 'properties': {
            'view': {'type': 'string', 'enum': ['summary', 'sessions', 'tasks', 'workflows', 'assets', 'gaps']},
            'offset': {'type': 'integer', 'minimum': 0},
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50}},
            'additionalProperties': False}
    }
})


TOOL_REGISTRY: dict = {
    'read_file':       tool_read_file,
    'search_code':     tool_search_code,
    'list_directory':  tool_list_directory,
    'read_task_record': tool_read_task_record,
    'route_task_context': tool_route_task_context,
    'run_public_check':   tool_run_public_check,
    'write_file':      tool_write_file,
    'list_asc_files':  tool_list_asc_files,
    'studio_capabilities': tool_studio_capabilities,
    'studio_inspect':  tool_studio_inspect,
    'studio_operate':  tool_studio_operate,
    'studio_workflow': tool_studio_workflow,
    'studio_project':  tool_studio_project,
}
