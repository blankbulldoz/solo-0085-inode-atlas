from .faults import Invalid
from .scope import parent


def validate_tree(entries, gaps, device):
    paths = {entry.path: entry for entry in entries}
    if len(paths) != len(entries):
        raise Invalid('采集出现重复路径')
    root = paths.get('.')
    if root is None or root.kind != 'directory' or root.dev != device:
        raise Invalid('根目录项与声明设备不符')
    boundaries = {gap.path for gap in gaps if gap.code == 'device_boundary'}
    for path, entry in paths.items():
        if path != '.':
            owner = paths.get(parent(path))
            if owner is None or owner.kind != 'directory' or owner.dev != device:
                raise Invalid(f'目录项缺少有效的父目录：{path}')
        if (entry.dev != device) != (path in boundaries):
            raise Invalid('跨设备条目应与设备边界一一对应')
    for gap in gaps:
        if gap.path not in paths and (gap.code == 'device_boundary' or parent(gap.path) not in paths
                                      or paths[parent(gap.path)].kind != 'directory'
                                      or paths[parent(gap.path)].dev != device):
            raise Invalid('缺口位置不属于采集拓扑')
