> HostSim V2.4.25维护说明：当前入口是主上位机“09 板载录制/回灌”，不再启动独立GUI。
> 顶部录制条、Output热切换、单调时间/采样覆盖及只读SHORT_UPLOAD批读见主工程V2.4.25使用指南。
> 以下是迁入时保留的原工具文档，旧地址/入口/校验结论仅供追溯，不能作为当前固件配套或性能验收依据。

# PDC / DECE XCP 项目上位机

负责人：阙华庭（Ethan Quay）
状态：Demo台架监控与仿真回灌录制工具，不替代量产标定/诊断上位机。

## 1. 统一入口

项目只保留一个GUI入口：

```powershell
python tools/pdc_xcp_gui/pdc_xcp_gui.py
```

也可双击：

```text
tools/pdc_xcp_gui/启动PDC_XCP上位机.bat
```

`replay_capture_core.py`是GUI和命令行录制器共用的协议核心，`record_replay_asc.py`是无GUI录制/契约检查工具，不是第二套UI。

## 2. GUI功能

界面采用白色项目控制台布局，包含五个页面：

1. **PDC总览**：12路PDC最终输出；32个算法距离按原PublicTarget WinPDC空间顺序环绕车辆显示，前后各8个半环扇区、左右各8个纵向分区，每个分区独立着色；
2. **DECE监控**：0x200/0x201解码值与更新状态；
3. **原始探头**：0x6F4～0x6FF的12路原始回波、NFD、更新计数和错误字段；
4. **状态与标志位**：0x401、0x6F3、0x104的车辆/PDC/NFD/Noise状态；
5. **录制与回灌**：显示14个回灌必需ID及4个参考输出ID的读取和录制计数。

PDC距离色块规则：

- `Dis <= 30`：红色；
- `30 < Dis <= 70`：黄色；
- `70 < Dis < 150`：绿色；
- `Dis >= 150`：白色；
- 未读取或无效值：灰色。

## 3. XCP与A2L

默认网络参数：

- PC：`198.18.36.100:8888`
- MCU：`198.18.36.1:8888`
- XCP：UDP

默认A2L：

```text
Asr/01_AsrConfig/output/bin/TRICORE_TC39XX_01_AsrConfig_EXAMPLE_VARIANT_FORMAT.a2l
```

2026-10-05恢复PDC管理层后的增量链接使测量池地址发生变化；现已按最新MAP/ELF同步4个A2L版本，33个MEASUREMENT地址匹配33/33，其中录制相关池继续保留EXAMPLE_VARIANT的MATRIX_DIM。当前PDC_App_Sig_300_ecu0_0_pool地址为0x7000CF34、长度67。每次重新链接后必须重新核对并在地址变化时更新A2L，不能只看文件日期。

单次0x300链路探测：

```powershell
python tools/pdc_xcp_gui/pdc_xcp_gui.py --probe
```

启动前关闭原PublicTarget上位机或其他占用PC UDP 8888端口的程序。UDE应保持Running，不要用断点长期暂停MCU。

## 4. ASC回灌契约

原仿真入口：

```text
PUBLIC_TARGET_Python_Simulate/CAN_DataAnalysisAllHandle.py
```

仿真必需输入共14个ID：

- `0x6F3`：车辆、ODO、NFD及状态输入；
- `0x6F4～0x6FF`：12路原始探头Payload；
- `0x401`：PDC状态输入及20ms算法触发节拍。

录制顺序为**车辆/原始探头在前，0x401触发帧在后**，使原仿真代码在执行PDC任务前先获得本轮最新输入。`0x200/0x201/0x104/0x300`作为参考输出同步保存，但不能替代回灌输入。

ASC逐字节写入XCP发送池的原始Payload，不使用DBC解码值重新编码：

- 头格式与PublicTarget V1.6.7一致；
- 每帧声明DLC为64；
- 先写有效Payload，不足64字节补0；
- 再追加36个0，保持原PublicTarget ASC每行100个字节Token的兼容格式；
- XCP池前3字节管理头不写入CAN Payload，单独保存在`xcp_pool_integrity.csv`中；
- `capture_manifest.json`记录A2L、DBC、地址、长度、角色和周期，并在停止录制时写入各ID帧数、缺失ID和完整性状态。

