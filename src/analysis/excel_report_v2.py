# -*- coding: utf-8 -*-
"""来源分层、旧字段保留及人工可读Excel；未覆盖列不填0。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/excel_report_v2.py
from pathlib import Path
import json
import math
from openpyxl import Workbook,load_workbook
from openpyxl.styles import Font,PatternFill,Alignment
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table,TableStyleInfo
from openpyxl.formatting.rule import CellIsRule,FormulaRule
from sim_runtime import home
ROOT=home()
SCHEMAS=json.loads((ROOT/'legacy_excel_schema.json').read_text(encoding='utf-8'))['schemas']
SENSORS=['FLS','FL','FML','FMR','FR','FRS','RLS','RL','RML','RMR','RR','RRS']
TITLES={'raw':'原始探头','dece':'DECE','siggroup':'信号组','follow':'距离跟踪','sdw':'SDW','coordinates':'目标坐标','pointcloud':'点云缓存','precision':'精度评估'}
EXTRA=['数据来源','质量说明','原始采集时间_s','快照代次','缺失列名']

def safe_cell(value):
    """输入单元格值；保留数值精度，非有限值为空，文本防公式注入；无文件副作用。"""
    if isinstance(value,float) and not math.isfinite(value):return None
    if isinstance(value,(dict,list,tuple)):value=json.dumps(value,ensure_ascii=False)
    if isinstance(value,str) and value.startswith(('=','+','-','@')):return "'"+value
    return value

def style_sheet(sheet):
    """输入工作表；设置冻结/筛选/列宽/表头，不截断实际存储数值；输出原表。"""
    sheet.freeze_panes='D2';sheet.auto_filter.ref=sheet.dimensions
    for cell in sheet[1]:
        cell.font=Font(name='Calibri',size=11,bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='246B8F');cell.alignment=Alignment(vertical='center',wrap_text=True)
        sheet.column_dimensions[cell.column_letter].width=min(42,max(15,len(str(cell.value or ''))+2))
    sheet.row_dimensions[1].height=34
    if sheet.max_row>1:
        headers=[cell.value for cell in sheet[1]]
        if '数据来源' in headers:
            index=headers.index('数据来源')+1
            for row in sheet.iter_rows(min_row=2,min_col=index,max_col=index):
                cell=row[0];cell.fill=PatternFill('solid',fgColor='E1EFFA' if '录制' in str(cell.value) else 'E8F3EC')
        for cell in sheet['A'][1:]:
            if isinstance(cell.value,(int,float)):cell.number_format='0.000000'
    return sheet

def metadata_sheet(book,metadata):
    """输入工作簿和来源元数据；新增说明页，UNKNOWN保留，不制造通过结论。"""
    sheet=book.active;sheet.title='来源与边界';sheet.append(['项目','内容'])
    for key,value in metadata.items():sheet.append([key,safe_cell(value)])
    style_sheet(sheet);sheet.freeze_panes='A2';sheet.column_dimensions['A'].width=30;sheet.column_dimensions['B'].width=105
    return sheet

class ExcelReport:
    """按原8类组织数据；rows记录是输入/当前只读输出，缺失项显式列明。"""
    def __init__(self,output,metadata,selected=None):
        """输入结果目录与metadata；新建8类内存工作簿，不覆盖现有文件。"""
        self.output=Path(output);self.metadata=metadata;self.books={};self.sheets={};self.expected={};self.missing={};self.expected_rows={}
        for key,columns in SCHEMAS.items():
            if selected is not None and key not in selected:continue
            book=Workbook();metadata_sheet(book,metadata);self.books[key]=book;self.sheets[key]={};self.expected[key]=0;self.missing[key]=set();self.expected_rows[key]={}
            dictionary=book.create_sheet('字段与来源');dictionary.append(['序号','原字段名','单位/语义','来源说明','覆盖状态'])
            for index,name in enumerate(columns):dictionary.append([index+1,name,'按来源契约；原生中间量未确认单位不得当物理标定','原始录制输入' if key=='raw' else '当前只读诊断/派生；见数据质量列','待逐行记录'])
            style_sheet(dictionary)
    def append(self,key,sheet_name,values,source,quality,source_time=None,generation=None):
        """输入类别、原列等长数据及来源；长度不符报错，不补齐伪值；追加一条完整记录。"""
        if key not in self.books:raise ValueError('未启用此Excel类别：'+key)
        columns=SCHEMAS[key]
        if len(values)!=len(columns):raise ValueError(f'{key}: expected {len(columns)} columns, got {len(values)}')
        if sheet_name not in self.sheets[key]:
            sheet=self.books[key].create_sheet(sheet_name);sheet.append(columns+EXTRA);self.sheets[key][sheet_name]=sheet;self.expected_rows[key][sheet_name]=[]
        sheet=self.sheets[key][sheet_name];clean=[safe_cell(x) for x in values];missing=[name for name,x in zip(columns,clean) if x is None and name.strip()!='NotData']
        self.missing[key].update(missing);record=clean+[source,quality,source_time,generation,'; '.join(missing)];sheet.append(record);self.expected_rows[key][sheet_name].append(record);self.expected[key]+=1
    def finish(self):
        """保存并读回8类Excel；行数/列数校验，空类别标未覆盖，不算功能验收通过。"""
        results={}
        for key,book in self.books.items():
            coverage=book.create_sheet('功能覆盖');coverage.append(['检查项','结果'])
            coverage.append(['原字段数',len(SCHEMAS[key])]);coverage.append(['导出记录数',self.expected[key]])
            status='未覆盖' if self.expected[key]==0 else '部分字段覆盖' if self.missing[key] else '字段导出完成（非性能验收）'
            coverage.append(['状态',status]);coverage.append(['缺失字段','; '.join(sorted(self.missing[key]))])
            if key=='pointcloud':coverage.append(['原因','当前正式构建未包含原工具对应点云区域缓存生产模块；禁止造一套缓存替代'])
            if key=='precision':coverage.append(['原因','本次没有人工真实点/距离标注及对应定位契约，不从文件夹名称伪造真实值'])
            if key=='dece':coverage.append(['限制','原始宽度/置信度/上升沿字段不完整，只验证当前处理链和已录字段'])
            style_sheet(coverage)
            dictionary=book['字段与来源']
            for index,name in enumerate(SCHEMAS[key],2):
                dictionary.cell(index,5,'保留分隔占位' if name.strip()=='NotData' else '未覆盖' if self.expected[key]==0 else '部分记录缺失' if name in self.missing[key] else '已导出')
            for sheet in self.sheets[key].values():style_sheet(sheet)
            path=self.output/f'{TITLES[key]}.xlsx'
            if path.exists():raise FileExistsError(path)
            book.save(path)
            loaded=load_workbook(path,read_only=True,data_only=True)
            row_count=0
            for name,sheet in self.sheets[key].items():
                actual=loaded[name]
                if actual.max_column!=len(SCHEMAS[key])+len(EXTRA):raise AssertionError((key,name,'column count'))
                row_count+=max(0,actual.max_row-1)
                if list(next(actual.iter_rows(values_only=True)))[:len(SCHEMAS[key])]!=SCHEMAS[key]:raise AssertionError((key,name,'legacy headers'))
                for row_number,(wanted,got) in enumerate(zip(self.expected_rows[key][name],actual.iter_rows(min_row=2,values_only=True)),2):
                    for column,(left,right) in enumerate(zip(wanted,got),1):
                        if left=='' and right is None:continue
                        if isinstance(left,(int,float)) and not isinstance(left,bool):
                            if not isinstance(right,(int,float)) or not math.isclose(left,right,rel_tol=1e-12,abs_tol=1e-9):raise AssertionError((key,name,row_number,column,'numeric cell'))
                        elif left!=right:raise AssertionError((key,name,row_number,column,'cell'))
            loaded.close()
            if row_count!=self.expected[key]:raise AssertionError((key,'roundtrip rows',row_count,self.expected[key]))
            results[key]={'file':str(path),'rows':row_count,'legacy_columns':len(SCHEMAS[key]),'status':status,'missing_columns':sorted(self.missing[key]),'readback_verified':True,'cell_values_verified':True}
        return results

def write_table(path,title,headers,rows,metadata):
    """输入列名及等长数据；输出带元数据的xlsx，现有文件拒绝覆盖；支持零记录。"""
    path=Path(path)
    if path.exists():raise FileExistsError(path)
    book=Workbook();metadata_sheet(book,metadata);sheet=book.create_sheet(title);sheet.append(headers)
    for row in rows:
        if len(row)!=len(headers):raise ValueError('table width mismatch')
        sheet.append([safe_cell(x) for x in row])
    style_sheet(sheet)
    if title=='当前PDC':
        for index,name in enumerate(headers,1):
            if name.startswith(('PDC_','USS_')) and name.endswith('_Dis'):
                col=get_column_letter(index);cell=col+'2';region=f'{col}2:{col}{sheet.max_row}'
                for low,high,color in [(0,30,'FFD5D5'),(30,70,'FFF1BF'),(70,150,'DAEFDD')]:
                    op='>=' if low==0 else '>'
                    sheet.conditional_formatting.add(region,FormulaRule(formula=[f'AND(ISNUMBER({cell}),{cell}{op}{low},{cell}<={high})'],fill=PatternFill('solid',fgColor=color)))
    book.save(path)
    loaded=load_workbook(path,read_only=True,data_only=True)
    if loaded[title].max_row!=len(rows)+1:raise AssertionError('readback count')
    loaded.close();return str(path)


def write_output_domains(path,rows,metadata):
    """Separate PDC/SDW semantically; retain every decoded signal in a wire reference sheet."""
    from pdc_output_contract import signal_domain,pdc_minimum
    path=Path(path)
    if path.exists():raise FileExistsError(path)
    book=Workbook();metadata_sheet(book,metadata)
    headers=list(rows[0]) if rows else ['TimeStamp']
    sheets={'当前PDC':[k for k in headers if k=='TimeStamp' or signal_domain(k)=='pdc'],
            'SDW输出':[k for k in headers if k=='TimeStamp' or signal_domain(k)=='sdw'],
            '0x300原始报文':headers}
    for title,keys in sheets.items():
        sheet=book.create_sheet(title);extra=['PDC前向四路最小_cm','PDC后向四路最小_cm'] if title=='当前PDC' else []
        sheet.append(keys+extra)
        for row in rows:
            values=[row.get(k) for k in keys]
            if extra:values += [pdc_minimum(row,'前'),pdc_minimum(row,'后')]
            sheet.append([safe_cell(v) for v in values])
        style_sheet(sheet)
        if title!='0x300原始报文' and rows:
            for index,name in enumerate(keys+extra,1):
                if name.endswith('_Dis') or name in extra:
                    col=get_column_letter(index);cell=col+'2';region=f'{col}2:{col}{sheet.max_row}'
                    for low,high,color in [(0,30,'FFD5D5'),(30,70,'FFF1BF'),(70,150,'DAEFDD')]:
                        op='>=' if low==0 else '>'
                        sheet.conditional_formatting.add(region,FormulaRule(formula=[f'AND(ISNUMBER({cell}),{cell}{op}{low},{cell}<={high})'],fill=PatternFill('solid',fgColor=color)))
    book.save(path)
    loaded=load_workbook(path,read_only=True,data_only=True)
    try:
        for title in sheets:
            if loaded[title].max_row!=len(rows)+1:raise AssertionError('domain report readback count')
    finally:loaded.close()
    return str(path)
