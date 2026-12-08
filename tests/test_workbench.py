"""验收工作台：试算结果等价性、缓存隔离、重启首次请求与请求级时延。"""

import json
import statistics
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import Request, urlopen

from inodeatlas.catalog import Catalog
from inodeatlas.encoding import encode
from inodeatlas.httpd import DeskServer, Handler
from inodeatlas.index import Inventory
from inodeatlas.reclaim import estimate
from inodeatlas.service import SpaceDesk

PARTITIONS = 32
INODES = 4096
PAIRS = PARTITIONS // 2
GROUP_SIZE = INODES // PAIRS
NAMED = 2


def capture(source, *, device=42, relations=None, gaps=()):
    """生成 32 分区、4096 个 inode、每组两个名字分在邻区的采集证据。

    ``relations`` 逐组给出该 inode 的链接数，用于构造链接关系不同的两份采集。
    """
    entries = [entry('.', 'directory', 1, 1, device)]
    entries += [entry(f'p{index:02d}', 'directory', 10 + index, 1, device) for index in range(PARTITIONS)]
    ino = 1000
    for pair in range(PAIRS):
        left, right = partition(pair)
        for slot in range(GROUP_SIZE):
            ino += 1
            nlink = NAMED if relations is None else relations(pair)
            for scope in (left, right):
                entries.append(file_entry(f'{scope}/f{slot:04d}.dat', ino, nlink, device, slot))
    return {'version': 1, 'source': source, 'root': '/srv/atlas-accept', 'device': device,
            'started': '2026-12-08T02:00:00Z', 'ended': '2026-12-08T02:00:30Z',
            'entries': entries, 'gaps': list(gaps)}


def partition(pair):
    return f'p{2 * pair:02d}', f'p{2 * pair + 1:02d}'


def entry(path, kind, ino, nlink, device, blocks=0):
    return {'path': path, 'kind': kind, 'dev': device, 'ino': ino, 'nlink': nlink, 'size': 0,
            'blocks': blocks, 'mtime_ns': 100, 'ctime_ns': 100}


def file_entry(path, ino, nlink, device, slot, blocks=16):
    value = entry(path, 'file', ino, nlink, device, blocks)
    value.update(size=8192)
    return value


def schedule():
    """前八组相邻分区的左保留、两区全选、右保留，共 24 次串行试算。"""
    rows = []
    for pair in range(8):
        left, right = partition(pair)
        rows += [[left], [left, right], [right]]
    return rows


def baseline_plan(catalog, identity, scopes):
    """冻结基线的逐请求重算：完整读取并重新解析采集后才试算。"""
    inventory = Inventory(catalog.read(identity))
    return estimate(inventory, inventory.selection(scopes))


class Desk:
    """在独立临时目录启动生产入口，返回端口与编号。

    ``optimized=False`` 时用起点基线的原样重算：每个请求完整读取、重新解析采集后试算，
    但通过同一个生产 HTTP 入口与线程服务，保证两版同机同入口。
    """

    def __init__(self, *, optimized=True):
        self.work = TemporaryDirectory(prefix='atlas-accept-')
        self.path = Path(self.work.name) / 'catalog.sqlite3'
        self.optimized = optimized

    def __enter__(self):
        self.catalog = Catalog(self.path)
        desk = SpaceDesk(self.catalog)
        if not self.optimized:
            desk = BaselineDesk(self.catalog)
        self.server = DeskServer(0, desk)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exception):
        self.server.shutdown()
        self.thread.join()
        self.work.cleanup()

    def publish(self, document):
        self._document = document
        return self.catalog.import_capture(document)['id']

    @property
    def identity(self):
        return self.catalog.import_capture(self._document)['id']

    def post(self, scopes, identity=None):
        body = json.dumps({'id': identity or self.identity, 'scopes': scopes}).encode()
        request = Request(f'http://127.0.0.1:{self.server.server_port}/api/reclaim', data=body,
                          headers={'Content-Type': 'application/json'})
        started = time.perf_counter()
        with urlopen(request, timeout=30) as response:
            payload = response.read()
        result = json.loads(payload)  # 时延包含接收并解析整个结果
        return time.perf_counter() - started, result


class BaselineDesk:
    """冻结基线的请求语义：每次试算都重新读取并完整解析采集，不做任何复用。"""

    def __init__(self, catalog):
        self.catalog = catalog

    def plan(self, identity, scopes):
        inventory = Inventory(self.catalog.read(identity))
        return estimate(inventory, inventory.selection(scopes))


