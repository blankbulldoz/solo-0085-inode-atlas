"""机柜目录的轻量切换视图。

值班员在机柜目录之间切换时，只需要单个目录的四项口径（逐路径逻辑量、
已观测去重分配量、排他候选量、覆盖结论）与相交缺口，不需要目录文件明细，
也不需要整份目录导航。本模块的 :func:`cabinet_view` 与完整详情入口
``GET /api/footprint`` 共用 :func:`inodeatlas.footprint.tally`，因此同一采集、
同一目录的数字必然一致；响应额外回显采集与目录身份，并给出切回完整证据的
跳转身份 ``jump``。

负载与归属核验所用的确定性采集文档也集中在本模块，供
``python3 -m inodeatlas.verify cabinet`` 复现。
"""

from urllib.parse import urlencode

from .footprint import tally
from .scope import parent

LOAD_CABINETS = 32
LOAD_FILES_PER_CABINET = 128
BUDGET_RATIO = 0.20
SWITCH_COUNT = 16


def identity_block(identity, capture):
    """与 ``GET /api/captures`` 历史行同形的采集身份块。"""
    return {'id': identity, **capture.summary()}


def jump_link(identity, scope):
    """切回该目录完整证据的跳转身份：目标采集编号与目录路径都在链接里。"""
    return {'id': identity, 'scope': scope, 'endpoint': '/api/footprint',
            'href': '/?' + urlencode({'id': identity, 'scope': scope})}


def cabinet_board(inventory, identity, root):
    """列出 ``root`` 下的直属同设备目录（机柜列表），只含身份与名字。

    路径按完整分段精确匹配父级，绝不做字符串前缀匹配，因此
    ``cabinet-01`` 不会把 ``cabinet-010`` 之类的前缀近邻兄弟列入。
    """
    cabinets = [
        {'scope': path, 'name': path.rsplit('/', 1)[-1]}
        for path, entry in inventory.paths.items()
        if entry.kind == 'directory' and entry.dev == inventory.capture.device
        and path != root and parent(path) == root
    ]
    cabinets.sort(key=lambda row: row['scope'])
    return {'capture': identity_block(identity, inventory.capture), 'root': root,
            'count': len(cabinets), 'cabinets': cabinets}


def cabinet_view(inventory, identity, root):
    """单个机柜目录的轻量摘要。

    顶层平铺 ``tally`` 的全部字段，同时在 ``footprint`` 下保留同形对象，
    方便任何消费方与 ``/api/footprint`` 的 ``footprint`` 直接逐字段比对。
    """
    footprint = tally(inventory, root)
    payload = {**footprint,
               'name': '根目录' if root == '.' else root.rsplit('/', 1)[-1],
               'capture': identity_block(identity, inventory.capture),
               'jump': jump_link(identity, root)}
    payload['footprint'] = footprint
    return payload


# ---------------------------------------------------------------------------
# 确定性核验负载
# ---------------------------------------------------------------------------

def _entry(path, ino, *, kind='file', links=1, size=4096, blocks=8, dev=42,
           ts=1733400000_000000000):
    return {'path': path, 'kind': kind, 'dev': dev, 'ino': ino, 'nlink': links,
            'size': size, 'blocks': blocks, 'mtime_ns': ts, 'ctime_ns': ts}


def _document(*, source, root, device, entries, gaps,
              started='2026-12-08T01:00:00+00:00', ended='2026-12-08T01:05:00+00:00'):
    return {'version': 1, 'source': source, 'root': root, 'device': device,
            'started': started, 'ended': ended, 'entries': entries, 'gaps': gaps}


def cabinet_load_document():
    """32 个直属机柜目录的负载采集。

    每目录 128 个本名文件（各自的主名）与 128 个来自相邻目录的硬链接名：
    机柜 ``i`` 的第 ``k`` 个本名文件与机柜 ``i+1`` 中的
    ``link-from-i-k`` 是同一 inode（2 个名字、nlink=2、事实一致），
    形成覆盖整圈邻目录的跨目录共享组。每目录恰好 256 个普通文件条目。
    """
    n, per = LOAD_CABINETS, LOAD_FILES_PER_CABINET
    entries = [_entry('.', 1, kind='directory')]
    for i in range(1, n + 1):
        cabinet = f'cabinet-{i:02d}'
        entries.append(_entry(cabinet, 100 + i, kind='directory'))
        nxt = i % n + 1
        for k in range(per):
            inode = 50000 + (i - 1) * per + k
            entries.append(_entry(f'{cabinet}/own-{k:03d}', inode, links=2))
            entries.append(_entry(f'cabinet-{nxt:02d}/link-from-{i:02d}-{k:03d}',
                                  inode, links=2))
    return _document(source='cabinet-ring-load', root='/srv/cabinet-ring-load',
                     device=42, entries=entries, gaps=[])


