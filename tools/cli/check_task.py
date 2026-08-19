"""只读检查新任务接手和正式接入门禁，不执行代码修改或审批。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 本次历史盘点变更为AI协作草稿，责任工程师待确认。
# 文件位置 tools/cli/check_task.py
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from paths import FIRMWARE, GOVERNANCE, SCOPES, ROOT
from workflow_check import check, check_record, historical_inventory, original_head_status, record_file
from evidence_manifest import verify_members


_GOVERNANCE_STUDIO_FILES = {
    ('tools', 'studio', '启动studio.cmd'),
    ('tools', 'studio', 'application', 'a2l', 'a2l_ui.py'),
    ('tools', 'studio', 'application', 'agent', 'agent_tools.py'),
    ('tools', 'studio', 'application', 'agent', 'ai_workspace_page.py'),
    ('tools', 'studio', 'application', 'agent', 'context_router.py'),
    ('tools', 'studio', 'application', 'agent', 'vehicle_intake.py'),
    ('tools', 'studio', 'application', 'agent', 'workspace_dialogs.py'),
    ('tools', 'studio', 'application', 'agent', 'workspace_tasks.py'),
    ('tools', 'studio', 'application', 'agent', 'write_scope.py'),
    ('tools', 'studio', 'application', 'capture', 'current_build.py'),
    ('tools', 'studio', 'application', 'capture', 'current_runtime.py'),
    ('tools', 'studio', 'application', 'core', 'project_context.py'),
    ('tools', 'studio', 'application', 'core', 'process_tree.py'),
    ('tools', 'studio', 'application', 'core', 'source_debugger.py'),
    ('tools', 'studio', 'application', 'core', 'source_debugger_ui.py'),
    ('tools', 'studio', 'application', 'core', 'source_debugger_bootstrap.py'),
    ('tools', 'studio', 'application', 'core', 'sim_app.py'),
    ('tools', 'studio', 'application', 'qt_ui', 'debug_cockpit.py'),
    ('tools', 'studio', 'application', 'qt_ui', 'theme.py'),
    ('tools', 'studio', 'application', 'tests', 'test_a2l_generation.py'),
    ('tools', 'studio', 'application', 'tests', 'test_context_budget.py'),
    ('tools', 'studio', 'application', 'tests', 'test_context_router.py'),
    ('tools', 'studio', 'application', 'tests', 'test_current_build_patch.py'),
    ('tools', 'studio', 'application', 'tests', 'test_diff_completeness.py'),
    ('tools', 'studio', 'application', 'tests', 'test_gui_workflow.py'),
    ('tools', 'studio', 'application', 'tests', 'test_portability.py'),
    ('tools', 'studio', 'application', 'tests', 'test_qt_shell.py'),
    ('tools', 'studio', 'application', 'tests', 'test_project_import.py'),
    ('tools', 'studio', 'application', 'tests', 'test_source_debugger.py'),
    ('tools', 'studio', 'application', 'tests', 'test_source_debugger_runtime.py'),
    ('tools', 'studio', 'application', 'tests', 'test_source_debugger_native.py'),
    ('tools', 'studio', 'application', 'tests', 'test_session_handoff.py'),
    ('tools', 'studio', 'application', 'tests', 'test_vehicle_intake.py'),
    ('tools', 'studio', 'application', 'tests', 'test_workspace_permissions.py'),
    ('tools', 'studio', 'application', 'tests', 'test_workspace_delete.py'),
}


def governance_member(relative):
    """只允许治理资料、通用工具及为登记任务明确列出的Studio文件。"""
    parts = tuple(part.casefold() for part in relative.parts)
    if not parts:
        return False
    return (parts[0] in ('docs', 'skills', 'self_learning') or
            parts[:2] in (('tools', 'cli'), ('tools', 'lib'), ('tools', 'tests')) or
            parts in (('public_protocol.md',), ('readme.md',), ('.gitignore',)) or
            parts in _GOVERNANCE_STUDIO_FILES)


QHT_FUSION_TASK = 'TASK-20261215-STUDIO-FUSION-REVIEW'
QHT_FUSION_FILES = frozenset(Path('src') / public_name for public_name in (
    'build/sync_runtime.py', 'core/process_tree.py', 'core/studio_jobs.py', 'qt_ui/main_window.py',
    'qt_ui/zone_panel.py', 'qt_ui/zone_canvas.py', 'tools_pages/zone_editor.py',
    'tests/test_qt_feature_parity.py', 'tests/test_source_sync.py'))


def public_member_filter(public_path, public_data):
    """按记录路径、编号和调查状态选择只读校验范围。融合调查不扩大其他任务的 Studio 清单。"""
    if (public_path == ROOT / 'metadata/project/06_任务与交付' / (QHT_FUSION_TASK + '.json') and
            public_data.get('编号') == QHT_FUSION_TASK and public_data.get('实施状态') == '调查' and
            public_data.get('正式代码接入') is False):
        return lambda public_relative: (public_relative in QHT_FUSION_FILES if
            tuple(public_part.casefold() for public_part in public_relative.parts[:2]) == ('tools', 'studio')
            else governance_member(public_relative))
    return governance_member


def main():
    """接收Ethan QuayQuay Studio内任务相对路径；缺口返回非零并保留原文件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record', required=True)
    parser.add_argument('--scope', choices=SCOPES, default=FIRMWARE)
    parser.add_argument('--structure-only', action='store_true', help='仅回看历史结构，不核验当前文件；不能作为运行写入许可')
    args = parser.parse_args()
    public_findings = []
    errors = check(ROOT, scope=args.scope, public_findings=public_findings, public_active=args.record)
    public_origin = None
    try:
        path = record_file(ROOT, args.record)
        data = json.loads(path.read_text(encoding='utf-8'))
        public_history = historical_inventory(ROOT) if args.structure_only else None
        public_errors = check_record(data, path, ROOT, public_history=public_history)
        errors.extend(public_errors)
        if public_history and path.name in public_history and not public_errors:
            public_origin = original_head_status(ROOT, data)
        if data.get('检查范围', FIRMWARE) != args.scope:
            errors.append('任务记录与所选门禁范围不一致')
        if not args.structure_only:
            manifest = record_file(ROOT, data.get('差异文件'))
            verify_members(ROOT, manifest, local_scope=public_member_filter(path, data) if args.scope == GOVERNANCE else None)
    except (OSError, UnicodeError, ValueError, TypeError, AttributeError, KeyError) as exc:
        errors.append(str(exc))
    errors = list(dict.fromkeys(errors))
    print(json.dumps({'错误': errors, '通过': not errors, '检查范围': args.scope,
                      '仅结构': args.structure_only, '历史基线': public_origin, '历史未通过': public_findings,
                      '固件准入': '本检查不授予固件或Studio写入权限'}, ensure_ascii=False, indent=2))
    return int(bool(errors))


if __name__ == '__main__':
    sys.exit(main())
