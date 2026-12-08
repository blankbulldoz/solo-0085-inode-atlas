"""跨分区联合试算。

大卷的同一只读快照由两个班次分别采集 ``stage`` 与 ``hold`` 两个挂接范围。
单份采集只能看到落在本分区的名字；同一 inode 的硬链接跨区时，任一份证据都
会显示“还有没看到的名字”。本模块把两份已存档采集平移到统一快照命名空间后
归并：

* 每条相对路径按其分区挂接范围加前缀，得到与全根采集一致的统一路径；
* 同一 ``(设备号, inode)`` 跨采集归为一组，已观测分配量按组去重、取最小；
* 组内每个统一名字都保留到原采集编号、源标识与采集内相对路径的溯源；
* 对三类证据不足分别给出阻断码：``snapshot_mismatch``（换成另一快照）、
  ``coverage_gap``（深度/条目/不可读等缺口）、``observation_conflict``
  （相同覆盖或同组事实冲突），另有 ``device_mismatch`` 结构性阻断。

本模块只消费解析后的采集证据，不导入采集器、不访问原卷。
"""

from dataclasses import dataclass, replace

from .coverage import Gap, intersects, partial
from .faults import Invalid
from .fields import snapshot_key
from .inodebook import build_groups
from .scope import contains, normalize, path_key

JOINT_VERSION = 1
JOINT_KIND = 'joint-trial'

SNAPSHOT_MISMATCH = 'snapshot_mismatch'
COVERAGE_GAP = 'coverage_gap'
OBSERVATION_CONFLICT = 'observation_conflict'
DEVICE_MISMATCH = 'device_mismatch'

BLOCKER_LABELS = {
    SNAPSHOT_MISMATCH: '快照身份不一致',
    COVERAGE_GAP: '采集覆盖缺口',
    OBSERVATION_CONFLICT: '观测事实冲突',
    DEVICE_MISMATCH: '挂接设备不一致',
}

BLOCKER_ORDER = (SNAPSHOT_MISMATCH, DEVICE_MISMATCH, COVERAGE_GAP, OBSERVATION_CONFLICT)

_SNAPSHOT_KEYS = ('snapshot', 'snapshot_id', 'snapshotId', 'snapshot_ref')
_MOUNT_KEYS = ('mount', 'mount_path', 'mount_range', 'attach', 'attach_path', 'prefix', 'range')
_ID_KEYS = ('id', 'capture_id')
_DOC_KEYS = ('document', 'evidence', 'capture_document')


@dataclass(frozen=True, slots=True)
class PartRequest:
    mount: str
    capture_id: str | None
    document: dict | None
    claimed_snapshot: str | None = None


@dataclass(frozen=True, slots=True)
class Part:
    capture: object
    mount: str
    claimed_snapshot: str | None = None

    @property
    def capture_id(self):
        return self.capture.identity


@dataclass(slots=True)
class MergedName:
    path: str
    entry: object
    sources: list
    observations: list


def _first_key(raw, keys):
    for key in keys:
        value = raw.get(key)
        if value is not None:
            return key, value
    return None, None


def _as_part_request(raw, index):
    if not isinstance(raw, dict):
        raise Invalid(f'第 {index + 1} 份分区必须是包含采集编号与挂接范围的对象')
    _, mount_value = _first_key(raw, _MOUNT_KEYS)
    mount = path_key(mount_value if isinstance(mount_value, str) else '')
    cid = None
    for key in _ID_KEYS:
        value = raw.get(key)
        if value is not None:
            if not isinstance(value, str) or not value:
                raise Invalid(f'第 {index + 1} 份分区的采集编号无效')
            cid = value
            break
    document = None
    for key in _DOC_KEYS:
        value = raw.get(key)
        if isinstance(value, dict):
            document = value
            break
    if document is None and isinstance(raw.get('capture'), dict):
        document = raw['capture']
    if cid is None and document is None and isinstance(raw.get('capture'), str):
        cid = raw['capture']
    if cid is None and document is None:
        raise Invalid(f'第 {index + 1} 份分区须提供已存档采集编号或完整采集证据')
    claimed = raw.get('snapshot')
    claimed_snapshot = snapshot_key(claimed) if isinstance(claimed, str) and claimed else None
    return PartRequest(mount=mount, capture_id=cid, document=document, claimed_snapshot=claimed_snapshot)


