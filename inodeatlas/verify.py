"""在临时目录演练工作台公开入口，输出可复核的证据摘要。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .catalog import Catalog
from .httpd import DeskServer
from .index import Inventory
from .reclaim import estimate
from .scope import normalize
from .service import SpaceDesk

REPO_ROOT = Path(__file__).resolve().parent.parent

JOINT_SNAPSHOT = 'snap-20261208-stage-hold'
JOINT_OTHER_SNAPSHOT = 'snap-20261209-other-path'


def exchange(server, path, *, query=None, body=None):
    if query:
        path += '?' + urlencode(query)
    url = f'http://127.0.0.1:{server.server_port}{path}'
    contents = None if body is None else json.dumps(body).encode()
    request = Request(url, data=contents, headers={'Content-Type': 'application/json'} if contents else {})
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        with error:
            return error.code, error.read()


def request(server, path, *, status=200, **kwargs):
    code, data = exchange(server, path, **kwargs)
    if code != status:
        raise RuntimeError(f'{path} 返回 {code}，预期 {status}：{data!r}')
    return json.loads(data)


def expect(condition, description):
    if not condition:
        raise RuntimeError(description)


def command_document(command):
    return json.loads(subprocess.run(command, capture_output=True, check=True).stdout)


def collect(root):
    left, right = root / 'east', root / 'west'
    left.mkdir(parents=True)
    right.mkdir()
    (left / 'segment').write_bytes(b'A' * 8192)
    os.link(left / 'segment', right / 'reference')
    (left / 'shortcut').symlink_to(right, target_is_directory=True)
    with (right / 'sparse').open('wb') as file:
        file.seek(1024 * 1024)
        file.write(b'.')
    cmd = [sys.executable, '-m', 'inodeatlas', 'collect', str(root), '--source', 'atlas-local']
    observed = command_document(cmd)
    clipped = command_document(cmd + ['--depth', '0'])
    paths = {entry['path']: entry for entry in observed['entries']}
    expect(paths['east/segment']['ino'] == paths['west/reference']['ino'], '硬链接身份应相同')
    expect(paths['east/shortcut']['kind'] == 'symlink' and len(paths) == 7, '符号链接不得进入遍历')
    expect(paths['west/sparse']['size'] == 1_048_577, '稀疏文件逻辑长度须保留')
    expect(clipped['gaps'] == [{'path': '.', 'code': 'depth_limit'}], '深度上限须留下根缺口')
    return observed, paths['west/sparse']


def run_workflows(work):
    observed, sparse = collect(work / 'observed')
    yield 'collect', {'entries': len(observed['entries']), 'sparse_size': sparse['size'], 'blocks': sparse['blocks']}
    with DeskServer(0, SpaceDesk(Catalog(work / 'desk.sqlite3'))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield from web_flows(server, observed, work)
        finally:
            server.shutdown()
            thread.join()
    yield 'joint', joint_checks(work)


def web_flows(server, observed, work):
    receipt = request(server, '/api/captures', body=observed, status=201)
    duplicate = request(server, '/api/captures', body=observed)
    broken = {**observed, 'entries': observed['entries'][1:]}
    request(server, '/api/captures', body=broken, status=400)
    history = request(server, '/api/captures')
    expect(duplicate == {**receipt, 'created': False} and len(history) == 1, '应幂等拒绝无效证据')
    yield 'import', {'history': len(history), 'duplicate': duplicate['created']}
    demos = request(server, '/api/demo', body={})
    code, html = exchange(server, '/')
    expect(code == 200 and '目录用量' in html.decode() and len(demos) == 2, '演示须与 HTML 工作台相连')
    expect(all(not row['created'] for row in request(server, '/api/demo', body={})), '演示装载必须幂等')
    yield 'demo', {'captures': len(demos), 'html': len(html)}
    before, after = (row['id'] for row in demos)
    result = request(server, '/api/footprint', query={'id': after})
    total = result['footprint']
    expect(total['partial'] and total['exclusive'] == '0' and int(total['logical']) > int(total['allocated']),
           '逻辑量、分配量及部分观测需体现不同口径')
    request(server, '/api/footprint', query={'id': after, 'scope': 'mounted'}, status=400)
    yield 'browse', total
    ranking = [row['scope'] for row in result['children']]
    expect(ranking == ['staging', 'retained', 'scratch'], '按排他量排序并限制同设备子目录')
    yield 'rank', {'scopes': ranking}
    trace = request(server, '/api/trace', query={'id': after, 'path': 'scratch/index.bin'})
    request(server, '/api/trace', query={'id': after, 'path': 'scratch/shortcut'}, status=400)
    expect(trace['unseen_links'] == '1', '未观测的根外链接必须保留')
    yield 'trace', trace
    plan = request(server, '/api/reclaim', body={'id': after, 'scopes': ['staging', 'retained', 'retained/week-48']})
    lone = request(server, '/api/reclaim', body={'id': after, 'scopes': ['staging']})
    expect(plan['bytes']['candidate'] == '88080384' and lone['bytes']['retained'] == '16777216',
           '联合选择须识别跨目录的最后一组链接')
    expect(len(plan['roots']) == 2, '重叠范围须归并')
    yield 'plan', plan['bytes']
    drift = request(server, '/api/contrast', query={'before': before, 'after': after})
    request(server, '/api/contrast', query={'before': receipt['id'], 'after': after}, status=400)
    expect(drift['partial'] and drift['delta']['allocated'] == '16777216', '差分须处理不可比较证据和缺口')
    yield 'contrast', {'delta': drift['delta'], 'changes': len(drift['changes'])}
    scope = request(server, '/api/receipt', query={'id': after, 'scope': 'retained'})
    expect(scope['capture_id'] == after and scope['assessment']['bytes']['candidate'] == '2097152', '审阅单须可核对同一采集口径')
    yield 'receipt', {'scope': scope['footprint']['scope'], 'candidate': scope['assessment']['bytes']['candidate']}
    status, raw = exchange(server, '/api/evidence', query={'id': after})
    path = work / 'transfer.json'
    path.write_bytes(raw)
    transfer = command_document([sys.executable, '-m', 'inodeatlas', 'ingest', str(path),
                                 '--catalog', str(work / 'receiver.sqlite3')])
    expect(status == 200 and transfer['id'] == after and transfer['created'], '导出证据须在独立工作台恢复同一编号')
    yield 'transfer', transfer


class CountingCatalog(Catalog):
    """统计每次完整采集读取，验证联合生成期间每份分区最多读一次。"""

    def __init__(self, path):
        super().__init__(path)
        self.reads = {}

    def read(self, identity):
        self.reads[identity] = self.reads.get(identity, 0) + 1
        return super().read(identity)


def collect_evidence(root, source, out_path, *extra):
    cmd = [sys.executable, '-m', 'inodeatlas', 'collect', str(root), '--source', source, *extra]
    proc = subprocess.run(cmd, capture_output=True, cwd=str(REPO_ROOT))
    expect(proc.returncode == 0, f'真实采集失败：{proc.stderr.decode()}')
    out_path.write_bytes(proc.stdout)
    return json.loads(proc.stdout), proc.stdout


def ingest_evidence(path, catalog_path):
    proc = subprocess.run([sys.executable, '-m', 'inodeatlas', 'ingest', str(path),
                           '--catalog', str(catalog_path)], capture_output=True, cwd=str(REPO_ROOT))
    expect(proc.returncode == 0, f'证据导入失败：{proc.stderr.decode()}')
    return json.loads(proc.stdout)


def cli_joint(catalog_path, *args):
    proc = subprocess.run([sys.executable, '-m', 'inodeatlas', 'joint', '--catalog', str(catalog_path), *args],
                         capture_output=True, cwd=str(REPO_ROOT))
    expect(proc.returncode == 0, f'联合 CLI 失败：{proc.stderr.decode()}')
    return json.loads(proc.stdout)


def group_map(plan):
    return {group['inode']: {'state': group['state'], 'allocated': group['allocated'],
                             'paths': set(group['paths'])} for group in plan['groups']}


def build_stage_hold_fixture(base):
    """跨区硬链接一组 + 单独稀疏文件 + 指向另一分区的符号链接。"""
    vol = base / 'vol'
    stage, hold = vol / 'stage', vol / 'hold'
    (stage / 'cross').mkdir(parents=True)
    (hold / 'cross').mkdir(parents=True)
    link_stage = stage / 'cross' / 'link-stage'
    link_stage.write_bytes(b'X' * 262_144)
    os.link(link_stage, hold / 'cross' / 'link-hold')
    with (stage / 'sparse.bin').open('wb') as handle:
        handle.seek(1024 * 1024)
        handle.write(b'.')
    os.symlink(str(hold), stage / 'to-hold')
    (hold / 'keep.dat').write_bytes(b'H' * 4096)
    return vol, stage, hold, link_stage, stage / 'sparse.bin'


def joint_checks(work):
    """端到端复核跨分区联合试算：一致性、溯源、三类证据不足、冻结与读取纪律。"""
    jdir = work / 'joint'
    jdir.mkdir(parents=True, exist_ok=True)
    vol, stage, hold, link_stage, sparse = build_stage_hold_fixture(jdir)
    db = jdir / 'joint.sqlite3'

    # 三份真实采集：两份分区（分别带共同快照标识与不带标识两种）与验收用全根采集。
    stage_v1_doc, stage_v1_raw = collect_evidence(stage, 'shift-stage', jdir / 'stage-v1.json')
    hold_v1_doc, hold_v1_raw = collect_evidence(hold, 'shift-hold', jdir / 'hold-v1.json')
    full_v1_doc, _ = collect_evidence(vol, 'snapshot-full-root', jdir / 'full-v1.json')
    stage_a_doc, stage_a_raw = collect_evidence(stage, 'shift-stage', jdir / 'stage-a.json',
                                                '--snapshot', JOINT_SNAPSHOT)
    hold_a_doc, hold_a_raw = collect_evidence(hold, 'shift-hold', jdir / 'hold-a.json',
                                              '--snapshot', JOINT_SNAPSHOT)
    full_a_doc, _ = collect_evidence(vol, 'snapshot-full-root', jdir / 'full-a.json',
                                     '--snapshot', JOINT_SNAPSHOT)
    expect(stage_a_doc['version'] == 2 and stage_a_doc['snapshot'] == JOINT_SNAPSHOT,
           '采集器应能记录共同快照标识（格式 2）')

    ids = {}
    for name, filename in (('stage_v1', 'stage-v1.json'), ('hold_v1', 'hold-v1.json'),
                           ('full_v1', 'full-v1.json'), ('stage_a', 'stage-a.json'),
                           ('hold_a', 'hold-a.json'), ('full_a', 'full-a.json')):
        receipt = ingest_evidence(jdir / filename, db)
        ids[name] = receipt['id']

    catalog = CountingCatalog(db)
    server = DeskServer(0, SpaceDesk(catalog))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 验收 oracle：全根采集对同一挂接并集的单采集试算（单独计量，不参与联合输入）。
        oracle_inventory = Inventory(catalog.read(ids['full_v1']))
        oracle = estimate(oracle_inventory, normalize(('stage', 'hold')))
        oracle_candidate = oracle['bytes']['candidate']
        catalog.reads.clear()

        # 健康联立：两份带同一快照标识的分区采集，挂接范围 stage/hold。
        j1 = request(server, '/api/joint', status=201, body={
            'snapshot': JOINT_SNAPSHOT,
            'parts': [{'id': ids['stage_a'], 'mount': 'stage'},
                      {'id': ids['hold_a'], 'mount': 'hold'}]})
        expect(j1['status'] == 'complete' and j1['cleanable'] is True and j1['blocker_codes'] == [],
               f'同快照两分区联立应完整：{j1.get("blockers")}')
        expect(j1['snapshot'] == JOINT_SNAPSHOT and set(j1['roots']) == {'stage', 'hold'},
               '联合单须绑定快照与规范挂接范围')
        expect(catalog.reads.get(ids['stage_a']) == 1 and catalog.reads.get(ids['hold_a']) == 1,
               f'生成联合单期间每份完整采集只能读一次：{catalog.reads}')
        healthy_reads = dict(catalog.reads)

        # 向后兼容：不带快照标识的格式 1 真实采集也能联立，且同样与全根 oracle 一致。
        j_v1 = request(server, '/api/joint', status=201, body={
            'snapshot': JOINT_SNAPSHOT,
            'parts': [{'id': ids['stage_v1'], 'mount': 'stage'},
                      {'id': ids['hold_v1'], 'mount': 'hold'}]})
        expect(j_v1['status'] == 'complete' and j_v1['bytes']['candidate'] == oracle_candidate
               and group_map(j_v1) == group_map(oracle),
               '格式 1 分区采集的联合结果也必须与全根试算一致')
        expect(any(warning['code'] == 'snapshot_unbound' for warning in j_v1['warnings']),
               '未绑定快照的证据应给出身份仅由请求声明的提示')

        cross_inode = next(e['ino'] for e in stage_a_doc['entries'] if e['path'] == 'cross/link-stage')
        cross_alloc = link_stage.stat().st_blocks * 512
        sparse_alloc = sparse.stat().st_blocks * 512
        keep_alloc = (hold / 'keep.dat').stat().st_blocks * 512
        expected_candidate = str(cross_alloc + sparse_alloc + keep_alloc)
        expect(j1['bytes']['candidate'] == expected_candidate == oracle_candidate,
               f'联合候选量 {j1["bytes"]["candidate"]} 须等于全根 oracle {oracle_candidate}（期望 {expected_candidate}）')
        expect(group_map(j1) == group_map(oracle), '联合分组的状态、分配与统一路径集合须与全根试算逐项一致')

        cross_row = next(g for g in j1['groups'] if g['inode'] == str(cross_inode))
        expect(cross_row['state'] == 'candidate' and cross_row['allocated'] == str(cross_alloc),
               '跨区硬链接组应在联立后成为候选且空间只计一次')
        expect(set(cross_row['paths']) == {'stage/cross/link-stage', 'hold/cross/link-hold'},
               '跨区两个名字须平移到统一命名空间')
        evidence_by_path = {item['path']: item for item in cross_row['path_evidence']}
        expect(evidence_by_path['stage/cross/link-stage']['capture_id'] == ids['stage_a']
               and evidence_by_path['stage/cross/link-stage']['local_path'] == 'cross/link-stage',
               'stage 侧名字必须能追到 stage 原采集与采集内路径')
        expect(evidence_by_path['hold/cross/link-hold']['capture_id'] == ids['hold_a']
               and evidence_by_path['hold/cross/link-hold']['local_path'] == 'cross/link-hold',
               'hold 侧名字必须能追到 hold 原采集与采集内路径')
        expect(set(j1['source_capture_ids']) == {ids['stage_a'], ids['hold_a']}, '联合单须登记两个源采集身份')
        expect(j1['metrics']['cross_zone_groups'] == 1 and j1['metrics']['groups'] == 3,
               '应只有一组跨区链接，且三组普通文件（跨链、稀疏、独立文件）')
        sparse_row = next(g for g in j1['groups'] if 'stage/sparse.bin' in g['paths'])
        expect(sparse_row['allocated'] == str(sparse_alloc) and sparse_row['state'] == 'candidate',
               '单独稀疏文件按已观测分配（块）计入而非逻辑长度')
        expect(j1['entries']['by_kind']['symlink'] == 1
               and any(item['path'] == 'stage/to-hold' for item in j1['entries']['symlinks']),
               '指向另一分区的符号链接须保留为符号链接条目')
        expect(all(not path.endswith('to-hold') for group in j1['groups'] for path in group['paths']),
               '符号链接不得进入硬链接文件组或字节计量')

        # 冻结与并发：另一窗口以同路径的新时间窗采集导入同一目录数据库。
        refresh_doc, _ = collect_evidence(stage, 'shift-stage', jdir / 'stage-refresh.json',
                                         '--snapshot', JOINT_SNAPSHOT)
        refresh_receipt = ingest_evidence(jdir / 'stage-refresh.json', db)
        expect(refresh_receipt['created'] is True and refresh_receipt['id'] != ids['stage_a'],
               '同路径新快照窗口须得到新的采集身份，历史只增不改')
        j1_reopen = request(server, '/api/joint', query={'id': j1['id']})
        expect(j1_reopen == j1, '并发导入新快照后，原联合引用下的结果必须保持一致')
        code, raw = exchange(server, '/api/evidence', query={'id': ids['stage_a']})
        expect(code == 200 and json.loads(raw) == stage_a_doc, 'stage 原始证据须仍可独立打开且内容不变')
        code, raw = exchange(server, '/api/evidence', query={'id': ids['hold_a']})
        expect(code == 200 and json.loads(raw) == hold_a_doc, 'hold 原始证据须仍可独立打开且内容不变')
        history = request(server, '/api/captures')
        history_ids = {row['id'] for row in history}
        expect({ids['stage_a'], ids['hold_a'], refresh_receipt['id']} <= history_ids,
               '历史中两个源采集与新导入快照都须可复查')
        cli_reopen = cli_joint(db, '--get', j1['id'])
        expect(cli_reopen == j1 and cli_reopen['source_capture_ids'] == j1['source_capture_ids'],
               'CLI 重开原联合单须得到同一冻结结果与两个源采集身份')
        cli_same = cli_joint(db, '--snapshot', JOINT_SNAPSHOT,
                             '--part', f"{ids['stage_a']}:stage", '--part', f"{ids['hold_a']}:hold")
        expect(cli_same['id'] == j1['id'] and cli_same['status'] == 'complete',
               '相同联立请求应引用同一冻结联合单')
        code, sheet_raw = exchange(server, '/api/joint-receipt', query={'id': j1['id']})
        expect(code == 200 and json.loads(sheet_raw) == j1, '联合试算单须可原样下载复查')
        joints = request(server, '/api/joints')
        expect(any(row['id'] == j1['id'] and row['status'] == 'complete' for row in joints),
               '联合单历史须可列出并标注完整状态')

        # 故障一：带深度缺口的 stage 采集（depth=1，cross 分支被截断），仍属同一快照。
        gap_doc, _ = collect_evidence(stage, 'shift-stage', jdir / 'stage-gap.json',
                                      '--depth', '1', '--snapshot', JOINT_SNAPSHOT)
        gap_receipt = ingest_evidence(jdir / 'stage-gap.json', db)
        j_gap = request(server, '/api/joint', status=201, body={
            'snapshot': JOINT_SNAPSHOT,
            'parts': [{'id': gap_receipt['id'], 'mount': 'stage'},
                      {'id': ids['hold_a'], 'mount': 'hold'}]})
        expect(j_gap['status'] == 'blocked' and j_gap['cleanable'] is False,
               '深度缺口时不得给出完整可清理结论')
        expect('coverage_gap' in j_gap['blocker_codes'],
               f'须归类为采集覆盖缺口：{j_gap["blocker_codes"]}')
        gap_paths = [item['path'] for blocker in j_gap['blockers']
                     if blocker['code'] == 'coverage_gap'
                     for item in blocker['details']['gaps']]
        expect('stage/cross' in gap_paths, f'缺口须按挂接范围平移并可定位：{gap_paths}')
        expect(j_gap['bytes']['candidate'] == '0', '阻断缺口相交时候选总量须为 0')

        # 故障二：对相同覆盖提交冲突观测（篡改跨区组一侧的分配块数后登记为新证据）。
        conflict_doc = json.loads((jdir / 'stage-a.json').read_text())
        conflict_entry = next(e for e in conflict_doc['entries'] if e['path'] == 'cross/link-stage')
        conflict_entry['blocks'] = conflict_entry['blocks'] * 2
        conflict_path = jdir / 'stage-conflict.json'
        conflict_path.write_text(json.dumps(conflict_doc, ensure_ascii=False))
        conflict_receipt = ingest_evidence(conflict_path, db)
        j_conflict = request(server, '/api/joint', status=201, body={
            'snapshot': JOINT_SNAPSHOT,
            'parts': [{'id': conflict_receipt['id'], 'mount': 'stage'},
                      {'id': ids['hold_a'], 'mount': 'hold'}]})
        expect(j_conflict['status'] == 'blocked' and j_conflict['cleanable'] is False,
               '冲突观测时不得给出完整可清理结论')
        expect('observation_conflict' in j_conflict['blocker_codes'],
               f'须归类为观测事实冲突：{j_conflict["blocker_codes"]}')
        conflict_row = next(g for g in j_conflict['groups'] if g['inode'] == str(cross_inode))
        expect(conflict_row['state'] == 'conflicting' and conflict_row['conflict'] is True,
               '冲突组须公开标记并排除候选')
        expect(conflict_row['allocated'] == str(cross_alloc), '冲突组按观测到的最小分配保守展示')

        # 故障三：把 stage 换成相同路径的另一快照（重建同路径目录并绑定不同快照标识）。
        shutil.rmtree(stage)
        (stage / 'cross').mkdir(parents=True)
        (stage / 'cross' / 'link-stage').write_bytes(b'B' * 12_345)
        (stage / 'new-only.bin').write_bytes(b'N' * 1024)
        stage_b_doc, _ = collect_evidence(stage, 'shift-stage', jdir / 'stage-b.json',
                                          '--snapshot', JOINT_OTHER_SNAPSHOT)
        stage_b_receipt = ingest_evidence(jdir / 'stage-b.json', db)
        j_snap = request(server, '/api/joint', status=201, body={
            'snapshot': JOINT_SNAPSHOT,
            'parts': [{'id': stage_b_receipt['id'], 'mount': 'stage'},
                      {'id': ids['hold_a'], 'mount': 'hold'}]})
        expect(j_snap['status'] == 'blocked' and j_snap['cleanable'] is False,
               '另一快照混入时不得给出完整可清理结论')
        expect('snapshot_mismatch' in j_snap['blocker_codes'],
               f'须归类为快照身份不一致：{j_snap["blocker_codes"]}')
        mismatch = next(b for b in j_snap['blockers'] if b['code'] == 'snapshot_mismatch')
        expect(mismatch['details']['mismatches'][0]['declared_snapshot'] == JOINT_OTHER_SNAPSHOT,
               '阻断明细须指出哪一份采集的快照标识不符')

        # 全部故障演练与并发导入之后，原联合单引用仍可复查且字节不变。
        j1_final = request(server, '/api/joint', query={'id': j1['id']})
        expect(j1_final == j1, '原联合结果在所有后续窗口活动后仍须一致')

        # 结构纪律：联合计算模块不得依赖采集器，保证联合路径访问原卷次数为 0。
        joint_source = (REPO_ROOT / 'inodeatlas' / 'joint.py').read_text()
        expect('scanner' not in joint_source and 'def observe' not in joint_source,
               '联合试算只能消费存档证据，不得调用原卷采集器')

        return {
            'snapshot': JOINT_SNAPSHOT,
            'joint_id': j1['id'],
            'candidate': j1['bytes']['candidate'],
            'oracle_candidate': oracle_candidate,
            'cross_allocated': str(cross_alloc),
            'sparse_allocated': sparse_row['allocated'],
            'cross_zone_groups': j1['metrics']['cross_zone_groups'],
            'source_capture_reads': healthy_reads,
            'freeze_reopen_equal': j1_final == j1,
            'fault_codes': {'snapshot_swap': j_snap['blocker_codes'],
                            'depth_gap': j_gap['blocker_codes'],
                            'observation_conflict': j_conflict['blocker_codes']},
            'oracle_capture': {'entries': len(full_v1_doc['entries']), 'gaps': len(full_v1_doc['gaps'])},
            'joint_sheets': len(joints),
        }
    finally:
        server.shutdown()
        thread.join()


def main(argv):
    selected = argv[0] if argv else 'all'
    if selected == 'joint':
        with TemporaryDirectory(prefix='inode-joint-') as location:
            summary = joint_checks(Path(location))
        print(json.dumps({'workflow': 'joint', **summary}, ensure_ascii=True))
        return 0
    emitted = False
    with TemporaryDirectory(prefix='inode-atlas-') as location:
        for name, output in run_workflows(Path(location)):
            if selected in (name, 'all'):
                print(json.dumps({'workflow': name, **output}, ensure_ascii=True))
                emitted = True
            if selected == name:
                return 0
    if not emitted:
        print('未知核验工作流', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
