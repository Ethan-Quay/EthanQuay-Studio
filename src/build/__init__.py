"""构建包兼容入口，冻结打包选择目录包时保留既有源码读取和构建接口。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/__init__.py


def __getattr__(name):
    """按需加载同目录build模块，保留旧调用方依赖的属性。"""
    from importlib import import_module
    return getattr(import_module(__name__ + '.build'), name)