def cabinet_attribution_document():
    """四类归属核验场景合在一份采集里：

    - 仅名字前缀接近的兄弟目录 ``pref-01 / pref-010 / pref-01-backup / pref-02``；
    - 跨目录共享组 ``share-a`` 与 ``share-b``（同 inode 两个名字）；
    - 自洽可计的 ``solo-ok``（排他量非零对照）；
    - 只影响 ``gap-only`` 与 ``gapped-with-files`` 的阻断缺口，
      以及不受牵连的 ``gapped-clean``。
    """
    entries = [_entry('.', 1, kind='directory')]
    # 前缀近邻兄弟：每个目录只有一个文件，逻辑量/分配量各不相同。
    prefix_cases = [('pref-01', 9001, 1_000, 8),
                    ('pref-010', 9010, 10_000, 16),
                    ('pref-01-backup', 9011, 100_000, 128),
                    ('pref-02', 9002, 2_000, 8)]
    for name, inode, size, blocks in prefix_cases:
        entries.append(_entry(name, 2000 + inode, kind='directory'))
        entries.append(_entry(f'{name}/data.bin', inode, links=1, size=size, blocks=blocks))
    # 跨目录共享组：同一 inode 在两个机柜各有一个名字，事实完全一致。
    entries.append(_entry('share-a', 3001, kind='directory'))
    entries.append(_entry('share-b', 3002, kind='directory'))
    shared_facts = dict(links=2, size=5_000_000, blocks=20_480)
    entries.append(_entry('share-a/Shared.bin', 7001, **shared_facts))
    entries.append(_entry('share-b/Shared-copy.bin', 7001, **shared_facts))
    # 组内全部名字都在本目录且链接数对齐：排他候选应计入。
    entries.append(_entry('solo-ok', 3101, kind='directory'))
    entries.append(_entry('solo-ok/only.bin', 8001, links=1, size=1_234, blocks=4))
    # 只影响单个目录的阻断缺口（缺口路径就是该目录本身）。
    entries.append(_entry('gap-only', 3201, kind='directory'))
    # 带文件但内部有深度截断缺口的目录：分配仍可见，排他因缺口阻断。
    entries.append(_entry('gapped-with-files', 3301, kind='directory'))
    entries.append(_entry('gapped-with-files/ok.bin', 8100, links=1, size=4_096, blocks=8))
    entries.append(_entry('gapped-with-files/deep', 3302, kind='directory'))
    # 干净对照目录。
    entries.append(_entry('gapped-clean', 3401, kind='directory'))
    entries.append(_entry('gapped-clean/clean.bin', 8200, links=1, size=7_777, blocks=16))
    gaps = [{'path': 'gap-only', 'code': 'unreadable'},
            {'path': 'gapped-with-files/deep', 'code': 'depth_limit'}]
    entries = [{**entry, 'dev': 77} for entry in entries]
    return _document(source='cabinet-attribution', root='/srv/cabinet-attribution',
                     device=77, entries=entries, gaps=gaps)


def cabinet_partition_document(tag, device, size, blocks):
    """两个不同分区（不同根设备、不同源、不同根路径）下的同名子目录 ``same-cab``。

    单份采集只覆盖一个根设备，跨设备挂载点按边界跳过且不向下遍历，因此
    “两个分区下的同名子目录”在证据模型里是两份同源体系下的独立采集，
    视图必须用采集编号 + 目录精确路径区分归属。
    """
    entries = [_entry('.', 1, kind='directory', dev=device),
               _entry('same-cab', 2, kind='directory', dev=device),
               _entry(f'same-cab/partition-{tag}.dat', 55_000 + device, links=1,
                      size=size, blocks=blocks, dev=device)]
    return _document(source=f'partition-{tag}', root=f'/mnt/partition-{tag}',
                     device=device, entries=entries, gaps=[])