2026-10-05 14:46录制的旧文件：

```text
<public-path>
```

仅包含458帧`0x300`，属于输出监控日志，不具备0x401、0x6F3和0x6F4～0x6FF，不能作为PDC算法回灌输入。必须使用本版本GUI并烧录包含新增发送池更新逻辑的固件重新录制。

## 5. 验证命令

A2L录制契约：

```powershell
cd tools/pdc_xcp_gui
python record_replay_asc.py --check-contract
```

自动测试：

```powershell
cd tools/pdc_xcp_gui
python -m unittest test_replay_capture_core.py test_pdc_xcp_gui.py
python -m py_compile pdc_xcp_gui.py replay_capture_core.py record_replay_asc.py
```

当前离线验证结论：

- 16项单元测试通过；
- GUI、核心录制器和命令行录制器语法检查通过；
- 生成的多报文ASC已由原仿真DLL处理10个20ms周期并生成PDC输出日志；
- 以上只证明格式和离线回灌链路，最终仍需台架重新录制真实14路输入并回灌验收。

## 6. 数据边界

- 工具只发送XCP `CONNECT`、`SET_MTA`和`UPLOAD`读取命令，不写MCU内存；
- 录制前严格检查A2L数组长度、池内ID、更新标志和更新计数；
- 当前RawSns接口不提供探头温度，固件按8位无效值`0xFF`记录，不伪造正常温度；
- 0x401中当前Demo未部署的RPA、轮胎和EXAMPLE_VARIANT车型配置按明确的未部署/无效契约编码；
- 物理单位、算法语义和整车效果仍以项目接口与台架/实车验证为准。

## 7. 旧实车ASC适配与离线验证

旧平台实车Log只有`0x6F3`和`0x6F4～0x6FF`可直接作为当前输入，旧`0x300`可能是8字节，且缺少当前仿真使用的`0x401`触发帧。使用以下工具生成原仿真程序可消费的输入ASC：

```powershell
python tools/pdc_xcp_gui/prepare_vehicle_replay_asc.py `
  "<public-path>" `
  --dbc "<public-path>\PUBLIC_TARGET\PUBLIC_MODEL_G\PUBLIC_MODEL_G_APP+Debug_Msg_V2.7.dbc" `
  --output "tools\pdc_xcp_gui\_validation_output\Log_20260413_091449_vehicle_replay.asc" `
  --manifest "tools\pdc_xcp_gui\_validation_output\Log_20260413_091449_vehicle_replay.manifest.json"
```

工具边界：

- `0x6F3`和`0x6F4～0x6FF`的64字节Payload按ID和顺序逐字节保留；
- 旧平台应用输出和短`0x300`不进入回灌输入；
- `0x401`为当前旧仿真程序需要的受控状态/20ms触发帧，不是实车原始报文；
- 受控假设、输入/DBC/输出哈希及帧数写入manifest；
- 当前源码`VMM_USG_MODE_DRVG`按`0xD`编码，不能使用DBC旧文本中的19；
- 该工具只准备输入，不证明当前MCU、车型标定或物理语义正确。

2026-10-07使用`Log_20260413_091449(1).asc`完成116.064673秒**原EXAMPLE_VARIANT旧宿主DLL参考回灌（不是当前软件仿真）**：PDC状态随D/R挡进入FrontActive/FrontRearActive，后向最小距离42 cm，1580帧后向距离非默认；前向最终距离保持511 cm，旧DLL未写入当前`USS_*` 16×2扩展字段。详细证据见`20261007_实车ASC车身输入离线回灌验证评审.md`。

> 版本边界：旧DLL最后修改于2026-09-17，编译其自带`MCU_C_Code`；当前仓库2026-10-05后的PDC管理层、接口、SDW和0x300修改尚未编入宿主DLL。
