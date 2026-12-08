"""目录采集与打开文件观测的对账。

口径（与 PROJECT_SPEC 的去重原则一致）：
- 仍有名字的打开文件已经计入目录用量，不单独计量；只有目录中确实失去名字、
  仍被打开引用持有的 inode 才单列。
- 每个孤儿 inode 的分配量只计一次，取观测到的最小分配块数。
- 扫描漏项、错开的观测窗口、可能复用的 inode 各自保留可追的待核原因，
  不满足证据门槛的分配量不进入确认合计，只进待核合计。
"""

from collections import defaultdict
from dataclasses import dataclass

from .faults import Invalid
from .handles import OpenManifest

# 待核原因：各自独立、可追溯。
REASONS = {
    'scan_gap': '采集存在阻断性扫描缺口，无法证明目录中确无该名字',
    'window_apart': '打开观测时间窗与采集窗口不相交，名字状态与打开引用可能并不同时成立',
    'inode_reuse': '缺少可靠代次标识且 inode 事实对不上（或采集仍见同名 inode），可能是被复用的 inode',
}
# 匹配依据的证据强度，由强到弱。
MATCH_LEVELS = {'generation': 3, 'facts': 2, 'identity': 1, 'unmatched': 0}


@dataclass(frozen=True, slots=True)
class Window:
    started: str
    ended: str


def overlaps(left: Window, right: Window):
    return not (left.ended < right.started or right.ended < left.started)


def relative_name(capture, absolute):
    root = capture.root.rstrip('/') or '/'
    if absolute == root:
        return '.'
    prefix = root + '/'
    return absolute[len(prefix):] if absolute.startswith(prefix) else absolute


def blocking_gaps(capture):
    return tuple(sorted(gap for gap in capture.gaps if gap.blocking))


def relevant_gaps(capture, named_paths):
    """只保留可能让“目录中确无名字”这一结论失效的阻断缺口。

    有名字的句柄按其名字所在子树归因；失去名字的句柄没有路径，只有根级缺口
    （整棵树都没扫全）才足以怀疑漏项，子树缺口不能凭空牵连一个无路径的 inode。
    """
    gaps = blocking_gaps(capture)
    related = set()
    for gap in gaps:
        if gap.path == '.':
            related.add(gap)
            continue
        prefix = gap.path + '/'
        if any(path == gap.path or path.startswith(prefix) for path in named_paths):
            related.add(gap)
    return tuple(sorted(related))


def fact_conflict(group, handles):
    """目录条目与打开观测在链接数、分配块数上是否互相矛盾。"""
    scan = group.members[0]
    # 失去名字的句柄应观测到 nlink=0；任何非零链接数都与“孤儿”结论冲突。
    if any(handle.nlink != 0 for handle in handles):
        return True
    if any(handle.blocks != scan.blocks for handle in handles):
        return True
    if len({handle.blocks for handle in handles}) != 1:
        return True
    if group.conflicting:
        return True
    return False


def generation_token(handles):
    tokens = {handle.generation for handle in handles if handle.generation is not None}
    return next(iter(tokens)) if len(tokens) == 1 else None


def holder_rows(handles):
    """归并同一进程实例的多个描述符，给出值班员的联系顺序。"""
    holders = defaultdict(list)
    for handle in handles:
        holders[(handle.process, handle.pid)].append(handle)
    rows = []
    for (process, pid), owned in holders.items():
        windows = sorted((handle.started, handle.ended) for handle in owned)
        rows.append({'process': process, 'pid': str(pid), 'fds': sorted(handle.fd for handle in owned),
                     'window': [windows[0][0], windows[-1][1]],
                     'allocated': str(min(handle.allocated for handle in owned))})
    # 分配量大、持有描述符多的进程在前，值班员据此判断先找谁确认。
    return sorted(rows, key=lambda row: (-int(row['allocated']), -len(row['fds']), row['process'], int(row['pid'])))


