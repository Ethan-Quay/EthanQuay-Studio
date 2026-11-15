"""Version bump, single accepted entry, portable launcher and retained history."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_release_management.py
from pathlib import Path
import hashlib,json,os,shutil,subprocess,tempfile,unittest
from release_management import version_tuple,assert_version_advance,record_candidate,publish_latest,resolve_latest,digest
ROOT=Path(__file__).resolve().parents[1]

class ReleaseManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='nvs_release_')
        self.root=Path(self.temp.name)/"中文 工程 (one)'";self.root.mkdir()
        shutil.copyfile(ROOT/'启动仿真GUI.bat',self.root/'启动仿真GUI.bat')
    def tearDown(self):self.temp.cleanup()
    def package(self,version,label=None):
        folder=self.root/'release'/(label or ('V'+version))/'EthanQuay_ETHANQUAY_PublicTarget_Studio';folder.mkdir(parents=True)
        exe=folder/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe';exe.write_bytes(('fixture executable '+version).encode())
        (folder/'发行版本.json').write_text(json.dumps({'version':version,'exe_sha256':digest(exe),'tool_source_files':[]}),encoding='utf-8')
        return folder
    def acceptance(self,folder,passed=True,version=None,hash_value=None):
        meta=json.loads((folder/'发行版本.json').read_text(encoding='utf-8'))
        receipt=folder/'acceptance.json';receipt.write_text(json.dumps({'passed':passed,'version':version or meta['version'],'exe_sha256':hash_value or meta['exe_sha256']}),encoding='utf-8')
        return receipt
    def publish(self,version):
        folder=self.package(version);publish_latest(self.root,folder,self.acceptance(folder));return folder
    def launch_resolve(self,folder=None):
        return subprocess.run([os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str((folder or self.root)/'启动仿真GUI.bat')],
            env={**os.environ,'PUBLIC_STUDIO_RESOLVE_ONLY':'1'},capture_output=True,timeout=30)
    def test_version_validation_and_windows_bounds(self):
        self.assertEqual(version_tuple('2.4.20'),(2,4,20))
        for value in ['2.4','2.4.19-search','02.4.20','2.4.-1','2.4.65536',None]:
            with self.assertRaises(ValueError):version_tuple(value)
    def test_same_or_lower_release_number_is_rejected(self):
        self.publish('2.4.19')
        for value in ['2.4.19','2.4.18','2.3.99']:
            with self.assertRaises(ValueError):assert_version_advance(self.root,value)
        assert_version_advance(self.root,'2.4.20')
    def test_candidate_never_changes_accepted_entry(self):
        old=self.publish('2.4.19');before=(self.root/'release/latest_package.json').read_bytes()
        candidate=self.package('2.4.20');record_candidate(self.root,candidate)
        self.assertEqual((self.root/'release/latest_package.json').read_bytes(),before)
        self.assertEqual(resolve_latest(self.root),old/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe')
    def test_failed_wrong_version_and_wrong_exe_acceptance_cannot_publish(self):
        self.publish('2.4.19');new=self.package('2.4.20');before=(self.root/'release/latest_package.json').read_bytes()
        for kwargs in [{'passed':False},{'version':'2.4.19'},{'hash_value':'0'*64}]:
            with self.assertRaises(ValueError):publish_latest(self.root,new,self.acceptance(new,**kwargs))
            self.assertEqual((self.root/'release/latest_package.json').read_bytes(),before)
    def test_publishing_switches_one_pointer_and_preserves_old_exe(self):
        old=self.publish('2.4.19');before=digest(old/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe')
        new=self.package('2.4.20');record_candidate(self.root,new);publish_latest(self.root,new,self.acceptance(new))
        self.assertEqual(resolve_latest(self.root),new/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe')
        self.assertEqual(digest(old/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe'),before)
        self.assertFalse((self.root/'release/candidate_package.json').exists())
    def test_relative_index_survives_directory_move(self):
        self.publish('2.4.20');moved=self.root.parent/'搬移 目录';self.root.rename(moved);self.root=moved
        self.assertEqual(resolve_latest(self.root),self.root/'release/V2.4.20/EthanQuay_ETHANQUAY_PublicTarget_Studio/EthanQuay_ETHANQUAY_PublicTarget_Studio.exe')
        result=self.launch_resolve();self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn(str(resolve_latest(self.root)),result.stdout.decode('utf-8'))
    def test_launcher_reads_updated_pointer_without_rewriting_script(self):
        self.publish('2.4.19');script_before=(self.root/'启动仿真GUI.bat').read_bytes()
        self.publish('2.4.20');result=self.launch_resolve()
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn('V2.4.20',result.stdout.decode('utf-8'))
        self.assertEqual((self.root/'启动仿真GUI.bat').read_bytes(),script_before)
    def test_launcher_rejects_unverified_missing_or_modified_exe(self):
        folder=self.publish('2.4.20');index=self.root/'release/latest_package.json';saved=index.read_bytes()
        data=json.loads(saved);data['verified']=False;index.write_text(json.dumps(data),encoding='utf-8')
        self.assertNotEqual(self.launch_resolve().returncode,0)
        index.write_bytes(saved);(folder/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe').write_bytes(b'tampered')
        self.assertNotEqual(self.launch_resolve().returncode,0)
        (folder/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe').unlink()
        self.assertNotEqual(self.launch_resolve().returncode,0)
    def test_publish_and_launcher_reject_path_escape(self):
        outside=self.root.parent/'outside';outside.mkdir();(outside/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe').write_bytes(b'outside')
        (outside/'发行版本.json').write_text(json.dumps({'version':'2.4.20','exe_sha256':digest(outside/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe')}),encoding='utf-8')
        with self.assertRaises(ValueError):record_candidate(self.root,outside)
        (self.root/'release').mkdir()
        (self.root/'release/latest_package.json').write_text(json.dumps({'version':'2.4.20','verified':True,'relative_directory':'../../outside','exe_sha256':digest(outside/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe')}),encoding='utf-8')
        self.assertNotEqual(self.launch_resolve().returncode,0)
    def test_portable_package_and_engine_have_same_unversioned_entry(self):
        app=self.publish('2.4.20')
        for folder in [app,app/'engine']:
            folder.mkdir(exist_ok=True);shutil.copyfile(ROOT/'启动仿真GUI.bat',folder/'启动仿真GUI.bat')
            result=self.launch_resolve(folder);self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn(str(app/'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe'),result.stdout.decode('utf-8'))
    def test_active_workspace_has_no_version_named_gui_launcher(self):
        self.assertEqual(list(ROOT.glob('启动V*.bat')),[])
        script=(ROOT/'启动仿真GUI.bat').read_text(encoding='ascii')
        self.assertIn('latest_package.json',script);self.assertNotIn('20261020_',script);self.assertNotIn('2.4.19',script)
    def test_packager_records_candidate_not_active_pointer(self):
        import inspect,build_gui_exe
        source=inspect.getsource(build_gui_exe.build_package)
        self.assertIn('assert_version_advance',source);self.assertIn('record_candidate(release_root, app)',source)
        self.assertNotIn("ROOT/'release/latest_package.json'",source)

if __name__=='__main__':unittest.main()
