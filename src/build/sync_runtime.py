# -*- coding: utf-8 -*-
"""私有/本机Python执行一向源码同步；不解密保护文件、不修改正式代码。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/sync_runtime.py
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
from sim_runtime import hidden_flags,external_tools


def clean_environment(tool_directories=()):
    """输出子进程环境；保留业务配置，去除冻结解释器路径污染，设置UTF-8；按已选GCC/Git目录补子进程PATH，不改系统环境或安全策略。"""
    env=os.environ.copy()
    for key in ['PYTHONHOME','PYTHONPATH']:env.pop(key,None)
    env['PYTHONIOENCODING']='utf-8'
    if tool_directories:
        prefixes=list(dict.fromkeys(str(Path(directory)) for directory in tool_directories))
        env['PATH']=os.pathsep.join(prefixes+[env.get('PATH','')])
    return env


def probe_python(candidate):
    """输入本机Python绝对路径；10秒内只查询版本/位数，输出真实可用路径；失败明确报错，不安装解释器。"""
    path=Path(candidate).expanduser()
    # AI协作草稿，责任工程师待确认。POSIX 保留 venv 入口，避免跟随链接后丢失依赖。
    public_pattern = r'python(?:3(?:\.\d+)?)?w?\.exe' if os.name == 'nt' else r'python(?:3(?:\.\d+)?)?'
    if (not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK)
            or not re.fullmatch(public_pattern, path.name, re.I)):
        raise ValueError('同步Python路径无效，请在工具链与配置页选择本机 Python 解释器：'+str(path))
    code='import json,sys,struct;print(json.dumps({"executable":sys.executable,"version":list(sys.version_info[:3]),"bits":struct.calcsize("P")*8}))'
    with external_tools():
        result=subprocess.run([str(path),'-I','-S','-c',code],capture_output=True,text=True,encoding='utf-8',errors='strict',timeout=10,creationflags=hidden_flags(),env=clean_environment())
    if result.returncode:raise RuntimeError('同步Python启动失败：'+str(path)+'；'+result.stderr[-400:])
    try:info=json.loads(result.stdout)
    except ValueError as error:raise RuntimeError('同步Python未返回有效版本信息：'+str(path)) from error
    if tuple(info['version'])<(3,10):raise ValueError('同步需要Python 3.10或更新版本：'+str(path))
    return (path.resolve() if os.name == 'nt' else path),info


def resolve_python(tool_home,configured=''):
    """输入工具目录及用户路径；明确指定时只用该解释器，留空优先检测随包Python，再检测当前/邻近venv/系统Python；不静默忽略指定错误。"""
    if configured.strip():return probe_python(configured.strip())
    candidates=[Path(tool_home).resolve().parent/'runtime/python/python.exe']
    if not getattr(sys,'frozen',False):candidates.append(Path(sys.executable))
    base=Path(tool_home).resolve()
    for parent in [base,*list(base.parents)[:6]]:
        candidates.append(parent/'.public-studio/venv/Scripts/python.exe')
        candidates.append(parent/'.venv/Scripts/python.exe')
    # 使用随包私有运行时；不依赖个人电脑安装目录。
    found=shutil.which('python.exe')
    if found:candidates.append(Path(found))
    errors=[];seen=set()
    for candidate in candidates:
        key=str(candidate).casefold()
        if key in seen or not candidate.is_file():continue
        seen.add(key)
        try:return probe_python(candidate)
        except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as error:errors.append(str(error))
    raise RuntimeError('发行包私有Python缺失且没有可用解释器，请完整复制runtime目录，或在工具链与配置页选择获准访问源码的 Python 解释器。'+('；'.join(errors)))


def run_sync(tool_home,repo,configured,log):
    """输入工具/正式仓库/解释器/UTF-8日志流；本机Python读取正式源码并构建宿主，返回退出码；不写正式仓库或重建MCU。"""
    tool_home=Path(tool_home).resolve();repo=Path(repo).resolve()
    if tool_home.is_relative_to(repo):raise ValueError('工具目录不得位于正式仓库内')
    gcc,git,target=resolve_toolchain()
    print('SYNC_TOOLCHAIN',str(gcc),str(git),'TARGET',target,file=log,flush=True)
    script=tool_home/'sync_builder.py'
    if not script.is_file():raise FileNotFoundError('同步构建脚本不存在：'+str(script))
    python,info=resolve_python(tool_home,configured)
    print('SYNC_PYTHON',str(python),'VERSION',info['version'],'BITS',info['bits'],file=log,flush=True)
    env=clean_environment((gcc.parent,git.parent));env['PUBLIC_SIM_HOME']=str(tool_home);env['PUBLIC_SIM_REPO']=str(repo)
    with external_tools():
        result=subprocess.run([str(python),'-u',str(script),'--repo',str(repo)],cwd=tool_home,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=hidden_flags())
    print('SYNC_BUILD_EXIT_CODE',result.returncode,file=log,flush=True)
    return result.returncode


def compiler_version(gcc):
    """输入编译器路径；只读查询版本，banner为空时用GCC正式版本查询参数；均失败则报错，不伪造版本或继续构建。"""
    for options in [['--version'],['-dumpfullversion','-dumpversion']]:
        result=subprocess.run([str(gcc),*options],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15,creationflags=hidden_flags())
        if result.returncode:raise RuntimeError(f'编译器版本查询失败：{gcc}，退出码{result.returncode}；{result.stderr[-400:]}')
        lines=result.stdout.strip().splitlines()
        if lines:return lines[0]
    raise RuntimeError('编译器版本信息为空：'+str(gcc)+'；--version和-dumpfullversion均无输出，请检查编译器是否可正常启动。')


def resolve_tool(name,configured=''):
    """输入限定Git/GCC名称和可选路径；明确配置失败不回退，空值查询PATH；返回绝对可执行路径，不安装软件或修改系统配置。"""
    if name not in ['gcc','git']:raise ValueError('未支持的工具：'+name)
    value=configured.strip() or shutil.which(name+'.exe') or shutil.which(name)
    if not value:raise FileNotFoundError('同步需要'+name+'，请在工具链与配置页选择'+name+'.exe；离线回灌不需要该工具。')
    path=Path(value).expanduser()
    if not path.is_absolute() or not path.is_file() or path.name.casefold()!=name+'.exe':
        raise ValueError('同步'+name+'路径无效，请在工具链与配置页重新选择：'+str(path))
    return path.resolve()


def resolve_toolchain():
    """只读检测用户配置或PATH中的Git和64位MinGW GCC；不允许Linux/32位目标构建DLL，失败明确报告，离线回灌无需调用。"""
    gcc=resolve_tool('gcc',os.environ.get('PUBLIC_SIM_GCC',''));git=resolve_tool('git',os.environ.get('PUBLIC_SIM_GIT',''))
    with external_tools():
        check=subprocess.run([str(git),'--version'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15,creationflags=hidden_flags(),env=clean_environment())
        target=subprocess.run([str(gcc),'-dumpmachine'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15,creationflags=hidden_flags(),env=clean_environment())
    if check.returncode:raise RuntimeError('Git检测失败：'+check.stderr[-400:])
    value=target.stdout.strip()
    if target.returncode or value!='x86_64-w64-mingw32':raise RuntimeError('同步需要Windows x64 MinGW-w64 GCC，当前目标：'+(value or '无输出'))
    return gcc,git,value


def compiler_response_text(arguments,tool_root):
    """输入编译/链接参数和工具根目录；返回响应文件文本，包内路径用相对路径以消除中文根/过长绝对参数；保留外部路径/宏值，不改变源码、单位或编译选项。"""
    root=Path(tool_root).resolve();rewritten=[]
    for argument in arguments:
        value=str(argument);prefix='-Wl,-Map,' if value.startswith('-Wl,-Map,') else ''
        path_text=value[len(prefix):] if prefix else value
        candidate=Path(path_text)
        if candidate.is_absolute() and candidate.is_relative_to(root):value=prefix+candidate.relative_to(root).as_posix()
        rewritten.append(json.dumps(value.replace(chr(92),'/'),ensure_ascii=False))
    return '\n'.join(rewritten)
