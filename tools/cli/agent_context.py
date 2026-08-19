"""本地任务路由与有界经验检索，无网络、写入或模型调用。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 文件位置 tools/cli/agent_context.py
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'studio/application/agent'))
from context_router import route_context
ROOT = Path(__file__).resolve().parents[2]


def context(task, root=ROOT):
    """返回本地资料路线和来源缺口；全项目门禁与任务执行许可仍由各自入口检查。"""
    return route_context(task, root)


def main():
    """读取 --task 输出 JSON；空任务或资料损坏时非零退出，不自动修复。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', required=True)
    parser.add_argument('--task-id', default='')
    args = parser.parse_args()
    try:
        if not args.task.strip():
            raise ValueError('任务不可为空')
        package = route_context(args.task, ROOT, task_id=args.task_id, task_root=ROOT)
        print(json.dumps(package, ensure_ascii=False, indent=2))
        return 0 if package['complete'] else 1
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
