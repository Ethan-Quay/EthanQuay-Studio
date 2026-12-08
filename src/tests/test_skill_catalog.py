"""隔离测试Skill元数据展示、审批指纹失效及默认关闭的执行门禁。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_skill_catalog.py
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from skill_catalog import discover_skills


class SkillCatalogTests(unittest.TestCase):
    """仓库隔离副本中的Skill目录测试，不接触真实许可或用户会话。"""

    def setUp(self):
        """建立最小PUBLIC目录、两个Skill样本及其能力清单。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.public = self.repo / 'Public Studio'
        self.skill_dir = self.public / 'skills'
        self.mandatory = self.skill_dir / 'project-protocol' / 'SKILL.md'
        self.candidate = self.skill_dir / 'new-platform-init' / 'SKILL.md'
        self._write_skill(self.mandatory, 'project-protocol', '项目强制入口', '1.0.0')
        self._write_skill(self.candidate, 'new-platform-init', '车型初始化草稿', '1.3')
        self.rows = [
            {'编号': 'SKILL-PUBLIC', '类型': 'Skill', '能力': '强制项目策略', '等级': '必需',
             '触发': '所有研发任务', '来源': 'skills/project-protocol/SKILL.md', '版本': '1.0.0',
             '安装状态': '项目包已提供', '替代': '人工执行协议等效流程', '权限': '项目规则阅读', '安装提醒': '必需'},
            {'编号': 'SKILL-NEW-VEHICLE-INIT', '类型': 'Skill', '能力': '车型初始化候选', '等级': '按任务必需',
             '触发': ['新车型', '车型初始化'], '来源': 'skills/new-platform-init/SKILL.md', '版本': '1.3',
             '安装状态': '项目内草稿，未准入', '替代': '只读调查', '权限': '仅元数据显示', '安装提醒': '待批准',
             '执行准入': {'状态': '待审核', '批准SHA256': '', '批准人': '', '批准依据': '', '允许工具': []}},
        ]
        self._write_catalog()

    def _write_skill(self, path, name, description, version):
        """创建只有前置元数据和私有正文标记的隔离Skill。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\nname: {name}\ndescription: {description}\nversion: {version}\n---\nPRIVATE-BODY-{name}\n',
                        encoding='utf-8')

    def _write_catalog(self):
        """写入测试专用能力目录，不改变真实审批清单。"""
        path = self.public / 'docs/07_环境与接手/能力与依赖清单.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'版本': '1.0.0', '清单': self.rows}, ensure_ascii=False), encoding='utf-8')

    def test_mandatory_policy_is_visible_but_never_grants_tool_execution(self):
        """强制策略Skill与自动工具执行权限严格分离。"""
        catalog = discover_skills(self.public, '一般调查', include_unmatched=True)
        item = next(row for row in catalog['skills'] if row['id'] == 'project-protocol')
        self.assertEqual(item['status'], 'mandatory_policy')
        self.assertTrue(item['admitted'])
        self.assertFalse(item['execution_permission'])

    def test_candidate_metadata_is_visible_but_private_body_is_not_returned(self):
        """未准入Skill可看名称、摘要和SHA；目录结果不带手册正文或执行权限。"""
        catalog = discover_skills(self.public, 'EXAMPLE_MODEL新车型初始化', include_unmatched=False)
        item = next(row for row in catalog['skills'] if row['id'] == 'new-platform-init')
        self.assertEqual(item['status'], 'candidate')
        self.assertFalse(item['admitted'])
        self.assertFalse(item['execution_permission'])
        self.assertEqual(item['version'], '1.3')
        self.assertEqual(item['sha256'], hashlib.sha256(self.candidate.read_bytes()).hexdigest())
        self.assertNotIn('PRIVATE-BODY', json.dumps(catalog))

    def test_approved_record_requires_exact_digest_and_scope(self):
        """批准状态只在SHA精确匹配和工具范围格式有效时成立，仍不代表运行器已启用。"""
        digest = hashlib.sha256(self.candidate.read_bytes()).hexdigest()
        self.rows[1]['执行准入'] = {'状态': '通过', '批准SHA256': digest, '批准人': 'fixture',
                                  '批准依据': 'offline fixture', '允许工具': ['read_file']}
        self._write_catalog()
        item = next(row for row in discover_skills(self.public, '新车型')['skills']
                    if row['id'] == 'new-platform-init')
        self.assertEqual(item['status'], 'admitted')
        self.assertTrue(item['admitted'])
        self.assertFalse(item['execution_permission'])
        self.assertIn('尚未认证', item['reason'])
        self.candidate.write_text(self.candidate.read_text(encoding='utf-8') + 'changed\n', encoding='utf-8')
        stale = next(row for row in discover_skills(self.public, '新车型')['skills']
                     if row['id'] == 'new-platform-init')
        self.assertEqual(stale['status'], 'stale')
        self.assertFalse(stale['admitted'])

    def test_frontmatter_version_mismatch_blocks_even_valid_digest_approval(self):
        """批准指纹匹配仍不能掩盖Skill声明版本与清单版本不一致。"""
        digest = hashlib.sha256(self.candidate.read_bytes()).hexdigest()
        self.rows[1]['执行准入'] = {'状态': '通过', '批准SHA256': digest, '批准人': 'fixture',
                                  '批准依据': 'offline fixture', '允许工具': ['read_file']}
        self.candidate.write_text('---\nname: new-platform-init\ndescription: mismatch\nversion: 9.9\n---\nbody',
                                  encoding='utf-8')
        self.rows[1]['执行准入']['批准SHA256'] = hashlib.sha256(self.candidate.read_bytes()).hexdigest()
        self._write_catalog()
        item = next(row for row in discover_skills(self.public, '新车型')['skills']
                    if row['id'] == 'new-platform-init')
        self.assertEqual(item['status'], 'version_mismatch')
        self.assertFalse(item['admitted'])
        self.assertFalse(item['execution_permission'])

    def test_conditional_approval_remains_closed_until_reviewed(self):
        """附条件通过不自动转成可执行准入；条件记录可见且执行权仍关闭。"""
        digest = hashlib.sha256(self.candidate.read_bytes()).hexdigest()
        self.rows[1]['执行准入'] = {'状态': '附条件通过', '批准SHA256': digest, '批准人': 'fixture',
                                  '批准依据': 'offline fixture', '允许工具': ['read_file'],
                                  '条件': ['只读试运行']}
        self._write_catalog()
        item = next(row for row in discover_skills(self.public, '新车型')['skills']
                    if row['id'] == 'new-platform-init')
        self.assertEqual(item['status'], 'conditional')
        self.assertFalse(item['admitted'])
        self.assertFalse(item['execution_permission'])
        self.assertEqual(item['conditions'], ['只读试运行'])

    def test_unregistered_skill_is_candidate_not_silently_admitted(self):
        """目录中出现但能力清单没有登记的Skill显式标记未注册。"""
        extra = self.skill_dir / 'unregistered-skill' / 'SKILL.md'
        self._write_skill(extra, 'unregistered-skill', '测试候选', '0.1')
        catalog = discover_skills(self.public, '', include_unmatched=True)
        item = next(row for row in catalog['skills'] if row['id'] == 'unregistered-skill')
        self.assertEqual(item['status'], 'unregistered')
        self.assertFalse(item['execution_permission'])

    def test_invalid_frontmatter_and_duplicate_registry_ids_fail_closed(self):
        """非法元数据和重复Skill编号不会生成可准入结果。"""
        bad = self.skill_dir / 'bad-skill' / 'SKILL.md'
        bad.parent.mkdir(parents=True)
        bad.write_text('---\nname: ../escape\ndescription: invalid\n---\n', encoding='utf-8')
        self.rows.append(dict(self.rows[1]))
        self._write_catalog()
        catalog = discover_skills(self.public, '', include_unmatched=True)
        self.assertTrue(catalog['errors'])
        self.assertTrue(all(not row['execution_permission'] for row in catalog['skills']))
        self.assertIn('重复', catalog['errors'][0])
        self.rows.pop()
        self._write_catalog()
        bad_row = next(row for row in discover_skills(self.public, '', include_unmatched=True)['skills']
                       if row['path'] == 'skills/bad-skill/SKILL.md')
        self.assertEqual(bad_row['status'], 'unavailable')
        self.assertFalse(bad_row['execution_permission'])

    def test_missing_registered_file_remains_visible_as_blocked(self):
        """能力清单引用的Skill文件缺失时保留条目并报告缺口。"""
        self.candidate.unlink()
        item = next(row for row in discover_skills(self.public, '新车型')['skills']
                    if row['path'] == 'skills/new-platform-init/SKILL.md')
        self.assertEqual(item['status'], 'unavailable')
        self.assertFalse(item['execution_permission'])
        self.assertIn('不存在', item['reason'])


    def test_repository_prefixed_registration_matches_mandatory_skill(self):
        """能力清单已有的仓库前缀路径应识别为同一份强制手册。"""
        self.rows[0]['来源'] = 'Public Studio/skills/project-protocol/SKILL.md'
        self._write_catalog()
        catalog = discover_skills(self.public)
        matches = [row for row in catalog['skills'] if row['id'] == 'project-protocol']
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['status'], 'mandatory_policy')
        self.assertFalse(catalog['errors'])

    def test_equivalent_workflow_references_are_not_treated_as_files(self):
        """清单中的等效流程可展示，但不能当成不存在的SKILL文件或授予权限。"""
        self.rows.append({'编号': 'SKILL-CODE', '类型': 'Skill', '能力': '代码调查',
                          '等级': '按任务必需', '触发': '代码', '来源': '项目内代码/验证/禁止规范',
                          '版本': '1.0.0'})
        self._write_catalog()
        catalog = discover_skills(self.public)
        item = next(row for row in catalog['skills'] if row['registration_id'] == 'SKILL-CODE')
        self.assertEqual(item['status'], 'reference_only')
        self.assertFalse(item['admitted'])
        self.assertFalse(item['execution_permission'])
        self.assertFalse(catalog['errors'])

    def test_duplicate_normalized_sources_invalidate_catalog(self):
        """不同编号指向同一路径及其仓库前缀别名时，不允许后写入的记录覆盖。"""
        duplicate = dict(self.rows[1], 编号='SKILL-DUPLICATE', 来源='Public Studio/' + self.rows[1]['来源'])
        self.rows.append(duplicate)
        self._write_catalog()
        catalog = discover_skills(self.public)
        self.assertTrue(catalog['errors'])
        self.assertIn('重复', catalog['errors'][0])
        self.assertTrue(all(not row['admitted'] for row in catalog['skills']))

    def test_duplicate_frontmatter_keys_are_rejected(self):
        """重复名称字段不能以最后一项覆盖先前字段，避免元数据歧义。"""
        self.candidate.write_text('---\nname: injected\nname: new-platform-init\ndescription: sample\n---\nbody',
                                  encoding='utf-8')
        item = next(row for row in discover_skills(self.public)['skills']
                    if row['path'] == self.rows[1]['来源'])
        self.assertEqual(item['status'], 'unavailable')
        self.assertIn('重复', item['reason'])

    def test_escape_source_invalidates_catalog_without_reading_outside(self):
        """能力清单不能引用skills目录之外的手册。"""
        self.rows[1]['来源'] = '../outside/SKILL.md'
        self._write_catalog()
        catalog = discover_skills(self.public)
        self.assertTrue(catalog['errors'])
        self.assertTrue(all(not row['admitted'] for row in catalog['skills']))

    def test_duplicate_json_fields_are_not_silently_accepted(self):
        """重复JSON字段造成的审批歧义必须使整个清单保持关闭。"""
        path = self.public / 'docs/07_环境与接手/能力与依赖清单.json'
        path.write_text('{"版本":"1.0.0","清单":[],"清单":[]}', encoding='utf-8')
        catalog = discover_skills(self.public)
        self.assertTrue(catalog['errors'])
        self.assertIn('重复', catalog['errors'][0])

    def test_oversized_skill_is_reported_unavailable(self):
        """超大手册仍显示明确失败原因，不注入原文或取得准入。"""
        self.candidate.write_bytes(b'x' * 512_001)
        item = next(row for row in discover_skills(self.public)['skills']
                    if row['path'] == self.rows[1]['来源'])
        self.assertEqual(item['status'], 'unavailable')
        self.assertIn('超过', item['reason'])

    def test_skill_name_must_match_directory(self):
        """目录与手册名称不一致时拒绝混用另一份Skill的登记信息。"""
        self._write_skill(self.candidate, 'another-skill', 'name mismatch', '1.3')
        item = next(row for row in discover_skills(self.public)['skills']
                    if row['path'] == self.rows[1]['来源'])
        self.assertEqual(item['status'], 'unavailable')
        self.assertFalse(item['admitted'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
