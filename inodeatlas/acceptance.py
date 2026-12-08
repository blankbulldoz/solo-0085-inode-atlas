"""归档副本验收：按相对名字比对两份独立采集的硬链接共享关系。

两份采集可以来自不同根目录、不同设备，因此 inode 号与本地块数都不能直接
对齐，只有相对路径（相对名字）是共同坐标。一次验收对每份采集原件最多只
完整读取一次：``SingleReadVault`` 包装底层证据来源，第二次取件会显式失败，
保证协作窗口内并行导入不会让两个采集身份串换。
"""

from .faults import Invalid
from .scope import contains

SPLIT = 'split'
MERGED = 'merged'


class SingleReadVault:
    """只允许完整取出一次采集原件的证据容器。

    采集在构造容器时就从底层来源（文件、目录或内存对象）整读一次并冻结，
    验收流程通过 :meth:`read` 取件，重复取件显式失败，防止协作窗口内并行
    导入同名副本时两个采集身份被串换。
    """

    def __init__(self, capture):
        self.identity = capture.identity
        self._capture = capture
        self._consumed = False

    def read(self):
        if self._consumed:
            raise RuntimeError('一份采集在一次验收中只能整读一次')
        self._consumed = True
        return self._capture


def vault_from_capture(capture):
    return SingleReadVault(capture)


def vault_from_catalog(catalog, identity):
    return SingleReadVault(catalog.read(identity))


def vault_from_file(path):
    from .encoding import MAX_BODY, decode
    from .capture import parse_capture

    with open(path, 'rb') as evidence:
        return SingleReadVault(parse_capture(decode(evidence.read(MAX_BODY + 1))))


def acceptance(left_vault, right_vault):
    """对两份采集各整读一次，返回按相对名字组织的验收正文。"""
    if left_vault.identity == right_vault.identity:
        raise Invalid('归档验收需要两份不同的采集身份')
    left, right = left_vault.read(), right_vault.read()
    left_map = {entry.path: entry for entry in left.entries}
    right_map = {entry.path: entry for entry in right.entries}
    left_blockers = blocking_reach(left.gaps)
    right_blockers = blocking_reach(right.gaps)

    common = sorted(set(left_map) & set(right_map))
    missing, swapped, insufficient, file_names, boundaries = [], [], [], [], []
    for name in common:
        old, new = left_map[name], right_map[name]
        if old.kind != new.kind:
            record = {'path': name, 'left_kind': old.kind, 'right_kind': new.kind}
            if is_covered(name, left_blockers) or is_covered(name, right_blockers):
                record['gaps'] = witness_gaps(name, left.gaps, right.gaps)
                insufficient.append(record)
            else:
                swapped.append(record)
            continue
        if old.kind != 'file':
            continue
        # 任一侧落到设备边界外时，该名字不具备同设备 inode 可比性，但这是确定
        # 的边界证据而非阻断缺口：单独登记，不与证据不足混为一谈。
        if old.dev != left.device or new.dev != right.device:
            boundaries.append({'path': name,
                               'gaps': witness_gaps(name, left.gaps, right.gaps)})
            continue
        if is_covered(name, left_blockers) or is_covered(name, right_blockers):
            insufficient.append({'path': name, 'left_kind': old.kind, 'right_kind': new.kind,
                                 'gaps': witness_gaps(name, left.gaps, right.gaps)})
        else:
            file_names.append(name)

    for name in sorted(set(left_map) - set(right_map)):
        record = {'path': name, 'side': 'left'}
        if is_covered(name, right_blockers):
            record['gaps'] = witness_gaps(name, left.gaps, right.gaps)
            insufficient.append(record)
        else:
            missing.append(record)
    for name in sorted(set(right_map) - set(left_map)):
        record = {'path': name, 'side': 'right'}
        if is_covered(name, left_blockers):
            record['gaps'] = witness_gaps(name, left.gaps, right.gaps)
            insufficient.append(record)
        else:
            missing.append(record)

    left_partition = partition(left, file_names)
    right_partition = partition(right, file_names)
    anomalies, preserved_groups = compare_partitions(left_partition, right_partition)

    left_allocated = sum(group_allocated(left, identity) for identity in left_partition)
    right_allocated = sum(group_allocated(right, identity) for identity in right_partition)
    changed_bytes = sharing_change_bytes(left_partition, right_partition, anomalies, left, right)
    left_logical = sum(left_map[name].size for name in file_names)
    right_logical = sum(right_map[name].size for name in file_names)

    split_count = sum(1 for row in anomalies if row['change'] == SPLIT)
    merged_count = sum(1 for row in anomalies if row['change'] == MERGED)
    verdict = ('incomplete' if insufficient or missing or swapped
               else 'changed' if anomalies else 'preserved')
    return {
        'version': 1,
        'verdict': verdict,
        'identities': {'left': left.identity, 'right': right.identity},
        'origins': {'left': origin_summary(left), 'right': origin_summary(right)},
        'scope': {'common_names': len(common), 'compared_file_names': len(file_names),
                  'boundary_names': len(boundaries),
                  'left_file_groups': len(left_partition), 'right_file_groups': len(right_partition),
                  'preserved_groups': preserved_groups, 'split_groups': split_count,
                  'merged_groups': merged_count},
        'logical_bytes': {'left': str(left_logical), 'right': str(right_logical),
                          'equal': left_logical == right_logical},
        'allocated_bytes': {
            'left': str(left_allocated), 'right': str(right_allocated),
            'delta': str(right_allocated - left_allocated),
            'from_sharing_changes': str(changed_bytes),
            'from_other_facts': str((right_allocated - left_allocated) - changed_bytes),
        },
        'sharing_anomalies': anomalies,
        'kind_swaps': swapped,
        'missing_names': missing,
        'boundary_names': boundaries,
        'insufficient_evidence': sorted(insufficient, key=lambda row: row['path']),
    }


