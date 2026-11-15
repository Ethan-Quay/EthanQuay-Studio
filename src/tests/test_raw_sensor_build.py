# -*- coding: utf-8 -*-
"""RawSns全目录构建/新增删减门禁；临时合成仓库，不修改正式源码。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_raw_sensor_build.py
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from build_v2 import (RAW_SENSOR_DIRECTORY, RAW_SENSOR_DEPENDENCIES,
                      RAW_SENSOR_REQUIRED_FILES, collect_sources, raw_sensor_inventory)
from snapshot_verify import verify_local, verify_raw_sensor_coverage


class RawSensorBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / '合成正式源码'
        self.module = self.repo / 'ASWC/UssModule'
        self.directory = self.module / RAW_SENSOR_DIRECTORY
        self.directory.mkdir(parents=True)
        for name in RAW_SENSOR_REQUIRED_FILES:
            (self.directory / name).write_text('/* synthetic fixture */\n', encoding='utf-8')
        for relative in RAW_SENSOR_DEPENDENCIES:
            path = self.module / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('/* synthetic adapter */\n', encoding='utf-8')

    def inventory(self):
        return raw_sensor_inventory(self.module)

    def manifest(self):
        inventory = self.inventory()
        paths = inventory['c_sources'] + inventory['header_files'] + inventory['dependency_sources']
        return {'repo': str(self.repo), 'raw_sensor_build': inventory,
                'sources': inventory['c_sources'] + inventory['dependency_sources'],
                'files': [{'relative': relative} for relative in paths]}

    def complete_fixture(self):
        manifest = self.manifest()
        tool = self.root / '仿真工具'
        output = tool / 'build/v2'
        output.mkdir(parents=True)
        dll = output / 'PUBLIC_TARGET_HostSim_v2.dll'
        dll.write_bytes(b'synthetic dll, never executed')
        builder = tool / 'build_v2.py'
        builder.write_text('# synthetic builder', encoding='utf-8')
        snapshot = tool / 'build/current_source' / ('1' * 16)
        for row in manifest['files']:
            source = self.module / row['relative']
            data = source.read_bytes()
            target = snapshot / row['relative']
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            row.update(source=str(source), input_sha256=hashlib.sha256(data).hexdigest(),
                       compile_sha256=hashlib.sha256(data).hexdigest())
        manifest.update(build_exit_code=0, dll_sha256=hashlib.sha256(dll.read_bytes()).hexdigest(),
                        source_digest='1' * 64, snapshot=str(snapshot), host_files=[],
                        build_script_sha256=hashlib.sha256(builder.read_bytes()).hexdigest())
        (output / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        return tool, manifest

    def test_original_directory_has_two_c_three_h_and_real_adapter(self):
        inventory = self.inventory()
        self.assertEqual(len(inventory['c_sources']), 2)
        self.assertEqual(len(inventory['header_files']), 3)
        self.assertEqual(inventory['dependency_sources'], list(RAW_SENSOR_DEPENDENCIES))

    def test_new_nested_c_and_h_are_discovered_and_sorted(self):
        nested = self.directory / 'new folder'
        nested.mkdir()
        for name in ('Added.C', 'added.H', 'ignored.txt'):
            (nested / name).write_text('/* fixture */', encoding='utf-8')
        inventory = self.inventory()
        self.assertEqual(len(inventory['c_sources']), 3)
        self.assertEqual(len(inventory['header_files']), 4)
        self.assertTrue(any(name.endswith('new folder/Added.C') for name in inventory['c_sources']))
        self.assertFalse(any('ignored' in name for value in inventory.values() if isinstance(value, list) for name in value))
        self.assertEqual(inventory, self.inventory())

    def test_each_missing_required_file_fails_explicitly(self):
        for name in RAW_SENSOR_REQUIRED_FILES:
            with self.subTest(name=name):
                path = self.directory / name
                data = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(FileNotFoundError, name):
                    self.inventory()
                path.write_bytes(data)

    def test_missing_adapter_is_not_replaced_by_a_stub(self):
        path = self.module / RAW_SENSOR_DEPENDENCIES[0]
        path.unlink()
        with self.assertRaisesRegex(FileNotFoundError, 'adapt_rawsns.c'):
            self.inventory()

    def test_collect_sources_keeps_formal_modules_and_deduplicates(self):
        raw = RAW_SENSOR_DIRECTORY + '/SnsRawData_Prg.c'
        dece = 'Modules/algo/cep/example.c'
        (self.module / 'CddPUBLIC_TARGET_Makefile.mak').write_text(
            'DECE_MODULE_FILES := $(CC_FILE_ROOT)/ASWC/UssModule/' + dece + ' \\\n'
            ' $(CC_FILE_ROOT)/ASWC/UssModule/' + raw + '\n', encoding='utf-8')
        with patch('build_v2.legacy.module_sources', return_value=['pdc.c', 'sdw.c', raw]):
            sources, inventory = collect_sources(self.module)
        self.assertEqual(sources.count(raw), 1)
        self.assertIn(dece, sources)
        self.assertIn('pdc.c', sources)
        self.assertIn('sdw.c', sources)
        self.assertTrue(set(inventory['c_sources'] + inventory['dependency_sources']).issubset(sources))
        self.assertEqual(len(sources), len(set(sources)))

    def test_frozen_coverage_does_not_require_external_repository(self):
        manifest = self.manifest()
        manifest['repo'] = str(self.root / 'not installed')
        verify_raw_sensor_coverage(manifest, 'frozen')

    def test_missing_compiled_c_is_rejected_even_in_frozen_mode(self):
        manifest = self.manifest()
        manifest['sources'].remove(manifest['raw_sensor_build']['c_sources'][0])
        with self.assertRaisesRegex(ValueError, '编译覆盖'):
            verify_raw_sensor_coverage(manifest, 'frozen')

    def test_all_required_files_must_be_present_in_coverage(self):
        manifest = self.manifest()
        removed = RAW_SENSOR_DIRECTORY + '/SnsRawData_cfg.c'
        manifest['sources'].remove(removed)
        manifest['raw_sensor_build']['c_sources'].remove(removed)
        manifest['files'] = [row for row in manifest['files'] if row['relative'] != removed]
        with self.assertRaisesRegex(ValueError, '编译覆盖'):
            verify_raw_sensor_coverage(manifest, 'frozen')

    def test_missing_real_adapter_is_rejected(self):
        manifest = self.manifest()
        manifest['sources'].remove(RAW_SENSOR_DEPENDENCIES[0])
        with self.assertRaisesRegex(ValueError, '编译覆盖'):
            verify_raw_sensor_coverage(manifest, 'frozen')

    def test_new_c_requires_sync_before_live_replay(self):
        manifest = self.manifest()
        (self.directory / 'New.c').write_text('int added;', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '新增/删除'):
            verify_raw_sensor_coverage(manifest, 'live')
        verify_raw_sensor_coverage(manifest, 'frozen')

    def test_new_header_requires_sync_before_live_replay(self):
        manifest = self.manifest()
        (self.directory / 'New.h').write_text('#define ADDED 1', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '新增/删除'):
            verify_raw_sensor_coverage(manifest, 'live')

    def test_deleted_new_c_requires_sync(self):
        added = self.directory / 'Added.c'
        added.write_text('int added;', encoding='utf-8')
        manifest = self.manifest()
        added.unlink()
        with self.assertRaisesRegex(ValueError, '新增/删除'):
            verify_raw_sensor_coverage(manifest, 'live')

    def test_colleague_selected_repository_is_used(self):
        manifest = self.manifest()
        manifest['repo'] = str(self.root / 'original computer unavailable')
        verify_raw_sensor_coverage(manifest, 'live', self.repo)

    def test_modified_c_triggers_full_live_digest_gate(self):
        tool, manifest = self.complete_fixture()
        verify_local(tool, manifest, 'live')
        path = self.directory / 'SnsRawData_Prg.c'
        path.write_text('/* modified synthetic function */', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '正式源码变化'):
            verify_local(tool, manifest, 'live')
        verify_local(tool, manifest, 'frozen')

    def test_modified_header_triggers_full_live_digest_gate(self):
        tool, manifest = self.complete_fixture()
        (self.directory / 'SnsRawData_cfg.h').write_text('#define CHANGED 1', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '正式源码变化'):
            verify_local(tool, manifest, 'live')

    def test_snapshot_tampering_is_rejected_in_frozen_mode(self):
        tool, manifest = self.complete_fixture()
        path = Path(manifest['snapshot']) / RAW_SENSOR_DIRECTORY / 'SnsRawData_cfg.c'
        path.write_text('/* changed snapshot */', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '编译快照变化'):
            verify_local(tool, manifest, 'frozen')

    def test_host_no_longer_defines_formal_rawsns_symbols(self):
        text = (Path(__file__).resolve().parents[1] / 'src/host_api_v2.c').read_text(encoding='utf-8')
        self.assertNotIn('RawSnsRawDataType GstrSnsRawData[', text)
        self.assertNotIn('RawSnsRawDataType* RawSnsReadSnsRawdata(', text)
        self.assertNotIn('uint8 ReadRawSnsUpdateFlagCnt(', text)
        self.assertNotIn('void g_adiGetMsgUcl_vd(', text)
        self.assertIn('Ult_Device_PowerOn_Init();', text)
        self.assertIn('raw->enuPDCSnsWorkSts=RAW_SNS_STS_FAILED;', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