def normalize_request(document):
    """校验联合试算请求，返回 (共同快照标识, 两份分区请求)。"""
    if not isinstance(document, dict):
        raise Invalid('联合试算请求必须是 JSON 对象')
    snapshot = None
    for key in _SNAPSHOT_KEYS:
        value = document.get(key)
        if isinstance(value, str) and value:
            if snapshot is not None:
                raise Invalid('快照标识重复声明')
            snapshot = snapshot_key(value)
    if snapshot is None:
        raise Invalid('联合试算必须声明两份分区共同的快照标识')
    raw_parts = document.get('parts', document.get('partitions'))
    if raw_parts is None:
        role_parts = []
        for role, default_mount in (('stage', 'stage'), ('hold', 'hold'), ('left', None), ('right', None)):
            value = document.get(role)
            if isinstance(value, dict):
                if default_mount and not any(key in value for key in _MOUNT_KEYS):
                    value = {**value, 'mount': default_mount}
                role_parts.append(value)
        raw_parts = role_parts
    if not isinstance(raw_parts, list) or len(raw_parts) != 2:
        raise Invalid('联合试算需要恰好两份分区采集（例如 stage 与 hold）')
    return snapshot, tuple(_as_part_request(raw, i) for i, raw in enumerate(raw_parts))


def unified_path(mount, local_path):
    """把分区内相对路径平移到以挂接范围为前缀的统一命名空间。"""
    if local_path == '.':
        return mount if mount != '.' else '.'
    if mount == '.':
        return local_path
    return mount + '/' + local_path


def _fact_brief(entry):
    return {'kind': entry.kind, 'dev': str(entry.dev), 'inode': str(entry.ino), 'nlink': entry.nlink,
            'size': entry.size, 'blocks': entry.blocks}


def _facts_differ(left, right):
    return (left.kind, left.dev, left.ino, left.nlink, left.size, left.blocks,
            left.mtime_ns, left.ctime_ns) != (
        right.kind, right.dev, right.ino, right.nlink, right.size, right.blocks,
        right.mtime_ns, right.ctime_ns)


def _blocker(code, message, details):
    return {'code': code, 'label': BLOCKER_LABELS[code], 'message': message, 'details': details}


def _disposition(conflict, selected_count, member_count, observed_nlink, incomplete):
    if conflict:
        return 'conflicting'
    if selected_count < member_count:
        return 'retained'
    if member_count != observed_nlink:
        return 'unseen'
    if incomplete:
        return 'partial'
    return 'candidate'


