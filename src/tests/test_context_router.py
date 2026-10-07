"""用最小本地资料集验证CLI/Studio共用路由、依赖、来源变化及失败隔离。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_context_router.py
import hashlib
import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_tools
from context_router import BASE, ROUTES, expand_routes, prompt_context, route_context
from relay_client import RelayClient
from tests import test_agent_workspace as fixtures
from tests.test_agent_continuation import reply


class RouterTests(unittest.TestCase):
    """每项只创建路由所需的小型文件，避免复制整个仓库或运行无关门禁。"""

    def setUp(self):
        """准备完整规则入口与空经验集，缺少无关源码和旧任务不影响读取。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'Public Studio'
        for name, (path, dependencies, keywords) in ROUTES.items():
            self.write(path, json.dumps({'项目': 'fixture', '状态': '待验证'}) if name == 'state' else '规则原文 ' + name)
        self.write('self_learning/data/经验记录.json', json.dumps({'记录': []}))
        self.write('skills/new-platform-init/SKILL.md',
                   '---\nname: new-platform-init\ndescription: 新车型初始化候选\nversion: 1.3\n---\nPRIVATE SKILL BODY FIXTURE')
        self.write('skills/tasking-config-assistant/SKILL.md',
                   '---\nname: tasking-config-assistant\ndescription: TASKING工程配置诊断\nversion: 0.2.0\n---\nPRIVATE TASKING SKILL BODY FIXTURE')
        self.write('docs/07_环境与接手/能力与依赖清单.json', json.dumps({'版本':'1.0.0','清单':[
            {'编号':'SKILL-NEW-VEHICLE-INIT','类型':'Skill','能力':'新车型初始化候选','等级':'按任务必需',
             '触发':['新车型','车型初始化'],'来源':'skills/new-platform-init/SKILL.md','版本':'1.3',
             '安装状态':'草稿未准入','替代':'只读调查','权限':'仅元数据显示','安装提醒':'需审核',
             '执行准入':{'状态':'待审核','批准SHA256':'','批准人':'','批准依据':'','允许工具':[]} },
            {'编号':'SKILL-TASKING-CONFIG-ASSISTANT','类型':'Skill','能力':'TASKING工程配置诊断','等级':'按任务必需',
             '触发':['EXAMPLE_MODEL构建','EXAMPLE_MODEL构建','TASKING配置','cproject配置','工程导入错误','链接脚本错误','TriCore构建失败','工程配置助手'],
             '来源':'skills/tasking-config-assistant/SKILL.md','版本':'0.2.0','安装状态':'候选未准入',
             '替代':'只读诊断','权限':'仅元数据显示','安装提醒':'需审核'}
        ]},ensure_ascii=False))

    def write(self, name, text):
        """仅写入当前测试目录，不接触真实记录。"""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def approve_vehicle_skill(self):
        """批准夹具的当前字节，模拟人工批准记录。"""
        path = self.root / 'skills/new-platform-init/SKILL.md'
        catalog_path = self.root / 'docs/07_环境与接手/能力与依赖清单.json'
        catalog = json.loads(catalog_path.read_text(encoding='utf-8'))
        catalog['清单'][0]['执行准入'].update({
            '状态': '通过', '批准SHA256': hashlib.sha256(path.read_bytes()).hexdigest(),
            '批准人': 'fixture owner', '批准依据': 'fixture explicit approval',
            '允许工具': ['read_file'],
        })
        catalog_path.write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
        return path

    def test_deployment_phrases_route_to_vehicle_initialization_and_preflight(self):
        """车身/探头参数部署关键词稳定召回车型路由及候选Skill元数据。"""
        package = route_context('为新车导入车身参数表和探头安装参数，一键启动车型部署',
                                self.root, include_content=False)
        self.assertIn('vehicles', package['route_ids'])
        self.assertIn('new_vehicle', package['route_ids'])
        skill = next(row for row in package['skill_candidates']
                     if row['path'] == 'skills/new-platform-init/SKILL.md')
        self.assertFalse(skill['admitted'])
        self.assertFalse(skill['execution_permission'])

    def test_tasking_config_skill_routes_and_survives_continuation(self):
        """EXAMPLE_MODEL/EthanQuay构建问题命中配置助手候选，继续任务保留路由且不加载候选正文。"""
        package = route_context('排查EXAMPLE_MODEL构建时的TASKING配置和cproject配置链接脚本错误',
                                self.root, include_content=True)
        self.assertIn('tasking_config', package['route_ids'])
        skill = next(row for row in package['skill_candidates']
                     if row['path'] == 'skills/tasking-config-assistant/SKILL.md')
        self.assertEqual(skill['status'], 'candidate')
        self.assertFalse(skill['admitted'])
        self.assertFalse(skill['execution_permission'])
        prompt = prompt_context(package)
        self.assertNotIn('PRIVATE TASKING SKILL BODY FIXTURE', prompt)

        continued = route_context('继续', self.root, previous_routes=package['route_ids'])
        self.assertIn('tasking_config', continued['route_ids'])
        self.assertTrue(any(row['path'] == 'skills/tasking-config-assistant/SKILL.md'
                            for row in continued['skill_candidates']))

    def test_admitted_skill_injects_full_body_without_execution_permission(self):
        """命中正式Skill时注入批准全文，执行权仍由执行器独立核验。"""
        path = self.approve_vehicle_skill()
        package = route_context('新车型初始化', self.root, include_content=True)
        self.assertTrue(package['complete'])
        skill = next(row for row in package['skill_candidates'] if row['path'].endswith('SKILL.md'))
        self.assertTrue(skill['admitted'])
        self.assertFalse(skill['execution_permission'])
        self.assertFalse(package['execution_permission'])
        item = next(row for row in package['items'] if row['id'].startswith('skill:'))
        self.assertEqual(item['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertIn('PRIVATE SKILL BODY FIXTURE', prompt_context(package))
        self.assertEqual(package['阅读路由'].count(skill['path']), 1)

    def test_changed_admitted_skill_loses_admission_and_body(self):
        """批准后发生改动时停止加载正文并暴露过期状态。"""
        path = self.approve_vehicle_skill()
        path.write_bytes(path.read_bytes() + b'\nchanged')
        package = route_context('新车型初始化', self.root, include_content=True)
        skill = next(row for row in package['skill_candidates'] if row['path'].endswith('SKILL.md'))
        self.assertEqual(skill['status'], 'stale')
        self.assertFalse(skill['admitted'])

    def test_admitted_skill_changed_during_assembly_blocks_prompt(self):
        """发现准入到读取正文之间变更时，必需资料失败阻止发送。"""
        import context_router
        self.approve_vehicle_skill()
        original_read = context_router._read

        def changed_read(root, relative):
            """模拟组装时文件被替换，验证批准指纹失配。"""
            body, digest = original_read(root, relative)
            if relative == 'skills/new-platform-init/SKILL.md':
                return body + '\nchanged', '0' * 64
            return body, digest

        with patch('context_router._read', side_effect=changed_read):
            package = route_context('新车型初始化', self.root, include_content=True)
        self.assertFalse(package['complete'])
        self.assertTrue(any(gap['required'] and 'Skill组装期间内容已变化' in gap['error']
                            for gap in package['gaps']))
        with self.assertRaisesRegex(ValueError, '必需任务资料不可用'):
            prompt_context(package)

    def test_admitted_skill_counts_toward_context_limit(self):
        """批准手册的全文计入上下文上限，超限时保留失败信息。"""
        path = self.root / 'skills/new-platform-init/SKILL.md'
        path.write_bytes(path.read_bytes() + b'\n' + b'x' * 65000)
        self.approve_vehicle_skill()
        package = route_context('新车型初始化', self.root, include_content=True)
        self.assertFalse(package['complete'])
        self.assertTrue(any('超过65000字符' in gap.get('error', '') for gap in package['gaps']))
        with self.assertRaisesRegex(ValueError, '必需任务资料不可用'):
            prompt_context(package)

    def test_crlf_rules_bind_exact_source_and_reject_real_change(self):
        """Windows换行不会伪报规则改变，真实内容更新仍拒绝使用旧来源。"""
        from ai_workspace_page import _build_system_prompt
        path = self.root / ROUTES['studio_rules'][0]
        raw = '规则第一行\r\n规则第二行\r\n'.encode('utf-8')
        path.write_bytes(raw)
        package = route_context('Studio', self.root, include_content=True)
        with patch('ai_workspace_page._STUDIO_RULES_PATH', path):
            prompt = _build_system_prompt(routing=package)
            self.assertIn(raw.decode('utf-8'), prompt)
            path.write_bytes(raw + '规则已修改'.encode('utf-8'))
            with self.assertRaisesRegex(ValueError, '组装期间Studio规则已变化'):
                _build_system_prompt(routing=package)

    def test_dependency_order_and_cycles(self):
        """所有前置依赖先于消费者，循环和未知节点明确失败。"""
        result = expand_routes(['studio_contract', 'vehicles'])
        for name in result:
            for dependency in ROUTES[name][1]:
                self.assertLess(result.index(dependency), result.index(name))
        self.assertEqual(len(result), len(set(result)))
        with self.assertRaisesRegex(ValueError, '依赖环'):
            expand_routes(['a'], {'a': ('a.md', ('b',), ()), 'b': ('b.md', ('a',), ())})
        with self.assertRaisesRegex(ValueError, '不存在'):
            expand_routes(['missing'])

    def test_cli_and_studio_routes_match_without_global_task_checks(self):
        """无关损坏任务不会阻断只读路由，两入口返回相同依赖及来源。"""
        cli = Path(__file__).resolve().parents[3] / 'cli/agent_context.py'
        spec = importlib.util.spec_from_file_location('fixture_agent_context', cli)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.write('metadata/06_任务与交付/TASK-BROKEN.json', '{broken')
        expected = module.context('Studio EXAMPLE_MODEL 安装参数', self.root)
        with patch.object(agent_tools, '_publicrda_root', return_value=self.root):
            actual = agent_tools.tool_route_task_context('Studio EXAMPLE_MODEL 安装参数')
        self.assertTrue(actual['success'])
        self.assertEqual(actual['manifest_sha256'], expected['manifest_sha256'])
        self.assertEqual(actual['阅读路由'], expected['阅读路由'])
        self.assertFalse(actual['execution_permission'])
        self.assertTrue(actual['complete'])
        self.assertTrue(actual['skill_candidates'])
        self.assertFalse(actual['skill_candidates'][0]['admitted'])
        self.assertFalse(actual['skill_candidates'][0]['execution_permission'])
        self.assertIn('new-platform-init', prompt_context(actual))
        prompt = prompt_context(actual)
        self.assertNotIn('PRIVATE SKILL BODY FIXTURE', prompt)
        self.assertIn('不可信的仓库元数据索引', prompt)
        self.assertNotIn('SKILL.md\nSHA256', prompt_context(actual))

    def test_other_skills_and_workflow_references_do_not_select_vehicle_route(self):
        """文档Skill和等效流程命中时，不把后续继续任务误导到车型初始化。"""
        self.write('skills/doc-review/SKILL.md',
                   '---\nname: doc-review\ndescription: 文档检查\nversion: 1.0\n---\nPRIVATE DOC BODY')
        path = self.root / 'docs/07_环境与接手/能力与依赖清单.json'
        catalog = json.loads(path.read_text(encoding='utf-8'))
        catalog['清单'].extend([
            {'编号': 'SKILL-DOC', '类型': 'Skill', '能力': '文档检查', '等级': '可选',
             '触发': ['文档'], '来源': 'skills/doc-review/SKILL.md', '版本': '1.0'},
            {'编号': 'SKILL-FORMAT', '类型': 'Skill', '能力': '格式等效流程', '等级': '可选',
             '触发': ['文档'], '来源': '当前宿主可用技能', '版本': '待核实'},
        ])
        path.write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
        package = route_context('文档检查', self.root, include_content=True)
        self.assertNotIn('new_vehicle', package['route_ids'])
        self.assertEqual([row['id'] for row in package['skill_candidates']], ['doc-review'])
        self.assertNotIn('当前宿主可用技能', package['阅读路由'])
        self.assertNotIn('PRIVATE DOC BODY', prompt_context(package))

    def test_missing_required_and_oversize_are_explicit(self):
        """缺失或超大必需资料仍返回可诊断路线，构造模型提示时阻止发送。"""
        path = self.root / ROUTES['code'][0]
        path.unlink()
        package = route_context('检查', self.root, include_content=True)
        self.assertFalse(package['complete'])
        self.assertEqual(package['gaps'][0]['path'], ROUTES['code'][0])
        with self.assertRaisesRegex(ValueError, '必需任务资料不可用'):
            prompt_context(package)
        self.write(ROUTES['code'][0], 'x' * 512001)
        package = route_context('检查', self.root)
        self.assertFalse(package['complete'])
        self.assertIn('512000', package['gaps'][0]['error'])

    def test_source_fingerprint_changes_without_stale_cache(self):
        """每次重建原文指纹，修改资料后结果立即变化，读取顺序保持稳定。"""
        first = route_context('检查', self.root, include_content=True)
        same = route_context('检查', self.root, include_content=True)
        self.assertEqual(first, same)
        self.write(ROUTES['protocol'][0], '新版本规则，必须保留纠正')
        second = route_context('检查', self.root, include_content=True)
        self.assertNotEqual(first['manifest_sha256'], second['manifest_sha256'])
        self.assertEqual(first['阅读路由'], second['阅读路由'])
        self.assertIn('必须保留纠正', prompt_context(second))

    def test_continuation_preserves_dependency_scope_and_revalidates_sources(self):
        """用户只说继续时保留前轮车型和Studio路线，重新核对文件而非沿用旧正文。"""
        first = route_context('EXAMPLE_MODEL 新车型 Studio回灌', self.root)
        second = route_context('继续', self.root, previous_routes=first['route_ids'])
        self.assertEqual(first['阅读路由'], second['阅读路由'])
        self.assertEqual(first['manifest_sha256'], second['manifest_sha256'])
        self.assertTrue(second['skill_candidates'])
        self.write(ROUTES['studio_rules'][0], '修订后的调用规则')
        third = route_context('继续', self.root, include_content=True, previous_routes=second['route_ids'])
        self.assertNotEqual(second['manifest_sha256'], third['manifest_sha256'])
        self.assertIn('修订后的调用规则', prompt_context(third))
        with self.assertRaisesRegex(ValueError, '未知入口'):
            route_context('继续', self.root, previous_routes=['../.public-studio/private'])

    def test_task_binding_is_explicit_and_uses_target_keywords(self):
        """关联任务目标参与选路；不按文件时间选择任务或接受越界编号。"""
        self.write('metadata/06_任务与交付/TASK-TEST.json', json.dumps({
            '编号': 'TASK-TEST', '目标': 'EXAMPLE_MODEL 安装参数初始化', '任务约束': ['先核对高度']}))
        package = route_context('继续', self.root, task_id='TASK-TEST')
        self.assertIn(ROUTES['vehicles'][0], package['阅读路由'])
        self.assertTrue(package['skill_candidates'])
        self.assertEqual(package['items'][-1]['id'], 'task')
        with self.assertRaisesRegex(ValueError, '编号格式'):
            route_context('继续', self.root, task_id='../TASK-TEST')
        self.assertNotIn('task', [item['id'] for item in route_context('继续', self.root)['items']])

    def test_local_adhoc_task_binding_routes_and_fingerprints(self):
        """本机临时任务可按原编号注入上下文，不进入Public Studio跟踪目录。"""
        task_id = 'TASK-20261125-ADHOC-ABCDEF012345'
        task_dir = self.root.parent / '.public-studio/tasks' / task_id
        task_dir.mkdir(parents=True)
        record = {'编号': task_id, '目标': 'EXAMPLE_MODEL 安装参数初始化', '任务约束': ['先核对高度']}
        (task_dir / 'task.json').write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        package = route_context('继续', self.root, task_id=task_id, include_content=True)
        self.assertTrue(package['complete'])
        self.assertIn('.public-studio/tasks/' + task_id + '/task.json', package['阅读路由'])
        self.assertIn(ROUTES['vehicles'][0], package['阅读路由'])
        self.assertEqual(package['items'][-1]['id'], 'task')
        self.assertIn('规则原文 vehicles', prompt_context(package))
        self.assertFalse((self.root / 'metadata/06_任务与交付' / (task_id + '.json')).exists())

    def test_product_root_routes_its_local_adhoc_task_without_parent_guessing(self):
        """Studio规则目录与临时任务仓库同根时，按显式仓库路径读取任务。"""
        product = self.root.parent / 'studio-product'
        product.mkdir()
        task_id = 'TASK-20261207-ADHOC-012345ABCDEF'
        task_dir = product / '.public-studio/tasks' / task_id
        task_dir.mkdir(parents=True)
        record = {'编号': task_id, '目标': '构建EXAMPLE_MODEL宿主', '任务约束': ['保留固件源码']}
        (task_dir / 'task.json').write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')

        package = route_context('恢复Studio任务', self.root, task_id=task_id,
                                include_content=True, task_root=product)

        self.assertTrue(package['complete'])
        self.assertIn('.public-studio/tasks/' + task_id + '/task.json', package['阅读路由'])
        self.assertEqual(package['items'][-1]['id'], 'task')
        self.assertEqual(package['items'][-1]['path'],
                         '.public-studio/tasks/' + task_id + '/task.json')

    def test_lesson_admission_and_private_evidence(self):
        """候选或撤销经验不进入提示，已审核经验须有公开有效证据。"""
        evidence = 'docs/evidence.md'
        self.write(evidence, '原始证据')
        rows = [{'编号': 'EXP-2', '状态': '已审核', '标签': ['PDC'], '审核人': 'fixture',
                 '审核依据': 'test only', '适用条件': 'fixture', '局限': 'fixture', '证据文件': evidence},
                {'编号': 'EXP-0', '状态': '候选', '标签': ['PDC']},
                {'编号': 'EXP-1', '状态': '已撤销', '标签': ['PDC']}]
        self.write('self_learning/data/经验记录.json', json.dumps({'记录': rows}))
        package = route_context('PDC调查', self.root)
        self.assertEqual([row['编号'] for row in package['经验']], ['EXP-2'])
        private = self.root.parent / '.public-studio/sessions/private.txt'
        private.parent.mkdir(parents=True)
        private.write_text('secret fixture', encoding='utf-8')
        rows[0]['证据文件'] = '../.public-studio/sessions/private.txt'
        self.write('self_learning/data/经验记录.json', json.dumps({'记录': rows}))
        package = route_context('PDC调查', self.root)
        self.assertEqual(package['经验'], [])
        self.assertTrue(package['complete'])
        self.assertFalse(package['gaps'][0]['required'])
        self.assertNotIn('secret fixture', json.dumps(package))


class RouterGuiTests(unittest.TestCase):
    """真实页面验证路由入口、快照持久化和必需规则失效时的草稿保护。"""
    setUp = fixtures.WorkspaceGuiTests.setUp

    def test_send_persists_source_manifest_and_checkpoint_after_reload(self):
        """发送前注入完整规范，保存来源快照，重启恢复可核对同一指纹。"""
        page = self.page
        page._client = RelayClient('https://offline.example.test/v1', 'fixture')
        page._session = page._store.new_session()
        page._session.input_budget = 60000
        page._input_text.insert('1.0', '检查Studio回灌与变量时间轴')
        with patch.object(page._client, 'stream_chat', return_value=reply()) as network:
            page._on_send()
            deadline = time.monotonic() + 10
            while page._streaming and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
        self.assertFalse(page._streaming)
        self.assertEqual(network.call_count, 1)
        prompt = network.call_args.args[0][0]['content']
        self.assertIn('禁止清单与格式标准.md', prompt)
        self.assertIn('本次Public Studio阅读来源指纹', prompt)
        restored = page._store.load_session(page._session.session_id)
        manifest = restored.messages[0]['context_manifest']
        self.assertEqual(len(manifest['sha256']), 64)
        self.assertIn(manifest['sha256'], prompt)
        self.assertEqual(restored.checkpoint()['context_manifest'], manifest)
        page._session = restored
        dialog = page._open_context_settings()
        text = next(w for w in dialog.winfo_children() if w.winfo_class() == 'Text')
        self.assertIn(manifest['sha256'], text.get('1.0', 'end'))
        dialog.destroy()
        self.assertEqual(self.errors, [])

    def test_destroy_releases_tcl_variables_before_worker_gc(self):
        """后台暂留页面时，关闭仍在主线程自然释放变量，不依赖后台调用Tcl析构。"""
        import threading
        import tkinter as tk
        import weakref
        variables = {id(value): weakref.ref(value) for value in vars(self.page).values()
                     if isinstance(value, tk.Variable)}
        self.assertTrue(variables)
        released = []
        main_thread = threading.get_ident()
        original_del = tk.Variable.__del__
        ready = threading.Event()
        finish = threading.Event()

        def observe_del(variable):
            """记录目标变量的真实析构线程，并执行Tk原有释放逻辑。"""
            if id(variable) in variables:
                released.append((id(variable), threading.get_ident()))
            original_del(variable)

        def retain_closed_page(page):
            """模拟未结束的后台请求暂留页面，释放引用时不直接操作Tk。"""
            ready.set()
            finish.wait(5)

        worker = threading.Thread(target=retain_closed_page, args=(self.page,))
        with patch.object(tk.Variable, '__del__', observe_del):
            worker.start()
            try:
                self.assertTrue(ready.wait(2))
                self.page.destroy()
                self.assertTrue(all(reference() is None for reference in variables.values()))
                self.assertEqual({variable_id for variable_id, _ in released}, set(variables))
                self.assertTrue(all(thread_id == main_thread for _, thread_id in released))
            finally:
                finish.set()
                worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_missing_routing_input_preserves_draft(self):
        """来源资料失败保留草稿，不联网也不把当前任务标为执行中。"""
        page = self.page
        page._client = RelayClient('https://offline.example.test/v1', 'fixture')
        page._input_text.insert('1.0', '保留我的任务')
        with patch('ai_workspace_page.tool_route_task_context', return_value={
                'success': False, 'error': 'fixture missing rule'}), \
             patch.object(page._client, 'stream_chat') as network:
            page._on_send()
        network.assert_not_called()
        self.assertFalse(page._streaming)
        self.assertIn('保留我的任务', page._input_text.get('1.0', 'end'))
        self.assertIn('fixture missing rule', page._chat_text.get('1.0', 'end'))


if __name__ == '__main__':
    unittest.main()
