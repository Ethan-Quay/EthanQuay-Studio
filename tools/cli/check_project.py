#!/usr/bin/env python3
"""只读检查 Ethan QuayQuay Studio 入口和项目管理数据的基本结构。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 本次历史盘点变更为AI协作草稿，责任工程师待确认。
# 文件位置 tools/cli/check_project.py

import argparse
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from workflow_check import check

from paths import FIRMWARE, GOVERNANCE, SCOPES, ROOT


def main():
    """只读校验项目结构及证据，成功返回零，发现缺失或损坏返回非零。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scope', choices=SCOPES, default=FIRMWARE)
    args = parser.parse_args()
    public_findings = []
    errors = check(ROOT, scope=args.scope, public_findings=public_findings)
    for public_item in public_findings:
        print('历史任务', public_item['任务'], public_item['结论'], public_item['历史基线'], *public_item['能力缺口'])
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    if args.scope == GOVERNANCE:
        print("Ethan QuayQuay Studio 独立治理范围通过，不代表 Studio 或项目整体可用。固件源文件未核验，不授予固件或Studio写入准入")
    else:
        print("Ethan QuayQuay Studio 结构、引用与静态证据检查通过；不代表人工验收或固件验证")
    return 0


if __name__ == "__main__":
    sys.exit(main())