def assess_orphan(inventory, identity, unlinked, window_ok, gaps):
    """对一组失去名字的句柄给出匹配依据、证据强度与待核原因。

    只有“目录中确无该 inode 的名字、时间窗相交、事实互证（或有可靠代次标识）、
    且无阻断缺口”时才不给待核原因，其分配量才计入确认合计。
    """
    reasons = set()
    if gaps:
        reasons.add('scan_gap')
    if not window_ok:
        reasons.add('window_apart')
    group = inventory.groups.get(identity)
    amount = min(handle.allocated for handle in unlinked)
    row = {'device': str(identity[0]), 'inode': str(identity[1]), 'allocated': str(amount),
           'holders': holder_rows(unlinked), 'window_aligned': window_ok,
           'gaps': [{'path': gap.path, 'code': gap.code} for gap in gaps]}

    token = generation_token(unlinked)
    if group is None:
        # 目录采集中没有该 inode 的任何名字，与“失去名字仍被持有”一致。
        if token is not None:
            row.update(match='generation', level=MATCH_LEVELS['generation'],
                       basis='代次标识一致，目录采集中无同设备号/inode 的名字，时间窗与缺口均无阻断')
        else:
            # 无代次标识：(dev, ino) 可能在文件删除后被新文件复用，无法证明是同一代次。
            reasons.add('inode_reuse')
            row.update(match='identity', level=MATCH_LEVELS['identity'],
                       basis='目录中无同设备号/inode 的名字，但缺少代次标识，无法排除 inode 已被复用')
        return row, reasons

    # 采集里仍能看到同 inode 的名字，与观测声明的“失去名字”相反。
    conflict = fact_conflict(group, unlinked)
    row['scan_paths'] = group.paths
    row['scan_allocated'] = str(group.allocated)
    if token is not None and not conflict:
        # 代次一致说明是同一个文件，却同时“无名字”和“有名字”，只能由窗口错开解释，归为复用待核保留人工判断。
        reasons.add('inode_reuse')
        row.update(match='generation', level=MATCH_LEVELS['generation'],
                   basis='代次标识一致但采集仍见同名条目，名字状态结论相反，需现场确认观测次序')
    elif conflict:
        reasons.add('inode_reuse')
        row.update(match='identity', level=MATCH_LEVELS['identity'],
                   basis='仅设备号与 inode 配对，链接数/分配块数存在出入，无法排除 inode 复用')
    else:
        reasons.add('inode_reuse')
        row.update(match='facts', level=MATCH_LEVELS['facts'],
                   basis='设备号/inode 配对且分配块数互证，但采集仍见同名条目且无代次标识')
    return row, reasons


def reconcile(inventory, manifest: OpenManifest):
    capture = inventory.capture
    if capture.origin != manifest.origin:
        raise Invalid('打开观测与采集的来源、挂载根和设备必须相同')
    scan_window = Window(capture.started, capture.ended)

    by_identity = defaultdict(list)
    for handle in manifest.handles:
        by_identity[handle.identity].append(handle)

    groups, totals = [], {'confirmed': 0, 'review': 0}
    reason_counts = defaultdict(int)
    named_handles = 0
    for identity, handles in sorted(by_identity.items()):
        window_ok = all(overlaps(scan_window, Window(handle.started, handle.ended)) for handle in handles)
        named, unlinked = [], []
        for handle in handles:
            (unlinked if handle.unlinked else named).append(handle)
        # 仍有名字的打开句柄：定位回目录采集即说明其分配量已在目录用量内，不重复计量。
        named_paths = []
        for handle in named:
            rel = relative_name(capture, handle.name)
            entry = inventory.paths.get(rel)
            if entry is not None and entry.identity == identity:
                named_handles += 1
                named_paths.append(rel)
        if not unlinked:
            continue

        gaps = relevant_gaps(capture, named_paths)
        row, reasons = assess_orphan(inventory, identity, unlinked, window_ok, gaps)
        row['named_paths'] = named_paths
        row['reasons'] = sorted(reasons)
        confirmed = not reasons
        row['status'] = 'confirmed' if confirmed else 'review'
        totals['confirmed' if confirmed else 'review'] += int(row['allocated'])
        for reason in reasons:
            reason_counts[reason] += 1
        groups.append(row)

    # 证据强、分配量大的组在前，待核组在后，方便值班员决定先找谁确认。
    groups.sort(key=lambda row: (row['status'] != 'confirmed', -row['level'], -int(row['allocated']), row['inode']))
    return {
        'capture': capture.summary(), 'manifest': manifest.summary(),
        'scan_window': [capture.started, capture.ended],
        'manifest_window': [manifest.started, manifest.ended],
        'named_handles': named_handles,
        'bytes': {key: str(value) for key, value in totals.items()},
        'review_reasons': {key: reason_counts.get(key, 0) for key in sorted(REASONS)},
        'reason_text': REASONS,
        'groups': groups,
    }
