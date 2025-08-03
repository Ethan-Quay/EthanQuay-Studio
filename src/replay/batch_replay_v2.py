# -*- coding: utf-8 -*-
"""单例进程隔离的批量回灌，失败继续并生成Excel总览。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: replay/batch_replay_v2.py
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from sim_runtime import command,hidden_flags
from output_options import normalize
from excel_report_v2 import write_table
from sim_runtime import home
ROOT=home()

from output_naming import common_input_root,describe_source,case_directory

def _read_control_state(path):
    from control_channel import read_control_state
    return read_control_state(path)


def _run_replay_process(cmd, *, control_path=None, timeout=900, log_path=None):
    """Run one replay without pipe back-pressure; paused control time is excluded."""
    temporary_path = None
    if log_path is None:
        fd, temporary_path = tempfile.mkstemp(prefix='hostsim_replay_', suffix='.log')
        os.close(fd)
        log_path = temporary_path
    log_file = open(log_path, 'w', encoding='utf-8', buffering=1)
    process = subprocess.Popen(cmd, creationflags=hidden_flags(), stdout=log_file,
                               stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
    active_elapsed = 0.0
    previous = time.monotonic()
    try:
        while True:
            now = time.monotonic()
            control = _read_control_state(control_path)
            paused = bool(control_path and control.get('state') in ('paused', 'condition_hit', 'stepping'))
            if not paused:
                active_elapsed += now - previous
            previous = now
            code = process.poll()
            if code is not None:
                log_file.flush()
                return code, Path(log_path).read_text(encoding='utf-8', errors='replace'), False
            if timeout is not None and active_elapsed >= max(1, int(timeout)):
                process.kill()
                process.wait(timeout=10)
                log_file.flush()
                return None, Path(log_path).read_text(encoding='utf-8', errors='replace'), True
            time.sleep(0.05)
    finally:
        log_file.close()
        if temporary_path:
            try:
                Path(temporary_path).unlink()
            except OSError:
                pass


def batch(args):
    """输入已选ASC/根目录、模式、导出选择；逐例隔离回灌，来源命名与去重映射。只写新输出，不改变原件或算法。"""
    selected=normalize(getattr(args,'outputs',None))
    paths=[Path(x).resolve() for x in getattr(args,'files',[])] or sorted(args.input_root.rglob('*.asc'))
    if args.representative:
        representatives=[]
        for label in ['10cm','pvc','地锁']:
            candidates=[p for p in paths if label.lower() in str(p.relative_to(args.input_root)).lower()]
            if candidates:representatives.append(min(candidates,key=lambda p:p.stat().st_size))
        paths=list(dict.fromkeys(representatives))
    if args.limit:paths=paths[:args.limit]
    if not paths:raise ValueError('没有ASC')
    if args.output.exists():raise FileExistsError(args.output)
    args.output.mkdir(parents=True)
    kpi_path=None
    if 'kpi' in selected:
        from pdc_kpi import load_config
        load_config(args.kpi_config);kpi_path=args.output/'KPI使用配置.ini';kpi_path.write_bytes(Path(args.kpi_config).read_bytes())
    root=common_input_root(paths,args.input_root);rows=[];results=[];seen={}
    for index,path in enumerate(paths,1):
        control=_read_control_state(getattr(args,'control',None))
        if control.get('command')=='stop':break
        identity=describe_source(path,root);digest=hashlib.sha256(path.read_bytes()).hexdigest()
        if digest in seen:
            primary=seen[digest]
            record={**identity,'status':'duplicate','input_sha256':digest,'duplicate_of':primary['input'],
                    'primary_status':primary['status'],'output':primary['output'],'newlog':primary.get('newlog'),
                    'input_only':primary.get('input_only'),'exit_code':primary['exit_code']}
            results.append(record)
            rows.append([identity['input_relative'],identity['scene'],'重复输入（复用结果）',None,None,None,record['output'],record['newlog'],record['input_only'],record['duplicate_of'],record['exit_code'],digest])
            print('DUPLICATE',path,'RESULT',record['output'],flush=True)
            continue
        out=args.output/case_directory(index,identity,args.profile)
        cmd=command('replay',['--asc',str(path),'--profile',args.profile,'--output',str(out),'--source-scene',identity['scene']])
        cmd+=['--outputs',','.join(selected) or 'none']
        if kpi_path:
            cmd+=['--kpi-config',str(kpi_path),'--kpi-system',args.kpi_system,'--kpi-road',args.kpi_road,'--kpi-obstacle',args.kpi_obstacle]
            if args.kpi_coverage:cmd+=['--kpi-coverage']
        if getattr(args,'require_wave_mode',False):cmd+=['--require-wave-mode']
        if args.dbc:cmd+=['--dbc',str(args.dbc)]
        if getattr(args,'control',None):cmd+=['--control',str(args.control)]
        if getattr(args,'break_when',None):
            cmd+=['--break-when',json.dumps(args.break_when,ensure_ascii=False) if isinstance(args.break_when,dict) else str(args.break_when)]
        if getattr(args,'playback_speed',None) is not None:cmd+=['--playback-speed',str(args.playback_speed)]
        print('CASE',index,'/',len(paths),path,'RESULT',out,flush=True)
        summary={}
        try:
            if getattr(args, 'control', None):
                # Interactive mode uses a file-backed log and excludes user pause time from timeout.
                result_code, captured, timed_out = _run_replay_process(cmd, control_path=args.control, timeout=args.timeout)
            else:
                # Keep the ordinary batch path compatible with existing callers/tests and its normal timeout semantics.
                result=subprocess.run(cmd,creationflags=hidden_flags(),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=args.timeout)
                result_code=result.returncode;captured=(result.stdout or '')+'\n'+(result.stderr or '');timed_out=False
            out.mkdir(exist_ok=True)
            (out/'run.log').write_text(captured, encoding='utf-8')
            if timed_out:
                print('CASE_TIMEOUT', path, 'ACTIVE_SECONDS', args.timeout, flush=True)
                status='timeout';exit_code='timeout'
            else:
                if result_code == 0:
                    try:
                        summary=json.loads((out/'summary.json').read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        summary={}
                stopped=result_code==2 and _read_control_state(getattr(args,'control',None)).get('state')=='stopped'
                if result_code and not stopped:
                    print('CASE_FAILED',path,'EXIT',result_code,flush=True)
                    print(captured[-12000:],flush=True)
                status=summary.get('status','failed') if result_code == 0 else 'stopped' if stopped else 'failed'
                exit_code=result_code
        except subprocess.TimeoutExpired:
            out.mkdir(exist_ok=True)
            captured='timeout: 单例超过 '+str(args.timeout)+' 秒'
            (out/'run.log').write_text(captured,encoding='utf-8')
            status='timeout';exit_code='timeout'
        except OSError as error:
            out.mkdir(exist_ok=True)
            captured='PROCESS_START_FAILED: '+repr(error)
            (out/'run.log').write_text(captured,encoding='utf-8')
            status='failed';exit_code=1
        files=summary.get('asc_files',{})
        # 只为实际存在的产物登记路径；失败/未勾选不得伪造NewLog链接。
        record={**identity,'input_sha256':digest,'status':status,'exit_code':exit_code,'output':str(out),
                'newlog':str(out/files['asc_new']) if 'asc_new' in files and (out/files['asc_new']).is_file() else None,
                'input_only':str(out/files['asc_input']) if 'asc_input' in files and (out/files['asc_input']).is_file() else None,
                'duplicate_of':None}
        seen[digest]=record;results.append(record)
        rows.append([identity['input_relative'],identity['scene'],status,summary.get('ticks'),summary.get('retained_input_frames'),summary.get('checks',{}).get('original_eight_features_complete'),str(out),record['newlog'],record['input_only'],'',exit_code,digest])
        if status=='stopped':break
    stopped=len(results)<len(paths) or any(x['status']=='stopped' for x in results)
    if kpi_path:
        from pdc_kpi import batch_workbook
        for record in results:record.update({'kpi_system':args.kpi_system,'kpi_road':args.kpi_road,'kpi_obstacle':args.kpi_obstacle,'kpi_coverage':args.kpi_coverage})
        batch_workbook(args.output,results,kpi_path)
    if 'batch_overview' in selected:
        write_table(args.output/'批次总览.xlsx','案例结果',['原Log相对路径','场景目录','执行状态','20ms样本数','保留输入帧','原8类功能齐全','结果目录','NewLog文件','InputOnly文件','重复来源（复用）','退出码','输入SHA256'],rows,{'版本':'V2当前源码宿主','模式':args.profile,'注意':'completed_with_coverage_gaps不等于原工具全部功能或实车性能通过；原件只读；重复输入复用首例结果'})
    # CSV用UTF8 BOM方便Excel直接打开，即使不导出工作簿也保留一行一源的追溯索引。
    with (args.output/'NewLog来源索引.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['原Log完整路径','原Log相对路径','场景目录','执行状态','NewLog文件','InputOnly文件','结果目录','重复来源（复用）','退出码','输入SHA256'])
        for record in results:
            values=[record[k] for k in ['input','input_relative','scene','status','newlog','input_only','output','duplicate_of','exit_code','input_sha256']]
            writer.writerow(["'"+x if isinstance(x,str) and x.startswith(('=','+','-','@')) else x for x in values])
    (args.output/'batch_summary.json').write_text(json.dumps({'results':results,'stopped':stopped,'unprocessed':len(paths)-len(results),'selected':len(paths),'unique':len(seen),'duplicates':sum(x['status']=='duplicate' for x in results),'failed':sum(x.get('status') in ['failed','timeout'] for x in results),'selected_outputs':selected,'input_root':str(root) if root else None,'source_index':'NewLog来源索引.csv','naming':'序号_场景__原文件名__模式/场景__原文件名_NewLog.asc；截短附哈希，原文见索引','full_feature_acceptance':False},ensure_ascii=False,indent=2),encoding='utf-8')
    return 2 if stopped else int(any(x.get('status') in ['failed','timeout'] for x in results))
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--input-root',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--profile',choices=['strict','controlled'],default='strict');parser.add_argument('--dbc',type=Path);parser.add_argument('--representative',action='store_true');parser.add_argument('--limit',type=int);parser.add_argument('--timeout',type=int,default=900);parser.add_argument('--outputs',default=None);parser.add_argument('--control',type=Path,default=None);parser.add_argument('--break-when',default=None);parser.add_argument('--playback-speed',type=float,default=0.0)
    parser.add_argument('--require-wave-mode',action='store_true')
    from pdc_kpi import add_arguments
    add_arguments(parser)
    raise SystemExit(batch(parser.parse_args()))
