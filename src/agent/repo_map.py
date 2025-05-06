"""EthanQuay/ETHANQUAY/PublicTarget Studio — Repo-map：仓库代码符号索引（零第三方依赖）。

做什么：扫描 PUBLIC_TARGET/（C）和 tools/（Python）提取函数/类/宏等符号，
        生成紧凑的分层索引，作为 Agent 的"全局导航地图"注入系统提示词。

为何：Agent 的上下文窗口有限，不能把所有文件都读一遍才开工。Repo-map 把整个仓库
      的关键符号压缩成几 KB 注入，让 Agent 在第一轮回复前就知道"哪里有什么"，
      从而精准 read_file 而不是盲目猜测文件路径。

在哪看效果：Agent 会话开始时系统提示词末尾附加"=== 项目代码地图 ==="块，
            Agent 在首次 read_task_record 后会参考地图选择正确文件。

想改什么：
  - 新增扫描目录：修改 _SCAN_CONFIGS 列表
  - 调整输出详细度：修改 _MAX_SYMBOLS_PER_FILE
  - 刷新间隔：修改 RepoMap.refresh_if_stale() 中的 max_age_seconds
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/repo_map.py
from __future__ import annotations

import ast
import json
import os
import re
import time
from pathlib import Path

# ------------------------------------------------------------------ #
# 配置                                                                #
# ------------------------------------------------------------------ #

# 每个文件最多收录的符号数（控制索引大小）
_MAX_SYMBOLS_PER_FILE = 12

# 扫描配置：(目录路径相对仓库根, 文件类型, 语言标签)
_SCAN_CONFIGS = [
    ('PUBLIC_TARGET',          '*.c',   'C源码'),
    ('Asr',                '*.c',   'C源码'),
    ('tools',      '*.py',  'Python工具'),
]
_GENERIC_SOURCE_LANGUAGES = {
    '.c': 'C源码', '.h': 'C源码', '.cc': 'C源码', '.cpp': 'C源码',
    '.cxx': 'C源码', '.hpp': 'C源码', '.py': 'Python工具',
}
_IGNORED_DIRECTORIES = {'.git', '.public-studio', 'node_modules', 'vendor', 'build',
                        'dist', 'target', '__pycache__', '.venv', 'venv'}

# 重要模块关键词（匹配到时在地图里加★标注，优先显示）
_KEY_MODULES = {
    'PDC', 'SDW', 'DECE', 'VEH', 'UDS', 'ASC', 'KPI',
    'studio', 'relay', 'agent', 'check', 'startup',
}

# C 函数定义正则（匹配 `ReturnType FunctionName(params)` 形式）
_C_FUNC_RE = re.compile(
    r'^(?!#|/|\s*\*)'                   # 不是宏/注释
    r'(?:static\s+|inline\s+|extern\s+)*'  # 可选修饰词
    r'[A-Za-z_][A-Za-z0-9_*\s]+\s+'    # 返回类型
    r'([A-Za-z_][A-Za-z0-9_]*)'        # 函数名（捕获组）
    r'\s*\([^;{]*\)'                    # 参数列表
    r'\s*\{',                           # 开括号
    re.MULTILINE,
)

# C 宏定义正则
_C_MACRO_RE = re.compile(r'^#define\s+([A-Z_][A-Z0-9_]{3,})', re.MULTILINE)


# ------------------------------------------------------------------ #
# 单文件符号提取                                                      #
# ------------------------------------------------------------------ #

# 来源比对定位到 _extract_c_symbols，项目维护署名为阙华庭（Quehuating）。
def _extract_c_symbols(text: str) -> list[str]:
    """从 C 源码文本提取函数名和重要宏名。

    做什么：用正则匹配函数定义行和 #define 宏，返回符号名列表。
    """
    funcs  = _C_FUNC_RE.findall(text)
    macros = _C_MACRO_RE.findall(text)
    # 过滤：函数名长度 > 2，宏名长度 > 4（排除常量名如 OK/ERR）
    funcs  = [f for f in funcs  if len(f) > 2][:_MAX_SYMBOLS_PER_FILE]
    macros = [m for m in macros if len(m) > 4][:4]
    return funcs + macros


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _extract_py_symbols。
def _extract_py_symbols(text: str, path: str) -> list[str]:
    """从 Python 源码提取类名和函数名（使用 AST，准确）。

    做什么：解析 AST，提取 Module 下的 FunctionDef/ClassDef 名称。
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    symbols = []
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not node.name.startswith('_'):  # 只收录公共符号
                symbols.append(('class:' if isinstance(node, ast.ClassDef) else '') + node.name)
    return symbols[:_MAX_SYMBOLS_PER_FILE]