def origin_summary(capture):
    return {'source': capture.source, 'root': capture.root, 'device': str(capture.device),
            'ended': capture.ended}


def blocking_reach(gaps):
    """受阻断缺口覆盖的路径集合（缺口条目自身的相对名字）。

    设备边界不是阻断缺口：边界外的条目带着明确的 ``device_boundary`` 证据，
    其缺失仍属于确定差异，不能与证据不足混为一谈。
    """
    return tuple(gap for gap in gaps if gap.blocking)


def is_covered(name, blockers):
    """名字本身或其祖先存在阻断缺口时，该名字的证据不足。"""
    return any(gap.path == name or contains(gap.path, name) for gap in blockers)


def witness_gaps(name, left_gaps, right_gaps):
    """收集覆盖某名字的缺口见证：阻断缺口与设备边界都要可追溯。"""
    witnesses = []
    for side, gaps in (('left', left_gaps), ('right', right_gaps)):
        for gap in gaps:
            if gap.path == name or contains(gap.path, name):
                witnesses.append({'side': side, 'path': gap.path, 'code': gap.code})
    return sorted(witnesses, key=lambda row: (row['side'], row['path'], row['code']))


def partition(capture, names):
    """把可比较的普通文件名字按采集内 (dev, ino) 分组。"""
    wanted = set(names)
    groups = {}
    for entry in capture.entries:
        if entry.path in wanted and entry.kind == 'file' and entry.dev == capture.device:
            groups.setdefault(entry.identity, []).append(entry.path)
    return {identity: tuple(sorted(paths)) for identity, paths in groups.items()}


def compare_partitions(left_partition, right_partition):
    """以名字为边合并两侧分区，识别拆开、合并与保持共享的连通块。"""
    names = sorted({name for paths in left_partition.values() for name in paths}
                   | {name for paths in right_partition.values() for name in paths})
    left_lookup = {name: identity for identity, paths in left_partition.items() for name in paths}
    right_lookup = {name: identity for identity, paths in right_partition.items() for name in paths}
    components = union_find(names, left_lookup, right_lookup)

    blocks = {}
    for name in names:
        blocks.setdefault(components[name], []).append(name)
    anomalies, preserved = [], 0
    for root in sorted(blocks, key=lambda key: sorted(blocks[key])[0]):
        members = tuple(sorted(blocks[root]))
        left_ids = sorted({left_lookup[name] for name in members})
        right_ids = sorted({right_lookup[name] for name in members})
        if len(left_ids) == len(right_ids) == 1:
            if len(members) > 1:
                preserved += 1
            continue
        if len(left_ids) == 1 and len(right_ids) > 1:
            change = SPLIT
        elif len(right_ids) == 1 and len(left_ids) > 1:
            change = MERGED
        else:
            change = SPLIT if len(left_ids) < len(right_ids) else MERGED
        anomalies.append({'change': change, 'names': members,
                          'left_groups': len(left_ids), 'right_groups': len(right_ids)})
    return anomalies, preserved


def union_find(names, left_lookup, right_lookup):
    parent = {name: name for name in names}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        root_a, root_b = find(a), find(b)
        if root_b != root_a:
            parent[root_b] = root_a

    for lookup in (left_lookup, right_lookup):
        by_identity = {}
        for name in names:
            by_identity.setdefault(lookup[name], []).append(name)
        for members in by_identity.values():
            for name in members[1:]:
                union(members[0], name)
    return {name: find(name) for name in names}


def group_allocated(capture, identity):
    observed = [entry.blocks * 512 for entry in capture.entries
                if entry.identity == identity and entry.kind == 'file']
    return min(observed)


def sharing_change_bytes(left_partition, right_partition, anomalies, left_capture, right_capture):
    """只汇总共享关系发生变化的连通块造成的真实分配差额。"""
    total = 0
    for row in anomalies:
        names = set(row['names'])
        left_ids = {identity for identity, paths in left_partition.items() if set(paths) & names}
        right_ids = {identity for identity, paths in right_partition.items() if set(paths) & names}
        before = sum(group_allocated(left_capture, identity) for identity in left_ids)
        after = sum(group_allocated(right_capture, identity) for identity in right_ids)
        total += after - before
    return total
