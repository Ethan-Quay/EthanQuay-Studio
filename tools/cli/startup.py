"""执行有限本地接手探测并输出报告，不安装依赖，不证明算法能力。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 本次历史盘点变更为AI协作草稿，责任工程师待确认。
# 文件位置 tools/cli/startup.py
import argparse
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from paths import FIRMWARE, GOVERNANCE, SCOPES, ROOT, governance_path
from protocol import VERSION, REQUIRED_READINGS, digest
from workflow_check import check


def build_report(task, agent, model, root=ROOT, *, scope=FIRMWARE):
    """输入任务和真实宿主标识；返回Git/临时读写/解析实测与必读指纹，仅写自有临时目录。"""
    probes = {}
    git_root = root if scope == GOVERNANCE else root.parent
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'
    try:
        result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=git_root, env=env, capture_output=True, timeout=15)
        status = subprocess.run(['git', 'status', '--short'], cwd=git_root, env=env, capture_output=True, timeout=15)
        # 在主线程严格解码，避免Windows读管道线程报错后返回None却被判定成功。
        head = result.stdout.decode('utf-8').strip()
        worktree = status.stdout.decode('utf-8')
        errors = (result.stderr + status.stderr).decode('utf-8')
        probes['git'] = {'通过': result.returncode == 0 and status.returncode == 0, 'HEAD': head, '工作树': worktree, '错误': errors}
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        probes['git'] = {'通过': False, '错误': str(exc)}
    try:
        with tempfile.TemporaryDirectory(prefix='public_probe_') as folder:
            first = Path(folder) / 'probe.json'
            final = Path(folder) / 'verified.json'
            first.write_text(json.dumps({'验证': '中文', 'value': 1}, ensure_ascii=False), encoding='utf-8')
            first.replace(final)
            if json.loads(final.read_text(encoding='utf-8')) != {'验证': '中文', 'value': 1}:
                raise ValueError('临时读回不一致')
        probes['临时读写'] = {'通过': True, '范围': '自有临时目录UTF-8/JSON读回及同目录替换'}
    except (OSError, ValueError) as exc:
        probes['临时读写'] = {'通过': False, '错误': str(exc)}
    try:
        ast.parse('def probe(value):\n    return value\n')
        probes['Python解析'] = {'通过': True, '版本': sys.version}
    except SyntaxError as exc:
        probes['Python解析'] = {'通过': False, '错误': str(exc)}
    files = {name: digest(root / name) for name in REQUIRED_READINGS
             if (scope != GOVERNANCE or governance_path(root, root / name)) and (root / name).is_file()}
    public_findings = []
    errors = check(root, scope=scope, public_findings=public_findings, public_active=task)
    return {'协议版本': VERSION, '任务': task, 'Agent': agent, '模型': model,
            '检查范围': scope, '历史未通过': public_findings, '基础探测': probes, '必读文件sha256': files, '结构错误': errors,
            '固件源码证据': ('未核验：治理范围仅检查清单结构' if scope == GOVERNANCE else
                         ('固件范围未通过' if errors else '仅静态字节与锚点匹配，不证明构建或运行')),
            '执行角色': '调查/方案，编码准入另按任务条件判断',
            '边界': '实测工具能力，不证明已理解协议、C编译能力、硬件可用或人工验收。'}


def main():
    """读取任务/身份并打印JSON；结构或必要探测失败返回非零，仍输出缺口。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', required=True)
    parser.add_argument('--agent', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--scope', choices=SCOPES, default=FIRMWARE)
    args = parser.parse_args()
    if not all(value.strip() for value in (args.task, args.agent, args.model)):
        parser.error('任务、Agent和模型不能为空；不可得时明确写未提供')
    report = build_report(args.task, args.agent, args.model, scope=args.scope)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report['结构错误']) or not all(p['通过'] for p in report['基础探测'].values()))


if __name__ == '__main__':
    sys.exit(main())
