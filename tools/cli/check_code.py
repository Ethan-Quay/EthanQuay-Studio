"""对显式选定的新增/实质修改文件检查格式；不扫描并改写历史源码。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 文件位置 tools/cli/check_code.py
import argparse
import ast
from pathlib import Path
import re
import sys


def inspect_file(path):
    """读取单个UTF-8文件并返回格式问题；C仅匹配单行定义，无法代替完整解析或编译。"""
    errors = []
    try:
        raw = path.read_bytes()
        text = raw.decode('utf-8-sig')
        if not text.endswith('\n'):
            errors.append('文件缺少结尾换行')
        if path.suffix == '.py':
            tree = ast.parse(text)
            for node in [tree, *ast.walk(tree)]:
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    doc = ast.get_docstring(node)
                    if not doc or not re.search('[\u4e00-\u9fff]', doc):
                        errors.append(f'第{getattr(node, "lineno", 1)}行缺少中文说明')
            if any(line.startswith('\t') for line in text.splitlines()):
                errors.append('新增Python代码不能使用Tab缩进')
        elif path.suffix.lower() in ('.c', '.h'):
            pattern = re.compile(r'(?m)^[A-Za-z_][^;{}\n]*\([^;{}\n]*\)\s*\n\{')
            for match in pattern.finditer(text):
                before = text[:match.start()].rstrip()
                start = before.rfind('/*')
                comment = before[start:] if start >= 0 and before.endswith('*/') else ''
                if not all(field in comment for field in ('函数名称', '功能描述', '输入参数', '输出参数', '返回值', '其它说明')):
                    errors.append('可识别C函数缺少完整中文函数头')
    except (OSError, UnicodeError, SyntaxError) as exc:
        errors.append(str(exc))
    return errors


def main():
    """显式接收当前任务文件列表，发现格式问题非零退出，不修改文件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--files', nargs='+', required=True)
    args = parser.parse_args()
    errors = []
    workspace = Path(__file__).resolve().parents[3]
    for name in args.files:
        path = Path(name).resolve()
        if not path.is_relative_to(workspace):
            errors.append(f'{name}: 文件越出当前仓库')
            continue
        errors.extend(f'{name}: {error}' for error in inspect_file(path))
    print('\n'.join(errors) if errors else '选定文件格式检查通过；C识别范围有限，仍需完整编译和审查')
    return int(bool(errors))


if __name__ == '__main__':
    sys.exit(main())
