"""回灌包兼容入口，冻结打包选择目录包时沿用现有replay模块公开接口。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: replay/__init__.py


def __getattr__(name):
    """按需转发既有模块属性，避免目录包与同名脚本产生空接口。"""
    from importlib import import_module
    return getattr(import_module(__name__ + '.replay'), name)
