# A2L 协议模板来源

本目录随上位机发行，生成时不依赖正式仓库中的 generate_a2l.py 或缺失的 tools/a2l 目录。

`novosns_tricore.a2l.in` 提取自当前项目既有 A2L 的协议部分，保留 A2ML、MOD_PAR、MOD_COMMON、XCP on UDP 配置。旧 MEASUREMENT、未使用的转换表和布局已移除。地址、数组长度只从当前 ELF/DWARF 生成；MAP 和 HEX 必须一致。来源哈希见 provenance.json。

适用范围：小端 TriCore 工程、全局 union 内的 unsigned byte[] CAN/XCP 池；默认筛选 `.*_pool`。不是全变量标定导出器，不支持用 Windows 宿主 DLL 替代 MCU ELF。自定义模板必须只有一个 @@BUILD_INFO@@ 和 @@MEASUREMENTS@@，不得包含旧 MEASUREMENT/CHARACTERISTIC。

输出 A2L 和同名 .generation.json。离线校验不能证明 ECU 已烧录相同固件，连接时须由使用者确认固件版本。