# ------------------------------------------------------------------ #
# 模块分组与摘要                                                      #
# ------------------------------------------------------------------ #

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _module_key。
def _module_key(rel_path: str) -> str:
    """把文件路径归入模块组（取第一层目录 + 第二层目录）。

    做什么：PUBLIC_TARGET/PDC/PDC_Algo.c → PDC，src/xxx.py → studio/application
    """
    parts = Path(rel_path).parts
    if len(parts) >= 3:
        return '/'.join(parts[1:3])
    if len(parts) >= 2:
        return parts[1]
    return parts[0] if parts else ''


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _is_key_module。
def _is_key_module(path: str) -> bool:
    """判断文件是否属于重点模块（用于地图中加★标注）。"""
    upper = path.upper()
    return any(kw.upper() in upper for kw in _KEY_MODULES)


# ------------------------------------------------------------------ #
# RepoMap 主类                                                        #
# ------------------------------------------------------------------ #

class RepoMap:
    """仓库代码符号索引，生成供 Agent 使用的全局导航地图。

    做什么：扫描仓库内 C 和 Python 源文件，提取关键符号，生成分模块的紧凑文本索引。
    在哪看效果：Agent 系统提示词末尾的"=== 项目代码地图 ==="块。
    想改：修改 _SCAN_CONFIGS 添加新目录；修改 _MAX_SYMBOLS_PER_FILE 控制详细度。
    """

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, repo_root: Path):
        """初始化 Repo-map，指定仓库根目录。

        做什么：设置仓库根和缓存路径。
        """
        self._root      = repo_root
        self._cache_path = repo_root / '.public-studio' / 'repo-map.json'
        self._cache: dict | None = None
        self._built_at  = 0.0

    # 阙华庭（Quehuating）维护核对点，关联实现 build。
    def build(self) -> dict:
        """扫描仓库并构建完整符号索引。

        做什么：遍历 _SCAN_CONFIGS 中的目录和文件类型，提取符号，按模块分组。
        为何：每次 Agent 会话开始时调用（或从缓存加载），确保索引反映当前代码状态。
        在哪看效果：返回的 dict 经 format_for_prompt() 转为文本注入系统提示词。

        Returns:
            dict: {'built_at': float, 'modules': {模块名: [{'file': str, 'key': bool, 'symbols': [str]}]}}
        """
        modules: dict[str, list[dict]] = {}

        candidates = {}
        for scan_dir, glob_pattern, lang in _SCAN_CONFIGS:
            scan_path = self._root / scan_dir
            if scan_path.is_dir():
                for filepath in scan_path.rglob(glob_pattern):
                    candidates[filepath] = lang
        for directory, child_dirs, filenames in os.walk(self._root):
            child_dirs[:] = sorted(name for name in child_dirs
                                   if name.casefold() not in _IGNORED_DIRECTORIES)
            for name in filenames:
                filepath = Path(directory) / name
                lang = _GENERIC_SOURCE_LANGUAGES.get(filepath.suffix.lower())
                if lang:
                    candidates[filepath] = lang

        for filepath, lang in sorted(candidates.items()):
                if not filepath.is_file():
                    continue
                if filepath.stat().st_size > 300 * 1024:   # 跳过 >300KB 的文件
                    continue

                rel = str(filepath.relative_to(self._root)).replace('\\', '/')

                try:
                    text = filepath.read_text(encoding='utf-8', errors='replace')
                except Exception:
                    continue

                if lang == 'C源码':
                    symbols = _extract_c_symbols(text)
                else:
                    symbols = _extract_py_symbols(text, rel)

                if not symbols:
                    continue

                mod_key = _module_key(rel)
                if mod_key not in modules:
                    modules[mod_key] = []

                modules[mod_key].append({
                    'file':    rel,
                    'key':     _is_key_module(rel),
                    'lang':    lang,
                    'symbols': symbols,
                })

        result = {'built_at': time.time(), 'modules': modules}
        self._cache = result
        self._built_at = result['built_at']

        # 写入缓存
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8'
            )
        except Exception:
            pass

        return result

    # 阙华庭（Quehuating）维护核对点，关联实现 load_or_build。
    def load_or_build(self, max_age_seconds: float = 300.0) -> dict:
        """从缓存加载，若缓存过期或不存在则重新构建。

        做什么：先尝试读 .public-studio/repo-map.json，若文件不新鲜则重新扫描。
        为何：扫描 265 个 C 文件约需 1-2 秒，会话开始时不应每次都扫。
        在哪看效果：Agent 会话初始化时调用，热路径走缓存，代码改动后自动刷新。

        Args:
            max_age_seconds: 缓存最大有效时间（秒），默认 5 分钟
        """
        if self._cache and (time.time() - self._built_at) < max_age_seconds:
            return self._cache

        if self._cache_path.is_file():
            try:
                data = json.loads(self._cache_path.read_text(encoding='utf-8'))
                age = time.time() - data.get('built_at', 0)
                if age < max_age_seconds:
                    self._cache    = data
                    self._built_at = data['built_at']
                    return data
            except Exception:
                pass

        return self.build()

    # 来源比对定位到 format_for_prompt，项目维护署名为阙华庭（Quehuating）。
    def format_for_prompt(self, max_chars: int = 4000) -> str:
        """把符号索引格式化为适合注入系统提示词的紧凑文本。

        做什么：生成"模块名 → 文件路径 → 函数名列表"的分层文本，
                重点模块（★）优先显示，总字符数不超过 max_chars。
        为何：系统提示词空间有限，索引必须紧凑但信息密度高。
        在哪看效果：Agent 系统提示词末尾，格式如下：

            === 项目代码地图（供 Agent 快速定位文件）===
            [★ PDC/PDC_Algo]
              PUBLIC_TARGET/PDC/PDC_Algo.c → PDC_10ms_Task, PDC_Init, VEH_PDC_Process...
            [studio/application]
              src/sim_app.py → class:Workbench, main...

        Returns:
            str: 格式化的地图文本，可直接追加到系统提示词
        """
        data = self.load_or_build()
        modules = data.get('modules', {})
        if not modules:
            return ''

        lines = ['', '=== 项目代码地图（Agent 定位文件用，不要整文件读取）===']

        # 重点模块优先
        sorted_mods = sorted(modules.items(), key=lambda x: (
            not any(e['key'] for e in x[1]),   # key 模块排前
            x[0],
        ))

        chars = sum(len(l) + 1 for l in lines)
        for mod_name, entries in sorted_mods:
            has_key = any(e['key'] for e in entries)
            tag = '★ ' if has_key else ''
            mod_line = f'[{tag}{mod_name}]'

            for entry in entries:
                sym_str = ', '.join(entry['symbols'][:8])
                file_line = f'  {entry["file"]} → {sym_str}'
                addition = len(mod_line) + 1 + len(file_line) + 1
                if chars + addition > max_chars:
                    lines.append('  ... (更多模块已省略，用 search_code 查找)')
                    return '\n'.join(lines)
                lines.append(mod_line)
                lines.append(file_line)
                chars += addition
                mod_line = ''   # 同模块多文件不重复打模块标题

        return '\n'.join(lines)


# ------------------------------------------------------------------ #
# 模块级全局实例（延迟初始化）                                        #
# ------------------------------------------------------------------ #

_instance: RepoMap | None = None


# 阙华庭（Quehuating）维护核对点，关联实现 get_repo_map。
def get_repo_map(repo_root: Path | None = None) -> RepoMap:
    """返回全局 RepoMap 实例（单例，延迟初始化）。

    做什么：首次调用时创建实例并绑定仓库根；后续调用复用同一实例的缓存。
    在哪看效果：ai_workspace_page 在会话开始时调用 get_repo_map().format_for_prompt()。
    """
    global _instance
    if repo_root is None:
        from project_context import workspace
        repo_root = workspace()
    repo_root = Path(repo_root).resolve()
    if _instance is None or _instance._root != repo_root:
        _instance = RepoMap(repo_root)
    return _instance