class ReclaimTest(unittest.TestCase):
    def setUp(self):
        self.document = capture('atlas-accept')
        self.work = TemporaryDirectory(prefix='atlas-accept-')
        self.catalog = Catalog(Path(self.work.name) / 'catalog.sqlite3')
        self.identity = self.catalog.import_capture(self.document)['id']
        self.desk = SpaceDesk(self.catalog)

    def tearDown(self):
        self.work.cleanup()

    def test_every_trial_matches_frozen_baseline(self):
        for scopes in schedule():
            expected = encode(baseline_plan(self.catalog, self.identity, scopes))
            self.assertEqual(encode(self.desk.plan(self.identity, scopes)), expected, scopes)

    def test_adjacent_selection_preserves_groups_names_and_reasons(self):
        rows = schedule()
        left_only, both, right_only = (self.desk.plan(self.identity, scopes) for scopes in rows[:3])
        self.assertEqual(left_only['bytes']['candidate'], '0')
        self.assertEqual(left_only['bytes']['retained'], str(GROUP_SIZE * 8192))
        self.assertEqual(both['bytes']['candidate'], str(GROUP_SIZE * 8192))
        self.assertEqual(right_only['bytes']['retained'], str(GROUP_SIZE * 8192))
        self.assertEqual([row['roots'] for row in (left_only, both, right_only)],
                         [('p00',), ('p00', 'p01'), ('p01',)])
        for row, state in ((left_only, 'retained'), (both, 'candidate'), (right_only, 'retained')):
            self.assertEqual({group['state'] for group in row['groups']}, {state})
            self.assertEqual(len(row['groups']), GROUP_SIZE)
        # 组归属与原始名字在任何选区下都不变
        names = {group['inode']: group['paths'] for group in both['groups']}
        for group in left_only['groups']:
            self.assertEqual(set(group['paths']), set(names[group['inode']]))
            self.assertEqual(group['selected'], tuple(p for p in group['paths'] if p.startswith('p00/')))
        for group in right_only['groups']:
            self.assertEqual(set(group['paths']), set(names[group['inode']]))

    def test_selection_change_cannot_inherit_previous_conditions(self):
        left, right = partition(0)
        both = self.desk.plan(self.identity, [left, right])
        lone = self.desk.plan(self.identity, [left])
        self.assertEqual(both['bytes']['candidate'], str(GROUP_SIZE * 8192))
        self.assertEqual(lone['bytes']['candidate'], '0')
        self.assertEqual(lone['bytes']['retained'], str(GROUP_SIZE * 8192))
        # 再次全选必须恢复候选，不能被上一次单选结果污染
        again = self.desk.plan(self.identity, [left, right])
        self.assertEqual(encode(again), encode(both))

    def test_duplicate_and_overlapping_ranges_are_merged(self):
        left, right = partition(0)
        duplicate = self.desk.plan(self.identity, [left, right, left, right])
        overlapped = self.desk.plan(self.identity, [left, right, '.'])
        self.assertEqual(duplicate['roots'], (left, right))
        self.assertEqual(overlapped['roots'], ('.',))
        self.assertEqual(duplicate['bytes']['candidate'], str(GROUP_SIZE * 8192))
        self.assertEqual(encode(overlapped), encode(self.desk.plan(self.identity, ['.'])))

    def test_intersecting_gaps_withdraw_only_reachable_groups(self):
        document = capture('atlas-accept-gaps', gaps=[
            {'path': 'p00', 'code': 'unreadable'},       # 命中 p00 自身范围及 p01 的邻区祖先关系
            {'path': 'p06/sub', 'code': 'unreadable'},   # 仅命中 p06 范围
        ])
        identity = self.catalog.import_capture(document)['id']
        # 与缺口相交的分区：即使两区全选也必须撤回候选资格
        withdrawn = {}
        for pair in (0, 3):
            left, right = partition(pair)
            plan = self.desk.plan(identity, [left, right])
            self.assertEqual({group['state'] for group in plan['groups']}, {'partial'})
            self.assertEqual(plan['bytes']['candidate'], '0')
            self.assertEqual(plan['bytes']['partial'], str(GROUP_SIZE * 8192))
            withdrawn[pair] = plan
        # 未与缺口相交的分区仍保留候选资格
        for pair in (1, 15):
            left, right = partition(pair)
            plan = self.desk.plan(identity, [left, right])
            self.assertEqual({group['state'] for group in plan['groups']}, {'candidate'})
            self.assertEqual(plan['bytes']['candidate'], str(GROUP_SIZE * 8192))
            self.assertFalse(plan['partial'])
        self.assertTrue(withdrawn[0]['partial'] and withdrawn[3]['partial'])
        self.assertEqual({gap['code'] for gap in withdrawn[0]['gaps']}, {'unreadable'})
        # 重复范围不得放大阻断量或候选量
        repeated = self.desk.plan(identity, ['p00', 'p01', 'p00', 'p01'])
        self.assertEqual(repeated['roots'], ('p00', 'p01'))
        self.assertEqual(encode(repeated), encode(withdrawn[0]))

    def test_device_boundary_gap_is_reported_but_not_blocking(self):
        document = capture('atlas-accept-boundary')
        document['entries'].append(entry('p31/mounted', 'directory', 900, 1, 89))
        document['gaps'] = [{'path': 'p31/mounted', 'code': 'device_boundary'}]
        identity = self.catalog.import_capture(document)['id']
        plan = self.desk.plan(identity, ['p31'])
        self.assertFalse(plan['partial'])
        self.assertEqual({group['state'] for group in plan['groups']}, {'retained'})
        self.assertEqual(plan['bytes']['retained'], str(GROUP_SIZE * 8192))
        self.assertEqual(plan['gaps'], [{'path': 'p31/mounted', 'code': 'device_boundary'}])

    def test_gap_scope_withdrawn_but_duplicate_keeps_matching_amounts(self):
        document = capture('atlas-accept-gaps2', gaps=[{'path': 'p04/deep', 'code': 'entry_limit'}])
        identity = self.catalog.import_capture(document)['id']
        for scopes in ([['p04'], ['p04', 'p05'], ['p04', 'p04']]):
            expected = encode(baseline_plan(self.catalog, identity, scopes))
            self.assertEqual(encode(self.desk.plan(identity, scopes)), expected, scopes)

    def test_restart_first_trial_is_correct(self):
        restarted = SpaceDesk(Catalog(Path(self.work.name) / 'catalog.sqlite3'))
        scopes = schedule()[1]
        self.assertEqual(encode(restarted.plan(self.identity, scopes)),
                         encode(baseline_plan(self.catalog, self.identity, scopes)))

    def test_alternating_captures_never_splice(self):
        other = capture('atlas-accept-alt', relations=lambda pair: 3 if pair < 8 else 2)['entries']
        changed = {**self.document, 'entries': other, 'ended': '2026-12-08T03:00:00Z'}
        other_id = self.catalog.import_capture(changed)['id']
        for pair in range(8):
            scopes = [partition(pair)[0], partition(pair)[1]]
            for _ in range(2):
                self.assertEqual(encode(self.desk.plan(self.identity, scopes)),
                                 encode(baseline_plan(self.catalog, self.identity, scopes)))
                self.assertEqual(encode(self.desk.plan(other_id, scopes)),
                                 encode(baseline_plan(self.catalog, other_id, scopes)))
        # 链接数声明为 3 的组必须显示未观测链接，不能借缓存里的 2 链接结果
        group = self.desk.plan(other_id, ['.'])['groups'][0]
        self.assertEqual(group['state'], 'unseen')
        self.assertEqual(group['unseen_links'], '1')


