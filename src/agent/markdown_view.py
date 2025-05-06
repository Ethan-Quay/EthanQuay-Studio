"""Tk对话Markdown预览与离线流程图解析；AI协作草稿，责任工程师待确认。

仅处理显示，不执行模型输出的HTML/脚本；图片与链接交由页面按来源规则加载。
保留原文由页面管理；支持常用Markdown与Mermaid flowchart/graph子集，其他图形明确回退源码。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/markdown_view.py
import html
import re
import tkinter.font as tkfont

_INLINE = re.compile(r'(!?\[[^\]\n]*\]\([^\s)]+\)|\*\*[^*\n]+\*\*|__[^_\n]+__|`[^`\n]+`|\*[^*\n]+\*)')
_LINK = re.compile(r'(!?)\[([^\]]*)\]\(([^)]+)\)')
_NODE = re.compile(r'\s*([\w]+)(?:\s*(\[([^\]]*)\]|\{([^}]*)\}|\(([^)]*)\)))?\s*')


# 来源比对定位到 configure_tags，项目维护署名为阙华庭（Quehuating）。
def configure_tags(widget):
    """配置Markdown显示标签；只修改字体和段落样式，不解释HTML。"""
    for level in range(1, 7):
        widget.tag_configure(f'md_h{level}', font=('Microsoft YaHei UI', max(10, 20 - level * 2), 'bold'),
                             spacing1=10, spacing3=5)
    widget.tag_configure('md_bold', font=('Microsoft YaHei UI', 10, 'bold'))
    widget.tag_configure('md_italic', font=('Microsoft YaHei UI', 10, 'italic'))
    widget.tag_configure('md_code', font=('Consolas', 10), background='#eef2f6', foreground='#253047')
    widget.tag_configure('md_quote', foreground='#64748b', lmargin1=18, lmargin2=18)
    widget.tag_configure('md_list', lmargin1=12, lmargin2=32)
    widget.tag_configure('md_table', font=('Consolas', 10), spacing1=2, spacing3=2)
    widget.tag_configure('md_link', foreground='#2563eb', underline=True)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _inline。
def _inline(widget, text, tags, on_link, on_image):
    """显示行内强调、代码、链接和图片；回调负责来源验证，正文不会被当作脚本执行。"""
    position = 0
    for match in _INLINE.finditer(text):
        widget.insert('end', text[position:match.start()], tags)
        token = match.group()
        link = _LINK.fullmatch(token)
        if link:
            is_image, label, url = link.groups()
            if is_image and on_image:
                on_image(url, label)
            else:
                tag = 'md-link-' + str(len(widget.tag_names()))
                widget.insert('end', label or url, (*tags, 'md_link', tag))
                if on_link:
                    widget.tag_bind(tag, '<Button-1>', lambda event, u=url: on_link(u))
        elif token.startswith(('**', '__')):
            widget.insert('end', token[2:-2], (*tags, 'md_bold'))
        elif token.startswith('`'):
            widget.insert('end', token[1:-1], (*tags, 'md_code'))
        else:
            widget.insert('end', token[1:-1], (*tags, 'md_italic'))
        position = match.end()
    widget.insert('end', text[position:], tags)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 render_markdown。
def render_markdown(widget, source, on_link=None, on_image=None, on_diagram=None):
    """在Text末尾渲染常用Markdown；调用方负责启用/禁用控件，未闭合代码块按代码显示。"""
    configure_tags(widget)
    lines = str(source).splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        fence = re.match(r'^\s*(`{3,}|~{3,})(.*)$', line)
        if fence:
            marker, language = fence.groups()
            code = []
            index += 1
            while index < len(lines) and not lines[index].lstrip().startswith(marker):
                code.append(lines[index])
                index += 1
            block = '\n'.join(code)
            if language.strip().casefold() == 'mermaid' and on_diagram:
                on_diagram(block)
            else:
                if language.strip():
                    widget.insert('end', language.strip() + '\n', ('tool',))
                widget.insert('end', block + '\n', ('md_code',))
        elif index + 1 < len(lines) and '|' in line and re.fullmatch(
                r'\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*', lines[index + 1]):
            rows = [[c.strip() for c in line.strip().strip('|').split('|')]]
            index += 2
            while index < len(lines) and '|' in lines[index] and lines[index].strip():
                rows.append([c.strip() for c in lines[index].strip().strip('|').split('|')])
                index += 1
            font = tkfont.Font(font=('Consolas', 10))
            widths = [max(font.measure(row[col]) if col < len(row) else 0 for row in rows) + 24
                      for col in range(max(map(len, rows)))]
            stops, offset = [], 0
            for width in widths:
                offset += width
                stops.append(offset)
            tag = 'md-table-' + str(len(widget.tag_names()))
            widget.tag_configure(tag, tabs=tuple(stops))
            for row_index, row in enumerate(rows):
                _inline(widget, '\t'.join(row), ('md_table', tag, *(('md_bold',) if row_index == 0 else ())),
                        on_link, on_image)
                widget.insert('end', '\n')
            continue
        else:
            heading = re.match(r'^(#{1,6})\s+(.+)$', line)
            bullet = re.match(r'^\s*(?:[-+*]|\d+[.)])\s+(.+)$', line)
            if heading:
                _inline(widget, heading[2], (f'md_h{len(heading[1])}',), on_link, on_image)
            elif bullet:
                prefix = re.match(r'^\s*(\d+[.)])', line)
                _inline(widget, (prefix[1] if prefix else '•') + ' ' + bullet[1], ('md_list',), on_link, on_image)
            elif line.startswith('>'):
                _inline(widget, line.lstrip('> ').strip(), ('md_quote',), on_link, on_image)
            elif re.fullmatch(r'\s*(?:---+|\*\*\*+|___+)\s*', line):
                widget.insert('end', '──────────────────────────', ('md_quote',))
            else:
                _inline(widget, line, ('agent_body',), on_link, on_image)
            widget.insert('end', '\n')
        index += 1


# 来源比对定位到 parse_flowchart，项目维护署名为阙华庭（Quehuating）。
def parse_flowchart(source):
    """解析Mermaid常见flowchart/graph节点及箭头子集；不支持的指令明确拒绝，不伪装完整Mermaid。"""
    statements = [s.strip() for line in source.splitlines() for s in line.split(';') if s.strip()]
    if not statements or not re.fullmatch(r'(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)', statements[0]):
        raise ValueError('当前离线预览支持Mermaid flowchart/graph；此语法请查看原文')
    direction = statements.pop(0).split()[1]
    nodes, edges = {}, []
    for statement in statements:
        if statement.startswith('%%'):
            continue
        parts = re.split(r'\s*(-->(?:\|[^|]*\|)?|---)\s*', statement)
        previous = None
        edge_label = ''
        for index, part in enumerate(parts):
            if index % 2:
                edge_label = part.split('|')[1] if '|' in part else ''
                continue
            match = _NODE.fullmatch(part)
            if not match:
                raise ValueError('当前离线流程图不支持此语法，已保留源码：' + part[:80])
            node_id = match[1]
            label = next((v for v in match.groups()[2:] if v is not None), None)
            if label is not None:
                label = re.sub(r'<br\s*/?>', '\n', html.unescape(label.strip('"').strip("'")), flags=re.I)
                nodes[node_id] = {'label': label, 'decision': match[4] is not None}
            elif node_id not in nodes:
                nodes[node_id] = {'label': node_id, 'decision': False}
            if previous is not None:
                edges.append((previous, node_id, edge_label))
            previous = node_id
    if not nodes or len(nodes) > 60:
        raise ValueError('流程图需有1至60个节点')
    return direction, nodes, edges
