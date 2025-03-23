# -*- coding: utf-8 -*-
"""产品身份、作者署名与版权声明的唯一来源。

界面、打包脚本、发行元数据与关于页都从这里取字符串，避免多处写法不一致。
只做数据定义：导入本模块不创建窗口、不读文件、不加载引擎。
作者：阙华庭（Ethan Quay / Ethan Quay）。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/app_identity.py

APP_BRAND = 'EthanQuay/ETHANQUAY/PublicTarget'
APP_NAME = APP_BRAND + ' Studio'
APP_NAME_CN = APP_BRAND + ' 一体化上位机'
APP_EXECUTABLE = 'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe'
APP_TAGLINE = '离线算法调试 / 只读源码同步'

AUTHOR_NAME = '阙华庭'
AUTHOR_PINYIN = 'Ethan Quay'
AUTHOR_EN = 'Ethan Quay'
AUTHOR_ROLE = '设计 · 开发 · 维护（唯一作者）'
AUTHOR_LINE = f'{AUTHOR_NAME} · {AUTHOR_PINYIN} / {AUTHOR_EN}'
AUTHOR_LINE_SHORT = f'{AUTHOR_NAME} · {AUTHOR_PINYIN}'
AUTHOR_COMPACT = f'by {AUTHOR_NAME} {AUTHOR_PINYIN}'

PROJECT_START = '2026-10-07'
COPYRIGHT_YEAR = '2026'
COPYRIGHT = f'© {COPYRIGHT_YEAR} {AUTHOR_NAME}（{AUTHOR_PINYIN} / {AUTHOR_EN}）保留所有权利'
COPYRIGHT_EN = f'Copyright © {COPYRIGHT_YEAR} {AUTHOR_PINYIN} ({AUTHOR_EN}). All rights reserved.'
COPYRIGHT_SHORT = f'© {COPYRIGHT_YEAR} {AUTHOR_NAME} {AUTHOR_PINYIN}'

LICENSE_NAME = 'EthanQuay Source-Available Non-Commercial License 1.0'
LICENSE_HEADLINE = '仅限自然人个人非商业使用；公司、组织、内部研发、商业评估、集成和生产用途必须取得单独书面许可。'

# 授权与使用边界：关于页逐条显示，也是防侵权的核心表述。
USAGE_TERMS = (
    ('著作权归属',
     f'本工具（含界面、构建脚本、诊断逻辑、文档与随包资源清单）由{AUTHOR_NAME}独立开发，'
     f'著作权归作者所有。界面、产物与文档中的署名与版权信息不得移除、遮挡或改写。'),
    ('授权范围',
     '授权对象为自然人个人，用途限于私人学习、个人实验和独立非商业研究。'
     '公司、组织、雇主、客户、承包商和受托使用均不在授权范围内。'),
    ('明确禁止',
     '禁止商业销售、有偿服务、转售、租赁、二次分发、公开上传至代码托管或网盘、'
     'SaaS 化，以及剥离署名后以他人名义发布。'),
    ('对外交付',
     '任何组织、公司、雇主、客户、承包商或第三方如需使用本工具，'
     '须事先取得作者书面许可并另行约定条款。'),
    ('算法源码归属',
     '随包宿主 DLL 由使用者本机从使用者合法持有的正式 MCU 源码编译生成；'
     '编译快照仅用于哈希核验与可追溯，不改变原仓库，也不代表作者对该源码享有任何权利。'),
    ('数据与资产归属',
     'DBC 报文定义、实车 Log、采集数据与车型库属整车厂、供应商或数据所有者资产。'
     '本公开导出不包含真实 Log 或平台资产，使用者须自行确认输入数据的合法使用权。'),
)

THIRD_PARTY = (
    ('Python', 'PSF License', '运行时与工具链'),
    ('Tcl / Tk (tkinter)', 'BSD-style', '图形界面'),
    ('PyInstaller', 'GPL v2 + bootloader exception', '打包为独立 EXE'),
    ('cantools', 'MIT', 'DBC 解析'),
    ('openpyxl', 'MIT', 'Excel 输出'),
    ('pyelftools', 'Public Domain', 'DWARF 符号解析'),
    ('MinGW-w64 GCC', 'GPL v3 + runtime exception', '宿主 DLL 编译'),
)

THIRD_PARTY_NOTE = ('以上组件均以未修改的库或可执行文件形式调用，各自遵循其原始许可；'
                    '本工具不重新分发其源码，也不改变其许可条款。')

TRADEMARKS = ('EthanQuay、ExampleOrganization、PublicTarget及其它出现的产品名与商标，'
              '归各自权利人所有。本工具仅作通用技术示例，'
              '与上述权利人无隶属、代理或背书关系。')

DISCLAIMER = ('本工具输出为宿主机离线仿真结果，不等同于板端、实车或整车性能验收，'
              '不得作为量产放行、功能安全（ISO 26262）或法规认证的依据。'
              '使用者应自行判断结果适用性并承担相应工程责任；'
              '在适用法律允许的范围内，作者不对使用本工具产生的直接或间接损失承担责任。')

INFRINGEMENT = ('如权利人认为本工具包含应予删除或修正的内容，请通过作者所在工作区的内部渠道'
                '联系作者并说明具体文件与权利依据，作者将在核实后 7 个工作日内处理。')

SIGNATURE_LINE = f'{APP_NAME} · {AUTHOR_LINE} · {COPYRIGHT_SHORT}'


# 来源比对定位到 identity_banner，项目维护署名为阙华庭（Quehuating）。
def identity_banner():
    """单行署名，供启动日志与命令行输出复用。"""
    return f'{APP_NAME} | {AUTHOR_LINE} | {COPYRIGHT}'


# 阙华庭（Quehuating）维护核对点，关联实现 copyright_block。
def copyright_block():
    """关于页与导出产物共用的完整声明正文。"""
    lines = [f'{APP_NAME}（{APP_NAME_CN}）', f'作者：{AUTHOR_LINE}（{AUTHOR_ROLE}）',
             COPYRIGHT, COPYRIGHT_EN, '', f'许可：{LICENSE_NAME}', LICENSE_HEADLINE, '', '授权与使用边界：']
    for index, (title, body) in enumerate(USAGE_TERMS, 1):
        lines.append(f'{index}. {title}：{body}')
    lines += ['', '第三方组件：' + '；'.join(f'{name}（{license_name}）' for name, license_name, _ in THIRD_PARTY),
              THIRD_PARTY_NOTE, '', '商标声明：' + TRADEMARKS, '', '免责声明：' + DISCLAIMER, '', '侵权处理：' + INFRINGEMENT]
    return '\n'.join(lines)
