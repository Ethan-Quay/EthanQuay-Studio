"""当前工程DLL加载、源码绑定及401/6F3观测输入，不使用另一工程DLL。

AI协作草稿，责任工程师待确认。复用原Studio导出/调试接口，明确保留
未录硬件生产者、原始字段和实车等价性的限制。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/current_runtime.py
from collections import Counter
import ctypes as C
import json
import math
import os
from pathlib import Path

from current_build import CONTRACT, sha
from project_context import workspace, state_dir, bounded


STATE_FIELDS = ['CarModSts1', 'PowerModeState', 'VehicleSpeedVaild', 'GearE2e', 'VehicleSpeedE2e',
                'PASWorkSta', 'VehMtnSt', 'AVMMonrSysSts', 'SceneModSeld', 'TankTurnModSts',
                'TrlrPrsnt', 'TwbrLockdPosnSts', 'FullElecTwbrPosn', 'VmmEgyLevel', 'VmmPowerLevel',
                'SuspFailr', 'CarConfigParams_isValid', 'CarConfig_VehType', 'TyreConfig',
                'Apa_Sts_From_ADS', 'Rpa_Sts_From_ADS']
MODES = ['Car_Vehicle_Type', 'App_SnsThresMode', 'BSW_SnsThresMode', 'APP_WaveMode',
         'Sns_WaveMode', 'Car_SusHei_Lvl']


def active_build(repo=None, *, verify_sources=True, expected_build=None):
    """核对活动或显式绑定的宿主清单、源码快照和DLL指纹。"""
    if repo is None:
        if expected_build is not None:
            repo = expected_build.get('repo')
        else:
            repo = os.environ.get('PUBLIC_SIM_REPO') or None
    repo = workspace(repo)
    from sim_runtime import home
    app = home()
    builds = (state_dir(repo) / 'current-host/builds').resolve()
    if expected_build is None:
        active = json.loads((state_dir(repo) / 'current-host/active.json').read_text(encoding='utf-8'))
        output = Path(active['output']).resolve()
        expected_manifest_sha256 = active['manifest_sha256']
    else:
        manifest_path = Path(expected_build['manifest_path']).resolve(strict=True)
        output = manifest_path.parent
        expected_manifest_sha256 = expected_build['manifest_sha256']
        if manifest_path.name != 'manifest.json':
            raise ValueError('源码调试绑定的宿主清单路径无效')
    if not output.is_relative_to(builds):
        raise ValueError('当前宿主产物目录越界')
    path = output / 'manifest.json'
    if sha(path) != expected_manifest_sha256:
        raise ValueError('宿主清单指纹不一致，请重新构建或重启源码调试')
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if expected_build is not None:
        if Path(expected_build.get('repo', '')).resolve() != Path(repo).resolve():
            raise ValueError('源码调试构建绑定不属于当前工程')
        if Path(manifest.get('repo', '')).resolve() != Path(repo).resolve():
            raise ValueError('源码调试宿主清单记录的工程路径不一致')
    if manifest.get('contract') != CONTRACT or manifest.get('build_exit_code') != 0:
        raise ValueError('当前工程宿主构建未成功或输入契约不符')
    dll = output / 'PUBLIC_TARGET_HostSim_v2.dll'
    if sha(dll) != manifest['dll_sha256']:
        raise ValueError('当前DLL指纹变化，请重建')
    if expected_build is not None:
        expected_dll_path = Path(expected_build['dll_path']).resolve(strict=True)
        if (expected_dll_path != dll.resolve() or
                expected_build.get('dll_sha256') != manifest['dll_sha256'] or
                expected_build.get('source_digest') != manifest.get('source_digest')):
            raise ValueError('源码调试绑定的DLL或源码清单已变化')
    for name, digest in manifest['host_files'].items():
        if sha(bounded(app, name)) != digest:
            raise ValueError('宿主接口变化，请重建：' + name)
    if verify_sources:
        for row in manifest['files']:
            if sha(bounded(repo, row['source'])) != row['input_sha256']:
                raise ValueError('当前源码变化，请重建：' + row['source'])
            if sha(bounded(Path(manifest['snapshot']), row['source'])) != row['compile_sha256']:
                raise ValueError('编译快照变化，请重建：' + row['source'])
    return dll, manifest


def current_host_class():
    """延迟取得原Studio只读导出接口，避免模块导入时加载DLL或循环导入。"""
    from replay_v2 import HostV2 as Base

    class CurrentHost(Base):
        """实际当前DLL，复用原表格/轨迹方法，输入采用当前401+6F3契约。"""

        current_project = True

        def __init__(self, profile, printf_path=None):
            """加载经过指纹验证的当前DLL，独立进程冷启动，保留覆盖限制。"""
            from native_symbols import load_catalog
            expected_text = os.environ.pop('PUBLIC_SIM_EXPECTED_BUILD', '')
            expected_build = json.loads(expected_text) if expected_text else None
            self.path, self.manifest = active_build(expected_build=expected_build)
            self.native_catalog = load_catalog(self.path.parent)
            from sim_runtime import verification_mode
            if verification_mode() != 'live':
                raise ValueError('当前工程运行要求live源码绑定；未提供冻结版本运行，不静默忽略核验选择')
            self.verification = 'live'
            self.diagnostic_reads = Counter()
            self.dll = C.CDLL(str(self.path))
            if expected_build and sha(self.path) != expected_build['dll_sha256']:
                raise ValueError('源码调试期间DLL文件指纹变化，拒绝继续初始化')
            self.printf_path = None
            self.profile = profile
            self.vehicle_time = self.state_time = None
            self.skipped_ticks = 0
            self.observed_modes = None
            self.pending_modes = None
            signatures = {
                'HostV2_Init': [C.c_int],
                'HostV2_SetOdo': [C.POINTER(C.c_float), C.c_int],
                'HostV2_SetVehicleSnapshot': [C.POINTER(C.c_double), C.c_int, C.c_uint32],
                'HostV2_SetRaw': [C.c_int, C.c_int, C.POINTER(C.c_uint32), C.c_int, C.c_uint32],
                'HostV2_Tick': [C.c_uint32, C.POINTER(C.c_uint8), C.c_int],
                'HostV2_ReadVehicle': [C.POINTER(C.c_double), C.c_int],
                'HostV2_ReadSchema': [C.c_int, C.c_int, C.c_int, C.POINTER(C.c_double), C.c_int],
                'HostV2_ReadTracking': [C.c_int, C.c_int, C.POINTER(C.c_double), C.c_int],
                'HostCurrent_Set401': [C.POINTER(C.c_uint32), C.c_int, C.c_uint32],
                'HostCurrent_SetDiag': [C.POINTER(C.c_uint32), C.c_int, C.c_uint32],
                'HostCurrent_SetModes': [C.c_int] * 6,
                'HostCurrent_SetNfd': [C.c_int] * 3, 'HostCurrent_SetNoise': [C.c_int] * 2,
                'HostCurrent_ReadModes': [C.POINTER(C.c_int), C.c_int],
                'HostCurrent_ReadStatus': [C.POINTER(C.c_uint32), C.c_int],
                'HostCurrent_ReadDiagnostics': [C.POINTER(C.c_int), C.c_int],
                'HostV2_SetPrintfLog': [C.c_wchar_p], 'HostV2_ClosePrintfLog': [],
                'HostV2_SetPrintfTime': [C.c_uint32],
            }
            for name, args in signatures.items():
                method = getattr(self.dll, name)
                method.argtypes, method.restype = args, C.c_int
            if printf_path:
                self.start_printf(printf_path)
            self.check(self.dll.HostV2_Init(int(profile == 'controlled')))

        def diagnostic_snapshot(self, decoded, time_ms):
            """恢复402实际Master/SPI错误观测，缺帧时C边界保持未知故障。"""
            names = ['Uss_Error_Master0_ErrFlag','Uss_Error_Master1_ErrFlag',
                     'Master0_SPITimeoutFlg','Master1_SPITimeoutFlg'] + [
                     'Uss_Error_' + name + '_eErrFlag' for name in
                     ['FLS','FLC','FML','FMR','FRC','FRS','RLS','RLC','RML','RMR','RRC','RRS']]
            values = [int(decoded[name]) for name in names]
            self.check(self.dll.HostCurrent_SetDiag((C.c_uint32 * len(values))(*values), len(values), int(time_ms)))

        def state_snapshot(self, decoded, time_ms):
            """发送401已记录的控制及有效性，不用输出探头状态倒灌输入。"""
            values = [int(decoded[name]) for name in STATE_FIELDS]
            self.check(self.dll.HostCurrent_Set401((C.c_uint32 * len(values))(*values), len(values), int(time_ms)))
            self.state_time = int(time_ms)
            if self.pending_modes is not None:
                self.check(self.dll.HostCurrent_SetModes(*self.pending_modes))
                self.pending_modes = None

        def vehicle_snapshot(self, decoded, time_ms):
            """恢复当前0.01km/h车速、公共车型和独立模式，保留各自语义。"""
            from replay_inputs import snapshot_values
            values = snapshot_values(decoded)
            modes = [int(decoded[name]) for name in MODES]
            if self.state_time is None:
                self.pending_modes = modes
            else:
                self.check(self.dll.HostCurrent_SetModes(*modes))
            self.check(self.dll.HostV2_SetVehicleSnapshot((C.c_double * 11)(*values), 11, int(time_ms)))
            self.vehicle_time = int(time_ms)
            self.observed_modes = dict(zip(MODES, modes))
            sensors = ['FLS','FL','FML','FMR','FR','FRS','RLS','RL','RML','RMR','RR','RRS']
            noise = [n + '_Sns_NoiseFlag' for n in sensors] + ['FrontSysAreaNoiseFlag','RearSysAreaNoiseFlag',
                     'FrontPDC_AreaNoiseFlag','RearPDC_AreaNoiseFlag','FrontLeft_AreaNoiseFlag',
                     'RearLeft_AreaNoiseFlag','FrontRight_AreaNoiseFlag','RearRight_AreaNoiseFlag']
            for index, name in enumerate(noise):
                self.check(self.dll.HostCurrent_SetNoise(index, int(decoded[name])))

        def ready(self, time_ms):
            """未到达或超过200ms输入不执行算法，保留跳过次数用于报告覆盖缺口。"""
            ready = all(stamp is not None and 0 <= time_ms - stamp <= 200
                        for stamp in (self.vehicle_time, self.state_time))
            if not ready:
                self.skipped_ticks += 1
            return ready

        def raw(self, g, c, values, time_ms):
            """写公开NFD及真实RawSns；保留2047截断语义，不填造正常值。"""
            self.check(self.dll.HostCurrent_SetNfd(g * 6 + c, int(values[39]), int(values[40])))
            super().raw(g, c, values, time_ms)

        def modes(self):
            """读回真实RTE及PDC消费值，不用记录值冒充算法已消费。"""
            values = (C.c_int * 6)()
            self.check(self.dll.HostCurrent_ReadModes(values, 6))
            return list(values)

        def status(self):
            """读取实际车型及调度次数，供测试与结果绑定。"""
            values = (C.c_uint32 * 5)()
            self.check(self.dll.HostCurrent_ReadStatus(values, 5))
            return dict(zip(('vehicle', 'initialized_vehicle', 'reconfigured', 'ticks10', 'ticks20'), values))

    return CurrentHost


class CurrentWaveInputs:
    """观察当前已录模式，兼容原导出接口；不套用Novosns V1标记或伪称同代次。"""

    def __init__(self, *, require=False, preflight=None):
        """建立独立观测状态，生产代次尚未记录，不宣称实车等价。"""
        if require:
            raise ValueError('当前录制没有硬件生产代次，无法启用同代次模式验收；可使用当前RTE观测回放')
        self.require = require
        self.counters = Counter()
        self.last = {}

    def vehicle(self, payload, time_ms):
        """记录6F3到达次数；真实解码和RTE写入由CurrentHost负责。"""
        self.counters['vehicle_frames'] += 1

    def raw(self, payload, time_ms, sensor):
        """记录探头帧覆盖，不由旧保留位推断模式有效。"""
        self.counters['raw_frames'] += 1

    def before_tick(self, time_ms, host):
        """使用当前Host已应用模式，无第二次写入，不覆盖四种模式的合法差异。"""
        self.last = host.observed_modes or {}

    def after_tick(self, time_ms, host):
        """返回可见模式值，valid仅表示已录字段可读，不证明硬件同代次。"""
        self.counters['ticks'] += 1
        observed = host.modes()
        return {'wave.valid': int(bool(self.last)), 'wave.recorded_mode': self.last.get('APP_WaveMode'),
                'wave.rte_mode': observed[2], 'wave.pdc_mode': observed[5],
                'wave.actual_operating_mode': self.last.get('Sns_WaveMode'),
                'wave.selection_review_required': 1}

    def summary(self):
        """输出当前模式覆盖与代次限制，不将字段存在提升为实车验收。"""
        return {'contract': CONTRACT, 'source': 'recorded_current_6F3_RTE',
                'counters': dict(self.counters), 'input_mode_coverage_complete': False,
                'vehicle_fidelity_accepted': False,
                'boundary': '四种模式独立恢复；APP/BSW允许不同；未录硬件执行代次、完整原始字段'}
