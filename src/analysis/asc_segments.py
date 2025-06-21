"""按实际时间倒退分段ASC，保留原始时间戳、字节和顺序，不加载算法。

AI协作草稿，责任工程师待确认。分段是诊断副本，不解释倒退原因、不平移
时间或合并场景；只有所有段通过原解析器后才发布新目录和来源清单。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/asc_segments.py
import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import tempfile

from asc_io import iter_frames, MAX_LINE_BYTES
from engineering_paths import check_export_path


def sha256(path):
    """流式计算文件指纹；只读原文件，不使用文件名推断内容一致性。"""
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(data)
    return result.hexdigest()


def frame_time(line):
    """识别CAN/CANFD数据行的有限时间；其它内容原样保留并交给严格解析器。"""
    fields = line.split(maxsplit=2)
    if len(fields) < 3 or not (fields[1].upper() == b'CANFD' or fields[1].isdigit()):
        return None
    try:
        value = Decimal(fields[0].decode('ascii'))
    except (InvalidOperation, UnicodeDecodeError) as error:
        raise ValueError('ASC数据帧时间戳非法') from error
    if not value.is_finite():
        raise ValueError('ASC数据帧时间戳非有限数')
    return value


def split_time_segments(source, output, *, protected_repo=''):
    """生成不覆盖的新分段目录及字节绑定清单；失败不发布，原始文件保持不变。"""
    source = Path(source).expanduser().resolve(strict=True)
    output = check_export_path(output, protected_repo)
    if output.exists() or output.is_symlink():
        raise FileExistsError('分段输出已存在，不覆盖：' + str(output))
    if output == source or source.is_relative_to(output):
        raise ValueError('分段输出不能包含或覆盖输入文件')
    source_hash = sha256(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.asc-segments-', dir=output.parent) as temporary:
        staged = Path(temporary) / 'result'
        staged.mkdir()
        header = bytearray()
        base_header = (b'base', b'hex', b'timestamps', b'absolute')
        previous, stream, rows = None, None, []
        body_hash, all_input = hashlib.sha256(), hashlib.sha256()
        try:
            with source.open('rb') as original:
                line_number = 0
                while True:
                    line = original.readline(MAX_LINE_BYTES + 1)
                    if not line:
                        break
                    line_number += 1
                    if len(line) > MAX_LINE_BYTES:
                        raise ValueError('ASC行长度超过限制')
                    all_input.update(line)
                    view = line[3:] if line_number == 1 and line.startswith(b'\xef\xbb\xbf') else line
                    declaration = tuple(view.strip().lower().split())
                    if declaration and declaration[0] == b'base':
                        if stream is not None and declaration != base_header:
                            raise ValueError('数据开始后base/timestamps声明变化，不能用初始头部分段')
                        base_header = declaration
                    stamp = frame_time(view)
                    if stream is None and stamp is None:
                        header.extend(line)
                        if len(header) > MAX_LINE_BYTES:
                            raise ValueError('ASC头部过长或没有数据帧')
                        continue
                    if stream is None or (stamp is not None and stamp < previous):
                        if stream is not None:
                            stream.close()
                            rows[-1]['source_last_line'] = line_number - 1
                            rows[-1]['body_sha256'] = body_hash.hexdigest()
                        name = f'segment_{len(rows) + 1:03d}.asc'
                        stream = (staged / name).open('wb')
                        stream.write(header)
                        body_hash = hashlib.sha256()
                        rows.append({'file': name, 'source_first_line': line_number,
                                     'starts_after_time_reversal': bool(rows)})
                    stream.write(line)
                    body_hash.update(line)
                    if stamp is not None:
                        previous = stamp
        finally:
            if stream is not None:
                stream.close()
        if not rows:
            raise ValueError('ASC没有数据帧')
        rows[-1]['source_last_line'] = line_number
        rows[-1]['body_sha256'] = body_hash.hexdigest()
        for row in rows:
            path = staged / row['file']
            counts, channels = Counter(), Counter()
            first, last = None, None
            for frame in iter_frames(path):
                first = frame.timestamp if first is None else first
                last = frame.timestamp
                counts[hex(frame.ident)] += 1
                channels[str(frame.channel)] += 1
            row.update({'sha256': sha256(path), 'frame_count': sum(counts.values()),
                        'counts': dict(counts), 'channels': dict(channels),
                        'first_s': first, 'last_s': last})
        if all_input.hexdigest() != source_hash or sha256(source) != source_hash:
            raise ValueError('分段期间输入变化，未发布结果')
        report = {'source': str(source), 'source_sha256': source_hash,
                  'header_bytes': len(header), 'header_sha256': hashlib.sha256(header).hexdigest(),
                  'segment_count': len(rows), 'segments': rows,
                  'policy': '按严格时间倒退分段；原始行顺序、时间戳及数据字节保持不变；只复制初始头部',
                  'algorithm_executed': False, 'vehicle_fidelity_accepted': False}
        (staged / 'segments.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        # 同父目录发布；已有结果目录含清单和ASC，不允许覆盖已有结果。
        staged.rename(output)
    return report


def main():
    """显式运行ASC分段；打印清单位置，失败以非零退出且不修改输入。"""
    from project_context import workspace
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    report = split_time_segments(args.source, args.output, protected_repo=workspace())
    print('分段完成：', report['segment_count'], args.output / 'segments.json')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
