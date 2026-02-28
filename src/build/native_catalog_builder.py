"""Build a DLL-bound C global/type catalogue from DWARF; never edit repository code.

Only the compilation units actually passed to the host linker are included. The
result contains layout recipes, not process addresses. The runtime uses stdlib
only; pyelftools is required solely by this build step.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/native_catalog_builder.py
from __future__ import annotations
import hashlib
import inspect
import io
import json
from pathlib import Path
import re
from native_pe import PEImage

CATALOG_CONTRACT = 'hostsim-native-globals-v1'

def _text(value):
    return value.decode('utf-8', 'replace') if isinstance(value, bytes) else str(value)

def _path(value):
    return str(value).replace('\\', '/').casefold().rstrip('/')

def _identifier(value):
    value = re.sub(r'[^A-Za-z0-9_]', '_', value)
    return value if value and not value[0].isdigit() else '_'+value

def _attribute(die, name, seen=None):
    if die is None:
        return None
    seen = set() if seen is None else seen
    if die.offset in seen:
        return None
    seen.add(die.offset)
    result = die.attributes.get(name)
    if result is not None:
        return result
    for reference in ('DW_AT_specification', 'DW_AT_abstract_origin'):
        if reference in die.attributes:
            result = _attribute(die.get_DIE_from_attribute(reference), name, seen)
            if result is not None:
                return result
    return None

def _value(die, name, default=None):
    attribute = _attribute(die, name)
    return default if attribute is None else attribute.value

def _referent(die, name='DW_AT_type'):
    if die is None:
        return None
    if name in die.attributes:
        return die.get_DIE_from_attribute(name)
    for reference in ('DW_AT_specification', 'DW_AT_abstract_origin'):
        if reference in die.attributes:
            result = _referent(die.get_DIE_from_attribute(reference), name)
            if result is not None:
                return result
    return None

def _uleb(data):
    result = shift = 0
    for item in data:
        result |= (item & 127) << shift
        if not item & 128:
            return result
        shift += 7
        if shift > 63:
            break
    raise ValueError('无效DWARF ULEB128')

def _member_offset(value):
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    data = bytes(value)
    if data[:1] == b'\x23':  # DW_OP_plus_uconst
        return _uleb(data[1:])
    return None

def dwarf_from_pe(image):
    try:
        from elftools.dwarf.dwarfinfo import DWARFInfo, DebugSectionDescriptor, DwarfConfig
    except ImportError as error:
        raise RuntimeError('构建变量目录缺少pyelftools；请使用完整发行包的私有Python或安装requirements_v2.txt') from error
    kwargs = {}
    for name, parameter in inspect.signature(DWARFInfo).parameters.items():
        if name == 'config':
            kwargs[name] = DwarfConfig(little_endian=True, machine_arch=image.machine,
                                       default_address_size=image.address_size)
        elif name.endswith('_sec'):
            section_name = '.'+name[:-4]
            raw = image.section_data(section_name)
            kwargs[name] = None if raw is None else DebugSectionDescriptor(
                stream=io.BytesIO(raw), name=section_name, global_offset=0,
                size=len(raw), address=0)
        elif parameter.default is inspect.Parameter.empty:
            raise ValueError('不支持的pyelftools接口：'+name)
    dwarf = DWARFInfo(**kwargs)
    if kwargs.get('debug_info_sec') is None:
        raise ValueError('DLL没有DWARF调试信息；请重新同步构建，不能回退为不完整白名单')
    return dwarf

class TypeBuilder:
    def __init__(self, address_size):
        self.address_size = address_size
        self.nodes = {'void': {'kind': 'void', 'name': 'void', 'size': 0}}

    def add(self, die):
        if die is None:
            return 'void'
        key = f't{die.offset:x}'
        if key in self.nodes:
            return key
        node = {'kind': 'unsupported', 'name': _text(_value(die, 'DW_AT_name', die.tag)),
                'size': int(_value(die, 'DW_AT_byte_size', 0))}
        self.nodes[key] = node
        tag = die.tag
        if tag == 'DW_TAG_base_type':
            node.update(kind='base', encoding=int(_value(die, 'DW_AT_encoding', 0)))
        elif tag in ('DW_TAG_typedef', 'DW_TAG_const_type', 'DW_TAG_volatile_type',
                      'DW_TAG_restrict_type', 'DW_TAG_atomic_type'):
            node.update(kind='alias', type=self.add(_referent(die)))
        elif tag in ('DW_TAG_pointer_type', 'DW_TAG_reference_type', 'DW_TAG_rvalue_reference_type'):
            node.update(kind='pointer', size=node['size'] or self.address_size,
                        type=self.add(_referent(die)))
        elif tag == 'DW_TAG_enumeration_type':
            node.update(kind='enum', type=self.add(_referent(die)),
                        values={str(_value(child, 'DW_AT_const_value')): _text(_value(child, 'DW_AT_name', ''))
                                for child in die.iter_children() if child.tag == 'DW_TAG_enumerator'})
        elif tag in ('DW_TAG_structure_type', 'DW_TAG_union_type', 'DW_TAG_class_type'):
            node.update(kind='union' if tag == 'DW_TAG_union_type' else 'struct', members=[])
            for index, child in enumerate(die.iter_children()):
                if child.tag != 'DW_TAG_member':
                    continue
                member = {'name': _text(_value(child, 'DW_AT_name', f'_anonymous{index}')),
                          'type': self.add(_referent(child)),
                          'offset': _member_offset(_value(child, 'DW_AT_data_member_location'))}
                for attribute, field in [('DW_AT_bit_size', 'bit_size'),
                                         ('DW_AT_data_bit_offset', 'data_bit_offset'),
                                         ('DW_AT_bit_offset', 'bit_offset')]:
                    value = _value(child, attribute)
                    if value is not None:
                        member[field] = int(value)
                node['members'].append(member)
        elif tag == 'DW_TAG_array_type':
            element = self.add(_referent(die))
            dimensions = []
            for child in die.iter_children():
                if child.tag != 'DW_TAG_subrange_type':
                    continue
                lower = _value(child, 'DW_AT_lower_bound', 0)
                count = _value(child, 'DW_AT_count')
                upper = _value(child, 'DW_AT_upper_bound')
                count = count if isinstance(count, int) else upper-lower+1 if isinstance(upper, int) and isinstance(lower, int) else 0
                dimensions.append((max(0, count), lower if isinstance(lower, int) else 0))
            dimensions = dimensions or [(0, 0)]
            for index in range(len(dimensions)-1, -1, -1):
                count, lower = dimensions[index]
                inner_key = key if index == 0 else key+f'_dim{index}'
                array = node if index == 0 else {}
                array.update(kind='array', name=node['name'], type=element, count=count, lower=lower, size=0)
                self.nodes[inner_key] = array
                element = inner_key
        elif tag == 'DW_TAG_subroutine_type':
            node.update(kind='function', size=0)
        elif tag == 'DW_TAG_unspecified_type':
            node.update(kind='void', size=0)
        return key

    def size(self, key, seen=None):
        seen = set() if seen is None else set(seen)
        if key in seen:
            return 0
        seen.add(key)
        node = self.nodes[key]
        if node.get('size'):
            return node['size']
        if node['kind'] == 'alias':
            node['size'] = self.size(node['type'], seen)
        elif node['kind'] == 'array':
            node['size'] = node['count'] * self.size(node['type'], seen)
        return node.get('size', 0)

def generate_catalog(dll_path, compilation_units, output_path):
    """compilation_units is {absolute compiler input path: stable display path}."""
    dll_path, output_path = Path(dll_path), Path(output_path)
    image = PEImage(dll_path)
    dwarf = dwarf_from_pe(image)
    allowed = {_path(Path(path).resolve()): str(display) for path, display in compilation_units.items()}
    types = TypeBuilder(image.address_size)
    roots, diagnostics, seen_roots, compiled = [], [], set(), []
    for cu in dwarf.iter_CUs():
        top = cu.get_top_DIE()
        name = _text(_value(top, 'DW_AT_name', ''))
        directory = _text(_value(top, 'DW_AT_comp_dir', ''))
        path = _path(Path(name).resolve()) if Path(name).is_absolute() else _path(Path(directory)/name)
        if path not in allowed:
            continue
        source = allowed[path]
        compiled.append(source)
        for die in cu.iter_DIEs():
            if die.tag != 'DW_TAG_variable':
                continue
            name_value = _value(die, 'DW_AT_name')
            if name_value is None:
                continue
            name = _text(name_value)
            location = _attribute(die, 'DW_AT_location')
            constant = _attribute(die, 'DW_AT_const_value')
            addr = None
            reason = ''
            if location is not None:
                raw = bytes(location.value) if location.form in ('DW_FORM_exprloc', 'DW_FORM_block', 'DW_FORM_block1', 'DW_FORM_block2', 'DW_FORM_block4') else b''
                if len(raw) == image.address_size+1 and raw[0] == 3:
                    addr = int.from_bytes(raw[1:], 'little')
                else:
                    reason = '该变量使用尚不支持的DWARF位置表达式（不伪造值）'
            parent = die.get_parent()
            function = None
            automatic = False
            while parent is not None and parent.tag != 'DW_TAG_compile_unit':
                if parent.tag in ('DW_TAG_subprogram', 'DW_TAG_inlined_subroutine', 'DW_TAG_lexical_block'):
                    automatic = True
                    if parent.tag == 'DW_TAG_subprogram':
                        function = _text(_value(parent, 'DW_AT_name', 'function'))
                parent = parent.get_parent()
            # Automatic stack locals require a paused debugger. printf is the supported route.
            if automatic and addr is None:
                continue
            if location is None and constant is None and _value(die, 'DW_AT_declaration', False):
                continue
            external = bool(_value(die, 'DW_AT_external', False)) and not automatic
            scope = 'global' if external else 'local_static' if automatic else 'static'
            if external:
                key = 'global.'+_identifier(name)
            else:
                qualifier = _identifier(Path(source).stem)+'_'+hashlib.sha256(source.encode()).hexdigest()[:8]
                key = 'static.'+qualifier+'.'+(_identifier(function)+'.' if function else '')+_identifier(name)
            identity = (key, addr)
            if identity in seen_roots:
                continue
            seen_roots.add(identity)
            type_key = types.add(_referent(die))
            rva = addr-image.image_base if addr is not None else None
            valid_region = next((section for section in image.sections if rva is not None and
                                 section['readable'] and section['rva'] <= rva < section['rva']+section['size']), None)
            if addr is not None and valid_region is None:
                rva = None
                reason = '变量无可读宿主地址（可能已被链接器移除）'
            value = constant.value if constant is not None and isinstance(constant.value, (int, float, str)) else None
            if location is None and value is None:
                reason = reason or '编译器未提供存储位置；请确认变量实际定义和宿主编译条件'
            root = {'key': key, 'name': name, 'scope': scope, 'type': type_key, 'rva': rva,
                    'source': source, 'line': int(_value(die, 'DW_AT_decl_line', 0)),
                    'note': reason}
            if constant is not None and value is not None:
                root['constant'] = value
            roots.append(root)
            if reason:
                diagnostics.append({'key': key, 'reason': reason})
    grouped = {}
    for root in roots:
        grouped.setdefault(root['key'], []).append(root)
    for key, group in grouped.items():
        if len(group) < 2:
            continue
        if not all(root['scope'] == 'local_static' for root in group):
            raise ValueError('全局变量符号冲突，不能覆盖：'+key)
        occurrences = {}
        for root in group:
            suffix = '.at_L'+str(root['line'])
            ordinal = occurrences.get(suffix, 0)
            occurrences[suffix] = ordinal+1
            root['key'] += suffix+('_'+str(ordinal) if ordinal else '')
    diagnostics = [{'key': root['key'], 'reason': root['note']} for root in roots if root['note']]
    for key in list(types.nodes):
        types.size(key)
    if not roots:
        raise ValueError('未发现任何宿主全局符号；拒绝发布空变量目录')
    missing = sorted(set(allowed.values())-set(compiled))
    if missing:
        raise ValueError('宿主编译单元缺少DWARF，变量覆盖无法验证：'+', '.join(missing))
    regions = [dict(name=section['name'], rva=section['rva'], size=section['size'])
               for section in image.sections if section['readable'] and any(
                   root['rva'] is not None and section['rva'] <= root['rva'] < section['rva']+section['size'] for root in roots)]
    catalog = {'contract': CATALOG_CONTRACT, 'dll_sha256': hashlib.sha256(image.data).hexdigest(),
               'address_size': image.address_size, 'byte_order': 'little',
               'scope': 'actual host compilation units; automatic locals excluded; no MCU layout claim',
               'compilation_units': sorted(compiled), 'types': types.nodes,
               'roots': sorted(roots, key=lambda item: item['key']), 'regions': regions,
               'coverage': {'root_count': len(roots), 'addressed_roots': sum(root['rva'] is not None for root in roots),
                            'unreadable_roots': len(diagnostics), 'diagnostics': diagnostics}}
    output_path.write_text(json.dumps(catalog, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    return catalog