def assemble_joint(snapshot, parts):
    """纯计算：合并两份已解析采集，返回可冻结的联合试算报告核心字典。"""
    if len(parts) != 2:
        raise Invalid('联合试算只接受两份分区采集')
    for part in parts:
        path_key(part.mount)
    device = parts[0].capture.device
    blockers = []

    # 1) 卷/设备边界：跨区硬链接必须同设备。
    device_devices = [part.capture.device for part in parts]
    if any(dev != device for dev in device_devices[1:]):
        blockers.append(_blocker(
            DEVICE_MISMATCH,
            '两份分区的根设备号不同，跨区同名 inode 无法在同一卷上归并计量',
            {'devices': [str(dev) for dev in device_devices]}))

    # 2) 共同快照身份：采集自身绑定的快照（格式 2）或请求内声明必须一致。
    snapshot_mismatches = []
    for index, part in enumerate(parts):
        claimed = part.capture.snapshot if part.capture.snapshot is not None else part.claimed_snapshot
        if claimed is not None and claimed != snapshot:
            snapshot_mismatches.append({
                'part': index, 'mount': part.mount, 'capture_id': part.capture.identity,
                'declared_snapshot': claimed, 'requested_snapshot': snapshot})
    if snapshot_mismatches:
        blockers.append(_blocker(
            SNAPSHOT_MISMATCH,
            '其中一份分区来自相同路径的另一快照：采集声明的快照标识与共同快照标识不符，不能联立',
            {'requested_snapshot': snapshot, 'mismatches': snapshot_mismatches}))

    # 3) 统一命名空间归并路径，保留逐条溯源；同路径重复观测做一致性核对。
    names = {}
    gap_records = []
    kind_counts = {'file': 0, 'directory': 0, 'symlink': 0, 'special': 0}
    symlink_records = []
    path_conflicts = []
    path_conflict_identities = set()

    for index, part in enumerate(parts):
        cap = part.capture
        cid = cap.identity
        for entry in cap.entries:
            upath = unified_path(part.mount, entry.path)
            source = {'capture_id': cid, 'source': cap.source, 'root': cap.root,
                      'local_path': entry.path, 'snapshot': cap.snapshot}
            if entry.kind in kind_counts:
                kind_counts[entry.kind] += 1
            if entry.kind == 'symlink':
                symlink_records.append({'path': upath, 'target_length': entry.size,
                                        'capture_id': cid})
            if upath not in names:
                names[upath] = MergedName(upath, replace(entry, path=upath), [source], [entry])
            else:
                merged = names[upath]
                merged.sources.append(source)
                merged.observations.append(entry)
                if _facts_differ(merged.entry, entry):
                    path_conflicts.append({'path': upath,
                                           'observations': [_fact_brief(merged.entry), _fact_brief(entry)]})
                    path_conflict_identities.add((merged.entry.dev, merged.entry.ino))
                    path_conflict_identities.add((entry.dev, entry.ino))
                    if entry.allocated < merged.entry.allocated:
                        merged.entry = replace(entry, path=upath)
        for gap in cap.gaps:
            gap_records.append({'path': unified_path(part.mount, gap.path), 'code': gap.code,
                                'part': index, 'mount': part.mount, 'capture_id': cid})

    roots = normalize(tuple(part.mount for part in parts))
    root_gaps = [Gap(record['path'], record['code']) for record in gap_records]
    covered = tuple(gap for gap in root_gaps if intersects(gap, roots))
    incomplete = partial(covered)
    blocking_gap_records = [record for record, gap in zip(gap_records, root_gaps)
                            if gap in covered and gap.blocking]
    if blocking_gap_records:
        blockers.append(_blocker(
            COVERAGE_GAP,
            '联合挂接范围内存在阻断性采集缺口（深度、条目上限或读取失败等），缺失分支无法确认',
            {'roots': list(roots), 'gaps': blocking_gap_records}))

    # 4) 跨采集 inode 归组，同组分配去重取最小。
    merged_entries = [name.entry for name in names.values()
                      if name.entry.kind == 'file' and name.entry.dev == device]
    groups = build_groups(merged_entries, device)

    rows = []
    totals = {key: 0 for key in ('candidate', 'conflicting', 'retained', 'unseen', 'partial')}
    cross_zone_ids = set()
    conflict_group_briefs = []

    for identity, group in groups.items():
        selected = tuple(path for path in group.paths
                          if any(contains(root, path) for root in roots))
        conflict = group.conflicting or identity in path_conflict_identities
        state = _disposition(conflict, len(selected), len(group.members),
                             group.observed_nlink, incomplete)
        totals[state] += group.allocated
        path_evidence = []
        source_ids = []
        for path in group.paths:
            merged_name = names[path]
            for source in merged_name.sources:
                if source['capture_id'] not in source_ids:
                    source_ids.append(source['capture_id'])
            primary = merged_name.sources[0]
            path_evidence.append({'path': path, 'local_path': primary['local_path'],
                                  'capture_id': primary['capture_id'], 'source': primary['source'],
                                  'root': primary['root'],
                                  'source_paths': [
                                      {'capture_id': source['capture_id'], 'local_path': source['local_path']}
                                      for source in merged_name.sources]})
        if len(group.members) >= 2 and len(set(source_ids)) >= 2:
            cross_zone_ids.add(identity)
        row = {
            'device': str(identity[0]), 'inode': str(identity[1]),
            'allocated': str(group.allocated), 'nlink': str(group.observed_nlink),
            'name_count': len(group.members), 'conflict': conflict, 'state': state,
            'paths': list(group.paths), 'selected': list(selected),
            'path_evidence': path_evidence, 'source_capture_ids': source_ids,
        }
        rows.append(row)
        if conflict:
            conflict_group_briefs.append({'device': row['device'], 'inode': row['inode'],
                                           'paths': row['paths'], 'allocated': row['allocated']})

    rows.sort(key=lambda row: min(row['paths']))

    if conflict_group_briefs or path_conflicts:
        blockers.append(_blocker(
            OBSERVATION_CONFLICT,
            '相同覆盖范围或同一 inode 组存在互相矛盾的观测；已按最小分配保守展示，相关组不得计为候选',
            {'groups': conflict_group_briefs, 'path_collisions': path_conflicts}))

    blockers.sort(key=lambda blocker: BLOCKER_ORDER.index(blocker['code']))

    logical = sum(name.entry.size for name in names.values() if name.entry.kind == 'file')
    allocated_total = sum(group.allocated for group in groups.values())
    bound = sum(1 for part in parts if part.capture.snapshot is not None)
    warnings = []
    if bound == 0:
        warnings.append({'code': 'snapshot_unbound',
                         'message': '两份采集均为格式 1 证据，未携带快照标识；共同快照身份由本次请求声明，跨采集元数据一致性仍已校验。'})

    source_summaries = [{
        'index': index, 'mount': part.mount, 'capture_id': part.capture.identity,
        'source': part.capture.source, 'root': part.capture.root,
        'device': str(part.capture.device), 'started': part.capture.started,
        'ended': part.capture.ended, 'snapshot': part.capture.snapshot,
        'entries': len(part.capture.entries), 'gaps': len(part.capture.gaps),
    } for index, part in enumerate(parts)]

    status = 'blocked' if blockers else 'complete'
    labels = '、'.join(blocker['label'] for blocker in blockers)
    conclusion = (
        '两份分区证据通过快照身份、覆盖缺口与观测一致性校验；联合试算与同一次快照全根采集同口径，'
        '跨区硬链接同组只计一次。'
        if status == 'complete' else
        f'证据不足，不能给出完整的可清理结论：{labels}。请按下列阻断明细补齐或更换证据后重新联立。')

    return {
        'version': JOINT_VERSION,
        'kind': JOINT_KIND,
        'snapshot': snapshot,
        'status': status,
        'complete': status == 'complete',
        'cleanable': status == 'complete',
        'conclusion': conclusion,
        'roots': list(roots),
        'parts': source_summaries,
        'source_capture_ids': [part.capture_id for part in parts],
        'entries': {'total': len(names), 'by_kind': kind_counts, 'symlinks': symlink_records},
        'metrics': {'logical': str(logical), 'allocated': str(allocated_total), 'groups': len(rows),
                    'cross_zone_groups': len(cross_zone_ids)},
        'bytes': {key: str(value) for key, value in totals.items()},
        'partial': incomplete,
        'gaps': gap_records,
        'blockers': blockers,
        'blocker_codes': [blocker['code'] for blocker in blockers],
        'warnings': warnings,
        'groups': rows,
    }