class RequestLatencyTest(unittest.TestCase):
    """两版同机、同一证据、同样预热后，各跑 3 轮、每轮 24 次串行试算。"""

    ROUNDS = 3
    WARMUP = 2

    def setUp(self):
        self._log_message = Handler.log_message
        Handler.log_message = lambda *args, **kwargs: None

    def tearDown(self):
        Handler.log_message = self._log_message

    def test_optimized_median_within_65_percent_of_baseline(self):
        document = capture('atlas-latency')
        rows = schedule()
        with Desk(optimized=False) as baseline, Desk(optimized=True) as optimized:
            baseline_identity = baseline.publish(document)
            optimized_identity = optimized.publish(document)
            self.assertEqual(baseline_identity, optimized_identity)

            def measure(post, identity):
                for scopes in [rows[0]] * self.WARMUP:
                    post(scopes, identity)
                samples = []
                for _ in range(self.ROUNDS):
                    samples += [post(scopes, identity)[0] for scopes in rows]
                return statistics.median(samples)

            # 交替两版测量，减少机器状态漂移对比例的影响
            medians = {'baseline': [], 'optimized': []}
            for _ in range(2):
                medians['baseline'].append(measure(baseline.post, baseline_identity))
                medians['optimized'].append(measure(optimized.post, optimized_identity))
            baseline_ms = statistics.median(medians['baseline'])
            optimized_ms = statistics.median(medians['optimized'])
            ratio = optimized_ms / baseline_ms
            self.assertLessEqual(
                ratio, 0.65,
                f'完整响应中位时延 {optimized_ms * 1000:.2f}ms 相对基线 {baseline_ms * 1000:.2f}ms 为 {ratio:.1%}')


if __name__ == '__main__':
    unittest.main()
